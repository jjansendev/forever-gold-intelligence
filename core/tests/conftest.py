"""Shared test guards.

No test may reach the network (P6-04): every socket connect and every name lookup is checked, and
anything other than loopback / a Unix socket is refused AND recorded, so a test fails even when the
code under test swallows the error (many sync paths catch every exception and just log). Tests that
start a local HTTP server on 127.0.0.1 are unaffected.
"""
from __future__ import annotations

import atexit
import os
import shutil
import site
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

import pytest

import netguard

# Unchecked attempts, each tagged with where it happened (test node id and phase, thread). A test's
# _no_network check takes what is here, so attempts made while a module/session fixture is set up are
# charged to the test that set it up; what is left at the end (fixture teardown, stray threads after the
# last test, child processes) fails the session (GB-199).
_attempts: list[str] = []
_where = ["(collection)"]


def _record(msg: str) -> None:
    t = threading.current_thread()
    _attempts.append(f"{msg} [in {_where[0]}" + ("" if t is threading.main_thread() else f", thread {t.name}") + "]")


netguard.install(_record)

# A proxy on loopback (developer machines, sandboxes) would hide a remote request behind a local
# connect: drop the proxy settings so every request goes direct and meets the guard.
for _k in [k for k in os.environ if k.lower() in ("http_proxy", "https_proxy", "all_proxy", "ftp_proxy")]:
    os.environ.pop(_k, None)

# Child processes (GB-199): Python children load the same guard through usercustomize (PYTHONUSERBASE)
# and log refused attempts to a file the parent reads; git may only use local transports; the workers
# that talk to the network are off unless the test's own env says otherwise.
_CHILD_DIR = tempfile.mkdtemp(prefix="gi-test-netguard-")
atexit.register(shutil.rmtree, _CHILD_DIR, True)
_NETLOG = os.path.join(_CHILD_DIR, "netlog.txt")
_netlog_seen = [0]
try:
    _user_site = site._get_path(_CHILD_DIR)  # type: ignore[attr-defined]
except Exception:  # noqa: BLE001 - private helper; the layout of CPython's user site as fallback
    _user_site = os.path.join(_CHILD_DIR, "lib", f"python{sys.version_info[0]}.{sys.version_info[1]}", "site-packages")
os.makedirs(_user_site, exist_ok=True)
Path(_user_site, "usercustomize.py").write_text(netguard.CHILD_HOOK.format(tests_dir=str(Path(__file__).parent)))
CHILD_ENV = {"PYTHONUSERBASE": _CHILD_DIR, "GOLDINTEL_TEST_NETLOG": _NETLOG, "GIT_ALLOW_PROTOCOL": "file",
             **{k: "0" for k in ("GOLDINTEL_SYNC", "GOLDINTEL_EVERLOOT", "GOLDINTEL_AHFYI_BACKFILL",
                                 "GOLDINTEL_GUIDES_FEED", "GOLDINTEL_HUB_WORKER", "GOLDINTEL_QUESTDB",
                                 "GOLDINTEL_UPDATE_CHECK", "GOLDINTEL_GIT_UPDATES", "GOLDINTEL_ALERTS")}}
_real_popen_init = subprocess.Popen.__init__


def _offline_popen_init(self, *a, **k):
    env = k.get("env")
    k["env"] = {**CHILD_ENV, **(os.environ if env is None else env)}
    for key in ("PYTHONUSERBASE", "GOLDINTEL_TEST_NETLOG"):     # the guard itself is never switched off
        k["env"][key] = CHILD_ENV[key]
    return _real_popen_init(self, *a, **k)


subprocess.Popen.__init__ = _offline_popen_init  # type: ignore[method-assign]


def _child_attempts() -> list[str]:
    try:
        with open(_NETLOG, encoding="utf-8") as f:
            f.seek(_netlog_seen[0])
            new = f.read()
            _netlog_seen[0] = f.tell()
    except FileNotFoundError:
        return []
    return [f"{line} [seen in {_where[0]}]" for line in new.splitlines() if line]


def _take_attempts() -> list[str]:
    _attempts.extend(_child_attempts())
    found = list(_attempts)
    del _attempts[:]
    return found


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_setup(item):
    _where[0] = f"{item.nodeid} (setup)"
    yield


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_call(item):
    _where[0] = f"{item.nodeid} (call)"
    yield


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_teardown(item):
    _where[0] = f"{item.nodeid} (teardown)"
    yield
    _where[0] = f"(after {item.nodeid})"


def pytest_sessionfinish(session, exitstatus):
    """Attempts no test's check saw (module/session fixture teardown, a stray thread after the last test,
    a child process still running) fail the run."""
    left = _take_attempts()
    if left:
        tr = session.config.pluginmanager.get_plugin("terminalreporter")
        msg = "network access outside any test's check (mock it): " + "; ".join(left)
        if tr:
            tr.write_line(msg, red=True)
        else:
            print(msg, file=sys.stderr)
        session.exitstatus = pytest.ExitCode.TESTS_FAILED


@pytest.fixture(autouse=True)
def _restore_environ():
    """Environment changes never outlive a test (a leaked BLIZZARD_CLIENT_ID made a later test's
    server start the real hourly Blizzard sync against oauth.battle.net)."""
    saved = dict(os.environ)
    yield
    if os.environ != saved:
        os.environ.clear()
        os.environ.update(saved)


_APP_STATE = ("autowatcher", "backfill_worker", "datafile_worker", "db_path", "everloot_worker", "guide_worker",
              "hub_worker", "maintenance_worker", "quest_worker", "remote", "update_checker", "warm_process")


@pytest.fixture(autouse=True)
def _restore_app_state():
    """serve() (the self-tests call it) sets App.db_path and the App.*_worker hooks on the class: put them
    back, so a later test's handlers never poke a previous test's workers or database."""
    srv = sys.modules.get("goldintel.api.server")
    saved = {k: srv.App.__dict__.get(k) for k in _APP_STATE} if srv else None
    yield
    srv = srv or sys.modules.get("goldintel.api.server")
    if srv is None:
        return
    for k in _APP_STATE:
        v = (saved or {}).get(k)
        if srv.App.__dict__.get(k) is not v:
            setattr(srv.App, k, v)


@pytest.fixture(autouse=True)
def _reset_update_state():
    """The app-update state (update/progress.py) is process-wide: each test starts from idle, unbound."""
    yield
    mod = sys.modules.get("goldintel.update.progress")
    if mod is not None:
        mod.STATE.reset()


@pytest.fixture(autouse=True)
def _no_network():
    """Fails the test that opened a non-local socket or looked up a remote name: in its body, its fixtures'
    setup (module-scoped ones included), a thread or a child process (GB-199). Attempts are no longer
    erased at the start of a test, so one made before it (e.g. in a module fixture) is reported, with where
    it happened."""
    yield
    found = _take_attempts()
    if found:
        pytest.fail("network access in a test (mock it): " + "; ".join(found), pytrace=False)

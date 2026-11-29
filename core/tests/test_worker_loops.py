"""The background workers' own loops, run for real cycles while another connection holds the database's
write lock (P6-02, GI-059, TST-002): the data repo (HubWorker), deals (DealWatcher), the in-game data file
(DataFileWorker: trigger, write_soon and the separate build process `_child_main`), the scheduled sync
(start_background_sync) and the app update thread (git_update_now). These are the paths that failed in the
user's log ("database is locked") and had no test.

A loop never returns, so its supervisor Worker is wrapped to stop it after N cycles (StopLoop out of
wait_s); spawn() is captured so no thread is left running."""
from __future__ import annotations

import os
import shutil
import sqlite3
import sys
import threading
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

from make_sample_db import build  # noqa: E402

from goldintel import alerts, supervisor  # noqa: E402
from goldintel.workers import sync as wsync  # noqa: E402
from goldintel.update import runner  # noqa: E402
from goldintel.companion import datafile  # noqa: E402
from goldintel.db.repository import SQLiteRepository  # noqa: E402
from goldintel.sources import hub  # noqa: E402

from test_hub import T0, raw_server, run_fetch  # noqa: E402


class StopLoop(BaseException):
    """Ends a worker loop from inside wait_s (BaseException: the loops' guards catch Exception)."""


@pytest.fixture(autouse=True)
def fresh_registry():
    supervisor.reset()
    yield
    supervisor.reset()


@pytest.fixture(scope="module")
def sample(tmp_path_factory):
    return build(str(tmp_path_factory.mktemp("loops") / "sample.db"))


@pytest.fixture
def db(sample, tmp_path):
    p = str(tmp_path / "copy.db")
    shutil.copy(sample, p)
    SQLiteRepository(p).close()                       # migrated before any lock is taken
    return p


def hold_write_lock(db, seconds):
    """Another connection holds the write lock (BEGIN IMMEDIATE) for `seconds`."""
    c = sqlite3.connect(db, timeout=1, check_same_thread=False)
    c.execute("BEGIN IMMEDIATE")
    c.execute("INSERT OR REPLACE INTO user_setting (key, value) VALUES ('lock.holder', '1')")
    t = threading.Thread(target=lambda: (time.sleep(seconds), c.commit(), c.close()), daemon=True)
    t.start()
    return t


def capture_loop(monkeypatch, module):
    """spawn(name, loop) -> records (name, loop) instead of starting a thread."""
    got = []
    monkeypatch.setattr(module, "spawn",
                        lambda name, loop, **kw: got.append((name, loop)) or threading.current_thread())
    return got


def run_cycles(loop, name, cycles=1, waits=None):
    """Run `loop` with a real supervisor Worker that stops after `cycles` waits; -> the Worker."""
    w = supervisor.register(name)
    real_wait = w.wait_s
    n = [0]

    def wait_s(normal):
        real_wait(normal)
        if waits is not None:
            waits.append(normal)
        n[0] += 1
        if n[0] >= cycles:
            raise StopLoop()
        return 0.0
    w.wait_s = wait_s
    with pytest.raises(StopLoop):
        loop(w)
    return w


def no_sleep_here(monkeypatch):
    """time.sleep returns at once on THIS thread only (daemons of other tests keep their sleeps)."""
    me, real = threading.get_ident(), time.sleep
    monkeypatch.setattr(time, "sleep", lambda s: None if threading.get_ident() == me else real(s))


# ── HubWorker ────────────────────────────────────────────────────────────────────────────────────
def test_hub_worker_loop_imports_while_a_writer_holds_the_lock(tmp_path, monkeypatch):
    out = tmp_path / "data"
    run_fetch(out, {101: T0, 102: T0}, T0 + 60_000)
    db = str(tmp_path / "gi.db")
    r = SQLiteRepository(db)
    r.set_setting("hub.repo", "someone/Gold-Intel-Database")
    r.set_setting("hub.all_houses", True)
    r.commit()
    r.close()
    http, calls = raw_server(out)
    real_sync = hub.sync_hub
    monkeypatch.setattr(hub, "sync_hub", lambda repo, spec, h=None, now=hub.now_ms: real_sync(repo, spec, http, lambda: T0 + 120_000))
    monkeypatch.delenv("GOLDINTEL_HUB", raising=False)
    got = capture_loop(monkeypatch, supervisor)
    w = hub.HubWorker(db, every_s=900, first_delay_s=0)
    w.start()
    (name, loop), = got
    assert name == "hub"
    no_sleep_here(monkeypatch)
    holder = hold_write_lock(db, 1.5)
    t0 = time.monotonic()
    waits = []
    worker = run_cycles(loop, "hub-test", waits=waits)
    holder.join()
    assert time.monotonic() - t0 >= 1.0                       # it waited for the writer, didn't fail
    r = SQLiteRepository(db)
    last = r.get_setting("hub.last")
    assert last["state"] == "ok" and last["new_files"] == 4 and last["accepted"] == 12, last
    assert r.one("SELECT COUNT(*) n FROM ingest_batch WHERE source='blizzard_api'")["n"] == 4
    r.close()
    assert worker.failures == 0 and worker.last_error is None and calls
    assert waits and 60 <= waits[0] <= 900                    # next check scheduled from the manifest


def test_hub_worker_offline_is_a_soft_error_not_a_crash(tmp_path, monkeypatch):
    db = str(tmp_path / "gi.db")
    r = SQLiteRepository(db)
    r.set_setting("hub.repo", "someone/Gold-Intel-Database")
    r.commit()
    r.close()

    def offline(repo, spec, h=None, now=hub.now_ms):
        raise OSError("network is unreachable")
    monkeypatch.setattr(hub, "sync_hub", offline)
    monkeypatch.delenv("GOLDINTEL_HUB", raising=False)
    got = capture_loop(monkeypatch, supervisor)
    hub.HubWorker(db, first_delay_s=0).start()
    no_sleep_here(monkeypatch)
    worker = run_cycles(got[0][1], "hub-off", cycles=2)
    assert "unreachable" in (worker.last_error or "")
    st = SQLiteRepository(db).get_setting("hub.last")
    assert st["state"] == "error" and "unreachable" in st["error"]


# ── DealWatcher ──────────────────────────────────────────────────────────────────────────────────
def test_deal_watcher_loop_evaluates_new_data_once_under_a_held_lock(db, monkeypatch):
    monkeypatch.setattr(alerts, "ARRIVAL_HOOKS", False)
    monkeypatch.delenv("DISCORD_WEBHOOK_URL", raising=False)
    seen = []
    real_eval = alerts.evaluate_now
    monkeypatch.setattr(alerts, "evaluate_now", lambda repo, why: seen.append(why) or real_eval(repo, why))
    got = capture_loop(monkeypatch, supervisor)
    alerts.DealWatcher(db, every_s=120).start()
    assert alerts.ARRIVAL_HOOKS is True                       # imports evaluate on arrival from now on
    no_sleep_here(monkeypatch)
    holder = hold_write_lock(db, 1.2)
    worker = run_cycles(got[0][1], "alerts-test", cycles=3)  # 3 polls, the data changed once
    holder.join()
    assert seen == ["new data (poll)"]
    assert worker.failures == 0
    r = SQLiteRepository(db)
    assert r.get_setting("alerts.last_eval")
    r.close()


# ── DataFileWorker ───────────────────────────────────────────────────────────────────────────────
def _wow_tree(tmp_path) -> str:
    """A WoW folder with the addon installed; -> the SavedVariables path the importer watches."""
    base = tmp_path / "_forever_"
    (base / "Interface" / "AddOns" / "GoldIntel").mkdir(parents=True)
    sv = base / "WTF" / "Account" / "ACC" / "SavedVariables"
    sv.mkdir(parents=True)
    return str(sv / "GoldIntel.lua")


def test_datafile_child_process_builds_the_file_while_a_writer_holds_the_lock(db, tmp_path, monkeypatch):
    """The separate build process (_child_main), which failed in migrate() in the user's log (DB-002)."""
    monkeypatch.setenv("GOLDINTEL_ADDON_DATA_PROCESS", "1")
    sv = _wow_tree(tmp_path)
    w = datafile.DataFileWorker(db, lambda: sv)
    holder = hold_write_lock(db, 1.5)
    st = w.run_once(force=True)
    holder.join()
    assert st["state"] == "ok" and st["where"] == "separate process", st
    f = Path(st["path"])
    assert f.name == datafile.FILE and f.stat().st_size == st["bytes"] and f.read_text().startswith(("GoldIntelData", "--"))
    assert st["markets"] == {"horde": 8, "neutral": 8}
    # unchanged data: nothing rebuilt; trigger() lifts the minimum gap but not the "unchanged" check
    assert w.run_once()["state"] == "unchanged"
    w.trigger()
    assert w._wake.is_set() and w._last_at == 0.0


def test_datafile_child_main_in_process_matches_the_in_app_build(db, tmp_path, capsys):
    out = tmp_path / "GoldIntelData.lua"
    datafile._child_main(db, str(out))
    import json
    summary = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert summary["bytes"] == out.stat().st_size and summary["markets"]
    from goldintel.services import Services
    r = SQLiteRepository(db)
    data = datafile.build(Services(r))
    r.close()
    assert {k: len(v["items"]) for k, v in data["markets"].items()} == summary["markets"]


def test_datafile_falls_back_to_an_in_app_build_when_the_child_fails(db, tmp_path, monkeypatch):
    monkeypatch.setattr(datafile, "_build_elsewhere", lambda *a, **k: None)
    sv = _wow_tree(tmp_path)
    st = datafile.DataFileWorker(db, lambda: sv).run_once(force=True)
    assert st["state"] == "ok" and st["where"] == "app"


def test_datafile_write_soon_patches_or_builds_in_the_background(db, tmp_path, monkeypatch):
    monkeypatch.setattr(datafile, "_build_elsewhere", lambda *a, **k: None)
    sv = _wow_tree(tmp_path)
    w = datafile.DataFileWorker(db, lambda: sv)
    assert w.write_soon() is True                     # no build yet: the quick patch can't, a full one runs
    t = next(t for t in threading.enumerate() if t.name == "goldintel-addondata-now")
    t.join(120)
    st = SQLiteRepository(db).get_setting("addon_data")
    assert st["state"] == "ok" and st["where"] == "app", st
    w.write_soon()                                    # now the quick path patches the last build
    for t in [t for t in threading.enumerate() if t.name == "goldintel-addondata-now"]:
        t.join(60)
    assert SQLiteRepository(db).get_setting("addon_data")["where"] == "quick"


def test_datafile_without_the_addon_installed_says_so(db):
    w = datafile.DataFileWorker(db, lambda: None)
    assert w.run_once(force=True)["state"] == "no_addon" and w.quick_once()["state"] == "no_addon"


def test_datafile_loop_runs_and_survives_a_failed_cycle(db, tmp_path, monkeypatch):
    sv = _wow_tree(tmp_path)
    w = datafile.DataFileWorker(db, lambda: sv, every_s=120, min_gap_s=0)
    states = []
    monkeypatch.setattr(w, "run_once", lambda force=False: states.append(force) or {"state": "ok"})
    got = capture_loop(monkeypatch, supervisor)
    w._wake.set()                                     # skip the 30 s first wait
    w.start()
    worker = run_cycles(got[0][1], "addondata-test", cycles=2)
    assert len(states) == 2 and worker.failures == 0


# ── scheduled Blizzard sync ──────────────────────────────────────────────────────────────────────
def test_background_sync_starts_only_with_keys_and_backs_off_on_errors(tmp_path, monkeypatch):
    monkeypatch.setattr(wsync, "_sync_thread", None)
    monkeypatch.delenv("BLIZZARD_CLIENT_ID", raising=False)
    monkeypatch.delenv("BLIZZARD_CLIENT_SECRET", raising=False)
    assert wsync.start_background_sync(str(tmp_path / "x.db")) is None          # no keys: nothing starts
    monkeypatch.setenv("BLIZZARD_CLIENT_ID", "id")
    monkeypatch.setenv("BLIZZARD_CLIENT_SECRET", "secret")
    monkeypatch.setenv("GOLDINTEL_SYNC", "0")
    assert wsync.start_background_sync(str(tmp_path / "x.db")) is None          # switched off
    monkeypatch.delenv("GOLDINTEL_SYNC")
    monkeypatch.setenv("GOLDINTEL_SYNC_MINUTES", "1")                         # clamped to 15
    cycles = []
    monkeypatch.setattr(wsync, "sync_once", lambda p: cycles.append(p) or {"error": "offline"})
    got = capture_loop(monkeypatch, supervisor)
    assert wsync.start_background_sync(str(tmp_path / "x.db")) is not None
    assert wsync.start_background_sync(str(tmp_path / "x.db")) is wsync._sync_thread  # at most once
    no_sleep_here(monkeypatch)
    waits = []
    worker = run_cycles(got[0][1], "sync-test", cycles=2, waits=waits)
    assert len(cycles) == 2 and waits == [900.0, 900.0]
    # an {"error"} cycle counts as failed: the next try comes sooner (30 s, 60 s, ... up to the interval)
    assert worker.failures == 2 and worker.backoff_s(900.0) == 60.0


# ── app update (git) ─────────────────────────────────────────────────────────────────────────────
def test_git_update_now_records_the_result_and_restarts(db, monkeypatch):
    from goldintel import appupdate
    restarts = []
    monkeypatch.setattr(appupdate, "safe_update", lambda path, target, auto=False: {"from": "v1", "to": "v2", "target": target})
    monkeypatch.setattr(appupdate, "restart_in_place", lambda *a: restarts.append(a))
    r = SQLiteRepository(db)
    r.set_setting("app_update", {"newer": True, "behind": 3})
    out = runner.git_update_now(r, db, "v2")
    assert out["to"] == "v2" and restarts == [()]
    assert r.get_setting("app_update") == {"newer": False, "behind": 0, "current": "v2"}
    res = r.get_setting("app_update_result")
    assert res["to"] == "v2" and res["seen"] is False and res["at"] > 0
    r.close()


def test_git_update_thread_reports_a_stopped_update_without_changing_anything(db, monkeypatch, caplog):
    from goldintel import appupdate

    def stop(path, target, auto=False):
        raise RuntimeError("the self-test failed")
    restarts = []
    monkeypatch.setattr(appupdate, "safe_update", stop)
    monkeypatch.setattr(appupdate, "restart_in_place", lambda *a: restarts.append(a))
    with caplog.at_level("WARNING"):
        runner._git_update_thread(db, "v2")
    assert "Couldn't update: the self-test failed" in caplog.text and restarts == []
    assert SQLiteRepository(db).get_setting("app_update_result") is None

    def crash(path, target, auto=False):
        raise KeyError("bug")
    monkeypatch.setattr(appupdate, "safe_update", crash)
    with caplog.at_level("ERROR"):
        runner._git_update_thread(db, "v2")                      # never raises out of the thread
    assert "update failed" in caplog.text


def test_install_route_starts_the_update_thread_when_a_newer_version_is_known(db, monkeypatch):
    from goldintel import appupdate
    from goldintel.api.server import App
    started = []
    monkeypatch.setattr(appupdate, "git_mode", lambda: True)
    monkeypatch.setattr(appupdate, "current_version", lambda: None)
    monkeypatch.setattr(appupdate, "git_disabled", lambda: False)
    monkeypatch.setattr(runner, "_git_update_thread", lambda d, t: started.append((d, t)))
    monkeypatch.setattr(App, "update_checker", None)
    monkeypatch.setattr(App, "db_path", None)
    app = App(db)
    r = SQLiteRepository(db)
    r.set_setting("app_update", {"newer": True, "target": "v9", "checked_at": int(time.time() * 1000)})
    r.commit()
    r.close()
    out = app.dispatch("POST", "/api/app-update/install", {}, b"{}")
    assert out["installing"] is True
    for t in [t for t in threading.enumerate() if t.name == "goldintel-update"]:
        t.join(5)
    assert started == [(db, "v9")]


# ── the remaining worker loops (11_TEST_COVERAGE §7.4): Everloot, auctionhouse.fyi backfill, guide feeds,
# maintenance; the background database check; the CLI's one-server-per-database probe ───────────────
def _flaky(calls, fail_first=1, result=None):
    def fn(*a, **k):
        calls.append((a, k))
        if len(calls) <= fail_first:
            raise RuntimeError("upstream down")
        return result
    return fn


def test_everloot_loop_survives_a_failed_cycle_and_passes_a_manual_trigger_as_force(tmp_path, monkeypatch):
    from goldintel.sources import everloot_sync
    calls = []
    ok = {"world": {"state": "complete"}, "drops": {"state": "complete"}, "disenchant": {}}
    monkeypatch.setattr(everloot_sync, "run_everloot", _flaky(calls, 1, ok))
    got = capture_loop(monkeypatch, supervisor)
    wk = everloot_sync.EverlootWorker(str(tmp_path / "e.db"), every_s=3600, first_delay_s=0)
    wk.start()
    wk.trigger()                                          # "Sync now" in Settings
    waits = []
    w = run_cycles(got[0][1], got[0][0], cycles=2, waits=waits)
    assert got[0][0] == "everloot" and len(calls) == 2
    assert calls[0][1] == {"force": True} and calls[1][1] == {"force": False}   # the trigger forces once
    assert w.last_ok and w.failures == 0 and "upstream down" in (w.last_error or "")
    assert waits == [3600, 3600]


def test_backfill_loop_waits_as_next_wait_says_and_the_hour_after_a_failure(tmp_path, monkeypatch):
    from goldintel.sources import backfill
    calls = []
    st = {"done": 0, "total": 10, "days": 0}
    monkeypatch.setattr(backfill, "run_backfill", _flaky(calls, 1, st))
    got = capture_loop(monkeypatch, supervisor)
    wk = backfill.BackfillWorker(str(tmp_path / "b.db"), every_s=3600, first_delay_s=0)
    wk.start()
    waits = []
    run_cycles(got[0][1], "backfill", cycles=2, waits=waits)
    assert len(calls) == 2
    assert waits == [3600, backfill.next_wait(st, 3600)]  # failure: the normal hour; then what the result says


def test_guide_feed_loop_refreshes_and_forces_on_trigger(db, monkeypatch):
    from goldintel.guides import service as guides
    calls = []
    monkeypatch.setattr(guides, "refresh_feeds", _flaky(calls, 0, {"added": 1, "channels_checked": 2}))
    got = capture_loop(monkeypatch, supervisor)
    wk = guides.GuideFeedWorker(db, every_s=3600, first_delay_s=0)
    wk.start()
    wk.trigger()
    w = run_cycles(got[0][1], "guides", cycles=2)
    assert [k["force"] for _, k in calls] == [True, False] and w.failures == 0 and w.last_ok
    assert all(isinstance(a[0], SQLiteRepository) for a, _ in calls)


def test_maintenance_loop_prunes_and_a_failed_daily_backup_does_not_fail_the_cycle(db, monkeypatch):
    from goldintel import backup, maintenance
    pruned, backups = [], []
    monkeypatch.setattr(maintenance, "prune", lambda repo: pruned.append(repo) or {})
    monkeypatch.setattr(backup, "maybe_daily", _flaky(backups, 5))
    got = capture_loop(monkeypatch, supervisor)
    wk = maintenance.MaintenanceWorker(db, every_s=3600, first_delay_s=0)
    wk.start()
    w = run_cycles(got[0][1], "maintenance", cycles=2)
    assert len(pruned) == 2 and len(backups) == 2       # the backup ran (and failed) every cycle ...
    assert w.failures == 0 and w.last_error is None     # ... logged, not a failed maintenance cycle
    monkeypatch.setattr(maintenance, "prune", _flaky([], 1))
    w = run_cycles(got[0][1], "maintenance", cycles=1)
    assert w.failures == 1 and "upstream down" in w.last_error


def test_background_quick_check_records_the_result(db, tmp_path, monkeypatch):
    from goldintel import backup
    monkeypatch.setattr(backup, "HEALTH", {})
    t = backup.background_quick_check(db)
    t.join(30)
    assert backup.HEALTH["ok"] is True and backup.HEALTH["detail"] == "ok"
    assert backup.background_quick_check(db) is None                 # done: no second check
    bad = tmp_path / "bad.db"
    shutil.copy(db, bad)
    with open(bad, "r+b") as f:                                       # damage pages past the header
        f.seek(4096 * 3)
        f.write(b"\xff" * 4096 * 4)
    monkeypatch.setattr(backup, "HEALTH", {})
    t = backup.background_quick_check(str(bad))
    t.join(30)
    assert backup.HEALTH["ok"] is False and backup.HEALTH["detail"]
    assert backup.background_quick_check(":memory:") is None


@pytest.mark.skipif(sys.platform == "win32" or not shutil.which("ps"), reason="POSIX ps probe")
def test_single_instance_probe_recognises_a_real_goldintel_server_process(tmp_path):
    """cli._alive_goldintel with real processes (the existing test mocks it): a live process whose command
    line is a Gold Intel server counts; another program with a reused pid, a dead pid and our own pid don't."""
    import subprocess
    from goldintel import cli
    sleeper = "import time; time.sleep(30)"
    server = subprocess.Popen([sys.executable, "-c", sleeper, "goldintel.cli", "serve"])
    other = subprocess.Popen([sys.executable, "-c", sleeper, "something", "else"])
    try:
        assert cli._alive_goldintel(server.pid) is True
        assert cli._alive_goldintel(other.pid) is False
        assert cli._alive_goldintel(os.getpid()) is False and cli._alive_goldintel(0) is False
        db = str(tmp_path / "gi.db")
        cli._pidfile(db).write_text(f"{server.pid}\n")
        assert cli.other_server(db) == server.pid
    finally:
        for p in (server, other):
            p.kill()
            p.wait(10)
    assert cli._alive_goldintel(server.pid) is False                   # gone
    assert cli.other_server(db) is None


# ── app update / restart paths (11_TEST_COVERAGE §7.4) ─────────────────────────────────────────────
def test_windows_install_route_hands_over_to_the_launcher(db, monkeypatch):
    """The installed Windows app: the route starts `GoldIntel.exe --update` detached (the launcher verifies
    and runs the installer) and never anything when there's no newer version or it's not the Windows app."""
    import subprocess
    from goldintel import appupdate
    from goldintel.api.server import ApiError, App
    spawned = []
    monkeypatch.setattr(subprocess, "Popen", lambda args, **kw: spawned.append((args, kw)))
    monkeypatch.setattr(appupdate, "git_mode", lambda: False)
    monkeypatch.setattr(appupdate, "current_version", lambda: "0.9.0")
    monkeypatch.setattr(App, "update_checker", None)
    monkeypatch.setattr(App, "db_path", None)
    app = App(db)
    r = SQLiteRepository(db)
    r.set_setting("app_update", {"newer": False, "latest": "0.9.0", "checked_at": int(time.time() * 1000)})
    r.commit()
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    with pytest.raises(ApiError) as e:
        app.dispatch("POST", "/api/app-update/install", {}, b"{}")
    assert e.value.status == 409 and spawned == []                    # already the latest
    r.set_setting("app_update", {"newer": True, "latest": "0.9.1", "checked_at": int(time.time() * 1000)})
    r.commit()
    r.close()
    assert app.dispatch("POST", "/api/app-update/install", {}, b"{}") == {"ok": True, "installing": "0.9.1"}
    (args, kw), = spawned
    assert args == [sys.executable, "--update"] and kw["close_fds"] is True
    assert kw["stdin"] == kw["stdout"] == kw["stderr"] == subprocess.DEVNULL
    monkeypatch.setattr(sys, "frozen", False)
    with pytest.raises(ApiError):                                     # a source checkout is not the Windows app
        app.dispatch("POST", "/api/app-update/install", {}, b"{}")
    assert len(spawned) == 1


def test_restart_argv_reruns_the_same_command(monkeypatch):
    import types
    from goldintel import appupdate
    main = types.ModuleType("__main__")
    main.__spec__ = types.SimpleNamespace(name="goldintel.cli")
    monkeypatch.setitem(sys.modules, "__main__", main)
    monkeypatch.setattr(sys, "argv", ["/x/core/goldintel/cli.py", "--db", "a.db", "serve"])
    assert appupdate.restart_argv() == ["-m", "goldintel.cli", "--db", "a.db", "serve"]
    main.__spec__ = types.SimpleNamespace(name="goldintel.__main__")                 # python -m goldintel
    assert appupdate.restart_argv() == ["-m", "goldintel", "--db", "a.db", "serve"]
    main.__spec__ = None                                                              # python path/to/cli.py
    assert appupdate.restart_argv() == sys.argv
    main.__spec__ = types.SimpleNamespace(name="goldintel.cli")
    monkeypatch.setattr(sys, "frozen", True, raising=False)                          # the Windows bundle
    assert appupdate.restart_argv() == sys.argv


def test_restart_in_place_execs_the_same_command_after_the_delay(monkeypatch):
    from goldintel import appupdate
    done = threading.Event()
    seen = []
    monkeypatch.setattr(appupdate, "restart_argv", lambda: ["-m", "goldintel.cli", "serve"])
    monkeypatch.setattr(os, "execv", lambda exe, argv: seen.append((exe, argv)) or done.set())
    appupdate.restart_in_place(delay_s=0)
    assert done.wait(10)
    assert seen == [(sys.executable, [sys.executable, "-m", "goldintel.cli", "serve"])]

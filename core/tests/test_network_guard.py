"""The network guard of conftest.py (P6-04): no test reaches the network. A remote connect or name lookup
is refused and recorded (so the test fails even when the code under test swallows the error); loopback
servers, Unix sockets and the UDP no-packet trick of api/remote.py keep working."""
import http.server
import os
import socket
import threading
import urllib.request

import pytest

import conftest


def _take():
    got = list(conftest._attempts)
    del conftest._attempts[:]
    return got


def test_remote_connect_is_refused_and_recorded():
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        with pytest.raises(OSError, match="reach the network"):
            s.connect(("203.0.113.7", 443))
        with pytest.raises(OSError):
            s.connect_ex(("203.0.113.8", 80))
    finally:
        s.close()
    got = _take()
    assert len(got) == 2 and "203.0.113.7" in got[0]


def test_name_lookup_is_refused_even_when_the_caller_swallows_it():
    try:
        urllib.request.urlopen("https://oauth.battle.net/token", timeout=2)
    except OSError:
        pass                                            # what the sync code does: log and carry on
    got = _take()
    assert got and "oauth.battle.net" in got[0]


def test_no_proxy_hides_a_remote_request():
    assert not any(k.lower() in ("http_proxy", "https_proxy", "all_proxy") for k in os.environ)


def test_loopback_server_works():
    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, *a):
            pass
    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{srv.server_address[1]}/", timeout=5) as r:
            assert r.read() == b"ok"
        with urllib.request.urlopen(f"http://localhost:{srv.server_address[1]}/", timeout=5) as r:
            assert r.read() == b"ok"
    finally:
        srv.shutdown()
        srv.server_close()
    assert conftest._attempts == []


def test_lan_address_probe_sends_nothing_and_is_allowed():
    from goldintel.api import remote
    import inspect
    assert '("192.0.2.1", 9)' in inspect.getsource(remote)
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("192.0.2.1", 9))                   # UDP connect: no packet leaves the machine
    except OSError:
        pass                                          # no route here: remote.py copes; the guard let it through
    finally:
        s.close()
    assert conftest._attempts == []


# ── GB-199: attempts outside a test's body, in threads and in child processes ─────────────────────
import shutil  # noqa: E402
import subprocess  # noqa: E402
import sys  # noqa: E402
from pathlib import Path  # noqa: E402

_NESTED = '''
import socket
import pytest

def _try():
    try:                                 # code under test that swallows errors, like the sync paths
        socket.create_connection(("203.0.113.7", 443), timeout=1)
    except OSError:
        pass

@pytest.fixture(scope="module")
def shared():
    _try()
    return 1

@pytest.fixture(scope="module")
def leaves_on_teardown():
    yield 1
    _try()

def test_uses_module_fixture(shared):
    pass

def test_clean():
    pass

def test_last(leaves_on_teardown):
    pass
'''


def _nested_run(tmp_path, body):
    here = Path(conftest.__file__).parent
    for f in ("conftest.py", "netguard.py"):
        shutil.copy(here / f, tmp_path / f)
    (tmp_path / "test_nested.py").write_text(body)
    return subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-rA", str(tmp_path)],
                          capture_output=True, text=True, timeout=120, cwd=str(tmp_path))


def test_module_fixture_and_teardown_attempts_are_not_erased(tmp_path):
    r = _nested_run(tmp_path, _NESTED)
    out = r.stdout + r.stderr
    assert r.returncode != 0, out
    # the module fixture's setup attempt is charged to the test that set it up (it used to be erased)
    assert "ERROR test_nested.py::test_uses_module_fixture" in out
    assert "test_nested.py::test_uses_module_fixture (setup)" in out
    assert "PASSED test_nested.py::test_clean" in out
    # the teardown of a module fixture runs after the last test's check: the session check catches it
    assert "network access outside any test's check" in out and "test_last (teardown)" in out


def test_an_attempt_from_a_thread_names_the_thread():
    t = threading.Thread(target=lambda: _swallow(("203.0.113.9", 443)), name="stray-worker")
    t.start()
    t.join(5)
    got = _take()
    assert len(got) == 1 and "thread stray-worker" in got[0] and "(call)" in got[0]


def _swallow(addr):
    try:
        socket.create_connection(addr, timeout=1)
    except OSError:
        pass


def test_python_child_processes_are_guarded_too():
    code = ("import socket\ntry:\n    socket.create_connection(('203.0.113.7', 443), timeout=1)\n"
            "except OSError as e:\n    print('refused', e)\n")
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60,
                       env={**os.environ, "PYTHONPATH": ""})       # an explicit env (as the app's spawns) too
    assert "refused" in r.stdout and "test tried to" in r.stdout, r.stdout + r.stderr
    got = conftest._take_attempts()
    assert len(got) == 1 and got[0].startswith("child pid") and "203.0.113.7" in got[0]


def test_child_processes_run_offline():
    r = subprocess.run([sys.executable, "-c", "import os; print(os.environ.get('GIT_ALLOW_PROTOCOL'), "
                        "os.environ.get('GOLDINTEL_SYNC'), os.environ.get('GOLDINTEL_UPDATE_CHECK'))"],
                       capture_output=True, text=True, timeout=60)
    assert r.stdout.split() == ["file", "0", "0"]
    if shutil.which("git"):
        g = subprocess.run(["git", "ls-remote", "https://203.0.113.7/x.git"], capture_output=True, text=True, timeout=60)
        assert g.returncode != 0 and "not allowed" in g.stderr, g.stderr

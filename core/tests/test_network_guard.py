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

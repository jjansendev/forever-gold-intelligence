"""Remote (LAN) view hardening (GI-027): LAN-only bind, expiring 8-digit PIN, public clients refused."""
from __future__ import annotations

import socket
import time
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

import goldintel.api.remote as rm
from goldintel.db.repository import SQLiteRepository


def test_private_address():
    for ip in ("192.168.1.20", "10.0.0.5", "172.16.3.4", "169.254.1.1", "127.0.0.1", "fe80::1", "fd00::1",
               "::ffff:192.168.0.2"):
        assert rm.private_address(ip), ip
    for ip in ("8.8.8.8", "203.0.113.300", "", None, "1.1.1.1", "2001:4860:4860::8888"):
        assert not rm.private_address(ip), ip


def test_bind_is_the_lan_address_never_all_interfaces(monkeypatch):
    monkeypatch.delenv("GOLDINTEL_REMOTE_BIND", raising=False)
    monkeypatch.setattr(rm, "lan_ip", lambda: "192.168.1.20")
    assert rm.bind_address() == "192.168.1.20"
    monkeypatch.setattr(rm, "lan_ip", lambda: "81.2.3.4")        # a computer directly on the internet
    assert rm.bind_address() is None
    monkeypatch.setattr(rm, "lan_ip", lambda: None)
    assert rm.bind_address() is None
    monkeypatch.setenv("GOLDINTEL_REMOTE_BIND", "0.0.0.0")       # explicit opt-in only
    assert rm.bind_address() == "0.0.0.0"


def test_no_private_address_means_not_started(monkeypatch, tmp_path):
    monkeypatch.delenv("GOLDINTEL_REMOTE_BIND", raising=False)
    monkeypatch.setattr(rm, "lan_ip", lambda: "81.2.3.4")
    started = []
    monkeypatch.setattr(rm, "ThreadingHTTPServer", lambda addr, h: started.append(addr))
    repo = SQLiteRepository(tmp_path / "r.db")
    rc = rm.RemoteControl(app=None, make_handler=lambda *a, **k: object)
    monkeypatch.setattr(rc, "handler", lambda: None)
    st = rc.enable(repo, True)
    assert started == [] and not st["running"] and st["bind_note"] and len(st["pin"]) == 8
    rc.enable(repo, False)


@pytest.fixture
def remote(monkeypatch, tmp_path):
    from goldintel.api.server import App, make_handler
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    monkeypatch.setattr(rm, "PORT", port)
    monkeypatch.setenv("GOLDINTEL_REMOTE_BIND", "127.0.0.1")
    monkeypatch.setattr(rm, "ThreadingHTTPServer", lambda addr, h: ThreadingHTTPServer(("127.0.0.1", port), h))
    monkeypatch.setattr(rm.RemoteControl, "_by_client", {})
    monkeypatch.setattr(rm.RemoteControl, "_attempts", [])
    app = App(str(tmp_path / "remote.db"))
    rc = rm.RemoteControl(app, make_handler)
    repo = app.services().repo
    yield rc, repo, f"http://127.0.0.1:{port}"
    rc.enable(repo, False)


def _pair(base, pin):
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a, **k):
            return None
    try:
        urllib.request.build_opener(NoRedirect).open(urllib.request.Request(base + "/remote/pair", data=f"pin={pin}".encode()))
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(), e.headers.get("Set-Cookie")
    return 200, "", None


def test_pin_expires_but_paired_devices_stay(remote, monkeypatch):
    rc, repo, base = remote
    pin = rc.enable(repo, True)["pin"]
    code, _, cookie = _pair(base, pin)
    assert code == 303 and cookie
    real = time.time
    monkeypatch.setattr(rm.time, "time", lambda: real() + rm.PIN_TTL_S + 5)
    code, page, _ = _pair(base, pin)
    assert code == 401 and "expired" in page                          # the right PIN, too late
    assert rc.status(repo)["pin_active"] is False
    ok = urllib.request.urlopen(urllib.request.Request(base + "/api/status", headers={"Cookie": cookie.split(";")[0]}))
    assert ok.status == 200                                             # the paired phone keeps working
    pin2 = rc.new_pin(repo)["pin"]
    assert _pair(base, pin2)[0] == 303


def test_a_pin_from_before_expiry_existed_is_not_accepted(remote):
    rc, repo, base = remote
    pin = rc.enable(repo, True)["pin"]
    c = repo.get_setting("remote")
    c.pop("pin_expires")                                               # stored by an older version
    repo.set_setting("remote", c)
    assert _pair(base, pin)[0] == 401


def test_public_clients_are_refused(remote, monkeypatch):
    rc, repo, base = remote
    rc.enable(repo, True)
    monkeypatch.delenv("GOLDINTEL_REMOTE_BIND")
    monkeypatch.setattr(rm, "private_address", lambda ip: False)    # as if the request came from the internet
    with pytest.raises(urllib.error.HTTPError) as e:
        urllib.request.urlopen(base + "/api/status")
    assert e.value.code == 403


def _paired_cookie(rc, repo, base):
    pin = rc.enable(repo, True)["pin"]
    code, _, cookie = _pair(base, pin)
    assert code == 303
    return cookie.split(";")[0]


def _get(base, path, cookie):
    try:
        with urllib.request.urlopen(urllib.request.Request(base + path, headers={"Cookie": cookie}), timeout=10) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


def test_percent_encoded_paths_do_not_bypass_the_blocked_list(remote):
    """GB-041, remote_bypass.py: a paired device got /api/%73ecrets etc. (blocked list checked on the raw
    path). Every spelling of a blocked route is refused now; ordinary pages still load."""
    rc, repo, base = remote
    cookie = _paired_cookie(rc, repo, base)
    for path in ("/api/secrets", "/api/%73ecrets", "/api/%61dvisor/status", "/api/advisor/%73tatus",
                 "/api/%61dvisor/history?conversation_id=x", "/api/%61lert-settings", "/api/%63srf",
                 "/api/%70rofile?path=/api/status", "/api/%61pp-update"):
        assert _get(base, path, cookie) == 403, path
    assert _get(base, "/api/status", cookie) == 200
    assert _get(base, "/api/%73tatus", cookie) == 200                  # decoded, allowed: same as /api/status
    assert _get(base, "/api/sta%00tus", cookie) == 400


def test_remote_requests_leave_no_database_connections_open(remote):
    """GB-105, remote_fdleak.py: 1000 unauthenticated GETs left ~90 SQLite fds open. Now unpaired requests
    are answered from the cached config and every request thread closes its connection."""
    import os
    if not os.path.isdir("/proc/self/fd"):
        pytest.skip("needs /proc")
    rc, repo, base = remote
    cookie = _paired_cookie(rc, repo, base)
    db = repo.path

    def db_fds():
        n = 0
        for fd in os.listdir("/proc/self/fd"):
            try:
                n += os.readlink(f"/proc/self/fd/{fd}").startswith(db)
            except OSError:
                pass
        return n
    before = db_fds()
    for i in range(150):
        _get(base, "/api/status", "gi_remote=nope")                     # not paired: the pairing page
        if i % 3 == 0:
            _get(base, "/api/version", cookie)                          # paired: a real page
    time.sleep(0.3)
    assert db_fds() - before < 6


def test_a_few_guessing_devices_cannot_lock_the_owner_out(monkeypatch):
    """GB-106: 6 LAN devices x 5 tries filled the shared 30/min budget, so the owner's phone was refused."""
    monkeypatch.setattr(rm.RemoteControl, "_by_client", {})
    monkeypatch.setattr(rm.RemoteControl, "_attempts", [])
    t = 5000.0
    assert rm.RemoteControl.pair_allowed("192.168.1.150", t)             # one wrong PIN from this device
    for dev in range(6):
        for _ in range(5):
            rm.RemoteControl.pair_allowed(f"192.168.1.{100 + dev}", t)
    assert len(rm.RemoteControl._attempts) >= rm.ALL_PER_MIN
    assert not rm.RemoteControl.pair_allowed("192.168.1.150", t)        # a device that already failed: refused
    assert rm.RemoteControl.pair_allowed("192.168.1.7", t)              # the owner's phone (no failures): allowed
    rm.RemoteControl.reset_limits()                                     # Settings -> New PIN
    assert rm.RemoteControl.pair_allowed("192.168.1.100", t)


def test_new_pin_clears_the_pairing_limits(remote):
    rc, repo, base = remote
    rc.enable(repo, True)
    for _ in range(rm.PER_CLIENT_PER_MIN):
        _pair(base, "00000000")
    assert _pair(base, "00000000")[0] == 429                             # this device is over its limit
    pin = rc.new_pin(repo)["pin"]
    assert _pair(base, pin)[0] == 303

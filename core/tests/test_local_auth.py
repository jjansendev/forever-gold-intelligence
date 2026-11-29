"""GB-042 (SEC-002, decision 8): local clients need the install's secret or a signed-in session.

Reproduction (reproductions/security/local_user_writes.sh): with no browser, any local process fetched the
write token from /api/csrf and then switched the data repo and saved a Discord webhook. Now the same requests
get 401, while the dashboard (one-time link -> cookie, CSRF on top), the CLI (Bearer) and /healthz work."""
from __future__ import annotations

import http.client
import json
import os
import shutil
import stat
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from goldintel.api import httpguard, localauth
from goldintel.api import server as srvmod

ROOT = Path(__file__).resolve().parents[2]
posix = pytest.mark.skipif(os.name != "posix", reason="POSIX file modes")


@pytest.fixture
def live(tmp_path, monkeypatch):
    """The real serve() (as `cli serve` runs it) on a spare port, with every worker off."""
    for k in ("GOLDINTEL_HUB_WORKER", "GOLDINTEL_QUESTDB", "GOLDINTEL_ALERTS", "GOLDINTEL_EVERLOOT", "GOLDINTEL_WARM",
              "GOLDINTEL_AHFYI_BACKFILL", "GOLDINTEL_GUIDES_FEED", "GOLDINTEL_UPDATE_CHECK", "GOLDINTEL_ADDON_DATA",
              "GOLDINTEL_GIT_UPDATES", "GOLDINTEL_MAINTENANCE", "GOLDINTEL_POSTCOMMIT", "GOLDINTEL_INDEX_BUILD",
              "GOLDINTEL_REKEY_VARIANTS", "GOLDINTEL_BACKFILLS", "GOLDINTEL_LOCK_WATCHDOG"):
        monkeypatch.setenv(k, "0")
    monkeypatch.delenv("GOLDINTEL_API_TOKEN", raising=False)
    monkeypatch.setenv("GOLDINTEL_ENV_FILE", str(tmp_path / "settings.env"))
    monkeypatch.setenv("GOLDINTEL_NO_KEYCHAIN", "1")
    monkeypatch.setattr("goldintel.workers.sync.start_background_sync", lambda db: None)
    db = str(tmp_path / "gi.db")
    srv = srvmod.serve(db, "127.0.0.1", 0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield db, srv.server_address[1]
    srv.shutdown()
    srv.server_close()


def req(port, method, path, headers=None, body=b""):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    h = {"Host": f"127.0.0.1:{port}", **(headers or {})}
    if body:
        h["Content-Length"] = str(len(body))
    c.request(method, path, body=body or None, headers=h)
    r = c.getresponse()
    data = r.read()
    out = r.status, data, {k.lower(): v for k, v in r.getheaders()}
    c.close()
    return out


def test_local_user_writes_reproduction_gets_401(live, tmp_path):
    """local_user_writes.sh: token fetch, data-repo switch and webhook save, all without credentials."""
    db, port = live
    st, body, _ = req(port, "GET", "/api/csrf")
    assert st == 401 and json.loads(body)["code"] == "login"
    write = {"Content-Type": "application/json", httpguard.CSRF_HEADER: httpguard.CSRF_TOKEN}
    assert req(port, "POST", "/api/hub", write, b'{"repo":"someone/else","confirm":true}')[0] == 401
    assert req(port, "POST", "/api/secrets", write,
               b'{"name":"DISCORD_WEBHOOK_URL","value":"https://discord.com/api/webhooks/1/x"}')[0] == 401
    env = tmp_path / "settings.env"
    assert not env.exists() or "webhooks" not in env.read_text()
    for path in ("/api/status", "/api/ledger", "/api/characters", "/api/settings"):
        assert req(port, "GET", path)[0] == 401, path                   # reads too
    # what stays open: the health check and the static dashboard (no data in either)
    assert req(port, "GET", "/healthz")[:2] == (200, b'{"ok":true}')
    assert req(port, "GET", "/")[0] == 200 and req(port, "GET", "/app.js")[0] == 200


@posix
def test_secret_file_is_private_and_stable(live):
    db, port = live
    p = localauth.secret_path(db)
    assert p == Path(db).resolve().parent / "local-auth.key"
    assert stat.S_IMODE(p.stat().st_mode) == 0o600
    s = localauth.read_secret(db)
    assert s and len(s) >= 32 and localauth.load_or_create(db) == s     # made once, then reused
    os.chmod(p, 0o644)                                                  # loosened by hand: tightened on start
    assert localauth.load_or_create(db) == s and stat.S_IMODE(p.stat().st_mode) == 0o600


def test_cli_and_scripts_use_bearer_and_need_no_page_token(live):
    db, port = live
    auth = localauth.bearer_header(localauth.read_secret(db))
    st, body, _ = req(port, "GET", "/api/csrf", auth)
    assert st == 200 and json.loads(body)["token"] == httpguard.CSRF_TOKEN
    assert req(port, "GET", "/api/status", auth)[0] == 200
    assert req(port, "POST", "/api/settings", {**auth, "Content-Type": "application/json"}, b"{}")[0] == 200
    assert req(port, "GET", "/api/status", {"Authorization": "Bearer " + "x" * 43})[0] == 401
    assert req(port, "POST", "/api/settings", {**auth, "Content-Type": "application/json", "Origin": "null"}, b"{}")[0] == 403


def test_one_time_link_signs_the_browser_in_once(live):
    db, port = live
    secret = localauth.read_secret(db)
    url = localauth.login_url(secret, port)
    path = url.split(f":{port}", 1)[1]
    st, _, hdr = req(port, "GET", path)
    assert st == 303 and hdr["location"] == "/" and hdr["cache-control"] == "no-store"
    cookie = hdr["set-cookie"]
    assert "HttpOnly" in cookie and "SameSite=Strict" in cookie and cookie.startswith(localauth.cookie_name(port) + "=")
    jar = {"Cookie": cookie.split(";")[0]}
    assert req(port, "GET", "/api/status", jar)[0] == 200              # the signed-in dashboard reads
    st, body, _ = req(port, "GET", "/api/csrf", jar)
    tok = json.loads(body)["token"]
    # CSRF stays on top for cookie clients: no page token, or a cross-site page -> refused
    assert req(port, "POST", "/api/settings", {**jar, "Content-Type": "application/json"}, b"{}")[0] == 403
    assert req(port, "POST", "/api/settings", {**jar, "Content-Type": "application/json", httpguard.CSRF_HEADER: tok,
                                               "Origin": "https://evil.example"}, b"{}")[0] == 403
    assert req(port, "POST", "/api/settings", {**jar, "Content-Type": "application/json",
                                               httpguard.CSRF_HEADER: tok}, b"{}")[0] == 200
    assert req(port, "GET", "/api/profile?path=/api/status", jar)[0] == 403   # costly GETs need the token too
    assert req(port, "GET", path)[0] == 403                             # the same link again: used up
    st, _, hdr = req(port, "GET", path, jar)                            # ... unless already signed in (restored tab)
    assert st == 303 and "set-cookie" not in hdr
    wrong_port = {"Cookie": f"{localauth.cookie_name(port + 1)}={localauth.session_value(secret)}"}
    assert req(port, "GET", "/api/status", wrong_port)[0] == 401        # another copy's cookie name


def test_links_expire_and_cannot_be_forged():
    a = localauth.LocalAuth("s" * 43)
    now = 1_000_000.0
    t = localauth.make_ticket("s" * 43, now)
    assert not a.redeem(t, now + localauth.TICKET_TTL_S + 1)            # expired
    assert a.redeem(t, now + 1) and not a.redeem(t, now + 2)            # once
    assert not a.redeem(localauth.make_ticket("o" * 43, now), now)      # another install's secret
    exp, nonce, sig = localauth.make_ticket("s" * 43, now).split(".")
    assert not a.redeem(f"{int(exp) + 999}.{nonce}.{sig}", now)         # a stretched expiry breaks the signature
    assert not a.redeem("", now) and not a.redeem("a.b", now) and not a.redeem("x.y.z", now)
    far = localauth.make_ticket("s" * 43, now + 3600)
    assert not a.redeem(far, now)                                       # minted for the far future


def test_sign_in_redirect_stays_on_the_dashboard():
    assert localauth.next_location("t=x&next=/%23/flips") == "/#/flips"
    for bad in ("//evil.example", "https://evil.example/", "/\\evil", "/x", "javascript:alert(1)", "/#/a b"):
        assert localauth.next_location("next=" + bad) == "/", bad


def test_node_and_swift_ticket_format_matches(live):
    """tools/ui_smoke.js (and the Mac app, same recipe in Swift) make tickets the server accepts."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    db, port = live
    key = localauth.secret_path(db)
    js = ("const crypto=require('crypto');const s=require('fs').readFileSync(process.argv[1],'ascii').trim();"
          "const exp=Math.floor(Date.now()/1000)+120,n=crypto.randomBytes(12).toString('hex');"
          "console.log(`${exp}.${n}.${crypto.createHmac('sha256',s).update(`login:${exp}.${n}`).digest('hex')}`)")
    t = subprocess.run([node, "-e", js, str(key)], capture_output=True, text=True, timeout=30).stdout.strip()
    st, _, hdr = req(port, "GET", f"{localauth.LOGIN_PATH}?t={t}")
    assert st == 303 and "set-cookie" in hdr


def test_open_dashboard_command_and_launch_page(live, capsys, monkeypatch):
    db, port = live
    from goldintel import cli
    assert cli.open_dashboard(db, port, print_only=True) == 0
    url = capsys.readouterr().out.strip()
    assert url.startswith(f"http://127.0.0.1:{port}/auth/login?t=")
    assert req(port, "GET", url.split(f":{port}", 1)[1])[0] == 303
    opened = []
    monkeypatch.setattr("webbrowser.open", lambda u: opened.append(u) or True)
    assert cli.open_dashboard(db, port) == 0
    if sys.platform != "win32":                                         # never the link itself on a command line
        assert opened[0].startswith("file://") and opened[0].endswith(localauth.LAUNCH_PAGE)
        page = localauth.secret_path(db).with_name(localauth.LAUNCH_PAGE)
        assert stat.S_IMODE(page.stat().st_mode) == 0o600 and "/auth/login?t=" in page.read_text(encoding="utf-8")
    out = subprocess.run([sys.executable, "-m", "goldintel.api.localauth", "--db", db, "--port", str(port), "--page"],
                         capture_output=True, text=True, timeout=60, cwd=str(ROOT / "core")).stdout.strip()
    assert out.startswith("file://")
    assert cli.open_dashboard(str(Path(db).with_name("elsewhere") / "none.db"), port, True) == 1   # no secret yet


def test_cli_watch_remote_to_this_computer_sends_the_local_secret(live, monkeypatch, tmp_path):
    db, port = live
    from goldintel import cli
    from goldintel.companion import importer
    got = {}
    monkeypatch.setattr(importer, "watch", lambda *a, **k: got.update(k))
    cli.main(["--db", db, "watch", str(tmp_path / "GoldIntel.lua"), "--remote", f"http://127.0.0.1:{port}"])
    assert got["token"] == localauth.read_secret(db)
    cli.main(["--db", db, "watch", str(tmp_path / "GoldIntel.lua"), "--remote", "https://host.example"])
    assert not got["token"]                                             # never the local secret to another host


def test_remote_view_handler_has_no_local_sign_in(tmp_path):
    """The remote (LAN) handler checks its own pairing cookie (api/remote.py); the local sign-in is only for
    the 127.0.0.1 listener, so make_handler(local_only=False) answers as before."""
    from http.server import ThreadingHTTPServer
    app = srvmod.App(str(tmp_path / "r.db"))
    srv = ThreadingHTTPServer(("127.0.0.1", 0), srvmod.make_handler(app, None, local_only=False))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        assert req(srv.server_address[1], "GET", "/api/version")[0] == 200
    finally:
        srv.shutdown()
        srv.server_close()


def test_recovery_page_needs_the_sign_in(tmp_path):
    from goldintel import recovery
    db = str(tmp_path / "gi.db")
    Path(db).write_bytes(b"junk" * 100)
    srv = recovery.make_server(db, "127.0.0.1", 0, {"error": "damaged"})
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        body = b'{"action":"fresh"}'
        assert req(port, "POST", "/api/recovery", {"Content-Type": "application/json"}, body)[0] == 403
        assert Path(db).read_bytes() == b"junk" * 100                    # nothing replaced
        secret = localauth.read_secret(db)
        st, _, hdr = req(port, "GET", localauth.login_url(secret, port).split(f":{port}", 1)[1])
        assert st == 303 and "set-cookie" in hdr                         # the apps' sign-in works here too
    finally:
        srv.shutdown()
        srv.server_close()


# ── GB-103: no raw tracebacks in console.log; old log lines masked ─────────
def test_broken_pipe_on_healthz_and_handler_errors_print_nothing_raw(live, capfd, monkeypatch):
    db, port = live
    real = srvmod.make_handler

    def boom(self, *a, **k):
        raise BrokenPipeError(32, "Broken pipe")
    # the APP-008 case: the prober went away before /healthz was answered
    srv = srvmod.AppServer(("127.0.0.1", 0), real(srvmod.App(db), None))
    handler_cls = srv.RequestHandlerClass
    monkeypatch.setattr(handler_cls, "_send", boom)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        c = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=5)
        c.request("GET", "/healthz")
        try:
            c.getresponse()
        except (http.client.HTTPException, OSError):
            pass
        c.close()
        time.sleep(0.3)
    finally:
        srv.shutdown()
        srv.server_close()
    err = capfd.readouterr().err
    assert "Traceback" not in err and "BrokenPipe" not in err
    # any other error reaching socketserver goes through the (redacting) log, not stderr
    import logging
    records = []

    class H(logging.Handler):
        def emit(self, r):
            records.append(r)
    lg = logging.getLogger("goldintel.api")
    hd = H()
    lg.addHandler(hd)
    saved_propagate, lg.propagate = lg.propagate, False      # only this handler (other tests leave handlers behind)
    try:
        try:
            raise RuntimeError(f"failed in {Path.home()}/secret-place")
        except RuntimeError:
            srvmod.AppServer.handle_error(srv, None, ("127.0.0.1", 1))
    finally:
        lg.removeHandler(hd)
        lg.propagate = saved_propagate
    assert "Traceback" not in capfd.readouterr().err
    assert records and "RuntimeError" in records[-1].getMessage()


def test_old_log_lines_are_masked_at_start(tmp_path, monkeypatch):
    import logging
    from goldintel import logsetup
    logs = tmp_path / "logs"
    logs.mkdir()
    old = "2026-11-01 10:00:00 INFO x: reading /wow/WTF/Account/MYACCOUNT/SavedVariables/GoldIntel.lua\n"
    (logs / "server.log").write_text(old)
    (logs / "server.log.2").write_text(old)
    (logs / "console.log").write_text("Traceback ...\n  File \"/home/alice/Projects/gi/server.py\"\n")
    (logs / "other.txt").write_text("WTF/Account/MYACCOUNT")
    monkeypatch.setenv("HOME", "/home/alice")
    root = logging.getLogger()
    saved, level = root.handlers[:], root.level
    root.handlers = [h for h in root.handlers if type(h).__module__.startswith("_pytest")]
    try:
        h = logsetup.configure(logging.INFO, str(logs / "server.log"))
        h.close()
    finally:
        root.handlers = saved
        root.setLevel(level)
    assert "MYACCOUNT" not in (logs / "server.log").read_text() and "WTF/Account/***" in (logs / "server.log").read_text()
    assert "MYACCOUNT" not in (logs / "server.log.2").read_text()
    assert "/home/alice" not in (logs / "console.log").read_text()
    assert (logs / "other.txt").read_text() == "WTF/Account/MYACCOUNT"      # only the log files


def test_uncaught_thread_exceptions_are_printed_redacted(capfd, monkeypatch):
    import threading as th
    from goldintel import logsetup
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-verysecret12345")
    saved = (sys.excepthook, th.excepthook)
    try:
        logsetup._redacting_hooks()
        t = th.Thread(target=lambda: (_ for _ in ()).throw(RuntimeError("key sk-ant-verysecret12345")))
        t.start()
        t.join()
    finally:
        sys.excepthook, th.excepthook = saved
    err = capfd.readouterr().err
    assert "RuntimeError" in err and "sk-ant-verysecret12345" not in err

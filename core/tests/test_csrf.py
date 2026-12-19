"""GI-005 / GI-084 / GI-027: CSRF, framing and HTTP robustness of the local API (api/httpguard.py).

A matrix of Origin x Sec-Fetch-Site x Content-Type x page token over every POST route. Refused
requests must never reach App.dispatch, so most cases run against a recording stand-in app; a few
run against the real App on the sample database (the SEC-001 curl PoCs)."""
import http.client
import json
import re
import sys
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))

from make_sample_db import build  # noqa: E402

from goldintel.api import httpguard, localauth  # noqa: E402
from goldintel.api.server import App, make_handler  # noqa: E402

TOKEN = httpguard.CSRF_TOKEN


@pytest.fixture(scope="module")
def db(tmp_path_factory):
    return build(str(tmp_path_factory.mktemp("csrf") / "sample.db"))


@pytest.fixture(scope="module")
def post_routes(db):
    """Every POST route of the real App, with sample ids in its path parameters."""
    out = []
    for method, pat, _ in App(db).routes:
        if method == "POST":
            p = pat.pattern if hasattr(pat, "pattern") else str(pat)
            p = re.sub(r"\(\?P<\w+>[^)]*\)", "1", p).lstrip("^").rstrip("$")
            out.append(p.replace("\\", ""))
    assert len(out) > 40 and "/api/hub" in out and "/api/secrets" in out
    return out


class Recorder:
    """Stands in for App: records what reached dispatch."""

    def __init__(self, fail=False):
        self.calls, self.fail = [], fail

    def dispatch(self, method, path, q, body, seen_at=None):
        if self.fail:
            raise RuntimeError("boom secret detail")
        self.calls.append((method, path, body))
        return {"ok": True}


# Local servers need the install's sign-in (GB-042): `send` acts as the signed-in dashboard (session cookie,
# so the CSRF rules still apply) unless a test passes its own Cookie/Authorization or anon=True.
SIGNED_IN: dict[int, str] = {}


def serve(app, token=None, local_only=True):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app, token, local_only=local_only))
    if local_only and not token:
        SIGNED_IN[srv.server_address[1]] = localauth.read_secret(getattr(app, "db_path", None))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


@pytest.fixture
def rec():
    app = Recorder()
    srv = serve(app)
    yield app, srv.server_address[1]
    srv.shutdown()


def send(port, method, path, headers=None, body=b"", raw_headers=None, anon=False):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    c.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
    hdrs = {"Host": f"127.0.0.1:{port}", **(headers or {})}
    if not anon and SIGNED_IN.get(port) and not any(k in hdrs for k in ("Cookie", "Authorization")):
        hdrs.update(localauth.cookie_header(SIGNED_IN[port], port))
    if body and "Content-Length" not in hdrs and not raw_headers:
        hdrs["Content-Length"] = str(len(body))
    for k, v in hdrs.items():
        c.putheader(k, v)
    for k, v in (raw_headers or []):
        c.putheader(k, v)
    c.endheaders(body or None)
    r = c.getresponse()
    data = r.read()
    out = r.status, data, {k.lower(): v for k, v in r.getheaders()}
    c.close()
    return out


def good(port, path):
    ct = "application/octet-stream" if path in httpguard.RAW_BODY_ROUTES else "application/json"
    return {"Origin": f"http://127.0.0.1:{port}", "Sec-Fetch-Site": "same-origin", "Content-Type": ct,
            httpguard.CSRF_HEADER: TOKEN}


BAD_CASES = {
    "origin null": {"Origin": "null"},
    "foreign origin": {"Origin": "https://evil.example"},
    "empty origin": {"Origin": ""},
    "cross-site fetch, no origin": {"Origin": None, "Sec-Fetch-Site": "cross-site"},
    "same-site (other port)": {"Sec-Fetch-Site": "same-site"},
    "text/plain": {"Content-Type": "text/plain"},
    "form post": {"Content-Type": "application/x-www-form-urlencoded"},
    "multipart": {"Content-Type": "multipart/form-data; boundary=x"},
    "no content type": {"Content-Type": None},
    "no page token": {httpguard.CSRF_HEADER: None},
    "wrong page token": {httpguard.CSRF_HEADER: "x" * 43},
    "foreign referer, no origin": {"Origin": None, "Sec-Fetch-Site": None, "Referer": "https://evil.example/a"},
}


@pytest.mark.parametrize("case", sorted(BAD_CASES))
def test_every_post_route_refuses_cross_site_writes(rec, post_routes, case):
    app, port = rec
    for path in post_routes:
        h = {**good(port, path), **BAD_CASES[case]}
        h = {k: v for k, v in h.items() if v is not None}
        status, body, _ = send(port, "POST", path, h, b'{"x":1}')
        assert status == 403, (case, path, status, body)
    assert app.calls == []                      # nothing reached the app


def test_every_post_route_accepts_the_dashboard(rec, post_routes):
    app, port = rec
    for path in post_routes:
        status, body, _ = send(port, "POST", path, good(port, path), b'{"x":1}')
        assert status == 200, (path, body)
    assert len(app.calls) == len(post_routes)


def test_non_browser_client_with_page_token_works(rec):
    # e.g. a script: no Origin, no Sec-Fetch-*; it fetched /api/csrf first
    app, port = rec
    st, body, hdr = send(port, "GET", "/api/csrf")
    tok = json.loads(body)["token"]
    assert st == 200 and tok == TOKEN and hdr["cache-control"] == "no-store"
    st, _, _ = send(port, "POST", "/api/settings", {"Content-Type": "application/json; charset=utf-8",
                                                    httpguard.CSRF_HEADER: tok}, b"{}")
    assert st == 200 and app.calls


def test_json_routes_refuse_octet_stream_and_raw_routes_refuse_text(rec):
    app, port = rec
    h = {**good(port, "/api/settings"), "Content-Type": "application/octet-stream"}
    assert send(port, "POST", "/api/settings", h, b"{}")[0] == 403
    h = {**good(port, "/api/import/savedvariables"), "Content-Type": "text/plain"}
    assert send(port, "POST", "/api/import/savedvariables", h, b"GoldIntelDB = {}")[0] == 403
    h = {**good(port, "/api/import/savedvariables"), "Content-Type": "application/json"}
    assert send(port, "POST", "/api/import/savedvariables", h, b"x")[0] == 200
    assert len(app.calls) == 1


def test_expired_token_is_named_so_the_page_can_retry(rec):
    _, port = rec
    h = {**good(port, "/api/settings"), httpguard.CSRF_HEADER: "old-token-from-before-a-restart"}
    st, body, _ = send(port, "POST", "/api/settings", h, b"{}")
    assert st == 403 and json.loads(body)["code"] == "csrf"


def test_gets_cross_site_refused_and_costly_gets_need_the_token(rec):
    app, port = rec
    assert send(port, "GET", "/api/status")[0] == 200                                 # plain GET: fine
    assert send(port, "GET", "/api/status", {"Sec-Fetch-Site": "same-origin"})[0] == 200
    assert send(port, "GET", "/api/status", {"Sec-Fetch-Site": "cross-site"})[0] == 403  # <img src=...>
    assert send(port, "GET", "/api/status", {"Origin": "null"})[0] == 403
    for path in ("/api/briefing?ai=1", "/api/profile?path=/api/crafting", "/api/app-update"):
        assert send(port, "GET", path)[0] == 403, path
        assert send(port, "GET", path, {httpguard.CSRF_HEADER: TOKEN})[0] == 200, path
    assert send(port, "GET", "/api/briefing")[0] == 200                               # no AI: no token needed


def test_rebinding_host_still_refused(rec):
    _, port = rec
    h = {**good(port, "/api/settings"), "Host": f"evil.example:{port}", "Origin": f"http://evil.example:{port}"}
    assert send(port, "POST", "/api/settings", h, b"{}")[0] == 403


def test_framing_headers_everywhere(rec):
    _, port = rec
    for path in ("/", "/api/status", "/api/nope-404-from-recorder"):
        _, _, hdr = send(port, "GET", path)
        assert hdr["x-frame-options"] == "DENY", path
        assert "frame-ancestors 'none'" in hdr["content-security-policy"], path
        assert hdr["x-content-type-options"] == "nosniff"


# ── header robustness (SEC-012) ─────────────────────────────────────────────
def test_bad_content_length_and_chunked(rec):
    app, port = rec
    h = good(port, "/api/settings")
    assert send(port, "POST", "/api/settings", {**h, "Content-Length": "abc"}, b"{}")[0] == 400
    assert send(port, "POST", "/api/settings", {**h, "Content-Length": "-1"}, b"{}")[0] == 400
    assert send(port, "POST", "/api/settings", {**h, "Content-Length": str(httpguard.MAX_JSON_BODY + 1)})[0] == 413
    assert send(port, "POST", "/api/settings", {**h, "Transfer-Encoding": "chunked"})[0] == 411
    assert app.calls == []


def test_short_body_times_out_instead_of_hanging(monkeypatch):
    import goldintel.api.server as srvmod
    monkeypatch.setattr(srvmod, "HANDLER_TIMEOUT_S", 1)
    app = Recorder()
    srv = serve(app)
    port = srv.server_address[1]
    try:
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        c.putrequest("POST", "/api/settings", skip_host=True)
        for k, v in {**good(port, "/api/settings"), "Host": f"127.0.0.1:{port}", "Content-Length": "100"}.items():
            c.putheader(k, v)
        c.endheaders(b"{}")                     # promises 100 bytes, sends 2
        c.sock.settimeout(10)
        try:
            data = c.sock.recv(100)            # the server gives up after its 1 s timeout
        except OSError:
            data = b""
        assert b"200" not in data[:20]
        assert app.calls == []
    finally:
        srv.shutdown()


def test_non_ascii_authorization_is_401_not_a_crash():
    app = Recorder()
    srv = serve(app, token="t" * 30)
    port = srv.server_address[1]
    try:
        st, _, _ = send(port, "GET", "/api/status", raw_headers=[("Authorization", "Bearer \xe9\xe9".encode("latin-1"))])
        assert st == 401
        st, _, _ = send(port, "GET", "/api/status", {"Authorization": "Bearer " + "t" * 30})
        assert st == 200
    finally:
        srv.shutdown()


def test_bearer_clients_need_no_page_token_but_origin_rules_still_apply():
    app = Recorder()
    srv = serve(app, token="t" * 30)
    port = srv.server_address[1]
    try:   # cli watch --remote: Authorization + application/octet-stream, no Origin, no page token
        auth = {"Authorization": "Bearer " + "t" * 30, "Content-Type": "application/octet-stream"}
        assert send(port, "POST", "/api/import/savedvariables", auth, b"GoldIntelDB = {}")[0] == 200
        assert send(port, "POST", "/api/import/savedvariables", {**auth, "Origin": "null"}, b"x")[0] == 403
        assert send(port, "POST", "/api/settings", {"Content-Type": "application/json"}, b"{}")[0] == 401
    finally:
        srv.shutdown()


def test_500_detail_only_on_the_local_app():
    for local_only, shows in ((True, True), (False, False)):
        app = Recorder(fail=True)
        srv = serve(app, token="t" * 30, local_only=local_only)
        port = srv.server_address[1]
        try:
            st, body, _ = send(port, "GET", "/api/status", {"Authorization": "Bearer " + "t" * 30})
            assert st == 500 and (b"boom secret detail" in body) is shows
        finally:
            srv.shutdown()


# ── the real App: the SEC-001 PoCs ──────────────────────────────────────────
@pytest.fixture
def real(db, monkeypatch):
    monkeypatch.setattr("goldintel.workers.sync.start_background_sync", lambda db: None)
    monkeypatch.setenv("GOLDINTEL_ENV_FILE", str(Path(db).parent / "settings.env"))
    monkeypatch.setenv("GOLDINTEL_NO_KEYCHAIN", "1")
    monkeypatch.delenv("GOLDINTEL_HUB", raising=False)
    app = App(db)
    srv = serve(app)
    yield app, srv.server_address[1]
    srv.shutdown()


def test_sec001_pocs_refused_and_dashboard_works(real):
    app, port = real
    before = app.services().repo.get_setting("ruleset")
    pocs = [("/api/settings", {"Origin": "null", "Content-Type": "text/plain"}, b'{"ruleset":"rp"}'),
            ("/api/hub", {"Origin": "null"}, b'{"repo":"https://attacker.example/feed"}'),
            ("/api/secrets", {"Origin": "null"}, b'{"name":"DISCORD_WEBHOOK_URL","value":"https://attacker.example/hook"}'),
            ("/api/remote", {"Origin": "null", "Content-Type": "text/plain"}, b'{"enabled":true}'),
            ("/api/db-compact", {"Content-Type": "text/plain"}, b"{}"),
            ("/api/settings", {"Origin": "https://evil.example", "Content-Type": "application/json"}, b'{"ruleset":"rp"}')]
    for path, h, body in pocs:
        assert send(port, "POST", path, h, body)[0] == 403, path
    repo = app.services().repo
    assert repo.get_setting("ruleset") == before
    assert str(repo.get_setting("hub.repo") or "").find("attacker") < 0
    env = Path(repo.path).parent / "settings.env"
    assert not env.exists() or "attacker" not in env.read_text()
    # the dashboard (same Origin, JSON, page token) still saves
    st, body, _ = send(port, "POST", "/api/settings", good(port, "/api/settings"), b'{"ruleset":"rp"}')
    assert st == 200, body
    assert app.services().repo.get_setting("ruleset") == "rp"
    send(port, "POST", "/api/settings", good(port, "/api/settings"), json.dumps({"ruleset": before or "pvp"}).encode())


def test_remote_pairing_limit_is_per_device():
    from goldintel.api.remote import RemoteControl as RC
    RC._attempts.clear()
    RC._by_client.clear()
    t = 1000.0
    for _ in range(5):
        assert RC.pair_allowed("10.0.0.9", t)
    assert not RC.pair_allowed("10.0.0.9", t)          # the guesser waits...
    assert RC.pair_allowed("10.0.0.2", t)              # ...the owner's phone doesn't
    RC.pair_succeeded("10.0.0.2")
    for m in range(1, 4):                              # 5 more a minute, until 20 failures in the hour
        for _ in range(5):
            assert RC.pair_allowed("10.0.0.9", t + 60 * m)
    assert not RC.pair_allowed("10.0.0.9", t + 60 * 5)  # locked out for the rest of the hour
    assert RC.pair_allowed("10.0.0.9", t + 3700)
    RC._attempts.clear()
    RC._by_client.clear()


# ── GB-041: one decoded path for the checks and for routing ─────────────────
ENCODED_COSTLY = [("/api/%70rofile?path=/api/status", "/api/profile"), ("/api/%61pp-update", "/api/app-update"),
                  ("/api/%62riefing?ai=1", "/api/briefing"), ("/api/prof%69le?path=/api/status", "/api/profile")]


def test_percent_encoded_costly_gets_still_need_the_token(rec):
    """main_encoded_get.sh: /api/%70rofile used to skip the GI-084 token rule (checked on the raw path,
    routed on the decoded one). Now both see /api/profile."""
    app, port = rec
    for raw, routed in ENCODED_COSTLY:
        n = len(app.calls)
        assert send(port, "GET", raw, {"Sec-Fetch-Site": "same-site"})[0] == 403, raw
        assert len(app.calls) == n                                      # refused before dispatch
        st, _, _ = send(port, "GET", raw, {httpguard.CSRF_HEADER: TOKEN})
        assert st == 200 and app.calls[-1][1] == routed, raw          # the dashboard (with its token) still works


def test_percent_encoded_post_content_type_rule_uses_the_routed_path(rec):
    app, port = rec
    raw = "/api/import/%73avedvariables"                                # a raw-body route, encoded
    h = {**good(port, "/api/import/savedvariables"), "Content-Type": "text/plain"}
    assert send(port, "POST", raw, h, b"x")[0] == 403
    h["Content-Type"] = "application/octet-stream"
    assert send(port, "POST", raw, h, b"x")[0] == 200 and app.calls[-1][1] == "/api/import/savedvariables"


def test_paths_that_decode_to_control_characters_or_bad_utf8_are_refused(rec):
    app, port = rec
    for raw in ("/api/sta%00tus", "/api/status%0a", "/api/%ff%fe", "/%00"):
        assert send(port, "GET", raw)[0] == 400, raw
    assert app.calls == []
    assert httpguard.request_path("/api/%70rofile") == "/api/profile"
    assert httpguard.request_path("/api/%2570rofile") == "/api/%70rofile"   # decoded once: routes nowhere


# ── static files load fast (loading pass): revalidated, gzipped, still framed ─────────────────────────────
def test_static_script_revalidates_with_304_and_comes_gzipped(rec):
    import gzip as _gz
    _, port = rec
    st, body, hdr = send(port, "GET", "/app.js")
    assert st == 200 and len(body) > 100_000 and hdr["cache-control"] == "no-cache" and hdr["etag"].startswith('"')
    st2, body2, hdr2 = send(port, "GET", "/app.js", {"If-None-Match": hdr["etag"]})
    assert st2 == 304 and body2 == b"" and hdr2["x-frame-options"] == "DENY"
    st3, body3, hdr3 = send(port, "GET", "/app.js", {"Accept-Encoding": "gzip, deflate"})
    assert st3 == 200 and hdr3["content-encoding"] == "gzip" and hdr3["vary"] == "Accept-Encoding"
    assert _gz.decompress(body3) == body and len(body3) < len(body) // 2
    assert "frame-ancestors 'none'" in hdr3["content-security-policy"]
    st4, _, _ = send(port, "GET", "/app.js", {"If-None-Match": '"stale"'})
    assert st4 == 200

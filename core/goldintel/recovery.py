"""Recovery mode (GI-020): the database can't be opened, so instead of crashing (and being restarted
every 10 s by launchd) the app serves one page on its usual address: what's wrong, the backups, and
two choices, "Restore this backup" and "Start fresh" (the damaged file is kept, renamed). After
either, the normal app starts in the same process.

Standard library only and independent of the rest of the app (which may be what can't start).
"""
from __future__ import annotations

import html
import json
import logging
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import backup

log = logging.getLogger("goldintel.recovery")
LOCAL = ("127.0.0.1", "localhost", "::1")

PAGE = """<!doctype html><html><head><meta charset="utf-8"><title>Gold Intel: recovery</title>
<style>body{{font:15px/1.5 -apple-system,Segoe UI,sans-serif;max-width:760px;margin:40px auto;padding:0 16px;color:#222}}
h1{{font-size:22px}} .err{{background:#fde8e8;border:1px solid #f5b5b5;padding:10px;border-radius:6px}}
table{{border-collapse:collapse;width:100%;margin:12px 0}} td,th{{padding:6px;border-bottom:1px solid #ddd;text-align:left}}
button{{padding:6px 12px;cursor:pointer}} .note{{color:#666;font-size:13px}}</style></head><body>
<h1>{title}</h1>
<p class="err">{error}</p>
<p>Nothing has been changed or deleted. Choose what to do:</p>{extra}
<h2>Restore a backup</h2>{table}
<h2>Start fresh</h2>
<p>Starts with an empty database. The damaged file is kept beside it (renamed <code>…damaged-&lt;time&gt;</code>), so nothing is lost.</p>
<button id="fresh">Start fresh</button>
<p id="msg" class="note"></p>
<p class="note">Database: <code>{db}</code><br>Backups: <code>{dir}</code></p>
<script>
async function act(body, label) {{
  if (!confirm(label)) return;
  document.getElementById("msg").textContent = "Working…";
  const r = await fetch("/api/recovery", {{method: "POST", headers: {{"Content-Type": "application/json"}}, body: JSON.stringify(body)}});
  const d = await r.json().catch(() => ({{}}));
  if (!r.ok) {{ document.getElementById("msg").textContent = d.error || "Failed"; return; }}
  document.getElementById("msg").textContent = "Done. Starting Gold Intel…";
  for (let i = 0; i < 120; i++) {{
    await new Promise((ok) => setTimeout(ok, 1000));
    try {{ const h = await fetch("/healthz", {{cache: "no-store"}}).then((x) => x.json()); if (!h.recovery) {{ location.href = "/"; return; }} }} catch (e) {{}}
  }}
}}
const retry = document.getElementById("retry");
if (retry) retry.onclick = () => act({{action: "retry"}}, "Try the update again (with a backup)?");
const cont = document.getElementById("continue");
if (cont) cont.onclick = () => act({{action: "continue"}}, "Update the database WITHOUT a backup? If the update goes wrong there is no copy to go back to.");
document.getElementById("fresh").onclick = () => act({{action: "fresh"}}, "Start with an empty database? The damaged file is kept, renamed.");
document.querySelectorAll("button[data-name]").forEach((b) => b.onclick = () =>
  act({{action: "restore", name: b.dataset.name}}, "Restore " + b.dataset.name + "? Changes since that backup are lost (the current file is kept, renamed)."));
</script></body></html>"""


def page(db_path: str, problem: dict) -> bytes:
    rows = backup.list_backups(db_path)
    if rows:
        table = "<table><tr><th>Backup</th><th>Made</th><th>Size</th><th></th></tr>" + "".join(
            f"<tr><td>{html.escape(b['name'])}</td><td>{html.escape(b['reason'])}</td><td>{b['mb']} MB</td>"
            f"<td><button data-name=\"{html.escape(b['name'], quote=True)}\">Restore</button></td></tr>" for b in rows) + "</table>"
    else:
        table = "<p>No backups found.</p>"
    extra, title = "", "Gold Intel can't open its database"
    if problem.get("kind") == "migration_blocked":
        title = "Gold Intel needs to update its database, but can't make a backup first"
        extra = ("<h2>Free disk space</h2><p>Free some disk space (old backups are in the folder below and can be "
                 "deleted), then press Try again.</p><button id=\"retry\">Try again</button><h2>Update without a backup</h2><p>Not recommended: if the "
                 "update goes wrong there is no copy to go back to.</p><button id=\"continue\">Update without a "
                 "backup</button>")
    elif problem.get("kind") == "migration_failed":
        title = "Gold Intel couldn't update its database"
    return PAGE.format(error=html.escape(problem.get("error") or "unknown problem"), table=table, extra=extra, title=title,
                       db=html.escape(str(db_path)), dir=html.escape(str(backup.backup_dir(db_path)))).encode()


def make_server(db_path: str, host: str, port: int, problem: dict, token: str | None = None) -> ThreadingHTTPServer:
    state = {"resolved": False, "problem": problem}
    local = host in LOCAL
    from .api import localauth
    # the same local sign-in as the app (GB-042): restoring or replacing the database needs it
    auth = localauth.LocalAuth.for_db(db_path) if local and not token else None

    class Handler(BaseHTTPRequestHandler):
        server_version = "GoldIntel-recovery"

        def log_message(self, fmt, *args):
            log.info("%s %s", self.command, urllib.parse.urlsplit(self.path).path)

        def _send(self, status: int, body: bytes, ctype: str = "application/json") -> None:
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.end_headers()
            self.wfile.write(body)

        def _host_ok(self) -> bool:
            h = (self.headers.get("Host") or "").lower()
            return not local or h.rsplit(":", 1)[0].strip("[]") in LOCAL

        def do_GET(self):  # noqa: N802
            path = urllib.parse.urlsplit(self.path).path
            if path == "/healthz":
                return self._send(200, b'{"ok":true,"recovery":true}')
            if not self._host_ok():
                return self._send(403, b'{"error":"refused"}')
            if path == localauth.LOGIN_PATH and auth is not None:
                q = urllib.parse.urlsplit(self.path).query
                port = self.server.server_address[1]
                if auth.redeem(localauth.ticket_from_query(q)) or auth.cookie_ok(self.headers, port):
                    self.send_response(303)
                    self.send_header("Location", "/")
                    self.send_header("Set-Cookie", auth.set_cookie(port))
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return None
                return self._send(403, localauth.LOGIN_FAILED_PAGE.encode(), "text/html; charset=utf-8")
            if path.startswith("/api/"):
                return self._send(503, json.dumps({"error": "recovery mode: " + (problem.get("error") or ""),
                                                   "recovery": True}).encode())
            return self._send(200, page(db_path, problem), "text/html; charset=utf-8")

        def do_POST(self):  # noqa: N802
            path = urllib.parse.urlsplit(self.path).path
            origin = self.headers.get("Origin")
            host = (self.headers.get("Host") or "").lower()
            if (not self._host_ok() or path != "/api/recovery" or origin == "null"
                    or (origin and urllib.parse.urlsplit(origin).netloc.lower() != host)
                    or (self.headers.get("Content-Type") or "").split(";")[0].strip() != "application/json"
                    or (token and self.headers.get("Authorization") != f"Bearer {token}")
                    or (auth is not None and not auth.authorised(self.headers, self.server.server_address[1]))):
                return self._send(403, b'{"error":"refused (open Gold Intel from its app to sign in)"}')
            n = min(int(self.headers.get("Content-Length") or 0), 4096)
            try:
                req = json.loads(self.rfile.read(n) or b"{}")
            except ValueError:
                return self._send(400, b'{"error":"invalid JSON"}')
            if state["resolved"]:
                return self._send(409, b'{"error":"already done; Gold Intel is starting"}')
            try:
                if req.get("action") == "restore":
                    res = backup.restore_backup(db_path, str(req.get("name") or ""))
                elif req.get("action") == "fresh":
                    res = backup.start_fresh(db_path)
                elif req.get("action") == "continue" and problem.get("can_continue"):
                    backup.allow_unprotected_migrate(db_path)       # GB-093: the user chose it, explicitly
                    res = {"state": "ok", "continue": True}
                elif req.get("action") == "retry" and problem.get("can_continue"):
                    res = {"state": "ok", "retry": True}
                else:
                    return self._send(400, b'{"error":"action must be restore or fresh"}')
            except (ValueError, OSError) as e:
                return self._send(409, json.dumps({"error": str(e)}).encode())
            bad = backup.startup_check(db_path)
            if bad:
                return self._send(409, json.dumps({"error": "still can't open it: " + bad["error"]}).encode())
            state["resolved"] = True
            self._send(200, json.dumps(res).encode())
            threading.Thread(target=self.server.shutdown, daemon=True).start()

    srv = ThreadingHTTPServer((host, port), Handler)
    srv.recovery_state = state            # type: ignore[attr-defined]
    return srv


def run(db_path: str, host: str, port: int, problem: dict, token: str | None = None) -> bool:
    """Serve the recovery page until the user picks restore or start fresh. True when resolved."""
    log.error("database problem, starting in recovery mode: %s", problem.get("error"))
    srv = make_server(db_path, host, port, problem, token)
    print(f"Gold Intel recovery page: http://{host}:{port}/  ({problem.get('error')})")
    try:
        srv.serve_forever()
    finally:
        srv.server_close()
    return bool(srv.recovery_state["resolved"])       # type: ignore[attr-defined]

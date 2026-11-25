"""Read-only remote view: open the dashboard on a phone or tablet on your home network.

Off by default. When turned on in Settings, a second listener (port 8766, GOLDINTEL_REMOTE_PORT) serves
the dashboard to your local network. A device pairs once with a 6-digit PIN shown in Settings and then
gets a long random cookie. Remote devices can only READ: every POST is refused (except pairing), as are
API keys/settings endpoints. Turning it off (or making a new PIN) unpairs every device.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import secrets
import socket
import threading
import time
import urllib.parse
from http.server import ThreadingHTTPServer

log = logging.getLogger("goldintel.remote")
PORT = int(os.environ.get("GOLDINTEL_REMOTE_PORT", "8766"))
BLOCKED_GET = ("/api/secrets", "/api/alert-settings", "/api/advisor")
PAIR_PAGE = """<!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Gold Intel</title><style>body{background:#0d0f13;color:#e6e8ee;font:16px -apple-system,system-ui;display:flex;
align-items:center;justify-content:center;height:100vh;margin:0}form{text-align:center}input{font-size:28px;width:7em;
text-align:center;letter-spacing:.3em;padding:8px;border-radius:8px;border:1px solid #444;background:#151922;color:#fff}
button{margin-top:14px;font-size:16px;padding:8px 22px;border-radius:8px;border:0;background:#d4af37;color:#111}
h1{color:#d4af37;font-size:22px}p{color:#8a93a6}</style></head><body><form method="post" action="/remote/pair">
<h1>Gold Intel</h1><p>Enter the PIN shown on your Mac<br>(Settings → Remote view)</p>
<input name="pin" inputmode="numeric" maxlength="6" autofocus><br><button>Pair this device</button>%s</form></body></html>"""


def lan_ip() -> str | None:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))          # no packet is sent; picks the outgoing interface
            return s.getsockname()[0]
    except OSError:
        return None


def _h(pin: str) -> str:
    return hashlib.sha256(("goldintel-remote:" + pin).encode()).hexdigest()


class RemoteControl:
    """State lives in user_setting 'remote' = {enabled, pin_hash, tokens:[sha256...]}"""
    server: ThreadingHTTPServer | None = None
    _attempts: list[float] = []

    def __init__(self, app, make_handler) -> None:
        self.app, self.make_handler = app, make_handler

    def cfg(self, repo) -> dict:
        return repo.get_setting("remote") or {"enabled": False}

    def status(self, repo) -> dict:
        c = self.cfg(repo)
        ip = lan_ip()
        return {"enabled": bool(c.get("enabled")), "running": RemoteControl.server is not None,
                "url": f"http://{ip}:{PORT}/" if ip else None, "paired_devices": len(c.get("tokens") or []),
                "port": PORT}

    def enable(self, repo, on: bool) -> dict:
        c = self.cfg(repo)
        pin = None
        if on and not c.get("enabled"):
            pin = f"{secrets.randbelow(10**6):06d}"
            c = {"enabled": True, "pin_hash": _h(pin), "tokens": []}
        elif not on:
            c = {"enabled": False}
        repo.set_setting("remote", c)
        self.apply(repo)
        return {**self.status(repo), "pin": pin}

    def new_pin(self, repo) -> dict:
        c = self.cfg(repo)
        if not c.get("enabled"):
            raise ValueError("turn the remote view on first")
        pin = f"{secrets.randbelow(10**6):06d}"
        c.update(pin_hash=_h(pin), tokens=[])
        repo.set_setting("remote", c)
        return {**self.status(repo), "pin": pin}

    def apply(self, repo) -> None:
        on = bool(self.cfg(repo).get("enabled"))
        if on and RemoteControl.server is None:
            try:
                RemoteControl.server = ThreadingHTTPServer(("0.0.0.0", PORT), self.handler())
            except OSError as e:
                log.error("remote view could not start on port %s: %s", PORT, e)
                return
            threading.Thread(target=RemoteControl.server.serve_forever, name="goldintel-remote", daemon=True).start()
            log.info("remote view on port %s", PORT)
        elif not on and RemoteControl.server is not None:
            srv, RemoteControl.server = RemoteControl.server, None
            threading.Thread(target=srv.shutdown, daemon=True).start()

    def handler(self):
        base = self.make_handler(self.app, None, local_only=False)
        rc = self

        class Remote(base):
            def _cookie_ok(self) -> bool:
                c = rc.cfg(rc.app.services().repo)
                raw = self.headers.get("Cookie") or ""
                for part in raw.split(";"):
                    k, _, v = part.strip().partition("=")
                    if k == "gi_remote" and v:
                        hv = hashlib.sha256(v.encode()).hexdigest()
                        return any(hmac.compare_digest(hv, t) for t in c.get("tokens") or [])
                return False

            def _page(self, status, html: str, headers: dict | None = None):
                body = html.encode()
                self.send_response(status)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                for k, v in (headers or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):  # noqa: N802
                if not rc.cfg(rc.app.services().repo).get("enabled"):
                    return self._send(404, b"not found", "text/plain")
                path = urllib.parse.urlsplit(self.path).path
                if not self._cookie_ok():
                    return self._page(200, PAIR_PAGE % "")
                if path.startswith(BLOCKED_GET):
                    return self._send(403, b'{"error":"not available in the read-only remote view"}')
                self._handle("GET")

            def do_POST(self):  # noqa: N802
                repo = rc.app.services().repo
                c = rc.cfg(repo)
                if urllib.parse.urlsplit(self.path).path != "/remote/pair" or not c.get("enabled"):
                    return self._send(403, b'{"error":"the remote view is read-only"}')
                now = time.monotonic()
                RemoteControl._attempts[:] = [t for t in RemoteControl._attempts if now - t < 60]
                if len(RemoteControl._attempts) >= 5:
                    return self._page(429, PAIR_PAGE % "<p>Too many attempts. Wait a minute.</p>")
                RemoteControl._attempts.append(now)
                n = min(int(self.headers.get("Content-Length") or 0), 200)
                form = urllib.parse.parse_qs(self.rfile.read(n).decode("utf-8", "replace"))
                pin = (form.get("pin") or [""])[0].strip()
                if not (pin.isdigit() and hmac.compare_digest(_h(pin), c.get("pin_hash") or "")):
                    return self._page(401, PAIR_PAGE % "<p>Wrong PIN.</p>")
                token = secrets.token_urlsafe(32)
                c.setdefault("tokens", []).append(hashlib.sha256(token.encode()).hexdigest())
                c["tokens"] = c["tokens"][-10:]
                repo.set_setting("remote", c)
                self._page(303, "", {"Location": "/", "Set-Cookie":
                                     f"gi_remote={token}; Max-Age=31536000; Path=/; HttpOnly; SameSite=Strict"})

        return Remote

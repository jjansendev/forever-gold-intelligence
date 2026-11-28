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

from .httpguard import SECURITY_HEADERS

log = logging.getLogger("goldintel.remote")
PORT = int(os.environ.get("GOLDINTEL_REMOTE_PORT", "8766"))
BLOCKED_GET = ("/api/secrets", "/api/alert-settings", "/api/advisor", "/api/csrf")
# pairing attempts: per device (IP) 5 a minute and 20 failures an hour before a 1 h lockout, so a
# guesser on the network can neither brute-force the PIN quickly nor lock the owner out; plus a
# ceiling for everyone together
PER_CLIENT_PER_MIN, PER_CLIENT_FAILS_PER_H, ALL_PER_MIN = 5, 20, 30
PLAIN_HTTP_WARNING = ("Plain HTTP: anyone on the same network can see what the remote view shows. "
                      "Use it only on a home network you trust, and turn it off when you're done.")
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
    _attempts: list[float] = []                       # everyone, last minute
    _by_client: dict[str, list[tuple[float, bool]]] = {}   # ip -> (time, failed) for the last hour
    _lock = threading.Lock()

    @classmethod
    def pair_allowed(cls, ip: str, now: float) -> bool:
        """Record a pairing attempt from `ip`; False when it's over a limit (the attempt isn't counted)."""
        with cls._lock:
            cls._attempts[:] = [t for t in cls._attempts if now - t < 60]
            mine = cls._by_client.get(ip, [])
            mine = [(t, f) for t, f in mine if now - t < 3600]
            cls._by_client[ip] = mine
            if len(cls._by_client) > 1000:            # forget the oldest devices first
                for k in sorted(cls._by_client, key=lambda k: max((t for t, _ in cls._by_client[k]), default=0))[:500]:
                    cls._by_client.pop(k, None)
            if (len(cls._attempts) >= ALL_PER_MIN or sum(1 for t, _ in mine if now - t < 60) >= PER_CLIENT_PER_MIN
                    or sum(1 for _, f in mine if f) >= PER_CLIENT_FAILS_PER_H):
                return False
            cls._attempts.append(now)
            mine.append((now, True))                  # counted as a failure until it succeeds
            return True

    @classmethod
    def pair_succeeded(cls, ip: str) -> None:
        with cls._lock:
            cls._by_client.pop(ip, None)

    def __init__(self, app, make_handler) -> None:
        self.app, self.make_handler = app, make_handler

    def cfg(self, repo) -> dict:
        return repo.get_setting("remote") or {"enabled": False}

    def status(self, repo) -> dict:
        c = self.cfg(repo)
        ip = lan_ip()
        return {"enabled": bool(c.get("enabled")), "running": RemoteControl.server is not None,
                "url": f"http://{ip}:{PORT}/" if ip else None, "paired_devices": len(c.get("tokens") or []),
                "port": PORT, "warning": PLAIN_HTTP_WARNING}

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
                for k, v in (*SECURITY_HEADERS, *(headers or {}).items()):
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
                ip = self.client_address[0] if self.client_address else "?"
                if not RemoteControl.pair_allowed(ip, time.monotonic()):
                    return self._page(429, PAIR_PAGE % "<p>Too many attempts from this device. Wait a while.</p>")
                try:
                    n = min(int(self.headers.get("Content-Length") or 0), 200)
                except ValueError:
                    n = 0
                n = max(n, 0)
                form = urllib.parse.parse_qs(self.rfile.read(n).decode("utf-8", "replace"))
                pin = (form.get("pin") or [""])[0].strip()
                if not (pin.isdigit() and hmac.compare_digest(_h(pin), c.get("pin_hash") or "")):
                    return self._page(401, PAIR_PAGE % "<p>Wrong PIN.</p>")
                RemoteControl.pair_succeeded(ip)
                token = secrets.token_urlsafe(32)
                c.setdefault("tokens", []).append(hashlib.sha256(token.encode()).hexdigest())
                c["tokens"] = c["tokens"][-10:]
                repo.set_setting("remote", c)
                self._page(303, "", {"Location": "/", "Set-Cookie":
                                     f"gi_remote={token}; Max-Age=31536000; Path=/; HttpOnly; SameSite=Strict"})

        return Remote

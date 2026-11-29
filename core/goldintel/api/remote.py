"""Read-only remote view: open the dashboard on a phone or tablet on your home network.

Off by default. When turned on in Settings, a second listener (port 8766, GOLDINTEL_REMOTE_PORT) serves
the dashboard to your local network. A device pairs once with an 8-digit PIN shown in Settings and then
gets a long random cookie. Remote devices can only READ: every POST is refused (except pairing), as are
API keys/settings endpoints. Turning it off (or making a new PIN) unpairs every device.

Hardening (GI-027):
  * the listener binds the computer's LAN address only (not 0.0.0.0), and only when that address is a
    private one (192.168.x, 10.x, 172.16-31.x, link-local); GOLDINTEL_REMOTE_BIND overrides the address
    (e.g. 0.0.0.0 to listen everywhere, at your own risk). Requests from public addresses are refused;
  * the PIN expires GOLDINTEL_REMOTE_PIN_MINUTES (default 10) after it is shown; "New PIN" makes another;
    devices paired before it expired stay paired (a new PIN unpairs all of them);
  * pairing is limited per device and overall (below);
  * plain HTTP, no TLS: see PLAIN_HTTP_WARNING; use it only on a home network you trust.
"""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import logging
import os
import secrets
import socket
import threading
import time
import urllib.parse
from http.server import ThreadingHTTPServer

from .httpguard import SECURITY_HEADERS, request_path

log = logging.getLogger("goldintel.remote")
PORT = int(os.environ.get("GOLDINTEL_REMOTE_PORT", "8766"))
PIN_DIGITS = 8
try:
    PIN_TTL_S = max(60.0, float(os.environ.get("GOLDINTEL_REMOTE_PIN_MINUTES", "10")) * 60)
except ValueError:
    PIN_TTL_S = 600.0
BLOCKED_GET = ("/api/secrets", "/api/alert-settings", "/api/advisor", "/api/csrf")
# pairing attempts: per device (IP) 5 a minute and 20 failures an hour before a 1 h lockout, so a
# guesser on the network can neither brute-force the PIN quickly nor lock the owner out; plus a
# ceiling for everyone together
PER_CLIENT_PER_MIN, PER_CLIENT_FAILS_PER_H, ALL_PER_MIN = 5, 20, 30
# GB-106: a device with no failed attempt in the last hour may still try when the shared budget is used up
# (a few LAN devices guessing can't lock the owner's phone out), up to this many extra a minute; and
# "New PIN" in Settings clears every limit.
NEW_DEVICE_RESERVE_PER_MIN = 10
CFG_TTL_S = 5.0                 # the remote config is cached: a request is checked before any database work
PLAIN_HTTP_WARNING = ("Plain HTTP: anyone on the same network can see what the remote view shows. "
                      "Use it only on a home network you trust, and turn it off when you're done.")
PAIR_PAGE = """<!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Gold Intel</title><style>body{background:#0d0f13;color:#e6e8ee;font:16px -apple-system,system-ui;display:flex;
align-items:center;justify-content:center;height:100vh;margin:0}form{text-align:center}input{font-size:28px;width:7em;
text-align:center;letter-spacing:.3em;padding:8px;border-radius:8px;border:1px solid #444;background:#151922;color:#fff}
button{margin-top:14px;font-size:16px;padding:8px 22px;border-radius:8px;border:0;background:#d4af37;color:#111}
h1{color:#d4af37;font-size:22px}p{color:#8a93a6}</style></head><body><form method="post" action="/remote/pair">
<h1>Gold Intel</h1><p>Enter the PIN shown on your Mac<br>(Settings → Remote view)</p>
<input name="pin" inputmode="numeric" maxlength="8" autofocus><br><button>Pair this device</button>%s</form></body></html>"""


def lan_ip() -> str | None:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))          # no packet is sent; picks the outgoing interface
            return s.getsockname()[0]
    except OSError:
        return None


def private_address(ip: str | None) -> bool:
    """Loopback, RFC 1918, link-local or unique-local: an address that is not reachable from the internet."""
    try:
        a = ipaddress.ip_address((ip or "").split("%")[0])
    except ValueError:
        return False
    if a.version == 6 and a.ipv4_mapped:
        a = a.ipv4_mapped
    return a.is_private or a.is_loopback or a.is_link_local


def bind_address() -> str | None:
    """Where the remote view listens: GOLDINTEL_REMOTE_BIND, else the LAN address when it's private."""
    forced = os.environ.get("GOLDINTEL_REMOTE_BIND", "").strip()
    if forced:
        return forced
    ip = lan_ip()
    return ip if ip and private_address(ip) else None


def new_pin() -> str:
    return f"{secrets.randbelow(10 ** PIN_DIGITS):0{PIN_DIGITS}d}"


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
            fresh = not any(f for _, f in mine)              # no failed attempt from this device lately
            budget = ALL_PER_MIN + (NEW_DEVICE_RESERVE_PER_MIN if fresh else 0)
            if (len(cls._attempts) >= budget or sum(1 for t, _ in mine if now - t < 60) >= PER_CLIENT_PER_MIN
                    or sum(1 for _, f in mine if f) >= PER_CLIENT_FAILS_PER_H):
                return False
            cls._attempts.append(now)
            mine.append((now, True))                  # counted as a failure until it succeeds
            return True

    @classmethod
    def pair_succeeded(cls, ip: str) -> None:
        with cls._lock:
            cls._by_client.pop(ip, None)

    @classmethod
    def reset_limits(cls) -> None:
        """The owner made a new PIN (or turned the view on): start every device's count afresh (GB-106)."""
        with cls._lock:
            cls._attempts.clear()
            cls._by_client.clear()

    def __init__(self, app, make_handler) -> None:
        self.app, self.make_handler = app, make_handler
        self._cfg_cache: tuple[float, dict] | None = None

    def cfg(self, repo) -> dict:
        c = repo.get_setting("remote") or {"enabled": False}
        self._cfg_cache = (time.monotonic(), c)
        return c

    def cached_cfg(self) -> dict:
        """The remote config without a database read when it was read in the last CFG_TTL_S (GB-105):
        unauthenticated LAN requests are answered before any connection is opened."""
        hit = self._cfg_cache
        if hit is not None and time.monotonic() - hit[0] < CFG_TTL_S:
            return hit[1]
        return self.cfg(self.app.services().repo)

    def _save(self, repo, c: dict) -> None:
        repo.set_setting("remote", c)
        self._cfg_cache = (time.monotonic(), c)

    def status(self, repo) -> dict:
        c = self.cfg(repo)
        srv = RemoteControl.server
        addr = srv.server_address[0] if srv is not None else bind_address()
        ip = addr.decode() if isinstance(addr, bytes) else addr
        if ip in ("0.0.0.0", "::", None):
            ip = lan_ip()
        exp = c.get("pin_expires")
        return {"enabled": bool(c.get("enabled")), "running": srv is not None,
                "url": f"http://{ip}:{PORT}/" if ip else None, "paired_devices": len(c.get("tokens") or []),
                "port": PORT, "warning": PLAIN_HTTP_WARNING,
                "pin_expires_at": int(exp * 1000) if exp else None,
                "pin_active": bool(exp and exp > time.time()),
                "bind_note": (None if bind_address() else
                              "No private network address found: the remote view only listens on a home/LAN network.")}

    def _fresh_pin(self, c: dict) -> str:
        pin = new_pin()
        c.update(pin_hash=_h(pin), pin_expires=time.time() + PIN_TTL_S)
        return pin

    def enable(self, repo, on: bool) -> dict:
        c = self.cfg(repo)
        pin = None
        if on and not c.get("enabled"):
            c = {"enabled": True, "tokens": []}
            pin = self._fresh_pin(c)
        elif not on:
            c = {"enabled": False}
        if pin:
            RemoteControl.reset_limits()
        self._save(repo, c)
        self.apply(repo)
        return {**self.status(repo), "pin": pin}

    def new_pin(self, repo) -> dict:
        c = self.cfg(repo)
        if not c.get("enabled"):
            raise ValueError("turn the remote view on first")
        pin = self._fresh_pin(c)
        c["tokens"] = []
        self._save(repo, c)
        RemoteControl.reset_limits()
        return {**self.status(repo), "pin": pin}

    def apply(self, repo) -> None:
        on = bool(self.cfg(repo).get("enabled"))
        if on and RemoteControl.server is None:
            host = bind_address()
            if host is None:
                log.warning("remote view not started: no private (home network) address on this computer")
                return
            try:
                RemoteControl.server = ThreadingHTTPServer((host, PORT), self.handler())
            except OSError as e:
                log.error("remote view could not start on %s:%s: %s", host, PORT, e)
                return
            threading.Thread(target=RemoteControl.server.serve_forever, name="goldintel-remote", daemon=True).start()
            log.info("remote view on %s:%s (LAN only)", host, PORT)
        elif not on and RemoteControl.server is not None:
            srv, RemoteControl.server = RemoteControl.server, None
            threading.Thread(target=srv.shutdown, daemon=True).start()

    def handler(self):
        base = self.make_handler(self.app, None, local_only=False)
        rc = self

        class Remote(base):
            def handle(self):
                # This listener is not an AppServer: close this request thread's database connection here,
                # or every LAN request leaves one open (GB-105).
                try:
                    super().handle()
                finally:
                    release = getattr(rc.app, "release_thread", None)
                    if release is not None:
                        release()

            def _cookie_ok(self) -> bool:
                c = rc.cached_cfg()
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

            def _public_client(self) -> bool:
                ip = self.client_address[0] if self.client_address else None
                return not private_address(ip) and not os.environ.get("GOLDINTEL_REMOTE_BIND")

            def do_GET(self):  # noqa: N802
                if self._public_client():
                    return self._send(403, b"the remote view answers only on your home network", "text/plain")
                if not rc.cached_cfg().get("enabled"):
                    return self._send(404, b"not found", "text/plain")
                path = request_path(urllib.parse.urlsplit(self.path).path)   # as routing sees it (GB-041)
                if path is None:
                    return self._send(400, b'{"error":"bad path"}')
                if not self._cookie_ok():
                    return self._page(200, PAIR_PAGE % "")
                if path.startswith(BLOCKED_GET):
                    return self._send(403, b'{"error":"not available in the read-only remote view"}')
                self._handle("GET")

            def do_POST(self):  # noqa: N802
                if urllib.parse.urlsplit(self.path).path != "/remote/pair" or not rc.cached_cfg().get("enabled"):
                    return self._send(403, b'{"error":"the remote view is read-only"}')
                if self._public_client():
                    return self._send(403, b"the remote view answers only on your home network", "text/plain")
                ip = self.client_address[0] if self.client_address else "?"
                if not RemoteControl.pair_allowed(ip, time.monotonic()):
                    return self._page(429, PAIR_PAGE % "<p>Too many attempts. Wait a while, or make a new PIN in "
                                                        "Settings → Remote view on your computer.</p>")
                repo = rc.app.services().repo
                c = rc.cfg(repo)
                try:
                    n = min(int(self.headers.get("Content-Length") or 0), 200)
                except ValueError:
                    n = 0
                n = max(n, 0)
                form = urllib.parse.parse_qs(self.rfile.read(n).decode("utf-8", "replace"))
                pin = (form.get("pin") or [""])[0].strip()
                if not (pin.isdigit() and hmac.compare_digest(_h(pin), c.get("pin_hash") or "")):
                    return self._page(401, PAIR_PAGE % "<p>Wrong PIN.</p>")
                if not (c.get("pin_expires") or 0) > time.time():     # expired, or set before PINs expired
                    return self._page(401, PAIR_PAGE % "<p>This PIN has expired. Make a new one in Settings → "
                                                        "Remote view.</p>")
                RemoteControl.pair_succeeded(ip)
                token = secrets.token_urlsafe(32)
                c.setdefault("tokens", []).append(hashlib.sha256(token.encode()).hexdigest())
                c["tokens"] = c["tokens"][-10:]
                rc._save(repo, c)
                self._page(303, "", {"Location": "/", "Set-Cookie":
                                     f"gi_remote={token}; Max-Age=31536000; Path=/; HttpOnly; SameSite=Strict"})

        return Remote

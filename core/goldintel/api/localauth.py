"""Local authentication for the dashboard API (GB-042 / SEC-002, remediation decision 8).

Without this, any process or other OS user on the computer could reach 127.0.0.1, fetch the page token
from /api/csrf and change everything. Now:

* a per-install secret lives in ``local-auth.key`` beside the database (permissions 600, created on the
  first start; Windows: %LOCALAPPDATA%\\GoldIntel, which only your user can read);
* ``/api/*`` needs either ``Authorization: Bearer <secret>`` (the CLI, ``watch --remote`` to this
  computer, scripts, tests) or the session cookie a browser gets from a one-time sign-in link;
* a one-time link is ``/auth/login?t=<expiry>.<nonce>.<hmac>``: valid for TICKET_TTL_S, usable once. The Mac
  app, the Mac launchers, the Windows launcher and ``goldintel open-dashboard`` make one from the secret
  file and open it; the server answers with an HttpOnly, SameSite=Strict cookie and a redirect to ``/``;
* the CSRF page token stays on top for cookie (browser) clients; Bearer clients don't need it (a browser
  never adds that header by itself);
* ``/healthz``, the sign-in link and the static dashboard files stay open (they reveal nothing).

The ticket is ``HMAC-SHA256(secret, "login:<expiry>.<nonce>")`` in hex, so clients that can read the secret
file (the Mac app in Swift, shell launchers through ``python -m goldintel.api.localauth``) can make one
without talking to the server first. The session cookie is derived from the secret: deleting
``local-auth.key`` (then restarting Gold Intel) signs every browser out.

Standard library only; importing this module must stay cheap (the launchers run it).
"""
from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
import sys
import threading
import time
import urllib.parse
from pathlib import Path

from .. import atomicfile

FILE_NAME = "local-auth.key"
LOGIN_PATH = "/auth/login"
COOKIE_PREFIX = "gi_session_"           # + port: two copies on one computer don't overwrite each other
TICKET_TTL_S = 120
SESSION_MAX_AGE_S = 30 * 86400
MIN_SECRET_LEN = 32
_PROCESS_SECRET = secrets.token_urlsafe(32)   # databases without a folder (":memory:"): this process only


def secret_path(db_path: str | os.PathLike | None) -> Path | None:
    """Where the secret for this database's install lives; None for an in-memory database."""
    if not db_path:
        return None
    s = str(db_path)
    if s == ":memory:" or s.startswith("file:"):
        return None
    return Path(s).expanduser().resolve().parent / FILE_NAME


def _private(p: Path) -> None:
    if os.name == "posix":
        try:
            if p.stat().st_mode & 0o077:
                os.chmod(p, 0o600)
        except OSError:
            pass


def read_secret(db_path) -> str | None:
    """The secret, or None when it doesn't exist yet (the server makes it on start)."""
    p = secret_path(db_path)
    if p is None:
        return _PROCESS_SECRET
    try:
        v = p.read_text(encoding="ascii").strip()
    except (OSError, UnicodeDecodeError):
        return None
    return v if len(v) >= MIN_SECRET_LEN else None


def load_or_create(db_path) -> str:
    """The install's secret; made (0600, never readable by anyone else, even for a moment) when missing."""
    p = secret_path(db_path)
    if p is None:
        return _PROCESS_SECRET
    v = read_secret(db_path)
    if v:
        _private(p)
        return v
    p.parent.mkdir(parents=True, exist_ok=True)
    new = secrets.token_urlsafe(32)
    tmp = p.with_name(f".{p.name}.{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, (new + "\n").encode("ascii"))
        os.fsync(fd)
    finally:
        os.close(fd)
    _private(tmp)
    if read_secret(db_path):                      # another process won the race: use its secret
        tmp.unlink(missing_ok=True)
        return read_secret(db_path) or new
    atomicfile.replace(tmp, p)
    return read_secret(db_path) or new


def _sig(secret: str, msg: str) -> str:
    return hmac.new(secret.encode("utf-8"), msg.encode("utf-8"), hashlib.sha256).hexdigest()


def session_value(secret: str) -> str:
    return _sig(secret, "gi-session-v1")


def cookie_name(port: int | None) -> str:
    return f"{COOKIE_PREFIX}{int(port or 0)}"


def make_ticket(secret: str, now: float | None = None) -> str:
    exp = int(now if now is not None else time.time()) + TICKET_TTL_S
    nonce = secrets.token_hex(12)
    return f"{exp}.{nonce}.{_sig(secret, f'login:{exp}.{nonce}')}"


def login_url(secret: str, port: int = 8765, host: str = "127.0.0.1", now: float | None = None) -> str:
    return f"http://{host}:{int(port)}{LOGIN_PATH}?t={make_ticket(secret, now)}"


def bearer_header(secret: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {secret}"}


def cookie_header(secret: str, port: int) -> dict[str, str]:
    """What a signed-in browser sends (tests use it to act like the dashboard)."""
    return {"Cookie": f"{cookie_name(port)}={session_value(secret)}"}


def _same(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode("latin-1", "replace"), b.encode("latin-1", "replace"))


class LocalAuth:
    """The server side: checks Bearer/cookie and redeems one-time sign-in links."""

    def __init__(self, secret: str) -> None:
        self.secret = secret
        self._session = session_value(secret)
        self._used: dict[str, int] = {}           # nonce -> expiry, so a link works once
        self._lock = threading.Lock()

    @classmethod
    def for_db(cls, db_path) -> "LocalAuth":
        return cls(load_or_create(db_path))

    def bearer_ok(self, headers) -> bool:
        return _same(headers.get("Authorization") or "", f"Bearer {self.secret}")

    def cookie_ok(self, headers, port: int | None) -> bool:
        want = cookie_name(port)
        raws = (headers.get_all("Cookie") or []) if hasattr(headers, "get_all") else [headers.get("Cookie") or ""]
        for raw in raws:
            for part in (raw or "").split(";"):
                k, _, v = part.strip().partition("=")
                if k == want and _same(v.strip(), self._session):
                    return True
        return False

    def authorised(self, headers, port: int | None) -> bool:
        return self.bearer_ok(headers) or self.cookie_ok(headers, port)

    def redeem(self, ticket: str, now: float | None = None) -> bool:
        """True once per valid, unexpired ticket."""
        now = now if now is not None else time.time()
        try:
            exp_s, nonce, sig = (ticket or "").split(".")
            exp = int(exp_s)
        except ValueError:
            return False
        if not (now <= exp <= now + TICKET_TTL_S + 5) or not nonce or len(nonce) > 64:
            return False
        if not _same(sig, _sig(self.secret, f"login:{exp_s}.{nonce}")):
            return False
        with self._lock:
            for k in [k for k, e in self._used.items() if e < now]:
                self._used.pop(k, None)
            if nonce in self._used:
                return False
            self._used[nonce] = exp
        return True

    def set_cookie(self, port: int | None) -> str:
        return (f"{cookie_name(port)}={self._session}; Max-Age={SESSION_MAX_AGE_S}; Path=/; HttpOnly; "
                f"SameSite=Strict")


UNAUTHORISED = {"error": "unauthorised: open the dashboard from the Gold Intel app or launcher "
                         "(or run: python -m goldintel.cli open-dashboard)", "code": "login"}
LOGIN_FAILED_PAGE = """<!doctype html><html><head><meta charset="utf-8"><title>Gold Intel</title></head>
<body style="background:#0d0f13;color:#c9ced8;font:15px -apple-system,system-ui,sans-serif;padding:40px">
<h2 style="color:#d4af37">This sign-in link has expired or was already used</h2>
<p>Open Gold Intel again from the app or launcher, or run <code>python -m goldintel.cli open-dashboard</code>.</p>
</body></html>"""


LAUNCH_PAGE = "open-dashboard.html"


def write_launch_page(db_path, port: int = 8765) -> Path | None:
    """A 0600 page beside the secret that forwards the browser to a fresh one-time link. Launchers open this
    file instead of putting the link on a command line, where other users of a Mac could read it with
    `ps` and use it first. None when there is no secret yet."""
    secret = read_secret(db_path)
    sp = secret_path(db_path)
    if not secret or sp is None:
        return None
    url = login_url(secret, port)
    page = (f'<!doctype html><html><head><meta charset="utf-8"><meta http-equiv="refresh" content="0;url={url}">'
            f'<title>Gold Intel</title></head><body style="background:#0d0f13;color:#8a93a6;font:14px system-ui">'
            f'Opening Gold Intel… <a href="{url}" style="color:#d4af37">continue</a></body></html>')
    out = sp.with_name(LAUNCH_PAGE)
    tmp = out.with_name(f".{LAUNCH_PAGE}.{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(page)
    _private(tmp)
    atomicfile.replace(tmp, out)
    return out


def main(argv: list[str] | None = None) -> int:
    """`python -m goldintel.api.localauth --db PATH [--port N] [--page]`: print a fresh one-time sign-in link,
    or with --page write the launch page (write_launch_page) and print its path. Used by the Mac launchers;
    `goldintel open-dashboard` is the user-facing command."""
    import argparse
    ap = argparse.ArgumentParser(prog="goldintel.api.localauth")
    ap.add_argument("--db", default=os.environ.get("GOLDINTEL_DB", "goldintel.db"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("GOLDINTEL_PORT", "8765")))
    ap.add_argument("--page", action="store_true")
    a = ap.parse_args(argv)
    s = read_secret(a.db)
    if not s:
        print(f"no sign-in secret yet at {secret_path(a.db)} (start Gold Intel first)", file=sys.stderr)
        return 1
    if a.page:
        page = write_launch_page(a.db, a.port)
        if page is None:
            return 1
        print(page.as_uri())                       # file:///… with spaces encoded, ready for open/--app
        return 0
    print(login_url(s, a.port))
    return 0


def ticket_from_query(query: str) -> str:
    return (urllib.parse.parse_qs(query).get("t") or [""])[-1]


_NEXT = re.compile(r"/(#[A-Za-z0-9/_.,:=&?%+-]*)?")


def next_location(query: str) -> str:
    """Where a sign-in link goes: `next` when it is this dashboard ("/" or "/#/<page>"), else "/".
    Never another site (no open redirect)."""
    n = (urllib.parse.parse_qs(query).get("next") or ["/"])[-1]
    return n if _NEXT.fullmatch(n) else "/"


if __name__ == "__main__":
    sys.exit(main())

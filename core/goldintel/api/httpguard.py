"""Request checks for the local HTTP API (CSRF, framing, header robustness). Pure functions, so the
rules can be tested without a server (core/tests/test_csrf.py).

Why: the app listens on 127.0.0.1 and changes things on POST (data repo, API keys, remote view,
imports, compaction). Any web page the user has open can send requests there. A request is
accepted as the dashboard's own only when all of these hold:

- the Host is this machine (DNS rebinding) and the Origin, when sent, is this server: `Origin: null`
  (sandboxed iframes, data: and file: pages) is refused;
- `Sec-Fetch-Site`, when the browser sends it, is same-origin or none (a typed URL) for writes, and
  not cross-site for anything under /api/;
- a write carries the per-boot token from GET /api/csrf in the X-GoldIntel-Token header and a
  Content-Type a cross-site form or no-cors fetch can't send (application/json; the raw import
  routes also take application/octet-stream and other non-"simple" types).

A custom header and a non-simple Content-Type both force a CORS preflight, which this server never
grants, and a page on another origin can't read the token. Clients that authenticate with the
API token (Authorization: Bearer, hosted mode and `cli watch --remote`) don't need the CSRF token:
browsers never attach that header cross-site by themselves.
"""
from __future__ import annotations

import hmac
import secrets
import urllib.parse

CSRF_HEADER = "X-GoldIntel-Token"
CSRF_TOKEN = secrets.token_urlsafe(32)            # per boot: a restart (or app update) makes a new one
LOCAL_HOSTS = ("127.0.0.1", "localhost", "::1")
# POST routes whose body is a file, not JSON (SavedVariables text, CSV, Blizzard JSON...)
RAW_BODY_ROUTES = ("/api/import/savedvariables", "/api/import/observations")
# Content types a page on another site can send without a preflight (plus none at all)
SIMPLE_TYPES = ("", "text/plain", "application/x-www-form-urlencoded", "multipart/form-data")
MAX_JSON_BODY = 16 * 1024 * 1024
# GETs with a cost or a side effect: a paid LLM call, a profiler run, a git fetch. They need the
# token too (the dashboard sends it on every request).
def request_path(raw_path: str) -> str | None:
    """The request path decoded once, as routing sees it (GB-041). Every check (page token on costly GETs,
    the remote view's blocked routes, content types) must use this same string: checking the raw path
    while routing the decoded one let `/api/%70rofile` skip them. None (-> 400) for a path that decodes to
    control characters or a NUL."""
    path = raw_path or ""
    if "%" in path:
        try:
            path = urllib.parse.unquote(path, errors="strict")
        except UnicodeDecodeError:
            return None
    if any(ord(c) < 0x20 or ord(c) == 0x7F for c in path):
        return None
    return path


def sensitive_get(path: str, query: dict) -> bool:
    return (path == "/api/profile" or path == "/api/app-update"
            or (path == "/api/briefing" and query.get("ai") not in (None, "", "0")))


def same_bytes(a: str, b: str) -> bool:
    """Constant-time compare that never raises (headers can hold any latin-1 text)."""
    return hmac.compare_digest(a.encode("latin-1", "replace"), b.encode("latin-1", "replace"))


def host_ok(headers, local_only: bool) -> bool:
    host = (headers.get("Host") or "").lower()
    return not local_only or host.rsplit(":", 1)[0].strip("[]") in LOCAL_HOSTS


def origin_refusal(method: str, headers) -> str | None:
    """None when the request may come from this dashboard; otherwise why it's refused."""
    host = (headers.get("Host") or "").lower()
    origin = headers.get("Origin")
    if origin is not None:
        o = origin.strip().lower()
        if o == "null" or not o:
            return "opaque origin"
        if urllib.parse.urlsplit(o).netloc != host:
            return "foreign origin"
    site = (headers.get("Sec-Fetch-Site") or "").strip().lower()
    if site == "cross-site":
        return "cross-site"
    if method != "GET":
        if site and site not in ("same-origin", "none"):
            return "not same-origin"
        if origin is None:
            ref = headers.get("Referer")
            if ref and urllib.parse.urlsplit(ref.strip()).netloc.lower() != host:
                return "foreign referer"
    return None


def media_type(headers) -> str:
    return (headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()


def content_type_ok(path: str, headers) -> bool:
    ct = media_type(headers)
    if path in RAW_BODY_ROUTES:
        return ct not in SIMPLE_TYPES
    return ct == "application/json"


def csrf_ok(headers) -> bool:
    return same_bytes(headers.get(CSRF_HEADER) or "", CSRF_TOKEN)


def body_length(headers, path: str, max_raw: int) -> int:
    """Content-Length as an int; ValueError (-> 400) when malformed or negative, OverflowError
    (-> 413) when over the route's limit. Chunked bodies aren't supported (-> 411 by the caller)."""
    raw = (headers.get("Content-Length") or "").strip()
    if not raw:
        return 0
    if not raw.isdigit():
        raise ValueError("bad Content-Length")
    n = int(raw)
    if n > (max_raw if path in RAW_BODY_ROUTES else MAX_JSON_BODY):
        raise OverflowError("body too large")
    return n


SECURITY_HEADERS = (
    ("X-Content-Type-Options", "nosniff"),
    ("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'"),
    ("X-Frame-Options", "DENY"),
    ("Referrer-Policy", "same-origin"),
)

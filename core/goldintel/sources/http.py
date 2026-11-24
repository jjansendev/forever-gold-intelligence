"""Minimal HTTP layer (stdlib urllib) with timeouts, size caps, gzip, retry/backoff and
Retry-After handling. The transport is injectable so tests replay recorded responses."""
from __future__ import annotations

import gzip
import json
import logging
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Callable

log = logging.getLogger("goldintel.http")
MAX_RESPONSE_BYTES = 64 * 1024 * 1024
USER_AGENT = "ForeverGoldIntel/0.2 (personal use; contact: local)"


@dataclass
class Response:
    status: int
    body: bytes
    headers: dict[str, str] = field(default_factory=dict)

    def json(self):
        return json.loads(self.body.decode("utf-8"))


class HttpError(RuntimeError):
    def __init__(self, status: int, url: str, body: bytes = b"") -> None:
        super().__init__(f"HTTP {status} for {redact(url)}")
        self.status, self.url, self.body = status, url, body


class RateLimited(HttpError):
    def __init__(self, status: int, url: str, retry_after_s: float) -> None:
        super().__init__(status, url)
        self.retry_after_s = retry_after_s


Transport = Callable[[str, str, dict[str, str], bytes | None, float], Response]


def redact(url: str) -> str:
    """Strip query values that look like credentials before logging."""
    p = urllib.parse.urlsplit(url)
    q = [(k, "***" if k.lower() in {"access_token", "token", "key", "client_secret"} else v)
         for k, v in urllib.parse.parse_qsl(p.query)]
    return urllib.parse.urlunsplit((p.scheme, p.netloc, p.path, urllib.parse.urlencode(q), ""))


def urllib_transport(method: str, url: str, headers: dict[str, str], body: bytes | None, timeout: float) -> Response:
    req = urllib.request.Request(url, data=body, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read(MAX_RESPONSE_BYTES + 1)
            hdrs = {k.lower(): v for k, v in r.headers.items()}
            status = r.status
    except urllib.error.HTTPError as e:
        raw = e.read(1_000_000) if e.fp else b""
        hdrs = {k.lower(): v for k, v in (e.headers or {}).items()}
        status = e.code
    if len(raw) > MAX_RESPONSE_BYTES:
        raise HttpError(413, url)
    if hdrs.get("content-encoding") == "gzip":
        raw = gzip.decompress(raw)
    return Response(status, raw, hdrs)


class HttpClient:
    def __init__(self, transport: Transport = urllib_transport, *, timeout: float = 60.0, retries: int = 3,
                 backoff_s: float = 2.0, sleep: Callable[[float], None] = time.sleep,
                 max_wait_s: float = 120.0) -> None:
        self.transport, self.timeout, self.retries = transport, timeout, retries
        self.backoff_s, self.sleep, self.max_wait_s = backoff_s, sleep, max_wait_s

    def request(self, method: str, url: str, *, headers: dict[str, str] | None = None,
                body: bytes | None = None) -> Response:
        h = {"User-Agent": USER_AGENT, "Accept-Encoding": "gzip", **(headers or {})}
        last: Exception | None = None
        for attempt in range(self.retries + 1):
            try:
                r = self.transport(method, url, h, body, self.timeout)
            except (urllib.error.URLError, TimeoutError, OSError) as e:
                last = e
                log.warning("network error on %s: %s", redact(url), e)
            else:
                if 200 <= r.status < 300:
                    return r
                if r.status in (429, 409):
                    wait = _retry_after(r.headers)
                    if wait > self.max_wait_s or attempt == self.retries:
                        raise RateLimited(r.status, url, wait)
                    self.sleep(wait)
                    continue
                if 500 <= r.status < 600 and attempt < self.retries:
                    last = HttpError(r.status, url, r.body)
                else:
                    raise HttpError(r.status, url, r.body)
            self.sleep(self.backoff_s * (2 ** attempt))
        raise last if last else HttpError(0, url)

    def get_json(self, url: str, params: dict | None = None, headers: dict[str, str] | None = None):
        if params:
            url = f"{url}{'&' if '?' in url else '?'}{urllib.parse.urlencode(params)}"
        return self.request("GET", url, headers=headers).json()

    def get(self, url: str, params: dict | None = None, headers: dict[str, str] | None = None) -> Response:
        if params:
            url = f"{url}{'&' if '?' in url else '?'}{urllib.parse.urlencode(params)}"
        return self.request("GET", url, headers=headers)


def _retry_after(headers: dict[str, str]) -> float:
    try:
        return max(0.0, float(headers.get("retry-after", "60")))
    except ValueError:
        return 60.0

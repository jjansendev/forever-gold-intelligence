"""Minimal HTTP layer (stdlib urllib) with timeouts, size caps, gzip, retry/backoff and
Retry-After handling. The transport is injectable so tests replay recorded responses."""
from __future__ import annotations

import json
import logging
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from dataclasses import dataclass, field
from typing import Callable

from ..version import user_agent as _user_agent

log = logging.getLogger("goldintel.http")
MAX_RESPONSE_BYTES = 64 * 1024 * 1024
MAX_DECOMPRESSED_BYTES = 256 * 1024 * 1024   # gzip bomb guard (GI-025); largest real payload ~31 MB
USER_AGENT = _user_agent()           # ForeverGoldIntel/<version from the addon TOC> (GI-083)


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
    """Strip credentials before logging: query values that look like keys, and the path of a webhook URL
    (for Discord the path itself is the secret, GI-085)."""
    p = urllib.parse.urlsplit(url)
    q = [(k, "***" if k.lower() in {"access_token", "token", "key", "client_secret"} else v)
         for k, v in urllib.parse.parse_qsl(p.query)]
    path = p.path
    if "/webhooks/" in path:
        path = path.split("/webhooks/", 1)[0] + "/webhooks/***"
    return urllib.parse.urlunsplit((p.scheme, p.netloc.rpartition("@")[2], path, urllib.parse.urlencode(q), ""))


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
        raw = gunzip_limited(raw, MAX_DECOMPRESSED_BYTES)
    return Response(status, raw, hdrs)


def gunzip_limited(data: bytes, limit: int) -> bytes:
    """gzip.decompress that stops at `limit` output bytes (ValueError) instead of filling memory:
    a few hundred KB can expand to gigabytes. Concatenated gzip members are read like gzip does."""
    out, total = [], 0
    while data:
        d = zlib.decompressobj(16 + zlib.MAX_WBITS)
        while True:
            chunk = d.decompress(data, max(1, min(1 << 20, limit + 1 - total)))
            total += len(chunk)
            if total > limit:
                raise ValueError(f"decompressed size over the {limit // (1024 * 1024)} MB limit")
            out.append(chunk)
            data = d.unconsumed_tail
            if d.eof:
                break
            if not chunk and not data:
                raise ValueError("truncated gzip data")
        data = d.unused_data
        if data[:2] != b"\x1f\x8b":              # padding after the last member isn't data
            break
    return b"".join(out)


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

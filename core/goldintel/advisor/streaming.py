"""Streaming model responses with the standard library only, and the background answer jobs the advisor page polls.

Why polling and a draft (A12, the safe design)
The grounding check needs the WHOLE answer: a figure is only verified against all of this turn's tool results, and a
suggestion is removed as a block. So nothing streamed is ever the answer. While the model writes, the page shows a
DRAFT (every figure in it already marked '[unverified]' if the data so far doesn't hold it, and the draft labelled
as unchecked); when the model is done the grounded final answer REPLACES the draft. The browser polls
GET /api/advisor/stream (no long-lived HTTP response, so the server's request handling stays as it is). Providers
without streaming, or GOLDINTEL_LLM_STREAM=0, use the plain request; the job then shows the stages only.
"""
from __future__ import annotations

import threading
import time
import urllib.error
import urllib.request
import uuid
from typing import Any, Callable, Iterable, Iterator

from ..sources.http import USER_AGENT, HttpError

MAX_STREAM_BYTES = 8 * 1024 * 1024


def urllib_stream(method: str, url: str, headers: dict[str, str], body: bytes | None, timeout: float) -> Iterator[bytes]:
    """The response body line by line as it arrives (HttpError on a non-2xx status, OSError when unreachable)."""
    req = urllib.request.Request(url, data=body, method=method, headers={"User-Agent": USER_AGENT, **headers})
    try:
        resp = urllib.request.urlopen(req, timeout=timeout)  # noqa: S310 - the configured provider URL
    except urllib.error.HTTPError as e:
        raise HttpError(e.code, url, e.read(100_000) if e.fp else b"") from None
    total = 0
    with resp:
        for line in resp:
            total += len(line)
            if total > MAX_STREAM_BYTES:
                raise HttpError(413, url)
            yield line


def iter_sse(lines: Iterable[bytes | str]) -> Iterator[tuple[str, str]]:
    """Server-sent events: (event name, data) per event; multi-line data joined with newlines."""
    event: str = "message"
    data: list[str] = []
    for raw in lines:
        line = (raw.decode("utf-8", "replace") if isinstance(raw, bytes) else raw).rstrip("\r\n")
        if not line:
            if data:
                yield event, "\n".join(data)
            event, data = "message", []
            continue
        if line.startswith(":"):
            continue
        k, _, v = line.partition(":")
        v = v[1:] if v.startswith(" ") else v
        if k == "event":
            event = v
        elif k == "data":
            data.append(v)
    if data:
        yield event, "\n".join(data)


# ── answer jobs ──────────────────────────────────────────────────────────────────────────────────────
class Job:
    def __init__(self, conv: str) -> None:
        self.id = uuid.uuid4().hex
        self.conversation_id = conv
        self.started = time.monotonic()
        self.stage = "starting"
        self.tools: list[str] = []
        self.draft = ""
        self.facts: Any = None
        self.result: dict | None = None
        self.error: str | None = None
        self.done = False

    def view(self) -> dict:
        from .grounding import render_amounts
        draft = None
        if self.draft and not self.done:
            draft, _ = render_amounts(self.draft, self.facts if self.facts is not None else set())
        return {"job_id": self.id, "conversation_id": self.conversation_id, "stage": self.stage, "tools": self.tools,
                "draft": draft, "draft_note": "draft: figures are checked against your data before the final answer"
                if draft else None, "done": self.done, "result": self.result, "error": self.error,
                "elapsed_ms": round((time.monotonic() - self.started) * 1000)}


class Jobs:
    """In-memory answer jobs (bounded; a finished job is kept a few minutes for the page to collect)."""
    MAX = 50
    KEEP_S = 600

    def __init__(self) -> None:
        self._jobs: dict[str, Job] = {}
        self._lock = threading.Lock()

    def start(self, conv: str, run: Callable[[Callable[[str, dict], None]], dict]) -> Job:
        job = Job(conv)
        with self._lock:
            now = time.monotonic()
            for k in [k for k, j in self._jobs.items() if j.done and now - j.started > self.KEEP_S]:
                self._jobs.pop(k, None)
            if sum(1 for j in self._jobs.values() if not j.done) >= self.MAX:
                raise RuntimeError("too many questions in progress")
            while len(self._jobs) >= self.MAX:
                self._jobs.pop(next(iter(self._jobs)))
            self._jobs[job.id] = job

        def progress(stage: str, info: dict) -> None:
            if stage == "draft":
                job.draft = info.get("text", "")
                job.stage = "writing"
            elif stage == "tools":
                job.tools = job.tools + [t for t in info.get("tools", []) if t]
                job.draft = ""
                job.stage = "reading data"
            elif stage == "checking":
                job.stage = "checking figures"
            elif stage == "facts":
                job.facts = info.get("facts")

        def main() -> None:
            try:
                job.result = run(progress)
            except Exception as e:  # noqa: BLE001 - the page shows the error instead of waiting forever
                job.error = str(e) or type(e).__name__
            finally:
                job.stage, job.done = "done", True
        threading.Thread(target=main, name=f"advisor-{job.id[:6]}", daemon=True).start()
        return job

    def get(self, job_id: str) -> Job | None:
        with self._lock:
            return self._jobs.get(job_id)


JOBS = Jobs()

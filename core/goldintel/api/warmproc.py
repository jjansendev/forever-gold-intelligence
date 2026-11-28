"""Pre-building pages in a separate, low-priority Python process (GI-052, roadmap P4-04).

Python threads share one interpreter lock. While the cache warmer built Overview or Flipping on a
thread of the server, every dashboard request had to win the lock back after each database call:
on a 2-core machine `/api/version` (3 ms alone) took up to 150 ms at p99 while a page was being
pre-built. Built in a child process, the server keeps its lock; measured on the same database and
machine, `/api/version` p99 stayed at 4-6 ms (docs/ARCHITECTURE.md §4b).

The child runs the same route code read-only (no response cache of its own, the services memo on),
one page at a time, at a lower CPU priority (nice 10), and exits after IDLE_S without work (or with
the server: its stdin closes). The server sends the settings epoch with every request, so the child's
memo never serves results from before one of your saves. Results come back as the exact JSON the
API would send; the server parses them into its response cache.

Off with GOLDINTEL_WARM_PROCESS=0, and never in a frozen (Windows) build, which has no separate
interpreter to start: the warmer then builds in-process and yields to requests instead.

Protocol: one JSON line per request on stdin ({"path", "query", "epoch", "cache_epoch"}); the
answer is a JSON header line ({"ok": true, "bytes": n} or {"ok": false, "status", "error"}) followed
by n bytes of response body.
"""
from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

log = logging.getLogger("goldintel.api.warmproc")

IDLE_S = 600.0
BUILD_TIMEOUT_S = 900.0


def enabled() -> bool:
    return (os.environ.get("GOLDINTEL_WARM_PROCESS", "1") != "0" and not getattr(sys, "frozen", False)
            and os.name == "posix")


# ── child ────────────────────────────────────────────────────────────────────
def main(db_path: str) -> None:
    from .. import services
    from .server import ApiError, App
    services.MEMO_ENABLED[0] = True
    app = App(db_path)
    app.local.keep_conn = True
    out = sys.stdout.buffer
    for line in sys.stdin:
        try:
            req = json.loads(line)
        except ValueError:
            continue
        ep = req.get("epoch")
        if ep is not None and ep != services.SETTINGS_EPOCH[0]:
            services.bump_settings_epoch()                   # clears the memo
            services.SETTINGS_EPOCH[0] = ep
        App._cache_epoch = req.get("cache_epoch", App._cache_epoch)
        try:
            body = json.dumps(app.compute_get(req["path"], req.get("query") or {}), default=str).encode()
            head = {"ok": True, "bytes": len(body)}
        except ApiError as e:
            body, head = b"", {"ok": False, "status": e.status, "error": str(e)}
        except Exception as e:  # noqa: BLE001 - reported to the server, the child keeps going
            body, head = b"", {"ok": False, "error": f"{type(e).__name__}: {e}"[:300]}
        finally:
            app.release_open_write()
        out.write(json.dumps(head).encode() + b"\n" + body)
        out.flush()


# ── parent ───────────────────────────────────────────────────────────────────
class WarmProcess:
    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        self.proc: subprocess.Popen | None = None
        self._lock = threading.Lock()
        self.last_used = 0.0
        self.builds = 0
        self.failures = 0

    def _spawn(self) -> subprocess.Popen:
        core = str(Path(__file__).resolve().parents[2])
        env = {**os.environ, "PYTHONPATH": core + os.pathsep + os.environ.get("PYTHONPATH", "")}
        return subprocess.Popen(
            [sys.executable, "-c", "import sys; from goldintel.api.warmproc import main; main(sys.argv[1])", self.db_path],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=None, cwd=core, env=env,
            preexec_fn=lambda: os.nice(10))                   # below the server, the game and you

    def _read_exact(self, n: int, end: float) -> bytes:
        import select
        fd = self.proc.stdout
        buf = bytearray()
        while len(buf) < n:
            left = end - time.monotonic()
            if left <= 0 or not select.select([fd], [], [], left)[0]:
                raise TimeoutError("page build in the warm process took too long")
            chunk = os.read(fd.fileno(), min(1 << 20, n - len(buf)))
            if not chunk:
                raise EOFError("the warm process ended")
            buf += chunk
        return bytes(buf)

    def _read_line(self, end: float) -> bytes:
        import select
        fd = self.proc.stdout
        buf = bytearray()
        while not buf.endswith(b"\n"):
            left = end - time.monotonic()
            if left <= 0 or not select.select([fd], [], [], left)[0]:
                raise TimeoutError("page build in the warm process took too long")
            ch = os.read(fd.fileno(), 1)
            if not ch:
                raise EOFError("the warm process ended")
            buf += ch
        return bytes(buf)

    def build(self, path: str, query: dict, timeout_s: float = BUILD_TIMEOUT_S):
        """The page as the API would return it (parsed JSON). Raises ApiError for an API error."""
        from .. import services
        from .server import ApiError, App
        with self._lock:
            if self.proc is None or self.proc.poll() is not None:
                self.proc = self._spawn()
            req = {"path": path, "query": query, "epoch": services.SETTINGS_EPOCH[0], "cache_epoch": App._cache_epoch}
            try:
                self.proc.stdin.write(json.dumps(req).encode() + b"\n")
                self.proc.stdin.flush()
                end = time.monotonic() + timeout_s
                head = json.loads(self._read_line(end))
                body = self._read_exact(int(head.get("bytes") or 0), end) if head.get("ok") else b""
            except (OSError, ValueError, TimeoutError, EOFError) as e:
                self.failures += 1
                self.close()
                raise RuntimeError(f"warm process: {e}") from None
            finally:
                self.last_used = time.monotonic()
            if not head.get("ok"):
                if head.get("status"):
                    raise ApiError(int(head["status"]), head.get("error") or "error")
                raise RuntimeError(head.get("error") or "warm process error")
            self.builds += 1
            return json.loads(body)

    def close_if_idle(self, idle_s: float = IDLE_S) -> None:
        if self.proc is not None and time.monotonic() - self.last_used > idle_s and self._lock.acquire(blocking=False):
            try:
                self.close()
            finally:
                self._lock.release()

    def close(self) -> None:
        p, self.proc = self.proc, None
        if p is None:
            return
        try:
            p.stdin.close()
        except OSError:
            pass
        try:
            p.wait(timeout=5)
        except subprocess.TimeoutExpired:
            p.kill()

    def status(self) -> dict:
        return {"running": self.proc is not None and self.proc.poll() is None,
                "pid": self.proc.pid if self.proc is not None else None, "builds": self.builds,
                "failures": self.failures}

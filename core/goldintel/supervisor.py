"""Background worker supervision: heartbeats, a loop guard with exponential backoff, and a thread
wrapper that restarts a worker loop that crashed (GI-012).

Every background worker (SavedVariables watcher, in-game data file, data repo, Blizzard sync,
alerts, maintenance, cache warmer, Everloot, guides, quest data, backfills) registers here under a
short name. Each cycle runs through `Worker.run`, which never raises: a failure is logged, counted
and recorded as the worker's last error, and `Worker.wait_s` then backs off exponentially instead of
retrying at full speed (or never again). `/api/status` and `/api/version` publish `status()`, and the
dashboard shows a banner when a worker is failing, stalled (overdue for its next cycle) or dead.

State is in memory, per process: it describes the threads of this server, not the database.
"""
from __future__ import annotations

import logging
import threading
import time
import traceback
from typing import Any, Callable

log = logging.getLogger("goldintel.supervisor")

_REGISTRY: dict[str, "Worker"] = {}
_REG_LOCK = threading.Lock()

# Grace before a worker that should have woken up counts as stalled (time.monotonic seconds).
STALL_GRACE_S = 300.0
# longest single wait inside Worker.sleep: how soon after the computer wakes an overdue cycle runs
SLICE_S = 30.0
# A single cycle running longer than this counts as stalled (an hour-long hub catch-up is normal).
MAX_RUN_S = 3 * 3600.0


def _now() -> float:
    return time.time()


class Worker:
    """Heartbeat and failure bookkeeping for one background worker."""

    def __init__(self, name: str, *, max_run_s: float = MAX_RUN_S, base_backoff_s: float | None = None,
                 max_backoff_s: float = 900.0) -> None:
        self.name = name
        self.max_run_s = max_run_s
        self.base_backoff_s = base_backoff_s
        self.max_backoff_s = max_backoff_s
        self._lock = threading.Lock()
        self.thread: threading.Thread | None = None
        self.started_at: float | None = None       # current cycle (None while idle)
        self.last_beat: float | None = None
        self.last_ok: float | None = None
        self.last_error: str | None = None
        self.last_error_at: float | None = None
        self.failures = 0                           # consecutive
        self.cycles = 0
        self.restarts = 0
        self.next_due: float | None = None
        self.stopped = False                        # its loop returned because it was asked to stop
        self.pausable = True                        # waits while Compact pauses background work (writer.py)
        self.paused_since: float | None = None

    # ── one cycle ──────────────────────────────────────────────────────────
    def run(self, fn: Callable, *args, check: Callable[[Any], str | None] | None = None, **kwargs) -> tuple[bool, Any]:
        """Run one cycle of the worker. Never raises (except KeyboardInterrupt/SystemExit).
        Returns (ok, result); result is None when the cycle raised. `check(result)` may return an
        error message for a cycle that caught its own failure (it then counts as failed and backs off).
        While Compact runs (writer.pause_background), a new cycle waits for it to finish first."""
        if self.pausable:
            from .writer import WRITER
            if WRITER.paused() is not None:
                self.paused_since = _now()
                try:
                    WRITER.wait_unpaused()
                finally:
                    self.paused_since = None
                    with self._lock:
                        self.next_due = None
        with self._lock:
            self.started_at = self.last_beat = _now()
            self.next_due = None
        try:
            out = fn(*args, **kwargs)
            err = check(out) if check is not None else None
        except Exception as e:  # noqa: BLE001 - a worker must survive any single failure
            self.fail(e)
            return False, None
        if err:
            self.fail(str(err))
            return False, out
        self.ok()
        return True, out

    def ok(self) -> None:
        with self._lock:
            self.last_beat = self.last_ok = _now()
            self.started_at = None
            self.failures = 0
            self.cycles += 1

    def fail(self, e: BaseException | str) -> None:
        msg = e if isinstance(e, str) else f"{type(e).__name__}: {e}"
        with self._lock:
            self.last_beat = self.last_error_at = _now()
            self.started_at = None
            self.failures += 1
            self.cycles += 1
            self.last_error = str(msg)[:300]
            n = self.failures
        if isinstance(e, BaseException):
            log.error("worker %s failed (%s in a row): %s\n%s", self.name, n, msg,
                      "".join(traceback.format_exception(type(e), e, e.__traceback__, limit=4)))
        else:
            log.warning("worker %s: %s (%s in a row)", self.name, msg, n)

    def soft_error(self, msg: str) -> None:
        """A cycle that completed but reported an error of its own (offline, bad response): shown in
        the status as the last error, without changing the worker's own retry schedule."""
        with self._lock:
            self.last_error, self.last_error_at = str(msg)[:300], _now()

    def beat(self) -> None:
        """Progress inside a long cycle (keeps it from looking stalled)."""
        with self._lock:
            self.last_beat = _now()

    # ── sleeping ───────────────────────────────────────────────────────────
    def backoff_s(self, normal_s: float) -> float:
        """Exponential backoff after consecutive failures: base, 2×base, 4×base… capped.
        base = min(normal, 30 s) unless set; cap = max(normal, max_backoff_s)."""
        n = self.failures
        if n <= 0:
            return normal_s
        base = self.base_backoff_s if self.base_backoff_s is not None else min(max(normal_s, 0.05), 30.0)
        cap = max(normal_s, self.max_backoff_s)
        return float(min(cap, base * (2 ** (n - 1))))

    def wait_s(self, normal_s: float) -> float:
        """How long to sleep before the next cycle (normal, or the backoff after failures). Records
        when the next cycle is due, so a worker that doesn't come back shows as stalled."""
        w = self.backoff_s(normal_s)
        with self._lock:
            self.next_due = _now() + w
        return w

    def sleep(self, normal_s: float, event: threading.Event | None = None) -> bool:
        """Sleep until the next cycle is due; True when `event` was set (woken early).

        Waits in short slices and checks the wall clock, so a computer that slept (or hibernated) runs the
        overdue cycle within SLICE_S of waking. A plain `event.wait(3600)` / `time.sleep` measures on a
        clock that stops while macOS sleeps: after a night asleep the worker kept waiting its whole interval
        and the dashboard reported it "overdue (may be stuck)" for up to a day (2026-12-01)."""
        total = self.wait_s(normal_s)
        end_mono = time.monotonic() + total            # the old behaviour, whatever the wall clock does
        while True:
            with self._lock:
                due = self.next_due
            left = min((due or 0) - _now(), end_mono - time.monotonic())
            if left <= 0:
                return False
            step = min(left, SLICE_S)
            if event is not None:
                if event.wait(step):
                    return True
            else:
                time.sleep(step)

    # ── reporting ──────────────────────────────────────────────────────────
    def state(self, now: float | None = None) -> str:
        now = _now() if now is None else now
        if self.stopped:
            return "stopped"
        if self.thread is not None and not self.thread.is_alive():
            return "dead"
        if self.paused_since is not None:
            return "paused"
        if self.started_at is not None and now - self.started_at > self.max_run_s:
            return "stalled"
        if self.started_at is None and self.next_due is not None and now > self.next_due + STALL_GRACE_S:
            return "stalled"
        if self.failures:
            return "failing"
        if self.started_at is not None:
            return "running"
        if self.last_beat is None:
            return "starting"
        return "ok"

    def snapshot(self, now: float | None = None) -> dict:
        now = _now() if now is None else now
        ms = lambda t: int(t * 1000) if t else None  # noqa: E731
        return {"name": self.name, "state": self.state(now), "alive": self.thread.is_alive() if self.thread else None,
                "last_beat_at": ms(self.last_beat), "beat_age_s": round(now - self.last_beat, 1) if self.last_beat else None,
                "last_ok_at": ms(self.last_ok), "running_since": ms(self.started_at),
                "next_due_at": ms(self.next_due), "failures": self.failures, "cycles": self.cycles,
                "restarts": self.restarts, "paused_since": ms(self.paused_since), "last_error": self.last_error, "last_error_at": ms(self.last_error_at)}


def register(name: str, **kw) -> Worker:
    """The worker called `name` (created on first use; settings from the first call)."""
    with _REG_LOCK:
        w = _REGISTRY.get(name)
        if w is None:
            w = _REGISTRY[name] = Worker(name, **kw)
        return w


def get(name: str) -> Worker | None:
    return _REGISTRY.get(name)


def status(now: float | None = None) -> dict[str, dict]:
    with _REG_LOCK:
        workers = list(_REGISTRY.values())
    return {w.name: w.snapshot(now) for w in workers}


PROBLEM_STATES = ("failing", "stalled", "dead")


def problems(now: float | None = None) -> list[dict]:
    """Workers the dashboard should warn about (short form, for the version poll)."""
    out = []
    for snap in status(now).values():
        if snap["state"] in PROBLEM_STATES:
            out.append({k: snap[k] for k in ("name", "state", "failures", "last_error", "last_ok_at", "beat_age_s")})
    return out


def reset() -> None:
    """Tests: forget every worker."""
    with _REG_LOCK:
        _REGISTRY.clear()


def spawn(name: str, loop: Callable[[Worker], None], *, daemon: bool = True,
          stop: threading.Event | None = None, **kw) -> threading.Thread:
    """Start `loop(worker)` on a thread. If the loop itself ever raises (a bug outside its per-cycle
    guard), it is logged, recorded and restarted after a backoff, so the thread never dies for good.
    A loop that returns normally ends the thread (it was asked to stop)."""
    w = register(name, **kw)

    def target() -> None:
        while stop is None or not stop.is_set():
            try:
                loop(w)
                w.stopped = True
                return
            except Exception as e:  # noqa: BLE001 - restart instead of dying
                w.fail(e)
                w.restarts += 1
                if stop is not None:
                    if w.sleep(30.0, stop):
                        w.stopped = True
                        return
                else:
                    delay = w.wait_s(30.0)
                    time.sleep(delay)

    t = threading.Thread(target=target, name=f"goldintel-{name}", daemon=daemon)
    w.thread = t
    t.start()
    return t

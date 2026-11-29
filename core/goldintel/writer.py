"""One writer at a time, your own actions first (GI-017, roadmap P4-01).

SQLite lets one connection write at a time. About a dozen threads of the app write (imports, syncs,
rollups, calibration, maintenance, the in-game data file, your saves), each through its own
connection. Without coordination they meet only in SQLite's busy handler: whoever happens to poll
first wins, a long background transaction makes everyone wait, and a user's save could fail after
the 60 s busy timeout.

This module is the coordination inside one process:

* **Turns.** A writer takes a *turn* (`turn()`), writes, commits and gives the turn back. One turn at a
  time; waiting writers are served by priority (USER before JOB before BACKGROUND), then first come,
  first served. Turns are re-entrant per thread (a job that calls another job's code keeps its turn).
* **Yielding.** A long background job writes in slices and calls `handoff()` after each commit: if a
  user write is waiting, the job gives the turn away and continues after it, so a save waits for at
  most one slice, not for the whole job.
* **Pausing.** `pause_background(reason)` (Compact) stops new background turns and worker cycles
  (`supervisor.Worker.run` calls `wait_unpaused`) until it ends; user writes still queue normally.
* **Post-commit jobs.** `after_commit(name, fn)` runs heavy follow-up work (calibration, rollups,
  house matching) on one background thread once the import that asked for it has committed, coalesced
  by name. Without a running job thread (tests, the CLI) the job runs inline, as before.

Other processes (the CLI, an older app version) are not covered by turns: user writes still retry
with backoff on "database is locked" (userwrite.py), and background jobs keep SQLite's busy timeout.
State is per process and in memory.
"""
from __future__ import annotations

import collections
import contextlib
import itertools
import logging
import threading
import time
from typing import Any, Callable

log = logging.getLogger("goldintel.writer")

USER, JOB, BACKGROUND = 0, 1, 2
_PRIO_NAME = {USER: "user", JOB: "job", BACKGROUND: "background"}


class WriterQueue:
    def __init__(self) -> None:
        self._cv = threading.Condition(threading.Lock())
        self._owner: int | None = None          # thread ident of the turn holder
        self._depth = 0
        self._what: str | None = None
        self._prio = BACKGROUND
        self._since = 0.0
        self._waiting: list[tuple[int, int, int, str]] = []     # (prio, seq, thread, what)
        self._seq = itertools.count()
        self._paused: dict[str, float] = {}     # reason -> since (time.time())
        self._pauser: int | None = None         # the thread that paused (its own turns are not held up)
        self.stats = collections.Counter()

    # ── turns ──────────────────────────────────────────────────────────────
    def _first(self) -> tuple | None:
        return min(self._waiting) if self._waiting else None

    def _owner_alive(self) -> bool:
        return any(t.ident == self._owner for t in threading.enumerate())

    def _may_take(self, ticket: tuple) -> bool:
        if self._owner is not None:
            if time.monotonic() - self._since > 1.0 and not self._owner_alive():
                # a thread that ended without giving its turn back must not block every writer for good
                log.error("write turn of %s was never released (its thread ended): taken back", self._what)
                self._owner, self._depth, self._what = None, 0, None
                self.stats["reclaimed"] += 1
            else:
                return False
        if ticket[0] >= BACKGROUND and self._paused and ticket[2] != self._pauser:
            return False
        eligible = [w for w in self._waiting
                    if not (w[0] >= BACKGROUND and self._paused and w[2] != self._pauser)]
        return bool(eligible) and min(eligible) == ticket

    def acquire(self, what: str = "write", prio: int = BACKGROUND, timeout: float | None = None) -> bool:
        """Take the writer turn (blocking, up to `timeout` seconds). Re-entrant per thread."""
        me = threading.get_ident()
        with self._cv:
            if self._owner == me:
                self._depth += 1
                return True
            ticket = (prio, next(self._seq), me, what)
            self._waiting.append(ticket)
            end = None if timeout is None else time.monotonic() + timeout
            t0 = time.monotonic()
            try:
                while not self._may_take(ticket):
                    left = None if end is None else end - time.monotonic()
                    if left is not None and left <= 0:
                        self.stats["timeouts"] += 1
                        return False
                    self._cv.wait(1.0 if left is None else min(1.0, left))
            finally:
                self._waiting.remove(ticket)
                self._cv.notify_all()
            self._owner, self._depth, self._what, self._prio, self._since = me, 1, what, prio, time.monotonic()
            waited = time.monotonic() - t0
            self.stats[f"turns_{_PRIO_NAME.get(prio, prio)}"] += 1
            if waited > 5:
                log.info("%s waited %.1fs for its write turn", what, waited)
            return True

    def release(self) -> None:
        with self._cv:
            if self._owner != threading.get_ident():
                raise RuntimeError("release of a write turn this thread does not hold")
            self._depth -= 1
            if self._depth == 0:
                held = time.monotonic() - self._since
                if held > 30:
                    log.info("write turn of %s held %.1fs", self._what, held)
                self._owner, self._what = None, None
                self._cv.notify_all()

    @contextlib.contextmanager
    def turn(self, what: str = "write", prio: int = BACKGROUND, timeout: float | None = None):
        if not self.acquire(what, prio, timeout):
            raise TimeoutError(f"{what}: no write turn within {timeout:.0f}s")
        try:
            yield
        finally:
            self.release()

    def holds(self) -> bool:
        return self._owner == threading.get_ident()

    def user_waiting(self) -> bool:
        with self._cv:
            return any(w[0] == USER for w in self._waiting)

    FAIR_SLICE_S = 1.0          # a job holding its turn this long also yields to waiters of its own priority

    def handoff(self, conn=None) -> bool:
        """Called by a job between slices (after a commit). If someone with a higher priority is
        waiting, give the turn to them and wait for it back. After FAIR_SLICE_S of holding it, also to a
        writer of the SAME priority (round robin, GB-043: one rollup run used to block every other
        background writer, Blizzard snapshots included, for minutes). True if the turn was handed over.
        A connection with a transaction still open is committed first (never hand over a held lock)."""
        me = threading.get_ident()
        with self._cv:
            if self._owner != me:
                return False
            first = self._first()
            if first is None:
                return False
            if first[0] > self._prio or (first[0] == self._prio
                                         and time.monotonic() - self._since < self.FAIR_SLICE_S):
                return False
            if self._paused and first[0] >= BACKGROUND and first[2] != self._pauser \
                    and not any(w[0] < BACKGROUND for w in self._waiting):
                return False            # paused: the waiters couldn't take it anyway
            if conn is not None and conn.in_transaction:
                conn.commit()
            depth, what, prio = self._depth, self._what, self._prio
            self._owner, self._depth, self._what = None, 0, None
            self._cv.notify_all()
            self.stats["handoffs"] += 1
            if first[0] == prio:
                self.stats["handoffs_fair"] += 1
        self.acquire(what or "write", prio)
        with self._cv:
            self._depth = depth
        return True

    # ── pausing (Compact) ──────────────────────────────────────────────────
    @contextlib.contextmanager
    def pause_background(self, reason: str):
        with self._cv:
            self._paused[reason] = time.time()
            self._pauser = threading.get_ident()
        log.info("background writers paused: %s", reason)
        try:
            yield
        finally:
            with self._cv:
                self._paused.pop(reason, None)
                if not self._paused:
                    self._pauser = None
                self._cv.notify_all()
            log.info("background writers resumed (%s done)", reason)

    def paused(self) -> str | None:
        return next(iter(self._paused), None)

    def is_pauser(self) -> bool:
        return self._pauser is not None and self._pauser == threading.get_ident()

    def waiting_threads(self) -> set[int]:
        with self._cv:
            return {w[2] for w in self._waiting}

    def quiesce(self, timeout_s: float = 120.0, *, sleep=time.sleep) -> dict:
        """While paused (Compact): wait until no other background worker is in the middle of a cycle
        (one could be writing outside the writer queue: a status setting, a merge), so a VACUUM
        starts with every write of this process stopped (GB-023). Workers waiting for a turn don't
        count (they can't write meanwhile). {"waited_s", "busy": [names still busy at the end]}."""
        from . import supervisor
        me = threading.get_ident()
        t0 = time.monotonic()
        while True:
            waiting = self.waiting_threads()
            busy = []
            for name, w in list(supervisor._REGISTRY.items()):     # noqa: SLF001
                t = w.thread
                if not w.pausable or w.started_at is None or t is None or not t.is_alive():
                    continue
                if t.ident == me or t.ident in waiting or w.paused_since is not None:
                    continue
                if name == "postcommit" and not JOBS._busy:      # noqa: SLF001 - idle, waiting for a job
                    continue
                busy.append(name)
            if not busy or time.monotonic() - t0 >= timeout_s:
                return {"waited_s": round(time.monotonic() - t0, 1), "busy": busy}
            sleep(0.2)

    def wait_unpaused(self, timeout: float | None = None) -> bool:
        """Block while background work is paused (not for the thread that paused it). True if not paused."""
        me = threading.get_ident()
        end = None if timeout is None else time.monotonic() + timeout
        with self._cv:
            while self._paused and self._pauser != me:
                left = None if end is None else end - time.monotonic()
                if left is not None and left <= 0:
                    return False
                self._cv.wait(1.0 if left is None else min(1.0, left))
        return True

    # ── reporting ──────────────────────────────────────────────────────────
    def status(self) -> dict:
        with self._cv:
            return {"holder": self._what, "holder_priority": _PRIO_NAME.get(self._prio) if self._what else None,
                    "held_s": round(time.monotonic() - self._since, 1) if self._what else None,
                    "waiting": [{"what": w[3], "priority": _PRIO_NAME.get(w[0], w[0])} for w in sorted(self._waiting)],
                    "paused": self.paused(), "paused_since": int(self._paused[self.paused()] * 1000) if self._paused else None,
                    "jobs_queued": JOBS.queued(), **{k: v for k, v in self.stats.items()}}


WRITER = WriterQueue()


@contextlib.contextmanager
def background(what: str, prio: int = BACKGROUND, conn=None):
    """`with background("rollups", conn=repo.conn):` one background write slice: waits for its turn
    (behind user writes, and while Compact pauses background work), then writes and commits.
    A thread that already has a write transaction open on `conn` but no turn goes ahead without
    waiting: it holds SQLite's lock, and waiting for a turn whose holder waits for that lock would
    deadlock until the busy timeout."""
    if conn is not None and conn.in_transaction and not WRITER.holds():
        WRITER.stats["ungated"] += 1
        yield
        return
    with WRITER.turn(what, prio):
        yield


class UserLock:
    """The API's write lock (App.write_lock) that also takes a USER write turn, so every POST handler
    goes ahead of background writers. Supports `with`, acquire(timeout=...) and release() like a Lock.
    Order is always: this lock, then the turn (background code never takes this lock): no deadlock."""

    def __init__(self, what: str = "api") -> None:
        self._lock = threading.Lock()
        self.what = what

    def acquire(self, blocking: bool = True, timeout: float = -1) -> bool:
        t0 = time.monotonic()
        if not self._lock.acquire(blocking, timeout):
            return False
        left = None if timeout is None or timeout < 0 else max(0.0, timeout - (time.monotonic() - t0))
        if not WRITER.acquire(self.what, USER, None if blocking and left is None else (left or 0.0)):
            self._lock.release()
            return False
        return True

    def release(self) -> None:
        WRITER.release()
        self._lock.release()

    def locked(self) -> bool:
        return self._lock.locked()

    def __enter__(self):
        self.acquire()
        return self

    def __exit__(self, *exc) -> None:
        self.release()


# ── post-commit jobs ────────────────────────────────────────────────────────
class JobRunner:
    """Runs heavy follow-up work after the write that asked for it has committed, on one thread with
    its own database connection, coalesced by name (ten imports in a row -> one calibration)."""

    def __init__(self) -> None:
        self._q: "collections.OrderedDict[str, Callable]" = collections.OrderedDict()
        self._cv = threading.Condition()
        self.db_path: str | None = None
        self.thread: threading.Thread | None = None
        self.last: dict[str, dict] = {}
        self._busy: str | None = None
        self.on_done: list[Callable[[str], None]] = []   # e.g. the server's page caches: results changed

    def running(self) -> bool:
        return self.thread is not None and self.thread.is_alive()

    def queued(self) -> list[str]:
        with self._cv:
            return list(self._q) + ([f"{self._busy} (running)"] if self._busy else [])

    def submit(self, name: str, fn: Callable[[Any], Any]) -> None:
        with self._cv:
            self._q.pop(name, None)
            self._q[name] = fn
            self._cv.notify_all()

    def idle(self, timeout: float = 30.0) -> bool:
        """Tests / shutdown: wait until nothing is queued or running."""
        end = time.monotonic() + timeout
        with self._cv:
            while self._q or self._busy:
                left = end - time.monotonic()
                if left <= 0:
                    return False
                self._cv.wait(min(0.2, left))
        return True

    def start(self, db_path: str) -> threading.Thread:
        from . import supervisor
        if self.running():
            return self.thread
        self.db_path = db_path

        def one(repo) -> None:
            with self._cv:
                while not self._q:
                    self._cv.wait()
                name, fn = self._q.popitem(last=False)
                self._busy = name
            t0 = time.monotonic()
            try:
                fn(repo)
                if repo.conn.in_transaction:
                    repo.conn.commit()
                self.last[name] = {"ok": True, "at": int(time.time() * 1000), "s": round(time.monotonic() - t0, 1)}
                for cb in list(self.on_done):
                    try:
                        cb(name)
                    except Exception as e:  # noqa: BLE001
                        log.debug("post-commit hook: %s", e)
            except Exception as e:
                self.last[name] = {"ok": False, "at": int(time.time() * 1000), "error": str(e)[:200]}
                if repo.conn.in_transaction:
                    repo.conn.rollback()
                raise
            finally:
                with self._cv:
                    self._busy = None
                    self._cv.notify_all()

        def loop(w) -> None:
            from .db.repository import SQLiteRepository
            while True:
                repo = SQLiteRepository(db_path)
                try:
                    while True:
                        ok, _ = w.run(one, repo)
                        if not ok:
                            time.sleep(min(30.0, w.backoff_s(1.0)))
                            break                      # a fresh connection after a failure
                finally:
                    repo.close()

        self.thread = supervisor.spawn("postcommit", loop)
        return self.thread


JOBS = JobRunner()


def after_commit(name: str, fn: Callable[[Any], Any], repo=None, *, raise_inline: bool = False) -> str:
    """Run `fn(repo)` after the caller's commit: queued on the post-commit job thread when the app
    runs one (and the database is the same file), else inline with the caller's `repo`. Returns
    "queued" or "inline". An inline failure is logged, never raised (follow-up work must not fail
    the import that asked for it)."""
    path = getattr(repo, "path", None)
    if JOBS.running() and path and path != ":memory:" and path == JOBS.db_path:
        JOBS.submit(name, fn)
        return "queued"
    if raise_inline:
        fn(repo)
        return "inline"
    try:
        fn(repo)
    except Exception as e:  # noqa: BLE001
        log.warning("%s after import: %s", name, e)
        try:
            if repo is not None and repo.conn.in_transaction:
                repo.conn.rollback()
        except Exception as exc:  # noqa: BLE001
            log.warning("post-commit job: rollback failed: %s", exc)
    return "inline"


# ── snapshot pairing after the import's commit ─────────────────────────────────
_PAIRING: set = set()
_PAIRING_LOCK = threading.Lock()


def defer_snapshot_pairing(repo, batch_id: int) -> bool:
    """Hour-of-day folding, demand and supply-flow pairing of a stored snapshot (market/hours.py,
    demand.py, flow.py; ~2 s for a 100k-listing snapshot) as a post-commit job instead of on the
    importing thread. Only when the app's job thread runs for this database and the caller has no
    transaction of its own open (inside one, the batch isn't visible to the job yet). False: do it
    inline. A snapshot whose job never ran (the app stopped) is paired by the start-up backfill."""
    path = getattr(repo, "path", None)
    if not (JOBS.running() and path and path != ":memory:" and path == JOBS.db_path) or repo.conn.in_transaction:
        return False
    with _PAIRING_LOCK:
        _PAIRING.add(int(batch_id))
    JOBS.submit("snapshot pairing", _pair_pending)
    return True


def _pair_pending(repo) -> None:
    from .market.demand import record_pair
    from .market.flow import record_flow
    from .market.hours import record_batch
    with _PAIRING_LOCK:
        ids = sorted(_PAIRING)
        _PAIRING.clear()
    if not ids:
        return
    q = ",".join("?" * len(ids))
    order = [r["batch_id"] for r in repo.query(f"SELECT batch_id FROM ingest_batch WHERE batch_id IN ({q}) "
                                               f"ORDER BY observed_at, batch_id", ids)]
    for bid in order:                    # oldest first: each snapshot pairs with the one before it
        try:
            with background("snapshot pairing", conn=repo.conn):
                record_batch(repo, bid)
                record_pair(repo, bid)
                record_flow(repo, bid)
                if repo.conn.in_transaction:
                    repo.conn.commit()
        except Exception as e:  # noqa: BLE001 - the start-up backfill pairs it later
            log.warning("pairing snapshot %s: %s", bid, e)
            if repo.conn.in_transaction:
                repo.conn.rollback()


# ── idle status writes ──────────────────────────────────────────────────────
STATUS_REFRESH_S = 600
_VOLATILE = ("checked_at",)


def set_status(repo, key: str, value: dict, *, refresh_s: float = STATUS_REFRESH_S) -> bool:
    """Write a worker's status setting only when it changed (GI-017e: the watcher used to commit
    "waiting" every 3 s and the data file "no addon" every 2 min, each a write lock and a disk sync).
    `checked_at` alone changing is refreshed at most every `refresh_s`. True if written."""
    try:
        old = repo.get_setting(key)
    except Exception:  # noqa: BLE001
        old = None
    if isinstance(old, dict) and isinstance(value, dict):
        same = {k: v for k, v in old.items() if k not in _VOLATILE} == {k: v for k, v in value.items() if k not in _VOLATILE}
        fresh = (value.get("checked_at") or 0) - (old.get("checked_at") or 0) < refresh_s * 1000
        if same and fresh:
            return False
    repo.set_setting(key, value)
    return True

"""User writes (cart, settings, plans) that survive a busy database (part of GI-017).

SQLite has one writer. A long background write (Compact, a table rebuild, a big data-repo import)
used to make a user's save wait the 60 s busy timeout once and then fail with a 500, losing the
edit. `user_write` instead tries in short attempts (15 s busy timeout each), rolls back between
attempts, backs off (0.25 s, 0.5 s, 1 s… 5 s) and keeps trying for up to 3 minutes. If the database
is still busy after that it raises `WriteBusy` with a message that says plainly the change was NOT
saved, which the API returns as 503.

This is the single entry point for user writes. Each attempt first takes a USER turn in the
process's writer queue (writer.py): it goes ahead of every queued background writer, and a running
background job hands its turn over at its next slice. The retry loop remains for writers the queue
cannot see (another process, or a long single statement such as VACUUM). `fn` must be safe to run
again from the start (read, then write).
"""
from __future__ import annotations

import logging
import sqlite3
import threading
import time
from typing import Any, Callable

from .writer import USER, WRITER

log = logging.getLogger("goldintel.userwrite")

DEADLINE_S = 180.0
ATTEMPT_BUSY_MS = 15_000
DEFAULT_BUSY_MS = 60_000          # what SQLiteRepository sets; restored after every attempt


class WriteBusy(RuntimeError):
    """The database stayed busy past the deadline; nothing was saved."""


def is_locked(e: BaseException) -> bool:
    m = str(e).lower()
    return isinstance(e, sqlite3.OperationalError) and ("locked" in m or "busy" in m)


def _rollback(conn) -> None:
    if conn is not None and conn.in_transaction:
        try:
            conn.rollback()
        except Exception as exc:  # noqa: BLE001
            log.warning("rollback after a failed user write: %s", exc)


def user_write(repo, fn: Callable[[], Any], *, what: str = "change", lock: threading.Lock | None = None,
               deadline_s: float | None = None, attempt_busy_ms: int | None = None,
               sleep=time.sleep, clock=time.monotonic) -> Any:
    """Run `fn()` (which writes through `repo`) and commit, retrying on "database is locked".
    `lock`, if given (the API's write_lock), is held only during an attempt, never while backing off."""
    deadline_s = DEADLINE_S if deadline_s is None else deadline_s
    attempt_busy_ms = ATTEMPT_BUSY_MS if attempt_busy_ms is None else attempt_busy_ms
    conn = getattr(repo, "conn", None)
    t0 = clock()
    n = 0
    last: BaseException | None = None
    while True:
        n += 1
        left = deadline_s - (clock() - t0)
        if left <= 0:
            break
        got = lock.acquire(timeout=max(0.01, left)) if lock is not None else True
        if not got:
            break
        left = deadline_s - (clock() - t0)
        if not WRITER.acquire(what, USER, timeout=max(0.01, left)):     # queued ahead of background jobs
            if lock is not None:
                lock.release()
            break
        try:
            left = max(0.1, deadline_s - (clock() - t0))
            if conn is not None:
                conn.execute(f"PRAGMA busy_timeout = {int(max(100, min(attempt_busy_ms, left * 1000)))}")
            out = fn()
            if conn is not None and conn.in_transaction:
                conn.commit()
            if n > 1:
                log.info("%s saved after %s attempts (%.1fs)", what, n, clock() - t0)
            return out
        except sqlite3.OperationalError as e:
            _rollback(conn)
            if not is_locked(e):
                raise
            last = e
            log.warning("%s: database busy (attempt %s): %s", what, n, e)
        except BaseException:
            _rollback(conn)
            raise
        finally:
            if conn is not None:
                try:
                    conn.execute(f"PRAGMA busy_timeout = {DEFAULT_BUSY_MS}")
                except Exception as exc:  # noqa: BLE001
                    log.warning("couldn't restore busy_timeout: %s", exc)
            WRITER.release()
            if lock is not None:
                lock.release()
        pause = min(5.0, 0.25 * (2 ** (n - 1)))
        left = deadline_s - (clock() - t0)
        if left <= 0:
            break
        sleep(min(pause, left))
    waited = clock() - t0
    log.error("%s NOT saved: database busy for %.0fs (%s attempts): %s", what, waited, n, last)
    raise WriteBusy(f"The database stayed busy for {waited:.0f} s (another job is writing, e.g. Compact or a big "
                    f"data import), so your {what} was NOT saved. Please try again in a minute.")


def set_settings(repo, values: dict[str, Any]) -> None:
    """Write several user_setting keys in one transaction (all or nothing). Call inside user_write."""
    import json
    conn = repo.conn
    rows = [(k, json.dumps(v)) for k, v in values.items()]
    if conn.in_transaction:
        conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.executemany("INSERT INTO user_setting (key, value) VALUES (?,?) "
                         "ON CONFLICT(key) DO UPDATE SET value=excluded.value", rows)
        conn.commit()
    except BaseException:
        conn.rollback()
        raise

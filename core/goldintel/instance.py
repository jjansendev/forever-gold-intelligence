"""One server per database, atomically (GB-020, GB-022).

`<db>.pid` is opened and locked (`fcntl.flock` on macOS/Linux, `msvcrt.locking` on Windows) before
any start-up step touches the database: the post-update guard, a pending restore, the start-up
check, the migration. The lock is held for the life of the process (the OS releases it when the
process ends, however it ends), so exactly one of two simultaneous starts gets it; the other
reads the pid written there and says "already running" without touching the pidfile or the
database. A stale pidfile (the process is gone) is simply locked again by the next start.

Old versions wrote the pidfile without a lock: a live Gold Intel server named in it still counts as
running (cli._alive_goldintel), so an update never starts a second copy beside an old one.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

_HELD: dict[str, int] = {}          # resolved db path -> fd of the locked pidfile (this process)


def pidfile(db: str) -> Path:
    p = Path(db).resolve()
    return p.with_name(p.name + ".pid")


def _lock_fd(fd: int) -> bool:
    try:
        if sys.platform == "win32":
            import msvcrt
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)       # type: ignore[attr-defined]
        else:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def read_pid(db: str) -> int | None:
    try:
        return int(pidfile(db).read_text().split()[0])
    except (OSError, ValueError, IndexError):
        return None


def acquire(db: str) -> int | None:
    """Lock the pidfile of `db` for this process. Returns None when this process now holds it,
    else the pid of the process that does (0 if it can't be read). Re-entrant in one process."""
    if db == ":memory:":
        return None
    key = str(pidfile(db))
    if key in _HELD:
        return None
    try:
        fd = os.open(key, os.O_RDWR | os.O_CREAT, 0o600)
    except OSError:
        return None                       # read-only folder: no lock possible, behave as before
    if not _lock_fd(fd):
        os.close(fd)
        return read_pid(db) or 0
    try:
        os.ftruncate(fd, 0)
        os.lseek(fd, 0, os.SEEK_SET)
        os.write(fd, f"{os.getpid()}\n".encode())
        os.fsync(fd)
    except OSError:
        pass
    _HELD[key] = fd
    return None


def holds(db: str) -> bool:
    return db != ":memory:" and str(pidfile(db)) in _HELD


def locked_by_other(db: str) -> bool:
    """True while another process holds the lock of `db` (probe: lock and release at once)."""
    if db == ":memory:" or holds(db):
        return False
    try:
        fd = os.open(str(pidfile(db)), os.O_RDWR | os.O_CREAT, 0o600)
    except OSError:
        return False
    try:
        if not _lock_fd(fd):
            return True
        if sys.platform == "win32":
            import msvcrt
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)       # type: ignore[attr-defined]
        return False
    finally:
        os.close(fd)


def release(db: str) -> None:
    fd = _HELD.pop(str(pidfile(db)), None)
    if fd is not None:
        try:
            os.close(fd)
        except OSError:
            pass

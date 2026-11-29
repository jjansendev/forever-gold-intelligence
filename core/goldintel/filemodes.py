"""Owner-only file modes for copies of the database (GB-104 / SEC-005, GI-086).

The database itself is 0600 (db/repository.py). Backups are full copies of it (ledger, characters, gold),
so the backup folder is 0700 and every file in it 0600. ``fix_backup_modes`` repairs backups made by
older versions; the server runs it at start. No-ops on Windows, where %LOCALAPPDATA% is private already.
"""
from __future__ import annotations

import logging
import os
from pathlib import Path

log = logging.getLogger("goldintel.backup")
POSIX = os.name == "posix"


def private_dir(d: str | os.PathLike) -> None:
    if POSIX:
        try:
            os.chmod(d, 0o700)
        except OSError:
            pass


def private_file(f: str | os.PathLike) -> None:
    if POSIX:
        try:
            os.chmod(f, 0o600)
        except OSError:
            pass


def create_private_empty(f: str | os.PathLike) -> None:
    """An empty 0600 file (VACUUM INTO accepts an empty target and keeps its mode, so the copy is never
    readable by others, not even while it is written)."""
    fd = os.open(f, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    os.close(fd)
    private_file(f)


def fix_backup_modes(db_path) -> int:
    """Make an existing backup folder 0700 and its files 0600. Returns the files changed."""
    if not POSIX or not db_path or str(db_path) == ":memory:" or str(db_path).startswith("file:"):
        return 0
    from .backup import backup_dir
    d = Path(backup_dir(db_path))
    if not d.is_dir():
        return 0
    n = 0
    try:
        if d.stat().st_mode & 0o077:
            private_dir(d)
            n += 1
        for f in d.iterdir():
            try:
                if f.is_file() and not f.is_symlink() and f.stat().st_mode & 0o077:
                    private_file(f)
                    n += 1
            except OSError:
                continue
    except OSError as e:
        log.warning("backup: couldn't make the backup folder private: %s", e)
    if n:
        log.info("backup: made %d backup file(s)/folder owner-only", n)
    return n

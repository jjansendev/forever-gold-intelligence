"""Start again with a small database, keeping everything that is yours (0.27).

`fresh-db` builds a NEW database beside the old one and copies every table across EXCEPT the raw auction listings
(auction_observation: one row per listing per scan, almost all of a large database's bytes) and three caches that
rebuild themselves. Ledger, sales mail, own auctions, characters, professions, settings, watchlists, alerts, daily
price and demand history, and the import log all come across unchanged, so the new database is in the state the
app is in every day after retention has removed old scans: a state it already runs in.

The old file is never modified or deleted: it is renamed `<name>.before-fresh-<time>` and stays where it is.
Nothing is swapped unless the copy verifies (row counts per table, integrity check, foreign keys).
Gold Intel must be closed (the caller checks).
"""
from __future__ import annotations

import logging
import os
import sqlite3
import time

from .db.repository import SQLiteRepository

log = logging.getLogger("goldintel.freshdb")

# Not copied. Raw listings, and caches the app refills by itself; nothing a user entered or the addon recorded
# about the user lives in these.
SKIP = ("auction_observation",     # raw listings of every scan
        "opportunity_snapshot",    # pre-built pages
        "ingest_rejection",        # rejected rows of old imports
        "db_slow_query")           # diagnostics
NEVER = ("schema_migrations", "sqlite_sequence")   # the new database has its own


def _tables(conn: sqlite3.Connection, schema: str) -> list[str]:
    return [r[0] for r in conn.execute(f"SELECT name FROM {schema}.sqlite_master WHERE type='table' "
                                       f"AND name NOT LIKE 'sqlite_%' ORDER BY name")]


def _columns(conn: sqlite3.Connection, schema: str, table: str) -> list[str]:
    # table_xinfo's last field marks generated columns (2, 3): those cannot be inserted into
    return [r[1] for r in conn.execute(f'PRAGMA {schema}.table_xinfo("{table}")') if r[6] in (0, 1)]


def plan(db_path: str) -> dict:
    """What fresh-db would do: sizes and row counts, reading only."""
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        tables = _tables(conn, "main")
        page = conn.execute("PRAGMA page_size").fetchone()[0]
        try:
            # a table's bytes with its indexes
            sizes = dict(conn.execute("SELECT m.tbl_name, SUM(d.pgsize) FROM dbstat d JOIN sqlite_master m ON m.name=d.name "
                                      "GROUP BY m.tbl_name"))
        except sqlite3.Error:
            sizes = {}                                  # dbstat not compiled in: sizes unknown, not zero
        skipped = [t for t in tables if t in SKIP]
        return {"db": os.path.abspath(db_path), "bytes": os.path.getsize(db_path), "page_size": page,
                "tables": len(tables), "copied_tables": len([t for t in tables if t not in SKIP and t not in NEVER]),
                "skipped": {t: {"bytes": sizes.get(t)} for t in skipped}}
    finally:
        conn.close()


def build(old_path: str, new_path: str) -> dict:
    """Create `new_path` from `old_path` (which is only read). Returns per-table row counts. Raises on any mismatch."""
    if os.path.exists(new_path):
        raise FileExistsError(f"{new_path} already exists (left from an earlier run?): remove it first")
    t0 = time.time()
    repo = SQLiteRepository(new_path)                   # current schema, migrations and built-in reference data
    conn = repo.conn
    repo.commit()
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.execute("ATTACH DATABASE ? AS old", (old_path,))       # only ever read below
    counts: dict[str, int] = {}
    unknown: list[str] = []
    try:
        new_tables = set(_tables(conn, "main"))
        conn.execute("BEGIN")
        for t in _tables(conn, "old"):
            if t in SKIP or t in NEVER:
                continue
            if t not in new_tables:
                unknown.append(t)                       # a table this version does not have: left in the old file
                continue
            new_cols = set(_columns(conn, "main", t))
            cols = [c for c in _columns(conn, "old", t) if c in new_cols]
            if not cols:
                continue
            col_list = ", ".join(f'"{c}"' for c in cols)
            # built-in reference rows the new database already has are replaced by the old database's rows
            conn.execute(f'INSERT OR REPLACE INTO main."{t}" ({col_list}) SELECT {col_list} FROM old."{t}"')
            want = conn.execute(f'SELECT COUNT(*) FROM old."{t}"').fetchone()[0]
            got = conn.execute(f'SELECT COUNT(*) FROM main."{t}"').fetchone()[0]
            if got < want:
                raise RuntimeError(f"table {t}: copied {got} of {want} rows")
            counts[t] = want
        # ids keep counting from where they were (a new listing must not reuse an old obs_id / batch_id)
        for name, seq in conn.execute("SELECT name, seq FROM old.sqlite_sequence").fetchall():
            if name in new_tables:
                if conn.execute("UPDATE main.sqlite_sequence SET seq=MAX(seq, ?) WHERE name=?", (seq, name)).rowcount == 0:
                    conn.execute("INSERT INTO main.sqlite_sequence (name, seq) VALUES (?, ?)", (name, seq))
        conn.commit()
    except BaseException:
        conn.rollback()
        conn.execute("DETACH DATABASE old")
        repo.close()
        for suffix in ("", "-wal", "-shm"):
            if os.path.exists(new_path + suffix):
                os.remove(new_path + suffix)            # our own unfinished file only
        raise
    conn.execute("DETACH DATABASE old")
    conn.execute("PRAGMA foreign_keys = ON")
    bad = conn.execute("PRAGMA integrity_check").fetchone()[0]
    fk = conn.execute("PRAGMA foreign_key_check").fetchall()
    # rows that pointed at a raw listing (none do today) would show here; listings themselves are gone by design
    fk = [r for r in fk if r[2] != "auction_observation"]
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    repo.close()
    if bad != "ok" or fk:
        for suffix in ("", "-wal", "-shm"):
            if os.path.exists(new_path + suffix):
                os.remove(new_path + suffix)
        raise RuntimeError(f"the new database failed its checks (integrity: {bad}; foreign keys: {len(fk)}): nothing was changed")
    return {"tables": counts, "rows": sum(counts.values()), "not_in_this_version": unknown,
            "bytes": os.path.getsize(new_path), "seconds": round(time.time() - t0, 1)}


def swap(db_path: str, new_path: str, now: float | None = None) -> str:
    """Put the new database in place. The old one is renamed, never deleted. Returns the old file's new name."""
    old = sqlite3.connect(db_path)
    try:
        old.execute("PRAGMA wal_checkpoint(TRUNCATE)")  # fold its change log in, so the kept file is complete by itself
    finally:
        old.close()
    kept = f"{db_path}.before-fresh-{time.strftime('%Y%m%d-%H%M%S', time.localtime(now))}"
    if os.path.exists(kept):
        raise FileExistsError(kept)
    os.rename(db_path, kept)
    for suffix in ("-wal", "-shm"):
        if os.path.exists(db_path + suffix):
            os.rename(db_path + suffix, kept + suffix)
    os.rename(new_path, db_path)
    log.info("fresh-db: %s is now the database; the previous one is kept as %s", db_path, kept)
    return kept

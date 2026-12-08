"""Per-process cache of reference data (C1): market rows, item rows, recipes, professions and vendor prices.

A page reads the same few rows thousands of times (`SELECT * FROM market WHERE market_id=?` ran ~12,000 times over
one round of the dashboard's pages). They change only when a catalogue or hub sync, an addon import or a setting
writes them, so they are kept here between reads, shared by every connection of this process.

Never older than the database. Before every use the connection asks SQLite whether anything changed:
`PRAGMA data_version` (it changes when ANY other connection commits, in this process or another one: another
program writing the same file is seen too) and the connection's own `total_changes` (its own writes, also
uncommitted ones). A change, or a connection that has not checked before, empties the whole cache (one
generation, `_epoch`); a value read before a change is never stored after it (a fill carries the generation it
was read under). Inside an open write transaction the cache isn't used: that connection sees its own uncommitted
rows, which other connections must not be served.

The check costs one PRAGMA (~4 µs on the app's traced connection); an uncached market row cost ~9 µs, the item
rows of a page a query per 500 ids, the recipe list (recipes, reagents, outputs) tens of milliseconds.
"""
from __future__ import annotations

import threading
from typing import Any

_lock = threading.Lock()
_epoch = [0]                     # one counter for every database: a generation is never reused
_dbs: dict[str, tuple[int, dict]] = {}   # database (repo.cache_id) -> (generation, {kind: {key: value}})
MAX_ENTRIES = 200_000            # per kind; past it that kind is emptied (item rows: ~1 KB each)
MAX_DATABASES = 64               # in-memory databases (tests) each get their own
_MISSING = object()
MISSING = _MISSING
stats = {"hits": 0, "misses": 0, "clears": 0, "bypass": 0}


def invalidate() -> None:
    """Forget everything (every database)."""
    with _lock:
        _epoch[0] += 1
        _dbs.clear()
        stats["clears"] += 1


def _db(repo) -> str:
    return getattr(repo, "cache_id", None) or f"obj:{id(repo)}"


def generation(repo) -> tuple[str, int] | None:
    """The cache generation this connection may use now, or None (don't use the cache: a write is open here, or
    the database can't be asked). Empties this database's cache when it changed since this connection last
    looked, or when this connection hasn't looked before."""
    conn = getattr(repo, "conn", None)
    if conn is None:
        return None
    try:
        if conn.in_transaction:
            stats["bypass"] += 1
            return None
        cur = repo.__dict__.get("_refcache_cur")
        if cur is None or cur.connection is not conn:
            cur = repo.__dict__["_refcache_cur"] = conn.cursor()     # reused: ~1 µs less than conn.execute
            cur.row_factory = None
        dv = cur.execute("PRAGMA data_version").fetchone()[0]
        tc = conn.total_changes
    except Exception:  # noqa: BLE001 - closed, or not a sqlite3 connection: read the database
        return None
    db = _db(repo)
    state = (id(conn), dv, tc)
    with _lock:
        cur = _dbs.get(db)
        if cur is None or repo.__dict__.get("_refcache_state") != state:
            _epoch[0] += 1
            if len(_dbs) >= MAX_DATABASES and db not in _dbs:
                _dbs.clear()
            cur = _dbs[db] = (_epoch[0], {})
            stats["clears"] += 1
            repo.__dict__["_refcache_state"] = state
        return db, cur[0]


def get(gen: tuple[str, int] | None, kind: str, key) -> Any:
    """The cached value, or MISSING."""
    if gen is None:
        return _MISSING
    with _lock:
        cur = _dbs.get(gen[0])
        if cur is None or cur[0] != gen[1]:
            return _MISSING
        v = cur[1].get(kind, {}).get(key, _MISSING)
    stats["hits" if v is not _MISSING else "misses"] += 1
    return v


def put(gen: tuple[str, int] | None, kind: str, key, value) -> None:
    """Store a value read under generation `gen` (dropped when the cache was emptied since)."""
    if gen is not None:
        put_many(gen, kind, {key: value})


def put_many(gen: tuple[str, int] | None, kind: str, items: dict) -> None:
    if gen is None or not items:
        return
    with _lock:
        cur = _dbs.get(gen[0])
        if cur is None or cur[0] != gen[1]:
            return
        d = cur[1].setdefault(kind, {})
        if len(d) + len(items) > MAX_ENTRIES:
            d.clear()
        d.update(items)

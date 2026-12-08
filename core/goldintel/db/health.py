"""Database health: the write-ahead log's size, a slow-query log, the full integrity check and the health
report (GET /api/db/health, docs/API.md).

Write-ahead log (WAL, D1). Writes go to `<db>-wal` first and are copied into the database at a checkpoint.
SQLite checkpoints on its own every ~4 MB, but a big import (one long write) can leave the file hundreds of MB,
and it stays that size on disk. JOURNAL_SIZE_LIMIT (set on every file connection, db/repository.py) makes
SQLite cut it back after each checkpoint; `checkpoint()` runs one after imports (workers/start.py: the
post-commit jobs) and in maintenance: PASSIVE (never waits for readers), TRUNCATE when the file is over
WAL_TRUNCATE_OVER and no transaction is open on the connection.

Slow-query log (D2/S3). Every connection the repository opens times each statement (TimedConnection, about a
microsecond a statement); one that takes slow_ms() or more (GOLDINTEL_SLOW_QUERY_MS, default 200) is counted
per statement shape (numbers and strings replaced by ?, IN lists folded), with where it ran: the page
(api/server.py labels each request) or the background job (the thread's name, or a `where()` label). The
counts live in memory and are written to db_slow_query every few minutes by maintenance, in a write turn of
their own and never from inside another transaction; the table keeps the costliest SLOW_KEEP shapes seen in
the last SLOW_DAYS days. A SELECT run through `conn.execute` is timed to its first row; the repository's
query() helper (app_repo.fetch_dicts) times the whole read, rows included.

Integrity (D7). `integrity_check()` runs PRAGMA integrity_check under a time budget (interrupted after
INTEGRITY_BUDGET_S or as soon as the dashboard is used: it runs again next time). Maintenance runs it weekly
while the app is serving and nobody has used the dashboard for IDLE_BEFORE_INTEGRITY_S (the idle hook the
server registers: set_idle_hook). The result is the setting db.integrity {at, ok, problems, seconds}.
"""
from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager, nullcontext

log = logging.getLogger("goldintel.db.health")

DAY_MS = 86_400_000
JOURNAL_SIZE_LIMIT = 64 * 1024 * 1024       # bytes the WAL file is cut back to after a checkpoint
WAL_TRUNCATE_OVER = 128 * 1024 * 1024       # a checkpoint truncates the WAL to 0 bytes when it is bigger than this
WAL_AFTER_IMPORT_MIN = 16 * 1024 * 1024     # after an import: no checkpoint of our own below this (SQLite's do)
SLOW_MS = 200
SLOW_KEEP = 200                             # statement shapes kept in memory and in db_slow_query
SLOW_DAYS = 14                              # db_slow_query rows not seen for this long are deleted
SLOW_REPORT = 15                            # shapes in the health report
INTEGRITY_EVERY_MS = 7 * DAY_MS
INTEGRITY_BUDGET_S = 600.0
IDLE_BEFORE_INTEGRITY_S = 600.0             # the dashboard unused this long before the weekly check starts
STALE_ADVICE_MS = 8 * DAY_MS


def _env_ms() -> int:
    try:
        return max(1, int(os.environ.get("GOLDINTEL_SLOW_QUERY_MS", str(SLOW_MS))))
    except ValueError:
        return SLOW_MS


_threshold = [float(_env_ms())]


def slow_ms() -> float:
    """Statements at least this long (ms) are counted (GOLDINTEL_SLOW_QUERY_MS, default 200)."""
    return _threshold[0]


def set_slow_ms(ms: float | None = None) -> None:
    """Re-read GOLDINTEL_SLOW_QUERY_MS, or set the threshold (tests)."""
    _threshold[0] = float(ms if ms is not None else _env_ms())


# ── where a statement runs (the page or the job) ─────────────────────────────
_where = threading.local()


@contextmanager
def where(label: str) -> Iterator[None]:
    """`with where("GET /api/overview"):` statements of this thread are counted under `label`."""
    prev = getattr(_where, "label", None)
    _where.label = label
    try:
        yield
    finally:
        _where.label = prev


def current_where() -> str:
    label = getattr(_where, "label", None)
    if label:
        return label
    name = threading.current_thread().name
    return name[len("goldintel-"):] if name.startswith("goldintel-") else name


# ── slow-query log ───────────────────────────────────────────────────────────
_slow_lock = threading.Lock()
_slow: dict[str, dict] = {}
_NUM = re.compile(r"(?<![\w.])-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?\b")
_STR = re.compile(r"'(?:[^']|'')*'")
_HEX = re.compile(r"\b[xX]'[0-9a-fA-F]*'")
_INLIST = re.compile(r"\(\s*\?(?:\s*,\s*\?)+\s*\)")
_VALUES = re.compile(r"VALUES\s*\(\s*\?(?:\s*,\s*\?)*\s*\)(?:\s*,\s*\(\s*\?(?:\s*,\s*\?)*\s*\))+", re.I)
_WS = re.compile(r"\s+")


def shape(sql: str) -> str:
    """The statement with literals replaced, IN lists and VALUES rows folded and whitespace squeezed: one entry
    per query however many values it was run with."""
    s = _HEX.sub("?", sql)
    s = _STR.sub("?", s)
    s = _NUM.sub("?", s)
    s = _VALUES.sub("VALUES (?...)", s)
    s = _INLIST.sub("(?...)", s)
    return _WS.sub(" ", s).strip()[:500]


def note(sql, ms: float, label: str | None = None) -> None:
    """Count one statement that took `ms` milliseconds (callers pass only slow ones)."""
    if not isinstance(sql, str):
        return
    k = shape(sql)
    now = int(time.time() * 1000)
    w = label or current_where()
    with _slow_lock:
        e = _slow.get(k)
        if e is None:
            if len(_slow) >= SLOW_KEEP:          # full: forget the least costly shape, unless this one costs less
                drop = min(_slow, key=lambda x: _slow[x]["total_ms"])
                if _slow[drop]["total_ms"] > ms:
                    return
                _slow.pop(drop)
            e = _slow[k] = {"sql": k, "count": 0, "total_ms": 0.0, "max_ms": 0.0, "last_at": 0, "where": {}}
        e["count"] += 1
        e["total_ms"] += ms
        e["max_ms"] = max(e["max_ms"], ms)
        e["last_at"] = now
        e["where"][w] = e["where"].get(w, 0) + 1
    if ms >= 10 * slow_ms():
        log.info("slow query (%d ms, %s): %s", ms, w, k[:200])


def slow_snapshot() -> list[dict]:
    """What is counted in memory since the last flush."""
    with _slow_lock:
        return [{**e, "where": dict(e["where"])} for e in _slow.values()]


def reset_slow() -> None:
    with _slow_lock:
        _slow.clear()


class TimedConnection(sqlite3.Connection):
    """A connection that times every execute/executemany and counts the slow ones (module doc). The repository
    opens every connection with it (`sqlite3.connect(..., factory=TimedConnection)`)."""

    def execute(self, sql, parameters=(), /):  # type: ignore[override]
        t = time.perf_counter()
        try:
            return super().execute(sql, parameters)
        finally:
            ms = (time.perf_counter() - t) * 1000
            if ms >= _threshold[0]:
                note(sql, ms)

    def executemany(self, sql, parameters, /):  # type: ignore[override]
        t = time.perf_counter()
        try:
            return super().executemany(sql, parameters)
        finally:
            ms = (time.perf_counter() - t) * 1000
            if ms >= _threshold[0]:
                note(sql, ms)


def flush_slow(repo, now: int | None = None, turn: Callable[[], AbstractContextManager] | None = None) -> int:
    """Add what is counted in memory to db_slow_query (one short write of its own) and keep that table bounded:
    the SLOW_KEEP costliest shapes, none unseen for SLOW_DAYS. Never inside a transaction of the caller's
    (returns 0 and keeps the counts for next time). `turn`: the write turn to take (maintenance passes the writer
    queue's background turn). Returns the shapes written."""
    if repo.conn.in_transaction:
        return 0
    with _slow_lock:
        pending = list(_slow.values())
        _slow.clear()
    if not pending:
        return 0
    now = now or int(time.time() * 1000)
    rows = [(e["sql"], e["count"], round(e["total_ms"], 1), round(e["max_ms"], 1), e["last_at"],
             json.dumps(dict(sorted(e["where"].items(), key=lambda kv: -kv[1])[:8]))) for e in pending]
    try:
        with (turn or nullcontext)():
            c = repo.conn
            old = {r[0]: json.loads(r[1] or "{}") for r in c.execute(
                "SELECT sql, where_json FROM db_slow_query WHERE sql IN (SELECT value FROM json_each(?))",
                (json.dumps([r[0] for r in rows]),))}
            merged = []
            for sql, n, tot, mx, last, wj in rows:
                w = old.get(sql, {})
                for k, v in json.loads(wj).items():
                    w[k] = w.get(k, 0) + v
                merged.append((sql, n, tot, mx, last, json.dumps(dict(sorted(w.items(), key=lambda kv: -kv[1])[:8]))))
            c.executemany(
                """INSERT INTO db_slow_query (sql, count, total_ms, max_ms, last_at, where_json) VALUES (?,?,?,?,?,?)
                   ON CONFLICT(sql) DO UPDATE SET count = count + excluded.count,
                     total_ms = total_ms + excluded.total_ms, max_ms = MAX(max_ms, excluded.max_ms),
                     last_at = MAX(last_at, excluded.last_at), where_json = excluded.where_json""", merged)
            c.execute("DELETE FROM db_slow_query WHERE last_at < ?", (now - SLOW_DAYS * DAY_MS,))
            c.execute("DELETE FROM db_slow_query WHERE sql NOT IN "
                      "(SELECT sql FROM db_slow_query ORDER BY total_ms DESC LIMIT ?)", (SLOW_KEEP,))
            c.commit()
    except sqlite3.Error as e:          # a database before migration 17, or locked: counted again next time
        if repo.conn.in_transaction:
            repo.conn.rollback()
        log.info("slow queries not stored yet: %s", e)
        for e2 in pending:
            _requeue(e2)
        return 0
    return len(rows)


def _requeue(e: dict) -> None:
    with _slow_lock:
        m = _slow.get(e["sql"])
        if m is None:
            _slow[e["sql"]] = e
            return
        m["count"] += e["count"]
        m["total_ms"] += e["total_ms"]
        m["max_ms"] = max(m["max_ms"], e["max_ms"])
        m["last_at"] = max(m["last_at"], e["last_at"])
        for k, v in e["where"].items():
            m["where"][k] = m["where"].get(k, 0) + v


def slow_report(repo, limit: int = SLOW_REPORT) -> list[dict]:
    """The costliest statement shapes by total time: what is stored plus what is in memory since the last flush."""
    merged: dict[str, dict] = {}
    try:
        for r in repo.conn.execute("SELECT sql, count, total_ms, max_ms, last_at, where_json FROM db_slow_query"):
            merged[r[0]] = {"sql": r[0], "count": r[1], "total_ms": r[2], "max_ms": r[3], "last_at": r[4],
                            "where": json.loads(r[5] or "{}")}
    except sqlite3.Error:
        pass
    for e in slow_snapshot():
        m = merged.setdefault(e["sql"], {"sql": e["sql"], "count": 0, "total_ms": 0.0, "max_ms": 0.0, "last_at": 0,
                                         "where": {}})
        m["count"] += e["count"]
        m["total_ms"] += e["total_ms"]
        m["max_ms"] = max(m["max_ms"], e["max_ms"])
        m["last_at"] = max(m["last_at"], e["last_at"])
        for k, v in e["where"].items():
            m["where"][k] = m["where"].get(k, 0) + v
    out = sorted((m for m in merged.values() if m["count"]), key=lambda m: -m["total_ms"])[:limit]
    for m in out:
        m["avg_ms"] = round(m["total_ms"] / m["count"], 1)
        m["total_ms"] = round(m["total_ms"], 1)
        m["max_ms"] = round(m["max_ms"], 1)
        m["where"] = dict(sorted(m["where"].items(), key=lambda kv: -kv[1])[:5])
    return out


# ── write-ahead log ──────────────────────────────────────────────────────────
def wal_bytes(path: str) -> int:
    try:
        return os.path.getsize(str(path) + "-wal")
    except OSError:
        return 0


def checkpoint(repo, *, truncate: bool = False) -> dict:
    """Copy the WAL into the database file. PASSIVE never waits for anyone; TRUNCATE (asked for, or the file is
    over WAL_TRUNCATE_OVER) waits up to 2 s for readers and leaves a 0-byte WAL. Never with a transaction open on
    this connection (a checkpoint can't run inside one)."""
    path = getattr(repo, "path", ":memory:")
    if path == ":memory:" or str(path).startswith("file:"):
        return {"skipped": "in-memory database"}
    return checkpoint_conn(repo.conn, path, truncate=truncate)


def checkpoint_conn(conn, path: str, *, truncate: bool = False) -> dict:
    if conn.in_transaction:
        return {"skipped": "a transaction is open"}
    before = wal_bytes(path)
    mode = "TRUNCATE" if truncate or before > WAL_TRUNCATE_OVER else "PASSIVE"
    t = time.monotonic()
    old = conn.execute("PRAGMA busy_timeout").fetchone()[0]
    try:
        conn.execute("PRAGMA busy_timeout = 2000")
        busy, frames, done = conn.execute(f"PRAGMA wal_checkpoint({mode})").fetchone()
    except sqlite3.Error as e:
        return {"mode": mode, "error": str(e)[:200]}
    finally:
        try:
            conn.execute(f"PRAGMA busy_timeout = {int(old)}")
        except sqlite3.Error:
            pass
    return {"mode": mode, "busy": bool(busy), "frames": frames, "copied": done,
            "before_mb": round(before / 1e6, 1), "after_mb": round(wal_bytes(path) / 1e6, 1),
            "seconds": round(time.monotonic() - t, 2)}


def checkpoint_after_import(db_path: str, *, min_bytes: int = WAL_AFTER_IMPORT_MIN) -> dict | None:
    """After a big import (the post-commit jobs, workers/start.py): a checkpoint on a connection of its own when
    the WAL has grown past `min_bytes` (smaller ones are SQLite's own business). None when nothing was done."""
    if not db_path or db_path == ":memory:" or str(db_path).startswith("file:"):
        return None
    if wal_bytes(db_path) < min_bytes:
        return None
    try:
        conn = sqlite3.connect(db_path, timeout=5)
    except sqlite3.Error as e:
        log.info("checkpoint after import: %s", e)
        return None
    try:
        conn.execute(f"PRAGMA journal_size_limit = {JOURNAL_SIZE_LIMIT}")
        res = checkpoint_conn(conn, db_path)
    finally:
        conn.close()
    if res.get("before_mb", 0) >= 100:
        log.info("checkpoint after import: %s", res)
    return res


# ── the idle hook (D7) ───────────────────────────────────────────────────────
_idle_hook: list[Callable[[], float | None]] = []


def set_idle_hook(fn: Callable[[], float | None] | None) -> None:
    """The server registers how long the dashboard has been unused (seconds; 0 while a request runs). Without a
    hook (the CLI, tests, a process that doesn't serve) the weekly integrity check doesn't run."""
    _idle_hook.clear()
    if fn is not None:
        _idle_hook.append(fn)


def idle_for() -> float | None:
    if not _idle_hook:
        return None
    try:
        return _idle_hook[0]()
    except Exception:  # noqa: BLE001
        return None


# ── full integrity check (weekly, when idle) ───────────────────────────────────
def integrity_check(repo, budget_s: float = INTEGRITY_BUDGET_S, *,
                    stop_when: Callable[[], bool] | None = None, max_errors: int = 20) -> dict:
    """PRAGMA integrity_check (every page and index entry; minutes on a big database). Interrupted after
    `budget_s`, or as soon as `stop_when()` says so (the dashboard is used): then "ok" is None and "stopped" says
    why. Reads only; never inside a transaction of the caller's."""
    t = time.monotonic()
    done = threading.Event()
    why: list[str] = []

    def watch() -> None:
        while not done.wait(1.0):
            if time.monotonic() - t >= budget_s:
                why.append(f"time budget of {int(budget_s)} s used")
            elif stop_when is not None and stop_when():
                why.append("the dashboard was used")
            else:
                continue
            try:
                repo.conn.interrupt()
            except Exception as e:  # noqa: BLE001 - a closed connection has nothing left to stop
                log.info("integrity check: interrupt: %s", e)
            return
    th = threading.Thread(target=watch, daemon=True, name="goldintel-integrity-timer")
    th.start()
    at = int(time.time() * 1000)
    try:
        rows = [r[0] for r in repo.conn.execute(f"PRAGMA integrity_check({int(max_errors)})").fetchall()]
        ok = rows == ["ok"]
        res = {"at": at, "ok": ok, "problems": [] if ok else rows[:max_errors],
               "seconds": round(time.monotonic() - t, 1)}
    except sqlite3.OperationalError as e:
        res = {"at": at, "ok": None, "problems": [], "seconds": round(time.monotonic() - t, 1),
               "stopped": why[0] if why else str(e)[:120]}
    finally:
        done.set()
    return res


def integrity_due(repo, now: int) -> bool:
    last = repo.get_setting("db.integrity") or {}
    at = int(last.get("at") or 0)
    return not at or at > now + 5 * 60_000 or now - at >= INTEGRITY_EVERY_MS


def run_integrity(repo, now: int | None = None, budget_s: float = INTEGRITY_BUDGET_S,
                  stop_when: Callable[[], bool] | None = None) -> dict:
    """integrity_check, then the setting: db.integrity when it finished (ok or problems found), otherwise only
    db.integrity_attempt (so the weekly check is tried again at the next idle moment)."""
    res = integrity_check(repo, budget_s, stop_when=stop_when)
    try:
        if res["ok"] is None:
            repo.set_setting("db.integrity_attempt", res)
        else:
            repo.set_setting("db.integrity", res)
            if not res["ok"]:
                log.error("database integrity check found problems: %s", res["problems"][:5])
    except sqlite3.Error as e:
        log.warning("integrity result not stored: %s", e)
    return res


def maybe_integrity(repo, now: int) -> dict | None:
    """Maintenance's weekly check: only when due, while serving, and the dashboard unused for a while."""
    quiet = idle_for()
    if quiet is None or quiet < IDLE_BEFORE_INTEGRITY_S or not integrity_due(repo, now):
        return None
    return run_integrity(repo, now, stop_when=lambda: (idle_for() or 0.0) < 1.0)


# ── STRICT tables (S4) ───────────────────────────────────────────────────────
def supports_strict() -> bool:
    return sqlite3.sqlite_version_info >= (3, 37, 0)


def strict_tables(conn) -> list[str]:
    try:
        return [r[0] for r in conn.execute("SELECT name FROM pragma_table_list WHERE strict=1 AND schema='main' "
                                           "ORDER BY name").fetchall()]
    except sqlite3.Error:
        return []


# ── the report (Settings → Database) ──────────────────────────────────────────
def report(repo, *, full: bool = False, now: int | None = None, archive: dict | None = None) -> dict:
    """Size, free space, WAL, page size, statistics age, last integrity check and upkeep, slow queries, the plan
    check (db/plans.py), STRICT tables, the raw-listings archive (`archive`: db/archive.status, passed by the caller)
    and advice. `full` adds per-table and per-index sizes (dbstat reads the whole file: seconds on a big database).
    The JSON shape is in docs/API.md."""
    now = now or int(time.time() * 1000)
    c = repo.conn
    ps = c.execute("PRAGMA page_size").fetchone()[0]
    pc = c.execute("PRAGMA page_count").fetchone()[0]
    fl = c.execute("PRAGMA freelist_count").fetchone()[0]
    av = c.execute("PRAGMA auto_vacuum").fetchone()[0]
    path = getattr(repo, "path", ":memory:")
    on_disk = path != ":memory:" and not str(path).startswith("file:")
    checks = _plan_check(repo, on_disk)
    findings = [p for p in checks if p["full_scans"] or p.get("error")]
    out: dict = {
        "at": now,
        "sqlite": sqlite3.sqlite_version,
        "size_mb": round(ps * pc / 1e6, 1),
        "free_mb": round(ps * fl / 1e6, 1),
        "free_pct": round(100 * fl / pc, 1) if pc else 0.0,
        "page_size": ps,
        "auto_vacuum": {0: "none", 1: "full", 2: "incremental"}.get(av, str(av)),
        "journal_mode": c.execute("PRAGMA journal_mode").fetchone()[0],
        "wal_mb": round(wal_bytes(path) / 1e6, 1) if on_disk else 0.0,
        "wal_limit_mb": JOURNAL_SIZE_LIMIT // (1024 * 1024),
        "analyzed_at": repo.get_setting("db.analyzed_at"),
        "integrity": repo.get_setting("db.integrity") or None,
        "integrity_attempt": repo.get_setting("db.integrity_attempt") or None,
        "integrity_running": bool(INTEGRITY_RUNNING),
        "upkeep": repo.get_setting("db.upkeep") or None,
        "slow_ms": slow_ms(),
        "slow": slow_report(repo),
        "plans": {"checked": len(checks), "findings": findings},
        "strict_tables": strict_tables(c),
        "archive": archive,
    }
    if full:
        out["plans"]["all"] = checks
        out["tables"], out["indexes"] = sizes(c)
    advice = []
    if out["wal_mb"] * 1e6 > WAL_TRUNCATE_OVER:
        advice.append({"id": "checkpoint", "text": f"The write-ahead log is {out['wal_mb']} MB: fold it into the "
                                                   "database (Checkpoint)."})
    if out["free_pct"] >= 20 and out["free_mb"] >= 50:
        advice.append({"id": "compact", "text": f"{out['free_mb']} MB of the file is empty space: Compact gives it "
                                                "back to the disk."})
    an = out["analyzed_at"]
    if not an or now - int(an) > STALE_ADVICE_MS:
        advice.append({"id": "analyze", "text": "Query statistics are missing or over a week old: refresh them."})
    integ = out["integrity"] or {}
    if integ.get("ok") is False:
        advice.append({"id": "integrity", "text": "The last integrity check found problems: restore a backup "
                                                  "(Settings → Backups) and run the check again."})
    elif not integ.get("at") or now - int(integ["at"]) > STALE_ADVICE_MS:
        advice.append({"id": "integrity", "text": "No full integrity check in the last week: run one."})
    if findings:
        n = len(findings)
        advice.append({"id": "plans", "text": f"{n} busy quer{'y reads' if n == 1 else 'ies read'} a whole big table: "
                                              "refresh the statistics, then check again."})
    out["advice"] = advice
    return out


def _plan_check(repo, on_disk: bool) -> list[dict]:
    """The plan check on a short-lived read-only connection of its own (its EXPLAINs never push the request
    connection's prepared statements out of its cache); on the repository's connection for an in-memory database."""
    from . import plans
    if not on_disk:
        return plans.plan_check(repo.conn)
    try:
        from pathlib import Path
        conn = sqlite3.connect(Path(repo.path).resolve().as_uri() + "?mode=ro", uri=True, timeout=5)
    except (sqlite3.Error, ValueError, OSError):
        return plans.plan_check(repo.conn)
    try:
        return plans.plan_check(conn)
    finally:
        conn.close()


INTEGRITY_RUNNING: list[int] = []           # non-empty while the check started from the API runs


def sizes(conn) -> tuple[list[dict], list[dict]]:
    """(tables, indexes) with their size in MB, biggest first (dbstat: reads every page)."""
    try:
        rows = conn.execute("SELECT name, SUM(pgsize) FROM dbstat GROUP BY name").fetchall()
    except sqlite3.Error:
        return [], []
    kinds = {r[0]: (r[1], r[2]) for r in conn.execute("SELECT name, type, tbl_name FROM sqlite_master")}
    tables, indexes = [], []
    for name, size in sorted(rows, key=lambda r: -(r[1] or 0)):
        kind, tbl = kinds.get(name, ("table", name))
        if kind == "index":
            indexes.append({"name": name, "table": tbl, "mb": round((size or 0) / 1e6, 1)})
        else:
            tables.append({"name": name, "mb": round((size or 0) / 1e6, 1)})
    return tables, indexes

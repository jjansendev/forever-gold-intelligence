"""Database health (db/health.py): WAL size (D1), the slow-query log (D2/S3), the weekly integrity check (D7)."""
from __future__ import annotations

import json
import sqlite3
import threading
import time

import pytest

from goldintel import maintenance
from goldintel.db import health
from goldintel.db.repository import SQLiteRepository


@pytest.fixture(autouse=True)
def _clean():
    health.reset_slow()
    health.set_slow_ms(None)
    health.set_idle_hook(None)
    yield
    health.reset_slow()
    health.set_slow_ms(None)
    health.set_idle_hook(None)


@pytest.fixture
def repo(tmp_path):
    r = SQLiteRepository(str(tmp_path / "gi.db"))
    yield r
    r.close()


# ── D1: the write-ahead log ───────────────────────────────────────────────────
def test_every_file_connection_limits_the_wal(repo):
    assert repo.conn.execute("PRAGMA journal_size_limit").fetchone()[0] == health.JOURNAL_SIZE_LIMIT == 64 * 1024 * 1024
    assert repo.conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"


def _grow_wal(repo, mb: float) -> None:
    repo.conn.execute("CREATE TABLE IF NOT EXISTS t_pad (x BLOB)")
    repo.conn.executemany("INSERT INTO t_pad VALUES (randomblob(65536))", [()] * int(mb * 16))
    repo.conn.commit()


def test_checkpoint_passive_then_truncate_when_big(repo, monkeypatch):
    reader = sqlite3.connect(repo.path)
    reader.execute("BEGIN")
    reader.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()        # a reader holds a snapshot
    repo.conn.execute("PRAGMA wal_autocheckpoint = 0")
    _grow_wal(repo, 2)
    res = health.checkpoint(repo)
    assert res["mode"] == "PASSIVE" and res["busy"] is False and res["before_mb"] >= 2    # never waits for the reader
    reader.rollback()
    reader.close()
    monkeypatch.setattr(health, "WAL_TRUNCATE_OVER", 1024 * 1024)
    _grow_wal(repo, 2)
    res = health.checkpoint(repo)
    assert res["mode"] == "TRUNCATE" and res["after_mb"] == 0.0 and health.wal_bytes(repo.path) == 0


def test_checkpoint_never_inside_a_transaction(repo):
    repo.conn.execute("INSERT INTO user_setting VALUES ('x', '1')")
    assert repo.conn.in_transaction
    assert health.checkpoint(repo) == {"skipped": "a transaction is open"}
    repo.conn.rollback()
    mem = SQLiteRepository(":memory:")
    assert "skipped" in health.checkpoint(mem)


def test_checkpoint_after_import_only_past_the_threshold(repo):
    repo.conn.execute("PRAGMA wal_autocheckpoint = 0")
    _grow_wal(repo, 1)
    assert health.checkpoint_after_import(repo.path, min_bytes=64 * 1024 * 1024) is None
    res = health.checkpoint_after_import(repo.path, min_bytes=1024)
    assert res and res["mode"] == "PASSIVE" and res["copied"] == res["frames"]


# ── D2/S3: the slow-query log ─────────────────────────────────────────────────
def test_shape_folds_values_lists_and_space():
    a = health.shape("SELECT * FROM t WHERE a = 12 AND b='x''y' AND c IN (1, 2,3)\n  AND d=-4.5e3")
    b = health.shape("SELECT * FROM t WHERE a = 7 AND b='q' AND c IN (9) AND d=2")
    assert a == "SELECT * FROM t WHERE a = ? AND b=? AND c IN (?...) AND d=?"
    assert b == "SELECT * FROM t WHERE a = ? AND b=? AND c IN (?) AND d=?"
    assert health.shape("INSERT INTO t VALUES (?,?),(?,?),(?,?)") == "INSERT INTO t VALUES (?...)"
    assert health.shape("SELECT col1, t2.x FROM t2") == "SELECT col1, t2.x FROM t2"     # names keep their digits


def test_slow_statements_are_counted_by_shape_and_where(repo):
    health.set_slow_ms(0)                                   # every statement is "slow" here
    with health.where("GET /api/overview"):
        repo.conn.execute("SELECT * FROM user_setting WHERE key='a'").fetchall()
        repo.conn.execute("SELECT * FROM user_setting WHERE key='b'").fetchall()
        repo.query("SELECT COUNT(*) n FROM market WHERE market_id=?", ("x",))
    repo.conn.execute("SELECT * FROM user_setting WHERE key='c'").fetchall()
    snap = {e["sql"]: e for e in health.slow_snapshot()}
    e = snap["SELECT * FROM user_setting WHERE key=?"]
    assert e["count"] == 3 and e["where"]["GET /api/overview"] == 2 and e["max_ms"] >= 0
    assert sum(e["where"].values()) == 3
    assert "SELECT COUNT(*) n FROM market WHERE market_id=?" in snap          # the query() helper, rows included


def test_fast_statements_cost_nothing_and_are_not_counted(repo):
    health.set_slow_ms(10_000)
    for _ in range(100):
        repo.conn.execute("SELECT 1").fetchone()
    assert health.slow_snapshot() == []


def test_flush_writes_merges_and_bounds_the_table(repo, monkeypatch):
    now = int(time.time() * 1000)
    for i in range(5):
        health.note(f"SELECT {i} FROM t{i}", 300.0 + i, "job")
    assert health.flush_slow(repo, now) == 5
    assert health.slow_snapshot() == []                      # moved to the table
    health.note("SELECT 1 FROM t1", 1000.0, "GET /api/flips")
    assert health.flush_slow(repo, now) == 1
    r = repo.one("SELECT * FROM db_slow_query WHERE sql='SELECT ? FROM t1'")
    assert r["count"] == 2 and r["total_ms"] == 1301.0 and r["max_ms"] == 1000.0
    assert json.loads(r["where_json"]) == {"job": 1, "GET /api/flips": 1}
    rep = health.slow_report(repo)
    assert rep[0]["sql"] == "SELECT ? FROM t1" and rep[0]["avg_ms"] == 650.5
    # 14 days unseen: deleted; never more than SLOW_KEEP shapes
    repo.conn.execute("UPDATE db_slow_query SET last_at=? WHERE sql='SELECT ? FROM t0'", (now - 15 * 86_400_000,))
    repo.commit()
    monkeypatch.setattr(health, "SLOW_KEEP", 2)
    health.note("SELECT 9 FROM t9", 1.0, "job")
    health.flush_slow(repo, now)
    left = [r["sql"] for r in repo.query("SELECT sql FROM db_slow_query ORDER BY total_ms DESC")]
    assert left == ["SELECT ? FROM t1", "SELECT ? FROM t4"]


def test_flush_never_writes_inside_another_transaction(repo):
    health.note("SELECT 1", 500.0, "x")
    repo.conn.execute("INSERT INTO user_setting VALUES ('k', '1')")
    assert health.flush_slow(repo) == 0
    assert health.slow_snapshot()                            # kept for next time
    repo.conn.rollback()
    assert health.flush_slow(repo) == 1


def test_flush_before_migration_17_keeps_the_counts(tmp_path):
    r = SQLiteRepository(str(tmp_path / "x.db"))
    r.conn.execute("DROP TABLE db_slow_query")
    r.commit()
    health.note("SELECT 1", 500.0, "x")
    assert health.flush_slow(r) == 0
    assert [e["count"] for e in health.slow_snapshot()] == [1]
    r.close()


def test_the_memory_is_bounded():
    for i in range(health.SLOW_KEEP + 50):
        health.note(f"SELECT * FROM t{i}", 200.0 + i, "x")
    snap = health.slow_snapshot()
    assert len(snap) == health.SLOW_KEEP
    assert min(e["total_ms"] for e in snap) >= 250.0         # the cheapest ones made room


def test_env_threshold(monkeypatch):
    monkeypatch.setenv("GOLDINTEL_SLOW_QUERY_MS", "75")
    health.set_slow_ms()
    assert health.slow_ms() == 75
    monkeypatch.setenv("GOLDINTEL_SLOW_QUERY_MS", "abc")
    health.set_slow_ms()
    assert health.slow_ms() == health.SLOW_MS


def test_requests_are_labelled_by_route(tmp_path):
    from goldintel.api.server import App
    health.set_slow_ms(0)
    app = App(str(tmp_path / "gi.db"))
    app.dispatch("GET", "/api/status", {}, b"")
    try:
        app.dispatch("GET", "/api/events/12/plan", {}, b"")               # 409 on an empty database: still counted
    except Exception:  # noqa: BLE001
        pass
    wheres = {w for e in health.slow_snapshot() for w in e["where"]}
    assert "GET /api/status" in wheres and "GET /api/events/{id}/plan" in wheres
    app.release_thread()


# ── D7: the integrity check ──────────────────────────────────────────────────
def test_integrity_check_ok(repo):
    res = health.run_integrity(repo)
    assert res["ok"] is True and res["problems"] == [] and res["seconds"] >= 0
    assert repo.get_setting("db.integrity")["ok"] is True


def test_integrity_check_is_stopped_when_asked(repo):
    # a check that would take long: stop_when fires at its first look (after ~1 s)
    big = sqlite3.connect(repo.path)
    big.execute("CREATE TABLE pad (x BLOB)")
    big.executemany("INSERT INTO pad VALUES (randomblob(4096))", [()] * 20000)
    big.execute("CREATE INDEX ix_pad ON pad (x)")
    big.commit()
    big.close()
    slow = threading.Event()

    def stop():
        slow.set()
        return True
    orig = repo.conn

    class Slow:                                              # integrity_check reads through repo.conn
        def __init__(self, c):
            self.c = c

        def execute(self, sql, *a):
            if sql.startswith("PRAGMA integrity_check"):
                end = time.monotonic() + 5
                while not slow.is_set() and time.monotonic() < end:
                    time.sleep(0.05)
                raise sqlite3.OperationalError("interrupted")
            return self.c.execute(sql, *a)

        def interrupt(self):
            self.c.interrupt()

        def __getattr__(self, k):
            return getattr(self.c, k)
    repo.conn = Slow(orig)
    try:
        res = health.run_integrity(repo, stop_when=stop)
    finally:
        repo.conn = orig
    assert res["ok"] is None and res["stopped"] == "the dashboard was used"
    assert repo.get_setting("db.integrity") is None                    # not a result: tried again next time
    assert repo.get_setting("db.integrity_attempt")["stopped"]


def test_weekly_check_only_while_serving_idle_and_due(repo):
    now = int(time.time() * 1000)
    assert health.maybe_integrity(repo, now) is None                   # no server: never
    health.set_idle_hook(lambda: 5.0)
    assert health.maybe_integrity(repo, now) is None                   # the dashboard was just used
    health.set_idle_hook(lambda: 3600.0)
    assert health.maybe_integrity(repo, now)["ok"] is True             # idle and never checked: runs
    assert health.maybe_integrity(repo, now + 86_400_000) is None      # checked a day ago: not due
    assert health.maybe_integrity(repo, now + 8 * 86_400_000)["ok"] is True


def test_upkeep_flushes_checkpoints_and_records(repo):
    health.note("SELECT 1", 900.0, "x")
    out = maintenance.upkeep(repo)
    assert out["slow_flushed"] == 1 and out["checkpoint"]["mode"] == "PASSIVE" and "integrity" not in out
    assert repo.get_setting("db.upkeep")["at"] == out["at"]
    assert repo.one("SELECT count FROM db_slow_query")["count"] == 1


def test_report_shape(repo):
    from goldintel.db import archive
    r = health.report(repo, full=True, archive=archive.status(repo.path))
    for k in ("sqlite", "size_mb", "free_mb", "free_pct", "page_size", "auto_vacuum", "journal_mode", "wal_mb",
              "analyzed_at", "integrity", "upkeep", "slow", "plans", "strict_tables", "archive", "advice",
              "tables", "indexes"):
        assert k in r, k
    assert {a["id"] for a in r["advice"]} == {"analyze", "integrity"}  # a new database: no statistics, no check yet
    assert r["auto_vacuum"] == "incremental" and r["plans"]["findings"] == [] and r["archive"]["files"] == 0

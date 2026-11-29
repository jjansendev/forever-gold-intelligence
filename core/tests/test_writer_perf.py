"""Writer model and performance (audit Prompt 15: GI-017, GI-019, GI-021, GI-051, GI-052; roadmap
P4-01, P4-03, P4-04, P4-05): the writer queue (user priority, hand-over between slices, Compact pause),
calibration's read-then-write structure, post-commit jobs, idle writes only on change, the
byte-bounded memo, migrate-without-write, the (batch_id, auction_ref) index on old layouts with
query-plan checks, the debounced/yielding warmer and the warm process."""
import json
import os
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CORE = ROOT / "core"

from goldintel import supervisor, writer  # noqa: E402
from goldintel.db import repository as R  # noqa: E402
from goldintel.db.repository import SQLiteRepository  # noqa: E402
from goldintel.ingest.service import IngestService  # noqa: E402
from goldintel.markets import canonical_market  # noqa: E402
from goldintel.writer import BACKGROUND, JOB, USER, WriterQueue  # noqa: E402

H = 3_600_000
T0 = 1_795_000_000_000
HORDE = "forever.us.pvp.horde"


def wait_for(pred, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.01)
    return False


# ── writer queue ─────────────────────────────────────────────────────────────
def test_user_turn_goes_before_queued_background_turns():
    q = WriterQueue()
    order = []
    q.acquire("job A", BACKGROUND)

    def take(name, prio):
        q.acquire(name, prio)
        order.append(name)
        q.release()
    bg = threading.Thread(target=take, args=("job B", BACKGROUND))
    bg.start()
    assert wait_for(lambda: len(q.status()["waiting"]) == 1)
    us = threading.Thread(target=take, args=("cart", USER))
    us.start()
    assert wait_for(lambda: len(q.status()["waiting"]) == 2)
    assert [w["what"] for w in q.status()["waiting"]] == ["cart", "job B"]
    q.release()
    bg.join(2)
    us.join(2)
    assert order == ["cart", "job B"]


def test_a_turn_left_by_an_ended_thread_is_taken_back():
    q = WriterQueue()
    t = threading.Thread(target=lambda: q.acquire("crashed job", BACKGROUND))
    t.start()
    t.join()
    q._since -= 2                                         # held "for a while"
    assert q.acquire("cart", USER, timeout=3)
    q.release()
    assert q.stats["reclaimed"] == 1


def test_turns_are_reentrant_and_release_checks_the_owner():
    q = WriterQueue()
    with q.turn("outer", JOB):
        with q.turn("inner", BACKGROUND):
            assert q.holds()
        assert q.holds()
    assert not q.holds()
    with pytest.raises(RuntimeError):
        q.release()


@pytest.mark.perf  # wall-clock bound (GB-185)
def test_background_job_hands_its_turn_to_a_waiting_user_between_slices():
    q = WriterQueue()
    log, stop = [], threading.Event()

    def job():
        with q.turn("rollups", BACKGROUND):
            for i in range(200):
                if stop.is_set():
                    break
                time.sleep(0.01)                     # one slice of work
                log.append(("slice", i))
                q.handoff()
    t = threading.Thread(target=job)
    t.start()
    assert wait_for(lambda: len(log) >= 3)
    t0 = time.monotonic()
    with q.turn("cart", USER):
        waited = time.monotonic() - t0
        log.append(("user", None))
    stop.set()
    t.join(5)
    assert waited < 0.5                              # one slice, not the whole job (2 s)
    i = log.index(("user", None))
    assert 0 < i < len(log) - 1 or stop.is_set()     # the job went on after the user's write
    assert q.stats["handoffs"] >= 1


def test_handoff_commits_an_open_transaction_first(tmp_path):
    db = str(tmp_path / "h.db")
    repo = SQLiteRepository(db)
    q = WriterQueue()
    seen = {}

    def user():
        with q.turn("cart", USER):
            seen["in_tx"] = repo.conn.in_transaction
    with q.turn("job", BACKGROUND):
        repo.conn.execute("INSERT INTO user_setting (key, value) VALUES ('a', '1')")
        t = threading.Thread(target=user)
        t.start()
        assert wait_for(lambda: q.user_waiting())
        assert q.handoff(repo.conn)
    t.join(2)
    assert seen["in_tx"] is False and repo.get_setting("a") == 1


def test_pause_blocks_background_turns_and_worker_cycles_but_not_users(monkeypatch):
    q = WriterQueue()
    monkeypatch.setattr(writer, "WRITER", q)
    got = []
    gate = threading.Event()

    def compact():
        with q.pause_background("compact"):
            with q.turn("compact", BACKGROUND):      # the pausing thread itself still writes
                got.append("compact")
            gate.wait(5)
    c = threading.Thread(target=compact)
    c.start()
    assert wait_for(lambda: q.paused() == "compact" and got == ["compact"])
    assert not q.acquire("hub import", BACKGROUND, timeout=0.2)
    assert q.acquire("cart", USER, timeout=0.5)
    q.release()
    w = supervisor.Worker("autowatch")
    ran = []
    t = threading.Thread(target=lambda: w.run(lambda: ran.append(1)))
    t.start()
    assert wait_for(lambda: w.state() == "paused")
    assert ran == []
    gate.set()
    c.join(5)
    t.join(5)
    assert ran == [1] and w.state() == "ok" and q.paused() is None


@pytest.mark.perf  # wall-clock bound (GB-185)
def test_background_slice_with_an_open_transaction_does_not_wait(tmp_path, monkeypatch):
    """A thread already holding SQLite's lock must not wait for a turn (that would deadlock)."""
    q = WriterQueue()
    monkeypatch.setattr(writer, "WRITER", q)
    repo = SQLiteRepository(str(tmp_path / "d.db"))
    repo.conn.execute("INSERT INTO user_setting (key, value) VALUES ('b', '1')")
    other = threading.Thread(target=lambda: q.acquire("someone", BACKGROUND))
    other.start()
    other.join(1)
    t0 = time.monotonic()
    with writer.background("x", conn=repo.conn):
        pass
    assert time.monotonic() - t0 < 0.5 and q.stats["ungated"] == 1
    repo.conn.commit()


@pytest.mark.perf  # wall-clock bound (GB-185)
def test_user_write_is_queued_ahead_of_a_running_rollup(tmp_path):
    """The cart save during a long background rollup: saved after one slice, not after the rollup."""
    from goldintel.services import Services
    from goldintel.userwrite import set_settings, user_write
    db = str(tmp_path / "r.db")
    repo = SQLiteRepository(db)
    repo.upsert_market(canonical_market("us", "pvp", "horde"))
    ing = IngestService(repo, clock=lambda: T0 + H)
    ids = []
    for i in range(6):
        obs = [{"item_id": k, "quantity": 5, "unit_buyout": 100 + k, "auction_ref": f"x{i}:{k}"} for k in range(1, 300)]
        ids.append(ing.import_bytes("addon", json.dumps({"observed_at": T0 - i * 60_000, "complete": True,
                                                        "observations": obs}).encode(),
                                    parser="json", market_id=HORDE, scope="all").batch_id)
    done = []

    def rollup():
        r2 = SQLiteRepository(db)
        svc = Services(r2, clock=lambda: T0 + H)
        real = svc.h.rollup_day

        def slow(*a, **k):
            time.sleep(0.003)
            return real(*a, **k)
        svc.h.rollup_day = slow
        done.append(svc.refresh_rollups(batch_ids=ids))
        r2.close()
    t = threading.Thread(target=rollup)
    t.start()
    assert wait_for(lambda: writer.WRITER.status()["holder"] == "rollups")
    page = SQLiteRepository(db)
    t0 = time.monotonic()
    user_write(page, lambda: set_settings(page, {"cart": [1, 2, 3]}), what="cart")
    waited = time.monotonic() - t0
    assert t.is_alive(), "the rollup should still be running"
    t.join(60)
    assert waited < 1.0 and page.get_setting("cart") == [1, 2, 3] and done and done[0] > 250


def test_api_write_lock_takes_a_user_turn(tmp_path):
    from goldintel.api.server import App
    app = App(str(tmp_path / "a.db"))
    with app.write_lock:
        assert writer.WRITER.holds()
        st = writer.WRITER.status()
        assert st["holder"] == "api" and st["holder_priority"] == "user"
    assert not writer.WRITER.holds() and not app.write_lock.locked()
    assert app.write_lock.acquire(timeout=1)
    app.write_lock.release()


# ── calibration: every read first, then one short write ─────────────────────────
def _calibration_scenario():
    """test_calibration's three auctions (sold, cancelled, expired) with snapshots and mail."""
    from test_calibration import H as CH, MIN, T, T_S, _snap, _sv
    from goldintel.companion.importer import import_export
    repo = SQLiteRepository()
    repo.upsert_market(canonical_market("us", "pvp", "horde"))
    comp = (50, 1900, "VERY_LONG")
    _snap(repo, T - 10 * MIN, [comp, (101, 2000, "LONG"), (102, 2000, "LONG"), (103, 2000, "LONG")])
    _snap(repo, T + 45 * MIN, [comp, (101, 2000, "LONG"), (103, 2000, "LONG")])
    _snap(repo, T + 110 * MIN, [comp, (103, 2000, "LONG")])
    _snap(repo, T + 430 * MIN, [comp])
    owned = [f"2589,20,2000,0,{7 * 3600},{aid}" for aid in (101, 102, 103)]
    mail = {"sales": [{"t": T_S + 7200, "id": 2589, "name": "Linen Cloth", "qty": 20, "gross": 2000, "cut": 100,
                       "net": 1900, "house": "Horde Auction House"}],
            "returns": [{"t": T_S + 1800, "id": 2589, "name": "Linen Cloth", "qty": 20, "why": "cancelled",
                         "house": "Horde Auction House"},
                        {"t": T_S + 7 * 3600, "id": 2589, "name": "Linen Cloth", "qty": 20, "why": "expired",
                         "house": "Horde Auction House"}]}
    import_export(repo, _sv(T_S, owned))
    import_export(repo, _sv(T_S + 8 * 3600, [], mail))
    return repo, T + 9 * CH


def test_calibration_reads_with_no_write_transaction_open():
    """GI-017(a): the write transaction used to stay open across the next rows' probes (1.4 s each
    on an old-layout database). Now every read runs with no transaction open; the writes come after."""
    from goldintel.market import calibration as cal
    repo, now = _calibration_scenario()
    repo.conn.execute("UPDATE own_auction_track SET snap_gone_at=NULL, snap_class=NULL, snap_last_at=NULL, "
                      "outcome=NULL, outcome_source=NULL, mail_id=NULL")
    repo.conn.execute("DELETE FROM own_auction_hist_match")
    repo.conn.commit()
    states = []
    real_one, real_query = repo.one, repo.query

    def one(*a, **k):
        states.append(repo.conn.in_transaction)
        return real_one(*a, **k)

    def query(*a, **k):
        states.append(repo.conn.in_transaction)
        return real_query(*a, **k)
    repo.one, repo.query = one, query
    out = cal.refresh(repo, now)
    assert out["evidence"] == 3 and out["matched"] == 3
    assert len(states) > 10 and not any(states), "a read ran while a write transaction was open"
    assert not repo.conn.in_transaction
    rows = {r["auction_id"]: r for r in real_query("SELECT * FROM own_auction_track")}
    assert (rows[101]["outcome"], rows[101]["snap_class"]) == ("sold", "early_near")
    assert (rows[103]["outcome"], rows[103]["snap_class"]) == ("expired", "ambiguous")


# ── post-commit jobs ─────────────────────────────────────────────────────────────
def test_after_commit_runs_inline_without_a_job_thread(tmp_path):
    repo = SQLiteRepository(str(tmp_path / "j.db"))
    ran = []
    assert writer.after_commit("x", lambda r: ran.append(r), repo) == "inline"
    assert ran == [repo]
    assert writer.after_commit("y", lambda r: 1 / 0, repo) == "inline"          # logged, not raised
    with pytest.raises(ZeroDivisionError):
        writer.after_commit("z", lambda r: 1 / 0, repo, raise_inline=True)


def test_job_runner_queues_coalesces_and_notifies(tmp_path, monkeypatch):
    db = str(tmp_path / "jobs.db")
    SQLiteRepository(db).close()
    jobs = writer.JobRunner()
    monkeypatch.setattr(writer, "JOBS", jobs)
    done, block = [], threading.Event()
    jobs.on_done.append(lambda name: done.append(name))
    jobs.start(db)
    caller = SQLiteRepository(db)
    assert writer.after_commit("first", lambda r: block.wait(5), caller) == "queued"
    assert wait_for(lambda: jobs.queued() == ["first (running)"])
    calls = []
    for i in range(5):                                       # five imports in a row
        writer.after_commit("rollups", lambda r, i=i: calls.append((i, r.path)), caller)
    assert jobs.queued() == ["rollups", "first (running)"]
    block.set()
    assert jobs.idle(10)
    assert calls == [(4, db)] and done == ["first", "rollups"]
    other = SQLiteRepository(str(tmp_path / "other.db"))         # another database: inline
    assert writer.after_commit("x", lambda r: None, other) == "inline"


@pytest.mark.perf  # wall-clock bound (GB-185)
def test_api_import_returns_before_its_rollups(tmp_path, monkeypatch):
    from goldintel.api.server import App
    db = str(tmp_path / "imp.db")
    repo = SQLiteRepository(db)
    repo.upsert_market(canonical_market("us", "pvp", "horde"))
    repo.close()
    jobs = writer.JobRunner()
    monkeypatch.setattr(writer, "JOBS", jobs)
    gate = threading.Event()
    from goldintel import services as S
    real = S.Services.refresh_rollups

    def slow(self, *a, **k):
        gate.wait(5)
        return real(self, *a, **k)
    monkeypatch.setattr(S.Services, "refresh_rollups", slow)
    jobs.start(db)
    app = App(db)
    body = json.dumps({"auctions": [{"id": i, "item": {"id": 2589}, "quantity": 1, "unit_price": 50 + i,
                                     "time_left": "LONG"} for i in range(20)]}).encode()
    t0 = time.monotonic()
    out = app.dispatch("POST", "/api/import/observations", {"format": "blizzard_api", "market": HORDE,
                                                           "observed_at": str(T0)}, body)
    assert time.monotonic() - t0 < 2 and out["accepted"] == 20
    assert any(n.startswith("rollups of batch") for n in jobs.queued())
    gate.set()
    assert jobs.idle(10)
    r = SQLiteRepository(db)
    assert r.one("SELECT COUNT(*) n FROM price_daily")["n"] == 1


# ── idle writes only on change ───────────────────────────────────────────────────
def test_status_settings_are_written_only_when_they_change(tmp_path):
    repo = SQLiteRepository(str(tmp_path / "s.db"))
    writes = []
    repo.conn.set_trace_callback(lambda s: writes.append(s) if s.lstrip().upper().startswith("INSERT") else None)
    assert writer.set_status(repo, "autowatch", {"state": "waiting", "path": "p", "checked_at": 1000})
    for t in range(2000, 60_000, 3000):                       # the watcher's 3 s idle tick for a minute
        assert not writer.set_status(repo, "autowatch", {"state": "waiting", "path": "p", "checked_at": t})
    assert len(writes) == 1
    assert writer.set_status(repo, "autowatch", {"state": "waiting", "path": "p", "checked_at": 1000 + 601_000})
    assert writer.set_status(repo, "autowatch", {"state": "imported", "path": "p", "checked_at": 1000 + 602_000})
    assert len(writes) == 3


def test_idle_watcher_does_not_commit_every_tick(tmp_path):
    from goldintel.companion.autowatch import AutoWatcher
    db = str(tmp_path / "w.db")
    SQLiteRepository(db).close()
    w = AutoWatcher(db, str(tmp_path / "missing" / "GoldIntel.lua"))
    for _ in range(5):
        w.check_once()
    r = SQLiteRepository(db)
    st = r.get_setting("autowatch")
    assert st["state"] == "waiting"
    # one write: the checked_at of the first tick is kept (refreshed every 10 min only)
    first = st["checked_at"]
    w.check_once()
    assert SQLiteRepository(db).get_setting("autowatch")["checked_at"] == first


# ── services memo bounded by bytes ───────────────────────────────────────────────
def test_services_memo_is_bounded_by_bytes(tmp_path, monkeypatch):
    from goldintel import services as S
    monkeypatch.setattr(S, "MEMO_ENABLED", [True])
    monkeypatch.setattr(S, "_MEMO_MAX_BYTES", 50_000)
    monkeypatch.setattr(S, "_MEMO_ITEM_MAX_BYTES", 30_000)
    S.bump_settings_epoch()

    class Fake:
        def __init__(self, repo):
            self.repo = repo

        @S._shared
        def page(self, n, size):
            return {"rows": ["x" * 100] * size, "n": n}
    f = Fake(SQLiteRepository(str(tmp_path / "m.db")))
    for n in range(10):
        f.page(n, 100)                                         # ~10 kB each
    total = sum(S._MEMO_SIZES.values())
    assert total <= 50_000 and 3 <= len(S._MEMO) <= 5
    f.page(99, 1000)                                           # ~100 kB: returned, not kept
    assert not any(k[2] == (("n", 99), ("size", 1000)) for k in S._MEMO)      # key: the bound arguments (GB-184)
    assert any(k[2] == (("n", 9), ("size", 100)) for k in S._MEMO)
    assert f.page(9, 100)["n"] == 9                            # the newest is still there
    S.bump_settings_epoch()
    assert not S._MEMO and not S._MEMO_SIZES


# ── migrate without a write when the schema is current (GI-021) ─────────────────
@pytest.mark.perf  # wall-clock bound (GB-185)
def test_current_database_opens_without_writing(tmp_path):
    db = str(tmp_path / "cur.db")
    SQLiteRepository(db).close()
    R._MIGRATED.clear()
    hold = sqlite3.connect(db, isolation_level=None)
    hold.execute("BEGIN IMMEDIATE")                             # a long background write elsewhere
    hold.execute("INSERT INTO user_setting (key, value) VALUES ('held', '1')")
    t0 = time.monotonic()
    repo = SQLiteRepository(db)
    assert time.monotonic() - t0 < 2
    assert repo.schema_is_current()
    hold.execute("ROLLBACK")


@pytest.mark.perf  # wall-clock bound (GB-185)
def test_a_fresh_process_opens_during_a_held_write(tmp_path):
    """DB-002: the in-game data file's child process failed after 60 s in migrate() behind a writer."""
    db = str(tmp_path / "proc.db")
    r = SQLiteRepository(db)
    r.upsert_market(canonical_market("us", "pvp", "horde"))
    r.close()
    hold = sqlite3.connect(db, isolation_level=None)
    hold.execute("BEGIN IMMEDIATE")
    hold.execute("INSERT INTO user_setting (key, value) VALUES ('held', '1')")
    env = {**os.environ, "PYTHONPATH": str(CORE)}
    t0 = time.monotonic()
    p = subprocess.run([sys.executable, "-c", "import sys; from goldintel.db.repository import SQLiteRepository; "
                        "r = SQLiteRepository(sys.argv[1]); print(r.one('SELECT COUNT(*) n FROM market')['n'])", db],
                       capture_output=True, text=True, timeout=60, env=env)
    took = time.monotonic() - t0
    hold.execute("ROLLBACK")
    assert p.returncode == 0, p.stderr[-400:]
    assert p.stdout.strip() == "1" and took < 10


def test_any_schema_change_since_the_stamp_migrates_again(tmp_path):
    db = str(tmp_path / "chg.db")
    SQLiteRepository(db).close()
    c = sqlite3.connect(db)
    c.execute("DROP INDEX IF EXISTS ix_own_track_item")         # e.g. an older version, or a hand edit
    c.commit()
    c.close()
    R._MIGRATED.clear()
    repo = SQLiteRepository(db)
    assert repo.conn.execute("SELECT 1 FROM sqlite_master WHERE name='ix_own_track_item'").fetchone()
    assert repo.schema_is_current()


def test_missing_built_in_rows_are_still_seeded_on_a_current_database(tmp_path):
    db = str(tmp_path / "seed.db")
    r = SQLiteRepository(db)
    n_maps = r.one("SELECT COUNT(*) n FROM map_name")["n"]
    key = r.one("SELECT key FROM content_event WHERE key IS NOT NULL LIMIT 1")["key"]
    r.conn.execute("DELETE FROM map_name WHERE map_id=1429")
    r.conn.execute("DELETE FROM content_event WHERE key=?", (key,))
    r.conn.commit()
    r.close()
    R._MIGRATED.clear()
    r = SQLiteRepository(db)
    assert r.schema_is_current()
    assert r.one("SELECT COUNT(*) n FROM map_name")["n"] == n_maps
    assert r.one("SELECT 1 x FROM content_event WHERE key=?", (key,))


# ── (batch_id, auction_ref) on old layouts + query plans (GI-019, P4-05) ─────────
OLD_DDL = """CREATE TABLE auction_observation (
    obs_id INTEGER PRIMARY KEY AUTOINCREMENT, batch_id INTEGER NOT NULL REFERENCES ingest_batch(batch_id),
    source TEXT NOT NULL, market_id TEXT NOT NULL REFERENCES market(market_id), item_key TEXT NOT NULL,
    item_id INTEGER NOT NULL, item_level INTEGER, auction_ref TEXT NOT NULL,
    quantity INTEGER NOT NULL CHECK (quantity > 0),
    unit_buyout INTEGER CHECK (unit_buyout IS NULL OR unit_buyout > 0), stack_buyout INTEGER, bid INTEGER,
    time_left TEXT, listing_count INTEGER, observed_at INTEGER NOT NULL, confidence REAL NOT NULL,
    UNIQUE (source, market_id, auction_ref, observed_at))"""


def _fill(repo, n_batches=6, n=300):
    ing = IngestService(repo, clock=lambda: T0 + 10 * H)
    for b in range(n_batches):
        doc = {"auctions": [{"id": 1000 * b + i if i % 3 else i, "item": {"id": 2589 + i % 40}, "quantity": 1 + i % 5,
                             "unit_price": 50 + i, "time_left": "LONG"} for i in range(n)]}
        ing.import_bytes("blizzard_api", json.dumps(doc).encode(), market_id=HORDE, observed_at=T0 + b * H,
                         scope="commodities")


def _old_layout(tmp_path, analyze=True):
    db = str(tmp_path / "old.db")
    repo = SQLiteRepository(db)
    repo.upsert_market(canonical_market("us", "pvp", "horde"))
    repo.conn.executescript("DROP TABLE auction_observation;" + OLD_DDL + ";"
                            "CREATE INDEX ix_obs_item_time ON auction_observation (market_id, item_key, observed_at);"
                            "CREATE INDEX ix_obs_batch ON auction_observation (batch_id);")
    _fill(repo)
    if analyze:
        repo.conn.execute("ANALYZE")
    repo.conn.commit()
    return repo


HOT = {
    # name: (sql, params, index the auction_observation access must use)
    "calibration: seen probe": ("SELECT auction_ref, item_key FROM auction_observation WHERE batch_id=? AND auction_ref IN (?,?)",
                                (2, "bz:1001", "bz:1002"), "batch_ref"),
    "calibration: survivors": ("""SELECT MIN(a.unit_buyout) m FROM auction_observation a WHERE a.market_id=? AND a.item_key=?
                       AND a.observed_at=? AND a.batch_id=? AND EXISTS (SELECT 1 FROM auction_observation b
                         WHERE b.batch_id=? AND b.auction_ref=a.auction_ref)""",
                               (HORDE, "2590", T0 + H, 2, 3), "batch_ref:b"),
    "import: same-snapshot refs": ("SELECT auction_ref FROM auction_observation WHERE batch_id IN (?,?)", (1, 2), "batch_ref"),
    "rollups: cells of new batches": ("SELECT DISTINCT market_id, item_key, observed_at / ? AS day FROM auction_observation "
                                      "WHERE batch_id IN (?)", (86_400_000, 3), "batch_ref"),
    "maintenance: delete batches": ("DELETE FROM auction_observation WHERE batch_id IN (?,?)", (98, 99), "batch_ref"),
    "orphans: one row of a batch": ("SELECT item_key FROM auction_observation WHERE batch_id=? AND unit_buyout IS NOT NULL LIMIT 1",
                                    (2,), "batch_ref"),
    "history: item over time": ("SELECT source, observed_at, quantity FROM auction_observation WHERE market_id=? AND item_key=? "
                                "AND observed_at>=? AND observed_at<? ORDER BY observed_at", (HORDE, "2590", T0, T0 + 9 * H),
                                "ix_obs_item_time"),
}


def _plan(conn, sql, params):
    return [r[3] for r in conn.execute("EXPLAIN QUERY PLAN " + sql, params)]


def _check_plans(conn):
    bad = {}
    for name, (sql, params, want) in HOT.items():
        plan = _plan(conn, sql, params)
        obs = [p for p in plan if " auction_observation" in p or p.startswith(("SEARCH a ", "SEARCH b ", "SCAN a", "SCAN b"))]
        scans = [p for p in obs if p.startswith("SCAN") and "INDEX" not in p]
        if want.startswith("batch_ref"):
            alias = want.split(":")[1] if ":" in want else None
            hits = [p for p in obs if any(ix in p for ix in R.BATCH_REF_INDEXES)
                    and (alias is None or p.startswith((f"SEARCH {alias} ", f"SCAN {alias} ")))]
            need = "auction_ref=?" if alias or "auction_ref IN" in sql else "batch_id"
            ok = bool(hits) and any(need in p for p in hits)
        else:
            ok = any(want in p for p in obs)
        if scans or not ok:
            bad[name] = plan
    return bad


@pytest.mark.parametrize("analyze", [True, False])
def test_old_layout_hot_queries_use_the_batch_ref_index_once_built(tmp_path, analyze):
    repo = _old_layout(tmp_path, analyze)
    assert repo.observation_index_is_old() and not repo.has_batch_ref_index()
    before = _check_plans(repo.conn)
    assert "calibration: survivors" in before            # the 1,400x slower probe (whole next batch per row)
    rows = repo.one("SELECT COUNT(*) n FROM auction_observation")["n"]
    res = repo.ensure_batch_ref_index()
    assert res["created"] and repo.has_batch_ref_index()
    assert repo.observation_index_is_old()               # the wide constraint stays until Compact
    assert not repo.conn.execute("SELECT 1 FROM sqlite_master WHERE name='ix_obs_batch'").fetchone()
    assert _check_plans(repo.conn) == {}
    assert repo.one("SELECT COUNT(*) n FROM auction_observation")["n"] == rows
    assert repo.ensure_batch_ref_index() == {"created": False, "reason": "present"}
    # duplicate detection still works on the old layout with the extra index
    ing = IngestService(repo, clock=lambda: T0 + 10 * H)
    doc = {"auctions": [{"id": i, "item": {"id": 2589}, "quantity": 1, "unit_price": 50 + i, "time_left": "LONG"}
                        for i in range(5)]}
    r = ing.import_bytes("blizzard_api", json.dumps(doc).encode(), market_id=HORDE, observed_at=T0, scope="commodities")
    assert r.accepted == 0 and r.duplicate_rows == 5


def test_narrow_layout_hot_queries_use_indexes(tmp_path):
    repo = SQLiteRepository(str(tmp_path / "new.db"))
    repo.upsert_market(canonical_market("us", "pvp", "horde"))
    _fill(repo)
    assert not repo.observation_index_is_old() and repo.has_batch_ref_index()
    assert _check_plans(repo.conn) == {}
    repo.conn.execute("ANALYZE")
    assert _check_plans(repo.conn) == {}


def test_index_build_keeps_other_processes_opening_without_a_write(tmp_path):
    repo = _old_layout(tmp_path)
    repo.stamp_schema()                                  # as if migrated by this version
    assert repo.schema_is_current()
    repo.ensure_batch_ref_index()
    assert repo.schema_is_current()                      # re-stamped after its own schema change


def test_compact_removes_the_extra_index_with_the_old_table(tmp_path):
    repo = _old_layout(tmp_path)
    repo.ensure_batch_ref_index()
    assert repo.rebuild_observation_index()["rebuilt"]
    names = {r[0] for r in repo.conn.execute("SELECT name FROM sqlite_master WHERE tbl_name='auction_observation' "
                                             "AND type='index'")}
    assert names == {"ux_obs_batch_ref", "ix_obs_item_time"}


def test_compact_pauses_background_workers(tmp_path, monkeypatch):
    import goldintel.maintenance as M
    repo = SQLiteRepository(str(tmp_path / "c.db"))
    repo.set_setting("db.compact_requested", True)
    seen = {}

    def fake_compact(r, now):
        seen["paused"] = writer.WRITER.paused()
        res = {}
        def other():
            res["bg"] = writer.WRITER.acquire("hub", BACKGROUND, timeout=0.2)
            res["user"] = writer.WRITER.acquire("cart", USER, timeout=0.2)
            if res["user"]:
                writer.WRITER.release()
        t = threading.Thread(target=other)
        t.start()
        t.join(2)
        seen.update(res)
        return {"steps": []}
    monkeypatch.setattr(M, "compact_database", fake_compact)
    M.prune(repo, T0, force=True)
    assert seen == {"paused": "compact", "bg": False, "user": True}
    assert writer.WRITER.paused() is None
    assert repo.get_setting("db.compact_requested") is False


# ── warmer ──────────────────────────────────────────────────────────────────────
@pytest.mark.perf  # wall-clock bound (GB-185)
def test_warmer_debounces_pokes(tmp_path, monkeypatch):
    from goldintel.api.server import App
    from goldintel.workers.warmer import CacheWarmer
    w = CacheWarmer(App(str(tmp_path / "w.db")))
    w.DEBOUNCE_S, w.MAX_DELAY_S = 0.3, 2.0
    w.poke()
    t0 = time.monotonic()

    def more():
        for _ in range(4):
            time.sleep(0.1)
            w.poke()
    t = threading.Thread(target=more)
    t.start()
    w._debounce()
    t.join()
    took = time.monotonic() - t0
    assert 0.65 <= took < 1.5                              # 0.4 s of pokes + 0.3 s quiet


@pytest.mark.perf  # wall-clock bound (GB-185)
def test_warmer_waits_for_the_dashboard_to_be_quiet(tmp_path):
    from goldintel.api.server import App
    from goldintel.workers.warmer import CacheWarmer
    w = CacheWarmer(App(str(tmp_path / "q.db")))
    w.QUIET_S = 0.1
    with App._active_lock:
        App._active += 1
    def done():
        with App._active_lock:
            App._active -= 1
            App._idle_since = time.monotonic()
    threading.Timer(0.4, done).start()
    t0 = time.monotonic()
    w._wait_quiet()
    assert 0.45 <= time.monotonic() - t0 < 2


def test_waiting_for_a_build_does_not_count_as_busy(tmp_path):
    """A request waiting for the page the warmer is building must not make the warmer yield to it."""
    from goldintel.api.server import App
    app = App(str(tmp_path / "b.db"))
    started, release = threading.Event(), threading.Event()

    def build():
        started.set()
        release.wait(5)
        return {"ok": 1}
    t = threading.Thread(target=lambda: app._cached(app.services(), "/api/x", {}, build, True))
    t.start()
    started.wait(2)
    out = []
    r = threading.Thread(target=lambda: out.append(app.dispatch("GET", "/api/version", {}, b"")) or
                         out.append(app._cached(app.services(), "/api/x", {}, lambda: {"no": 1}, False)))
    r.start()
    assert wait_for(lambda: App._waiting == 1)
    assert not App.busy()
    release.set()
    t.join(5)
    r.join(5)
    assert out[-1] == {"ok": 1}


def test_worker_switches_cover_every_background_worker():
    from goldintel import update, workers
    # the workers are started by workers/start.py, the update checker by update/runner.py (moved out of
    # api/server.py, GI-057)
    src = "".join(p.read_text(encoding="utf-8") for d in (workers, update) for p in sorted(Path(d.__file__).parent.glob("*.py")))
    for name in ("GOLDINTEL_MAINTENANCE", "GOLDINTEL_BACKFILLS", "GOLDINTEL_LOCK_WATCHDOG", "GOLDINTEL_POSTCOMMIT",
                 "GOLDINTEL_INDEX_BUILD", "GOLDINTEL_WARM", "GOLDINTEL_SYNC", "GOLDINTEL_UPDATE_CHECK"):
        assert name in workers.WORKER_SWITCHES and f'worker_enabled("{name}")' in src, name


_CLOCK_KEYS = {"age", "age_s"}
_CONF_KEYS = {"conf", "confidence"}


def _clockless(v):
    """A page with its wall-clock-derived fields neutralised: ages dropped, confidences only checked to
    be numbers (they decay with age, so a rounding boundary can fall between the two clocks)."""
    if isinstance(v, dict):
        return {k: (isinstance(x, (int, float)) if k in _CONF_KEYS else _clockless(x))
                for k, x in v.items() if k not in _CLOCK_KEYS}
    if isinstance(v, list):
        return [_clockless(x) for x in v]
    return v


def test_clockless_keeps_everything_but_ages():
    a = {"signals": [{"age": 0, "quote": {"age_s": 0, "confidence": 0.7781}, "unit": 5}]}
    b = {"signals": [{"age": 3, "quote": {"age_s": 3, "confidence": 0.7779}, "unit": 5}]}
    assert _clockless(a) == _clockless(b)
    assert _clockless(a) != _clockless({"signals": [{"age": 0, "quote": {"age_s": 0, "confidence": 0.7781}, "unit": 6}]})


@pytest.mark.skipif(os.name != "posix", reason="the warm process is POSIX-only")
def test_warm_process_returns_exactly_what_the_api_computes(tmp_path):
    sys.path.insert(0, str(ROOT / "tools"))
    from make_sample_db import build
    from goldintel.api.server import App
    from goldintel.api.warmproc import WarmProcess
    db = build(str(tmp_path / "sample.db"))
    app = App(db)
    m = app.services().default_market()
    wp = WarmProcess(db)
    try:
        for path, q in (("/api/flips", {"market": m, "strategy": "balanced"}), ("/api/items", {"market": m, "q": ""})):
            want = json.loads(json.dumps(app.compute_get(path, q), default=str))
            # the child computes a moment later on the real clock: ages (seconds) and the confidence
            # that decays with them may move on a loaded machine (TST-004); everything else is exact
            assert _clockless(wp.build(path, q)) == _clockless(want)
        from goldintel.api.server import ApiError
        with pytest.raises(ApiError) as e:
            wp.build("/api/flips", {"market": m, "strategy": "nope"})
        assert e.value.status == 400
        assert wp.status()["builds"] == 2 and wp.status()["running"]
        # served through the response cache: a request after warming computes nothing and gets exactly the
        # page the child built. GB-052: this used to compare the served page with the parent's `want`,
        # computed earlier on another clock, so a confidence decaying across a rounding boundary in between
        # failed it at random. The cached page is the child's own build: compare with that, exactly.
        s = app.services()
        warmed = app._cached(s, "/api/items", {"market": m, "q": ""}, lambda: wp.build("/api/items", {"market": m, "q": ""}), True)
        assert _clockless(warmed) == _clockless(want)
        calls = []
        app.routes = [(mm, p, (lambda f: (lambda *a, **k: calls.append(1) or f(*a, **k)))(fn)) for mm, p, fn in app.routes]
        assert app.dispatch("GET", "/api/items", {"market": m, "q": ""}, b"") == warmed and calls == []
    finally:
        wp.close()
    assert not wp.status()["running"]


@pytest.mark.skipif(os.name != "posix", reason="the warm process is POSIX-only")
def test_warmed_page_is_served_as_built_when_the_clocks_differ(tmp_path, monkeypatch):
    """GB-052, made deterministic: the parent computes `want` 90 s "later" than the child builds (what a
    loaded runner does by accident), so the decaying confidence differs. The served page is still the
    child's build exactly, and equal to `want` once wall-clock fields are neutralised."""
    sys.path.insert(0, str(ROOT / "tools"))
    from make_sample_db import build
    from goldintel.api.server import App
    from goldintel.api.warmproc import WarmProcess
    db = build(str(tmp_path / "sample.db"))
    app = App(db)
    m = app.services().default_market()
    q = {"market": m, "q": ""}
    wp = WarmProcess(db)
    try:
        real = time.time
        monkeypatch.setattr(time, "time", lambda: real() + 90)
        want = json.loads(json.dumps(app.compute_get("/api/items", q), default=str))
        monkeypatch.setattr(time, "time", real)
        warmed = app._cached(app.services(), "/api/items", q, lambda: wp.build("/api/items", q), True)
        assert _clockless(warmed) == _clockless(want)
        assert app.dispatch("GET", "/api/items", q, b"") == warmed
    finally:
        wp.close()


def test_snapshot_pairing_after_commit_matches_inline_pairing(tmp_path, monkeypatch):
    """Demand, supply flow and hour-of-day folding as a post-commit job give the same rows as inline."""
    def snaps(ing):
        for k in range(4):
            doc = {"auctions": [{"id": 100 * k + i if i % 2 else i, "item": {"id": 2589 + i % 7}, "quantity": 1 + i % 4,
                                 "unit_price": 40 + i, "time_left": "LONG"} for i in range(60 - 5 * k)]}
            ing.import_bytes("blizzard_api", json.dumps(doc).encode(), market_id=HORDE, observed_at=T0 + k * H,
                             scope="commodities")

    def dump(repo):
        return {t: sorted(tuple(r) for r in repo.conn.execute(f"SELECT * FROM {t}"))
                for t in ("demand2_daily", "supply_flow_daily", "price_hourly")} | {
            "prev": sorted(tuple(r) for r in repo.conn.execute("SELECT batch_id, demand2_prev FROM ingest_batch"))}

    inline = SQLiteRepository(str(tmp_path / "inline.db"))
    inline.upsert_market(canonical_market("us", "pvp", "horde"))
    snaps(IngestService(inline, clock=lambda: T0 + 9 * H))
    want = dump(inline)
    assert want["demand2_daily"] and want["supply_flow_daily"] and want["price_hourly"]

    db = str(tmp_path / "jobs.db")
    repo = SQLiteRepository(db)
    repo.upsert_market(canonical_market("us", "pvp", "horde"))
    jobs = writer.JobRunner()
    monkeypatch.setattr(writer, "JOBS", jobs)
    jobs.start(db)
    snaps(IngestService(repo, clock=lambda: T0 + 9 * H))
    assert jobs.idle(20)
    assert jobs.last["snapshot pairing"]["ok"]                 # it really ran on the job thread
    assert dump(repo) == want


# ── regression after the trust/logic merge: per-item Gamma quantiles (datafile 50 s -> 9 s) ─────
def test_gamma_quantile_newton_matches_bisection():
    import random
    from goldintel.market.demand import _gamma_p, _gamma_quantile_bisect, gamma_quantile
    rnd = random.Random(7)
    cases = [(a, p) for a in (1e-3, 0.01, 0.1, 0.5, 1.0, 1.7, 2.5, 2.999) for p in (1e-6, 0.01, 0.1, 0.5, 0.9, 0.99, 1 - 1e-6)]
    cases += [(rnd.uniform(1e-3, 3), rnd.uniform(1e-3, 0.999)) for _ in range(400)]
    for a, p in cases:
        x, y = gamma_quantile(a, p), _gamma_quantile_bisect(a, p)
        assert abs(x - y) <= 1e-9 * max(1.0, y), (a, p, x, y)
        if 1e-9 < x < 1e6:
            assert _gamma_p(a, x) == pytest.approx(p, abs=1e-9)


def test_rates_market_is_estimate_markets_mean(tmp_path):
    from goldintel.market import demand as dm
    repo = SQLiteRepository(str(tmp_path / "d.db"))
    repo.upsert_market(canonical_market("us", "pvp", "horde"))
    ing = IngestService(repo, clock=lambda: T0 + 30 * H)
    for k in range(10):
        doc = {"auctions": [{"id": 100 * k + i if i % 3 else i, "item": {"id": 2589 + i % 9}, "quantity": 1 + i % 3,
                             "unit_price": 40 + i, "time_left": "LONG"} for i in range(80 - 4 * k)]}
        ing.import_bytes("blizzard_api", json.dumps(doc).encode(), market_id=HORDE, observed_at=T0 + k * H, scope="commodities")
    full = dm.estimate_market(repo, HORDE, T0 + 12 * H, days=7)
    rates = dm.rates_market(repo, HORDE, T0 + 12 * H, days=7)
    assert full and rates == {k: e["units_per_day"] for k, e in full.items()}

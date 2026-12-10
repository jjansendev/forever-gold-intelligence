"""Keeping it fast: scoped rollups, provisional houses skipped, raw-data retention, response cache."""
import json

import pytest

from goldintel.api.server import App
from goldintel.db.repository import SQLiteRepository
from goldintel.ingest.service import IngestService
from goldintel.maintenance import prune
from goldintel.markets import canonical_market, provisional_blizzard_house
from goldintel.services import Services

DAY, H = 86_400_000, 3_600_000
NOW = 1_795_000_000_000


def scan(ing, market, ts, items, tag):
    obs = [{"item_id": i, "quantity": 5, "unit_buyout": 100 + i % 50, "auction_ref": f"{tag}:{i}"} for i in items]
    return ing.import_bytes("addon", json.dumps({"observed_at": ts, "complete": True, "observations": obs}).encode(),
                            parser="json", market_id=market, scope="all")


def setup(tmp_path):
    db = str(tmp_path / "p.db")
    repo = SQLiteRepository(db)
    repo.upsert_market(canonical_market("us", "pvp", "horde"))
    repo.upsert_market(provisional_blizzard_house("us", 110, "Blizzard house 110"))
    return db, repo, IngestService(repo, clock=lambda: NOW)


def test_rollups_are_scoped_to_new_batches_and_skip_provisional(tmp_path):
    _, repo, ing = setup(tmp_path)
    old = scan(ing, "forever.us.pvp.horde", NOW - H, range(1, 101), "a")
    prov = scan(ing, "forever.us.house-110", NOW - H, range(1, 101), "p")
    svc = Services(repo, clock=lambda: NOW)
    assert svc.refresh_rollups(batch_ids=[old.batch_id, prov.batch_id]) == 100      # provisional skipped
    new = scan(ing, "forever.us.pvp.horde", NOW, range(1, 11), "b")
    assert svc.refresh_rollups(batch_ids=[new.batch_id]) == 10                     # only what the batch touched
    assert repo.one("SELECT COUNT(*) n FROM price_daily WHERE market_id='forever.us.house-110'")["n"] == 0
    assert repo.get_setting("rollup_version") == NOW


def test_prune_keeps_recent_and_daily_history(tmp_path, monkeypatch):
    monkeypatch.setenv("GOLDINTEL_RAW_RETENTION_DAYS", "21")
    _, repo, ing = setup(tmp_path)
    svc = Services(repo, clock=lambda: NOW)
    ancient = scan(ing, "forever.us.pvp.horde", NOW - 30 * DAY, range(1, 6), "old")
    recent = scan(ing, "forever.us.pvp.horde", NOW - DAY, range(1, 6), "new")
    svc.refresh_rollups(batch_ids=[ancient.batch_id, recent.batch_id])
    scan(ing, "forever.us.house-110", NOW - 10 * H, range(1, 6), "pold")
    scan(ing, "forever.us.house-110", NOW - H, range(1, 6), "pnew")
    out = prune(repo, NOW, force=True)
    assert out["removed_old"] == 5 and out["removed_provisional"] == 5
    left = {r["observed_at"] for r in repo.query("SELECT DISTINCT observed_at FROM auction_observation")}
    assert left == {NOW - DAY, NOW - H}
    assert repo.one("SELECT COUNT(*) n FROM price_daily WHERE day=?", ((NOW - 30 * DAY) // DAY,))["n"] == 5  # history kept
    assert prune(repo, NOW + 60_000)["at"] == NOW                                  # at most hourly


def test_response_cache_invalidates_on_new_data_and_posts(tmp_path):
    db, repo, ing = setup(tmp_path)
    b = scan(ing, "forever.us.pvp.horde", NOW - H, range(1, 21), "a")
    Services(repo, clock=lambda: NOW).refresh_rollups(batch_ids=[b.batch_id])
    app = App(db, clock=lambda: NOW)
    q = {"market": "forever.us.pvp.horde"}
    first = app.dispatch("GET", "/api/items", q, b"")
    assert app.dispatch("GET", "/api/items", q, b"") is first                      # served from cache
    b2 = scan(ing, "forever.us.pvp.horde", NOW, range(21, 31), "b")
    Services(repo, clock=lambda: NOW).refresh_rollups(batch_ids=[b2.batch_id])
    again = app.dispatch("GET", "/api/items", q, b"")
    assert again is not first and len(again) == 30                                # new data -> recomputed
    app.dispatch("POST", "/api/settings", {}, json.dumps({"ruleset": "pvp"}).encode())
    assert app.dispatch("GET", "/api/items", q, b"") is not again                  # any write clears it
    st = app.dispatch("GET", "/api/status", {}, b"")
    assert st["counts"]["observations"] == 30


def test_warmer_rebuilds_recent_pages_after_new_data(tmp_path):
    from goldintel.workers.warmer import CacheWarmer
    db, repo, ing = setup(tmp_path)
    b = scan(ing, "forever.us.pvp.horde", NOW - H, range(1, 21), "a")
    Services(repo, clock=lambda: NOW).refresh_rollups(batch_ids=[b.batch_id])
    app = App(db, clock=lambda: NOW)
    w = CacheWarmer(app)
    q = {"market": "forever.us.pvp.horde", "q": ""}
    app.dispatch("GET", "/api/items", q, b"")                                      # the user opened it once
    assert w.run_once() == 0                                                        # already warm: nothing to do
    b2 = scan(ing, "forever.us.pvp.horde", NOW, range(21, 31), "b")                # new data arrives
    Services(repo, clock=lambda: NOW).refresh_rollups(batch_ids=[b2.batch_id])
    assert w.run_once() >= 1
    calls = []
    real = app.routes
    app.routes = [(m, p, (lambda f: (lambda *a, **k: calls.append(1) or f(*a, **k)))(fn)) for m, p, fn in real]
    assert len(app.dispatch("GET", "/api/items", q, b"")) == 30 and calls == []    # served pre-built


@pytest.mark.perf
def test_simultaneous_requests_compute_once(tmp_path):
    import threading
    import time as _t
    db, repo, ing = setup(tmp_path)
    app = App(db, clock=lambda: NOW)
    calls = []

    def slow():
        calls.append(1)
        _t.sleep(0.3)
        return {"ok": 1}
    out = []
    ts = [threading.Thread(target=lambda: out.append(app._cached(app.services(), "/api/x", {"m": "1"}, slow, False)))
          for _ in range(4)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert len(calls) == 1 and len(out) == 4 and all(o == {"ok": 1} for o in out)


def test_warmer_seeds_default_pages_on_a_fresh_start(tmp_path):
    from goldintel.workers.warmer import CacheWarmer
    db, repo, ing = setup(tmp_path)
    b = scan(ing, "forever.us.pvp.horde", NOW - H, range(1, 21), "a")
    Services(repo, clock=lambda: NOW).refresh_rollups(batch_ids=[b.batch_id])
    app = App(db, clock=lambda: NOW)
    # opportunities, its Best actions panel, overview, flips, briefing, neutral flips, shortage watch
    assert CacheWarmer(app).run_once() == 7


def test_busy_database_postpones_import_instead_of_failing(tmp_path, monkeypatch):
    import sqlite3
    from goldintel.companion import autowatch
    sv = tmp_path / "GoldIntel.lua"
    sv.write_text("GoldIntelDB = { [\"schema\"] = 1, [\"characters\"] = {} }\n")
    db = str(tmp_path / "w.db")
    SQLiteRepository(db).close()
    w = autowatch.AutoWatcher(db, str(sv))
    from goldintel.companion.importer import import_export as real
    calls = []

    def locked(repo, data):
        calls.append(1)
        if len(calls) == 1:
            raise sqlite3.OperationalError("database is locked")
        return real(repo, data)
    monkeypatch.setattr("goldintel.companion.importer.import_export", locked)
    assert w.check_once() is None
    r = SQLiteRepository(db)
    assert r.get_setting("autowatch")["state"] == "busy"
    r.close()
    assert w.check_once() is not None                     # same file, retried and imported
    r = SQLiteRepository(db)
    assert r.get_setting("autowatch")["state"] == "imported"
    r.close()


@pytest.mark.perf
def test_rollups_let_other_writers_in(tmp_path):
    """A long rollup must not hold the write lock for its whole run: another connection with a
    short busy timeout still gets to write while it's going."""
    import sqlite3
    import threading
    import time as _t
    db, repo, ing = setup(tmp_path)
    ids = [scan(ing, "forever.us.pvp.horde", NOW - H - i * 60_000, range(1, 400), f"x{i}").batch_id for i in range(8)]
    repo.commit()
    done, errors = [], []

    def work():
        try:
            r2 = SQLiteRepository(db)
            svc = Services(r2, clock=lambda: NOW)
            real = svc.h.rollup_day

            def slow(*a, **k):
                _t.sleep(0.004)
                return real(*a, **k)
            svc.h.rollup_day = slow
            done.append(svc.refresh_rollups(batch_ids=ids))
            r2.close()
        except Exception as e:  # noqa: BLE001
            errors.append(e)
    t = threading.Thread(target=work)
    t.start()
    _t.sleep(0.5)
    assert t.is_alive(), "rollup should still be running"
    other = sqlite3.connect(db, timeout=2)               # the rollup runs ~12 s: 2 s still proves it lets writers in
    other.execute("INSERT INTO user_setting (key, value) VALUES ('probe', '1')")
    other.commit()                                     # "database is locked" before the fix
    other.close()
    t.join()
    assert not errors and done and done[0] >= 300


def test_backfill_top_ups_dont_throw_away_cached_analysis(tmp_path):
    from goldintel.market.analysis import data_token, invalidate
    _, repo, ing = setup(tmp_path)
    scan(ing, "forever.us.pvp.horde", NOW - H, range(1, 11), "a")
    invalidate()
    before = data_token(repo)
    payload = json.dumps({"observed_at": NOW, "complete": False, "observations": [
        {"item_id": 1, "quantity": 1, "unit_buyout": 5, "auction_ref": "fyi:1", "listing_count": 1}]}).encode()
    IngestService(repo, clock=lambda: NOW).import_bytes("ahfyi", payload, parser="json", market_id="forever.us.pvp.horde",
                                                        scope="item-list")
    invalidate()
    assert data_token(repo) == before                    # an auctionhouse.fyi item doesn't change the token
    scan(ing, "forever.us.pvp.horde", NOW, range(1, 3), "b")
    invalidate()
    assert data_token(repo) != before                    # your own scan does


def test_slow_requests_are_recorded(tmp_path):
    db, repo, _ = setup(tmp_path)
    App.note_timing("GET", "/api/overview", 2.5, 4096)
    App.note_timing("GET", "/api/flips", 0.2, 10)          # fast: not recorded
    p = App(db).dispatch("GET", "/api/perf", {}, b"")
    assert p["slow"][0]["path"] == "/api/overview" and all(x["path"] != "/api/flips" for x in p["slow"])


@pytest.mark.perf
def test_new_connections_dont_wait_for_a_writer(tmp_path):
    """A page opening a connection must not need the write lock (it used to re-run the schema and
    seed inserts every time, so it queued behind any background job that was writing)."""
    import time as _t
    db, repo, _ = setup(tmp_path)
    writer = SQLiteRepository(db)
    writer.conn.execute("BEGIN IMMEDIATE")                       # a background job mid-write
    writer.conn.execute("INSERT INTO user_setting (key, value) VALUES ('x', '1')")
    t = _t.monotonic()
    page = SQLiteRepository(db)
    page.query("SELECT COUNT(*) FROM market")
    assert _t.monotonic() - t < 2
    writer.conn.rollback()
    st = Services(page, clock=lambda: NOW).status(full=False)
    assert "markets" in st and "diagnostics" not in st


def test_maps_have_zone_names(tmp_path):
    db, repo, _ = setup(tmp_path)
    names = {r["map_id"]: r["name"] for r in repo.query("SELECT map_id, name FROM map_name")}
    assert names[1413] == "The Barrens" and names[1433] == "Redridge Mountains" and names[1453] == "Stormwind City"
    # a name the addon reports in game wins over the built-in one
    repo.conn.execute("INSERT INTO map_name VALUES (1413, 'The Barrens (Forever)', 'addon') "
                      "ON CONFLICT(map_id) DO UPDATE SET name=excluded.name, source=excluded.source")
    repo.commit()
    from goldintel.world_maps import seed
    seed(repo.conn)
    assert repo.one("SELECT name FROM map_name WHERE map_id=1413")["name"] == "The Barrens (Forever)"


@pytest.mark.perf
def test_switching_tabs_after_new_data_serves_the_kept_page_and_rebuilds_behind(tmp_path):
    import time as _t
    db, repo, ing = setup(tmp_path)
    b = scan(ing, "forever.us.pvp.horde", NOW - H, range(1, 21), "a")
    Services(repo, clock=lambda: NOW).refresh_rollups(batch_ids=[b.batch_id])
    app = App(db, clock=lambda: NOW)
    q = {"market": "forever.us.pvp.horde", "q": ""}
    seen = _t.time()                                                               # the dashboard loaded now
    assert len(app.dispatch("GET", "/api/items", q, b"", seen_at=seen)) == 20
    b2 = scan(ing, "forever.us.pvp.horde", NOW, range(21, 31), "b")                # new data, page not refreshed yet
    Services(repo, clock=lambda: NOW).refresh_rollups(batch_ids=[b2.batch_id])
    assert len(app.dispatch("GET", "/api/items", q, b"", seen_at=seen)) == 20    # instant: the copy you were shown
    for _ in range(100):                                                           # ...rebuilt in the background
        if not app._refreshing:
            break
        _t.sleep(0.05)
    assert len(app.dispatch("GET", "/api/items", q, b"", seen_at=seen)) == 30
    # after clicking "New prices — refresh", an older copy is never shown
    key = ("/api/items", tuple(sorted(q.items())))
    fp, mono, out, started = app._cache[key]
    app._cache[key] = ("old", mono, out[:5], started)
    assert len(app.dispatch("GET", "/api/items", q, b"", seen_at=_t.time() + 1)) == 30
    assert len(app.dispatch("GET", "/api/items", q, b"")) == 30                    # no header: always current


def test_compact_database_analyzes_and_vacuums(tmp_path):
    from goldintel.db.repository import SQLiteRepository
    from goldintel.maintenance import compact_database, _has_stats, db_stats
    repo = SQLiteRepository(str(tmp_path / "c.db"))
    repo.conn.execute("CREATE TABLE junk (x TEXT)")
    repo.conn.executemany("INSERT INTO junk VALUES (?)", [("x" * 500,)] * 4000)
    repo.conn.commit()
    repo.conn.execute("DELETE FROM junk")
    repo.conn.commit()
    assert db_stats(repo)["free_mb"] >= 1
    res = compact_database(repo, 1)
    assert "error" not in res and "statistics" in res["steps"] and "vacuum" in res["steps"]
    assert res["after_mb"] < res["before_mb"] and db_stats(repo)["free_mb"] == 0
    assert _has_stats(repo)


def test_shared_page_results_refresh_on_new_data_settings_and_imports(tmp_path):
    from goldintel import services as S
    db, repo, ing = setup(tmp_path)
    svc = Services(repo, clock=lambda: NOW)
    calls = []
    real = S.Services.search_items.__wrapped__

    def counted(self, *a, **k):
        calls.append(1)
        return real(self, *a, **k)
    S.MEMO_ENABLED[0] = True
    orig = S.Services.search_items
    S.Services.search_items = S._shared(counted)
    try:
        S.bump_settings_epoch()
        svc.search_items("forever.us.pvp.horde")
        svc.search_items("forever.us.pvp.horde")
        assert len(calls) == 1                                    # second call shared
        scan(ing, "forever.us.pvp.horde", NOW - 60_000, range(1, 5), "new")
        repo.commit()
        svc.search_items("forever.us.pvp.horde")
        assert len(calls) == 2                                    # new data: rebuilt
        S.bump_settings_epoch()                                   # a save / an addon import
        svc.search_items("forever.us.pvp.horde")
        assert len(calls) == 3
    finally:
        S.Services.search_items = orig
        S.MEMO_ENABLED[0] = False
        S.bump_settings_epoch()


def test_a_page_the_warmer_cannot_build_shows_in_its_status(tmp_path, monkeypatch):
    """GI-099: warm failures were logged at DEBUG only; now a warning and the warmer's last error."""
    from goldintel import supervisor
    from goldintel.workers.warmer import CacheWarmer
    db, repo, ing = setup(tmp_path)
    b = scan(ing, "forever.us.pvp.horde", NOW - H, range(1, 21), "a")
    Services(repo, clock=lambda: NOW).refresh_rollups(batch_ids=[b.batch_id])
    app = App(db, clock=lambda: NOW)
    w = supervisor.register("warmer")

    def boom(*a, **k):
        raise RuntimeError("page broke")
    monkeypatch.setattr(app, "dispatch", boom)
    cw = CacheWarmer(app)
    assert cw.run_once() == 0 and cw.failures == 7        # the seven seeded pages (with shortage watch, opportunities, best)
    assert "page broke" in supervisor.status()["warmer"]["last_error"]
    w.soft_error("")

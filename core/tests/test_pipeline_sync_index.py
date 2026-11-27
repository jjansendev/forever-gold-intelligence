"""Hub sync skips houses you don't trade on; raw listings use the narrow dedup index
(ux_obs_batch_ref) and older databases are rebuilt to it without losing a row."""
import json
import sqlite3

from goldintel.db.repository import SQLiteRepository
from goldintel.ingest.service import IngestService
from goldintel.markets import canonical_market
from goldintel.sources import hub
from goldintel.sources.house_match import merge_house

import test_hub
from test_hub import H, T0, raw_server

_orig_auctions = test_hub.auctions


def run_fetch(out, lm, now):
    """test_hub.run_fetch, with each hour's listings different (as real snapshots are)."""
    hour = (now - T0) // H
    test_hub.auctions = lambda house, n=3, base=1000: _orig_auctions(house, n, base + 10 * hour)
    try:
        return test_hub.run_fetch(out, lm, now)
    finally:
        test_hub.auctions = _orig_auctions

OLD_DDL = """CREATE TABLE auction_observation (
    obs_id        INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id      INTEGER NOT NULL REFERENCES ingest_batch(batch_id),
    source        TEXT NOT NULL,
    market_id     TEXT NOT NULL REFERENCES market(market_id),
    item_key      TEXT NOT NULL,                  -- "itemId" or "itemId|variant" (variants never flattened)
    item_id       INTEGER NOT NULL,
    item_level    INTEGER,
    auction_ref   TEXT NOT NULL,                  -- source auction id, or entry hash for aggregated rows
    quantity      INTEGER NOT NULL CHECK (quantity > 0),
    unit_buyout   INTEGER CHECK (unit_buyout IS NULL OR unit_buyout > 0),
    stack_buyout  INTEGER,
    bid           INTEGER,                        -- whole stack
    time_left     TEXT,                           -- SHORT|MEDIUM|LONG|VERY_LONG|UNKNOWN
    listing_count INTEGER NOT NULL DEFAULT 1,     -- >1 when source pre-aggregates identical listings
    observed_at   INTEGER NOT NULL,
    confidence    REAL NOT NULL CHECK (confidence BETWEEN 0 AND 1),
    UNIQUE (source, market_id, auction_ref, observed_at)
)"""


def _use_house(repo, hid):
    """House `hid` matched to one of your markets (what match_houses leaves behind)."""
    mk = f"forever.us.house-{hid}"
    repo.conn.execute("UPDATE market SET provisional=0 WHERE market_id=?", (mk,))
    repo.conn.execute("UPDATE market_alias SET verified=1 WHERE market_id=?", (mk,))
    repo.commit()


def test_sync_skips_unused_houses_until_enabled(tmp_path):
    repo = SQLiteRepository(str(tmp_path / "gi.db"))
    out = tmp_path / "data"
    run_fetch(out, {101: T0, 102: T0}, T0 + 60_000)
    http, _ = raw_server(out)
    # nothing known about your houses yet: everything comes in
    r = hub.sync_hub(repo, "a/b", http, now=lambda: T0 + 120_000)
    assert r["new_files"] == 4 and r["skipped_files"] == 0
    _use_house(repo, 101)
    run_fetch(out, {101: T0 + H, 102: T0 + H}, T0 + H + 60_000)
    r = hub.sync_hub(repo, "a/b", http, now=lambda: T0 + H + 120_000)
    assert r["new_files"] == 2 and r["skipped_files"] == 2 and r["skipped_houses"] == [102]
    assert r["remaining"] == 0                                   # skipped files don't keep the worker busy
    got = {(b["market_id"], b["observed_at"]) for b in repo.query("SELECT market_id, observed_at FROM ingest_batch")}
    assert ("forever.us.house-101", T0 + H) in got and ("forever.us.house-102", T0 + H) not in got
    # "Import all houses": the skipped files were never marked done, so they come in now
    repo.set_setting("hub.all_houses", True)
    r = hub.sync_hub(repo, "a/b", http, now=lambda: T0 + H + 180_000)
    assert r["new_files"] == 2 and r["skipped_files"] == 0
    repo.close()


def test_unmatched_house_is_imported_while_matching_needs_it(tmp_path):
    repo = SQLiteRepository(str(tmp_path / "gi.db"))
    out = tmp_path / "data"
    run_fetch(out, {101: T0, 102: T0}, T0 + 60_000)
    http, _ = raw_server(out)
    hub.sync_hub(repo, "a/b", http, now=lambda: T0 + 120_000)
    _use_house(repo, 101)
    repo.conn.execute("UPDATE market SET faction='horde' WHERE market_id='forever.us.house-102'")
    repo.commit()
    # your Horde market has an addon scan but no house matched yet
    repo.upsert_market(canonical_market("us", "pvp", "horde"))
    obs = [{"item_id": 2770, "quantity": 1, "unit_buyout": 10, "auction_ref": "gi:1"}]
    IngestService(repo, clock=lambda: T0 + 10 * H).import_bytes(
        "addon", json.dumps({"observed_at": T0 + H + 600_000, "complete": True, "observations": obs}).encode(),
        parser="json", market_id="forever.us.pvp.horde")
    run_fetch(out, {101: T0 + H, 102: T0 + H}, T0 + H + 60_000)
    r = hub.sync_hub(repo, "a/b", http, now=lambda: T0 + H + 120_000)
    assert r["new_files"] == 4 and r["skipped_files"] == 0       # 102's snapshot is within 2 h of the scan
    run_fetch(out, {101: T0 + 5 * H, 102: T0 + 5 * H}, T0 + 5 * H + 60_000)
    r = hub.sync_hub(repo, "a/b", http, now=lambda: T0 + 5 * H + 120_000)
    assert r["skipped_houses"] == [102]                          # 4 h after the scan: no use for matching
    repo.close()


def test_house_filter_history():
    repo = SQLiteRepository()
    from goldintel.markets import provisional_blizzard_house
    for hid in (1, 2):
        repo.upsert_market(provisional_blizzard_house("us", hid, "Horde Auction House"))
        repo.add_market_alias("blizzard", f"us:house:{hid}", f"forever.us.house-{hid}", verified=False)
    assert hub.HouseFilter(repo, "us").history({"house_id": 2})            # nothing known: import
    _use_house(repo, 1)
    f = hub.HouseFilter(repo, "us")
    assert f.history({"house_id": 1}) and not f.history({"house_id": 2})


def test_new_database_has_the_narrow_index():
    repo = SQLiteRepository()
    idx = {r["name"] for r in repo.query("SELECT name FROM sqlite_master WHERE tbl_name='auction_observation' AND type='index'")}
    assert idx == {"ux_obs_batch_ref", "ix_obs_item_time"}
    assert not repo.observation_index_is_old()


def _snap(n, base=0):
    return json.dumps({"auctions": [{"id": base + i, "item": {"id": 2770}, "quantity": 1, "unit_price": 10 + i,
                                     "time_left": "LONG"} for i in range(n)]}).encode()


def test_same_listing_is_stored_once_across_batches():
    repo = SQLiteRepository()
    repo.upsert_market(canonical_market("us", "pvp", "horde"))
    ing = IngestService(repo, clock=lambda: T0 + H)
    mk = "forever.us.pvp.horde"
    a = ing.import_bytes("blizzard_api", _snap(5), market_id=mk, observed_at=T0, scope="items")
    # same snapshot time, different payload (one more auction): only the new auction is stored
    b = ing.import_bytes("blizzard_api", _snap(6), market_id=mk, observed_at=T0, scope="items")
    assert (a.accepted, b.accepted, b.duplicate_rows) == (5, 1, 5)
    # a different time or source is a different observation
    c = ing.import_bytes("blizzard_api", _snap(5) + b" ", market_id=mk, observed_at=T0 + 1000, scope="items")
    assert c.accepted == 5
    assert repo.one("SELECT COUNT(*) n FROM auction_observation")["n"] == 11


def test_merge_house_keeps_one_copy():
    from goldintel.markets import provisional_blizzard_house
    repo = SQLiteRepository()
    repo.upsert_market(canonical_market("us", "pvp", "horde"))
    house = provisional_blizzard_house("us", 7, "Horde Auction House")
    repo.upsert_market(house)
    ing = IngestService(repo, clock=lambda: T0 + H)
    ing.import_bytes("blizzard_api", _snap(4), market_id=house.market_id, observed_at=T0, scope="items")
    ing.import_bytes("blizzard_api", _snap(3), market_id="forever.us.pvp.horde", observed_at=T0, scope="items")
    merge_house(repo, house.market_id, "forever.us.pvp.horde")
    assert repo.one("SELECT COUNT(*) n FROM auction_observation WHERE market_id='forever.us.pvp.horde'")["n"] == 4


def test_old_database_is_rebuilt_without_losing_rows(tmp_path):
    p = str(tmp_path / "old.db")
    repo = SQLiteRepository(p)
    repo.upsert_market(canonical_market("us", "pvp", "horde"))
    c = repo.conn
    # turn it into a pre-change database: wide UNIQUE constraint + ix_obs_batch
    c.executescript("DROP TABLE auction_observation;" + OLD_DDL + ";"
                    "CREATE INDEX ix_obs_item_time ON auction_observation (market_id, item_key, observed_at);"
                    "CREATE INDEX ix_obs_batch ON auction_observation (batch_id);")
    ing = IngestService(repo, clock=lambda: T0 + H)
    ing.import_bytes("blizzard_api", _snap(50), market_id="forever.us.pvp.horde", observed_at=T0, scope="items")
    ing.import_bytes("blizzard_api", _snap(20, 100), market_id="forever.us.pvp.horde", observed_at=T0 + H, scope="items")
    c.execute("DELETE FROM auction_observation WHERE obs_id > 65")          # ids are never reused afterwards
    c.commit()
    before = [tuple(r) for r in c.execute("SELECT * FROM auction_observation ORDER BY obs_id")]
    assert repo.observation_index_is_old()
    res = repo.rebuild_observation_index()
    assert res["rebuilt"] and res["rows"] == 65
    after = [tuple(r) for r in c.execute("SELECT * FROM auction_observation ORDER BY obs_id")]
    assert after == before and not repo.observation_index_is_old()
    idx = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE tbl_name='auction_observation' AND type='index'")}
    assert idx == {"ux_obs_batch_ref", "ix_obs_item_time"}
    assert c.execute("SELECT seq FROM sqlite_sequence WHERE name='auction_observation'").fetchone()[0] == 70
    r = ing.import_bytes("blizzard_api", _snap(51), market_id="forever.us.pvp.horde", observed_at=T0, scope="items")
    assert r.accepted == 1 and r.duplicate_rows == 50
    assert c.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    repo.close()
    # a small old table is rebuilt on open (migration)
    sqlite3.connect(p).close()


def test_small_old_table_is_rebuilt_during_migration(tmp_path):
    p = str(tmp_path / "old2.db")
    repo = SQLiteRepository(p)
    repo.conn.executescript("DROP TABLE auction_observation;" + OLD_DDL + ";")
    repo.close()
    from goldintel.db import repository as R
    R._MIGRATED.clear()
    repo = SQLiteRepository(p)
    assert not repo.observation_index_is_old()
    repo.close()

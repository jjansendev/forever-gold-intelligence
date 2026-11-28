"""Retention vs integrity (GI-056, GI-090; P2-13) and the canonical variant key (GI-033; P2-14)."""
import json

from goldintel.db.repository import SQLiteRepository
from goldintel.ingest import variants
from goldintel.ingest.parsers import parse_blizzard_house
from goldintel.ingest.service import IngestService
from goldintel.markets import canonical_market, provisional_blizzard_house
from goldintel.market.history import HistoryService as History
from goldintel.sources.house_match import merge_house

DAY = 86_400_000
NOW = 1_795_000_000_000
MK = "forever.us.pvp.horde"


def _scan(ing, t, price, src="addon", ref="a"):
    obs = [{"item_id": 2589, "quantity": 20, "unit_buyout": price, "auction_ref": f"{ref}{t}"}]
    return ing.import_bytes(src, json.dumps({"observed_at": t, "complete": True, "observations": obs}).encode(),
                            parser="json", market_id=MK).batch_id


def test_rerolling_a_day_after_its_raw_rows_were_pruned_never_degrades_it():
    repo = SQLiteRepository()
    repo.upsert_market(canonical_market("us", "pvp", "horde"))
    ing = IngestService(repo, clock=lambda: NOW + 10 * DAY)
    day = NOW // DAY
    ids = [_scan(ing, day * DAY + h * 3_600_000, 100 + h) for h in range(1, 5)]   # 4 snapshots that day
    h = History(repo)
    full = h.rollup_day(MK, "2589", day)
    assert full["snapshots"] == 4
    # retention deletes three of the four raw snapshots (maintenance.prune), then a re-roll / late import
    repo.conn.execute(f"DELETE FROM auction_observation WHERE batch_id IN ({','.join('?' * 3)})", ids[:3])
    kept = h.rollup_day(MK, "2589", day)
    assert kept["snapshots"] == 4 and kept["market_value"] == full["market_value"]
    assert repo.one("SELECT snapshots FROM price_daily WHERE item_key='2589' AND day=?", (day,))["snapshots"] == 4
    # more data for the day still updates it
    _scan(ing, day * DAY + 20 * 3_600_000, 90, ref="b")
    _scan(ing, day * DAY + 21 * 3_600_000, 91, ref="c")
    _scan(ing, day * DAY + 22 * 3_600_000, 92, ref="d")
    _scan(ing, day * DAY + 23 * 3_600_000, 93, ref="e")
    assert h.rollup_day(MK, "2589", day)["snapshots"] == 5


def test_merge_house_leaves_no_orphans_and_repoints_home_markets():
    """GI-090: UPDATE OR IGNORE left conflicting rows on a deleted market; a character's home market
    made the whole merge roll back."""
    repo = SQLiteRepository()
    repo.upsert_market(canonical_market("us", "pvp", "horde"))
    house = provisional_blizzard_house("us", 110, "Horde Auction House")
    repo.upsert_market(house)
    hm = house.market_id
    for m in (MK, hm):
        repo.conn.execute("INSERT INTO watchlist (market_id, item_key, created_at) VALUES (?, '2589', 1)", (m,))
    repo.conn.execute("INSERT INTO watchlist (market_id, item_key, created_at) VALUES (?, '2772', 1)", (hm,))
    cid = repo.upsert_character("Grukk", "us", home_market_id=hm)
    repo.conn.commit()
    merge_house(repo, hm, MK)
    assert repo.get_market(hm) is None
    assert repo.one("SELECT COUNT(*) n FROM watchlist WHERE market_id=?", (hm,))["n"] == 0
    assert sorted(r["item_key"] for r in repo.query("SELECT item_key FROM watchlist WHERE market_id=?", (MK,))) == ["2589", "2772"]
    assert repo.one("SELECT home_market_id FROM character WHERE character_id=?", (cid,))["home_market_id"] == MK


def test_canonical_variant_key_drops_per_auction_modifiers():
    assert variants.blizzard([12718], [{"type": 28, "value": 5239}]) == "bz:12718;"
    assert variants.blizzard([], [{"type": 28, "value": 5239}]) is None              # the base item
    assert variants.blizzard([12718], [{"type": 9, "value": 30}, {"type": 28, "value": 1}]) == "bz:12718;9=30"
    assert variants.canonical("bz:12718;28=5239") == "bz:12718;"
    assert variants.canonical("bz:;28=5239") is None
    assert variants.canonical("sfx:1203") == "sfx:1203" and variants.canonical("fyi:3") == "fyi:3"
    assert variants.canonical_key("10057|bz:12718;28=5251") == "10057|bz:12718;"
    assert variants.from_item_string("item:9000004:0:0:0:0:0:1203:0") == "sfx:1203"
    assert variants.from_item_string("item:9000004:0:0:0:0:0:0:0") is None
    raw = json.dumps({"auctions": [
        {"id": 1, "item": {"id": 10057, "bonus_lists": [12718], "modifiers": [{"type": 28, "value": 5239}]}, "quantity": 1, "buyout": 500},
        {"id": 2, "item": {"id": 10057, "bonus_lists": [12718], "modifiers": [{"type": 28, "value": 5251}]}, "quantity": 1, "buyout": 600},
        {"id": 3, "item": {"id": 10057, "bonus_lists": [12718]}, "quantity": 1, "buyout": 700}]}).encode()
    keys = {o.item_key for o in parse_blizzard_house(raw).observations}
    assert keys == {"10057|bz:12718;"}                                                 # one key, not three


def test_rekey_history_moves_old_keys_and_rebuilds_their_days():
    repo = SQLiteRepository()
    repo.upsert_market(canonical_market("us", "pvp", "horde"))
    ing = IngestService(repo, clock=lambda: NOW + DAY)
    day = NOW // DAY
    for k, (mod, price) in enumerate(((5239, 500), (5251, 600))):
        obs = [{"item_id": 10057, "variant": f"bz:12718;28={mod}", "quantity": 1, "unit_buyout": price, "auction_ref": f"r{k}"}]
        ing.import_bytes("addon", json.dumps({"observed_at": day * DAY + k * 3_600_000, "complete": True,
                                              "observations": obs}).encode(), parser="json", market_id=MK)
    out = variants.rekey_history(repo)
    assert out["rows"] == 2 and out["keys"] == 2
    assert {r["item_key"] for r in repo.query("SELECT DISTINCT item_key FROM auction_observation")} == {"10057|bz:12718;"}
    assert repo.one("SELECT snapshots FROM price_daily WHERE item_key='10057|bz:12718;' AND day=?", (day,))["snapshots"] == 2

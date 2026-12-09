"""Your own auctions' unit price end to end (GI-031 follow-up; the 2026-11-28 in-game report at the Neutral
AH): the addon's lines -> importer -> own_auction -> services.my_auctions -> /api/my-auctions -> the in-game
section, plus the calibration tracker. GetOwnedAuctionInfo().buyoutAmount is per unit for a commodity
(326 Aquadynamic Fish Attractors: 454 = 4s 54c each, as the AH showed); the app used to divide it by the
quantity a second time (1c each). Item ids and prices mirror the report; everything else is synthetic."""
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import ingame_harness as H  # noqa: E402

from goldintel.companion.datafile import to_lua  # noqa: E402
from goldintel.companion.importer import import_export  # noqa: E402
from goldintel.companion.ingame import auctions  # noqa: E402
from goldintel.db.repository import SQLiteRepository  # noqa: E402
from goldintel.fees import cut_rate  # noqa: E402
from goldintel.ingest.service import IngestService  # noqa: E402
from goldintel.market import owned  # noqa: E402
from goldintel.markets import canonical_market  # noqa: E402
from goldintel.services import Services  # noqa: E402

# Relative to the real clock: the importer judges a snapshot as evidence for 14 days of real time
# (market/owned.EVIDENCE_MS), so a fixed 2026-11-25 timestamp stopped counting on 2026-12-09.
T_S = (int(time.time()) // 3600) * 3600 - 2 * 3600
NOW = T_S * 1000 + 3_600_000
HORDE, NEUTRAL = "forever.us.pvp.horde", "forever.us.pvp.neutral"
FISH, DIAMOND, THREAD, SWORD, MYSTERY = 6533, 11754, 2320, 9001, 9002
GUID = "Player-4711-0ABC"


def _sv(lines, items=None, t_s=T_S):
    c = {"info": {"name": "Jarragar", "nameSuffix": "Forever", "faction": "horde", "region": "us", "guid": GUID},
         "owned": {"n": {"t": t_s, "list": lines}}}
    db = {"schema": 2, "characters": {GUID: c}, "scans": [], "items": items or {}}
    return ("GoldIntelDB = " + to_lua(db)).encode()


ITEMS = {FISH: {"name": "Aquadynamic Fish Attractor", "stack": 20}, THREAD: {"name": "Coarse Thread", "stack": 200},
         DIAMOND: {"name": "Black Diamond"},                     # no stack size: the snapshot decides
         SWORD: {"name": "Test Sword", "stack": 1}, MYSTERY: {"name": "Mystery Thing"}}
LINES = ["6533,326,454,0,7200,9001,",          # schema 2, the game hadn't said "commodity": raw = per unit
         "11754,79,100,0,7200,9002",           # an older (schema 1) line: raw = per unit (commodity)
         "2320,46,2070,0,7200,9004,45",        # the addon knew: the whole auction + its unit
         "9001,2,9000,0,7200,9005",            # not stackable: raw = the whole auction
         "9002,3,600,0,7200,9006",             # nothing known about the item: no unit shown
         "6533,10,454,1,0,9007"]               # sold: money in the mailbox


def _commodity_snapshot(repo, item, units, at):
    doc = {"auctions": [{"id": 70_000 + i, "item": {"id": item}, "quantity": 20, "unit_price": u, "time_left": "LONG"}
                        for i, u in enumerate(units)]}
    IngestService(repo, clock=lambda: at).import_bytes("blizzard_api", json.dumps(doc).encode(), market_id=NEUTRAL,
                                                     observed_at=at, scope="commodities")


def make(path=":memory:"):
    repo = SQLiteRepository(str(path))
    for f in ("horde", "neutral"):
        repo.upsert_market(canonical_market("us", "pvp", f))
    _commodity_snapshot(repo, DIAMOND, [100, 110, 120], NOW - 2 * 3_600_000)
    # a track row from before the fix: the raw per-unit amount as the buyout
    repo.conn.execute("""INSERT INTO own_auction_track (auction_id, character_id, house, market_id, item_id, quantity,
                         buyout, first_seen, last_seen, updated_at) VALUES (9002, 1, 'n', ?, ?, 79, 100, ?, ?, ?)""",
                      (NEUTRAL, DIAMOND, NOW - 9e6, NOW - 9e6, NOW - 9e6))
    repo.commit()
    import_export(repo, _sv(LINES, ITEMS))
    return repo


def test_resolve_math():
    assert owned.resolve(454, 326, None, True) == {"unit": 454, "total": 454 * 326, "basis": "commodity"}
    assert owned.resolve(9000, 2, None, False) == {"unit": 4500, "total": 9000, "basis": "item"}
    assert owned.resolve(2070, 46, 45, None) == {"unit": 45, "total": 2070, "basis": "addon"}
    assert owned.resolve(600, 3, None, None) == {"unit": None, "total": None, "basis": "unknown"}
    assert owned.resolve(5000, 1, None, None) == {"unit": 5000, "total": 5000, "basis": "addon"}   # one unit: same


def test_importer_keeps_what_the_addon_sent():
    repo = make()
    got = {r["auction_id"]: (r["buyout"], r["unit_price"]) for r in repo.query("SELECT * FROM own_auction")}
    assert got[9001] == (454, None) and got[9002] == (100, None) and got[9004] == (2070, 45)
    st = owned.commodity_status(repo, [FISH, DIAMOND, THREAD, SWORD, MYSTERY], NOW)
    assert st == {FISH: True, DIAMOND: True, THREAD: True, SWORD: False, MYSTERY: None}


def test_my_auctions_units_totals_and_profit():
    repo = make()
    svc = Services(repo, clock=lambda: NOW)
    d = svc.my_auctions()
    by = {a["auction_id"]: a for a in d["auctions"]}
    cut = cut_rate("neutral")
    fish = by[9001]
    assert (fish["unit"], fish["buyout"], fish["unit_basis"]) == (454, 148_004, "commodity")   # 4s 54c, not 1c
    assert fish["net"] == round(148_004 * (1 - cut))
    assert (by[9002]["unit"], by[9002]["buyout"]) == (100, 7_900)                            # Black Diamond x79: 1s
    assert (by[9004]["unit"], by[9004]["buyout"], by[9004]["unit_basis"]) == (45, 2_070, "addon")
    assert (by[9005]["unit"], by[9005]["buyout"], by[9005]["unit_basis"]) == (4_500, 9_000, "item")
    assert by[9006]["unit"] is None and by[9006]["net"] is None and by[9006]["unit_basis"] == "unknown"
    assert by[9007]["status"] == "sold" and by[9007]["net"] == round(4_540 * (1 - cut))
    assert fish["character"] == "Jarragar" and fish["character_guid"] == GUID and fish["house"] == "neutral"   # GB-031: the plain name (the surname is display only)
    active = [a for a in d["auctions"] if a["status"] == "active"]
    assert d["listed_value"] == sum(a["net"] or 0 for a in active) == \
        round(148_004 * (1 - cut)) + round(7_900 * (1 - cut)) + round(2_070 * (1 - cut)) + round(9_000 * (1 - cut))
    assert d["sold_waiting"] == round(4_540 * (1 - cut))
    # undercut against the live floor uses the right unit: diamonds at 100 are the cheapest (100, 110, 120). The 100c
    # listing is this auction itself, so the cheapest OTHER seller is 110 (GB-066: your own listing isn't a competitor)
    assert by[9002]["cheapest"] == 110 and by[9002]["undercut"] is False


def test_api_and_ingame_section_show_the_same_units(tmp_path):
    from goldintel.api.server import App
    path = tmp_path / "owned.db"
    make(path).close()
    api = App(str(path), clock=lambda: NOW).dispatch("GET", "/api/my-auctions", {}, b"")
    svc = Services(SQLiteRepository(str(path)), clock=lambda: NOW)
    sec = H.build_data([("auctions", auctions)], svc=svc, now_ms=NOW,
                       houses={"horde": HORDE, "neutral": NEUTRAL})["ext"]["auctions"]
    rows = {r["aid"]: r for r in sec["mine"]["rows"]}
    for a in api["auctions"]:
        r = rows[a["auction_id"]]
        assert (r.get("u"), r.get("b"), r.get("net")) == (a["unit"], a["buyout"], a["net"])
    assert rows[9001]["u"] == 454 and rows[9001]["b"] == 148_004
    assert rows[9001]["g"] == GUID and rows[9001]["h"] == "neutral" and rows[9001]["ch"] == "Jarragar"
    assert sec["sum"]["lv"] == api["listed_value"]


def test_neutral_row_without_a_market_is_still_the_neutral_house():
    repo = make()
    repo.conn.execute("UPDATE own_auction SET market_id=NULL WHERE auction_id=9004")
    repo.commit()
    svc = Services(repo, clock=lambda: NOW)
    sec = H.build_data([("auctions", auctions)], svc=svc, now_ms=NOW, houses={"horde": HORDE, "neutral": NEUTRAL})
    rows = {r["aid"]: r for r in sec["ext"]["auctions"]["mine"]["rows"]}
    assert rows[9004]["h"] == "neutral"


def test_calibration_tracks_the_whole_auction():
    repo = make()
    track = {r["auction_id"]: r["buyout"] for r in repo.query("SELECT auction_id, buyout FROM own_auction_track")}
    assert track[9001] == 148_004 and track[9004] == 2_070 and track[9005] == 9_000
    assert track[9002] == 7_900, "a row tracked before the fix is corrected by the newer reading"
    assert track[9006] == 600, "unknown: kept as recorded"


def test_item_auction_snapshot_says_not_a_commodity():
    repo = SQLiteRepository()
    repo.upsert_market(canonical_market("us", "pvp", "neutral"))
    doc = {"auctions": [{"id": 1, "item": {"id": 7001}, "quantity": 1, "buyout": 5000, "time_left": "LONG"}]}
    IngestService(repo, clock=lambda: NOW).import_bytes("blizzard_api", json.dumps(doc).encode(), market_id=NEUTRAL,
                                                        observed_at=NOW - 3_600_000, scope="items")
    assert owned.commodity_status(repo, [7001, 7002], NOW) == {7001: False, 7002: None}
    # too old to count (commodity status is looked up over EVIDENCE_MS)
    assert owned.commodity_status(repo, [7001], NOW + owned.EVIDENCE_MS + 1) == {7001: None}

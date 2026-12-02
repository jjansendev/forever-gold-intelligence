"""Disenchant Tracker (disenchanting/tracker.py): cost basis per disenchant (Craft / Flip Tracker, your last
purchase, the market value then), the units it takes off the other trackers, realised vs projected value of
the materials, profit and ROI by hand, outcome rates per band; the import of the addon's records
(round trip, idempotent, poison-tolerant), the migration and the API route. All ids and prices SYNTHETIC
except the Classic material ids (market/disenchant.py)."""
import pytest

from goldintel.companion.importer import import_export
from goldintel.crafting.tracker import track as craft_track
from goldintel.db.repository import SQLiteRepository
from goldintel.disenchanting import records
from goldintel.disenchanting.tracker import MIN_BAND_N, track
from goldintel.flipping.tracker import track as flip_track
from goldintel.market.quote import PriceQuote
from goldintel.markets import canonical_market
from goldintel.services import Services

D, H = 86_400_000, 3_600_000
T0 = 1_795_000_000_000
NOW = T0 + 2 * D
HO = "forever.us.pvp.horde"
BAR, SWORD, CLOAK, RING, BOOT = 2840, 9_400_001, 9_400_002, 9_400_003, 9_400_004
DUST, ESSENCE, SHARD = 10940, 10939, 10978          # Strange Dust, Greater Magic Essence, Small Glimmering Shard
QUOTE = {DUST: 1000, ESSENCE: 2000, SHARD: 5000}    # sell quotes (monkeypatched): after the 5% cut 950 / 1900 / 4750


def mail(repo, cid, kind, at, item, qty, gross, cut=None):
    repo.conn.execute("INSERT INTO auction_mail (character_id, kind, occurred_at, market_id, item_id, item_name, quantity, gross, "
                      "cut, deposit, net, counterparty, fingerprint) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                      (cid, kind, at, HO, item, f"item {item}", qty, gross, cut, None, None, None, f"{kind}{at}{item}"))


def de(repo, cid, key, at, item, mats, q=2, il=20, src="loot"):
    rec = records.parse({"k": key, "t": at // 1000, "id": item, "q": q if item else None, "il": il if item else None,
                         "m": mats, "src": src}, lambda v: int(v) * 1000 if v else None)
    return records.store(repo, cid, rec, NOW)


def quotes(svc):
    def q(market, item, now=None):
        v = QUOTE.get(int(item))
        return PriceQuote(v, "live" if v else "none", "sell", NOW - H if v else None, 3600 if v else None,
                          0.9 if v else 0.0, () if v else ("no_price",))
    svc.sell_quote = q
    return svc


def world(tmp_path):
    repo = SQLiteRepository(str(tmp_path / "de.db"))
    repo.upsert_market(canonical_market("us", "pvp", "horde"))
    cid = repo.upsert_character("Me", "us", faction="horde")
    for iid, name, cls in ((SWORD, "Copper Sword", 2), (CLOAK, "Cloth Cloak", 4), (RING, "Looted Ring", 4), (BOOT, "Boots", 4)):
        repo.upsert_item(iid, source="test", updated_at=T0, name=name, quality=2, item_level=20, class_id=cls, subclass_id=1)
    for iid, name in ((DUST, "Strange Dust"), (ESSENCE, "Greater Magic Essence"), (SHARD, "Small Glimmering Shard")):
        repo.upsert_item(iid, source="test", updated_at=T0, name=name)
    pid = repo.profession_id("Blacksmithing")
    repo.upsert_recipe(recipe_id=5000, name="Copper Sword", profession_id=pid, reagents=[(BAR, 2)], outputs=[(SWORD, 1, 1)],
                       source="test", verification="confirmed")
    mail(repo, cid, "purchase", T0, BAR, 10, 1000)               # 100 a bar -> a sword's materials cost 200
    repo.conn.execute("INSERT INTO craft_log VALUES (?,?,?,?,?)", (cid, 5000, 2, T0 + 1000, "c"))   # 2 swords
    mail(repo, cid, "purchase", T0, CLOAK, 1, 3000)              # a cloak bought on the AH (Flip Tracker)
    mail(repo, cid, "purchase", T0, BOOT, 1, 800)                # boots bought on the AH ...
    repo.conn.execute("INSERT INTO tracker_removal (tracker, item_id, quantity, reason, value, note, created_at) VALUES "
                      "('flip', ?, 1, 'disenchanted', NULL, 'by hand', ?)", (BOOT, T0 + 3 * H))   # ... taken off by hand
    for day in range(10):                                        # the looted ring's market value then: 500
        repo.save_price_daily({"market_id": HO, "item_key": str(RING), "day": T0 // D - day, "min_unit": 500, "p10_unit": 500,
                               "median_unit": 500, "mean_unit": 500, "max_unit": 500, "market_value": 500, "units_listed": 5,
                               "listings": 5, "snapshots": 24, "outliers_removed": 0, "sources": "blizzard_api",
                               "confidence": 1, "computed_at": 1})
    ids = {"e1": de(repo, cid, "a.1", T0 + 2 * H, SWORD, {DUST: 2}),
           "e2": de(repo, cid, "a.2", T0 + 3 * H, SWORD, {DUST: 3, ESSENCE: 1}),
           "e3": de(repo, cid, "a.3", T0 + 4 * H, CLOAK, {DUST: 1}),
           "e4": de(repo, cid, "a.4", T0 + 5 * H, RING, {SHARD: 1}),
           "e5": de(repo, cid, "a.5", T0 + 6 * H, None, {DUST: 2}, src="chat"),     # the client didn't say which item
           "e6": de(repo, cid, "a.6", T0 + 2 * H + 1000, BOOT, {ESSENCE: 1})}
    mail(repo, cid, "sale", T0 + D, DUST, 4, 4000, cut=200)      # 4 dust sold: 3800 after the cut, 950 each
    repo.commit()
    return quotes(Services(repo, lambda: NOW)), ids


def test_cost_basis_values_profit_and_roi_by_hand(tmp_path):
    svc, ids = world(tmp_path)
    t = track(svc, 30)
    ev = {e["de_id"]: e for e in t["events"]}
    e1, e2, e3, e4, e5, e6 = (ev[ids[k]] for k in ("e1", "e2", "e3", "e4", "e5", "e6"))
    # cost basis: craft (2 bars x 100), flip (paid 3000), market then (estimated), unknown, your own removal (800)
    assert (e1["cost"], e1["basis"]) == (200, "craft") and (e2["cost"], e2["basis"]) == (200, "craft")
    assert (e3["cost"], e3["basis"]) == (3000, "flip")
    assert (e4["cost"], e4["basis"], e4["estimated_cost"]) == (500, "market", True)
    assert (e5["cost"], e5["basis"], e5["item_id"]) == (None, "unknown", None)
    assert (e6["cost"], e6["basis"]) == (800, "flip")
    # the 4 dust sold go to the oldest dust: 2 of e1's, 2 of e2's (950 each after the cut)
    assert (e1["realised"], e1["projected"], e1["sold_share"]) == (1900, 0, 1.0)
    assert (e2["realised"], e2["projected"]) == (1900, 950 + 1900)            # 1 dust + 1 essence unsold
    assert e2["sold_share"] == pytest.approx(1900 / (3 * 950 + 1900))         # 0.4 of its value sold
    assert (e3["realised"], e3["projected"]) == (0, 950) and e4["projected"] == 4750 and e5["projected"] == 1900
    s = t["summary"]
    assert s["count"] == 6 and s["cost"] == 200 + 200 + 3000 + 500 + 800 and s["cost_unknown"] == 1
    assert s["cost_estimated"] == 1 and s["item_unknown"] == 1
    assert s["realised"] == 3800 and s["projected"] == 2850 + 950 + 4750 + 1900 + 1900
    assert s["cost_sold"] == 280                                               # 200 x 1 + 200 x 0.4
    assert s["realised_profit"] == 3800 - 280 and s["realised_roi"] == round(3520 / 280, 4)
    # projected: sales + unsold at the quote, of the disenchants with a known cost (e5 left out), minus their cost
    assert s["projected_profit"] == 3800 + (12350 - 1900) - 4700 and s["projected_roi"] == round(9550 / 4700, 4)
    assert s["mats"] == {DUST: 8, ESSENCE: 2, SHARD: 1}
    assert t["windows"]["30"]["count"] == 6 and t["windows"]["90"]["projected_profit"] == 9550
    items = {i["item_key"]: i for i in t["items"]}
    assert items[str(SWORD)]["count"] == 2 and items[str(SWORD)]["cost"] == 400 and items[None]["count"] == 1
    mats = {m["item_id"]: m for m in t["materials"]}
    assert (mats[DUST]["qty"], mats[DUST]["sold"], mats[DUST]["realised"], mats[DUST]["unsold"], mats[DUST]["projected"]) == \
           (8, 4, 3800, 4, 4 * 950)
    assert mats[DUST]["conf"] == 0.9 and mats[DUST]["basis"] == "live"          # the quote's trust goes with it


def test_tracked_units_leave_the_flip_and_craft_trackers_once(tmp_path):
    svc, ids = world(tmp_path)
    ct = craft_track(svc, 60)
    assert not [s for s in ct["open"] if s["item_id"] == SWORD]               # both swords disenchanted
    assert sorted(x["de_event_id"] for x in ct["de_removed"]) == sorted([ids["e1"], ids["e2"]])
    assert all(x["reason"] == "disenchanted" and x["qty"] == 1 and x["cost"] == 200 for x in ct["de_removed"])
    assert not [x for x in ct["removed"] if x.get("de_event_id")]             # not mixed with your own removals
    ft = flip_track(svc, 60)
    assert {p["item_id"] for p in ft["open"]} & {CLOAK, BOOT} == set()
    assert [x["de_event_id"] for x in ft["de_removed"]] == [ids["e3"]]        # the boots: your own removal covers it
    assert [x["item_id"] for x in ft["removed"]] == [BOOT] and ft["removed"][0]["qty"] == 1
    # a second look changes nothing (computed, never written)
    assert len(flip_track(svc, 60)["de_removed"]) == 1 and svc.repo.one("SELECT COUNT(*) n FROM tracker_removal")["n"] == 1


def test_outcome_rates_per_band_against_the_table(tmp_path):
    svc, ids = world(tmp_path)
    b = {x["band"]: x for x in track(svc, 30)["bands"]}
    sw = b["classic-2-2-16"]                       # uncommon weapon 16-20: e1 + e2
    assert sw["n"] == 2 and sw["enough"] is False and MIN_BAND_N > 2
    m = {x["item_id"]: x for x in sw["mats"]}
    assert m[DUST]["yours"] == 2.5 and m[DUST]["typical"] == 0.5 and m[DUST]["ratio"] == 5.0 and m[DUST]["rate"] == 1.0
    assert m[ESSENCE]["yours"] == 0.5 and m[ESSENCE]["typical"] == 1.125 and m[ESSENCE]["rate"] == 0.5
    assert m[SHARD]["yours"] == 0 and m[SHARD]["typical"] == 0.05
    assert sw["kinds"]["dust"] == {"yours": 2.5, "typical": 0.5, "rate": 1.0}
    # value per disenchant at the quote vs the table's expected value per disenchant
    assert sw["value_per"] == round((5 * 950 + 1900) / 2)
    exp = 0.5 * 950 + 1.125 * 1900 + 0.05 * 4750
    assert sw["expected_per"] == round(exp) and sw["luck"] == round(((5 * 950 + 1900) / 2) / exp, 3)
    assert "classic-4-2-16" in b and b["classic-4-2-16"]["n"] == 3            # cloak, ring, boots (armour)


def test_empty_database_gives_an_empty_page(tmp_path):
    repo = SQLiteRepository(str(tmp_path / "e.db"))
    t = track(Services(repo, lambda: NOW), 60)
    assert t["summary"]["count"] == 0 and t["items"] == [] and t["events"] == [] and t["notes"]


# ── the addon's records: SavedVariables -> importer -> database ───────────
def sv(records_lua: str) -> bytes:
    return (b'GoldIntelDB = { ["schema"] = 2, ["characters"] = { ["Me-Forever"] = { ["info"] = { ["name"] = "Me", '
            b'["realm"] = "Forever", ["region"] = "us", ["faction"] = "Horde" }, ["disenchants"] = { '
            + records_lua.encode() + b' } } } }')


GOOD = ('{ ["k"] = "1795000100.1", ["t"] = 1795000100, ["id"] = 9400001, ["l"] = "item:9400001:0:0:0:0:0:1019:0", '
        '["q"] = 2, ["il"] = 20, ["src"] = "loot", ["m"] = { [10940] = 2, [10939] = 1 } }, '
        '{ ["k"] = "1795000200.1", ["t"] = 1795000200, ["src"] = "chat", ["m"] = { [10940] = 1 } }')


def test_round_trip_is_idempotent_and_keeps_the_most_complete_copy(tmp_path):
    repo = SQLiteRepository(str(tmp_path / "r.db"))
    rep = import_export(repo, sv(GOOD + ', { ["k"] = "1795000300.1", ["t"] = 1795000300, ["id"] = 9400002, ["o"] = 1, '
                                       '["m"] = { [10940] = 1 } }'))
    assert rep.disenchants == 3
    ev = repo.query("SELECT * FROM de_event ORDER BY occurred_at")
    assert [(e["item_id"], e["item_key"], e["quality"], e["item_level"], e["mats_source"], e["complete"]) for e in ev] == [
        (9400001, "9400001|sfx:1019", 2, 20, "loot", 1), (None, None, None, None, "chat", 1),
        (9400002, "9400002", None, None, "none", 0)]                    # saved while its loot window was still open
    assert ev[0]["occurred_at"] == 1795000100000 and ev[0]["source"] == "addon" and ev[0]["imported_at"]
    # the same file again: nothing added
    import_export(repo, sv(GOOD))
    assert repo.one("SELECT COUNT(*) n FROM de_event")["n"] == 3 and repo.one("SELECT COUNT(*) n FROM de_mat")["n"] == 4
    # the open record, closed with its loot read: updated in place (more materials, complete)
    import_export(repo, sv('{ ["k"] = "1795000300.1", ["t"] = 1795000300, ["id"] = 9400002, ["src"] = "loot", '
                           '["m"] = { [10940] = 3, [10978] = 1 } }'))
    e = repo.one("SELECT * FROM de_event WHERE item_id=9400002")
    mats = {m["item_id"]: m["quantity"] for m in repo.query("SELECT * FROM de_mat WHERE de_id=?", (e["de_id"],))}
    assert e["complete"] == 1 and e["mats_source"] == "loot" and mats == {10940: 3, 10978: 1}
    assert repo.one("SELECT COUNT(*) n FROM de_event")["n"] == 3


def test_poisoned_records_are_skipped_and_counted_never_fail_the_import(tmp_path):
    repo = SQLiteRepository(str(tmp_path / "p.db"))
    bad = ('"junk", { ["t"] = 1795000400 }, { ["k"] = "x" }, { ["k"] = "1795000500.1", ["t"] = 1795000500, '
           '["id"] = "abc", ["m"] = { [10940] = -3, ["dust"] = 2, [10938] = 1e300 } }')
    rep = import_export(repo, sv(GOOD + ", " + bad))
    assert repo.one("SELECT COUNT(*) n FROM de_event")["n"] == 3                # the good two + the one with a key and time
    odd = repo.one("SELECT * FROM de_event WHERE occurred_at=1795000500000")
    assert odd["item_id"] is None and not repo.query("SELECT * FROM de_mat WHERE de_id=?", (odd["de_id"],))
    assert rep.bad_records.get("disenchant") == 2 and rep.missing_time.get("disenchant") == 1
    assert any("disenchant" in w for w in rep.warnings)


def test_migration_12_adds_the_tables_to_an_older_database(tmp_path):
    p = tmp_path / "old.db"
    repo = SQLiteRepository(str(p))
    repo.conn.execute("DROP TABLE de_mat")
    repo.conn.execute("DROP TABLE de_event")
    repo.conn.execute("DELETE FROM schema_migrations WHERE version=12")
    repo.conn.execute("PRAGMA user_version = 0")
    repo.conn.commit()
    repo.conn.close()
    from goldintel.db import repository as R
    R._MIGRATED.clear()
    repo = SQLiteRepository(str(p))
    assert repo.one("SELECT 1 x FROM schema_migrations WHERE version=12")
    assert {"de_event", "de_mat"} <= {r["name"] for r in repo.query("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "12: disenchant tracker: de_event + de_mat" not in repo.destructive_pending()   # additive: never blocked


def test_api_route(tmp_path):
    from goldintel.api.server import App
    svc, ids = world(tmp_path)
    app = App(str(tmp_path / "de.db"), clock=lambda: NOW)
    d = app.dispatch("GET", "/api/disenchant-tracker", {"days": "30"}, b"")
    assert d["days"] == 30 and d["summary"]["count"] == 6 and set(d["windows"]) == {"30", "60", "90"}

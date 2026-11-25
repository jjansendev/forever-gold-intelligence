"""Profession shuffles: multi-step craft / disenchant chains. All ids and prices are SYNTHETIC."""
import json

from goldintel.db.repository import SQLiteRepository
from goldintel.ingest.service import IngestService
from goldintel.markets import canonical_market
from goldintel.services import Services
from goldintel.sources.community import save_disenchant_bands

NOW = 1_795_000_000_000
H = 3_600_000
MKT = "forever.us.pvp.horde"
ORE, BAR, BELT, LINEN, DUST, JUNK = 9_200_001, 9_200_002, 9_200_003, 9_200_004, 9_200_005, 9_200_006
SMELT, BELT_R, JUNK_R = 9_300_001, 9_300_002, 9_300_003


def build(enchanting=True, bar_price=20):
    repo = SQLiteRepository()
    repo.upsert_market(canonical_market("us", "pvp", "horde"))
    for iid, name, cls, q, lvl, vend in ((ORE, "Ore", 7, 1, 10, 1), (BAR, "Bar", 7, 1, 10, 2),
                                         (BELT, "Belt", 4, 2, 12, 5), (LINEN, "Linen", 7, 1, 5, 1),
                                         (DUST, "Dust", 7, 1, 10, 3), (JUNK, "Junk", 4, 1, 5, 1)):
        repo.upsert_item(iid, name=name, quality=q, item_level=lvl, vendor_sell=vend, class_id=cls, subclass_id=0,
                         source="test", updated_at=NOW)
    cid = repo.upsert_character("Crafter", "us", faction="horde", level=30)
    repo.set_profession(cid, 186, 100, 150, NOW)                                   # Mining
    repo.set_profession(cid, 164, 100, 150, NOW)                                   # Blacksmithing
    if enchanting:
        repo.set_profession(cid, 333, 100, 150, NOW)
    repo.upsert_recipe(recipe_id=SMELT, name="Smelt Ore", profession_id=186, reagents=[(ORE, 1)],
                       outputs=[(BAR, 1, 1)], source="test", verification="unverified")
    repo.upsert_recipe(recipe_id=BELT_R, name="Belt", profession_id=164, reagents=[(BAR, 6), (LINEN, 2)],
                       outputs=[(BELT, 1, 1)], source="test", verification="unverified")
    repo.upsert_recipe(recipe_id=JUNK_R, name="Junk", profession_id=164, reagents=[(LINEN, 1)],
                       outputs=[(JUNK, 1, 1)], source="test", verification="unverified")
    repo.set_known_recipes(cid, [SMELT, BELT_R, JUNK_R], NOW)
    save_disenchant_bands(repo, {"bands": [{"bandId": "armor-green-5-15", "itemClass": 4, "quality": 2, "minLevel": 5,
                                            "maxLevel": 15, "windows": 500,
                                            "materials": [{"itemId": DUST, "chance": 0.8, "perDisenchant": 0.8}]}]})
    ing = IngestService(repo, clock=lambda: NOW)
    prices = {ORE: 10, BAR: bar_price, BELT: 50, LINEN: 5, DUST: 200}
    obs = [{"item_id": i, "quantity": 20, "unit_buyout": p, "auction_ref": f"{i}"} for i, p in prices.items()]
    ing.import_bytes("addon", json.dumps({"observed_at": NOW - H, "complete": True, "observations": obs}).encode(),
                     parser="json", market_id=MKT, scope="all")
    svc = Services(repo, clock=lambda: NOW)
    svc.refresh_rollups(NOW - 3 * 86_400_000)
    return svc


def find(res, item):
    return next((s for s in res["shuffles"] if s["start_item"] == item), None)


def test_ore_to_bar_to_belt_to_disenchant_to_dust():
    res = build().shuffles(MKT)
    s = find(res, ORE)
    assert s is not None and s["needs_enchanting"] and s["steps"] == 3
    # per ore: (0.8 dust x 200 x 0.95 - 2 linen x 5) / 6 bars = 23.67; ore costs 10
    assert abs(s["profit_per_unit"] - (round((0.8 * 190 - 10) / 6, 2) - 10)) < 0.2
    assert set(s["professions"]) == {"Mining", "Blacksmithing", "Enchanting"}
    assert s["sells"][0]["item"] == DUST and abs(s["sells"][0]["qty"] - 0.8 / 6) < 1e-3
    r = s["route"]
    assert r["kind"] == "craft" and r["recipe"] == "Smelt Ore" and r["known_by"] == "Crafter"
    belt = r["children"][0]
    assert belt["kind"] == "craft" and belt["recipe"] == "Belt" and belt["other_reagents"][0]["item"] == LINEN
    assert belt["children"][0]["kind"] == "disenchant"


def test_no_enchanter_means_no_disenchant_routes_and_no_fake_profit():
    res = build(enchanting=False).shuffles(MKT)
    assert res["enchanters"] == [] and all(not s["needs_enchanting"] for s in res["shuffles"])
    s = find(res, ORE)                                   # smelting alone: bar 20 x 0.95 = 19 > ore 10
    assert s is not None and s["steps"] == 1 and s["sells"][0]["item"] == BAR
    assert find(res, LINEN) is None                       # Junk only vendors for 1c: not a shuffle


def test_selling_as_is_is_not_reported():
    res = build(enchanting=False, bar_price=9).shuffles(MKT)   # bar now worth less than the ore
    assert find(res, ORE) is None


def test_depth_limits_the_number_of_conversions():
    out = build().shuffles(MKT, depth=1)                   # depth 1: only one conversion
    assert out["shuffles"] and all(s["steps"] <= 1 for s in out["shuffles"])


def test_demand_summary_finds_the_bottleneck():
    from goldintel.crafting.shuffle import Plan, demand_summary
    buy = Plan("ah", 1, 10.0, {"units_listed": 500, "demand_per_day": 40.0})
    sells = [{"item": 2, "qty": 0.5, "how": "AH", "demand_per_day": 100.0},     # absorbs 100*.25/.5 = 50 inputs/day
             {"item": 3, "qty": 2.0, "how": "AH", "demand_per_day": 40.0},      # absorbs 40*.25/2 = 5 inputs/day
             {"item": 4, "qty": 1.0, "how": "vendor", "demand_per_day": None}]  # vendor: unlimited
    d = demand_summary(sells, buy)
    assert d["inputs_per_day"] == 5.0 and d["bottleneck_item"] == 3 and d["level"] == "medium"
    assert d["input_listed"] == 500
    assert demand_summary([{"item": 2, "qty": 1, "how": "AH", "demand_per_day": None}], buy)["level"] == "unknown"
    assert demand_summary([{"item": 4, "qty": 1, "how": "vendor"}], buy)["level"] == "unlimited (vendor)"


def test_shuffles_carry_demand():
    res = build().shuffles(MKT)
    s = find(res, ORE)
    assert "demand" in s and s["demand"]["bottleneck_item"] in (DUST, None) and s["demand"]["input_listed"] == 20

"""Profession planner over the recipe database: any profession, learn costs, trainer data,
made-item credit. SYNTHETIC ids and prices."""
import json

from goldintel.db.repository import SQLiteRepository
from goldintel.ingest.service import IngestService
from goldintel.market.history import DAY_MS
from goldintel.markets import canonical_market
from goldintel.services import Services
from goldintel.sources.hub import import_recipe_catalog

NOW = 1_795_000_000_000
M = "forever.us.pvp.horde"
DUST, ESS, WOOD, FORMULA, WAND, ROD = 9_400_001, 9_400_002, 4470, 9_400_004, 9_400_005, 9_400_006


def build():
    repo = SQLiteRepository()
    repo.upsert_market(canonical_market("us", "pvp", "horde"))
    ing = IngestService(repo, clock=lambda: NOW)
    for d in range(5, -1, -1):
        obs = [{"item_id": DUST, "quantity": 20, "unit_buyout": 50 + k, "auction_ref": f"{d}d{k}"} for k in range(5)]
        obs += [{"item_id": ESS, "quantity": 5, "unit_buyout": 400 + k, "auction_ref": f"{d}e{k}"} for k in range(5)]
        obs += [{"item_id": FORMULA, "quantity": 1, "unit_buyout": 3000, "auction_ref": f"{d}f"}]
        ing.import_bytes("addon", json.dumps({"observed_at": NOW - d * DAY_MS - 3600_000, "complete": True,
                                              "observations": obs}).encode(), parser="json", market_id=M, scope="all")
    import_recipe_catalog(repo, {"format": 1, "build": "test", "items": {
        str(WOOD): {"name": "Simple Wood", "buy": 38, "sell": 7}, str(WAND): {"name": "Wand", "sell": 100},
        str(FORMULA): {"name": "Formula: Shiny"}},
        "recipes": [
            {"id": 1, "name": "Dusty Rod", "skill": 333, "profession": "Enchanting", "reagents": [[DUST, 1], [WOOD, 1]],
             "makes": [ROD, 1], "orange": 1, "yellow": 30, "green": 40, "grey": 50, "learn": "auto"},
            {"id": 2, "name": "Lesser Wand", "skill": 333, "profession": "Enchanting", "reagents": [[ESS, 1], [WOOD, 1]],
             "makes": [WAND, 1], "orange": None, "yellow": 60, "green": 80, "grey": 100, "learn": "trainer"},
            {"id": 3, "name": "Shiny Enchant", "skill": 333, "profession": "Enchanting", "reagents": [[ESS, 3]],
             "makes": None, "orange": 40, "yellow": 70, "green": 85, "grey": 100, "learn": "item",
             "teach_item": FORMULA, "teach_skill": 40},
            {"id": 4, "name": "Mystery", "skill": 333, "profession": "Enchanting", "reagents": [[9_499_999, 1]],
             "makes": None, "orange": 1, "yellow": 90, "green": 95, "grey": 100, "learn": "trainer"},
        ]})
    svc = Services(repo, clock=lambda: NOW)
    svc.refresh_rollups(NOW - 10 * DAY_MS)
    return svc


def test_plans_a_profession_no_character_has():
    svc = build()
    d = svc.leveling(M, None, "Enchanting", 100)
    p = d["plan"]
    assert d["current"] == 1 and not d["has_profession"] and p["reachable"]
    legs = [(l["skill_from"], l["skill_to"], l["recipe_name"]) for l in p["legs"]]
    assert legs[0][:2] == (1, legs[0][1]) and legs[0][2] == "Dusty Rod"
    assert legs[-1][1] == 100
    # trainer recipe with no learn skill: assumed from yellow (60) and flagged
    wand = next(l for l in p["legs"] if l["recipe_name"] == "Lesser Wand")
    assert wand["orange_estimated"] and wand["bands"][0] == 60
    # the vendor-only reagent is priced from the client's vendor price; the unpriceable one is left out
    shop = {s["name"]: s for s in d["shopping"]}
    assert shop["Simple Wood"]["source"] == "vendor" and shop["Simple Wood"]["unit"] == 38
    assert any(e["name"] == "Mystery" and "no price" in e["why"] for e in d["excluded"])


def test_trainer_data_and_your_own_colours_win():
    svc = build()
    svc.repo.conn.execute("INSERT INTO trainer_service VALUES ('Enchanting','Lesser Wand',25,500,10,1)")
    svc.repo.set_setting("recipe_band_overrides", {"1": [1, 20, 25, 30]})
    p = svc.leveling(M, None, "Enchanting", 100)["plan"]
    wand = next(l for l in p["legs"] if l["recipe_name"] == "Lesser Wand")
    assert wand["bands"][0] == 25 and not wand["orange_estimated"] and wand["learn_cost"] == 500
    rod = next(l for l in p["legs"] if l["recipe_name"] == "Dusty Rod")
    assert rod["bands"] == (1, 20, 25, 30)


def test_recipe_item_cost_counts_once_and_credit_lowers_cost():
    svc = build()
    p = svc.leveling(M, None, "Enchanting", 100, current=70)["plan"]
    shiny = [l for l in p["legs"] if l["recipe_name"] == "Shiny Enchant"]
    if shiny:
        assert shiny[0]["learn_cost"] == 3000 and sum(l["learn_cost"] for l in shiny) == 3000
    none = svc.leveling(M, None, "Enchanting", 60, credit="none")["plan"]["materials_cost"]
    vend = svc.leveling(M, None, "Enchanting", 60, credit="vendor")["plan"]["materials_cost"]
    assert vend <= none


def test_no_database_yet_says_so():
    repo = SQLiteRepository()
    repo.upsert_market(canonical_market("us", "pvp", "horde"))
    repo.set_setting("hub.recipes_try", {"at": NOW, "error": "offline"})      # no download in tests
    d = Services(repo, clock=lambda: NOW).leveling(M, None, "Alchemy", 150)
    assert d["plan"] is None and "recipe database" in d["note"]


def test_cooldown_recipes_are_not_used_to_level():
    svc = build()
    svc.repo.conn.execute("UPDATE recipe_catalog SET cooldown_ms=3600000 WHERE recipe_id=1")
    d = svc.leveling(M, None, "Enchanting", 100)
    assert any(e["name"] == "Dusty Rod" and "cooldown" in e["why"] for e in d["excluded"])
    assert all(l["recipe_name"] != "Dusty Rod" for l in (d["plan"] or {}).get("legs", []))


# ── objective, Mining nodes, Poisons (route-level, SYNTHETIC recipes) ───────────────────────────
from goldintel.crafting.leveling import SkillBands  # noqa: E402
from goldintel.crafting.levelguide import Candidate, mining_nodes, route  # noqa: E402


def _cands():
    # cheap but slow (yellow from 1: 50% at best), dear but always orange
    return [Candidate(1, "Cheap", SkillBands(1, 1, 50, 101), cost=10, learn="auto"),
            Candidate(2, "Dear", SkillBands(1, 101, 120, 140), cost=200, learn="auto")]


def test_objective_trades_gold_for_crafts():
    gold = route(_cands(), 1, 50, objective="gold")
    crafts = route(_cands(), 1, 50, objective="crafts")
    bal = route(_cands(), 1, 50, objective="balanced")
    assert gold["objective"] == "gold" and {l["recipe_name"] for l in gold["legs"]} == {"Cheap"}
    assert crafts["legs"][-1]["recipe_name"] == "Dear" and crafts["crafts"] == 49
    assert crafts["crafts"] < gold["crafts"] and crafts["total_cost"] > gold["total_cost"]
    assert gold["total_cost"] <= bal["total_cost"] <= crafts["total_cost"]
    assert crafts["crafts"] <= bal["crafts"] <= gold["crafts"]


def test_unknown_objective_rejected():
    import pytest
    with pytest.raises(ValueError):
        route(_cands(), 1, 50, objective="fast")


def test_mining_nodes_fill_gaps_where_no_smelt_gives_points():
    smelt = [Candidate(10, "Smelt Copper", SkillBands(1, 25, 47, 70), cost=5, learn="auto")]
    p = route(smelt, 1, 140, gather=mining_nodes())
    assert p["reachable"] and p["gather_points"] > 0
    kinds = [(l["kind"], l["recipe_name"]) for l in p["legs"]]
    assert kinds[0] == ("craft", "Smelt Copper")
    assert ("gather", "Mine Iron Deposits") in kinds
    assert all(l["expected_crafts"] == 0 and l["expected_cost"] == 0 for l in p["legs"] if l["kind"] == "gather")
    assert p["legs"][0]["alt"] and "copper vein" in p["legs"][0]["alt"].lower()
    assert p["crafts"] == round(sum(l["expected_crafts"] for l in p["legs"] if l["kind"] == "craft"), 1)
    # without nodes it stalls where smelting stops
    assert route(smelt, 1, 140)["blocked_at"] == 70


def test_poisons_route_from_vendor_supplies_without_ah_listings():
    repo = SQLiteRepository()
    repo.upsert_market(canonical_market("us", "pvp", "horde"))
    import_recipe_catalog(repo, {"format": 1, "build": "test", "items": {
        "2928": {"name": "Dust of Decay", "buy": 20, "sell": 5}, "3371": {"name": "Empty Vial", "buy": 20, "sell": 1}},
        "recipes": [{"id": 8681, "name": "Instant Poison", "skill": 40, "profession": "Poisons",
                     "reagents": [[2928, 1], [3371, 1]], "makes": [6947, 1], "orange": None, "yellow": 125,
                     "green": 150, "grey": 175, "learn": "auto"}]})
    d = Services(repo, clock=lambda: NOW).leveling(M, None, "Poisons", 100)
    p = d["plan"]
    assert p["reachable"] and p["legs"][0]["recipe_name"] == "Instant Poison" and p["legs"][0]["skill_from"] == 1
    assert {s["name"]: s["source"] for s in d["shopping"]}["Dust of Decay"] == "vendor"
    assert p["ranks"] == [] and "Rogues" in d["profession_note"]

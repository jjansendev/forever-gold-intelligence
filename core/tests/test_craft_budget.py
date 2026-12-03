"""Crafting budget plan: which crafts and how much of each material a budget buys, from the real
listings (cheapest first), within demand, share and profit limits. SYNTHETIC ids and prices."""
import json

from goldintel.db.repository import SQLiteRepository
from goldintel.ingest.service import IngestService
from goldintel.market.history import DAY_MS
from goldintel.markets import canonical_market
from goldintel.services import Services

NOW = 1_795_000_000_000
H = 3_600_000
M = "forever.us.pvp.horde"
BAR, BOLT, GEM, RING = 9_300_001, 9_300_002, 9_300_003, 9_300_004


def build():
    repo = SQLiteRepository()
    repo.upsert_market(canonical_market("us", "pvp", "horde"))
    ing = IngestService(repo, clock=lambda: NOW)
    for d in range(6, -1, -1):
        ts = NOW - d * DAY_MS - H
        obs = [{"item_id": BAR, "quantity": 10, "unit_buyout": 100, "auction_ref": f"{d}b1"},     # 10 at 100
               {"item_id": BAR, "quantity": 10, "unit_buyout": 150, "auction_ref": f"{d}b2"},     # then 10 at 150
               {"item_id": BOLT, "quantity": 1, "unit_buyout": 400, "auction_ref": f"{d}o1"},
               {"item_id": GEM, "quantity": 2, "unit_buyout": 1000, "auction_ref": f"{d}g1"},
               {"item_id": RING, "quantity": 1, "unit_buyout": 5000, "auction_ref": f"{d}r1"}]
        # only today's scan is a complete one: no scan pairs, so demand is UNKNOWN (not a measured 0, which would
        # mean nothing sells: GI-013), and the plan falls back to 3 crafts, labelled theoretical
        ing.import_bytes("addon", json.dumps({"observed_at": ts, "complete": d == 0, "observations": obs}).encode(),
                         parser="json", market_id=M, scope="all")
    pid = repo.profession_id("Engineering")
    # 5 bars -> 2 bolts (sold ~400 each): 1000-ish of bars makes ~760 after the cut... profitable only at 100-each bars
    repo.upsert_recipe(recipe_id=1, name="Bolts", profession_id=pid, reagents=[(BAR, 2)], outputs=[(BOLT, 1, 1)],
                       source="test", verification="confirmed")
    repo.upsert_recipe(recipe_id=2, name="Ring", profession_id=repo.profession_id("Jewelcrafting") or pid,
                       reagents=[(GEM, 1)], outputs=[(RING, 1, 1)], source="test", verification="confirmed")
    svc = Services(repo, clock=lambda: NOW)
    svc.refresh_rollups(NOW - 10 * DAY_MS)
    return svc


def test_budget_buys_from_real_listings_and_stops_where_it_should():
    svc = build()
    r = svc.crafting(M, budget=100_000, sell_days=3)
    p = r["budget_plan"]
    crafts = {c["name"]: c for c in p["crafts"]}
    # Ring: a gem at 1000 makes a ring worth ~4750 after the cut; only 2 gems are listed
    assert crafts["Ring"]["crafts"] == 2
    # Bolts: 2 bars a craft; at 100 each it pays (400*0.95 - 200), at 150 each it doesn't (380 - 300 = 80 > 0 still pays),
    # but demand is unknown, so 3 crafts at most
    assert crafts["Bolts"]["crafts"] == 3 and crafts["Bolts"]["capped_by"].startswith("unknown")
    shop = {s["item_id"]: s for s in p["shopping"]}
    assert shop[BAR]["buy"] == 6 and shop[BAR]["est_cost"] == 600 and shop[BAR]["pay_up_to"] == 100
    assert shop[GEM]["buy"] == 2 and shop[GEM]["est_cost"] == 2000
    assert p["spend"] == 2600 and p["left"] == 100_000 - 2600


def test_small_budget_and_materials_you_hold():
    svc = build()
    p = svc.crafting(M, budget=1500, sell_days=3)["budget_plan"]
    assert {c["name"] for c in p["crafts"]} == {"Bolts"}          # a ring (1000) is over half of 1500: the default cap
    p = svc.crafting(M, budget=1500, sell_days=3, max_share=1.0)["budget_plan"]
    assert p["spend"] <= 1500 and {c["name"] for c in p["crafts"]} == {"Ring", "Bolts"}
    assert p["crafts"][0]["name"] == "Ring"                        # best return per gold first
    cid = svc.repo.upsert_character("Me", "us", faction="horde")
    svc.repo.conn.execute("INSERT INTO inventory_snapshot VALUES (?,?,?,?,?)", (cid, "bags", GEM, 1, NOW))
    svc.repo.commit()
    p = svc.crafting(M, budget=1500, sell_days=3, max_share=1.0)["budget_plan"]
    gem = next(s for s in p["shopping"] if s["item_id"] == GEM)
    assert gem["have"] == 1 and gem["buy"] == gem["need"] - 1
    # max share: no recipe gets more than its share of the budget
    p = svc.crafting(M, budget=100_000, sell_days=3, max_share=0.01)["budget_plan"]
    assert all(c["cost"] <= 1000 for c in p["crafts"])


def test_who_crafts_and_where_materials_go():
    svc = build()
    alt = svc.repo.upsert_character("Gearhead", "us", faction="horde")
    main = svc.repo.upsert_character("Mainguy", "us", faction="horde")
    svc.repo.set_known_recipes(alt, {1}, NOW)                 # Bolts
    svc.repo.set_known_recipes(main, {2}, NOW)                # Ring
    svc.repo.conn.execute("INSERT INTO inventory_snapshot VALUES (?,?,?,?,?)", (main, "bags", BAR, 2, NOW))
    svc.repo.commit()
    p = svc.crafting(M, budget=100_000, sell_days=3, max_share=1.0)["budget_plan"]
    c = {x["name"]: x for x in p["crafts"]}
    assert c["Bolts"]["crafter"] == "Gearhead" and c["Ring"]["crafter"] == "Mainguy"
    shop = {x["item_id"]: x for x in p["shopping"]}
    assert shop[BAR]["send_to"] == ["Gearhead"] and shop[BAR]["held_by"] == {"Mainguy": 2}
    assert shop[GEM]["send_to"] == ["Mainguy"]
    assert shop[BAR]["for"][0]["recipe"] == "Bolts"


def test_saved_plan_keeps_its_progress(tmp_path):
    from goldintel.api.server import App
    db = str(tmp_path / "p.db")
    repo = SQLiteRepository(db)
    cid = repo.upsert_character("Gearhead", "us", faction="horde")
    repo.commit()
    app = App(db)
    plan = {"budget": 5000, "spend": 600, "profit": 540, "market_id": M,
            "crafts": [{"recipe_id": 1, "name": "Bolts", "crafts": 3, "units": 3, "output_item": BOLT, "cost": 600, "profit": 540,
                        "crafter": "Gearhead", "crafters": ["Gearhead"]}],
            "shopping": [{"item_id": BAR, "name": "Bar", "need": 6, "have": 0, "buy": 6, "pay_up_to": 100, "source": "auction",
                          "for": [{"recipe": "Bolts", "crafts": 3}], "cart_keys": ["c1"], "send_to": ["Gearhead"]}]}
    r = app.dispatch("POST", "/api/craft-plan", {}, json.dumps({"plan": plan}).encode())
    assert r["plan"]["crafts"][0]["made"] == 0 and r["plan"]["shopping"][0]["send_to"] == ["Gearhead"]
    saved_at = r["plan"]["saved_at"]
    repo.set_setting("cart", [{"k": "c1", "group": "craft", "id": BAR, "q": 6, "max": 100, "from": "horde", "to": ""}])
    repo.set_setting("cart.bought", {"c1": 4})
    repo.conn.execute("INSERT INTO craft_log VALUES (?,?,?,?,?)", (cid, 1, 2, saved_at + 1000, "x"))
    repo.conn.execute("INSERT INTO craft_log VALUES (?,?,?,?,?)", (cid, 1, 9, saved_at - 1000, "old"))   # before the plan
    repo.commit()
    g = app.dispatch("GET", "/api/craft-plan", {}, b"")["plan"]
    assert g["crafts"][0]["made"] == 2 and g["shopping"][0]["bought"] == 4 and g["shopping"][0]["in_cart"]
    assert app.dispatch("POST", "/api/craft-plan/clear", {}, b"{}") == {"plan": None}
    assert app.dispatch("GET", "/api/craft-plan", {}, b"")["plan"] is None


def test_mail_plan_for_the_game():
    from goldintel.companion.datafile import mail_plan
    svc = build()
    gh = svc.repo.upsert_character("Gearhead", "us", faction="horde")
    svc.repo.conn.execute("INSERT INTO inventory_snapshot VALUES (?,?,?,?,?)", (gh, "bags", BAR, 2, NOW))
    svc.repo.set_setting("craft_plan", {"saved_at": 555, "crafts": [{"name": "Bolts", "crafter": "Gearhead", "crafts": 3},
                                                                    {"name": "Ring", "crafter": None, "crafts": 1}],
                                        "shopping": [{"item_id": BAR, "for": [{"recipe": "Bolts", "crafts": 3, "qty": 6}]},
                                                     {"item_id": GEM, "for": [{"recipe": "Ring", "crafts": 1, "qty": 1}]}]})
    assert mail_plan(svc.repo) == {"id": 555, "items": [{"to": "Gearhead", "id": BAR, "q": 4}]}   # 6 needed, holds 2; no crafter: nothing


def test_a_lone_sky_high_listing_is_not_the_market_value():
    from goldintel.market.analysis import analyse_item
    repo = SQLiteRepository()
    repo.upsert_market(canonical_market("us", "pvp", "horde"))
    ing = IngestService(repo, clock=lambda: NOW)
    FISH = 9_300_009
    for d in range(6, 0, -1):
        ts = NOW - d * DAY_MS
        ing.import_bytes("addon", json.dumps({"observed_at": ts, "complete": True, "observations": [
            {"item_id": FISH, "quantity": 1, "unit_buyout": 109 + k, "auction_ref": f"{d}:{k}"} for k in range(4)]}).encode(),
            parser="json", market_id=M, scope="all")
    ing.import_bytes("addon", json.dumps({"observed_at": NOW - 60_000, "complete": True, "observations": [
        {"item_id": FISH, "quantity": 1, "unit_buyout": 10099, "auction_ref": "lone"}]}).encode(), parser="json", market_id=M, scope="all")
    svc = Services(repo, clock=lambda: NOW)
    svc.refresh_rollups(NOW - 10 * DAY_MS)
    a = analyse_item(repo, svc.h, M, str(FISH), NOW)
    assert a.current_min == 10099                                   # it is what's listed...
    assert a.market_value == a.hist_median_30d < 200                # ...but not what it's worth
    assert any(f.code == "lone_high_listing" for f in a.flags)


def test_max_crafts_per_recipe():
    svc = build()
    p = svc.crafting(M, budget=100_000, sell_days=3, max_crafts=2)["budget_plan"]
    c = {x["name"]: x for x in p["crafts"]}
    assert c["Bolts"]["crafts"] == 2 and c["Bolts"]["capped_by"] == "your max crafts"
    assert c["Ring"]["crafts"] == 2 and p["max_crafts"] == 2


def test_crafted_items_are_not_valued_at_a_price_spike():
    """Bandage-style: usually 10c with hundreds listed; the latest look saw 5 listings at ~78s."""
    from goldintel.crafting.valuation import CurrentMarketProvider
    repo = SQLiteRepository()
    repo.upsert_market(canonical_market("us", "pvp", "horde"))
    ing = IngestService(repo, clock=lambda: NOW)
    BAND = 9_300_010
    for d in range(6, 0, -1):
        ing.import_bytes("addon", json.dumps({"observed_at": NOW - d * DAY_MS, "complete": True, "observations": [
            {"item_id": BAND, "quantity": 20, "unit_buyout": 10, "auction_ref": f"{d}:{k}"} for k in range(30)]}).encode(),
            parser="json", market_id=M, scope="all")
    ing.import_bytes("addon", json.dumps({"observed_at": NOW - 60_000, "complete": True, "observations": [
        {"item_id": BAND, "quantity": 1, "unit_buyout": 7800 + k, "auction_ref": f"hi{k}"} for k in range(5)]}).encode(),
        parser="json", market_id=M, scope="all")
    svc = Services(repo, clock=lambda: NOW)
    svc.refresh_rollups(NOW - 10 * DAY_MS)
    assert CurrentMarketProvider(svc.h, M, NOW).price(BAND).value >= 7800        # buying: what's listed
    sell = CurrentMarketProvider(svc.h, M, NOW, selling=True).price(BAND)
    assert sell.value == 10 and sell.method == "historical_median_30d" and "30-day median" in sell.notes[0]
    from goldintel.market.analysis import analyse_item
    a = analyse_item(repo, svc.h, M, str(BAND), NOW)                               # 5 listings, but far fewer than usual
    assert a.market_value == 10 and any(f.code == "lone_high_listing" for f in a.flags)


def test_safeguards_hold_back_unverifiable_sell_prices():
    from goldintel.markets import canonical_market as cm
    svc = build()
    repo, ing = svc.repo, IngestService(svc.repo, clock=lambda: NOW)
    NEW, CHEAP, ODD = 9_300_020, 9_300_021, 9_300_022
    other = cm("us", "pvp", "alliance")
    repo.upsert_market(other)
    for d in range(6, -1, -1):                                         # other house: ODD sells for ~50c, for days
        ing.import_bytes("addon", json.dumps({"observed_at": NOW - d * DAY_MS - H, "complete": True, "observations": [
            {"item_id": ODD, "quantity": 5, "unit_buyout": 50, "auction_ref": f"o{d}:{k}"} for k in range(10)]}).encode(),
            parser="json", market_id=other.market_id, scope="all")
    ing.import_bytes("addon", json.dumps({"observed_at": NOW - H // 2, "complete": True, "observations": [
        {"item_id": BAR, "quantity": 10, "unit_buyout": 100, "auction_ref": "nb"},
        {"item_id": CHEAP, "quantity": 20, "unit_buyout": 10, "auction_ref": "c1"},
        {"item_id": NEW, "quantity": 1, "unit_buyout": 9000, "auction_ref": "n1"},       # seen today only
        {"item_id": ODD, "quantity": 1, "unit_buyout": 8000, "auction_ref": "d1"}]}).encode(),  # here: 160x elsewhere
        parser="json", market_id=M, scope="all")
    pid = repo.profession_id("Engineering")
    repo.upsert_recipe(recipe_id=3, name="Gadget", profession_id=pid, reagents=[(CHEAP, 1)], outputs=[(NEW, 1, 1)],
                       source="test", verification="confirmed")
    repo.upsert_recipe(recipe_id=4, name="Oddity", profession_id=pid, reagents=[(CHEAP, 1)], outputs=[(ODD, 1, 1)],
                       source="test", verification="confirmed")
    svc.refresh_rollups(NOW - 10 * DAY_MS)
    from goldintel.market.analysis import invalidate
    invalidate()
    r = svc.crafting(M, budget=100_000, sell_days=3)
    rows = {x["name"]: x for x in r["all"]}
    assert [c["code"] for c in rows["Gadget"]["checks"] if c["level"] == "block"] == ["no_price_history"]
    assert [c["code"] for c in rows["Oddity"]["checks"] if c["level"] == "block"] == ["far_above_other_houses"]
    assert "160x" in next(c["detail"] for c in rows["Oddity"]["checks"] if c["code"] == "far_above_other_houses")
    assert any(c["code"] == "extreme_return" for c in rows["Gadget"]["checks"])
    assert not [c for c in rows["Bolts"]["checks"] if c["level"] == "block"]        # 7 days of its own history
    p = r["budget_plan"]
    planned = {c["name"] for c in p["crafts"]}
    assert "Gadget" not in planned and "Oddity" not in planned and "Bolts" in planned
    held = {x["recipe"] for x in p["skipped"] if x.get("check")}
    assert held == {"Gadget", "Oddity"}
    p2 = svc.crafting(M, budget=100_000, sell_days=3, include_unverified=True)["budget_plan"]
    assert {"Gadget", "Oddity"} <= {c["name"] for c in p2["crafts"]}


def test_demand_signal_and_swapping_a_craft():
    svc = build()
    p = svc.crafting(M, budget=100_000, sell_days=3)["budget_plan"]
    c = {x["name"]: x for x in p["crafts"]}
    assert c["Bolts"]["demand_level"] in ("unknown", "none seen") and c["Bolts"]["days_to_sell"] is None
    assert "demand_per_day" in c["Ring"]
    # take Ring out: it's listed as removed and offered as an alternative to swap back in
    p2 = svc.crafting(M, budget=100_000, sell_days=3, exclude={2})["budget_plan"]
    assert "Ring" not in {x["name"] for x in p2["crafts"]} and p2["removed"] == [{"recipe_id": 2, "name": "Ring"}]
    # a tiny budget only fits the best craft; preferring the other one swaps it in first
    small = svc.crafting(M, budget=1100, sell_days=3, max_share=1.0)["budget_plan"]
    first = small["crafts"][0]["name"]
    other = 2 if first == "Bolts" else 1
    assert other in {a["recipe_id"] for a in small["alternatives"]} or len(small["crafts"]) == 2
    swapped = svc.crafting(M, budget=1100, sell_days=3, max_share=1.0, prefer={other})["budget_plan"]
    assert swapped["crafts"] and any(x["recipe_id"] == other and x["chosen"] for x in swapped["crafts"])


def test_demand_helper():
    from goldintel.crafting.budget import _demand
    d = _demand({"liquidity_units_per_day": 8}, 20)
    assert (d["demand_per_day"], d["demand_level"], d["days_to_sell"]) == (8, "medium", 10.0)
    assert _demand({"liquidity_units_per_day": None}, 5)["demand_level"] == "unknown"


def test_plan_only_crafts_recipes_a_character_at_this_house_knows():
    """TAB-APPC-004: an Alliance alt alone knows the Ring: the Horde house's plan doesn't make it (it was 82%
    of a plan nobody here could craft) and the row says it isn't known."""
    svc = build()
    horde = svc.repo.upsert_character("Gearhead", "us", faction="horde")
    ally = svc.repo.upsert_character("Allyalt", "us", faction="alliance")
    svc.repo.set_known_recipes(horde, {1}, NOW)               # Bolts
    svc.repo.set_known_recipes(ally, {2}, NOW)                # Ring
    svc.repo.commit()
    r = svc.crafting(M, budget=100_000, sell_days=3, max_share=1.0)
    rows = {x["name"]: x for x in r["all"]}
    assert rows["Bolts"]["known"] and not rows["Ring"]["known"]
    p = r["budget_plan"]
    assert {c["name"] for c in p["crafts"]} == {"Bolts"}
    assert GEM not in {s["item_id"] for s in p["shopping"]}
    # the alt's own pick still plans it (character_id: their recipes, at the house you asked about)
    p = svc.crafting(M, character_id=ally, budget=100_000, sell_days=3, max_share=1.0)["budget_plan"]
    assert {c["name"] for c in p["crafts"]} == {"Ring"}


def test_shopping_list_uses_what_characters_at_this_house_hold():
    """TAB-APPC-021: the Shopping List's Buy subtracts the bags and bank of characters who can trade at
    this house (like the Planner and the budget plan); another faction's bags don't count; use_held=False
    (the game's own list, which subtracts its live bags) doesn't subtract."""
    svc = build()
    horde = svc.repo.upsert_character("Gearhead", "us", faction="horde")
    ally = svc.repo.upsert_character("Allyalt", "us", faction="alliance")
    svc.repo.conn.execute("INSERT INTO inventory_snapshot VALUES (?,?,?,?,?)", (horde, "bags", BAR, 3, NOW))
    svc.repo.conn.execute("INSERT INTO inventory_snapshot VALUES (?,?,?,?,?)", (horde, "bank", GEM, 5, NOW))
    svc.repo.conn.execute("INSERT INTO inventory_snapshot VALUES (?,?,?,?,?)", (ally, "bags", BAR, 50, NOW))
    svc.repo.commit()
    wants = [(1, 4), (2, 2)]                                 # 4 Bolts = 8 bars; 2 Rings = 2 gems
    off = {x["item"]: x for x in svc.shopping_list(M, wants, craft_intermediates=False, use_held=False)["buy"]}
    assert off[BAR]["qty"] == 8 and off[GEM]["qty"] == 2 and "held_used" not in off[BAR]
    d = svc.shopping_list(M, wants, craft_intermediates=False)
    on = {x["item"]: x for x in d["buy"]}
    assert on[BAR]["qty"] == 5 and on[BAR]["held_used"] == 3 and on[BAR]["held_by"] == {"Gearhead": 3}
    assert on[BAR]["total"] < off[BAR]["total"]              # fewer bought: the cheaper listings
    assert on[GEM]["qty"] == 0 and on[GEM]["source"] == "held" and on[GEM]["total"] == 0
    assert d["held_used"] == 5 and d["total_cost"] < svc.shopping_list(M, wants, craft_intermediates=False,
                                                                       use_held=False)["total_cost"]
    # the alt's pick: only their bags (none of these at a Horde house's list, but the pick is theirs)
    mine = {x["item"]: x for x in svc.shopping_list(M, wants, character_id=ally, craft_intermediates=False)["buy"]}
    assert mine[BAR]["qty"] == 0 and mine[BAR]["held_used"] == 8

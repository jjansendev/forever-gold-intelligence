"""Cooldown crafts ranking (crafting/cooldowns.py, GET /api/crafting/cooldowns). SYNTHETIC recipes and prices.

For every recipe of the recipe database with a cooldown of 1 h or more: inputs at the cheaper of buying and
making (make-or-buy), the output at the LOWER of the price now and the 30-day median after the AH cut,
profit per craft and per 24 h at one craft per cooldown, the output's sales a day with its range, who
knows the recipe at this house (else "needs recipe" with the catalogue's source), trust fields.
Covered: an unpriced reagent and an unpriced output (incomplete, profit None, the inputs named), an unknown
recipe owner, a recipe known only on the other faction, a short cooldown left out, stale prices, an
output that never sells."""
import json

import pytest

from goldintel.db.repository import SQLiteRepository
from goldintel.ingest.service import IngestService
from goldintel.market.demand import add_rows
from goldintel.market.history import epoch_day
from goldintel.market.lifecycle import FIELDS
from goldintel.markets import canonical_market as cm
from goldintel.services import Services

NOW = 1_795_000_000_000
H = 3_600_000
TODAY = epoch_day(NOW)
HERE = cm("us", "pvp", "horde")
M = HERE.market_id
ORE, BAR, DUST, GEM, CLOTH, MOON, GOLD, RUNE, PATTERN, QUIET, GHOST = range(9_700_001, 9_700_012)
R_SMELT, R_TRANS, R_MOON, R_HOUR, R_QUICK, R_QUIET, R_GHOST, R_SPELL = range(9_710_001, 9_710_009)


def _day(repo, key, day, value, units=200):
    repo.save_price_daily({"market_id": M, "item_key": str(key), "day": day, "min_unit": value, "p10_unit": value,
                           "median_unit": value, "mean_unit": value, "max_unit": value, "market_value": value,
                           "units_listed": units, "listings": 8, "snapshots": 4, "outliers_removed": 0,
                           "sources": "blizzard_api", "confidence": 0.8, "computed_at": NOW})


def _demand(repo, key, day, sold):
    row = dict.fromkeys(FIELDS, 0)
    row.update(sales_est=float(sold), sales_lo=0, sales_hi=sold, partial=0, early=sold, events=max(1, sold),
               span_ms=24 * H, pairs=24, rough_pairs=0, max_gap_ms=H, sold_value=sold * 100)
    add_rows(repo, M, day, "own", {str(key): [row[f] for f in FIELDS]}, replace=True)


def _catalog(repo, rid, name, prof, reagents, makes, cooldown_ms, learn="trainer", teach_item=None, teach_skill=None):
    repo.conn.execute(
        "INSERT INTO recipe_catalog (recipe_id, name, profession, skill_line, reagents, makes_item, makes_qty, learn, "
        "teach_item, teach_skill, yellow, green, grey, cooldown_ms) VALUES (?,?,?,0,?,?,?,?,?,?,1,1,1,?)",
        (rid, name, prof, json.dumps(reagents), makes, 1.0 if makes else None, learn, teach_item, teach_skill, cooldown_ms))


def _build(*, snapshot_at=NOW - H, with_chars=True):
    repo = SQLiteRepository()
    repo.upsert_market(HERE)
    # live prices: {item: (price now, 30-day median, sold a day)}; CLOTH, MOON and GHOST have no price at all
    live = {ORE: (100, 100, 500), BAR: (500, 500, 100), DUST: (50, 50, 300), GEM: (2000, 1500, 40),
            GOLD: (300, 400, 200), RUNE: (900, 900, 60), PATTERN: (5000, 5000, 1), QUIET: (4000, 4000, 0)}
    auctions = []
    for i, (item, (price, med, sold)) in enumerate(live.items()):
        for d in range(1, 11):
            _day(repo, item, TODAY - d, med)
            _demand(repo, item, TODAY - d, sold)
        for j in range(5):
            auctions.append({"id": i * 10 + j + 1, "item": {"id": item}, "quantity": 20, "unit_price": price + j,
                             "time_left": "VERY_LONG"})
        repo.upsert_item(item, source="test", updated_at=NOW, name=f"Item {item - 9_700_000}")
    IngestService(repo, clock=lambda: NOW).import_bytes(
        "blizzard_api", json.dumps({"auctions": auctions}).encode(), market_id=M, observed_at=snapshot_at,
        scope="commodities")
    D = 24 * H
    _catalog(repo, R_SMELT, "Smelt Bar", "Mining", [[ORE, 2]], BAR, None)                       # no cooldown
    _catalog(repo, R_TRANS, "Transmute: Test Gem", "Alchemy", [[BAR, 1], [DUST, 2]], GEM, D, "item", PATTERN, 275)
    _catalog(repo, R_MOON, "Test Mooncloth", "Tailoring", [[CLOTH, 2]], MOON, 4 * D, "item", 9_700_099, 250)
    _catalog(repo, R_HOUR, "Transmute: Ore to Gold", "Alchemy", [[ORE, 1]], GOLD, H)
    _catalog(repo, R_QUICK, "Quick Craft", "Alchemy", [[ORE, 1]], GOLD, H // 2)                 # 30 min: left out
    _catalog(repo, R_QUIET, "Slow Seller", "Alchemy", [[ORE, 1]], QUIET, D)                     # output never sells
    _catalog(repo, R_GHOST, "Unpriced Output", "Alchemy", [[ORE, 1]], GHOST, D)
    _catalog(repo, R_SPELL, "Cooldown Without An Item", "Enchanting", [[ORE, 1]], None, D)      # makes no item
    if with_chars:
        horde = repo.upsert_character("Crafter", "us", faction="horde")
        ally = repo.upsert_character("Otherside", "us", faction="alliance")
        # the addon captured Smelt Bar from Crafter's profession window (the `recipe` table)
        repo.upsert_recipe(recipe_id=R_SMELT, name="Smelt Bar", profession_id=186, reagents=[(ORE, 2)],
                           outputs=[(BAR, 1, 1)], source="addon", verification="confirmed")
        repo.set_known_recipes(horde, [R_SMELT, R_HOUR], NOW)
        repo.set_known_recipes(ally, [R_TRANS], NOW)             # known, but not by anyone who can trade here
    repo.commit()
    return repo


@pytest.fixture()
def rows():
    from goldintel.market import analysis as AN
    AN.invalidate()
    out = Services(_build(), clock=lambda: NOW).cooldown_crafts(M)
    return out, {r["recipe_id"]: r for r in out["rows"]}


def test_only_cooldowns_of_an_hour_or_more_that_make_an_item(rows):
    out, by = rows
    assert set(by) == {R_TRANS, R_MOON, R_HOUR, R_QUIET, R_GHOST}                # not Quick Craft, not Smelt Bar
    assert [s["recipe_id"] for s in out["skipped"]] == [R_SPELL] and "makes no item" in out["skipped"][0]["why"]
    assert out["estimate"] is True and out["cut_rate"] == 0.05 and out["min_cooldown_h"] == 1
    assert any("one craft per cooldown" in n for n in out["notes"]) and any("never a guarantee" in n for n in out["notes"])
    assert out["counts"] == {"recipes": 5, "complete": 3, "incomplete": 2, "known": 1, "needs_recipe": 4, "profitable": 3}


def test_profit_per_craft_and_per_24h_with_make_or_buy_and_the_lower_output_value(rows):
    _, by = rows
    t = by[R_TRANS]
    # inputs: the Bar is 500c on the AH but 2 Ore (200c) to make with a recipe Crafter knows: made, not bought
    bar = next(x for x in t["reagents"] if x["item_id"] == BAR)
    assert bar["unit_cost"] == 200 and bar["method"] == "crafted_cost" and "Smelt Bar" in bar["source"]
    assert t["material_cost"] == 200 + 2 * 50
    # output: 2000c now, 1500c 30-day median: valued at the lower, then the 5% cut
    assert t["output"]["unit_value"] == 1500 and t["output"]["price_now"] == 2000 and t["output"]["median_30d"] == 1500
    assert t["output"]["valued_at"] == "historical_median_30d"
    assert t["net_revenue"] == 1425 and t["profit"] == 1425 - 300
    assert t["cooldown_h"] == 24 and t["crafts_per_24h"] == 1 and t["profit_per_24h"] == t["profit"]
    assert t["sold_lo80"] < t["sold_per_day"] < t["sold_hi80"] and t["demand_trust"]
    # one hour of cooldown: 24 crafts in 24 h, at the price now (300c, under its 400c median)
    h = by[R_HOUR]
    assert h["output"]["unit_value"] == 300 and h["profit"] == 285 - 100
    assert h["crafts_per_24h"] == 24 and h["profit_per_24h"] == 24 * 185
    assert t["estimate"] and h["estimate"] and t["complete"] and t["missing"] == []


def test_ranked_by_profit_per_24h_then_incomplete_rows(rows):
    out, _ = rows
    done = [r for r in out["rows"] if r["complete"]]
    assert [r["recipe_id"] for r in out["rows"][:len(done)]] == [r["recipe_id"] for r in done]
    assert [r["profit_per_24h"] for r in done] == sorted((r["profit_per_24h"] for r in done), reverse=True)
    assert done[0]["recipe_id"] == R_HOUR                    # 185c x 24 crafts a day (4,440c) beats 3,700c once a day
    assert all(not r["complete"] for r in out["rows"][len(done):])


def test_unpriced_reagent_or_output_leaves_the_row_incomplete_with_the_inputs_named(rows):
    _, by = rows
    m = by[R_MOON]
    assert m["complete"] is False and m["profit"] is None and m["profit_per_24h"] is None and m["roi"] is None
    assert m["material_cost"] is None and m["net_revenue"] is None            # never 0
    assert {(x["item_id"], x["role"]) for x in m["missing"]} == {(CLOTH, "reagent"), (MOON, "output")}
    assert "no price for" in m["missing_text"] and "(reagent)" in m["missing_text"]
    assert m["conf"] == 0.0 and "no_price" in m["flags"] and "estimate" in m["flags"]
    assert m["cooldown_h"] == 96 and m["crafts_per_24h"] == 0.25
    g = by[R_GHOST]                                          # reagent priced, output not
    assert g["complete"] is False and g["profit"] is None and g["material_cost"] == 100
    assert [(x["item_id"], x["role"]) for x in g["missing"]] == [(GHOST, "output")]


def test_who_knows_it_else_needs_recipe_with_the_catalogue_source(rows):
    _, by = rows
    h = by[R_HOUR]
    assert h["known"] and h["known_by"] == ["Crafter"] and not h["needs_recipe"]
    t = by[R_TRANS]                                          # known only by an Alliance character: not usable here
    assert t["needs_recipe"] and not t["known"] and t["known_by"] == []
    assert t["learn"]["learn"] == "item" and t["learn"]["teach_item"] == PATTERN and t["learn"]["teach_skill"] == 275
    assert t["learn"]["text"] == f"taught by Item {PATTERN - 9_700_000} (skill 275)"
    assert t["learn"]["teach_item_price"] == 5000            # what the recipe item costs now (the buy quote)
    m = by[R_MOON]                                           # taught by an item with no name and no price here
    assert m["needs_recipe"] and m["learn"]["teach_item_name"] is None and m["learn"]["teach_item_price"] is None
    assert "item 9700099" in m["learn"]["text"] and "no price" in m["learn"]["teach_item_price_basis"]
    assert by[R_QUIET]["learn"]["text"] == "taught by a profession trainer"


def test_trust_fields_and_the_no_sales_caveat(rows):
    _, by = rows
    for r in by.values():
        assert {"conf", "age", "basis", "flags", "quote"} <= set(r) and "estimate" in r["flags"]
    t = by[R_TRANS]
    assert 0 < t["conf"] <= 1 and t["age"] == 3600 and t["basis"] == "live" and t["data_as_of"] == NOW - H
    q = by[R_QUIET]                                          # 4000c with no sale ever seen: priced, with the caveat
    assert q["complete"] and q["profit"] > 0 and any("no sale" in c for c in q["caveats"])
    assert by[R_HOUR]["caveats"] == []                       # 24 a day against ~200 sold a day


def test_without_characters_every_recipe_needs_learning_and_inputs_are_bought():
    from goldintel.market import analysis as AN
    AN.invalidate()
    repo = _build(with_chars=False)
    out = Services(repo, clock=lambda: NOW).cooldown_crafts(M)
    by = {r["recipe_id"]: r for r in out["rows"]}
    assert all(r["needs_recipe"] and r["known_by"] == [] for r in by.values())
    bar = next(x for x in by[R_TRANS]["reagents"] if x["item_id"] == BAR)
    assert bar["unit_cost"] == 500 and bar["method"] == "current_market"     # nobody can make it: bought


def test_stale_prices_are_flagged_and_lower_the_confidence():
    from goldintel.market import analysis as AN
    AN.invalidate()
    fresh = {r["recipe_id"]: r for r in Services(_build(), clock=lambda: NOW).cooldown_crafts(M)["rows"]}
    AN.invalidate()
    old = {r["recipe_id"]: r for r in Services(_build(snapshot_at=NOW - 30 * H), clock=lambda: NOW).cooldown_crafts(M)["rows"]}
    t = old[R_TRANS]
    assert "stale" in t["flags"] and t["age"] >= 30 * 3600 and t["conf"] < fresh[R_TRANS]["conf"]
    assert t["complete"] and t["output"]["unit_value"] == 1500 and t["output"]["price_now"] is None


def test_empty_database_gives_an_empty_ranking():
    repo = SQLiteRepository()
    repo.upsert_market(HERE)
    out = Services(repo, clock=lambda: NOW).cooldown_crafts(M)
    assert out["rows"] == [] and out["counts"]["recipes"] == 0 and out["estimate"] is True

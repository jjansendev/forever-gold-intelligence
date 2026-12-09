"""Whole-catalogue craft scan (crafting/catalog_scan.py, GET /api/crafting/catalog). SYNTHETIC recipes and prices.

Every recipe of the recipe database is priced by the Crafting page's own ranking; the profitable ones are
split into "you can craft" and "needs recipe" (with the catalogue's learn source) and guarded:
(a) the low end of the output's sales estimate must be above 0.2 a day, (b) gear outputs carry "sales
estimate may include relisted auctions", (c) fewer than 3 current listings = "thin market", (d) a return
above flipping/engine.SUSPECT_ROI is flagged, not hidden. Covered too: missing prices, zero-volume outputs,
an extreme lone listing (never an opportunity), stale data, paging."""
import json

import pytest

from goldintel.crafting import catalog_scan as cs
from goldintel.db.repository import SQLiteRepository
from goldintel.flipping.engine import SUSPECT_ROI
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
MAT, POTION, ELIXIR, SWORD, RARE, DEAD, FAT, LOSS, NOPRICE, LONE, PLAN = range(9_800_001, 9_800_012)
(R_POTION, R_ELIXIR, R_SWORD, R_RARE, R_DEAD, R_FAT, R_LOSS, R_NOPRICE, R_LONE) = range(9_810_001, 9_810_010)


def _day(repo, key, day, value, units=100):
    repo.save_price_daily({"market_id": M, "item_key": str(key), "day": day, "min_unit": value, "p10_unit": value,
                           "median_unit": value, "mean_unit": value, "max_unit": value, "market_value": value,
                           "units_listed": units, "listings": 8, "snapshots": 4, "outliers_removed": 0,
                           "sources": "blizzard_api", "confidence": 0.8, "computed_at": NOW})


def _demand(repo, key, day, sold):
    row = dict.fromkeys(FIELDS, 0)
    row.update(sales_est=float(sold), sales_lo=0, sales_hi=sold, partial=0, early=sold, events=max(1, sold),
               span_ms=24 * H, pairs=24, rough_pairs=0, max_gap_ms=H, sold_value=sold * 100)
    add_rows(repo, M, day, "own", {str(key): [row[f] for f in FIELDS]}, replace=True)


def _catalog(repo, rid, name, prof, makes, learn="trainer", teach_item=None, cooldown=None):
    repo.conn.execute(
        "INSERT INTO recipe_catalog (recipe_id, name, profession, skill_line, reagents, makes_item, makes_qty, learn, "
        "teach_item, teach_skill, yellow, green, grey, cooldown_ms) VALUES (?,?,?,0,?,?,1.0,?,?,?,1,1,1,?)",
        (rid, name, prof, json.dumps([[MAT, 2]]), makes, learn, teach_item, 200 if teach_item else None, cooldown))


# item: (price now, 30-day median, sold a day, listings now, item class)   class 2 = weapon, 7 = trade goods
ITEMS = {MAT: (100, 100, 500, 6, 7),
         POTION: (400, 400, 50, 6, 0),          # clean: +180c on 200c of materials
         ELIXIR: (500, 500, 30, 6, 0),          # clean, needs a recipe taught by PLAN
         SWORD: (600, 600, 5, 6, 2),            # gear
         RARE: (700, 700, 4, 2, 0),             # two listings: thin market
         DEAD: (900, 900, 0, 6, 0),             # priced, never sold
         FAT: (5000, 5000, 20, 6, 0),           # 2,275% return: too good to be true
         LOSS: (150, 150, 50, 6, 0),            # sells for less than its materials
         LONE: (90_000, 300, 20, 1, 0),         # one listing at 300x the median
         PLAN: (2500, 2500, 1, 6, 9)}


def _build(snapshot_at=NOW - H):
    repo = SQLiteRepository()
    repo.upsert_market(HERE)
    auctions = []
    for i, (item, (price, med, sold, listings, cls)) in enumerate(ITEMS.items()):
        for d in range(1, 11):
            _day(repo, item, TODAY - d, med)
            _demand(repo, item, TODAY - d, sold)
        for j in range(listings):
            auctions.append({"id": i * 10 + j + 1, "item": {"id": item}, "quantity": 10, "unit_price": price + j,
                             "time_left": "VERY_LONG"})
        repo.upsert_item(item, source="test", updated_at=NOW, name=f"Thing {item - 9_800_000}")
        repo.conn.execute("UPDATE item SET class_id=? WHERE item_id=?", (cls, item))
    IngestService(repo, clock=lambda: NOW).import_bytes(
        "blizzard_api", json.dumps({"auctions": auctions}).encode(), market_id=M, observed_at=snapshot_at,
        scope="commodities")
    _catalog(repo, R_POTION, "Clean Potion", "Alchemy", POTION)
    _catalog(repo, R_ELIXIR, "Clean Elixir", "Alchemy", ELIXIR, "item", PLAN)
    _catalog(repo, R_SWORD, "Gear Sword", "Blacksmithing", SWORD)
    _catalog(repo, R_RARE, "Thin Draught", "Alchemy", RARE)
    _catalog(repo, R_DEAD, "Unsold Tonic", "Alchemy", DEAD)
    _catalog(repo, R_FAT, "Suspicious Brew", "Alchemy", FAT, cooldown=24 * H)
    _catalog(repo, R_LOSS, "Losing Brew", "Alchemy", LOSS)
    _catalog(repo, R_NOPRICE, "Unpriced Brew", "Alchemy", NOPRICE)
    _catalog(repo, R_LONE, "Lone Listing Brew", "Alchemy", LONE)
    me = repo.upsert_character("Brewer", "us", faction="horde")
    repo.upsert_recipe(recipe_id=R_POTION, name="Clean Potion", profession_id=171, reagents=[(MAT, 2)],
                       outputs=[(POTION, 1, 1)], source="addon", verification="confirmed")
    repo.set_known_recipes(me, [R_POTION], NOW)
    repo.commit()
    return repo


@pytest.fixture()
def svc():
    from goldintel.market import analysis as AN
    AN.invalidate()
    return Services(_build(), clock=lambda: NOW)


def _rows(out):
    return {r["recipe_id"]: r for part in ("can_craft", "needs_recipe") for r in out[part]["rows"]}


def test_split_into_can_craft_and_needs_recipe_with_the_learn_source(svc):
    out = svc.catalog_scan(M)
    assert [r["recipe_id"] for r in out["can_craft"]["rows"]] == [R_POTION]
    p = out["can_craft"]["rows"][0]
    assert p["known"] and p["known_by"] == ["Brewer"] and p["learn"] is None and not p["needs_recipe"]
    assert p["material_cost"] == 200 and p["output_unit_value"] == 400 and 0 < p["profit"] <= 180
    need = {r["recipe_id"]: r for r in out["needs_recipe"]["rows"]}
    assert set(need) == {R_ELIXIR, R_SWORD, R_RARE, R_FAT, R_LONE}
    e = need[R_ELIXIR]
    assert e["needs_recipe"] and e["known_by"] == [] and e["learn"]["learn"] == "item" and e["learn"]["teach_item"] == PLAN
    assert e["learn"]["teach_item_name"] == f"Thing {PLAN - 9_800_000}" and e["learn"]["teach_item_price"] == 2500
    assert need[R_SWORD]["learn"]["text"] == "taught by a profession trainer"
    assert out["estimate"] and out["recipes_evaluated"] == 9 and out["cut_rate"] == 0.05


def test_guard_a_no_sales_evidence_is_counted_not_listed(svc):
    out = svc.catalog_scan(M)
    assert R_DEAD not in _rows(out)                           # 900c on paper, nothing ever sold
    # the Crafting page's profit already expects nothing to sell (sell-through), so it lands in "unprofitable";
    # guard (a) catches what is left (see test_pure_split_keeps_unknown_sales_and_unknown_class_honest)
    f = out["filtered"]
    assert f["missing_prices"] == 1 and f["unprofitable"] + f["no_sales_evidence"] == 2
    assert out["rules"]["min_sold_lo"] == cs.MIN_SOLD_LO and "above 0.2 a day" in out["basis"]


def test_guard_b_gear_and_guard_c_thin_market_caveats(svc):
    rows = _rows(svc.catalog_scan(M))
    assert rows[R_SWORD]["gear"] is True and cs.CAVEAT_GEAR in rows[R_SWORD]["caveats"]
    assert rows[R_POTION]["gear"] is False and rows[R_POTION]["caveats"] == []
    r = rows[R_RARE]
    assert r["thin_market"] and r["listings_now"] == 2 and any(c.startswith(cs.CAVEAT_THIN) for c in r["caveats"])
    assert "thin" in r["flags"] and not rows[R_POTION]["thin_market"] and rows[R_POTION]["listings_now"] == 6


def test_guard_d_suspect_margin_is_flagged_not_hidden_and_ranked_last(svc):
    out = svc.catalog_scan(M)
    rows = _rows(out)
    f = rows[R_FAT]
    assert f["roi"] > SUSPECT_ROI and f["suspect_margin"] and "suspect_margin" in f["flags"]
    assert any("too-good-to-be-true" in c for c in f["caveats"]) and out["rules"]["suspect_roi"] == SUSPECT_ROI
    assert any("cooldown" in c for c in f["caveats"]) and f["cooldown_ms"] == 24 * H
    order = [r["recipe_id"] for r in out["needs_recipe"]["rows"]]
    assert order.index(R_FAT) > order.index(R_ELIXIR) and order.index(R_RARE) > order.index(R_ELIXIR)
    assert out["needs_recipe"]["suspect_margin"] >= 1 and out["needs_recipe"]["thin_market"] >= 1


def test_extreme_lone_listing_does_not_create_an_opportunity_at_its_price(svc):
    """One listing at 300x the median: the output is valued at the 300c median (the trust model's outlier
    guard), never at 90,000c, and the row says thin market."""
    r = _rows(svc.catalog_scan(M))[R_LONE]
    assert r["output_unit_value"] == 300 and r["profit"] < 300 and r["roi"] < SUSPECT_ROI
    assert r["thin_market"] and r["listings_now"] == 1 and "lone_high" in r["flags"]


def test_rows_carry_trust_fields_and_demand_range(svc):
    for r in _rows(svc.catalog_scan(M)).values():
        assert {"conf", "age", "basis", "flags", "quote"} <= set(r) and "estimate" in r["flags"] and r["estimate"]
        assert 0 <= r["conf"] <= 1 and r["age"] == 3600
        assert r["sold_lo80"] > cs.MIN_SOLD_LO and r["sold_lo80"] <= r["sold_per_day"] <= r["sold_hi80"]


def test_paging_and_profession_filter(svc):
    full = svc.catalog_scan(M, limit=50)
    ids = [r["recipe_id"] for r in full["needs_recipe"]["rows"]]
    a = svc.catalog_scan(M, limit=2, offset=0)
    b = svc.catalog_scan(M, limit=2, offset=2)
    assert [r["recipe_id"] for r in a["needs_recipe"]["rows"]] == ids[:2]
    assert [r["recipe_id"] for r in b["needs_recipe"]["rows"]] == ids[2:4]
    assert a["needs_recipe"]["total"] == len(ids) == 5 and b["can_craft"]["rows"] == [] and b["can_craft"]["total"] == 1
    assert (a["limit"], a["offset"], b["offset"]) == (2, 0, 2)
    bs = svc.catalog_scan(M, profession="Blacksmithing")
    assert [r["recipe_id"] for r in bs["needs_recipe"]["rows"]] == [R_SWORD] and bs["can_craft"]["total"] == 0
    assert full["professions"] == ["Alchemy", "Blacksmithing"]


def test_stale_data_is_flagged_on_the_rows():
    from goldintel.market import analysis as AN
    AN.invalidate()
    out = Services(_build(snapshot_at=NOW - 30 * H), clock=lambda: NOW).catalog_scan(M)
    rows = _rows(out)
    assert rows, "medians still price the recipes"
    for r in rows.values():                                  # nothing is listed "now": thin, stale, and it says so
        assert "stale" in r["flags"] and r["listings_now"] is None and r["thin_market"]
        assert any("not listed now" in c for c in r["caveats"])


def test_pure_split_keeps_unknown_sales_and_unknown_class_honest():
    row = {"recipe_id": 1, "name": "X", "profession": "Alchemy", "complete": True, "profit": 100, "roi": 0.5,
           "material_cost": 200, "net_revenue": 300, "outputs": [{"item_id": 5, "expected_qty": 1, "unit_value": 316}],
           "reagents": [], "demand_lo80": None, "flags": []}
    kw = dict(known_of=lambda r: False, owners_of=lambda r: [], learn_of=lambda r: {"text": "?"},
              listed_of=lambda i: {"listings": 5, "units": 9}, info_of=lambda i: None, names={}, suspect_roi=3.0)
    out = cs.split([row], **kw)
    assert out["needs_recipe"]["total"] == 0 and out["filtered"]["no_sales_evidence"] == 1     # unknown is not evidence
    out = cs.split([{**row, "demand_lo80": 0.2}], **kw)
    assert out["filtered"]["no_sales_evidence"] == 1                                           # at the threshold: not above
    out = cs.split([{**row, "demand_lo80": 0.3}], **kw)
    r = out["needs_recipe"]["rows"][0]
    assert r["gear"] is None and any("item class unknown" in c for c in r["caveats"])           # never guessed
    assert cs.is_gear({"class_id": 4}) is True and cs.is_gear({"class_id": 7}) is False and cs.is_gear({}) is None

"""Profession Planner: what to do with what you make (keep / vendor / AH / disenchant / best), the
disenchant credit math and eligibility, and the route using net cost. SYNTHETIC ids and prices
(the disenchant materials use the Classic table's real ids so the built-in table applies)."""
import json
from types import SimpleNamespace

import pytest

from goldintel.crafting.levelguide import Candidate, route
from goldintel.crafting.leveling import SkillBands
from goldintel.crafting.madecredit import de_eligibility, de_value, item_facts, pick
from goldintel.db.repository import SQLiteRepository
from goldintel.ingest.service import IngestService
from goldintel.market.disenchant import ClassicDisenchantTable
from goldintel.market.history import DAY_MS
from goldintel.markets import canonical_market
from goldintel.services import FEES, Services
from goldintel.sources.hub import import_recipe_catalog

NOW = 1_795_000_000_000
M = "forever.us.pvp.horde"
DUST, LESSER_ESS = 10940, 10938                        # Classic table: armour 5-15 -> dust 1.125, essence 0.3
CLOTH, SHIRT, BOLT = 9_500_001, 9_500_002, 9_500_003
T = ClassicDisenchantTable()


def P(v, method="current_market", at=NOW):
    return SimpleNamespace(value=v, method=method, observed_at=at)


# ── eligibility ──────────────────────────────────────────────────────────────
@pytest.mark.parametrize("facts,ok,why", [
    ({"class_id": 4, "quality": 2, "item_level": 15}, True, "disenchantable"),
    ({"class_id": 2, "quality": 3, "item_level": 30}, True, "disenchantable"),
    ({"class_id": 7, "quality": 2, "item_level": 15}, False, "not a weapon or armour"),
    ({"class_id": 4, "quality": 1, "item_level": 15}, False, "below uncommon"),
    ({"class_id": None, "quality": None, "item_level": 15}, False, "unknown"),
    ({"class_id": 4, "quality": 2, "item_level": None}, False, "item level unknown"),
    ({"class_id": 4, "quality": 2, "item_level": 2}, False, "no disenchant band"),
])
def test_de_eligibility_follows_the_table(facts, ok, why):
    got, reason = de_eligibility(facts, T)
    assert got is ok and why in reason


def test_item_facts_prefer_forever_client_data():
    assert item_facts({"class_id": 4, "quality": 3, "item_level": 9}, {"class_id": None, "quality": 2, "item_level": 15}) \
        == {"class_id": 4, "subclass_id": None, "quality": 2, "item_level": 15}


# ── credit math ──────────────────────────────────────────────────────────────
def test_de_credit_math_after_cut_and_kept():
    facts = {"class_id": 4, "quality": 2, "item_level": 15}
    prices = {DUST: P(100), LESSER_ESS: P(400, "historical_median_30d", NOW - DAY_MS)}
    d = de_value(facts, 2, T, prices.get, cut=0.05)
    market = 1.125 * 100 + 0.3 * 400                            # 232.5 per disenchant
    assert d["eligible"] and d["market_each"] == round(market)
    assert d["each"] == round(market * 0.95) and d["value"] == round(market * 0.95 * 2)
    rows = {m["item_id"]: m for m in d["materials"]}
    assert rows[DUST]["expected"] == 2.25 and rows[DUST]["basis"] == "AH market value now"
    assert rows[LESSER_ESS]["basis"] == "30-day median" and rows[LESSER_ESS]["observed_at"] == NOW - DAY_MS
    assert "after the 5% AH cut" in d["basis"] and d["priced_share"] == 1.0
    kept = de_value(facts, 2, T, prices.get, cut=0.05, keep_mats=True)
    assert kept["each"] == round(market) and "kept for your own Enchanting" in kept["basis"]


def test_enchanting_skill_flag():
    facts = {"class_id": 2, "quality": 2, "item_level": 22}      # skill 25
    prices = {m: P(100) for m, _ in T.materials(facts)}
    no = de_value(facts, 1, T, prices.get, cut=0.05, enchanting_skill=None)
    assert no["skill"] == 25 and no["skill_ok"] is False and no["needs"] == "needs Enchanting 25"
    assert no["value"] is not None                                # still valued, just flagged
    low = de_value(facts, 1, T, prices.get, cut=0.05, enchanting_skill=10)
    assert low["needs"] == "needs Enchanting 25 (you have 10)"
    ok = de_value(facts, 1, T, prices.get, cut=0.05, enchanting_skill=40)
    assert ok["skill_ok"] and ok["needs"] is None


def test_unknown_material_price_gives_no_credit():
    facts = {"class_id": 4, "quality": 2, "item_level": 15}
    none = de_value(facts, 1, T, lambda m: None, cut=0.05)
    assert none["eligible"] and none["value"] is None and "no disenchant credit" in none["basis"]
    assert all(m["unit"] is None and "counted as 0" in m["basis"] for m in none["materials"])
    assert pick("de", None, None, none["value"]) == (None, 0)
    half = de_value(facts, 1, T, {DUST: P(100)}.get, cut=0.0)
    assert half["value"] == round(1.125 * 100) and half["unpriced"] == [LESSER_ESS] and "counted as 0" in half["basis"]


def test_pick_modes():
    assert pick("none", 10, 20, 30) == (None, 0)
    assert pick("vendor", 10, 20, 30) == ("vendor", 10)
    assert pick("ah", 10, 20, 30) == ("ah", 20) and pick("ah", 25, 20, 30) == ("vendor", 25)
    assert pick("de", 10, 20, None) == (None, 0) and pick("de", 10, 20, 30) == ("de", 30)
    assert pick("best", 10, 40, 30) == ("ah", 40) and pick("best", None, None, None) == (None, 0)


# ── the route uses net cost ──────────────────────────────────────────────────
def test_route_prefers_the_recipe_whose_product_is_worth_more():
    plain = Candidate(1, "Bolt", SkillBands(1, 50, 60, 70), cost=100, learn="auto")
    shirt = Candidate(2, "Shirt", SkillBands(1, 50, 60, 70), cost=150, credit=90, learn="auto")
    p = route([plain, shirt], 1, 10)
    assert {l["recipe_name"] for l in p["legs"]} == {"Shirt"}
    assert p["gross_cost"] == 150 * 9 and p["credit_total"] == 90 * 9 and p["net_cost"] == 60 * 9
    assert p["materials_cost"] == p["net_cost"] and p["total_cost"] == p["net_cost"]
    leg = p["legs"][0]
    assert leg["gross_cost"] == 1350 and leg["credit_total"] == 810 and leg["expected_cost"] == 540
    assert leg["credit_per_craft"] == 90
    no_credit = route([plain, Candidate(2, "Shirt", SkillBands(1, 50, 60, 70), cost=150, learn="auto")], 1, 10)
    assert {l["recipe_name"] for l in no_credit["legs"]} == {"Bolt"} and no_credit["credit_total"] == 0


def test_credit_above_materials_counts_only_to_zero():
    p = route([Candidate(1, "Shirt", SkillBands(1, 50, 60, 70), cost=100, credit=500, learn="auto")], 1, 5)
    assert p["net_cost"] == 0 and p["credit_total"] == p["gross_cost"] == 400


# ── end to end through Services.leveling ─────────────────────────────────────
def build(mats_priced=True):
    repo = SQLiteRepository()
    repo.upsert_market(canonical_market("us", "pvp", "horde"))
    ing = IngestService(repo, clock=lambda: NOW)
    for d in range(5, -1, -1):
        obs = [{"item_id": CLOTH, "quantity": 20, "unit_buyout": 100 + k, "auction_ref": f"{d}c{k}"} for k in range(5)]
        if mats_priced:
            obs += [{"item_id": DUST, "quantity": 10, "unit_buyout": 2000 + k, "auction_ref": f"{d}d{k}"} for k in range(5)]
            obs += [{"item_id": LESSER_ESS, "quantity": 5, "unit_buyout": 3000 + k, "auction_ref": f"{d}e{k}"} for k in range(5)]
        ing.import_bytes("addon", json.dumps({"observed_at": NOW - d * DAY_MS - 3600_000, "complete": True,
                                              "observations": obs}).encode(), parser="json", market_id=M, scope="all")
    import_recipe_catalog(repo, {"format": 1, "build": "test", "items": {
        str(SHIRT): {"name": "Green Shirt", "sell": 10, "q": 2, "ilvl": 15, "cls": 4},
        str(BOLT): {"name": "Plain Bolt", "sell": 5, "q": 1, "ilvl": 5, "cls": 7},
        str(DUST): {"name": "Strange Dust"}, str(LESSER_ESS): {"name": "Lesser Magic Essence"}},
        "recipes": [
            {"id": 1, "name": "Plain Bolt", "skill": 197, "profession": "Tailoring", "reagents": [[CLOTH, 2]],
             "makes": [BOLT, 1], "orange": 1, "yellow": 50, "green": 60, "grey": 70, "learn": "auto"},
            {"id": 2, "name": "Green Shirt", "skill": 197, "profession": "Tailoring", "reagents": [[CLOTH, 30]],
             "makes": [SHIRT, 1], "orange": 1, "yellow": 50, "green": 60, "grey": 70, "learn": "auto"},
        ]})
    svc = Services(repo, clock=lambda: NOW)
    svc.refresh_rollups(NOW - 10 * DAY_MS)
    return svc


def _enchanter(svc, skill=40, name="Alt"):
    cid = svc.repo.upsert_character(name, "us")
    pid = svc.repo.profession_id("Enchanting")
    if pid is None:
        svc.repo.conn.execute("INSERT INTO profession (name, kind, max_skill) VALUES ('Enchanting','primary_crafting',300)")
        pid = svc.repo.profession_id("Enchanting")
    svc.repo.conn.execute("INSERT INTO character_profession (character_id, profession_id, skill, max_skill, observed_at) "
                          "VALUES (?,?,?,?,?)", (cid, pid, skill, 75, NOW))
    return cid


def test_planner_gives_no_disenchant_credit_without_enchanting():
    # GI-049: nobody on the account can disenchant it: the DE value is shown, not credited
    svc = build()
    de = svc.leveling(M, None, "Tailoring", 20, credit="de")
    assert {l["recipe_name"] for l in de["plan"]["legs"]} == {"Plain Bolt"}
    shirt = svc.leveling(M, None, "Tailoring", 20, credit="best", exclude={1})["plan"]["legs"][0]["made"]
    assert shirt["de"]["value"] and not shirt["de"]["credited"] and "informational" in shirt["de"]["note"]
    assert shirt["used"] != "de" and shirt["credit"] < shirt["de"]["value"]
    # an alt with too little skill doesn't count either
    _enchanter(svc, skill=0)
    shirt = svc.leveling(M, None, "Tailoring", 20, credit="best", exclude={1})["plan"]["legs"][0]["made"]
    assert shirt["de"]["skill_ok"] is False and shirt["used"] != "de"


def test_planner_disenchant_option_end_to_end():
    svc = build()
    _enchanter(svc)                                     # an alt with Enchanting 40: disenchanting counts
    keep = svc.leveling(M, None, "Tailoring", 20, credit="none")
    assert {l["recipe_name"] for l in keep["plan"]["legs"]} == {"Plain Bolt"}
    assert keep["plan"]["credit_total"] == 0
    de = svc.leveling(M, None, "Tailoring", 20, credit="de")
    p = de["plan"]
    assert {l["recipe_name"] for l in p["legs"]} == {"Green Shirt"}            # it disenchants into ~3.4g of mats
    leg = p["legs"][0]
    made = leg["made"]
    assert made["name"] == "Green Shirt" and made["used"] == "de" and made["de"]["eligible"]
    assert made["de"]["needs"] is None and made["de"]["skill"] == 1 and "Classic" in made["de"]["table"]
    cut = FEES.cut_rate.get(svc.house_type(M), 0.15)
    market = sum(m["per"] * m["unit"] for m in made["de"]["materials"])
    assert made["de"]["each"] == round(market * (1 - cut)) and made["credit"] == made["de"]["value"]
    assert {m["name"] for m in made["de"]["materials"]} == {"Strange Dust", "Lesser Magic Essence"}
    assert made["vendor"]["value"] == 10 and leg["credit_per_craft"] == made["credit"]
    assert p["gross_cost"] - p["credit_total"] == p["net_cost"] == p["materials_cost"]
    assert any("disenchanting" in a for a in de["assumptions"])
    best = svc.leveling(M, None, "Tailoring", 20, credit="best")["plan"]["legs"][0]["made"]
    assert best["used"] == "de"
    # every leg carries its made item, whatever the choice
    assert keep["plan"]["legs"][0]["made"]["used"] is None and keep["plan"]["legs"][0]["made"]["de"]["eligible"] is False


def test_planner_unpriced_de_materials_give_no_credit():
    svc = build(mats_priced=False)
    _enchanter(svc)
    d = svc.leveling(M, None, "Tailoring", 20, credit="de")
    assert {l["recipe_name"] for l in d["plan"]["legs"]} == {"Plain Bolt"}
    shirt = svc.leveling(M, None, "Tailoring", 20, credit="de", exclude={1})["plan"]["legs"][0]["made"]
    assert shirt["de"]["value"] is None and shirt["used"] is None and shirt["credit"] == 0
    assert "no disenchant credit" in shirt["de"]["basis"]


def test_enchanting_character_keeps_mats_at_market():
    svc = build()
    cid = svc.repo.upsert_character("Tester", "us")
    pid = svc.repo.profession_id("Enchanting")
    if pid is None:
        svc.repo.conn.execute("INSERT INTO profession (name, kind, max_skill) VALUES ('Enchanting','primary_crafting',300)")
        pid = svc.repo.profession_id("Enchanting")
    svc.repo.conn.execute("INSERT INTO character_profession (character_id, profession_id, skill, max_skill, observed_at) "
                          "VALUES (?,?,?,?,?)", (cid, pid, 40, 75, NOW))
    made = svc.leveling(M, cid, "Tailoring", 20, credit="de")["plan"]["legs"][0]["made"]
    assert "kept for your own Enchanting" in made["de"]["basis"] and made["de"]["each"] == made["de"]["market_each"]
    assert made["de"]["skill_ok"] and made["de"]["needs"] is None


def test_everloot_bands_fall_back_to_the_classic_table_outside_their_levels(tmp_path):
    from goldintel.db.repository import SQLiteRepository
    from goldintel.market.disenchant import table_for, CombinedDisenchantTable
    repo = SQLiteRepository(str(tmp_path / "d.db"))
    repo.conn.execute("INSERT INTO disenchant_band (band_id, item_class, quality, min_level, max_level, label, source, fetched_at) "
                      "VALUES ('ev-4-2-30', 4, 2, 30, 35, 'Everloot armour 30-35', 'everloot', 1)")
    repo.conn.execute("INSERT INTO disenchant_material (band_id, item_id, per_disenchant) VALUES ('ev-4-2-30', 11083, 2.0)")
    repo.commit()
    t = table_for(repo)
    assert isinstance(t, CombinedDisenchantTable)
    assert t.band({"class_id": 4, "quality": 2, "item_level": 32})["band_id"] == "ev-4-2-30"     # Everloot first
    b = t.band({"class_id": 4, "quality": 2, "item_level": 12})                                  # Everloot has none
    assert b and b["band_id"].startswith("classic-") and t.materials({"class_id": 4, "quality": 2, "item_level": 12})


def test_wands_are_never_disenchantable():
    from goldintel.crafting.madecredit import de_eligibility
    from goldintel.market.disenchant import ClassicDisenchantTable, disenchantable_kind
    t = ClassicDisenchantTable()
    wand = {"class_id": 2, "subclass_id": 19, "quality": 2, "item_level": 20}
    dagger = {"class_id": 2, "subclass_id": 15, "quality": 2, "item_level": 20}
    assert t.band(wand) is None and t.materials(wand) is None and t.value(wand, lambda i: 100) is None
    assert t.band(dagger) is not None
    ok, why = de_eligibility(wand, t)
    assert not ok and "wand" in why
    assert not disenchantable_kind(2, 19) and disenchantable_kind(2, 15) and disenchantable_kind(4, 1)


# ── ENG-011: the AH credit is capped by what the AH is expected to buy ─────────
def _shirt_on_the_ah(svc, price=5000):
    ing = IngestService(svc.repo, clock=lambda: NOW)
    for d in range(5, -1, -1):
        obs = [{"item_id": SHIRT, "quantity": 1, "unit_buyout": price + k, "auction_ref": f"{d}s{k}"} for k in range(3)]
        ing.import_bytes("addon", json.dumps({"observed_at": NOW - d * DAY_MS - 1800_000, "complete": False,
                                              "observations": obs}).encode(), parser="json", market_id=M, scope="all")
    svc.refresh_rollups(NOW - 10 * DAY_MS)


def test_plancredit_math():
    from goldintel.crafting import plancredit
    # f x AH + (1 - f) x vendor; never below the vendor price; unknown demand: the vendor price only
    assert plancredit.expected_each(4750, 10, 0.25) == pytest.approx(0.25 * 4750 + 0.75 * 10)
    assert plancredit.expected_each(4750, 10, None) == 10
    assert plancredit.expected_each(8, 10, 1.0) == 10 and plancredit.expected_each(None, None, 1.0) == 0
    legs = [{"kind": "craft", "recipe_id": 2, "expected_crafts": 4.0, "cost_per_craft": 300, "gross_cost": 1200,
             "expected_cost": 0, "credit_per_craft": 400},
            {"kind": "gather", "recipe_id": -1, "expected_cost": 0}]
    assert plancredit.units_made(legs, {2: (SHIRT, 2)}) == {SHIRT: 8.0}
    p = plancredit.reprice({"legs": legs, "gross_cost": 1200, "learn_cost": 50}, {2: 100})
    assert legs[0]["expected_cost"] == (300 - 100) * 4 and legs[0]["credit_total"] == 1200 - 800
    assert p["net_cost"] == p["materials_cost"] == 800 and p["total_cost"] == 850 and p["credit_total"] == 400
    caps = plancredit.cap({SHIRT: 8.0}, lambda i, n: {"fraction": 3 / n, "source": "formula", "basis": "b"},
                          lambda i: 4750, lambda i: 10)
    assert caps[SHIRT]["fraction"] == pytest.approx(3 / 8) and caps[SHIRT]["sold_units"] == 3.0
    assert caps[SHIRT]["each"] == round(3 / 8 * 4750 + 5 / 8 * 10, 1)


def test_planner_ah_credit_needs_demand_evidence():
    """The user's Tailoring plan netted 0: every shirt made was credited at its AH value. With no sign
    that the AH buys them, a made item counts at the vendor price only."""
    svc = build()
    _shirt_on_the_ah(svc)
    r = svc.leveling(M, None, "Tailoring", 20, credit="ah")
    assert {l["recipe_name"] for l in r["plan"]["legs"]} == {"Plain Bolt"}      # the shirt no longer looks free
    p = svc.leveling(M, None, "Tailoring", 20, credit="ah", exclude={1})["plan"]
    leg = p["legs"][0]
    st = {x["item_id"]: x for x in p["sell_through"]}[SHIRT]
    # three shirts listed for days, none gone: the demand model sees ~0 a day -> nothing expected to sell
    assert not st["fraction"] and st["each"] == 10 and st["sold_units"] == 0
    assert leg["credit_per_craft"] == 10 and leg["made"]["credit"] == 10 and leg["made"]["sell_through"]["each"] == st["each"]
    assert p["net_cost"] == round((leg["cost_per_craft"] - 10) * leg["expected_crafts"]) > 0
    assert p["gross_cost"] - p["credit_total"] == p["net_cost"]
    assert any("expected to sell" in a for a in r["assumptions"])


def test_planner_ah_credit_counts_the_expected_share_sold(monkeypatch):
    from goldintel.market import expiry
    svc = build()
    _shirt_on_the_ah(svc)
    calls = []

    def sells_six(self, market_id, item_id, units, demand, cheaper=0, horizon_days=None, duration=None):
        calls.append((item_id, units))
        return {"fraction": min(1.0, 6 / units), "source": "formula", "basis": "six sell"}
    monkeypatch.setattr(expiry.DepositRisk, "sell_through", sells_six)
    p = svc.leveling(M, None, "Tailoring", 20, credit="ah", exclude={1})["plan"]
    leg = p["legs"][0]
    units = leg["expected_crafts"]                      # one shirt a craft
    ah = int(5000 * (1 - FEES.cut_rate.get(svc.house_type(M), 0.15)))
    st = p["sell_through"][0]
    assert st["units"] == units and st["fraction"] == pytest.approx(6 / round(units)) and st["ah_each"] == ah
    each = 6 / round(units) * ah + (1 - 6 / round(units)) * 10
    assert leg["credit_per_craft"] == int(each)
    assert p["net_cost"] == round(max(0, leg["cost_per_craft"] - int(each)) * units) > 0
    assert (SHIRT, round(units)) in calls               # the shown plan is capped for the units it makes
    # everything sells: the old full credit (the shirt is worth more than its cloth: net 0)
    monkeypatch.setattr(expiry.DepositRisk, "sell_through",
                        lambda self, *a, **k: {"fraction": 1.0, "source": "formula", "basis": "all"})
    full = svc.leveling(M, None, "Tailoring", 20, credit="ah")["plan"]
    assert {l["recipe_name"] for l in full["legs"]} == {"Green Shirt"} and full["net_cost"] == 0
    best = svc.leveling(M, None, "Tailoring", 20, credit="best", exclude={1})["plan"]["legs"][0]["made"]
    assert best["used"] in ("ah", "vendor", "de") and "sell_through" in best


def test_planner_unknown_demand_counts_the_vendor_price(monkeypatch):
    from goldintel.market import expiry
    svc = build()
    _shirt_on_the_ah(svc)
    monkeypatch.setattr(expiry.DepositRisk, "sell_through",
                        lambda self, *a, **k: {"fraction": None, "source": None, "basis": "demand unknown"})
    p = svc.leveling(M, None, "Tailoring", 20, credit="ah", exclude={1})["plan"]
    st = p["sell_through"][0]
    assert st["fraction"] is None and "no demand evidence" in st["basis"] and st["each"] == 10
    assert p["legs"][0]["credit_per_craft"] == 10


def test_planner_de_without_enchanting_is_demand_capped_like_ah():
    """TAB-APPC-001: "Disenchant them" with no one able to disenchant falls back to the AH; that fallback
    gets the same sell-through cap as "Sell on the AH", never the full uncapped AH value."""
    svc = build()
    _shirt_on_the_ah(svc)
    ah = svc.leveling(M, None, "Tailoring", 20, credit="ah", exclude={1})["plan"]
    de = svc.leveling(M, None, "Tailoring", 20, credit="de", exclude={1})["plan"]
    leg = de["legs"][0]
    assert leg["credit_per_craft"] == ah["legs"][0]["credit_per_craft"] == 10      # vendor: no demand evidence
    assert leg["made"]["credit"] == 10 and "sell_through" in leg["made"]
    assert de["net_cost"] == ah["net_cost"] > 0

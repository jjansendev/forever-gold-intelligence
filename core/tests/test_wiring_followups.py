"""0.22.0 wiring follow-ups (agent W): the fixes earlier audits left for files they did not own.
ECONOMIC_CALCULATION_AUDIT.md section 4, DEMAND_MODEL.md section 9, GOLD_INTEL_FINDINGS GF-03 / GF-12 / GF-13.
Data: SYNTHETIC (ids 9_7xx_xxx, prices invented for the arithmetic only)."""
from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from goldintel.db.repository import SQLiteRepository

PKG = Path(__file__).resolve().parents[1] / "goldintel"
NOW = 1_795_000_000_000
DAY = 86_400_000
ITEM = 9_700_001


# ── 1. Item page post price: your cost is passed, the undercut model is not ──────────────────────────────────
def _items_svc(repo):
    from goldintel.services import Services
    return Services(repo, clock=lambda: NOW)


def test_post_cost_prefers_held_lots_then_entered_cost_then_unknown(monkeypatch):
    from goldintel import posting
    repo = SQLiteRepository()
    s = _items_svc(repo)
    assert s._post_cost(ITEM, 0) == (None, None)                          # nothing known: None, never 0
    repo.set_setting("user_costs", {str(ITEM): 400})
    assert s._post_cost(ITEM, 0) == (400, "user_costs")
    monkeypatch.setattr(posting, "cost_basis", lambda svc: {ITEM: {"cost": 352.5, "source": "flip"}})
    assert s._post_cost(ITEM, 3) == (353, "held_flip")                    # what you paid, rounded up
    assert s._post_cost(ITEM, 0) == (400, "user_costs")                   # none held here: the entered cost


def test_post_price_passes_cost_and_never_the_undercut_model(monkeypatch):
    from goldintel.market import selling
    from goldintel.services import items as items_mod
    repo = SQLiteRepository()
    s = _items_svc(repo)
    seen = {}

    def fake(ls, units, rate, cut, **kw):
        seen.update(kw, units=units)
        return {"best": None}
    monkeypatch.setattr(selling, "best_post_price", fake)
    monkeypatch.setattr(items_mod, "current_listings", lambda *a, **k: [])
    monkeypatch.setattr(s, "_post_timing", lambda *a: None)
    a = SimpleNamespace(observed_at=NOW, live=True, demand={"sizing_per_day": 5.0, "share": 0.1,
                                                              "share_basis": {"source": "competition"}},
                        hist_median_30d=500, market_value=480)
    repo.set_setting("user_costs", {str(ITEM): 250})
    out = s._post_price("m", str(ITEM), a, 0)
    assert seen["cost"] == 250 and seen["undercut"] is None and seen["share"] == 0.1
    assert seen["share_basis"] == {"source": "competition"} and out["cost_source"] == "user_costs"
    repo.set_setting("user_costs", {})
    s._post_price("m", str(ITEM), a, 0)
    assert seen["cost"] is None                                            # unknown: the card shows revenue


def test_post_price_with_a_cost_reports_profit_not_revenue():
    from goldintel.market.selling import best_post_price
    from goldintel.market.stats import Listing
    ls = [Listing(420, 2, 1), Listing(500, 30, 3), Listing(900, 5, 1)]
    no_cost = best_post_price(ls, 1, 6.3, 0.05, market_value=433)
    with_cost = best_post_price(ls, 1, 6.3, 0.05, cost=300, market_value=433)
    assert no_cost["best"]["profit"] is None and no_cost["cost_known"] is False
    assert with_cost["cost_known"] is True and with_cost["best"]["profit"] == round(with_cost["best"]["price"] * 0.95 - 300)


# ── 2. quote.score: churn already in the label; the book thin proxy applies the thin factor once ───────────────
def _analysis(flags=(), book=None, label="good"):
    return SimpleNamespace(source="blizzard_api", flags=[SimpleNamespace(code=c) for c in flags], book=book or {},
                           demand={"label": label}, volatility_30d=0.05, days_of_history=14, snapshots_24h=4)


def _tm():
    from goldintel.market.quote import TrustModel
    return TrustModel(None, None, "m", NOW)


def test_churn_suspect_is_penalised_once_through_the_lowered_label():
    from goldintel.market import demand
    from goldintel.market.quote import DEMAND_FACTOR
    d = demand.apply_churn({"label": "good", "units_per_day": 20.0, "lo80": 18.0, "sizing_per_day": 18.0},
                           {"suspect": True, "listed_units": 5, "text": "relisting suspected"})
    assert d["churn_suspect"] and d["label"] == "rough"
    demand.apply_churn(d, {"suspect": True, "listed_units": 5, "text": "relisting suspected"})
    assert d["label"] == "rough"                                           # never a second step
    _, parts = _tm()._score(_analysis(label=d["label"]), "live", NOW, ())
    assert parts["demand"] == DEMAND_FACTOR["rough"]


def test_few_price_points_triggers_the_thin_factor_only_when_the_flag_did_not():
    tm = _tm()
    base, p0 = tm._score(_analysis(), "live", NOW, ())
    few, p1 = tm._score(_analysis(book={"few_price_points": True, "thin_market": True}), "live", NOW, ())
    assert p0["depth"] == 1.0 and p1["depth"] == 0.5 and p1["thin_by"] == "book_few_price_points"
    assert few == pytest.approx(base * 0.5, abs=0.002)
    flag, p2 = tm._score(_analysis(flags=("thin_market",)), "live", NOW, ())
    both, p3 = tm._score(_analysis(flags=("thin_market",), book={"few_price_points": True}), "live", NOW, ())
    assert both == flag and p3["thin_by"] == "listings"                   # never halved twice


def test_thin_vs_sales_alone_does_not_lower_confidence():
    """Real data: the deepest commodities have under half a day of (cancel-inflated) sales listed."""
    tm = _tm()
    base, _ = tm._score(_analysis(), "live", NOW, ())
    v, parts = tm._score(_analysis(book={"thin_vs_sales": True, "thin_market": True}), "live", NOW, ())
    assert v == base and "thin_by" not in parts


# ── 3. flips: a slow, steady decline caps the resale like the -15% rule ──────────────────────────────────────
@pytest.fixture
def flip():
    from goldintel.market import analysis as AN
    from goldintel.market.analysis import analyse_item
    from test_engines import H, MKT, ORE, Market, _flip_market
    AN.invalidate()
    mk = Market()
    now = _flip_market(mk)                   # 30-day median 1000c, 60 units listed at 600c today
    a = analyse_item(mk.repo, mk.h, MKT, str(ORE), now + H)
    a.demand = {"units_per_day": 12.0, "sizing_per_day": 10.0, "method": "test", "trust": "good"}
    a.trends = {**a.trends, "7d": -0.05, "14d": -0.08, "30d": -0.11}   # above the -15% rule
    a.market_value = 700
    return mk, a


def test_slow_decline_caps_resale_at_market_value(flip):
    from goldintel.flipping.engine import STRATEGIES, evaluate_flip, needs_slow_decline
    from test_engines import FM
    mk, a = flip
    st = STRATEGIES["aggressive"]
    assert needs_slow_decline(a)                                           # live 700c under the 1000c median
    opp, why = evaluate_flip(mk.repo, a, st, house_type="faction", fee_model=FM)
    assert opp is not None and opp.expected_resale_unit == 1000, why     # no verdict: the median, as before
    opp, why = evaluate_flip(mk.repo, a, st, house_type="faction", fee_model=FM, slow_decline={"declining": False})
    assert opp is not None and opp.expected_resale_unit == 1000, why
    slow = {"declining": True, "why": "slow steady fall: about -1.0% a day over the last 10 days"}
    opp, why = evaluate_flip(mk.repo, a, st, house_type="faction", fee_model=FM, slow_decline=slow)
    assert opp is not None and opp.expected_resale_unit == 700, why      # after: today's value
    assert any("slow steady fall" in e for e in opp.explanation)


def test_slow_decline_is_not_needed_when_the_15_percent_rule_holds_or_price_is_above_median(flip):
    from goldintel.flipping.engine import STRATEGIES, evaluate_flip, needs_slow_decline
    from test_engines import FM
    mk, a = flip
    a.trends["14d"] = -0.21
    assert not needs_slow_decline(a)
    opp, _ = evaluate_flip(mk.repo, a, STRATEGIES["aggressive"], house_type="faction", fee_model=FM,
                           slow_decline={"declining": True, "why": "x"})
    assert opp is not None and opp.expected_resale_unit == 700
    assert not any(e.startswith("Resale") and "x)" in e for e in opp.explanation)   # named by the trend rule
    a.trends["14d"] = -0.08
    a.market_value = 1200
    assert not needs_slow_decline(a)


def test_flip_engine_does_not_import_market_watch():
    """Reading watch inside the engine would put market.watch into the import cycle (test_import_graph)."""
    src = (PKG / "flipping" / "engine.py").read_text(encoding="utf-8")
    assert not re.search(r"from \.\.market\.watch import|from \.\.market import watch|import goldintel\.market\.watch", src)


# ── 4. budget: unknown impact is "not estimated", never cost 0 ───────────────────────────────────────────────
def test_budget_unknown_impact_has_no_cost_and_says_so():
    from goldintel.crafting.budget import _impact_line
    p = {"crafts": 2, "out_qty": 1, "net": 600.0, "v": None}
    ln = _impact_line(p, {"k": 0.3, "source": "default"}, 3)
    assert ln["known"] is False and ln["cost"] is None and ln["taken_off"] == 0
    assert ln["label"] == "impact not estimated"
    known = _impact_line({**p, "v": 10.0}, {"k": 0.3, "source": "default"}, 3)
    assert known["known"] and known["taken_off"] == known["cost"] > 0


def test_budget_lines_carry_recipe_caveats_and_impact_completeness():
    from goldintel.crafting.budget import plan
    from goldintel.markets import canonical_market as cm
    repo = SQLiteRepository()
    here = cm("us", "pvp", "horde")
    repo.upsert_market(here)
    cav = [{"code": "sale_likelihood_unknown", "text": "sale likelihood unknown: profit shown is if it sells"}]
    ranked = [{"recipe_id": 1, "name": "Widget", "profession": "Engineering", "complete": True, "profit": 500,
               "material_cost": 100, "roi": 5.0, "outputs": [{"item_id": ITEM, "expected_qty": 1, "net": 600}],
               "reagents": [{"item_id": 9_700_002, "quantity": 1, "method": "vendor", "unit_cost": 100}],
               "liquidity_units_per_day": None, "demand_trust": None, "checks": [],
               "profit_basis": "if_sold", "sell_probability": None, "sell_probability_known": False, "caveats": cav}]
    bp = plan(repo, None, here.market_id, NOW, ranked, 10_000, sell_days=3, impact={"k": 0.3, "source": "default"})
    c = bp["crafts"][0]
    assert c["caveats"] == cav and c["sell_probability"] is None and c["sell_probability_known"] is False
    assert c["recipe_profit_basis"] == "if_sold" and c["profit_basis"] == "if_sold"
    assert c["impact"]["cost"] is None and c["impact_known"] is False
    assert c["profit"] == c["profit_before_impact"]                       # nothing taken off, and said so
    assert bp["impact_complete"] is False and bp["impact_unknown_lines"] == 1 and bp["impact_cost"] == 0


# ── 5. shuffle: no share constant of its own (GF-03) ─────────────────────────────────────────────────────────
def test_shuffle_demand_uses_each_products_share_and_reports_it():
    from goldintel.crafting.shuffle import Plan, demand_summary
    from goldintel.market.demand import DEFAULT_SHARE
    buy = Plan("ah", ITEM, 100.0, {"units_listed": 50, "demand_per_day": 30})
    sells = [{"item": 1, "qty": 2.0, "how": "AH", "demand_per_day": 100.0, "share": 0.05,
              "share_basis": {"source": "competition", "label": "assumed from 19 competing listings"}},
             {"item": 2, "qty": 1.0, "how": "AH", "demand_per_day": 100.0, "share": None}]
    d = demand_summary(sells, buy)
    # item 1: 100 x 5% / 2 = 2.5 a day; item 2: 100 x 25% default / 1 = 25 a day -> item 1 is the bottleneck
    assert d["inputs_per_day"] == 2.5 and d["bottleneck_item"] == 1 and d["share"] == 0.05
    assert d["share_basis"]["source"] == "competition"
    d2 = demand_summary(sells[1:], buy)
    assert d2["share"] == DEFAULT_SHARE and d2["share_basis"]["source"] == "default"
    assert demand_summary([{"item": 3, "qty": 1, "how": "vendor"}], buy)["share"] is None


def test_shuffle_has_no_literal_share_constant():
    src = (PKG / "crafting" / "shuffle.py").read_text(encoding="utf-8")
    assert not re.search(r"SHARE\s*=\s*0\.\d", src)


# ── 6. vendor buy prices: source and age (GF-12) ─────────────────────────────────────────────────────────────
def test_vendor_trust_by_source_and_age():
    from goldintel.crafting import valuation as V
    fresh = V.vendor_trust("addon", NOW - 2 * DAY, NOW)
    assert fresh["confidence"] == 0.95 and fresh["age_s"] == 2 * 86_400 and fresh["client"]
    assert "2 day(s) ago" in fresh["label"] and fresh["flags"] == ()
    old = V.vendor_trust("addon", NOW - 45 * DAY, NOW)
    assert old["confidence"] == V.VENDOR_CLIENT_OLD_CONF and old["flags"] == ("vendor_price_old",)
    cat = V.vendor_trust("everloot", NOW - DAY, NOW)
    assert cat["confidence"] == V.VENDOR_CATALOG_CONF < fresh["confidence"]
    assert cat["label"] == "catalogue vendor price (may be outdated after hotfixes)" and cat["age_s"] == 86_400
    assert V.vendor_trust("vendor-db", None, NOW)["age_s"] is None         # no time: age unknown, not 0


def test_vendor_reagent_confidence_flows_into_the_craft():
    from goldintel.crafting.profit import Output, Reagent, Recipe, calculate
    from goldintel.crafting.valuation import Cheapest, UserCostProvider, VendorProvider
    from goldintel.fees import FeeModel
    herb, vial, pot = 9_700_011, 9_700_012, 9_700_013
    rec = Recipe(9_700_100, "Synthetic Potion", "Alchemy", (Reagent(herb, 2), Reagent(vial, 1)), (Output(pot, 1, 1),))
    out = UserCostProvider({pot: 500})

    def craft(src, ts):
        reag = Cheapest([VendorProvider({vial: (20, src, ts)}, now=NOW), UserCostProvider({herb: 100})])
        return calculate(rec, reagent_prices=reag, output_prices=out, fee_model=FeeModel(), house_type="faction")
    client, catalogue = craft("addon", NOW - DAY), craft("everloot", NOW - DAY)
    assert client.profit == catalogue.profit                               # the money is unchanged
    assert client.confidence == 0.95 and catalogue.confidence == 0.75     # the trust is not
    q = catalogue.reagents[1].price.quote
    assert q.age_s == 86_400 and q.label.startswith("catalogue vendor price") and "vendor_catalog" in q.flags


# ── 7. GF-13: posting floor and overview gold ────────────────────────────────────────────────────────────────
def test_posting_floor_without_a_known_deposit_is_marked():
    from goldintel import posting
    rule = {**posting.DEFAULT, "cost_floor": True}
    # cost 900 at a 5% cut: floor ceil(900 / 0.95) = 948 without the deposit; the cheapest listing is 950
    r = posting.price(rule, 1000, 950, cost_basis=900, cut_rate=0.05)
    assert r["price"] == 950 and r.get("deposit_known") is False and "deposit" in r["floor_basis"]
    # with a known expected deposit loss of 50c a unit the floor is 998: the same listing is a hold
    r2 = posting.price(rule, 1000, 950, cost_basis=900, cut_rate=0.05, deposit=50)
    assert r2["action"] == "hold" and r2["floor"] == 998 and "deposit_known" not in r2
    assert "deposit_known" not in posting.price(rule, 1000, 950, cut_rate=0.05)   # no cost: no floor at all


def test_overview_total_gold_is_none_or_a_lower_bound_never_a_silent_zero():
    from goldintel.services import Services
    repo = SQLiteRepository()
    s = Services(repo, clock=lambda: NOW)
    a = repo.upsert_character("Alpha", "us")
    b = repo.upsert_character("Beta", "us")
    o = s.overview(None)
    assert o["total_gold"] is None and o["gold_observed_at"] is None and o["gold_unknown"] == 2
    assert o["total_gold_complete"] is False and o["total_gold_basis"] == "no character's gold read yet"
    repo.conn.execute("INSERT INTO gold_snapshot VALUES (?,?,?,?)", (a, NOW - 1000, 12_345, "test"))
    repo.commit()
    o = Services(repo, clock=lambda: NOW).overview(None)
    assert o["total_gold"] == 12_345 and o["gold_unknown"] == 1 and o["total_gold_complete"] is False
    assert o["total_gold_basis"].startswith("at least") and o["gold_observed_at"] == NOW - 1000
    repo.conn.execute("INSERT INTO gold_snapshot VALUES (?,?,?,?)", (b, NOW - 500, 5, "test"))
    repo.commit()
    o = Services(repo, clock=lambda: NOW).overview(None)
    assert o["total_gold"] == 12_350 and o["total_gold_complete"] is True


# ── 8. farming: the honest labels on sessions, zones and the route's own sessions ────────────────────────────
def test_farming_value_fields_for_a_group_of_sessions():
    from goldintel.services.farming import _value_fields
    ses = [{"unvalued_items": [5, 3], "value_complete": False, "gph_label": "theoretical: x"},
           {"unvalued_items": [], "value_complete": True}]
    f = _value_fields(ses)
    assert f == {"gph_label": "theoretical: x", "gph_basis": "theoretical", "value_complete": False,
                 "unvalued_items": [3, 5], "unpriced_count": 2}
    ok = _value_fields([ses[1]], incomplete=0)
    assert ok["value_complete"] is True and ok["unpriced_count"] == 0 and ok["gph_label"].startswith("theoretical")
    assert _value_fields([], incomplete=2)["value_complete"] is False      # the ranking's count decides


def test_farming_page_fields_exist_even_without_sessions():
    from goldintel.markets import canonical_market as cm
    from goldintel.services import Services
    repo = SQLiteRepository()
    here = cm("us", "pvp", "horde")
    repo.upsert_market(here)
    d = Services(repo, clock=lambda: NOW).farming(here.market_id)
    assert d["sessions"] == [] and "highest_gph" in d["rankings"]

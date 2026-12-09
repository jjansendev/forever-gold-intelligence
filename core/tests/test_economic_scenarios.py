"""Economic scenarios, end to end over the calculation modules, each hand-worked to the copper.
Data: SYNTHETIC and deterministic (no personal data, no real prices).

Covered: highly liquid market; thin market; no sale; stale prices; extreme price outliers (a 1c and a 999g
listing); deposit losses; negative profit (never an opportunity); low and large capital; a crafting chain with
a missing input; the neutral house's 15% cut; per-unit commodity pricing; long holds (opportunity cost);
farming's theoretical gold per hour; shuffle and disenchant valuation after the cut.
Mechanics: the cut (5% faction / 15% neutral, rounded up) is VERIFIED; listing lengths (2/8/24 h) and the
deposit rule are ASSUMED/unconfirmed and are inputs here, never constants of these tests.
"""
from __future__ import annotations

import json

import pytest

from goldintel import fees
from goldintel.crafting.profit import Output, Reagent, Recipe, calculate
from goldintel.crafting.shuffle import DISENCHANT_BASIS, Price, ShuffleEngine
from goldintel.crafting.valuation import UserCostProvider
from goldintel.db.repository import SQLiteRepository
from goldintel.flipping import engine as fe
from goldintel.ingest.service import IngestService
from goldintel.market import expiry
from goldintel.market.analysis import analyse_item
from goldintel.market.history import DAY_MS, HistoryService, epoch_day
from goldintel.market.owned import resolve
from goldintel.market.selling import best_post_price
from goldintel.market.stats import Listing, snapshot_stats
from goldintel.markets import canonical_market
from goldintel.models import unit_from_total

FM = fees.FeeModel()
MKT = "forever.us.pvp.horde"
T0 = 1_795_000_000_000
H = 3_600_000
ITEM = 9_000_001


def _recipe(reagents, outputs, name="Test craft"):
    return Recipe(1, name, "Test", tuple(Reagent(i, q) for i, q in reagents),
                  tuple(Output(i, q, q) for i, q in outputs), source="test", verification="confirmed")


def _craft(recipe, costs, values, **kw):
    return calculate(recipe, reagent_prices=UserCostProvider(costs), output_prices=UserCostProvider(values),
                     fee_model=FM, house_type=kw.pop("house_type", "faction"), **kw)


class Market:
    """20 days of a steady 10-listing book at ~1000c, then today's book (as tests/test_engines.py builds it)."""
    def __init__(self, today_extra=(), cheap=3):
        self.repo = SQLiteRepository()
        self.repo.upsert_market(canonical_market("us", "pvp", "horde"))
        self.svc = IngestService(self.repo, clock=lambda: T0 + 400 * DAY_MS)
        self.h = HistoryService(self.repo)
        ids = []
        for d in range(20):
            ids = list(range(d * 10 + 1, d * 10 + 11))
            self._snap(T0 + d * DAY_MS, [(i, 1000 + n, 20) for n, i in enumerate(ids)])
            self.h.rollup_day(MKT, str(ITEM), epoch_day(T0) + d)
        self.now = T0 + 20 * DAY_MS
        self._snap(self.now - 6 * H, [(i, 1000, 20) for i in ids])
        self._snap(self.now, [(90_000 + i, 600, 20) for i in range(cheap)] + [(i, 1000, 20) for i in ids[3:]]
                   + [(95_000 + n, p, q) for n, (p, q) in enumerate(today_extra)])

    def _snap(self, ts, rows):
        self.svc.import_bytes("blizzard_api", json.dumps({"auctions": [
            {"id": i, "item": {"id": ITEM}, "quantity": q, "unit_price": p, "time_left": "VERY_LONG"}
            for i, p, q in rows]}).encode(), market_id=MKT, observed_at=ts, scope="commodities")

    def analysis(self, at=None, demand=None):
        a = analyse_item(self.repo, self.h, MKT, str(ITEM), at or self.now + H)
        if demand is not None:
            a.demand = demand
        return a

    def flip(self, a, strategy="aggressive", **kw):
        return fe.evaluate_flip(self.repo, a, fe.STRATEGIES[strategy], house_type=kw.pop("house_type", "faction"),
                                fee_model=FM, **kw)


DEMAND = {"units_per_day": 12.0, "sizing_per_day": 10.0, "method": "test", "trust": "good"}


# ── 1. highly liquid market ──────────────────────────────────────────────────
def test_liquid_market_sells_fast_and_the_profit_is_net_of_the_cut():
    # 5,000 sold a day, your share 2%: 200 units behind 300 cheaper ones
    assert expiry.days_to_sell(200, 300, 5000.0, 0.02) == 300 / 5000 + 200 / 100 == 2.06
    # a listing of 50 for one 24 h listing: lambda = 0.02 x (5000 - 300) = 94 buyers -> nearly all sell
    p = expiry.expected_sold_fraction(0.02 * (5000 * 1.0 - 300), 50)
    assert p > 0.999 and expiry.expected_expiries(p, 3) < 0.001
    out = best_post_price([Listing(1000, 300, 3), Listing(1010, 4000, 40)], 200, 5000.0, 0.05, cost=800, share=0.02)
    best = out["best"]
    assert best["price"] == 999 and best["units_ahead"] == 0 and best["days"] == 2.0
    assert best["revenue"] == round(999 * 0.95 * 200) and best["profit"] == round((999 * 0.95 - 800) * 200) == 29_810
    assert best["profit"] < 999 * 200 - 800 * 200, "net of the 5% cut, never gross"


# ── 2. thin market ───────────────────────────────────────────────────────────
def test_thin_market_expiries_and_deposit_can_exceed_the_margin():
    # 0.5 sold a day, share 25%, one 24 h listing, nothing cheaper: lambda = 0.125 -> p = 1 - e^-0.125
    p = expiry.expected_sold_fraction(0.25 * 0.5, 1)
    assert p == pytest.approx(0.1175, abs=1e-4)
    ex = expiry.expected_expiries(p, 3)                       # stop after 3 expiries in a row
    assert ex == pytest.approx(0.8825 + 0.8825 ** 2 + 0.8825 ** 3, abs=1e-3) and ex > 2.3
    assert expiry.days_to_sell(1, 0, 0.5, 0.25) == 8.0
    # margin 400c on a 10,000c sale after the cut; deposit 300c lost ~2.35 times: the trade loses money
    row = {"profit": 400, "cost": 9100, "assumptions": ["deposit excluded (formula unverified)"], "explanation": []}
    est = {"known": True, "cost": round(300 * ex), "basis": "test", "deposit_source": "learned"}
    expiry.apply(row, est, profit_key="profit", cost_key="cost")
    assert row["profit_before_deposit"] == 400 and row["profit"] == 400 - round(300 * ex) < 0
    assert not any(a.startswith("deposit excluded") for a in row["assumptions"])
    # the same row with an unknown deposit keeps its number and SAYS the deposit is excluded
    row2 = {"profit": 400, "cost": 9100, "assumptions": ["deposit excluded (formula unverified)"], "explanation": []}
    expiry.apply(row2, {"known": False, "cost": 0, "basis": "expected deposit cost not estimated: test"},
                 profit_key="profit", cost_key="cost")
    assert row2["profit"] == 400 and any(a.startswith("deposit excluded") for a in row2["assumptions"])


# ── 3. no sale ───────────────────────────────────────────────────────────────
def test_no_sale_market_gives_no_opportunity_and_no_days():
    m = Market()
    opp, why = m.flip(m.analysis(demand={"units_per_day": None, "method": None}))   # demand unknown
    assert opp is None and "no demand evidence" in why[0]
    opp, why = m.flip(m.analysis(demand={"units_per_day": 0.0, "sizing_per_day": 0.0, "method": "test"}))
    assert opp is None and "no sales seen" in why[0]
    assert expiry.days_to_sell(5, 0, 0.0, 0.25) is None and expiry.days_to_sell(5, 0, None, 0.25) is None
    assert best_post_price([Listing(1000, 5, 1)], 5, 0.0, 0.05, cost=100) is None
    assert expiry.expected_sold_fraction(0.0, 5) == 0.0 and expiry.expected_expiries(0.0, 3) == 3.0
    ev = expiry.expected_value(9500, 10, 0.0, salvage_unit=5)
    assert ev["expected_revenue"] == 50 and ev["lost"] == 9450   # nothing sells: only the vendor value is left


# ── 4. stale prices ──────────────────────────────────────────────────────────
def test_stale_prices_never_make_a_flip():
    m = Market()
    a = m.analysis(at=m.now + 10 * DAY_MS, demand=DEMAND)     # the newest snapshot is 10 days old
    assert not a.live
    opp, why = m.flip(a)
    assert opp is None and why == ["no current price"]
    # a craft priced from an old observation carries that age (data_as_of): never presented as current
    stale = UserCostProvider({2: 1000})
    res = calculate(_recipe([(1, 1)], [(2, 1)]), reagent_prices=UserCostProvider({1: 100}), output_prices=stale,
                    fee_model=FM, house_type="faction")
    assert res.data_as_of is None, "user-entered prices have no observation time: the row cannot claim freshness"


# ── 5. extreme price outliers ────────────────────────────────────────────────
def test_a_1c_and_a_999g_listing_do_not_move_the_value_or_create_profit():
    book = [Listing(10_000 + 10 * i, 20) for i in range(10)]
    clean = snapshot_stats(book)
    dirty = snapshot_stats(sorted(book + [Listing(1, 1), Listing(9_990_000, 1)], key=lambda l: l.unit))
    assert dirty.outliers_low == 1 and dirty.outliers_high == 1
    assert abs(dirty.market_value - clean.market_value) <= 1 and dirty.min_kept_unit == 10_000
    # a craft valued at the market value earns the same with and without the two junk listings
    r = _recipe([(1, 1)], [(2, 1)])
    a = _craft(r, {1: 9_000}, {2: clean.market_value})
    b = _craft(r, {1: 9_000}, {2: dirty.market_value})
    assert abs(a.profit - b.profit) <= 1 and b.profit < 1_000
    # a flip never plans to sell at the 999g listing: resale stays the 30-day median
    m = Market(today_extra=[(9_990_000, 1), (1, 1)])
    opp, why = m.flip(m.analysis(demand=DEMAND))
    assert opp is not None, why
    assert opp.expected_resale_unit == 1000
    base, _ = Market().flip(Market().analysis(demand=DEMAND))
    # the 1c listing is one real unit bought for 1c: worth at most one unit's net resale more, nothing else
    assert opp.expected_net_profit - base.expected_net_profit <= 950
    assert opp.expected_net_profit < 26 * 1000


# ── 6. deposit losses ────────────────────────────────────────────────────────
def test_deposit_loss_is_deposit_times_the_chance_of_not_selling():
    q = fees.quote(20_000, house_type="faction", model=FM, sell_probability=0.25, observed_deposit=800)
    assert q.cut == 1000 and q.net_if_sold == 19_000 and q.expected_deposit_loss == 600
    r = _recipe([(1, 1)], [(2, 1)])
    ok = _craft(r, {1: 18_500}, {2: 20_000}, observed_deposit={2: 800}, sell_probability={2: 1.0})
    assert ok.profit == 500 and ok.expected_deposit_loss == 0
    bad = _craft(r, {1: 18_500}, {2: 20_000}, observed_deposit={2: 800}, sell_probability={2: 0.25})
    assert bad.profit == 500 - 600 == -100 and bad.sell_probability == 0.25 and bad.deposit_known
    unknown = _craft(r, {1: 18_500}, {2: 20_000}, sell_probability={2: 0.25})
    assert unknown.profit == 500 and unknown.expected_deposit_loss is None      # flagged, not a free listing
    assert [c["code"] for c in unknown.caveats] == ["deposit_excluded"]


def test_unknown_sale_likelihood_is_a_structured_caveat_not_a_silent_100_percent():
    res = _craft(_recipe([(1, 1)], [(2, 1)]), {1: 100}, {2: 1000})
    assert res.profit == 1000 - 50 - 100 == 850 and res.profit_basis == "if_sold"
    assert res.sell_probability is None and res.sell_probability_known is False
    assert {"code": "sale_likelihood_unknown", "text": "sale likelihood unknown: profit shown is if it sells"} in res.caveats
    assert res.outputs[0].sell_probability is None
    # an output that goes to the vendor has no sale risk
    vend = _craft(_recipe([(1, 1)], [(2, 1)]), {1: 100}, {2: 1000}, vendor_sell={2: 2000})
    assert vend.outputs[0].disposition == "vendor" and vend.sell_probability == 1.0 and vend.sell_probability_known
    assert vend.caveats == [] and vend.deposit_known


# ── 7. negative profit is never an opportunity ───────────────────────────────
def test_negative_profit_is_never_returned_as_an_opportunity():
    m = Market(cheap=0)                                        # nothing listed under the buy limit
    opp, why = m.flip(m.analysis(demand=DEMAND))
    assert opp is None and "no listings at or below" in why[0]
    # a craft that loses money has a negative profit and roi: the number is shown as a loss, never hidden
    loss = _craft(_recipe([(1, 2)], [(2, 1)]), {1: 600}, {2: 1000})
    assert loss.profit == 950 - 1200 < 0 and loss.roi < 0
    # a shuffle that does not beat buying is not listed
    eng = ShuffleEngine(recipes=[_recipe([(1, 2)], [(2, 1)])], ah_price=lambda i: Price({1: 600, 2: 1000}[i], "test")
                        if i in (1, 2) else None, vendor_buy={}, vendor_sell={}, disenchant=lambda i: None,
                        cut=0.05, can_disenchant=False)
    assert eng.shuffles([1]) == []
    # posting stock you paid too much for: the least bad price is labelled a loss, not a profit
    out = best_post_price([Listing(1000, 5, 1)], 1, 10.0, 0.05, cost=5000)
    assert out["best"]["profit"] < 0 and "no_profitable_price" in [c["code"] for c in out["caveats"]]


# ── 8. low and large capital ─────────────────────────────────────────────────
def _opp(units=100, unit=600, resale=1000, key="1"):
    cost = units * unit
    cut = fees.ah_cut(resale * units, "faction", FM)[0]
    profit = resale * units - cut - cost
    return fe.FlipOpportunity(MKT, key, "x", "balanced", 800, units, cost, resale, cut, profit, 0.3,
                              round(profit / cost, 4), 2.0, "high", "low", 0.8, None, [], [],
                              tiers=[(unit, units)])


def test_low_capital_buys_what_it_can_afford_and_large_capital_never_more_than_is_listed():
    o = _opp()
    small, s1 = fe.allocate([o], fe.CapitalRules(bankroll=10_000, max_per_item_pct=1.0))
    assert small[0].units == 16 and small[0].cost == 9_600 <= 10_000        # 16 x 600c
    assert small[0].expected_profit == round(950 * 16 - 9_600)
    capped, _ = fe.allocate([o], fe.CapitalRules(bankroll=10_000))           # 25% per item by default
    assert capped[0].units == 4 and capped[0].cost <= 2_500
    big, s2 = fe.allocate([o], fe.CapitalRules(bankroll=100_000_000, max_per_item_pct=1.0))
    assert big[0].units == 100 and big[0].cost == 60_000, "sized by what is listed, not by the bankroll"
    assert s2["unallocated"] == 100_000_000 - 60_000
    broke, s0 = fe.allocate([o], fe.CapitalRules(bankroll=500, max_per_item_pct=1.0))
    assert broke == [] and s0["allocated"] == 0                              # cannot afford one unit: nothing


# ── 9. crafting chain with a missing input ───────────────────────────────────
def test_crafting_chain_with_a_missing_input_is_incomplete_with_profit_none():
    chain = _recipe([(1, 2), (3, 1)], [(2, 1)])
    res = _craft(chain, {1: 100}, {2: 5000})                  # reagent 3 has no price
    assert res.complete is False and res.profit is None and res.material_cost is None and res.roi is None
    assert res.net_revenue is None and res.margin is None and res.break_even_unit_price is None
    assert res.incomplete_reason == "no current/trusted price for reagent 3" and res.confidence == 0.0
    assert next(r for r in res.reagents if r.item_id == 3).total is None
    out_missing = _craft(chain, {1: 100, 3: 50}, {})          # the product has no price
    assert out_missing.profit is None and "output 2" in out_missing.incomplete_reason
    assert out_missing.outputs[0].expected_deposit_loss is None and out_missing.outputs[0].net is None


# ── 10. neutral house: 15% cut ───────────────────────────────────────────────
def test_neutral_house_takes_15_percent_rounded_up():
    assert fees.CUT_RATES == {"faction": 0.05, "neutral": 0.15}
    assert fees.ah_cut(10_001, "neutral", FM)[0] == 1_501 and fees.ah_cut(10_001, "faction", FM)[0] == 501
    r = _recipe([(1, 1)], [(2, 1)])
    fac, neu = _craft(r, {1: 8_800}, {2: 10_000}), _craft(r, {1: 8_800}, {2: 10_000}, house_type="neutral")
    assert fac.profit == 700 and neu.profit == -300, "a craft worth making at a faction house loses at the neutral one"
    assert neu.break_even_unit_price == -(-8_800 * 100 // 85)               # ceil(8800 / 0.85)
    unknown, notes = fees.ah_cut(10_000, "somewhere", FM)
    assert unknown == 1_500 and any("highest cut rate" in n for n in notes)   # unknown house: the costly rate


# ── 11. per-unit commodity pricing ───────────────────────────────────────────
def test_commodities_are_priced_per_unit_everywhere():
    # an own auction of a commodity stores the UNIT price: 326 x 454c, not 454c for the stack
    assert resolve(454, 326, None, True) == {"unit": 454, "total": 148_004, "basis": "commodity"}
    assert resolve(2_000, 20, None, False)["unit"] == 100                   # an item auction: the whole-stack buyout
    assert resolve(2_000, 20, None, None)["unit"] is None                   # unknown kind: not guessed
    assert unit_from_total(2_000, 20) == 100 and unit_from_total(None, 20) is None
    # a recipe making 5 per craft, 3 crafts: revenue = unit x 15, cut on the posting total, cost = unit x quantity
    r = Recipe(1, "Bolts", "Test", (Reagent(1, 4),), (Output(2, 5, 5),), source="test", verification="confirmed")
    res = _craft(r, {1: 30}, {2: 21}, crafts=3)
    assert res.material_cost == 30 * 4 * 3 == 360 and res.gross_revenue == 21 * 15 == 315
    assert res.ah_cut == 16 and res.profit == 315 - 16 - 360 == -61         # ceil(315 x 5%) = 16
    # a book is walked unit by unit: 3 units out of a 20-stack cost 3 x unit
    assert expiry.cheaper_units([Listing(100, 20), Listing(120, 5)], 110) == 20
    post = best_post_price([Listing(100, 20), Listing(120, 5)], 3, 50.0, 0.05, cost=50)
    assert post["best"]["revenue"] == round(post["best"]["price"] * 0.95 * 3)


# ── long holds: the cost of capital ──────────────────────────────────────────
def test_opportunity_cost_uses_only_your_own_realised_return_never_a_default():
    m = Market()
    # (long_term itself needs 30 days of history; the holding-cost fields are the same on every strategy)
    opp, why = m.flip(m.analysis(demand=DEMAND))
    assert opp is not None, why
    assert fe.STRATEGIES["long_term"].max_days_to_sell is None and opp.opportunity_cost is None and opp.profit_after_opportunity_cost is None
    assert "no arbitrary rate" in opp.opportunity_cost_basis
    few = fe.realised_capital_rate([{"cost": 1000, "profit": 100, "days_held": 2.0}] * 9)
    assert few["rate_per_day"] is None and "9 realised flip(s)" in few["reason"]
    losing = fe.realised_capital_rate([{"cost": 1000, "profit": -50, "days_held": 2.0}] * 12)
    assert losing["rate_per_day"] is None and "no profit" in losing["reason"]
    rate = fe.realised_capital_rate([{"cost": 1000, "profit": 100, "days_held": 2.0}] * 10)
    assert rate["rate_per_day"] == pytest.approx(1000 / 20_000) and rate["n"] == 10      # 5% a day
    oc = fe.opportunity_cost(15_600, 13.8, rate)
    assert oc["opportunity_cost"] == round(15_600 * 0.05 * 13.8) == 10_764
    held, _ = m.flip(m.analysis(demand=DEMAND), strategy="aggressive", capital_rate=rate)
    assert held.opportunity_cost == 10_764 and held.expected_net_profit == 9_100, "the profit shown is not changed"
    assert held.profit_after_opportunity_cost == 9_100 - 10_764 < 0
    assert fe.opportunity_cost(None, 3, rate)["opportunity_cost"] is None
    assert fe.opportunity_cost(100, None, rate)["opportunity_cost"] is None


# ── farming: the headline is theoretical and says so ─────────────────────────
def test_session_gold_per_hour_is_labelled_theoretical_and_unvalued_loot_is_counted():
    from goldintel.farming.engine import rankings, session_gph
    repo = SQLiteRepository()
    repo.upsert_market(canonical_market("us", "pvp", "horde"))
    cid = repo.upsert_character("Farmer", "us", level=35)
    repo.upsert_item(ITEM, name="Ore", vendor_sell=5, class_id=7, subclass_id=7, source="test", updated_at=0)
    repo.upsert_item(ITEM + 1, name="Mystery", source="test", updated_at=0)          # no AH price, no vendor price
    repo.conn.execute("""INSERT INTO farming_session (character_id, started_at, ended_at, zone, source, notes,
                         consumables_cost) VALUES (?,?,?,?,?,?,?)""",
                      (cid, T0, T0 + 2 * H, "Zone", "addon", json.dumps({"lootCopper": 20_000}), 1_000))
    repo.conn.execute("INSERT INTO farming_session_item VALUES (1, ?, 100)", (ITEM,))
    repo.conn.execute("INSERT INTO farming_session_item VALUES (1, ?, 7)", (ITEM + 1,))
    g = session_gph(repo, 1, UserCostProvider({ITEM: 1000}), fee_model=FM)
    assert g.gph_net_estimated == round((20_000 + 95_000 - 1_000) / 2) == 57_000      # unchanged number
    assert g.gph_theoretical == g.gph_net_estimated and g.gph_basis == "theoretical" and "theoretical" in g.gph_label
    assert g.sell_through_assumed is True and g.realized_sales is None
    assert g.unvalued_items == [ITEM + 1] and g.value_complete is False
    assert any("lower bound" in a for a in g.assumptions) and any("THEORETICAL" in a for a in g.assumptions)
    z = rankings(repo, UserCostProvider({ITEM: 1000}), fee_model=FM)["highest_gph"][0]
    assert z["median_gph_theoretical"] == z["median_net_gph"] and z["gph_basis"] == "theoretical"
    assert z["sessions_incomplete_value"] == 1


# ── shuffle and disenchant: after the cut, basis labelled ────────────────────
def test_shuffle_values_materials_after_the_cut_and_labels_the_disenchant_basis():
    prices = {1: Price(1000, "test"), 10: Price(800, "test")}      # item 1 disenchants into 2 x item 10 and 1 x item 11
    eng = ShuffleEngine(recipes=[], ah_price=prices.get, vendor_buy={}, vendor_sell={},
                        disenchant=lambda i: [(10, 2.0), (11, 1.0)] if i == 1 else None, cut=0.05, can_disenchant=True)
    rows = eng.shuffles([1])
    assert len(rows) == 1
    s = rows[0]
    assert s["profit_per_unit"] == round(2 * 800 * 0.95 - 1000, 1) == 520.0, "materials net of the 5% cut"
    assert s["cut"] == 0.05 and "after the AH cut" in s["value_basis"] and s["estimate"] is True
    assert s["disenchant_basis"] == DISENCHANT_BASIS and "not verified for WoW: Forever" in s["disenchant_basis"]
    assert s["unpriced_materials"] == [11] and s["profit_is_lower_bound"] is True      # item 11: unknown, not 0
    neutral = ShuffleEngine(recipes=[], ah_price=prices.get, vendor_buy={}, vendor_sell={},
                            disenchant=lambda i: [(10, 2.0)] if i == 1 else None, cut=0.15, can_disenchant=True)
    n = neutral.shuffles([1])[0]
    assert n["profit_per_unit"] == 360.0 and n["unpriced_materials"] == [] and n["profit_is_lower_bound"] is False


def test_disenchant_outcome_is_net_of_the_cut_with_the_yield_basis_on_every_row():
    from goldintel.disenchanting.outcome import de_outcome

    class Table:
        mats = {"b": [(10, 2.0), (11, 0.5)]}

        def band(self, info):
            return {"band_id": "b", "label": "band"}
    out = de_outcome({}, Table(), lambda m: {10: 800, 11: 4000}[m], cut=0.15)
    assert out["value"] == 3600 and out["net"] == 3060 and out["cut"] == 0.15 and out["complete"]
    assert out["yield_basis"]["source"] == "typical" and out["yield_basis"]["verified"] is False
    assert "not verified for WoW: Forever" in out["yield_basis"]["label"]
    for row in out["materials"]:
        assert row["yield_basis"] == "typical" and row["net_unit"] == round(row["unit"] * 0.85)

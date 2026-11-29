"""M2 tests: fee model and crafting profitability. Recipes and prices are SYNTHETIC
(ids 9_000_000+), deliberately not real game data."""
import json

import pytest

from goldintel.crafting.profit import Output, Reagent, Recipe, calculate
from goldintel.crafting.valuation import (Cheapest, CurrentMarketProvider, FirstAvailable, HistoricalProvider,
                                          UserCostProvider, VendorProvider)
from goldintel.db.repository import SQLiteRepository
from goldintel.fees import FeeModel, ah_cut, deposit, quote
from goldintel.ingest.service import IngestService
from goldintel.market.history import DAY_MS, HistoryService, epoch_day
from goldintel.markets import canonical_market

T0 = 1_795_000_000_000
MKT = "forever.us.normal.horde"
FM = FeeModel()

ORE, BAR, FLUX, VIAL, HERB, POT, GEM = 9_000_001, 9_000_002, 9_000_003, 9_000_004, 9_000_005, 9_000_006, 9_000_007

SMELT = Recipe(9_100_001, "Synthetic Smelt", "Mining", (Reagent(ORE, 1),), (Output(BAR, 1, 1),),
               source="synthetic", verification="unverified")
POTION = Recipe(9_100_002, "Synthetic Potion", "Alchemy", (Reagent(HERB, 2), Reagent(VIAL, 1)),
                (Output(POT, 1, 3),), source="synthetic")
MULTI = Recipe(9_100_003, "Synthetic Transmute", "Alchemy", (Reagent(BAR, 4),),
               (Output(BAR + 100, 1, 1), Output(GEM, 2, 2)), source="synthetic", verification="confirmed")


# ── fees ───────────────────────────────────────────────────────────────────
def test_cut_rates_faction_and_neutral():
    assert ah_cut(10_000, "faction", FM)[0] == 500
    assert ah_cut(10_000, "neutral", FM)[0] == 1500
    assert ah_cut(101, "faction", FM)[0] == 6          # 5.05 rounded up (conservative, stated)
    c, notes = ah_cut(10_000, "unknown", FM)
    assert c == 1500 and "unknown" in notes[0]


def test_deposit_unknown_by_default_is_stated_not_zeroed():
    d, notes = deposit(100, 20, 24, FM)
    assert d is None and "unknown" in notes[0]
    q = quote(10_000, house_type="faction", model=FM)
    assert q.deposit is None
    assert any("deposit formula unknown" in a for a in q.assumptions)
    assert any("assumed 100%" in a for a in q.assumptions)


def test_observed_deposit_and_no_configured_formula():
    # GB-144 (decision 7): the configured deposit formula was unreachable and is removed; the learned/observed
    # deposit is the source. An observed deposit is used as is; without one the deposit is unknown.
    import dataclasses
    assert "deposit_rule" not in {f.name for f in dataclasses.fields(FeeModel)}
    assert deposit(100, 1, 24, FM, observed_deposit=37)[0] == 37
    assert deposit(100, 20, 24, FM)[0] is None
    q = quote(10_000, house_type="faction", model=FM, quantity=20, sell_probability=0.5, duration_h=24,
              observed_deposit=600)
    # expected deposit loss = ceil(600 x (1 - 0.5)) = 300; net if sold = 10,000 - ceil(0.05 x 10,000) = 9,500
    assert q.expected_deposit_loss == 300 and q.net_if_sold == 9_500


# ── crafting with user costs (deterministic) ───────────────────────────────
def test_simple_profit_roi_break_even():
    r = calculate(SMELT, reagent_prices=UserCostProvider({ORE: 1000}),
                  output_prices=UserCostProvider({BAR: 1500}), fee_model=FM, house_type="faction", crafts=10)
    assert r.complete
    assert r.material_cost == 10_000 and r.gross_revenue == 15_000
    assert r.ah_cut == 750 and r.net_revenue == 14_250 and r.profit == 4_250
    assert r.roi == pytest.approx(0.425)
    # break-even: 10000 / (10 * 0.95) = 1052.6 -> 1053
    assert r.break_even_unit_price == 1053
    assert any("unverified" in a for a in r.assumptions)


def test_neutral_house_costs_more():
    kw = dict(reagent_prices=UserCostProvider({ORE: 1000}), output_prices=UserCostProvider({BAR: 1500}),
              fee_model=FM, crafts=10)
    assert calculate(SMELT, house_type="neutral", **kw).profit == 15_000 - 2_250 - 10_000


def test_variable_yield_uses_flagged_midpoint_or_verified_expected():
    prices = UserCostProvider({HERB: 100, VIAL: 20, POT: 200})
    r = calculate(POTION, reagent_prices=prices, output_prices=prices, fee_model=FM, house_type="faction")
    assert r.outputs[0].expected_qty == 2
    assert any("midpoint" in a for a in r.assumptions)
    verified = Recipe(POTION.recipe_id, POTION.name, "Alchemy", POTION.reagents, (Output(POT, 1, 3, 1.4),))
    r2 = calculate(verified, reagent_prices=prices, output_prices=prices, fee_model=FM, house_type="faction")
    assert r2.outputs[0].expected_qty == 1.4 and not any("midpoint" in a for a in r2.assumptions)


def test_multiple_outputs_and_break_even_holds_others_constant():
    prices = UserCostProvider({BAR: 1000, BAR + 100: 3000, GEM: 500})
    r = calculate(MULTI, reagent_prices=prices, output_prices=prices, fee_model=FM, house_type="faction")
    # gross 3000 + 2*500 = 4000; cut 150 + 50 = 200; net 3800; cost 4000
    assert (r.gross_revenue, r.ah_cut, r.net_revenue, r.profit) == (4000, 200, 3800, -200)
    # break-even primary: (4000 - 950) / 0.95 = 3210.5 -> 3211
    assert r.break_even_unit_price == 3211
    # check: at that price profit >= 0
    r2 = calculate(MULTI, reagent_prices=prices, output_prices=UserCostProvider({BAR + 100: 3211, GEM: 500}),
                   fee_model=FM, house_type="faction")
    assert r2.profit >= 0


def test_missing_price_never_becomes_zero():
    r = calculate(POTION, reagent_prices=UserCostProvider({HERB: 100}), output_prices=UserCostProvider({POT: 500}),
                  fee_model=FM, house_type="faction")
    assert not r.complete and r.profit is None and r.roi is None
    assert any(str(VIAL) in m for m in r.missing)
    assert r.reagents[1].total is None


def test_vendor_reagent_cheapest_route_and_vendor_output():
    reag = Cheapest([VendorProvider({VIAL: (20, "vendor-db", None)}), UserCostProvider({VIAL: 50, HERB: 100})])
    out = UserCostProvider({POT: 100})
    r = calculate(POTION, reagent_prices=reag, output_prices=out, fee_model=FM, house_type="faction",
                  vendor_sell={POT: 120})
    assert r.reagents[1].unit_cost == 20 and r.reagents[1].price.method == "vendor"
    assert r.outputs[0].disposition == "vendor" and r.outputs[0].ah_cut == 0


def test_explain_contains_every_line():
    r = calculate(SMELT, reagent_prices=UserCostProvider({ORE: 1000}),
                  output_prices=UserCostProvider({BAR: 1500}), fee_model=FM, house_type="faction")
    text = r.explain()
    assert "Synthetic Smelt" in text and "profit" in text and "user/user" in text


# ── crafting against market data: the three valuation methods, changing prices ─
@pytest.fixture
def market():
    repo = SQLiteRepository(":memory:")
    repo.upsert_market(canonical_market("us", "normal", "horde"))
    svc = IngestService(repo, clock=lambda: T0 + 60 * DAY_MS)
    h = HistoryService(repo)

    def snap(ts, ore, bar):
        doc = {"auctions": [{"id": int(ts // 1000) * 100 + (it % 10) * 10 + i, "item": {"id": it}, "quantity": 20,
                             "unit_price": p + i, "time_left": "LONG"}
                            for it, p in ((ORE, ore), (BAR, bar)) for i in range(5)]}
        svc.import_bytes("blizzard_api", json.dumps(doc).encode(), market_id=MKT, observed_at=ts)
    return repo, h, snap


def test_three_valuation_methods_and_price_changes(market):
    repo, h, snap = market
    for d in range(10):                                  # stable history: ore 1000, bar 1500
        snap(T0 + d * DAY_MS, 1000, 1500)
        for item in (ORE, BAR):
            h.rollup_day(MKT, str(item), epoch_day(T0) + d)
    now = T0 + 10 * DAY_MS
    snap(now, 1600, 1500)                                # ore spikes today
    cur = CurrentMarketProvider(h, MKT, now + 3_600_000)
    hist = HistoricalProvider(h, MKT, now + 3_600_000)
    user = UserCostProvider({ORE: 900})
    common = dict(output_prices=cur, fee_model=FM, house_type="faction", crafts=10)

    r_cur = calculate(SMELT, reagent_prices=cur, **common)
    r_hist = calculate(SMELT, reagent_prices=hist, **common)
    r_user = calculate(SMELT, reagent_prices=FirstAvailable([user, cur]), **common)
    assert r_cur.reagents[0].unit_cost == 1600 and r_cur.profit < 0          # spike kills margin
    assert r_hist.reagents[0].unit_cost == 1000 and r_hist.profit > 0
    assert r_user.reagents[0].unit_cost == 900 and r_user.profit > r_hist.profit
    assert r_cur.data_as_of == now and r_cur.confidence > 0

    # once data goes stale, current-market valuation refuses to price it
    stale = CurrentMarketProvider(h, MKT, now + 13 * 3_600_000)
    r_stale = calculate(SMELT, reagent_prices=stale, output_prices=stale, fee_model=FM, house_type="faction")
    assert not r_stale.complete and r_stale.profit is None


def test_old_vendor_price_doesnt_make_a_craft_look_stale():
    """A vendor price recorded 13 days ago (the merchant's price doesn't change) must not set the
    result's 'data as of': only auction prices age."""
    from goldintel.crafting.valuation import PricePoint

    class Market:
        def price(self, item_id, variant=None):
            return {HERB: PricePoint(100, "current_market", "blizzard_api", 5_000, 0.9),
                    POT: PricePoint(400, "current_market", "blizzard_api", 6_000, 0.9)}.get(item_id)
    reag = Cheapest([VendorProvider({VIAL: (20, "addon", 1_000)}), Market()])
    r = calculate(POTION, reagent_prices=reag, output_prices=Market(), fee_model=FM, house_type="faction")
    assert r.reagents[1].price.method == "vendor" and r.data_as_of == 5_000


def test_parts_you_make_and_unlisted_materials_get_priced():
    """Engineering-style chain: Explosive = Part x2 + Powder; Part = Bar x2 (you know that recipe too).
    Nobody lists Part; Powder isn't listed now but has a 30-day median."""
    from goldintel.crafting.valuation import CraftedCost, PricePoint
    BAR, PART, POWDER, BOOM = 9_200_001, 9_200_002, 9_200_003, 9_200_004
    part_r = Recipe(1, "Make Part", "Engineering", (Reagent(BAR, 2),), (Output(PART, 1, 1),))
    boom_r = Recipe(2, "Make Boom", "Engineering", (Reagent(PART, 2), Reagent(POWDER, 1)), (Output(BOOM, 1, 1),))

    class Now:
        def price(self, i, variant=None):
            return {BAR: PricePoint(100, "current_market", "scan", 5_000, 0.9),
                    BOOM: PricePoint(2000, "current_market", "scan", 5_000, 0.9)}.get(i)

    class Hist:
        def price(self, i, variant=None):
            return {POWDER: PricePoint(300, "historical_median_30d", "price_daily", 4_000, 0.6)}.get(i)
    buy = FirstAvailable([Now(), Hist()])
    reag = FirstAvailable([buy, CraftedCost(buy, [part_r, boom_r])])
    r = calculate(boom_r, reagent_prices=reag, output_prices=Now(), fee_model=FM, house_type="faction")
    assert r.complete and r.material_cost == 2 * 200 + 300
    assert r.reagents[0].price.method == "crafted_cost" and "Make Part" in r.reagents[0].price.source
    assert r.reagents[1].price.method == "historical_median_30d"
    # a loop (A makes B, B makes A) doesn't recurse forever
    a = Recipe(3, "A", "X", (Reagent(9_300_002, 1),), (Output(9_300_001, 1, 1),))
    b = Recipe(4, "B", "X", (Reagent(9_300_001, 1),), (Output(9_300_002, 1, 1),))
    assert CraftedCost(Now(), [a, b]).price(9_300_001) is None

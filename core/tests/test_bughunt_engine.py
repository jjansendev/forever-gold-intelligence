"""Regression tests for the gold-engine findings of the full-system bug hunt (GB ids in
docs/audits/full-system-bug-hunt/10_MASTER_BUG_REGISTER.md). Each test is ported from the GB's reproduction
(docs/audits/full-system-bug-hunt/reproductions/...) and states the formula with hand-computed values.
All ids and prices are SYNTHETIC."""
import math

import pytest

from goldintel.db.repository import SQLiteRepository
from goldintel.fees import FeeModel
from goldintel.flipping import engine as E
from goldintel.market.analysis import Flag, ItemAnalysis  # noqa: F401
from goldintel.market.history import MIN_MEDIAN_DAYS, HistoryService

MKT = "forever.us.pvp.horde"
TODAY = 20_800


def _daily(repo, item, day, mv, units=100):
    repo.save_price_daily({"market_id": MKT, "item_key": str(item), "day": day, "min_unit": mv, "p10_unit": mv,
                           "median_unit": mv, "mean_unit": mv, "max_unit": mv, "market_value": mv,
                           "units_listed": units, "listings": 10, "snapshots": 4, "outliers_removed": 0,
                           "sources": "blizzard_api", "confidence": 0.8, "computed_at": 0})


class FakeRepo:
    """Live listings for evaluate_flip (as reproductions/engine/t03_flips.py)."""
    def __init__(self, listings):
        self.l = listings

    def observations(self, m, k, a, b):
        return [{"unit_buyout": u, "quantity": q, "listing_count": 1, "source": "addon", "observed_at": a,
                 "confidence": 1, "batch_id": 1} for u, q in self.l]


def mk(**kw):
    base = dict(market_id="m", item_key="1", name="x", live=True, observed_at=1, source="addon", market_value=120,
                current_min=110, current_median=120, listings=10, units=200, hist_avg_30d=900, hist_median_30d=900,
                days_of_history=11, trends={"7d": None, "14d": None, "30d": None, "60d": None}, volatility_30d=None,
                deviation_from_avg=None, supply_units_typical=200,
                demand={"units_per_day": 40, "sizing_per_day": 30, "lo80": 30, "hi80": 60, "label": "rough",
                        "method": "lifecycle_v2"}, confidence=0.5)
    base.update(kw)
    return ItemAnalysis(**{k: base[k] for k in ItemAnalysis.__dataclass_fields__ if k in base})


LISTINGS = [(110, 50), (115, 50), (120, 100)]


# ── GB-001 (ENG-001): days_of_history and the median over the same 30-day window ─────────────────
def test_gb001_summary_counts_days_in_the_median_window():
    """10 days at 100c 31-60 days ago + one 900c day 2 days ago (t02_history_quote.py): the 30-day median is
    900 from ONE day, so days_of_history must be 1 (len(vals30)), not 11 (the 60-day count)."""
    repo = SQLiteRepository()
    for d in range(31, 41):
        _daily(repo, 1, TODAY - d, 100)
    _daily(repo, 1, TODAY - 2, 900)
    s = HistoryService(repo).summary(MKT, "1", TODAY)
    assert s["median_30d"] == 900
    assert s["days_of_history"] == 1           # len(vals30)
    assert s["days_60d"] == 11
    assert s["volatility_30d"] is None          # < 3 points in 30 days


def test_gb001_trust_model_median_needs_min_median_days():
    from goldintel.market.quote import TrustModel
    assert MIN_MEDIAN_DAYS == 5
    a4 = mk(days_of_history=4, hist_median_30d=900)
    a5 = mk(days_of_history=5, hist_median_30d=900)
    tm = TrustModel.__new__(TrustModel)
    # even when a caller asks for 3 days, the median needs 5 distinct days in its window
    assert tm._median(a4, 3) is None
    assert tm._median(a5, 3) == 900


def test_gb001_one_day_spike_is_not_a_resale_anchor():
    """t03 (a): days_of_history 1 (after the summary fix) -> 'needs 7+ days (have 1)'."""
    a = mk(days_of_history=1)
    for s in ("balanced", "aggressive", "rare"):
        o, why = E.evaluate_flip(FakeRepo(LISTINGS), a, E.STRATEGIES[s], house_type="faction", fee_model=FeeModel())
        assert o is None
        need = max(E.STRATEGIES[s].min_history_days, MIN_MEDIAN_DAYS)
        assert why == [f"needs {need}+ days of history (have 1)"]


def test_gb001_unknown_volatility_fails_every_volatility_cap():
    """t03 (a) with the old 11-day count: volatility None used to pass every max_volatility."""
    a = mk(days_of_history=11, volatility_30d=None)
    for s in ("balanced", "aggressive", "rare"):
        o, why = E.evaluate_flip(FakeRepo(LISTINGS), a, E.STRATEGIES[s], house_type="faction", fee_model=FeeModel())
        assert o is None and why[0].startswith("volatility unknown")
    gate = E.strategy_gate(E.STRATEGIES["rare"], volatility=None, confidence=0.9, manipulation=False,
                           demand_known=True, demand_positive=True)
    assert gate and gate[0].startswith("volatility unknown")
    # a known 0.0 (flat price) passes
    assert E.strategy_gate(E.STRATEGIES["rare"], volatility=0.0, confidence=0.9, manipulation=False,
                           demand_known=True, demand_positive=True) == []


def test_gb001_suspicious_roi_guard():
    """rare, median 900 over a live market value of 120 (7.5x): with volatility known, the old engine
    recommended BUY 200 at <=570c for 635% ROI. ROI > 300% with resale > 5x today's value -> not trusted.
    rare: buy_below = floor(900*0.95/1.5) = 570; all 200 units (cost 50*110+50*115+100*120 = 23,250);
    gross 900*200 = 180,000, cut ceil(0.05*180,000) = 9,000, profit 147,750, ROI 147,750/23,250 = 6.35."""
    a = mk(days_of_history=11, volatility_30d=0.05)
    o, why = E.evaluate_flip(FakeRepo(LISTINGS), a, E.STRATEGIES["rare"], house_type="faction", fee_model=FeeModel())
    assert o is None
    assert why[0].startswith("price not trusted (635% return)") and "7.5x today's market value 120c" in why[0]
    # same item, a market value that supports the median (resale 900 <= 5 x 200): the guard does not fire
    o, why = E.evaluate_flip(FakeRepo(LISTINGS), mk(days_of_history=11, volatility_30d=0.05, market_value=200),
                             E.STRATEGIES["rare"], house_type="faction", fee_model=FeeModel())
    assert o is not None and o.roi == pytest.approx(147_750 / 23_250, abs=1e-4)


# ── GB-017 (ENG-002): the short-history gate tests the scaled confidence ────────────────────────
def test_gb017_provisional_gate_uses_scaled_confidence():
    """t03 (b), with 5 days (MIN_MEDIAN_DAYS): balanced needs 7 days. Scaled conf = 0.45 x 5/7 = 0.321;
    the short-history threshold is 0.4 x 0.75 = 0.3 -> passes. With 0.40: 0.40 x 5/7 = 0.286 < 0.3 -> rejected
    (the old gate tested the unscaled 0.40 >= 0.4 and accepted it)."""
    st = E.STRATEGIES["balanced"]
    ok = mk(days_of_history=5, hist_median_30d=150, volatility_30d=0.05, confidence=0.45, market_value=120)
    o, why = E.evaluate_flip(FakeRepo(LISTINGS), ok, st, house_type="faction", fee_model=FeeModel(), short_history=True)
    assert o is not None, why
    assert o.provisional and o.confidence == pytest.approx(round(0.45 * 5 / 7, 3))
    low = mk(days_of_history=5, hist_median_30d=150, volatility_30d=0.05, confidence=0.40)
    o, why = E.evaluate_flip(FakeRepo(LISTINGS), low, st, house_type="faction", fee_model=FeeModel(), short_history=True)
    assert o is None and why == ["confidence 0.29 < 0.3 (short-history threshold)"]
    # the bug hunt's own example: 0.45 x 3/7 = 0.193: rejected (3 days is also under MIN_MEDIAN_DAYS)
    o, _ = E.evaluate_flip(FakeRepo(LISTINGS), mk(days_of_history=3, hist_median_30d=150, volatility_30d=0.05,
                                                  confidence=0.45), st, house_type="faction", fee_model=FeeModel(),
                           short_history=True)
    assert o is None


def test_gb017_gate_threshold_explicit():
    st = E.STRATEGIES["balanced"]
    kw = dict(volatility=0.05, manipulation=False, demand_known=True, demand_positive=True)
    assert E.strategy_gate(st, confidence=0.31, provisional=True, **kw) == []          # >= 0.4 x 0.75
    assert E.strategy_gate(st, confidence=0.31, provisional=False, **kw) == ["confidence 0.31 < 0.4"]


# ── GB-062 (ENG-008): volatility exactly 0.0 is known, not unknown ─────────────────────────────
def test_gb062_zero_volatility_is_flat_not_unknown():
    """t03 (c): mv 150, median 200 (ratio 0.75 <= 0.8), 20 days, trend 0, volatility 0.0 -> STOCKPILE."""
    a = mk(days_of_history=20, hist_median_30d=200, market_value=150, volatility_30d=0.0, trends={"30d": 0.0})
    assert E.signal_for(a).signal == "STOCKPILE"
    a.volatility_30d = None
    assert E.signal_for(a).signal == "WATCH"


def test_gb062_ranking_stability_term():
    """ranking.py: vol term = 1 - min(v, 1), 0.5 when unknown: 0.0 -> 1.0, None -> 0.5."""
    import inspect

    from goldintel.crafting import ranking
    src = inspect.getsource(ranking._rank)          # rank() opens the bulk-read scope and calls _rank (GB-048)
    assert "0.5 if r.volatility is None else r.volatility" in src


# ── GB-063 (ENG-009): capital allocation walks the lot cheapest first ──────────────────────────
def test_gb063_allocation_takes_cheapest_units_first():
    """Lot 50 @ 50c + 50 @ 150c (cost 10,000, avg 100c); profit 10,000 -> revenue after cut = 20,000 = 200c/unit.
    Budget 25% of 10,000 = 2,500c: cheapest first buys 50 units for 50 x 50 = 2,500c, profit 50 x 200 - 2,500 =
    7,500c (the old average-cost rule bought 25 units for 2,500c, profit 2,500c)."""
    opp = E.FlipOpportunity("m", "1", "x", "balanced", 200, 100, 10_000, 300, 0, 10_000, 0.3, 1.0, 1, "high",
                            "low", 0.8, 1, [], [], tiers=[(150, 50), (50, 50)])
    allocs, summ = E.allocate([opp], E.CapitalRules(bankroll=10_000, max_per_item_pct=0.25))
    a0 = allocs[0]
    assert (a0.units, a0.cost, a0.expected_profit) == (50, 2_500, 7_500)
    assert summ["allocated"] == 2_500
    # budget 4,000: 50 @ 50 (2,500) + floor(1,500/150) = 10 @ 150 -> 60 units, 4,000c, profit 60 x 200 - 4,000 = 8,000
    allocs, _ = E.allocate([opp], E.CapitalRules(bankroll=10_000, max_per_item_pct=0.4))
    assert (allocs[0].units, allocs[0].cost, allocs[0].expected_profit) == (60, 4_000, 8_000)


def test_gb063_evaluate_flip_carries_tiers():
    a = mk(days_of_history=11, hist_median_30d=150, volatility_30d=0.05, market_value=120)
    o, why = E.evaluate_flip(FakeRepo(LISTINGS), a, E.STRATEGIES["aggressive"], house_type="faction",
                             fee_model=FeeModel())
    assert o is not None, why
    assert sum(q for _, q in o.tiers) == o.units_available
    assert sum(p * q for p, q in o.tiers) == o.acquisition_cost
    assert math.isclose(o.roi, o.expected_net_profit / o.acquisition_cost, abs_tol=1e-4)

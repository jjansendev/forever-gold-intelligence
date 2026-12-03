"""Flipping rows and the money they claim (tab audit, batch A). SYNTHETIC ids and prices.
TAB-APPB-001: in a market falling over 14 or 30 days the resale is today's market value, not the median.
TAB-APPB-002: a row always meets its strategy's minimum return, after market impact and sell-through.
TAB-APPB-003: the capital planner never spends on rows the Scorecard demoted."""
import pytest

from goldintel.flipping.engine import STRATEGIES, evaluate_flip
from goldintel.market.analysis import analyse_item
from test_engines import FM, H, MKT, ORE, Market, _flip_market


@pytest.fixture
def flip():
    mk = Market()
    now = _flip_market(mk)                   # 30-day median 1000c, 60 units listed at 600c today
    a = analyse_item(mk.repo, mk.h, MKT, str(ORE), now + H)
    a.demand = {"units_per_day": 12.0, "sizing_per_day": 10.0, "method": "test", "trust": "good"}
    return mk, a


def test_resale_follows_market_value_when_the_14_day_trend_falls(flip):
    """The 30-day trend alone missed a market falling for two weeks (-21% over 14 days, -10% over 30)."""
    mk, a = flip
    st = STRATEGIES["aggressive"]
    a.trends = {**a.trends, "7d": -0.16, "14d": -0.21, "30d": -0.10}
    a.market_value = 700
    opp, why = evaluate_flip(mk.repo, a, st, house_type="faction", fee_model=FM)
    assert opp is not None, why
    assert opp.expected_resale_unit == 700 and opp.buy_below == int(700 * 0.95 / 1.10)
    assert opp.roi >= st.min_roi and any("14d trend -21%" in e for e in opp.explanation)
    # lower still: nothing listed gives the minimum return, so no row (it would lose money at the resale)
    a.market_value = 650
    opp, why = evaluate_flip(mk.repo, a, st, house_type="faction", fee_model=FM)
    assert opp is None and "no listings at or below" in why[0]


def test_a_one_day_dip_is_not_a_falling_market(flip):
    """Today's cheap listings are what a flip buys: they pull the live price and the 7-day trend down."""
    mk, a = flip
    a.trends = {**a.trends, "7d": -0.17, "14d": -0.07, "30d": -0.06}
    a.market_value = 600
    opp, why = evaluate_flip(mk.repo, a, STRATEGIES["aggressive"], house_type="faction", fee_model=FM)
    assert opp is not None and opp.expected_resale_unit == 1000, why


@pytest.mark.parametrize("name,k", [("balanced", 3.0), ("rare", 1.0), ("aggressive", 2.0), ("balanced", 1.0)])
def test_rows_meet_the_strategy_minimum_after_market_impact(flip, name, k):
    mk, a = flip
    st = STRATEGIES[name]
    opp, why = evaluate_flip(mk.repo, a, st, house_type="faction", fee_model=FM, impact={"k": k, "source": "test"})
    if opp is None:
        assert "under this strategy's minimum" in why[0] or "no profit" in why[0], why
    else:
        assert opp.roi >= st.min_roi, (name, k, opp.roi)


def test_balanced_heavy_impact_is_rejected_not_shown_at_6pct(flip):
    mk, a = flip
    opp, why = evaluate_flip(mk.repo, a, STRATEGIES["balanced"], house_type="faction", fee_model=FM,
                             impact={"k": 3.0, "source": "test"})
    assert opp is None and ("minimum 20%" in why[0] or "no profit" in why[0]), why

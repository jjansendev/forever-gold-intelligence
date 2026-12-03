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
    from goldintel.market import analysis as AN
    AN.invalidate()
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


def _service_flip(monkeypatch):
    """Services.flips over the engine test market, with demand evidence (as test_wire_gaps does)."""
    import json

    import goldintel.services.flips as S
    from goldintel.market.history import epoch_day
    from goldintel.services import Services
    from test_engines import DAY_MS, T0
    from goldintel.market import analysis as AN
    AN.invalidate()                     # other tests' markets use the same ids and times (module-level cache)
    from goldintel import services as SV
    monkeypatch.setattr(SV, "MEMO_ENABLED", [False])    # an earlier test may have started the app (memo on)
    real = S.analyse_item

    def with_demand(*a, **k):
        r = real(*a, **k)
        r.demand = {**r.demand, "units_per_day": 12.0, "sizing_per_day": 10.0, "method": "test"}
        return r
    monkeypatch.setattr(S, "analyse_item", with_demand)
    mk = Market()
    ids = None
    for d in range(5):
        ids = mk.snap(T0 + d * DAY_MS, ORE, 1000, n=10)
        mk.h.rollup_day(MKT, str(ORE), epoch_day(T0) + d)
    now = T0 + 5 * DAY_MS
    cheap = [{"id": 90000 + i, "item": {"id": ORE}, "quantity": 20, "unit_price": 600, "time_left": "VERY_LONG"}
             for i in range(3)]
    rest = [{"id": a, "item": {"id": ORE}, "quantity": 20, "unit_price": 1000, "time_left": "VERY_LONG"} for a in ids[3:]]
    mk.svc.import_bytes("blizzard_api", json.dumps({"auctions": cheap + rest}).encode(), market_id=MKT,
                        observed_at=now, scope="commodities")
    mk.repo.set_setting("flip.short_history", True)       # the capital planner uses the saved choice
    return Services(mk.repo, clock=lambda: now + H)


def test_rows_meet_the_strategy_minimum_after_sell_through(monkeypatch):
    from goldintel.market import expiry
    svc = _service_flip(monkeypatch)
    rows = svc.flips(MKT, "aggressive", short_history=True)["opportunities"]
    assert rows and all(o["roi"] >= 0.10 for o in rows)
    # three quarters expected to sell (the rest at vendor price): still a profit, but under 10%
    monkeypatch.setattr(expiry.DepositRisk, "sell_through",
                        lambda self, *a, **k: {"fraction": 0.75, "source": "formula", "basis": "three quarters sell"})
    d = svc.flips(MKT, "aggressive", short_history=True)
    assert d["opportunities"] == []
    assert any("under this strategy's minimum" in r["reason"] for r in d["rejection_reasons"]), d["rejection_reasons"]


def test_capital_plan_skips_rows_the_scorecard_demoted(monkeypatch):
    from goldintel.flipping import scorecard as sc
    from goldintel.flipping.engine import CapitalRules
    svc = _service_flip(monkeypatch)
    rules = CapitalRules(bankroll=10_000_000, risk_tolerance="high")
    assert svc.capital_plan(MKT, "aggressive", rules)["allocations"], "allocates while the rule stands"
    monkeypatch.setattr(sc, "demotions", lambda s, m: {"rule:flip_aggressive": {
        "dimension": "rule", "value": "flip_aggressive", "n": 25, "source": "live", "mean_net": -0.08}})
    assert all(o.get("demoted") for o in svc.flips(MKT, "aggressive", short_history=True)["opportunities"])
    p = svc.capital_plan(MKT, "aggressive", rules)
    assert p["allocations"] == [] and p["summary"]["demoted_skipped"] >= 1
    # the page's "show them" box: included, ranked last
    assert svc.capital_plan(MKT, "aggressive", rules, include_demoted=True)["allocations"]


def test_posting_rules_flag_whether_you_saved_them():
    """TAB-GAMEA-003: the data file says whether Posting Rules were saved, so the game's own "1c under" option
    applies until then (the default rule was always written and always overrode it)."""
    from goldintel import posting
    from goldintel.db.repository import SQLiteRepository
    repo = SQLiteRepository()
    assert "set" not in posting.for_addon(posting.load(repo), saved=repo.get_setting(posting.SETTING) is not None)
    repo.set_setting(posting.SETTING, posting.validate({"default": {"mode": "match"}}))
    assert posting.for_addon(posting.load(repo), saved=repo.get_setting(posting.SETTING) is not None)["set"] is True

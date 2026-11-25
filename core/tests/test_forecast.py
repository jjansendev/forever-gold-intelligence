"""Kalman-filter forecasts (market/forecast.py) and swing trades built on them."""
import json
import math
import random

import pytest

from goldintel.market import forecast as F
from goldintel.market.analysis import analyse_item
from goldintel.market.history import DAY_MS, epoch_day
from goldintel.services import Services

from test_engines import MKT, ORE, T0, H, Market


def synth(kind, n=60, seed=1):
    r = random.Random(seed)
    lv, d, ys = math.log(1000), 0.0, []
    for _ in range(n):
        if kind == "reversion":
            lv += r.gauss(0, 0.005); d = 0.6 * d + r.gauss(0, 0.08); ys.append(lv + d + r.gauss(0, 0.02))
        elif kind == "random_walk":
            lv += r.gauss(0, 0.06); ys.append(lv + r.gauss(0, 0.01))
        else:
            lv += 0.01 + r.gauss(0, 0.01); ys.append(lv + r.gauss(0, 0.01))
    return ys


def med(xs):
    return sorted(xs)[len(xs) // 2]


@pytest.mark.parametrize("kind", ["reversion", "trend"])
def test_model_choice_and_it_beats_naive_where_there_is_structure(kind):
    fits = [F.forecast(synth(kind, seed=s), [1.0] * 60) for s in range(15)]
    assert sum(f["model"] == kind for f in fits) >= 12
    assert med([f["backtest"]["skill"] for f in fits]) < 0.9


def test_random_walk_is_not_beaten():
    """No structure, no edge: the backtest must say so, so no signal is built on it."""
    fits = [F.forecast(synth("random_walk", seed=s), [1.0] * 60) for s in range(15)]
    assert med([f["backtest"]["skill"] for f in fits]) > 0.95


def test_intervals_are_roughly_honest():
    cov = [F.forecast(synth("reversion", seed=s), [1.0] * 60)["backtest"]["coverage80"] for s in range(20)]
    assert 0.6 <= sum(cov) / len(cov) <= 0.95


def test_missing_days_and_thin_days():
    ys = synth("reversion", seed=3)
    for i in (5, 6, 7, 30):
        ys[i] = None
    f = F.forecast(ys, [1.0] * 60)
    assert f and f["observed_days"] == 56 and len(f["days"]) == 7
    assert all(d["lo"] <= d["mid"] <= d["hi"] for d in f["days"])
    assert f["days"][6]["hi"] - f["days"][6]["lo"] >= f["days"][0]["hi"] - f["days"][0]["lo"]   # widens
    # A day from one snapshot is trusted less than one from many.
    rows = [{"day": 10, "market_value": 100, "snapshots": 1}, {"day": 11, "market_value": 100, "snapshots": 24}]
    _, ws, _ = F.series(rows, 10, 12)
    assert ws == [6.0, 1.0, 1.0]
    assert F.forecast([math.log(100)] * 5, [1.0] * 5) is None        # too little history


def test_reversion_forecasts_recovery_from_a_dip():
    ys = synth("reversion", n=59, seed=5) + [math.log(700)]          # today: a 30% dip
    f = F.forecast(ys, [1.0] * 60)
    assert f["model"] == "reversion" and f["days"][4]["mid"] > 750
    assert F.prob_above(f["days"][4]["mu"], f["days"][4]["sd"], 700) > 0.6


def swing_market(seed):
    mk = Market()
    r = random.Random(seed)
    d = 0.0
    for day in range(40):
        d = 0.5 * d + r.gauss(0, 0.07)
        mk.snap(T0 + day * DAY_MS, ORE, int(1000 * math.exp(d)), n=10, qty=20)
        mk.h.rollup_day(MKT, str(ORE), epoch_day(T0) + day)
    now = T0 + 40 * DAY_MS
    ids = mk.snap(now - 6 * H, ORE, 720, n=12, qty=20)
    mk.snap(now, ORE, 700, n=12, qty=20, keep=ids[6:])                # a dip, and 6 auctions sold early
    mk.h.rollup_day(MKT, str(ORE), epoch_day(now))
    return Services(mk.repo, lambda: now + H)


def test_swing_trade_end_to_end():
    svc = swing_market(11)
    s = svc.swing(MKT, horizon=3)
    assert s["evaluated"] == 1 and s["backtest"]["beats_naive"] == 1
    o = s["opportunities"][0]
    assert o["prob_profit"] >= 0.6 and o["expected_sell"] > o["avg_cost"] * 1.1 and o["units"] > 0
    assert o["sell_lo"] < o["expected_sell"] < o["sell_hi"] and o["backtest"]["skill"] < 1
    assert o["units"] <= int(o["demand_per_day"] * 0.25 * 3) or o["units"] == 1      # only what you can sell in time
    f = svc.item_detail(MKT, str(ORE))["forecast"]
    assert f and len(f["days"]) == 7 and f["backtest"] and f["widened"] >= 1


def test_no_trade_when_the_forecast_has_no_edge_on_that_item():
    s = swing_market(14).swing(MKT, horizon=3)
    assert s["opportunities"] == [] and "no better" in s["skipped"][0]["reason"]


def test_ranges_widen_when_the_backtest_says_they_were_too_narrow():
    assert F.calibration({"points": 14, "coverage80": 0.8}) == 1.0
    assert F.calibration({"points": 14, "coverage80": 0.5}) == pytest.approx(1.2816 / 0.6745, rel=0.01)
    assert F.calibration({"points": 14, "coverage80": 0.0}) <= 3.0 and F.calibration(None) == 1.0

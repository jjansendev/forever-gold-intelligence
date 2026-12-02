"""Kalman-filter forecasts (market/forecast.py) and swing trades built on them."""
import math
import random

import pytest

from goldintel.market import forecast as F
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


# ── Swing page on a young realm (WoW: Forever launched Nov 4 2026: weeks of history, not months) ──

def oscillating_market(days, seed=0, period=7, amp=0.15, items=(ORE,)):
    """`days` days of daily prices that swing up and down (a weekly cycle plus noise), then today a dip
    with a few early sales, like a young realm's busiest materials."""
    mk = Market()
    r = random.Random(seed)
    for day in range(days):
        for it in items:
            p = 1000 * math.exp(amp * math.sin(2 * math.pi * day / period) + r.gauss(0, 0.03))
            mk.snap(T0 + day * DAY_MS, it, int(p), n=10, qty=20)
            mk.h.rollup_day(MKT, str(it), epoch_day(T0) + day)
    now = T0 + days * DAY_MS
    for it in items:
        ids = mk.snap(now - 6 * H, it, 720, n=12, qty=20)
        mk.snap(now, it, 700, n=12, qty=20, keep=ids[6:])
        mk.h.rollup_day(MKT, str(it), epoch_day(now))
    return Services(mk.repo, lambda: now + H)


def test_backtest_hold_is_a_third_of_the_items_own_history_not_of_the_window():
    """Regression: the hold-out was a third of the 60-day WINDOW (always 14 days), so on a 4-week-old realm
    the fit got only the ~14 oldest days and nothing could be checked before day 24. It is a third of the
    days since the item's first price (7..14)."""
    r = random.Random(2)
    ys = [None] * 32 + [math.log(1000) + 0.15 * math.sin(2 * math.pi * t / 7) + r.gauss(0, 0.03) for t in range(28)]
    bt = F.backtest(ys, [1.0] * 60, 3)
    # 28 days observed -> hold 9 -> the 3-day forecasts made on days 16..24 of the history are scored
    assert bt and bt["points"] == 9
    full = [math.log(1000) + 0.15 * math.sin(2 * math.pi * t / 7) for t in range(60)]
    assert F.backtest(full, [1.0] * 60, 3)["points"] == 14          # a long history: unchanged
    # 20 observed days: 7 held back, 13 to fit on (was: None, fewer than 10 in the first 46 window days)
    assert F.backtest([None] * 40 + full[:20], [1.0] * 60, 3) is not None


def test_four_weeks_of_oscillating_prices_produce_swing_rows():
    s = oscillating_market(28).swing(MKT, horizon=3)
    assert s["opportunities"], s["skipped"]
    o = s["opportunities"][0]
    assert o["backtest"]["skill"] < 1 and o["prob_profit"] >= 0.6 and o["roi"] >= 0.10
    assert s["history"]["short"] is False and s["history"]["item_days_max"] >= F.MIN_HISTORY_DAYS
    steps = [f["count"] for f in s["funnel"]]
    assert steps == sorted(steps, reverse=True) and steps[-1] == len(s["opportunities"]) == 1


def test_short_history_says_how_many_days_and_when_with_a_funnel_and_near_misses():
    svc = oscillating_market(15)
    s = svc.swing(MKT, horizon=3)
    assert s["opportunities"] == []
    hs = s["history"]
    assert hs["short"] and hs["required_days"] == F.MIN_HISTORY_DAYS == 21
    assert hs["item_days_max"] == 16 and hs["house_days"] == 16          # 15 days + today
    today = epoch_day(svc.clock())
    import datetime as dt
    want = dt.datetime.fromtimestamp((today + 21 - 16) * DAY_MS / 1000, dt.timezone.utc).date().isoformat()
    assert hs["ready_on"] == want and hs["first_day"]
    assert s["skipped"] == [{"reason": "fewer than 21 days of prices", "count": 1}]
    f = {x["step"]: x["count"] for x in s["funnel"]}
    assert f["items with daily prices (last 30 days)"] == 1 and f["busiest 150 forecast"] == 1
    assert f["21+ days of prices"] == 0
    nm = s["near_misses"]
    assert nm and nm[0]["item_key"] == str(ORE) and nm[0]["days"] == 16 and nm[0]["failed"] == "21+ days of prices"


def test_no_backtest_is_not_reported_as_no_better_than_naive():
    """Regression: an item whose forecast couldn't be checked yet was counted as "forecast no better than
    'price stays the same'", which read as the model failing rather than the realm being young."""
    s = oscillating_market(15).swing(MKT, horizon=3)
    assert not any("no better" in r["reason"] for r in s["skipped"])


def test_row_under_min_roi_after_deposit_risk_is_dropped(monkeypatch):
    """The page promises a 10% expected return; buy_below meets it before deposits, so an expected deposit
    loss could leave a row under it (or at a loss). Such a row is now a near miss, not a trade."""
    from goldintel.services import flips as fl
    monkeypatch.setattr(fl, "_ah_deposit", lambda *a, **k: {"deposit_cost": 10**7, "deposit_basis": "test"})
    s = oscillating_market(28).swing(MKT, horizon=3)
    assert s["opportunities"] == []
    assert s["near_misses"][0]["failed"] == "10%+ return after deposit risk" and s["near_misses"][0]["roi"] < 0


def test_a_two_day_old_install_lists_the_items_closest_to_enough_history():
    """Nothing reaches the 10-day forecast floor yet: the page still names the items with the most days."""
    s = oscillating_market(3).swing(MKT, horizon=3)
    assert s["evaluated"] == 0 and s["history"]["short"] and s["history"]["item_days_max"] == 4
    assert s["funnel"][0]["count"] == 1 and s["funnel"][1]["count"] == 0
    assert s["near_misses"][0]["item_key"] == str(ORE) and s["near_misses"][0]["days"] == 4

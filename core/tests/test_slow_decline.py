"""Slow steady declines (market/watch.py slow_decline). SYNTHETIC ids and prices.

A fall too gentle for the -15%/30-day rule must not pass as a "dip" to buy; flat noise, a V-shaped dip, a
one-day step and a short history must not be called a slow decline."""
import math
import random

from goldintel.db.repository import SQLiteRepository
from goldintel.market import watch
from goldintel.market.history import HistoryService, epoch_day
from goldintel.markets import canonical_market as cm

NOW = 1_795_000_000_000
TODAY = epoch_day(NOW)
HERE = cm("us", "pvp", "horde")
M = HERE.market_id


def _pts(values):
    return [(i, math.log(v)) for i, v in enumerate(values)]


def test_flat_noise_is_not_a_decline():
    r = random.Random(7)
    for seed in range(20):
        r.seed(seed)
        out = watch.slow_decline(_pts([1000 * math.exp(r.gauss(0, 0.02)) for _ in range(14)]))
        assert out is not None and not out["declining"], seed


def test_slow_steady_decline_is_caught_with_its_numbers():
    out = watch.slow_decline(_pts([1000 * 0.99 ** i for i in range(10)]))          # -1% a day for 10 days
    assert out["declining"] and out["days"] == 10 and out["slope_per_day"] == -0.01
    assert out["down_days_share"] == 1.0 and out["concordance"] == 1.0 and "slow steady fall" in out["why"]
    assert out["estimate"] and "Theil-Sen" in out["rule"]
    # with day-to-day noise around the same fall
    r = random.Random(3)
    hits = sum(1 for _ in range(40)
               if watch.slow_decline(_pts([1000 * 0.99 ** i * math.exp(r.gauss(0, 0.005)) for i in range(14)]))["declining"])
    assert hits >= 36
    # one wild day does not hide it (the median of pairwise slopes ignores an outlier)
    vals = [1000 * 0.99 ** i for i in range(14)]
    vals[6] *= 1.5
    assert watch.slow_decline(_pts(vals))["declining"]
    # -0.2% a day is under the stated slope: not called
    assert not watch.slow_decline(_pts([1000 * 0.998 ** i for i in range(14)]))["declining"]


def test_v_shaped_dip_inside_the_window_is_not_a_decline():
    vals = [1000, 1002, 998, 1001, 930, 860, 800, 870, 940, 1000, 1003, 999]
    assert not watch.slow_decline(_pts(vals))["declining"]


def test_step_change_is_not_a_slow_decline():
    out = watch.slow_decline(_pts([1000] * 7 + [800] * 7))
    assert not out["declining"] and out["down_days_share"] < watch.SLOW_DOWN_SHARE


def test_short_history_gives_no_verdict():
    assert watch.slow_decline(_pts([1000 * 0.99 ** i for i in range(watch.SLOW_MIN_DAYS - 1)])) is None
    assert watch.slow_decline([]) is None
    assert watch.slow_decline(_pts([1000 * 0.99 ** i for i in range(watch.SLOW_MIN_DAYS)]))["declining"]


def test_only_the_latest_window_counts():
    # an old fall followed by 14 flat days is over
    vals = [2000 * 0.97 ** i for i in range(10)] + [1470 + (i % 2) for i in range(14)]
    assert not watch.slow_decline(_pts(vals))["declining"]


# ── in the dips list and on the item ─────────────────────────────────────────────────────────────────────
def _day(repo, key, day, value, units=20):
    repo.save_price_daily({"market_id": M, "item_key": str(key), "day": day, "min_unit": value, "p10_unit": value,
                           "median_unit": value, "mean_unit": value, "max_unit": value, "market_value": value,
                           "units_listed": units, "listings": 6, "snapshots": 4, "outliers_removed": 0,
                           "sources": "blizzard_api", "confidence": 0.8, "computed_at": NOW})


def test_dips_list_moves_a_slow_decline_out_and_keeps_a_v_dip():
    repo = SQLiteRepository()
    repo.upsert_market(HERE)
    STEADY, SLOW = 9_800_001, 9_800_002
    for d in range(24, 0, -1):
        _day(repo, STEADY, TODAY - d, 1000 + (d % 3) * 10)
        # flat for two weeks, then -1% a day for 10 days: -9.6% in all, about -11% on the 30-day line fit,
        # which the -15% rule alone lets through
        _day(repo, SLOW, TODAY - d, round(1000 * 0.99 ** max(0, 11 - d)) + (d % 2))
    _day(repo, STEADY, TODAY, 700, units=60)        # a sudden drop today on a flat history: a dip
    _day(repo, SLOW, TODAY, 600)                    # today's drop on top of the slow fall
    repo.commit()
    out = watch.dips(repo, HistoryService(repo), M, NOW, cut=0.05)
    assert [x["item_key"] for x in out["items"]] == [str(STEADY)]
    assert out["items"][0]["slow_decline"]["declining"] is False and not out["items"][0]["structural_decline"]
    dec = out["declining"][0]
    assert dec["item_key"] == str(SLOW) and dec["structural_decline"] and dec["slow_decline"]["declining"]
    assert dec["trend_30d"] > watch.DECLINE_30D                     # the kept -15% rule did not fire
    assert "slow steady fall" in dec["decline_why"][0]
    one = watch.item_slow_decline(repo, M, str(SLOW), NOW)
    assert one["declining"] and one["days"] == watch.SLOW_WINDOW
    assert watch.item_slow_decline(repo, M, str(STEADY), NOW)["declining"] is False
    assert watch.item_slow_decline(repo, M, "9800099", NOW) is None

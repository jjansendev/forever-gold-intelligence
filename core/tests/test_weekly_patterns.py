"""Weekly price patterns (market/patterns.py, services/patterns.py): a planted weekday / hour-of-week effect is
found with the right buy and sell windows and size; pure noise, a one-off spike and a steady trend are not
reported; too few weeks says "not enough weeks"; the AH cut is taken off the spread."""
import datetime as dt
import random

import pytest

from goldintel.db.repository import SQLiteRepository
from goldintel.market import patterns as P
from goldintel.markets import canonical_market
from goldintel.services import Services
from goldintel.services import patterns as SP

DAY = 86_400_000
HOUR = 3_600_000
M = "forever.us.pvp.horde"
MONDAY = 20731                      # an epoch day that is a Monday (2026-10-05)
NOW = (MONDAY + 7 * 9) * DAY + 12 * HOUR     # 9 weeks later, noon UTC


def test_calendar_helpers():
    assert dt.date(1970, 1, 1) + dt.timedelta(days=MONDAY) == dt.date(2026, 10, 5)
    assert dt.date(2026, 10, 5).weekday() == 0 == P.day_weekday(MONDAY)
    assert P.day_week(MONDAY) == P.day_week(MONDAY + 6) != P.day_week(MONDAY + 7)
    assert P.bucket_label(4 * 4 + 3, 6) == "Fri 18:00-24:00"


def _daily(weeks: int, effect: dict[int, float], *, noise=0.02, seed=1, base=10_000.0, trend=0.0,
           spikes: dict[int, float] | None = None) -> list[tuple[int, float]]:
    rng = random.Random(seed)
    out = []
    for i in range(weeks * 7):
        d = MONDAY + i
        v = base * (1 + trend) ** i * (1 + effect.get(P.day_weekday(d), 0.0)) * (1 + rng.gauss(0, noise))
        v *= 1 + (spikes or {}).get(i, 0.0)
        out.append((d, v))
    return out


def test_planted_weekday_pattern_found_with_size_and_cut():
    series = _daily(8, {1: -0.08, 5: 0.12})          # cheap Tuesdays, dear Saturdays
    st = P.profile_stats(P.daily_cells(series), cut=0.05)
    assert st["reliable"] and st["p"] <= P.P_LIMIT
    pat = st["pattern"]
    assert (pat["buy_window"], pat["sell_window"]) == ("Tue", "Sat")
    assert pat["spread"] == pytest.approx(1.12 / 0.92 - 1, abs=0.04)
    # net after the 5% faction cut, on the same bucket levels
    assert pat["net_after_cut"] == pytest.approx((1 + pat["sell_rel"]) * 0.95 / (1 + pat["buy_rel"]) - 1, abs=1e-3)
    assert pat["net_after_cut"] < pat["spread"]
    assert pat["spread_ci90"][0] > 0 and pat["net_ci90"][0] > 0 and pat["profitable_after_cut"]
    assert pat["evidence"] == "observed pattern" and pat["weeks"] >= P.STRONG_WEEKS
    assert pat["hold_days"] == 4 and pat["deposit"] is None and "not confirmed" in pat["deposit_note"]


def test_neutral_cut_can_eat_a_small_pattern():
    series = _daily(10, {1: -0.04, 5: 0.05}, noise=0.005)
    st = P.profile_stats(P.daily_cells(series), cut=0.15)
    assert st["reliable"]
    assert st["pattern"]["net_after_cut"] < 0 and not st["pattern"]["profitable_after_cut"]


def test_pure_noise_is_not_a_pattern():
    hits = sum(P.profile_stats(P.daily_cells(_daily(8, {}, seed=s, noise=0.04)), cut=0.05)["reliable"]
               for s in range(20))
    assert hits <= 1                                  # p <= 0.01 plus the interval: about 0-1 in 20 by chance


def test_one_off_spike_is_rejected():
    # one Wednesday at +80% (a single event), otherwise noise: the per-week median and the test reject it
    st = P.profile_stats(P.daily_cells(_daily(8, {}, seed=3, spikes={16: 0.8})), cut=0.05)
    assert not st["reliable"] and st["pattern"] is None


def test_steady_trend_is_not_a_weekday_effect():
    st = P.profile_stats(P.daily_cells(_daily(8, {}, seed=5, trend=0.02, noise=0.01)), cut=0.05)
    assert not st["reliable"]


def test_two_weeks_is_not_enough():
    st = P.profile_stats(P.daily_cells(_daily(2, {1: -0.2, 5: 0.3})), cut=0.05)
    assert st["status"] == "not_enough_weeks" and st["pattern"] is None and "not enough weeks" in st["verdict"]


def test_three_weeks_behind_the_pattern_is_an_estimate():
    # 5 weeks of data, but the Tuesdays and Saturdays of the last two weeks are missing: 3 weeks behind each side
    s = [x for x in _daily(5, {1: -0.10, 5: 0.15}, noise=0.005)
         if not (P.day_weekday(x[0]) in (1, 5) and x[0] - MONDAY >= 21)]
    st = P.profile_stats(P.daily_cells(s), cut=0.05)
    assert st["reliable"] and st["pattern"]["weeks"] == 3 and st["pattern"]["evidence"] == "estimate"
    # with 4+ weeks on both sides it is an observed pattern
    st4 = P.profile_stats(P.daily_cells(_daily(4, {1: -0.10, 5: 0.15}, noise=0.005)), cut=0.05)
    assert st4["reliable"] and st4["pattern"]["evidence"] == "observed pattern"


def _hourly(weeks: int, effect, *, noise=0.02, seed=2) -> list[tuple[int, float]]:
    rng = random.Random(seed)
    h0 = MONDAY * 24
    out = []
    for h in range(h0, h0 + weeks * 7 * 24):
        d = dt.datetime.fromtimestamp(h * 3600, dt.timezone.utc)
        out.append((h, 5000 * (1 + effect(d.weekday(), d.hour)) * (1 + rng.gauss(0, noise))))
    return out


def test_planted_hour_of_week_pattern():
    pts = _hourly(5, lambda wd, hr: 0.15 if (wd == 4 and hr >= 18) else (-0.06 if (wd == 1 and hr < 6) else 0.0))
    st = P.profile_stats(P.hourly_cells(pts, dt.timezone.utc, 6), cut=0.05, block_hours=6)
    assert st["reliable"]
    assert st["pattern"]["buy_window"] == "Tue 00:00-06:00" and st["pattern"]["sell_window"] == "Fri 18:00-24:00"


def test_hourly_noise_is_not_a_pattern():
    st = P.profile_stats(P.hourly_cells(_hourly(5, lambda wd, hr: 0.0, seed=9), dt.timezone.utc, 6),
                         cut=0.05, block_hours=6)
    assert not st["reliable"]


# ── services ─────────────────────────────────────────────────────────────────
def _repo(days_by_item: dict[str, list[tuple[int, float]]]):
    repo = SQLiteRepository()
    repo.upsert_market(canonical_market("us", "pvp", "horde"))
    for k, series in days_by_item.items():
        for d, v in series:
            repo.conn.execute(
                "INSERT INTO price_daily (market_id, item_key, day, market_value, median_unit, units_listed, listings, "
                "snapshots, outliers_removed, sources, confidence, computed_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (M, k, d, round(v), round(v), 200, 20, 24, 0, "blizzard_api", 0.9, (d + 1) * DAY))
    repo.commit()
    return repo


def test_item_profile_and_house_list_find_the_planted_item_only():
    repo = _repo({"2589": _daily(9, {1: -0.08, 5: 0.12}), "2592": _daily(9, {}, seed=11)})
    svc = Services(repo, clock=lambda: NOW)
    p = SP.item_weekly_profile(svc, M, "2589")
    assert p["status"] == "ok" and p["cut"] == 0.05 and p["history"]["daily_days"] >= 60
    best = p["best"]
    assert best["view"] == "day_of_week" and best["buy_window"] == "Tue" and best["evidence"] == "observed pattern"
    assert best["typical"]["buy_unit"] < best["typical"]["sell_unit"]
    assert best["typical"]["net_unit"] == round(best["typical"]["sell_unit"] * 0.95) - best["typical"]["buy_unit"]
    assert best["conf"] and best["age"] is not None and "estimate" in best["flags"]
    assert p["hour_of_week"]["status"] == "not_enough_weeks"         # no hourly data at all
    assert SP.item_weekly_profile(svc, M, "2592")["status"] == "no_pattern"
    h = SP.house_weekly_patterns(svc, M)
    assert h["status"] == "ok" and [r["item_key"] for r in h["patterns"]] == ["2589"]
    assert h["tested"] >= 2 and h["permutation_tested"] >= 1
    assert h["expected_false_positives"] == pytest.approx(h["permutation_tested"] * P.P_LIMIT, abs=0.05)


def test_two_weeks_of_history_says_not_enough_weeks():
    repo = _repo({"2589": _daily(2, {1: -0.3, 5: 0.4})})
    svc = Services(repo, clock=lambda: (MONDAY + 14) * DAY + HOUR)
    h = SP.house_weekly_patterns(svc, M)
    assert h["status"] == "not_enough_weeks" and h["patterns"] == [] and "not enough weeks" in h["note"]
    assert h["history"]["daily_days"] == 14
    p = SP.item_weekly_profile(svc, M, "2589")
    assert p["status"] == "not_enough_weeks" and p["best"] is None
    assert SP.item_weekly_profile(svc, M, "999")["status"] == "no_data"

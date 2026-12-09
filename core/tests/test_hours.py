"""Hour-of-day profile (market/hours.py): import-time hourly rollup, local-time bucketing (with daylight
saving), noise giving "no reliable hour pattern", real patterns found with the right size, sales spread
over hours, pruning, and the two API endpoints."""
import datetime as dt
import json
import math
import random
from zoneinfo import ZoneInfo

import pytest

from goldintel.api.server import App
from goldintel.db.repository import SQLiteRepository
from goldintel.ingest.service import IngestService
from goldintel.market import hours
from goldintel.market.stats import Listing, snapshot_stats
from goldintel.markets import canonical_market

H = 3_600_000
DAY = 86_400_000
M = "forever.us.pvp.horde"
try:
    TORONTO = ZoneInfo("America/Toronto")
except Exception:  # noqa: BLE001 - Windows without the tzdata package: no IANA zone database
    TORONTO = None
# These tests bucket by a real DST zone. Without zone data (Windows without `tzdata`) they skip rather than
# breaking collection; the Windows build installs and bundles tzdata (windows/requirements-build.in).
pytestmark = pytest.mark.skipif(TORONTO is None, reason="no IANA time-zone data (pip install tzdata)")
# 2026-11-28 18:00 UTC (after Toronto's 1 Nov switch back to standard time, UTC-5)
NOW = int(dt.datetime(2026, 11, 28, 18, tzinfo=dt.timezone.utc).timestamp() * 1000)


def _repo():
    repo = SQLiteRepository()
    repo.upsert_market(canonical_market("us", "pvp", "horde"))
    return repo


def _snap(auctions):
    return json.dumps({"auctions": [{"id": i, "item": {"id": it}, "quantity": q, "unit_price": u, "time_left": "LONG"}
                                    for i, (it, q, u) in auctions]}).encode()


# ── rollup at import ──────────────────────────────────────────────────────────
def test_rollup_slots_match_snapshot_stats_and_merge_within_the_hour():
    repo = _repo()
    ing = IngestService(repo, clock=lambda: NOW)
    t0 = (NOW // DAY) * DAY + 5 * H + 60_000                  # 05:01 UTC
    a1 = [(1, (2589, 10, 100)), (2, (2589, 5, 120)), (3, (2589, 20, 130)), (4, (2589, 1, 400)),
          (5, (774, 1, 5000)), (6, (774, 1, 5100))]           # 774: only 2 units / 2 listings -> too thin
    a2 = [(1, (2589, 10, 100)), (2, (2589, 5, 120)), (7, (2589, 20, 90))]
    a3 = [(8, (2589, 30, 200)), (9, (2589, 30, 210)), (10, (2589, 30, 220))]
    r1 = ing.import_bytes("blizzard_api", _snap(a1), market_id=M, observed_at=t0, scope="all")
    ing.import_bytes("blizzard_api", _snap(a2), market_id=M, observed_at=t0 + 30 * 60_000, scope="all")
    ing.import_bytes("blizzard_api", _snap(a3), market_id=M, observed_at=t0 + 2 * H, scope="all")
    mv = lambda a: snapshot_stats([Listing(u, q, 1) for _, (it, q, u) in a if it == 2589]).market_value
    rows = hours.load_rows(repo, M, ["2589", "774"], NOW // DAY, NOW // DAY)
    assert "774" not in rows
    by = {h % 24: (m, u, n) for h, m, u, n, s, c in rows["2589"] if n}
    assert set(by) == {5, 7}
    assert by[5][2] == 2 and by[5][0] == round((mv(a1) + mv(a2)) / 2) and by[5][1] == round((36 + 35) / 2)
    assert by[7] == (mv(a3), 90, 1)
    # once per batch: running it again changes nothing
    assert hours.record_batch(repo, r1.batch_id) == "done"
    assert hours.load_rows(repo, M, ["2589"], NOW // DAY, NOW // DAY)["2589"] == rows["2589"]
    # sales: pairs 05:01-05:31 and 05:31-07:01 cover 59 min of hour 5, all of hour 6, 1 min of hour 7
    cover = {h % 24: c for h, m, u, n, s, c in rows["2589"]}
    assert cover == {5: 59, 6: 60, 7: 1}


def test_partial_scans_are_not_folded_in():
    repo = _repo()
    ing = IngestService(repo, clock=lambda: NOW)
    r = ing.import_bytes("blizzard_api", _snap([(i, (2589, 10, 100)) for i in range(5)]), market_id=M,
                         observed_at=NOW - H, complete=False)
    assert hours.load_rows(repo, M, ["2589"], 0, NOW // DAY) == {}
    assert hours.record_batch(repo, r.batch_id) == "done"


def test_spread_splits_a_pair_over_hours_and_midnight():
    t_a = 10 * DAY - 30 * 60_000                              # 23:30 the day before
    parts = hours._spread(t_a, t_a + 90 * 60_000)             # to 01:00
    assert [(d, s, m) for d, s, _, m in parts] == [(9, 23, 30), (10, 0, 60)]
    assert math.isclose(sum(p[2] for p in parts), 1.0)


def test_sales_spread_into_existing_rows_only():
    repo = _repo()
    day = NOW // DAY
    z = [0] * 24
    repo.conn.execute("INSERT INTO price_hourly (market_id, day, item_key, mv, units, snaps) VALUES (?,?,?,?,?,?)",
                      (M, day, "2589", hours._I.pack(*z), hours._U.pack(*z), hours._B.pack(*z)))
    repo.conn.execute("INSERT INTO price_hourly_batch (batch_id, sales) VALUES (7, 0)")
    t_a = day * DAY + 10 * H + 30 * 60_000
    n = hours.add_pair_sales(repo, M, 7, t_a, t_a + H, {"2589": [6.0] + [0] * 12, "774": [3.0] + [0] * 12})
    assert n == 1
    r = repo.one("SELECT sales, cover FROM price_hourly WHERE item_key='2589'")
    s, c = hours._F.unpack(r["sales"]), hours._H.unpack(r["cover"])
    assert s[10] == pytest.approx(3.0) and s[11] == pytest.approx(3.0) and c[10] == 30 and c[11] == 30
    assert hours.add_pair_sales(repo, M, 7, t_a, t_a + H, {"2589": [6.0] + [0] * 12}) == 0   # done once
    assert repo.one("SELECT COUNT(*) n FROM price_hourly WHERE item_key='774'")["n"] == 0


# ── synthetic hourly rows for the profile ────────────────────────────────────
def _fill(repo, item, price_at, units_at=lambda t: 50, days=30, every_h=1, seed=0, skip=0.0, sales_at=None):
    """Write price_hourly rows directly: price_at(datetime UTC) -> copper."""
    r = random.Random(seed)
    rows = {}
    end = NOW // H
    for h in range(end - days * 24, end + 1, every_h):
        if r.random() < skip:
            continue
        t = dt.datetime.fromtimestamp(h * 3600, dt.timezone.utc)
        d, s = divmod(h, 24)
        e = rows.setdefault(d, [[0] * 24, [0] * 24, [0] * 24, [0.0] * 24, [0] * 24])
        e[0][s], e[1][s], e[2][s] = max(1, round(price_at(t, r))), max(0, round(units_at(t))), 1
        if sales_at:
            e[3][s], e[4][s] = sales_at(t, r), 60
    for d, (m, u, n, sa, c) in rows.items():
        repo.conn.execute("INSERT OR REPLACE INTO price_hourly VALUES (?,?,?,?,?,?,?,?)",
                          (M, d, item, hours._I.pack(*m), hours._U.pack(*u), hours._B.pack(*n),
                           hours._F.pack(*sa) if sales_at else None, hours._H.pack(*c) if sales_at else None))
    repo.conn.commit()


def _local_hour(t):
    return t.astimezone(TORONTO).hour


@pytest.mark.parametrize("seed", [1, 2, 3, 5])
def test_pure_noise_gives_no_pattern(seed):
    repo = _repo()
    _fill(repo, "2589", lambda t, r: 1000 * math.exp(r.gauss(0, 0.05)), units_at=lambda t: 50, seed=seed)
    p = hours.item_profile(repo, M, "2589", NOW, tz_name="America/Toronto")
    assert p["available"] and p["days"] >= 29
    assert not p["price"]["reliable"] and p["price"]["verdict"].startswith("no reliable hour pattern")
    assert p["best"]["buy"] is None and p["best"]["sell"] is None
    assert p["price"]["p"] > hours.P_LIMIT


def test_noise_false_alarm_rate_is_low():
    """Across 40 noisy items with no hour effect, the strict test flags at most 2 (it's set for 1 in 100)."""
    flagged = 0
    for seed in range(200, 240):
        repo = _repo()
        _fill(repo, "2589", lambda t, r: 1000 * math.exp(r.gauss(0, 0.08)), seed=seed, days=14)
        flagged += hours.item_profile(repo, M, "2589", NOW, tz_name="America/Toronto", days=14)["price"]["reliable"]
    assert flagged <= 2


def test_trend_alone_is_not_an_hour_pattern():
    """Price doubling over the month: comparing each hour with its own day's median removes it."""
    repo = _repo()
    _fill(repo, "2589", lambda t, r: 1000 * 2 ** ((t.timestamp() * 1000 - (NOW - 30 * DAY)) / (30 * DAY)) * math.exp(r.gauss(0, 0.01)), seed=9)
    p = hours.item_profile(repo, M, "2589", NOW, tz_name="America/Toronto")
    assert not p["price"]["reliable"]


def test_local_hour_pattern_found_with_its_size_in_toronto_time():
    """Cheap 8% at 20:00 Toronto time, dear 6% at 09:00, across the 1 Nov DST change."""
    repo = _repo()
    eff = {20: -0.08, 9: 0.06}
    _fill(repo, "2589", lambda t, r: 1000 * (1 + eff.get(_local_hour(t), 0)) * math.exp(r.gauss(0, 0.02)),
          units_at=lambda t: 80 if _local_hour(t) == 20 else 40, seed=3)
    p = hours.item_profile(repo, M, "2589", NOW, tz_name="America/Toronto", days=30)
    assert p["tz"] == "America/Toronto"
    assert p["price"]["reliable"] and p["price"]["p"] <= hours.P_LIMIT
    assert p["best"]["buy"]["hour"] == 20 and p["best"]["sell"]["hour"] == 9
    assert p["best"]["buy"]["rel"] == pytest.approx(-0.08, abs=0.02)
    assert p["best"]["sell"]["rel"] == pytest.approx(0.06, abs=0.02)
    assert p["best"]["buy"]["days"] >= 28 and p["best"]["buy"]["snapshots"] >= 28
    assert p["best"]["most_supply"]["hour"] == 20
    assert p["price"]["confidence"] == "high"
    assert p["units_by_hour"][20] == 80
    # The same data in UTC: the dip is at 01:00 UTC (20:00 EST) for most of the month
    u = hours.item_profile(repo, M, "2589", NOW, tz_name="UTC")
    assert u["best"]["buy"]["hour"] in (0, 1)
    # Fixed offset (no zone name): -300 minutes = EST, matches since the 1 Nov switch
    f = hours.item_profile(repo, M, "2589", NOW, tz_offset=-300, days=21)
    assert f["tz"] == "UTC-05:00" and f["best"]["buy"]["hour"] == 20


def test_dst_change_kept_by_zone_name_not_by_fixed_offset():
    """Before 1 Nov Toronto is UTC-4: with the zone name every day's 20:00 lands in bucket 20; a fixed
    -300 offset puts October's dips at 19:00 and blurs the bucket."""
    repo = _repo()
    _fill(repo, "2589", lambda t, r: 1000 * (0.85 if _local_hour(t) == 20 else 1.0) * math.exp(r.gauss(0, 0.005)), seed=4)
    z = hours.item_profile(repo, M, "2589", NOW, tz_name="America/Toronto")
    f = hours.item_profile(repo, M, "2589", NOW, tz_offset=-300)
    assert z["price"]["buckets"][20]["rel"] == pytest.approx(-0.15, abs=0.01)
    assert z["price"]["buckets"][19]["rel"] == pytest.approx(0.0, abs=0.01)
    assert f["price"]["buckets"][19]["rel"] < -0.01        # October's dips, an hour early in fixed EST


def test_tz_fallbacks():
    assert hours.tz_from("Not/AZone", None)[1] == "UTC"
    assert hours.tz_from("Not/AZone", 330)[1] == "UTC+05:30"
    assert hours.tz_from(None, None)[1] == "UTC"


def test_too_little_data_says_so():
    repo = _repo()
    _fill(repo, "2589", lambda t, r: 1000 * (0.8 if t.hour == 3 else 1), days=3)
    p = hours.item_profile(repo, M, "2589", NOW, tz_name="UTC")
    assert not p["available"] and "needs 5+ days" in p["note"]
    assert p["best"]["buy"] is None
    empty = hours.item_profile(repo, M, "999", NOW, tz_name="UTC")
    assert empty["days"] == 0 and empty["snapshots"] == 0 and not empty["available"]


def test_sparse_snapshots_still_count_over_a_month():
    """The shared data comes every few hours, not hourly: 5 a day at drifting times is enough over 30 days."""
    repo = _repo()
    _fill(repo, "2589", lambda t, r: 1000 * (0.9 if _local_hour(t) in (2, 3) else 1) * math.exp(r.gauss(0, 0.01)),
          every_h=5, seed=5)
    p = hours.item_profile(repo, M, "2589", NOW, tz_name="America/Toronto")
    assert p["available"] and p["price"]["reliable"] and p["best"]["buy"]["hour"] in (2, 3)


def test_sales_by_hour_pattern():
    repo = _repo()
    _fill(repo, "2589", lambda t, r: 1000 * math.exp(r.gauss(0, 0.03)),
          sales_at=lambda t, r: r.choice([4, 5, 6]) * (3 if 18 <= _local_hour(t) <= 21 else 1), seed=6)
    p = hours.item_profile(repo, M, "2589", NOW, tz_name="America/Toronto")
    assert p["sales"]["reliable"] and 18 <= p["best"]["busiest"]["hour"] <= 21
    assert p["best"]["busiest"]["rel"] > 0.5
    assert not p["price"]["reliable"]


def test_house_profile_weights_items_by_units_and_caps_them():
    repo = _repo()
    for i in range(30):                                       # 30 items, all cheaper at 06:00 local
        _fill(repo, str(1000 + i), lambda t, r: 500 * (0.95 if _local_hour(t) == 6 else 1) * math.exp(r.gauss(0, 0.03)),
              units_at=lambda t: 20, seed=100 + i, days=14)
    _fill(repo, "9999", lambda t, r: 500 * (0.5 if _local_hour(t) == 15 else 1),   # one huge item, odd hour
          units_at=lambda t: 50000, days=14)
    p = hours.house_profile(repo, M, NOW, tz_name="America/Toronto", days=14)
    assert p["items"] == 31 and p["available"]
    assert p["price"]["reliable"] and p["best"]["buy"]["hour"] in (6, 15)
    assert p["price"]["buckets"][6]["rel"] < -0.03           # the 5% cap keeps the 30 small items' dip visible
    assert "units listed" in p["basis"]


def test_prune_keeps_31_days():
    repo = _repo()
    _fill(repo, "2589", lambda t, r: 1000, days=40)
    today = NOW // DAY
    hours.prune(repo, today)
    assert repo.one("SELECT MIN(day) d FROM price_hourly")["d"] == today - hours.KEEP_DAYS


def test_api_endpoints(tmp_path):
    db = str(tmp_path / "h.db")
    repo = SQLiteRepository(db)
    repo.upsert_market(canonical_market("us", "pvp", "horde"))
    _fill(repo, "2589", lambda t, r: 1000 * (0.9 if _local_hour(t) == 4 else 1) * math.exp(r.gauss(0, 0.01)), seed=8)
    repo.close()
    app = App(db, clock=lambda: NOW)
    d = app.dispatch("GET", "/api/items/2589/hours", {"market": M, "tz": "America/Toronto", "tzoffset": "-300"}, b"")
    assert d["best"]["buy"]["hour"] == 4 and len(d["price"]["buckets"]) == 24 and "days" in d["basis"]
    w = app.dispatch("GET", "/api/hours", {"market": M, "tz": "America/Toronto"}, b"")
    assert w["items"] == 1 and w["best"]["buy"]["hour"] == 4
    from goldintel.api.server import ApiError
    with pytest.raises(ApiError):
        app.dispatch("GET", "/api/hours", {"market": M, "tz": "x;drop"}, b"")
    with pytest.raises(ApiError):
        app.dispatch("GET", "/api/hours", {"market": M, "days": "90"}, b"")


# ── hourly series for the candle chart ───────────────────────────────────────
def test_item_hourly_points_are_the_stored_values_with_gaps():
    repo = _repo()
    end = NOW // H
    _fill(repo, "2589", lambda t, r: 1000 + t.hour, units_at=lambda t: 40 + t.hour, days=10, every_h=3)
    out = hours.item_hourly(repo, M, "2589", NOW, days=2)
    pts = out["points"]
    assert out["window_days"] == 2 and out["hours_possible"] == 48 and out["hours"] == len(pts) == 16
    assert pts == sorted(pts) and all(p[0] % H == 0 for p in pts)
    assert pts[-1][0] == end * H and pts[0][0] > NOW - 48 * H            # only the window, newest hour included
    assert all((b[0] - a[0]) == 3 * H for a, b in zip(pts, pts[1:]))      # hours without a snapshot: no point
    for t, mv, units, n in pts:                                           # exactly what was stored, integer copper
        hh = dt.datetime.fromtimestamp(t / 1000, dt.timezone.utc).hour
        assert (mv, units, n) == (1000 + hh, 40 + hh, 1) and isinstance(mv, int)
    assert out["first_at"] == pts[0][0] and out["last_at"] == pts[-1][0]


def test_item_hourly_empty_and_clamped():
    repo = _repo()
    out = hours.item_hourly(repo, M, "999999", NOW, days=500)
    assert out["points"] == [] and out["hours"] == 0 and out["first_at"] is None
    assert out["window_days"] == hours.KEEP_DAYS


def test_item_hourly_ignores_sales_only_slots_and_the_future():
    repo = _repo()
    end = NOW // H
    d, s_ = divmod(end, 24)
    m, u, n, sa, c = [0] * 24, [0] * 24, [0] * 24, [0.0] * 24, [0] * 24
    m[s_], u[s_], n[s_] = 500, 9, 2
    if s_ > 0:
        sa[s_ - 1], c[s_ - 1] = 3.0, 60                                   # sales cover but no snapshot that hour
    if s_ < 23:
        m[s_ + 1], u[s_ + 1], n[s_ + 1] = 777, 1, 1                       # a slot after `now` (clock skew): not shown
    repo.conn.execute("INSERT OR REPLACE INTO price_hourly VALUES (?,?,?,?,?,?,?,?)",
                      (M, d, "774", hours._I.pack(*m), hours._U.pack(*u), hours._B.pack(*n), hours._F.pack(*sa), hours._H.pack(*c)))
    repo.conn.commit()
    assert hours.item_hourly(repo, M, "774", NOW, days=1)["points"] == [[end * H, 500, 9, 2]]

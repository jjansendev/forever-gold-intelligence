"""Weekly price patterns: does an item recur cheaper on some days (or hours) of the week and dearer on others?

Two views, each from data the app already keeps:
  day of week   price_daily (one market value per UTC day; kept for months on the houses you trade on)
  hour of week  price_hourly (one market value per UTC hour from complete Blizzard snapshots; market/hours.py
                keeps the last KEEP_DAYS = 31 days, so at most 4 whole weeks), grouped into blocks of
                `block_hours` (6 h by default: 28 buckets per week) in the time zone you choose

Method (robust, and tested against noise):
  1. Baseline: every value is compared with the median of the item's values in the 7 days centred on it
     (3 days either side for daily data, 84 hours either side for hourly data). A centred 7-day window holds
     every weekday once, so a trend over the month, or a one-off crash, does not show up as a weekday effect.
     deviation = value / baseline - 1. A value needs 5+ days (daily) or 24+ hours (hourly) in its window,
     with data on both sides.
  2. Per bucket (weekday, or weekday x hour block) and calendar week: the median deviation in that week. The
     WEEK is the unit of evidence: 40 hours of one Tuesday are one observation, not forty.
  3. Bucket level = the median over weeks. A bucket counts only with MIN_WEEKS+ weeks behind it.
  4. The candidate pattern: buy in the lowest eligible bucket, sell in the highest.
     spread = (1 + high) / (1 + low) - 1;   net after cut = (1 + high) x (1 - AH cut) / (1 + low) - 1.
  5. Noise test (permutation): the bucket labels are shuffled WITHIN each week (PERMUTATIONS shuffles) and the
     observed best-to-worst range must beat the shuffled ranges with p <= P_LIMIT. Shuffling within weeks keeps
     each week's level, and taking the range of the shuffled medians repeats the "pick the extremes" step, so
     the test accounts for having chosen the best and worst bucket after looking.
  6. Interval (by-week bootstrap): whole weeks are resampled with replacement (BOOT_REPS times) and the spread
     and the net after cut of the two chosen buckets recomputed: a 90% interval. It is conditional on the chosen
     buckets (it is the size of the effect, the permutation test is whether there is one).
  A pattern is reported when p <= P_LIMIT, the spread is >= MIN_SPREAD and the spread's interval is above 0.
  Evidence class: "observed pattern" when both buckets rest on STRONG_WEEKS+ weeks, else "estimate".

Fees: a buy-low / sell-high trade within the week pays the AH cut on the sale, so every pattern also states
the spread after the cut. The listing deposit is NOT included (it depends on the item's vendor price and the
listing duration, and Forever's deposit formula is not confirmed): it is reported as missing with that reason.
Nothing here is a guarantee: a past weekly rhythm can stop at any time (a patch, a new farm, a raid reset change).
"""
from __future__ import annotations

import datetime as _dt
import random
from bisect import bisect_left, bisect_right
from collections import defaultdict
from statistics import median

DAY_MS = 86_400_000
HOUR_MS = 3_600_000
WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")

MIN_WEEKS = 3                 # weeks behind a bucket before it can be the buy or the sell side
STRONG_WEEKS = 4              # "observed pattern" needs this many weeks in both buckets; fewer -> "estimate"
PERMUTATIONS = 199
P_LIMIT = 0.01                # strict: a house list tests hundreds of items (the count is reported)
BOOT_REPS = 400
CI_Q = (0.05, 0.95)           # the 90% interval's quantiles
MIN_SPREAD = 0.02             # under 2% best-to-worst nobody can time it (and the 5% cut eats it)
DAILY_HALF = 3                # days either side in the centred 7-day baseline
DAILY_MIN_POINTS = 5          # values in that window (and 1+ on each side)
HOURLY_HALF_H = 84            # hours either side (7 days centred)
HOURLY_MIN_POINTS = 24        # values in that window
HOURLY_MIN_SIDE = 8           # ... on each side


# ── calendar helpers ───────────────────────────────────────────────────────────
def day_weekday(day: int) -> int:
    """Monday = 0 for a UTC epoch day (1970-01-01 was a Thursday)."""
    return (day + 3) % 7


def day_week(day: int) -> int:
    """A week number (Monday to Sunday, UTC) for an epoch day."""
    return (day + 3) // 7


def bucket_label(bucket: int, block_hours: int | None) -> str:
    if not block_hours:
        return WEEKDAYS[bucket]
    per = 24 // block_hours
    d, b = divmod(bucket, per)
    return f"{WEEKDAYS[d]} {b * block_hours:02d}:00-{(b + 1) * block_hours:02d}:00"


def n_buckets(block_hours: int | None) -> int:
    return 7 if not block_hours else 7 * (24 // block_hours)


# ── deviations from the centred 7-day baseline ─────────────────────────────────
def daily_cells(series: list[tuple[int, float]]) -> list[tuple[int, int, float]]:
    """[(week, weekday, deviation)] from [(epoch day, value)]: each day against the median of the 7 days
    centred on it (DAILY_MIN_POINTS+ values, 1+ on each side). Days without a positive value are skipped."""
    vals = {int(d): float(v) for d, v in series if v is not None and v > 0}
    out = []
    for d, v in sorted(vals.items()):
        before = [vals[x] for x in range(d - DAILY_HALF, d) if x in vals]
        after = [vals[x] for x in range(d + 1, d + DAILY_HALF + 1) if x in vals]
        if not before or not after or len(before) + len(after) + 1 < DAILY_MIN_POINTS:
            continue
        base = median(before + [v] + after)
        if base > 0:
            out.append((day_week(d), day_weekday(d), v / base - 1))
    return out


def hourly_cells(points: list[tuple[int, float]], tz, block_hours: int) -> list[tuple[int, int, float]]:
    """[(week, bucket, deviation)] from [(epoch hour, value)]: each hour against the median of the hours within
    84 h either side (HOURLY_MIN_POINTS+ values, HOURLY_MIN_SIDE+ on each side); bucket = local weekday x
    block of `block_hours` hours; week = the local Monday's date."""
    if 24 % block_hours:
        raise ValueError("block_hours must divide 24")
    pts = sorted((int(h), float(v)) for h, v in points if v is not None and v > 0)
    hs = [p[0] for p in pts]
    per = 24 // block_hours
    out = []
    for i, (h, v) in enumerate(pts):
        j0, j1 = bisect_left(hs, h - HOURLY_HALF_H), bisect_right(hs, h + HOURLY_HALF_H)
        if i - j0 < HOURLY_MIN_SIDE or j1 - 1 - i < HOURLY_MIN_SIDE or j1 - j0 < HOURLY_MIN_POINTS:
            continue
        base = median(p[1] for p in pts[j0:j1])
        if base <= 0:
            continue
        loc = _dt.datetime.fromtimestamp(h * 3600, tz)
        wd = loc.weekday()
        out.append((loc.toordinal() - wd, wd * per + loc.hour // block_hours, v / base - 1))
    return out


# ── statistics ────────────────────────────────────────────────────────────────
def week_matrix(cells: list[tuple[int, int, float]]) -> dict[int, dict[int, float]]:
    """{week: {bucket: median deviation that week}}: the week is the unit of evidence."""
    acc: dict[int, dict[int, list[float]]] = defaultdict(lambda: defaultdict(list))
    for w, b, v in cells:
        acc[w][b].append(v)
    return {w: {b: median(vs) for b, vs in bs.items()} for w, bs in acc.items()}


def _levels(mat: dict[int, dict[int, float]], nb: int) -> tuple[list[float | None], list[int]]:
    per: list[list[float]] = [[] for _ in range(nb)]
    for bs in mat.values():
        for b, v in bs.items():
            per[b].append(v)
    return [median(x) if x else None for x in per], [len(x) for x in per]


def _range(mat_rows: list[list[tuple[int, float]]], eligible: list[int], nb: int) -> float:
    per: list[list[float]] = [[] for _ in range(nb)]
    for row in mat_rows:
        for b, v in row:
            per[b].append(v)
    ms = [median(per[b]) for b in eligible if per[b]]
    return max(ms) - min(ms) if len(ms) >= 2 else 0.0


def _pct(xs: list[float], q: float) -> float:
    xs = sorted(xs)
    k = (len(xs) - 1) * q
    lo, hi = int(k), min(int(k) + 1, len(xs) - 1)
    return xs[lo] + (xs[hi] - xs[lo]) * (k - lo)


def profile_stats(cells: list[tuple[int, int, float]], *, cut: float, block_hours: int | None = None,
                  min_weeks: int = MIN_WEEKS, strong_weeks: int = STRONG_WEEKS, perms: int = PERMUTATIONS,
                  p_limit: float = P_LIMIT, boot: int = BOOT_REPS, min_spread: float = MIN_SPREAD,
                  seed: int = 7) -> dict:
    """One weekly profile: every bucket's level (median deviation over weeks) and weeks, and the buy-low / sell-high
    pattern when it beats noise (see the module docstring). Deterministic (fixed seeds)."""
    nb = n_buckets(block_hours)
    mat = week_matrix(cells)
    levels, weeks = _levels(mat, nb)
    buckets = [{"bucket": b, "label": bucket_label(b, block_hours),
                "rel": None if lv is None else round(lv, 4), "weeks": weeks[b]} for b, lv in enumerate(levels)]
    eligible = [b for b in range(nb) if levels[b] is not None and weeks[b] >= min_weeks]
    out: dict = {"buckets": buckets, "weeks": len(mat), "max_bucket_weeks": max(weeks) if weeks else 0,
                 "eligible_buckets": len(eligible), "pattern": None, "p": None, "reliable": False,
                 "test": f"permutation of bucket labels within each week ({perms} shuffles), p <= {p_limit}; "
                         f"90% interval from a by-week bootstrap ({boot} resamples)"}
    if len(eligible) < 2:
        out["status"] = "not_enough_weeks"
        out["verdict"] = (f"not enough weeks: a bucket needs {min_weeks}+ weeks of data; "
                          f"the best-covered one has {out['max_bucket_weeks']}")
        return out
    lo = min(eligible, key=lambda b: (levels[b], b))
    hi = max(eligible, key=lambda b: (levels[b], -b))
    lo_v, hi_v = float(levels[lo]), float(levels[hi])   # type: ignore[arg-type]
    spread = (1 + hi_v) / (1 + lo_v) - 1
    net = (1 + hi_v) * (1 - cut) / (1 + lo_v) - 1
    out["status"] = "tested"
    if spread < min_spread:
        out["verdict"] = f"no weekly pattern worth timing (best to worst {spread * 100:.1f}%, under {min_spread:.0%})"
        out["spread"] = round(spread, 4)
        return out
    # permutation test: labels shuffled within each week
    rows = [sorted(bs.items()) for _, bs in sorted(mat.items())]
    obs = hi_v - lo_v
    rng = random.Random(seed)
    ge = 0
    for _ in range(perms):
        shuffled = []
        for row in rows:
            labels = [b for b, _ in row]
            rng.shuffle(labels)
            shuffled.append([(lb, v) for lb, (_b, v) in zip(labels, row)])
        if _range(shuffled, eligible, nb) >= obs - 1e-12:
            ge += 1
    p = (ge + 1) / (perms + 1)
    # by-week bootstrap of the chosen pair
    wk = sorted(mat)
    rng_b = random.Random(seed + 1)
    sp, nt = [], []
    for _ in range(boot):
        lo_s, hi_s = [], []
        for _k in wk:
            bs = mat[wk[rng_b.randrange(len(wk))]]
            if lo in bs:
                lo_s.append(bs[lo])
            if hi in bs:
                hi_s.append(bs[hi])
        if lo_s and hi_s:
            a, z = median(lo_s), median(hi_s)
            sp.append((1 + z) / (1 + a) - 1)
            nt.append((1 + z) * (1 - cut) / (1 + a) - 1)
    ci = [round(_pct(sp, q), 4) for q in CI_Q] if len(sp) >= boot // 2 else None
    ci_net = [round(_pct(nt, q), 4) for q in CI_Q] if len(nt) >= boot // 2 else None
    out["p"] = round(p, 4)
    out["spread"] = round(spread, 4)
    w_pair = min(weeks[lo], weeks[hi])
    hold = _hold_days(lo, hi, block_hours)
    pat ={"buy_bucket": lo, "buy_window": bucket_label(lo, block_hours), "buy_rel": round(lo_v, 4),
           "sell_bucket": hi, "sell_window": bucket_label(hi, block_hours), "sell_rel": round(hi_v, 4),
           "spread": round(spread, 4), "spread_ci90": ci, "net_after_cut": round(net, 4), "net_ci90": ci_net,
           "cut": cut, "weeks": w_pair, "hold_days": hold, "p": round(p, 4),
           "deposit": None, "deposit_note": ("not included: it depends on the item's vendor price and the listing "
                                             "duration, and Forever's deposit formula is not confirmed")}
    if p > p_limit:
        out["verdict"] = f"no reliable weekly pattern (p = {p:.3f}: within what shuffled weekdays give)"
        out["candidate"] = pat
        return out
    if ci is None or ci[0] <= 0:
        out["verdict"] = "no reliable weekly pattern (the by-week interval of the spread includes 0)"
        out["candidate"] = pat
        return out
    # hour-of-week (block_hours set): many buckets over few weeks, and the spread is measured on the weeks the pair
    # was chosen from, so it is always an estimate (0.25.0 review M4: winner's curse); day-of-week can be observed
    pat["evidence"] = "observed pattern" if (w_pair >= strong_weeks and not block_hours) else "estimate"
    pat["selection_note"] = ("the spread is measured on the same weeks the buy and sell windows were chosen from, "
                             "so it can overstate the effect")
    pat["profitable_after_cut"] = bool(ci_net is not None and ci_net[0] > 0)
    pat["confidence"] = round(min(0.85, w_pair / (w_pair + 3)), 3)
    out.update(reliable=True, pattern=pat, verdict="pattern")
    return out


def _hold_days(lo: int, hi: int, block_hours: int | None) -> float:
    """Days from the start of the buy bucket to the start of the next sell bucket (the week wraps)."""
    nb = n_buckets(block_hours)
    step_h = block_hours or 24
    return round(((hi - lo) % nb) * step_h / 24, 2)

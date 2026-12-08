"""Pure statistics over auction observations. No I/O.

Market value definition (documented, our own): quantity-weighted mean unit price of the
cheapest `floor_fraction` of listed units, after removing low outliers. One listing can never
set the market value on its own (min_units / min_listings guards)."""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Sequence

MODIFIED_Z_CUTOFF = 3.5
MIN_LOG_MAD = 0.05          # floor on MAD (log space) so tight markets aren't hypersensitive
ZERO_MAD_RATIO = 10.0       # with MAD≈0, flag listings >10x away from the median


@dataclass(frozen=True)
class Listing:
    unit: int        # copper per unit (buyout); bid-only listings are excluded upstream. Whole copper, except
                     # a stack whose total doesn't divide (GI-065: 200 units for 37c is 0.185c each, a float)
    quantity: int    # units in this row (aggregated rows carry total units)
    listings: int = 1


def weighted_quantile(values: Sequence[float], weights: Sequence[float], q: float) -> float:
    if not values:
        raise ValueError("empty input")
    if not 0 <= q <= 1:
        raise ValueError("q must be in [0,1]")
    pairs = sorted(zip(values, weights))
    total = sum(w for _, w in pairs)
    if total <= 0:
        raise ValueError("weights must sum to > 0")
    target, acc = q * total, 0.0
    for v, w in pairs:
        acc += w
        if acc >= target - 1e-12:
            return v
    return pairs[-1][0]


def _wq_sorted(pairs: list, total: float, q: float) -> float:
    """weighted_quantile on (value, weight) pairs already sorted (one sort shared by several statistics)."""
    target, acc = q * total, 0.0
    for v, w in pairs:
        acc += w
        if acc >= target - 1e-12:
            return v
    return pairs[-1][0]


def _wm_sorted(pairs: list, total: float) -> float:
    """weighted_median on (value, weight) pairs already sorted."""
    target, acc = 0.5 * total, 0.0
    for i, (v, w) in enumerate(pairs):
        acc += w
        if acc >= target - 1e-12:
            if abs(acc - target) <= 1e-12 * max(1.0, total) and i + 1 < len(pairs):
                return (v + pairs[i + 1][0]) / 2
            return v
    return pairs[-1][0]


def weighted_median(values: Sequence[float], weights: Sequence[float]) -> float:
    """The one median convention (GB-141): the weighted median, and on an exact even split (the cumulative
    weight reaches half exactly at a value) the midpoint of that value and the next: [10, 20] -> 15, the same
    as statistics.median. Prices are then rounded half up (round_half_up), never to even."""
    if not values:
        raise ValueError("empty input")
    pairs = sorted(zip(values, weights))
    total = sum(w for _, w in pairs)
    if total <= 0:
        raise ValueError("weights must sum to > 0")
    target, acc = 0.5 * total, 0.0
    for i, (v, w) in enumerate(pairs):
        acc += w
        if acc >= target - 1e-12:
            if abs(acc - target) <= 1e-12 * max(1.0, total) and i + 1 < len(pairs):
                return (v + pairs[i + 1][0]) / 2
            return v
    return pairs[-1][0]


def round_half_up(x: float) -> int:
    """Copper rounding for medians and means: half up (101.5 -> 102, 102.5 -> 103), not Python's half-to-even.
    A positive price under 1c per unit is kept as it is (sub_copper): rounding would make it 0 or 1c."""
    if 0 < x < 1:
        return sub_copper(x)  # type: ignore[return-value]
    return math.floor(x + 0.5)


SUB_COPPER_DIGITS = 4


def sub_copper(x: float) -> float:
    """A price under 1c per unit (GI-065), to SUB_COPPER_DIGITS decimals (never rounded to 0)."""
    return max(round(x, SUB_COPPER_DIGITS), 10 ** -SUB_COPPER_DIGITS)


def price_round(x: float, rounder=round) -> int:
    """Whole copper as before for prices of 1c per unit and more (`rounder`: round or round_half_up); a positive
    price under 1c stays fractional (sub_copper). Rounding to whole copper happens only for display and the
    addon's data file."""
    if 0 < x < 1:
        return sub_copper(x)  # type: ignore[return-value]
    return rounder(x)


def copper(x: float) -> int:
    """A price as copper for quotes and costs: whole copper (truncated, as before) from 1c per unit up; a
    positive price under 1c per unit stays fractional (GI-065: int() made 0.185c a unit free)."""
    if 0 < x < 1:
        return sub_copper(x)  # type: ignore[return-value]
    return int(x)


def median_value(values) -> int:
    """The median of plain values (daily rollups, the 30-day median), rounded half up (GB-141)."""
    from statistics import median
    return round_half_up(median(list(values)))


@dataclass
class OutlierReport:
    kept: list[Listing]
    low: list[Listing] = field(default_factory=list)
    high: list[Listing] = field(default_factory=list)


def split_outliers(listings: Sequence[Listing]) -> OutlierReport:
    """Unit-weighted modified z-score on log price. Returns kept/low/high listings.
    Two listings (GB-059): no MAD to speak of, so the 10x band around their unit-weighted median applies
    (1c x1 + 100000c x20: the 1c listing is a low outlier)."""
    if len(listings) < 2:
        return OutlierReport(kept=list(listings))
    logs = [math.log(l.unit) for l in listings]
    w = [l.quantity for l in listings]
    med = weighted_median(logs, w)
    mad = weighted_median([abs(x - med) for x in logs], w)
    rep = OutlierReport(kept=[])
    if mad < 1e-12 or len(listings) == 2:
        lim = math.log(ZERO_MAD_RATIO)
        for l, x in zip(listings, logs):
            (rep.low if x < med - lim else rep.high if x > med + lim else rep.kept).append(l)
        return rep
    mad = max(mad, MIN_LOG_MAD)
    for l, x in zip(listings, logs):
        z = 0.6745 * (x - med) / mad
        (rep.low if z < -MODIFIED_Z_CUTOFF else rep.high if z > MODIFIED_Z_CUTOFF else rep.kept).append(l)
    return rep


@dataclass(frozen=True)
class SnapshotStats:
    units: int
    listings: int
    min_unit: int | None
    p10_unit: int | None
    median_unit: int | None
    mean_unit: int | None
    max_unit: int | None
    market_value: int | None
    outliers_low: int
    outliers_high: int
    thin: bool                       # too little supply to trust a market value
    reasons: tuple[str, ...] = ()
    min_kept_unit: int | None = None  # cheapest listing after outlier removal: the price you must match (GB-060)


def snapshot_stats(listings: Sequence[Listing], floor_fraction: float = 0.15,
                   min_units: int = 5, min_listings: int = 3) -> SnapshotStats:
    """Statistics for one snapshot of one item in one market."""
    priced = [l for l in listings if l.unit and l.unit > 0 and l.quantity > 0]
    if not priced:
        return SnapshotStats(0, 0, None, None, None, None, None, None, 0, 0, True, ("no priced listings",))
    units = sum(l.quantity for l in priced)
    n_list = sum(l.listings for l in priced)
    vals, w = [l.unit for l in priced], [l.quantity for l in priced]
    pairs = sorted(zip(vals, w))          # one sort for p10 and the median (perf: each sorted its own copy)
    total = sum(q for _, q in pairs)
    rep = split_outliers(priced)
    kept = rep.kept or priced
    reasons: list[str] = []
    thin = units < min_units or n_list < min_listings
    if thin:
        reasons.append(f"thin market ({units} units / {n_list} listings)")
    # cheapest floor_fraction of kept units
    kept_sorted = sorted(kept, key=lambda l: l.unit)
    kept_units = sum(l.quantity for l in kept_sorted)
    take = max(1, math.ceil(kept_units * floor_fraction))
    acc_units, acc_val = 0, 0
    for l in kept_sorted:
        t = min(l.quantity, take - acc_units)
        acc_units += t
        acc_val += t * l.unit
        if acc_units >= take:
            break
    mv = price_round(acc_val / acc_units) if acc_units else None
    if rep.low:
        reasons.append(f"{len(rep.low)} abnormally low listing(s) excluded")
    if rep.high:
        reasons.append(f"{len(rep.high)} abnormally high listing(s) excluded")
    return SnapshotStats(
        units=units, listings=n_list, min_unit=_whole(min(vals)),
        p10_unit=price_round(_wq_sorted(pairs, total, 0.10)),
        median_unit=round_half_up(_wm_sorted(pairs, total)),
        mean_unit=price_round(sum(v * q for v, q in zip(vals, w)) / units),
        max_unit=_whole(max(vals)), market_value=mv,
        outliers_low=len(rep.low), outliers_high=len(rep.high), thin=thin, reasons=tuple(reasons),
        min_kept_unit=_whole(min(l.unit for l in kept)),
    )


def _whole(v: float) -> int:
    """A listing's own unit price as a statistic: unchanged when it is whole copper (every row stored before
    GI-065), else half-up whole copper, or sub_copper under 1c."""
    return v if isinstance(v, int) else round_half_up(v)


def log_returns(series: Sequence[float]) -> list[float]:
    return [math.log(b / a) for a, b in zip(series, series[1:]) if a > 0 and b > 0]


def pstdev(xs: Sequence[float]) -> float:
    """Population standard deviation in plain float arithmetic (D4). statistics.pstdev computes it exactly with
    fractions: 659 ms -> 25 ms over the 7,516 series of the perf database, which agree to 2.2e-16 relative
    (tests/test_db_perf.py compares both on real-shaped series). Two passes with fsum, plus the correction term of
    the compensated two-pass algorithm."""
    n = len(xs)
    if n < 1:
        raise ValueError("pstdev requires at least one data point")
    m = math.fsum(xs) / n
    d = [x - m for x in xs]
    ss = math.fsum(x * x for x in d) - math.fsum(d) ** 2 / n
    return math.sqrt(ss / n) if ss > 0 else 0.0


def volatility(daily_values: Sequence[float], min_points: int = 3) -> float | None:
    """Population stdev of daily log returns. None when there isn't enough history."""
    r = log_returns(daily_values)
    return pstdev(r) if len(r) >= min_points - 1 and len(r) >= 2 else None


@dataclass(frozen=True)
class Trend:
    days: int
    points: int
    slope_per_day: float      # log-price slope
    pct_change: float         # exp(slope*days) - 1 over the window


def trend(points: Sequence[tuple[int, float]], window_days: int, min_points: int = 3) -> Trend | None:
    """OLS slope of log(value) vs day over the given (day, value) points."""
    pts = [(d, math.log(v)) for d, v in points if v and v > 0]
    if len(pts) < min_points:
        return None
    n = len(pts)
    mx = sum(d for d, _ in pts) / n
    my = sum(y for _, y in pts) / n
    sxx = sum((d - mx) ** 2 for d, _ in pts)
    if sxx == 0:
        return None
    slope = sum((d - mx) * (y - my) for d, y in pts) / sxx
    return Trend(window_days, n, slope, math.exp(slope * window_days) - 1)

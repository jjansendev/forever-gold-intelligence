"""Market impact: what selling a lot of something does to the price you get (an estimate).

Selling Q units into a market that clears V units a day (over a window of D days) costs roughly

    average discount = k * sqrt(Q / (V * D))       (the square-root law of market impact)

below the item's value: the more of the market's flow you are, the further down the book you have to
post (or the longer you wait). The discount is capped at MAX_DISCOUNT.

k is calibrated per house from the current listings: for the items with a sales estimate, how far
above the cheapest price the AVERAGE of the Q cheapest units sits (the integral of the book up to Q,
GI-047), for Q of a half, one, two and four days of sales, divided by sqrt(Q / V). A seller who wants to move Q units competes with that much of the
book, so the same slope is used for the way down. When too few items can be measured, DEFAULT_K is
used and labelled as a default. Either way it is an estimate; it is calibrated from your own sale
prices once those exist (not yet).
"""
from __future__ import annotations

import math
from statistics import median

DEFAULT_K = 0.3
MAX_DISCOUNT = 0.5
MIN_ITEMS = 20
SAMPLE = 200
DEPTHS = (0.5, 1.0, 2.0, 4.0)       # in days of estimated sales


def discount(k: float, q: float, v_per_day: float | None, days: float = 1.0) -> float | None:
    """Average fraction below value when selling q units over `days` into v_per_day; None if v unknown."""
    if not v_per_day or v_per_day <= 0 or q <= 0:
        return None if not v_per_day or v_per_day <= 0 else 0.0
    return min(MAX_DISCOUNT, k * math.sqrt(q / (v_per_day * max(days, 0.1))))


def average_premium(listings, q: float) -> float | None:
    """How far above the cheapest price the AVERAGE of the q cheapest units sits (GI-047: the model's
    discount is an average over all q units, so it is calibrated on the average, not on the q-th unit's
    marginal price, which overstated impact about 2x on a linear book). `listings` sorted by unit price.
    None when q < 1 or the book holds fewer than q units."""
    if q < 1 or not listings:
        return None
    floor = listings[0].unit
    if not floor or floor <= 0:
        return None
    cum = cost = 0.0
    for l in listings:
        take = min(l.quantity, q - cum)
        if take <= 0:
            break
        cum += take
        cost += take * l.unit
        if cum >= q:
            return cost / cum / floor - 1
    return None


_MEMO: dict = {}


def calibrate(repo, market_id: str, now: int, demand: dict | None = None) -> dict:
    """{"k", "items", "source": "listing depth"|"default", "basis"}. `demand`: {item_key: estimate}
    (demand.estimate_market) if you already have it. Memoised until new data arrives (or an hour)."""
    from .analysis import data_token
    key = (data_token(repo), market_id, now // 3_600_000)
    if key not in _MEMO:
        if len(_MEMO) > 64:
            _MEMO.clear()
        _MEMO[key] = _calibrate(repo, market_id, now, demand)
    return dict(_MEMO[key])


def _calibrate(repo, market_id: str, now: int, demand: dict | None) -> dict:
    from .analysis import listings_at_many
    from . import demand as dm
    if demand is None:                   # only the rate ranks and sizes here: no 80% ranges needed (perf)
        # only items selling >= 1 a day are candidates: the rest need no rate (min_rate, GB-048)
        demand = {k: {"units_per_day": v} for k, v in dm.rates_market(repo, market_id, now, days=7, min_rate=0.95).items()}
    cands = sorted(((k, e) for k, e in demand.items() if (e.get("units_per_day") or 0) >= 1),
                   key=lambda kv: -kv[1]["units_per_day"])[:SAMPLE]
    batch = repo.one("SELECT MAX(observed_at) t FROM ingest_batch WHERE market_id=? AND complete=1 AND observed_at<=?",
                     (market_id, now))
    at = batch["t"] if batch else None
    ks, items = [], 0
    if at:
        book = listings_at_many(repo, market_id, [k for k, _e in cands], at)   # one statement, not one per item
        for key, e in cands:
            v = e["units_per_day"]
            ls = sorted((l for l in book[key] if l.unit), key=lambda l: l.unit)
            if len(ls) < 3:
                continue
            used = False
            for mult in DEPTHS:
                prem = average_premium(ls, v * mult)
                if prem is not None:
                    ks.append(prem / math.sqrt(mult))
                    used = True
            items += used
    if items >= MIN_ITEMS and ks:
        k = round(min(1.5, max(0.05, median(ks))), 3)
        return {"k": k, "items": items, "source": "listing depth", "estimate": True,
                "basis": (f"k = {k} calibrated from the current listings of {items} items with a sales estimate on this "
                          "house (how far above the cheapest price the average unit of the book sits, half a day to four days "
                          "of sales deep)")}
    return {"k": DEFAULT_K, "items": items, "source": "default", "estimate": True,
            "basis": (f"k = {DEFAULT_K}: a default (only {items} items here have both a sales estimate and enough "
                      f"listings to calibrate it; {MIN_ITEMS} needed)")}


def line(net_per_unit: float, q: float, model: dict | None, v_per_day: float | None, days: float) -> dict:
    """Impact for one plan line: {"pct", "cost", "known", "basis"}. When demand (or the model) is unknown the
    impact is UNKNOWN, not zero: pct None, known False, cost_estimate None. `cost` stays 0 there only because it
    is the amount callers subtract (nothing was taken off); a caller must show `known` False as "impact not
    estimated", never as "no impact" (GF-13)."""
    if not model:
        return {"pct": None, "cost": 0, "cost_estimate": None, "known": False, "basis": "no impact model"}
    d = discount(model["k"], q, v_per_day, days)
    if d is None:
        return {"pct": None, "cost": 0, "cost_estimate": None, "known": False,
                "basis": "demand unknown: impact not estimated"}
    return {"pct": round(d, 4), "cost": round(net_per_unit * q * d), "cost_estimate": round(net_per_unit * q * d),
            "known": True, "k": model["k"], "source": model["source"],
            "basis": (f"selling {q:g} into ~{v_per_day:g}/day over {days:g} day(s): ~{d:.0%} below value "
                      f"(k {model['k']}, {model['source']})")}

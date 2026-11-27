"""Market impact: what selling a lot of something does to the price you get (an estimate).

Selling Q units into a market that clears V units a day (over a window of D days) costs roughly

    average discount = k * sqrt(Q / (V * D))       (the square-root law of market impact)

below the item's value: the more of the market's flow you are, the further down the book you have to
post (or the longer you wait). The discount is capped at MAX_DISCOUNT.

k is calibrated per house from the current listings: for the items with a sales estimate, how far
above the cheapest price the Q-th cheapest unit sits, for Q of a half, one, two and four days of
sales, divided by sqrt(Q / V). A seller who wants to move Q units competes with that much of the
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


def net_after_impact(net_per_unit: float, q: float, k: float, v_per_day: float | None, days: float = 1.0) -> float:
    """Total net for q units after the impact discount (no discount when demand is unknown)."""
    d = discount(k, q, v_per_day, days) or 0.0
    return net_per_unit * q * (1 - d)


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
    from .analysis import current_listings
    from . import demand as dm
    if demand is None:
        demand = dm.estimate_market(repo, market_id, now, days=7)
    cands = sorted(((k, e) for k, e in demand.items() if (e.get("units_per_day") or 0) >= 1),
                   key=lambda kv: -kv[1]["units_per_day"])[:SAMPLE]
    batch = repo.one("SELECT MAX(observed_at) t FROM ingest_batch WHERE market_id=? AND complete=1 AND observed_at<=?",
                     (market_id, now))
    at = batch["t"] if batch else None
    ks, items = [], 0
    if at:
        for key, e in cands:
            v = e["units_per_day"]
            ls = sorted((l for l in current_listings(repo, market_id, key, at) if l.unit), key=lambda l: l.unit)
            if len(ls) < 3:
                continue
            floor = ls[0].unit
            used = False
            for mult in DEPTHS:
                q = v * mult
                cum = 0
                for l in ls:
                    cum += l.quantity
                    if cum >= q:
                        if q >= 1:
                            ks.append((l.unit / floor - 1) / math.sqrt(mult))
                            used = True
                        break
            items += used
    if items >= MIN_ITEMS and ks:
        k = round(min(1.5, max(0.05, median(ks))), 3)
        return {"k": k, "items": items, "source": "listing depth", "estimate": True,
                "basis": (f"k = {k} calibrated from the current listings of {items} items with a sales estimate on this "
                          "house (how far above the cheapest price the book sits half a day to four days of sales deep)")}
    return {"k": DEFAULT_K, "items": items, "source": "default", "estimate": True,
            "basis": (f"k = {DEFAULT_K}: a default (only {items} items here have both a sales estimate and enough "
                      f"listings to calibrate it; {MIN_ITEMS} needed)")}


def line(net_per_unit: float, q: float, model: dict | None, v_per_day: float | None, days: float) -> dict:
    """Impact for one plan line: {"pct", "cost", "basis"} (pct None when demand is unknown)."""
    if not model:
        return {"pct": None, "cost": 0, "basis": "no impact model"}
    d = discount(model["k"], q, v_per_day, days)
    if d is None:
        return {"pct": None, "cost": 0, "basis": "demand unknown: impact not estimated"}
    return {"pct": round(d, 4), "cost": round(net_per_unit * q * d), "k": model["k"], "source": model["source"],
            "basis": (f"selling {q:g} into ~{v_per_day:g}/day over {days:g} day(s): ~{d:.0%} below value "
                      f"(k {model['k']}, {model['source']})")}

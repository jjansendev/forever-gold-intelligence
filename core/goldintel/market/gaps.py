"""Price-gap layers on commodities: a few cheap units sitting under a jump in the price ladder.

Walk a commodity's listings in the newest complete snapshot, cheapest first. A "layer under a gap" is the
cheapest units up to some price where
  size      the layer is no larger than one day of estimated sales (the LOW end of the estimate, as every
            sizing here: market/demand.py), so it is something the market absorbs in a day
  gap       its average cost is at least 15% below the next distinct price AFTER the AH cut
  ceiling   that next price is not above the item's median (30 days, or the days there are: 3+) + 10%, so
            the "next price" is the usual price and not a lone high listing
  persists  the same test holds in the previous complete snapshot (same source and scope, at most 12 h
            earlier). A gap seen once is reported apart as "new, unconfirmed": a snapshot taken between
            someone posting cheap and someone buying it shows a gap that was gone a minute later.

Everything here is an ESTIMATE and SPECULATIVE: the listings are a snapshot (they may be gone), other
sellers can refill the cheap layer at any time, and the resale at the next price is an assumption, not a
quote. Nothing is bought, posted or recommended as certain. Deposits and sell-through are not modelled.

Reads: two grouped queries (this snapshot's and the previous one's price ladders) and, for the items that
pass the gap test, the per-house bulk reads of market/prefetch.py. No per-item queries (GB-048).
"""
from __future__ import annotations

import math

from .history import NEWEST_SCAN_MAX_MS

MIN_GAP = 0.15              # the layer's average cost vs the next price after the cut
MEDIAN_CEILING = 0.10       # the next price is at most the median + this
MIN_MEDIAN_DAYS = 3         # days of daily prices behind "the median" (under history.MIN_MEDIAN_DAYS: provisional)
MIN_SALES_PER_DAY = 1.0     # the low end of the sales estimate: under one a day there is no "day of sales" to size on
PREV_MAX_GAP_MS = 12 * 3_600_000

SPECULATIVE = ("SPECULATIVE estimate: the listings are a snapshot and may be gone; other sellers can refill the "
               "cheap layer; reselling at the next price is an assumption (deposits and sell-through not "
               "included). Never a guaranteed profit")


def find_layer(ladder: list[tuple[int, int]], per_day: float | None, cut: float, *, ceiling: float | None = None,
               min_gap: float = MIN_GAP) -> dict | None:
    """The layer under the biggest step in `ladder` [(unit price, units)] (any order) that passes the test, or
    None. Of several price levels that pass, the one with the largest jump to the next price right above it
    is the gap (ties: the more profitable); a long, evenly rising ladder has no such step to speak of.
    per_day: units the layer may hold (one day of sales); None = no size limit (the cheap first pass).
    ceiling: the highest "next price" accepted (median x 1.1); None = not checked."""
    levels = sorted((int(u), int(q)) for u, q in ladder if u and q and u > 0 and q > 0)
    if len(levels) < 2:
        return None                                   # nothing above the layer: no "next price"
    cap = None if per_day is None else math.floor(per_day)
    if cap is not None and cap < 1:
        return None
    best = None
    units = cost = 0
    for i, (u, q) in enumerate(levels[:-1]):
        units += q
        cost += u * q
        if cap is not None and units > cap:
            break                                     # more than a day of sales: not a layer any more
        nxt = levels[i + 1][0]
        if ceiling is not None and nxt > ceiling:
            break                                     # every later "next price" is higher still
        net = math.floor(nxt * (1 - cut))             # what one unit brings at the next price, after the cut
        if net <= 0 or cost / units > net * (1 - min_gap):
            continue
        profit = net * units - cost
        jump = nxt / u - 1                            # the step in the ladder right above the layer
        if best is None or (jump, profit) > (best["_jump"], best["profit_if_resold_at_next"]):
            best = {"units": units, "total_cost": cost, "avg_cost": round(cost / units, 1), "top_price": u,
                    "next_price": nxt, "next_net": net, "gap": round(1 - (cost / units) / net, 3),
                    "jump": round(jump, 3), "_jump": jump,
                    "profit_if_resold_at_next": profit, "roi": round(profit / cost, 4), "levels": i + 1}
    if best:
        best.pop("_jump")
    return best


def _ladders(repo, batch_id: int) -> dict[str, list[tuple[int, int]]]:
    out: dict[str, list[tuple[int, int]]] = {}
    for r in repo.query("SELECT item_key, unit_buyout u, SUM(quantity) q FROM auction_observation "
                        "WHERE batch_id=? AND unit_buyout>0 GROUP BY item_key, unit_buyout", (batch_id,)):
        out.setdefault(r["item_key"], []).append((r["u"], r["q"]))
    return out


def _commodity_batch(repo, market_id: str, now: int) -> dict | None:
    """The newest complete snapshot that lists commodities: Blizzard's 'commodities' scope, or a full addon
    scan ('all'; its commodities are told apart by the item table)."""
    from .watch import _latest_batches
    for b in sorted(_latest_batches(repo, market_id, now), key=lambda b: b["scope"] != "commodities"):
        if b["scope"] in ("commodities", "all"):
            return b
    return None


def _is_commodity(info: dict | None) -> bool | None:
    """True/False from the item table; None when it doesn't say (never guessed)."""
    if not info:
        return None
    if info.get("is_commodity") is not None:
        return bool(info["is_commodity"])
    if info.get("stackable") is not None:
        return int(info["stackable"]) > 1
    return None


def layers(repo, history, market_id: str, now: int, *, cut: float, limit: int = 200, min_profit: int = 0,
           names: dict | None = None) -> dict:
    """{"items": persistent layers, "unconfirmed": seen in the newest snapshot only, ...}; see the module text."""
    from .analysis import analyse_item
    from .demand import add_credits, external_keys, sizing
    from .prefetch import scope
    rules = {"min_gap": MIN_GAP, "median_ceiling": MEDIAN_CEILING, "min_median_days": MIN_MEDIAN_DAYS,
             "min_sales_per_day": MIN_SALES_PER_DAY, "cut": cut}
    basis = (f"commodities in the newest complete snapshot: the cheapest units, at most one day of estimated sales "
             f"(low end), whose average cost is {MIN_GAP:.0%}+ below the next distinct price after the {cut:.0%} AH "
             f"cut, where that next price is at most the median ({MIN_MEDIAN_DAYS}+ days, up to 30) + "
             f"{MEDIAN_CEILING:.0%}; 'persistent' = also true in the previous complete snapshot")
    empty = {"items": [], "unconfirmed": [], "estimate": True, "speculative": True, "label": SPECULATIVE,
             "rules": rules, "snapshot_at": None, "previous_at": None, "scanned": 0, "skipped": {}}
    b = _commodity_batch(repo, market_id, now)
    if b is None:
        return {**empty, "basis": "no data: no complete snapshot of this house's commodities yet; " + basis}
    if now - b["observed_at"] > NEWEST_SCAN_MAX_MS:
        hours = (now - b["observed_at"]) / 3_600_000
        return {**empty, "snapshot_at": b["observed_at"], "stale": True,
                "basis": f"no data: the newest snapshot of commodities is {hours:.0f} h old (over "
                         f"{NEWEST_SCAN_MAX_MS // 3_600_000} h): those listings can't be assumed to be there; " + basis}
    ladders = _ladders(repo, b["batch_id"])
    skipped = {"not_a_commodity": 0, "unknown_kind": 0, "no_gap": 0, "no_current_price": 0, "no_sales_estimate": 0,
               "sells_under_one_a_day": 0, "no_median": 0, "next_price_above_median": 0, "under_min_profit": 0}
    if b["scope"] == "all":
        info = repo.items([int(k) for k in ladders if "|" not in k])
        keep = {}
        for k, lad in ladders.items():
            kind = _is_commodity(info.get(int(k))) if "|" not in k else False
            if kind:
                keep[k] = lad
            else:
                skipped["unknown_kind" if kind is None else "not_a_commodity"] += 1
        ladders = keep
    prev = repo.one("SELECT batch_id, observed_at FROM ingest_batch WHERE market_id=? AND scope=? AND source=? "
                    "AND complete=1 AND status='ok' AND observed_at<? AND observed_at>=? ORDER BY observed_at DESC "
                    "LIMIT 1", (market_id, b["scope"], b["source"], b["observed_at"], b["observed_at"] - PREV_MAX_GAP_MS))
    # first pass, no reads: is there a 15% gap under any price level at all?
    cands = [k for k, lad in ladders.items() if find_layer(lad, None, cut)]
    skipped["no_gap"] = len(ladders) - len(cands)
    prev_ladders = _ladders(repo, prev["batch_id"]) if prev and cands else {}
    found: list[dict] = []
    fresh: list[dict] = []
    with scope(repo, market_id, cands, now):
        for k in cands:
            a = analyse_item(repo, history, market_id, k, now)
            if not a.live:
                skipped["no_current_price"] += 1
                continue
            d = a.demand or {}
            per_day = sizing(d)
            if per_day is None or d.get("units_per_day") is None or d.get("prior_only"):
                skipped["no_sales_estimate"] += 1
                continue
            if per_day < MIN_SALES_PER_DAY:
                skipped["sells_under_one_a_day"] += 1
                continue
            med = a.hist_median_30d
            if not med or (a.days_of_history or 0) < MIN_MEDIAN_DAYS:
                skipped["no_median"] += 1
                continue
            ceiling = med * (1 + MEDIAN_CEILING)
            lay = find_layer(ladders[k], per_day, cut, ceiling=ceiling)
            if lay is None:
                skipped["next_price_above_median" if find_layer(ladders[k], per_day, cut) else "no_gap"] += 1
                continue
            if lay["profit_if_resold_at_next"] < max(1, min_profit):
                skipped["under_min_profit"] += 1
                continue
            before = find_layer(prev_ladders[k], per_day, cut, ceiling=ceiling) if k in prev_ladders else None
            row = {"item_key": k, "name": (names or {}).get(k), **lay, "median": med, "median_days": a.days_of_history,
                   "next_vs_median": round(lay["next_price"] / med - 1, 3),
                   "sold_per_day": d.get("units_per_day"), "sold_lo80": d.get("lo80"), "sold_hi80": d.get("hi80"),
                   "demand_trust": d.get("label"), **external_keys(d), "days_of_sales": round(lay["units"] / per_day, 2),
                   "units_listed": a.units, "persistent": before is not None,
                   "previous": ({"units": before["units"], "avg_cost": before["avg_cost"],
                                 "next_price": before["next_price"], "jump": before["jump"]} if before else None),
                   "status": "persistent" if before is not None else "new, unconfirmed",
                   "observed_at": a.observed_at, "estimate": True, "speculative": True}
            (found if before is not None else fresh).append(row)
    for lst in (found, fresh):
        lst.sort(key=lambda r: -r["profit_if_resold_at_next"])
    return add_credits({"items": found[:limit], "unconfirmed": fresh[:limit], "estimate": True, "speculative": True,
            "label": SPECULATIVE, "basis": basis, "rules": rules, "snapshot_at": b["observed_at"],
            "previous_at": prev["observed_at"] if prev else None,
            "previous_note": None if prev else "no earlier complete snapshot within 12 h: nothing can be confirmed, "
                                               "every layer is listed as new",
            "scanned": len(ladders), "with_gap": len(cands), "persistent": len(found), "new_unconfirmed": len(fresh),
            "skipped": {k: v for k, v in skipped.items() if v}}, found[:limit], fresh[:limit])

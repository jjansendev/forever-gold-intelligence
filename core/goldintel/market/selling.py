"""What you actually sell at, and the price to post at.

Sell discount (sell_ratio): the pages value a sale at the market's price (the 30-day median or the current
lowest listing). What you get is often a little less (you undercut, the price moved while listed). Per item and
house: the median over your sales of (sale price / that day's market value), from your sale mail over the last
RATIO_DAYS; with fewer than MIN_SALES of your own, the pooled sales of other players who share
(community_sales: median sale price / market value); else none. Bounded to [0.5, 1.2]. The Opportunities board
takes a ratio under 1 off the revenue (never adds one over 1: it can be luck).

Best price to post at (best_post_price): for each candidate price (1c under each distinct listing price, and the
market value), how long your units take to sell when buyers take the cheapest first: the units listed below
your price go first, then yours, at your share of the sales rate (the low end of its 80% range; the share is
measured from your sales, else assumed from the competing listings, 25% at most: market/demand.share). Profit per day =
(price after the AH cut - your cost) x units / days. The candidate with the most profit per day within MAX_DAYS
wins; ties go to the higher price. An estimate from the queue: it assumes listings below you don't expire or get
relisted, and that nobody posts under you meanwhile (both shorten or lengthen the wait).
"""
from __future__ import annotations

import logging
import statistics

log = logging.getLogger("goldintel.selling")

DAY_MS = 86_400_000
RATIO_DAYS = 60
MIN_SALES = 3
MIN_SHARED_DAYS = 2
RATIO_LO, RATIO_HI = 0.5, 1.2
MAX_DAYS = 7.0
SHARE = 0.25                 # the default when the caller has no share (= demand.DEFAULT_SHARE; a test keeps them equal)


def _base(item_key: str) -> str:
    return str(item_key).split("|")[0].split(":")[0]


def sell_ratios(repo, market_id: str, keys: list[str], now: int) -> dict[str, dict]:
    """{item_key: {"ratio", "n", "basis"}} for the items with enough sales (yours, else shared)."""
    if not keys:
        return {}
    import json
    today = now // DAY_MS
    bases = sorted({_base(k) for k in keys if _base(k).isdigit()})
    if not bases:
        return {}
    kj = json.dumps(bases)
    mv = {(r["item_key"], r["day"]): r["v"] for r in repo.query(
        "SELECT item_key, day, market_value v FROM price_daily WHERE market_id=? AND day>=? AND market_value>0 "
        "AND item_key IN (SELECT value FROM json_each(?))", (market_id, today - RATIO_DAYS - 1, kj))}
    own: dict[str, list[float]] = {}
    for r in repo.query(
            "SELECT item_id, occurred_at, quantity, gross FROM auction_mail WHERE kind='sale' AND market_id=? AND "
            "occurred_at>=? AND quantity>0 AND gross>0 AND CAST(item_id AS TEXT) IN (SELECT value FROM json_each(?))",
            (market_id, now - RATIO_DAYS * DAY_MS, kj)):
        k = str(r["item_id"])
        d = r["occurred_at"] // DAY_MS
        v = mv.get((k, d)) or mv.get((k, d - 1))
        if v:
            own.setdefault(k, []).append((r["gross"] / r["quantity"]) / v)
    shared: dict[str, list[float]] = {}
    try:
        for r in repo.query("SELECT item_key, day, median_unit FROM community_sales WHERE market_id=? AND day>=? "
                            "AND item_key IN (SELECT value FROM json_each(?))", (market_id, today - RATIO_DAYS, kj)):
            v = mv.get((r["item_key"], r["day"])) or mv.get((r["item_key"], r["day"] - 1))
            if v:
                shared.setdefault(r["item_key"], []).append(r["median_unit"] / v)
    except Exception as e:  # noqa: BLE001 - before migration 13
        log.debug("sell_ratios: no shared sales (%s)", e)
    out: dict[str, dict] = {}
    for k in keys:
        b = _base(k)
        if len(own.get(b, [])) >= MIN_SALES:
            xs, basis = own[b], "your sales"
        elif len(shared.get(b, [])) >= MIN_SHARED_DAYS:
            xs, basis = shared[b], "shared sales"
        else:
            continue
        r = max(RATIO_LO, min(RATIO_HI, statistics.median(xs)))
        out[k] = {"ratio": round(r, 3), "n": len(xs), "basis": basis}
    return out


def best_post_price(listings: list, units: int, rate_per_day: float | None, cut: float, cost: int | None = None,
                    market_value: int | None = None, share: float = SHARE, share_basis: dict | None = None) -> dict | None:
    """listings: the current listings (unit, quantity), any order. units: how many you post. rate_per_day: the
    item's sales per day (the low end). share: your share of those sales (demand.share(estimate)); share_basis:
    what it rests on (the estimate's share_basis), passed through to the result so the page can label it.
    -> {"best", "candidates": [...]} or None when there's no sales rate."""
    if not rate_per_day or rate_per_day <= 0 or units <= 0:
        return None
    ls = sorted((int(l.unit), int(l.quantity)) for l in listings if getattr(l, "unit", None) and l.quantity > 0)
    prices = {p - 1 for p, _ in ls if p > 1}
    if market_value:
        prices.add(int(market_value))
    if not prices:
        return None
    mine = rate_per_day * share
    cands = []
    for p in sorted(prices):
        ahead = sum(q for u, q in ls if u < p)          # sold before yours (cheapest first)
        days = (ahead + units) / mine
        net = p * (1 - cut)
        profit = (net - (cost or 0)) * units
        cands.append({"price": p, "units_ahead": ahead, "days": round(days, 2), "profit": round(profit),
                      "per_day": round(profit / max(days, 0.25)), "ok": days <= MAX_DAYS})
    ok = [c for c in cands if c["ok"] and c["profit"] > 0] or [c for c in cands if c["ok"]]
    if not ok:
        return {"best": None, "candidates": cands[:12], "why": f"no price sells {units} within {int(MAX_DAYS)} days"}
    best = max(ok, key=lambda c: (c["per_day"], c["price"]))
    near = sorted(cands, key=lambda c: abs(c["price"] - best["price"]))[:8]
    out = {"best": best, "candidates": sorted(near, key=lambda c: c["price"]), "share": share,
           "rate_per_day": rate_per_day, "max_days": MAX_DAYS}
    if share_basis is not None:
        out["share_basis"] = share_basis
    return out

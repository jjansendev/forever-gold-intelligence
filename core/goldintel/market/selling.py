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
relisted. Without an undercut measurement it also assumes nobody posts under you meanwhile (`days_basis`
"fixed_queue", caveat `undercut_unmodelled`).

Deposit-aware ranking (0.25.0): the deposit is refunded on a sale and lost on each expiry, and a price with more
units ahead of it is less likely to sell within one listing, so each candidate carries its OWN expected deposit cost
(market/expiry.DepositRisk.assess with that candidate's units ahead: deposit x expected expiries before a sale).
Given a `deposit_cost` callable, every candidate gets `deposit_expected_cost` and the `..._after_deposit` keys, and
the best price is the one with the most profit (or revenue) per day AFTER its expected deposit cost
(`ranked_on` names the key). When the deposit or the chance to sell is unknown for any candidate, nothing is
guessed: the ranking falls back to the before-deposit profit per day and `deposit_ranking` says why.

Undercut pressure (GF-04; undercut_pressure, undercut_rate): market/flow.py records, per item, house and day, the
units newly posted BELOW the previous snapshot's cheapest price (supply_flow_daily.new_low_units: observed from
consecutive Blizzard snapshots). Those units are cheaper than any price at or above that floor, so buyers take
them before yours. With u such units arriving a day and V sold a day, the buyers left for the standing queue and
for you are V - u a day:

    days = (units ahead + yours) / (share x (V - u))            (best_post_price)
    days = cheaper / (V - u) + yours / (share x (V - u))        (market/expiry.days_to_sell)

u is an ESTIMATE, not a bound: it misses new cheap postings bought before the next snapshot (understates) and
counts a seller who cancels and reposts lower again each time (overstates: sellers cannot be told apart in
Blizzard's data). It is capped at MAX_UNDERCUT_SHARE of V (then the row says `undercut_saturated`: at that price
a passive listing may not sell at all and the days are a lower bound). On the real sample house most thin items
saturate, so callers should treat the adjusted days as a pessimistic case until the Scorecard's predicted-vs-actual
days confirm it (docs/audits/ECONOMIC_CALCULATION_AUDIT.md, EC-04). u is used only when it rests on UNDERCUT_MIN_PAIRS snapshot pairs over
UNDERCUT_MIN_HOURS hours, the newest no older than UNDERCUT_MAX_AGE_DAYS; otherwise nothing is adjusted and the
result says why and what data is needed. The adjusted days are never shorter than the fixed-queue days. ASSUMED,
not measured: that the new cheaper units stay below your price until bought (some are cancelled or expire), and
that the last UNDERCUT_DAYS days describe the days you will be listed.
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

# ── undercut pressure (GF-04) ───────────────────────────────────────────────
UNDERCUT_DAYS = 3            # the window of supply_flow_daily read (flow.summary's default window)
UNDERCUT_MIN_PAIRS = 6       # snapshot pairs behind the rate: fewer says little about a whole day
UNDERCUT_MIN_HOURS = 12.0    # ...and they must span half a day (posting follows the time of day)
UNDERCUT_MAX_AGE_DAYS = 1    # the newest flow day must be today or yesterday: older is stale, not used
MAX_UNDERCUT_SHARE = 0.9     # u is capped at this share of the sales rate (days stay finite; flagged)
UNDERCUT_NEEDS = ("units newly posted below the cheapest price per snapshot pair (supply_flow_daily.new_low_units: "
                  f"written from consecutive complete Blizzard snapshots of this house), at least {UNDERCUT_MIN_PAIRS} "
                  f"pairs over {UNDERCUT_MIN_HOURS:g} h within the last {UNDERCUT_MAX_AGE_DAYS + 1} days")
UNDERCUT_TEXT = {
    "undercut_unmodelled": "days to sell assume nobody posts under you meanwhile (undercutting not measured here)",
    "undercut_saturated": "new cheaper stock arrives about as fast as the item sells: at this price it may not "
                          "sell at all; the days shown are a lower bound",
}


def _unmodelled(reason: str, **extra) -> dict:
    return {"known": False, "per_day": None, "reason": reason, "needs": UNDERCUT_NEEDS, "estimate": True, **extra}


def _pressure(rows: list, today: int) -> dict:
    """One item's supply_flow_daily rows (day, new_low_units, new_units, pairs, span_ms) -> the pressure dict."""
    if not rows:
        return _unmodelled("no supply-flow data for this item here")
    pairs = sum(int(r["pairs"]) for r in rows)
    hours = sum(int(r["span_ms"]) for r in rows) / 3_600_000
    newest = max(int(r["day"]) for r in rows)
    if today - newest > UNDERCUT_MAX_AGE_DAYS:
        return _unmodelled(f"supply-flow data is stale (newest {today - newest} days old)", pairs=pairs,
                           hours=round(hours, 1))
    if pairs < UNDERCUT_MIN_PAIRS or hours < UNDERCUT_MIN_HOURS:
        return _unmodelled(f"too little supply-flow data ({pairs} snapshot pair(s) over {hours:.0f} h; "
                           f"{UNDERCUT_MIN_PAIRS} over {UNDERCUT_MIN_HOURS:g} h needed)", pairs=pairs,
                           hours=round(hours, 1))
    low = sum(int(r["new_low_units"]) for r in rows)
    new = sum(int(r["new_units"]) for r in rows)
    per_day = low / (hours / 24)
    return {"known": True, "per_day": round(per_day, 2), "new_per_day": round(new / (hours / 24), 2),
            "undercut_share_of_new": round(low / new, 3) if new else None, "pairs": pairs, "hours": round(hours, 1),
            "days": len(rows), "source": "supply flow (observed snapshots)", "estimate": True,
            "basis": (f"~{per_day:.3g} units/day newly posted below the cheapest price ({low} units in {pairs} snapshot "
                      f"pairs over {hours:.0f} h); an estimate: postings bought before the next snapshot are missed, "
                      "a seller reposting lower is counted again")}


def undercut_pressure(repo, market_id: str, item_key: str, now: int, days: int = UNDERCUT_DAYS) -> dict:
    """How fast new stock arrives BELOW the cheapest price of an item at a house (units/day), from
    market/flow.py's supply_flow_daily. {"known", "per_day" (None when not derivable), "pairs", "hours",
    "basis" | "reason", "needs"}. Never a guess: too little, stale or no data -> known False with the reason."""
    return undercut_pressure_many(repo, market_id, [item_key], now, days).get(item_key) or _unmodelled(
        "no supply-flow data for this item here")


def undercut_pressure_many(repo, market_id: str, keys: list[str], now: int, days: int = UNDERCUT_DAYS) -> dict[str, dict]:
    """undercut_pressure for many items in one statement per 400 keys: {item_key: pressure}."""
    today = now // DAY_MS
    out: dict[str, dict] = {}
    keys = list(dict.fromkeys(str(k) for k in keys))
    by: dict[str, list] = {}
    try:
        for i in range(0, len(keys), 400):
            chunk = keys[i:i + 400]
            for r in repo.query(
                    "SELECT item_key, day, new_low_units, new_units, pairs, span_ms FROM supply_flow_daily WHERE "
                    f"market_id=? AND day BETWEEN ? AND ? AND item_key IN ({','.join('?' * len(chunk))})",
                    (market_id, today - days, today, *chunk)):
                by.setdefault(r["item_key"], []).append(r)
    except Exception as e:  # noqa: BLE001 - no flow table (older database): unmodelled, said so
        log.debug("undercut_pressure: supply flow unreadable (%s)", e)
        return {k: _unmodelled("supply-flow table not available") for k in keys}
    for k in keys:
        out[k] = _pressure(by.get(k, []), today)
    return out


def undercut_rate(rate_per_day: float | None, undercut: dict | None) -> dict:
    """The sales rate left for the standing queue and you once new cheaper stock is served first.
    -> {"rate" (never above rate_per_day; None when that is unknown), "days_basis": "fixed_queue" |
    "undercut_adjusted", "undercut_per_day", "caveats": [{"code", "text", ...}], "undercut": the pressure}."""
    if not rate_per_day or rate_per_day <= 0:
        return {"rate": None, "days_basis": None, "undercut_per_day": None, "caveats": [], "undercut": undercut}
    if not undercut or not undercut.get("known") or undercut.get("per_day") is None:
        why = (undercut or {}).get("reason") or "no undercut measurement was given"
        return {"rate": rate_per_day, "days_basis": "fixed_queue", "undercut_per_day": None, "undercut": undercut,
                "caveats": [{"code": "undercut_unmodelled", "text": UNDERCUT_TEXT["undercut_unmodelled"],
                             "reason": why, "needs": UNDERCUT_NEEDS}]}
    u = max(0.0, float(undercut["per_day"]))
    cap = MAX_UNDERCUT_SHARE * rate_per_day
    cav = []
    if u >= cap:
        cav.append({"code": "undercut_saturated", "text": UNDERCUT_TEXT["undercut_saturated"],
                    "undercut_per_day": round(u, 2), "sales_per_day": rate_per_day})
    return {"rate": rate_per_day - min(u, cap), "days_basis": "undercut_adjusted", "undercut_per_day": round(u, 2),
            "caveats": cav, "undercut": undercut}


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


def _deposit_ranking(cands: list[dict], deposit_cost, raw: list[tuple] | None = None) -> dict:
    """Attach each candidate's own expected deposit cost and say whether the ranking can use it."""
    if deposit_cost is None:
        return {"used": False, "reason": "no deposit model given: ranked before the deposit"}
    cache: dict[int, dict | None] = {}
    unknown: str | None = None
    for i, c in enumerate(cands):
        ahead = int(c["units_ahead"])
        if ahead not in cache:
            try:
                cache[ahead] = deposit_cost(ahead)
            except Exception as exc:  # noqa: BLE001 - an unreadable deposit is unknown, never 0
                log.warning("best_post_price: expected deposit cost failed: %s", exc)
                cache[ahead] = None
        r = cache[ahead]
        if not r or not r.get("known") or r.get("cost") is None:
            c["deposit_expected_cost"] = None
            if unknown is None:
                unknown = (r or {}).get("basis") or "expected deposit cost not estimable"
            continue
        cost = int(r["cost"])
        # the same unrounded days, profit and revenue (and the same 0.25-day floor) as the before-deposit per day,
        # so a zero expected cost gives exactly the before-deposit figures
        d_raw, p_raw, r_raw = raw[i] if raw else (c["days"], c["profit"], c["revenue"])
        days = max(float(d_raw), 0.25)
        c["deposit_expected_cost"] = cost
        c["deposit_expiries"] = r.get("expiries")
        c["deposit_p_sell"] = r.get("p")
        if c["profit"] is not None:
            c["profit_after_deposit"] = c["profit"] - cost
            c["per_day_after_deposit"] = round((p_raw - cost) / days)
        c["revenue_after_deposit"] = c["revenue"] - cost
        c["revenue_per_day_after_deposit"] = round((r_raw - cost) / days)
    if unknown is not None:
        return {"used": False, "reason": f"fallback to before-deposit ranking: {unknown}"}
    return {"used": True, "reason": "each price ranked after its own expected deposit cost (deposit x expected "
                                    "expiries before a sale, which depend on the units listed below it)"}


def best_post_price(listings: list, units: int, rate_per_day: float | None, cut: float, cost: int | None = None,
                    market_value: int | None = None, share: float = SHARE, share_basis: dict | None = None,
                    undercut: dict | None = None, deposit_cost=None) -> dict | None:
    """listings: the current listings (unit, quantity), any order. units: how many you post. rate_per_day: the
    item's sales per day (the low end). share: your share of those sales (demand.share(estimate)); share_basis:
    what it rests on (the estimate's share_basis), passed through to the result so the page can label it.
    undercut: undercut_pressure(...) for the item (optional). Given and known: days use the rate left after the
    new cheaper stock (never shorter than without it; each candidate keeps `days_fixed_queue`). Not given or not
    derivable: the numbers are the fixed-queue ones and the result carries the caveat `undercut_unmodelled`.
    cost: what the units cost you. None = unknown: `profit` and `per_day` are then None (never the revenue shown
    as profit, GF-13), `cost_known` is False, and the price is chosen by revenue per day.
    deposit_cost: optional callable(units_ahead) -> an expiry.DepositRisk.assess result for posting `units` with that
    many units listed cheaper. Given: each candidate gets `deposit_expected_cost` (None when not estimable, never 0
    for unknown) and, when known, `profit_after_deposit`, `per_day_after_deposit`, `revenue_after_deposit`,
    `revenue_per_day_after_deposit` (`profit` / `per_day` / `revenue` stay BEFORE the deposit). The price is then
    ranked after its own expected deposit cost, unless any candidate's is unknown (fallback, said in
    `deposit_ranking`).
    -> {"best", "candidates": [...], "days_basis", "caveats", "cost_known", "ranked_on", "deposit_ranking"} or None
    when there's no sales rate."""
    if not rate_per_day or rate_per_day <= 0 or units <= 0:
        return None
    ls = sorted((int(l.unit), int(l.quantity)) for l in listings if getattr(l, "unit", None) and l.quantity > 0)
    prices = {p - 1 for p, _ in ls if p > 1}
    if market_value:
        prices.add(int(market_value))
    if not prices:
        return None
    uc = undercut_rate(rate_per_day, undercut)
    adjusted = uc["days_basis"] == "undercut_adjusted"
    mine_fixed = rate_per_day * share
    mine = uc["rate"] * share
    cost_known = cost is not None
    meta = {"days_basis": uc["days_basis"], "caveats": list(uc["caveats"]), "cost_known": cost_known}
    if not cost_known:
        meta["caveats"].append({"code": "cost_unknown", "text": "your cost is unknown: profit not computed; the "
                                                                "price is chosen by revenue per day after the cut"})
    if adjusted:
        meta["undercut"] = uc["undercut"]
    cands = []
    raw: list[tuple] = []                                # unrounded (days, profit, revenue) per candidate
    for p in sorted(prices):
        ahead = sum(q for u, q in ls if u < p)          # sold before yours (cheapest first)
        days = (ahead + units) / mine
        net = p * (1 - cut)
        revenue = net * units
        profit = (net - cost) * units if cost is not None else None
        c = {"price": p, "units_ahead": ahead, "days": round(days, 2),
             "profit": round(profit) if profit is not None else None,
             "per_day": round(profit / max(days, 0.25)) if profit is not None else None,
             "revenue": round(revenue), "revenue_per_day": round(revenue / max(days, 0.25)), "ok": days <= MAX_DAYS}
        if adjusted:
            c["days_fixed_queue"] = round((ahead + units) / mine_fixed, 2)
        cands.append(c)
        raw.append((days, profit, revenue))
    dr = _deposit_ranking(cands, deposit_cost, raw)
    meta["deposit_ranking"] = dr
    after = dr["used"]
    pkey = "profit_after_deposit" if after else "profit"
    rank = ("per_day" if cost_known else "revenue_per_day") + ("_after_deposit" if after else "")
    meta["ranked_on"] = rank
    if deposit_cost is not None and not after:
        meta["caveats"].append({"code": "deposit_not_ranked", "text": "the price is ranked before the deposit: "
                                + dr["reason"]})
    ok = ([c for c in cands if c["ok"] and c[pkey] > 0] if cost_known else []) or [c for c in cands if c["ok"]]
    if not ok:
        return {"best": None, "candidates": cands[:12], "why": f"no price sells {units} within {int(MAX_DAYS)} days",
                **meta}
    best = max(ok, key=lambda c: (c[rank], c["price"]))
    if after and cost_known and best[pkey] <= 0:
        # every price loses money once its deposit risk is counted: the smallest TOTAL loss, not the smallest loss
        # a day (a loss spread over more days would otherwise look smaller)
        best = max(ok, key=lambda c: (c[pkey], c["price"]))
    if after:
        pd_key = "per_day" if cost_known else "revenue_per_day"
        plain = max(ok if not cost_known else ([c for c in cands if c["ok"] and c["profit"] > 0] or ok),
                    key=lambda c: (c[pd_key], c["price"]))
        # The deposit risk only ever argues for a lower, faster price (more units ahead of a dearer price means more
        # expiries); a dearer pick can be the one-off expected cost spread over more days looking smaller per day.
        # The guard compares with the best before-deposit price among those that still make money AFTER their own
        # deposit (0.25.0 review H1: never swap to a price that loses money once its deposit is counted).
        pool = [c for c in ok if c[pkey] > 0] if cost_known else ok
        if pool:
            guard = max(pool, key=lambda c: (c[pd_key], c["price"]))
            if best["price"] > guard["price"]:
                dr["kept_before_deposit"] = ("a dearer price only looked better because its one-off expected deposit "
                                             "cost is spread over more days; the deposit risk never raises the price")
                best = guard
        dr["best_before_deposit"] = plain["price"]
        dr["changed_price"] = plain["price"] != best["price"]
    if cost_known and best[pkey] <= 0 and not any(c[pkey] > 0 for c in ok):
        # every price that sells in time loses money against your cost: the least bad one, said so
        meta["caveats"].append({"code": "no_profitable_price", "text": "no price that sells in time covers your "
                                "cost after the AH cut: this is the smallest loss, not a profit"})
    near = sorted(cands, key=lambda c: abs(c["price"] - best["price"]))[:8]
    out = {"best": best, "candidates": sorted(near, key=lambda c: c["price"]), "share": share,
           "rate_per_day": rate_per_day, "max_days": MAX_DAYS, **meta}
    if share_basis is not None:
        out["share_basis"] = share_basis
    return out

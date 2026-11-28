"""Price safeguards for crafting: each recipe gets checks saying when its numbers can't be trusted.

`block` checks keep a recipe out of the budget plan (unless you ask to include them); `warn` checks
are shown next to the recipe so you look before buying. The valuation already falls back to the
30-day median on a spike (see CurrentMarketProvider(selling=True)); these checks catch what that
can't, like an item with little history here. For those, the price is checked against the same item
on other houses and similar items (market/shrinkage.py): a `shrunk_price` check carries the
`value_factor` the budget plan sells at, and only contradictory or missing evidence blocks."""
from __future__ import annotations

from statistics import median

from ..market.history import epoch_day

EXTREME_ROI = 3.0           # a return above 300% is usually a mispriced listing, not a real margin
FAR_ABOVE = 5.0             # this many times the usual price elsewhere
MIN_OWN_DAYS = 3            # fewer days of history than this: contradictions block (and no evidence at all blocks)
TRUST_OWN_DAYS = 7          # with this much history here, this house's own price wins over others'


def other_houses_price(repo, market_id: str, item_id: int, now: int) -> tuple[int, int] | None:
    """Typical price of the item on the other auction houses over 30 days: (median, houses)."""
    today = epoch_day(now)
    per: dict[str, list[int]] = {}
    others = [r["market_id"] for r in repo.query("SELECT market_id FROM market WHERE market_id!=?", (market_id,))]
    if not others:
        return None
    # one indexed probe per house (market_id, item_key, day): "market_id != ?" scanned the whole table
    for r in repo.query(f"SELECT market_id, market_value FROM price_daily WHERE market_id IN ({','.join('?' * len(others))}) "
                        "AND item_key=? AND day BETWEEN ? AND ? AND market_value > 0",
                        (*others, str(item_id), today - 30, today)):
        per.setdefault(r["market_id"], []).append(r["market_value"])
    if not per:
        return None
    return round(median(median(v) for v in per.values())), len(per)


def craft_checks(repo, history, market_id: str, now: int, result, own_days: int, memo: dict | None = None) -> list[dict]:
    """Checks for one CraftResult; `own_days` is its main output's days of history here. `memo`
    carries material medians between recipes."""
    memo = {} if memo is None else memo
    checks: list[dict] = []
    if not result.complete or not result.outputs:
        return checks
    main = result.outputs[0]
    pp = main.price
    if main.disposition == "auction" and pp is not None:
        from_now = pp.method == "current_market"
        if own_days < TRUST_OWN_DAYS and (result.profit or 0) > 0:
            checks.extend(_shrink_checks(repo, market_id, now, result, main, pp, own_days, memo, from_now))
        if pp.method == "historical_median_30d" and any("30-day median" in n for n in pp.notes):
            checks.append({"code": "sell_price_spiked", "level": "info", "detail": pp.notes[0]})
    checks.extend(_trust_checks(result))
    for rl in result.reagents:
        p = rl.price
        if p is None or p.method != "current_market":
            continue
        # only materials whose current price is far above usual: the cost is probably overstated
        if rl.item_id not in memo:
            memo[rl.item_id] = history.summary(market_id, str(rl.item_id), epoch_day(now))["median_30d"]
        med = memo[rl.item_id]
        if med and p.value >= FAR_ABOVE * med:
            checks.append({"code": "material_spiked", "level": "warn", "item_id": rl.item_id,
                           "detail": f"material {rl.item_id} costs {p.value}c now, {p.value / med:.0f}x its 30-day "
                                     f"median ({med}c), so the cost is probably overstated: wait, or check it in game"})
    if result.roi is not None and result.roi > EXTREME_ROI:
        checks.append({"code": "extreme_return", "level": "warn",
                       "detail": f"a {result.roi:.0%} return is unusually high: check the sell price in game before buying"})
    return checks


NOW_VS_BASIS = 1.25        # a material costs this much more today than the price the craft was costed at


def _trust_checks(result) -> list[dict]:
    """Checks from the shared trust model (market/quote.py) on the materials:
    - material_now_vs_basis (GI-042): costed at its median (the "historical" method) while it is listed,
      or was last seen, at 1.25x+ that: warn, with the profit at today's price (`profit_now`);
    - material_not_current (GI-002): no current price, so it was costed from the last price seen or the
      median (the higher of them): warn, re-scan before buying."""
    out, delta, lines = [], 0, []
    for rl in result.reagents:
        p = rl.price
        q = getattr(p, "quote", None) if p is not None else None
        if q is None:
            continue
        if p.method == "historical_median_30d":
            now_v = q.live_value or q.last_seen
            if now_v and p.value and now_v >= NOW_VS_BASIS * p.value:
                delta += (now_v - p.value) * rl.quantity
                lines.append(f"material {rl.item_id} is {'listed now' if q.live_value else 'last seen'} at {now_v}c, "
                             f"{now_v / p.value:.1f}x the {p.value}c median it was costed at")
        elif q.basis in ("last_seen", "median"):
            out.append({"code": "material_not_current", "level": "warn", "item_id": rl.item_id,
                        "flags": list(q.flags), "age_s": q.age_s,
                        "detail": f"material {rl.item_id} isn't listed now: costed at {p.value}c from its {q.label}"
                                  + ("; " + q.notes[0] if q.notes else "") + ". Re-scan the AH before buying"})
    if lines:
        now_profit = (result.profit - delta) if result.profit is not None else None
        out.append({"code": "material_now_vs_basis", "level": "warn", "profit_now": now_profit,
                    "detail": "; ".join(lines) + (f": profit at today's prices {now_profit}c, not {result.profit}c"
                                                  if now_profit is not None else "")})
    return out


def _shrink_checks(repo, market_id: str, now: int, result, main, pp, own_days: int, memo: dict, from_now: bool) -> list[dict]:
    """Thin own history: borrow strength from other houses and similar items (market/shrinkage.py).
    Blocked only when there is nothing to check the price against, or the evidence contradicts it;
    otherwise the sell price is shrunk towards the borrowed one (value_factor < 1 when that's lower),
    and the budget plan values the craft at the shrunk price."""
    from ..market.shrinkage import Shrinker
    sh = memo.get("_shrinker")
    if sh is None or sh.market_id != market_id or sh.now != now:
        sh = memo["_shrinker"] = Shrinker(repo, market_id, now)
    est = sh.price(str(main.item_id), own_value=pp.value)
    src = est.get("sources") or {}
    houses, peers = src.get("houses"), src.get("peers")
    if est["prior"] is None:
        if from_now and own_days < MIN_OWN_DAYS:
            return [{"code": "no_price_history", "level": "block",
                     "detail": f"the sell price ({pp.value}c) comes from the latest scan alone: under "
                               f"{MIN_OWN_DAYS} days of history here, and no other house or similar item to check it against"}]
        return []
    ratio = est["ratio_own_to_prior"] or 1
    if est["contradiction"]:
        if houses and ratio >= 1:
            return [{"code": "far_above_other_houses", "level": "block" if own_days < MIN_OWN_DAYS else "warn",
                     "detail": f"sells for {pp.value}c each here, {pp.value / houses['value']:.0f}x its usual "
                               f"{houses['value']}c on {houses['houses']} other auction house(s), with only {own_days} "
                               "day(s) of history here to back it up", "shrink": _brief(est)}]
        return [{"code": "price_contradicts_prior", "level": "block" if own_days < MIN_OWN_DAYS else "warn",
                 "detail": f"sells for {pp.value}c each here, {ratio:.1f}x what " + _what(houses, peers)
                           + f" suggest ({est['prior']['value']}c), with only {own_days} day(s) of history here",
                 "shrink": _brief(est)}]
    factor = min(1.0, est["value"] / pp.value) if pp.value else 1.0
    if factor >= 0.9:
        return [{"code": "price_checked", "level": "info", "value_factor": 1.0, "shrink": _brief(est),
                 "detail": f"{own_days} day(s) of history here; " + _what(houses, peers)
                           + f" agree (estimate {est['value']}c, {est['n_eff_days']} effective days)"}]
    lost = round((main.net or 0) * (1 - factor))
    return [{"code": "shrunk_price", "level": "warn", "value_factor": round(factor, 4), "shrink": _brief(est),
             "detail": f"only {own_days} day(s) of history here: weighing in " + _what(houses, peers)
                       + f", it more likely sells for ~{est['value']}c than {pp.value}c (estimate from "
                       f"{est['n_eff_days']} effective days); profit at that price ~{(result.profit or 0) - lost}c. "
                       "The Crafting page and the budget plan use the lower price"}]


def _what(houses, peers) -> str:
    bits = []
    if houses:
        bits.append(f"{houses['houses']} other house(s)")
    if peers:
        bits.append(f"{peers['items']} similar items here")
    return " and ".join(bits) or "the borrowed evidence"


def _brief(est: dict) -> dict:
    return {"value": est["value"], "prior": (est["prior"] or {}).get("value"), "weights": est["weights"],
            "n_eff_days": est["n_eff_days"], "basis": est["basis"], "estimate": True}

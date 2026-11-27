"""Price safeguards for crafting: each recipe gets checks saying when its numbers can't be trusted.

`block` checks keep a recipe out of the budget plan (unless you ask to include them); `warn` checks
are shown next to the recipe so you look before buying. Nothing here changes a price: the valuation
already falls back to the 30-day median on a spike (see CurrentMarketProvider(selling=True)); these
checks catch what that can't, like an item with no history to compare against."""
from __future__ import annotations

from statistics import median

from ..market.history import epoch_day

EXTREME_ROI = 3.0           # a return above 300% is usually a mispriced listing, not a real margin
FAR_ABOVE = 5.0             # this many times the usual price elsewhere
MIN_OWN_DAYS = 3            # fewer days of history than this = nothing to compare against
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
        other = None
        if own_days < TRUST_OWN_DAYS and (result.profit or 0) > 0:
            other = other_houses_price(repo, market_id, main.item_id, now)
        if other and pp.value >= FAR_ABOVE * other[0]:
            checks.append({"code": "far_above_other_houses", "level": "block" if own_days < MIN_OWN_DAYS else "warn",
                           "detail": f"sells for {pp.value}c each here, {pp.value / other[0]:.0f}x its usual "
                                     f"{other[0]}c on {other[1]} other auction house(s), with only {own_days} "
                                     "day(s) of history here to back it up"})
        elif from_now and own_days < MIN_OWN_DAYS and not other:   # other houses agree: verified
            checks.append({"code": "no_price_history", "level": "block",
                           "detail": f"the sell price ({pp.value}c) comes from the latest scan alone: under "
                                     f"{MIN_OWN_DAYS} days of history here and none elsewhere to check it against"})
        if pp.method == "historical_median_30d" and any("30-day median" in n for n in pp.notes):
            checks.append({"code": "sell_price_spiked", "level": "info", "detail": pp.notes[0]})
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

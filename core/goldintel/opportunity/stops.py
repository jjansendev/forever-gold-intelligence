"""Stop conditions, computed from the row's own numbers (docs/OPPORTUNITY_LAYER.md): when to walk away.

  max_buy    the highest price per unit bought (per craft: the materials; per run: the inputs) at which the
             expected profit is still >= 0: (cost + profit) / units. The page's own buy limit is lower.
  min_sell   the lowest sale price per unit at which the expected profit is still >= 0:
             (cost + known expected deposit loss) / (units for sale x expected share sold x (1 - cut)),
             the cut from fees.cut_rate. Unsold units are counted at nothing, so it errs high.
  expires    when the row's prices stop being current: the trust model's rule (market/history.py: a price from
             the newest scan is current for NEWEST_SCAN_MAX_MS, 12 h; the source's own limit is given too).
  queue      how many more units may be listed under your price before the days to sell pass the user's
             limit, from the page's queue model (units listed cheaper sell first, then yours at your share).

Each is {"value", "basis", ...} or None with the reason in "unknown". Estimates: a stop tells you when the
plan's own arithmetic no longer holds, not that the plan is safe before it.
"""
from __future__ import annotations

import math

from ..market.history import NEWEST_SCAN_MAX_MS, STALE_AFTER_MS

SHARE = 0.25                 # the pages' default share of a market's sales (services/opportunities.SHARE)
QUEUE_TOLERANCE = 0.25       # the queue model must reproduce the page's own days this closely to be used
NO_SINGLE_PRICE = {"disenchant": "the materials sell at several prices: no single sale price to watch",
                   "shuffle": "the run sells several products: no single sale price to watch"}
NO_QUEUE = {"ah_vendor": "a vendor buys at once: there is no queue",
            "swing": "a swing trade is held for its horizon: it is not a queue",
            "disenchant": "the Disenchant page has no queue model for the materials (1 day is assumed)",
            "shuffle": "the Shuffles page has no count of cheaper listings for its products"}


def _f(v) -> float | None:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def max_buy(row: dict) -> tuple[dict | None, str | None]:
    qty, cost, profit = _f(row.get("qty")), _f(row.get("cost")), _f(row.get("profit"))
    if not qty or qty <= 0 or cost is None or profit is None:
        return None, "the row has no quantity to spread the cost over"
    unit = {"craft": "craft (its materials)", "shuffle": "run (its inputs)"}.get(str(row.get("kind")), "unit")
    now_unit = cost / qty
    value = int(math.floor((cost + profit) / qty))
    return {"value": value, "per": unit, "now": int(round(now_unit)),
            "headroom_pct": round((value - now_unit) / now_unit, 3) if now_unit > 0 else None,
            "basis": f"(cost {int(cost)} + expected profit {int(profit)}) / {qty:g}: above this per {unit} the "
                     "expected profit is negative (the sale side unchanged)"}, None


def min_sell(row: dict, ev: dict) -> tuple[dict | None, str | None]:
    kind = row.get("kind")
    if isinstance(kind, str) and kind in NO_SINGLE_PRICE:
        return None, NO_SINGLE_PRICE[kind]
    cost = _f(row.get("cost"))
    units = _f(ev.get("units_out")) or _f(row.get("qty"))
    if not units or units <= 0 or cost is None:
        return None, "the row has no quantity for sale"
    cut = _f(ev.get("cut_rate"))
    if cut is None:
        return None, "the sell house's cut is not known for this row"
    notes = []
    sold = 1.0 if kind == "ah_vendor" else _f(ev.get("sold_share"))
    if sold is None:
        sold = 1.0
        notes.append("no sell-through figure: every unit assumed to sell (the real minimum is higher)")
    if sold <= 0:
        return None, "the page expects none of the units to sell"
    dep = 0.0
    if kind not in ("ah_vendor",):
        if ev.get("deposit_known"):
            dep = _f(ev.get("deposit_cost")) or 0.0
        else:
            notes.append("deposit not known: not included (the real minimum is higher)")
    value = int(math.ceil((cost + dep) / (units * sold * (1.0 - cut))))
    now_unit = _f(ev.get("unit_sell"))
    out = {"value": value, "now": int(round(now_unit)) if now_unit else None,
           "margin_pct": round(1.0 - value / now_unit, 3) if now_unit else None,
           "cut_rate": cut, "sold_share": round(sold, 4), "deposit_loss": int(round(dep)), "notes": notes,
           "basis": f"(cost {int(cost)} + deposit loss {int(round(dep))}) / ({units:g} units x {sold:.0%} sold x "
                    f"(1 - {cut:.0%} cut)): below this per unit the expected profit is negative"}
    return out, None


def expiry(ev: dict, now: int | None = None) -> tuple[dict | None, str | None]:
    observed = ev.get("observed_at")
    if not observed:
        return None, "the page gave no observation time for this row's prices"
    observed = int(observed)
    src = ev.get("source")
    out: dict = {"value": observed + NEWEST_SCAN_MAX_MS, "observed_at": observed, "max_age_s": NEWEST_SCAN_MAX_MS // 1000,
           "basis": "a price from the newest scan counts as current for 12 h (market/history.py "
                    "NEWEST_SCAN_MAX_MS); rescan before acting on it later"}
    if src in STALE_AFTER_MS:
        out["source"] = src
        out["source_current_until"] = observed + STALE_AFTER_MS[src]
    if now is not None:
        out["age_s"] = max(0, (int(now) - observed) // 1000)
        out["expired"] = int(now) > out["value"]
    return out, None


def queue(row: dict, ev: dict, max_days: float | None) -> tuple[dict | None, str | None]:
    kind = row.get("kind")
    if isinstance(kind, str) and kind in NO_QUEUE:
        return None, NO_QUEUE[kind]
    if max_days is None:
        return None, "no limit on the days to sell is set"
    cheaper, qty = _f(ev.get("cheaper")), _f(row.get("qty"))
    if cheaper is None:
        return None, "the page gave no count of units listed cheaper for this row"
    if not qty or qty <= 0:
        return None, "the row has no quantity"
    share = _f(ev.get("share"))
    share_note = None
    if share is None or share <= 0:
        share, share_note = SHARE, "your share of sales not given by the page: its default 25% used"
    need = cheaper + qty / share                    # market sales needed before your last unit is sold
    rate = _f(ev.get("rate"))
    days_model = _f(ev.get("days_model"))
    if rate is not None and rate > 0:
        rate_basis = "the page's low-end sales a day"
        if days_model and days_model > 0 and abs(need / rate - days_model) > QUEUE_TOLERANCE * days_model:
            return None, (f"the simple queue model gives {need / rate:.1f} days where the page says "
                          f"{days_model:g}: the page models this row differently")
    elif days_model and days_model > 0:
        rate, rate_basis = need / days_model, "sales a day implied by the page's own days to sell"
    else:
        return None, "the page gave neither a sales rate nor its days to sell for this row"
    value = int(math.floor(rate * float(max_days) - need))
    out = {"value": max(0, value), "max_days": max_days, "cheaper_now": int(cheaper), "rate_per_day": round(rate, 2),
           "share": share, "estimate": True,
           "basis": f"{rate:.1f} sold a day ({rate_basis}) x {max_days:g} days, less the {int(cheaper)} already "
                    f"cheaper and your {qty:g} at a {share:.0%} share: more undercutting units than this and it "
                    "takes longer than your limit"}
    if share_note:
        out["note"] = share_note
    return out, None


def compute(row: dict, ev: dict | None = None, *, max_days: float | None = None, now: int | None = None) -> dict:
    """Every stop for one board row. Unknown stops are None, with the reason under "unknown"."""
    ev = ev or {}
    out: dict = {"unknown": {}}
    for name, (value, why) in (("max_buy", max_buy(row)), ("min_sell", min_sell(row, ev)),
                               ("expires", expiry(ev, now)), ("queue", queue(row, ev, max_days))):
        out[name] = value
        if value is None:
            out["unknown"][name] = why or "not computable"
    return out

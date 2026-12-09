"""Can this player do this trade at all? Hard gates with reasons, checked before any scoring
(docs/OPPORTUNITY_LAYER.md). A gate either passes, fails with a reason, or is NOT APPLIED with the reason
(e.g. no gold snapshot: the capital gate cannot be checked, and says so). A failing row is never ranked and
never dropped: it is returned with its reasons.

The context (`ctx`, gathered by services/opportunities.py):
  gold             liquid gold in copper (latest gold snapshot of each character, summed), or None
  gold_basis       where that figure comes from
  max_trade_share  the largest share of the gold one trade may tie up (0..1), or None
  max_days         the longest acceptable days until the gold is back
  min_conf         the lowest acceptable confidence
  access           {house: True | False | None}: can one of your characters trade there (None: not known)
  level            {house: the highest level of your characters there, or None}
  now              ms
"""
from __future__ import annotations

import math

from . import stops

# The risk preference's limits follow the Flipping strategies of the same temper (flipping/engine.STRATEGIES:
# conservative 0.6 / 3 days, balanced 0.4 / 7 days, aggressive 0.3 / 14 days); a test keeps them in step.
PROFILES = {"bold": {"min_conf": 0.3, "max_days": 14.0, "like": "aggressive"},
            "balanced": {"min_conf": 0.4, "max_days": 7.0, "like": "balanced"},
            "cautious": {"min_conf": 0.6, "max_days": 3.0, "like": "conservative"}}
DEFAULT_MAX_TRADE_SHARE = 0.25
GATES = ("profit", "risk_adjusted", "capital", "trade_share", "access_buy", "access_sell", "recipe", "level",
         "days", "confidence", "fresh")


def _gate(name: str, ok: bool | None, detail: str) -> dict:
    return {"gate": name, "ok": ok, "detail": detail}


def _g(c: float) -> str:
    return f"{c / 10000:,.2f}g"


def check(row: dict, ctx: dict, ev: dict | None = None, ce: float | None = None) -> dict:
    """-> {"ok", "reasons" (failed gates), "not_applied" (gates that could not be checked), "gates"}.
    `ce`: the certainty equivalent at the user's risk setting (opportunity/score.py), when computed."""
    ev = ev or {}
    gates: list[dict] = []
    cost, profit = float(row.get("cost") or 0), float(row.get("profit") or 0)

    gates.append(_gate("profit", profit > 0, "expected profit is positive" if profit > 0 else
                       f"expected profit is {int(profit)}c: not a trade to recommend"))
    if ce is None:
        gates.append(_gate("risk_adjusted", None, "no worst likely profit to adjust for risk"))
    else:
        gates.append(_gate("risk_adjusted", ce > 0, "still positive after your risk adjustment" if ce > 0 else
                           f"after your risk adjustment it is worth {int(round(ce))}c: the worst likely profit "
                           f"({row.get('p10')}c) outweighs the expected one at this risk setting"))

    gold = ctx.get("gold")
    if gold is None:
        gates.append(_gate("capital", None, ctx.get("gold_basis") or "your gold is not known: not checked"))
        gates.append(_gate("trade_share", None, "your gold is not known: the per-trade share is not checked"))
    else:
        ok = cost <= gold
        gates.append(_gate("capital", ok, f"needs {_g(cost)}, you have {_g(gold)}" if ok else
                           f"needs {_g(cost)} but you have {_g(gold)} ({ctx.get('gold_basis') or 'gold snapshot'})"))
        share = ctx.get("max_trade_share")
        if share is None:
            gates.append(_gate("trade_share", None, "no per-trade share limit set"))
        else:
            cap = gold * float(share)
            ok = cost <= cap
            detail = f"{cost / gold:.0%} of your gold (limit {float(share):.0%})" if gold > 0 else "you have no gold"
            qty = float(row.get("qty") or 0)
            if not ok and qty > 1 and cost > 0 and gold > 0:
                fit = int(math.floor(qty * cap / cost))
                detail += (f"; about {fit} of the {qty:g} units would fit (the profit is not rescaled here: "
                           "size it on the strategy's page)" if fit >= 1 else "; not even one unit fits the limit")
            gates.append(_gate("trade_share", ok, detail))

    access = ctx.get("access") or {}
    for side, house in (("buy", row.get("buy_at")), ("sell", row.get("sell_at"))):
        name = f"access_{side}"
        if not house or house == "vendor":
            gates.append(_gate(name, True, "a vendor: any character"))
            continue
        a = access.get(house)
        if a is None:
            gates.append(_gate(name, None, "no character data: house access not checked"))
        else:
            gates.append(_gate(name, bool(a), f"one of your characters can {side} at {house}" if a else
                               f"none of your characters can {side} at {house}"))

    if row.get("kind") == "craft":
        known = ev.get("known")
        if known is None:
            gates.append(_gate("recipe", None, "no per-character recipe data: not checked"))
        else:
            gates.append(_gate("recipe", bool(known), "a character that can sell here knows the recipe" if known else
                               f"no character that can sell here knows this {row.get('profession') or ''} recipe".replace("  ", " ")))
    else:
        gates.append(_gate("recipe", True, "no recipe needed"))

    need = ev.get("required_level")
    if need is None:
        gates.append(_gate("level", None, "the data has no required level for this row"))
    else:
        have = (ctx.get("level") or {}).get(row.get("sell_at"))
        if have is None:
            gates.append(_gate("level", None, f"needs level {need}; your characters' levels are not known"))
        else:
            gates.append(_gate("level", have >= need, f"needs level {need}, your highest here is {have}"))

    days, max_days = float(row.get("days") or 0), ctx.get("max_days")
    if max_days is None:
        gates.append(_gate("days", None, "no limit on the days to sell set"))
    else:
        gates.append(_gate("days", days <= float(max_days), f"{days:g} days until the gold is back (limit {float(max_days):g})"))

    conf, min_conf = row.get("conf"), ctx.get("min_conf")
    if conf is None:
        gates.append(_gate("confidence", False, "the row has no confidence figure"))
    elif min_conf is None:
        gates.append(_gate("confidence", None, "no minimum confidence set"))
    else:
        gates.append(_gate("confidence", float(conf) >= float(min_conf), f"confidence {float(conf):.2f} (minimum {float(min_conf):.2f})"))

    exp, why = stops.expiry(ev, ctx.get("now"))
    if exp is None or "expired" not in exp:
        gates.append(_gate("fresh", None, why or "the current time was not given: freshness not checked"))
    elif exp["expired"] or "stale" in (ev.get("flags") or []):
        gates.append(_gate("fresh", False, f"the prices are {exp['age_s'] / 3600:.1f} h old: past the "
                                           f"{exp['max_age_s'] // 3600} h a scan stays current; rescan first"))
    else:
        gates.append(_gate("fresh", True, f"prices {exp['age_s'] / 3600:.1f} h old"))

    failed = [g for g in gates if g["ok"] is False]
    return {"ok": not failed, "reasons": [f"{g['gate']}: {g['detail']}" for g in failed],
            "failed": [g["gate"] for g in failed],
            "not_applied": [f"{g['gate']}: {g['detail']}" for g in gates if g["ok"] is None], "gates": gates}

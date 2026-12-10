"""The working set of a conversation: the rows the last answer showed, kept so a follow-up re-checks or
re-filters THOSE rows instead of starting again ("cheaper alternative", "safer options", "can I do this with my
mage", "what if I only have 100 gold", "is this still profitable").

Stored with the assistant message (advisor_message.tool_json["working_set"], where the recommendations already
live; no new table): {"tool", "args", "rows", "at"}. Each row is the same small shape whatever tool it came from:
  kind, id, name, cost, profit, p10, risk, conf, evidence, data_age, stale, profession, over_your_gold,
  above_your_level
Numbers are copied from the tool result as given (copper; never recomputed). A value the tool did not give is
absent, never 0.
"""
from __future__ import annotations

from typing import Any

from ..money import format_copper

MAX_ROWS = 10
# tools whose rows can be fetched again with the same arguments (the follow-up re-checks them)
REFETCH = ("list_flips", "list_cross_ah_flips", "list_crafts", "get_opportunities", "list_vendor_flips",
           "list_swing_trades", "list_disenchants", "list_shuffles", "capital_plan", "compare_strategies",
           "build_gold_plan", "get_market_signals")
_RISK = {"low": 0, "medium": 1, "high": 2}
_KEEP = ("evidence", "data_age", "stale", "over_your_gold", "over_capital_limit", "above_your_level", "observed_at")


def _row(kind: str, rid: Any, name: Any, src: dict, **nums: Any) -> dict:
    out: dict = {"kind": kind, "id": str(rid) if rid is not None else None, "name": name}
    for k, v in nums.items():
        if v is not None and not isinstance(v, bool):
            out[k] = v
    for k in _KEEP:
        if src.get(k) is not None:
            out[k] = src[k]
    return out


def rows_of(name: str, out: Any) -> list[dict]:
    """The rows a tool result recommends, in one shape (empty when it recommends none)."""
    if not isinstance(out, dict) or out.get("error"):
        return []
    rows: list[dict] = []
    if name == "list_flips":
        for o in out.get("opportunities") or []:
            rows.append(_row("flip", o.get("item_key"), o.get("name") or o.get("item_key"), o,
                             cost=o.get("acquisition_cost"), profit=o.get("expected_net_profit"), risk=o.get("risk"),
                             conf=o.get("confidence")))
    elif name == "list_cross_ah_flips":
        for o in out.get("opportunities") or []:
            rows.append(_row("cross", f"{o.get('item_key')}|{o.get('direction')}", o.get("name") or o.get("item_key"), o,
                             cost=o.get("cost"), profit=o.get("profit"), risk=o.get("risk"), conf=o.get("confidence")))
    elif name == "list_crafts":
        src = out.get("best") or out.get("rows") or ((out.get("can_craft") or {}).get("rows") or [])
        for o in src:
            rows.append(_row("craft", o.get("recipe_id"), o.get("name"), o, cost=o.get("material_cost"),
                             profit=o.get("profit"), conf=o.get("confidence"), profession=o.get("profession")))
    elif name == "get_opportunities":
        for o in out.get("actions") or out.get("rows") or []:
            rows.append(_row(o.get("kind") or "opportunity", o.get("id") or o.get("name"), o.get("name"), o,
                             cost=o.get("cost"), profit=o.get("profit"), p10=o.get("p10"),
                             conf=o.get("conf") if o.get("confidence") is None else o.get("confidence"),
                             profession=o.get("profession")))
        if out.get("id") and out.get("kind"):                   # one explained row
            rows.append(_row(out["kind"], out["id"], out.get("name"), out, cost=out.get("cost"), profit=out.get("profit"),
                             p10=out.get("p10"), conf=out.get("confidence"), profession=out.get("profession")))
    elif name == "list_vendor_flips":
        for o in out.get("vendor_to_ah") or []:
            rows.append(_row("vendor", o.get("item_id"), o.get("name"), o, cost=o.get("vendor_price"),
                             profit=o.get("profit_per_unit"), conf=o.get("confidence")))
        for o in out.get("ah_to_vendor") or []:
            rows.append(_row("vendor", o.get("item_id"), o.get("name"), o, cost=o.get("cost"), profit=o.get("profit"),
                             conf=o.get("confidence")))
    elif name == "list_swing_trades":
        for o in out.get("opportunities") or []:
            rows.append(_row("swing", o.get("item_key"), o.get("name"), o, cost=o.get("cost"),
                             profit=o.get("expected_profit"), conf=o.get("confidence")))
    elif name == "list_disenchants":
        for o in out.get("rows") or []:
            rows.append(_row("disenchant", o.get("item_key"), o.get("name"), o, cost=o.get("cost"), profit=o.get("profit"),
                             conf=o.get("confidence"), profession="Enchanting"))
    elif name == "list_shuffles":
        for o in out.get("shuffles") or []:
            rows.append(_row("shuffle", o.get("start_item"), o.get("name"), o, cost=o.get("spend_per_run"),
                             profit=o.get("profit_per_run"), conf=o.get("confidence"),
                             profession=", ".join(o.get("professions") or []) or None))
    elif name == "capital_plan":
        for a in out.get("allocations") or []:
            rows.append(_row("capital", a.get("item_key"), a.get("name") or a.get("item_key"), a, cost=a.get("cost"),
                             profit=a.get("expected_profit"), risk=a.get("risk"), conf=a.get("confidence")))
    elif name == "compare_strategies":
        for o in out.get("rows") or []:
            rows.append(_row(o.get("strategy") or "strategy", f"{o.get('strategy')}:{o.get('name')}", o.get("name"), o,
                             cost=o.get("capital"), profit=o.get("profit"), risk=o.get("risk"),
                             conf=o.get("confidence")))
    elif name == "build_gold_plan":
        st = (out.get("stages") or [{}])[0]
        for p in st.get("positions") or []:
            rows.append(_row(p.get("kind") or "plan", p.get("id"), p.get("name"), p, cost=p.get("cost"),
                             profit=p.get("expected_profit"), p10=p.get("worse_profit"), conf=p.get("conf")))
    elif name == "get_market_signals":
        for k in ("shortage", "dips", "demand_jumps", "gaps"):
            for o in out.get(k) or []:
                rows.append(_row(f"signal:{k}", o.get("item_key"), o.get("name"), o, conf=o.get("confidence")))
    return rows[:MAX_ROWS]


def build(outputs: list[tuple[str, dict, Any]], now: int) -> dict | None:
    """The working set of an answer: the first tool result (in call order) that recommends rows."""
    for name, args, out in outputs:
        rows = rows_of(name, out)
        if rows:
            return {"tool": name, "args": dict(args or {}), "rows": rows, "at": now}
    return None


def _line(r: dict) -> str:
    bits = []
    if r.get("cost") is not None:
        bits.append(f"cost {format_copper(r['cost'])}")
    if r.get("profit") is not None:
        bits.append(f"expected profit {format_copper(r['profit'])} (estimate)")
    if r.get("p10") is not None:
        bits.append(f"worse case {format_copper(r['p10'])}")
    if r.get("risk"):
        bits.append(f"risk {r['risk']}")
    if r.get("conf") is not None:
        bits.append(f"confidence {r['conf']}")
    bits.append(str(r.get("data_age") or "data age unknown") + ("; stale" if r.get("stale") else ""))
    return f"- {r.get('name') or r.get('id')}: " + ", ".join(bits)


def _safety(r: dict) -> tuple:
    """Safest first: fresh rows backed by current data, low risk, a worse case above zero, high confidence."""
    p10 = r.get("p10")
    return (bool(r.get("stale")), r.get("evidence") != "supported by current data", _RISK.get(str(r.get("risk")), 1),
            p10 is not None and p10 <= 0, -(r.get("conf") or 0))


def followup(fu: str, ws: dict, now_rows: list[dict] | None, *, bankroll: int | None = None,
             character: dict | None = None) -> tuple[list[str], list[dict]]:
    """Lines answering a follow-up about the working set, and the rows they show (the next working set).
    `now_rows` are the same tool's rows fetched again this turn: every figure shown is a current one; the
    previous answer's rows only say WHICH rows (by id) the follow-up is about."""
    then = [r for r in ws.get("rows") or [] if isinstance(r, dict)]
    now = now_rows or []
    ids = [r.get("id") for r in then]
    cur = {r.get("id"): r for r in now}
    same = [cur[i] for i in ids if i in cur]
    gone = [r.get("name") or r.get("id") for r in then if r.get("id") not in cur]
    lines: list[str] = []

    def gone_line() -> None:
        if gone:
            lines.append("No longer in the current list (they no longer pass the filters or their data changed; "
                         "don't act on the earlier figures): " + ", ".join(str(g) for g in gone[:5]) + ".")
    if fu == "recheck":
        lines.append("Re-checked the rows of my previous answer against the current data:")
        for c in same:
            if c.get("profit") is None:
                verdict = "profit unknown now (missing)"
            elif c.get("stale"):
                verdict = "the current figure is stale: rescan before acting"
            elif c["profit"] > 0:
                verdict = "still profitable on the current data (an estimate)"
            else:
                verdict = "no longer profitable on the current data"
            lines.append(_line(c) + f" — {verdict}.")
        gone_line()
        return lines, same
    if fu == "budget" and bankroll is not None:
        fit = [r for r in same if r.get("cost") is not None and r["cost"] <= bankroll]
        lines.append(f"Of my previous suggestions, {len(fit)} fit {format_copper(bankroll)} at today's costs:")
        lines += [_line(r) for r in fit[:5]]
        too = [r for r in same if r.get("cost") is not None and r["cost"] > bankroll]
        if too:
            lines.append("Over that budget: " + ", ".join(str(r.get("name")) for r in too[:5]) + ".")
        unknown = [r for r in same if r.get("cost") is None]
        if unknown:
            lines.append("Cost unknown (missing) for: " + ", ".join(str(r.get("name")) for r in unknown[:5]) + ".")
        gone_line()
        return lines, fit
    if fu == "cheaper":
        costs = [r["cost"] for r in same if r.get("cost") is not None]
        if not costs:
            return ["None of my previous suggestions has a current cost to compare with (missing)."], []
        floor = min(costs)
        alt = sorted((r for r in now if r.get("cost") is not None and r["cost"] < floor and r.get("id") not in ids),
                     key=lambda r: r["cost"])
        if not alt:
            return [f"Nothing in the current data costs less than the cheapest of my suggestions "
                    f"({format_copper(floor)} today): no cheaper alternative (missing)."], []
        lines.append(f"Cheaper than the cheapest I suggested ({format_copper(floor)} today), cheapest first:")
        lines += [_line(r) for r in alt[:5]]
        return lines, alt[:5]
    if fu == "safer":
        ranked = sorted(same or now, key=_safety)
        lines.append("The same suggestions, safest first (current data, then low risk, a worse case above zero, "
                     "high confidence):" if same else "Safest first in the current data (current data, then low "
                     "risk, a worse case above zero, high confidence):")
        lines += [_line(r) for r in ranked[:5]]
        gone_line()
        return lines, ranked[:5]
    if fu == "eligible":
        ch = character or {}
        gold = ch.get("gold")
        profs = {str(p.get("name")).lower() for p in ch.get("professions") or [] if isinstance(p, dict)}
        lines.append(f"My previous suggestions checked against {ch.get('name') or 'the selected character'}:")
        for c in same:
            why = []
            if c.get("cost") is not None and gold is not None:
                why.append("affordable with your gold" if c["cost"] <= gold else "costs more than your gold")
            elif gold is None:
                why.append("your gold was never recorded (missing)")
            need = c.get("profession")
            if need:
                if not profs:
                    why.append(f"needs {need}; your professions were never recorded (missing)")
                else:
                    has = all(n.strip().lower() in profs for n in str(need).split(","))
                    why.append(f"needs {need}: " + ("you have it" if has else "not recorded for this character"))
            lines.append(_line(c) + (" — " + "; ".join(why) if why else "") + ".")
        gone_line()
        return lines, same
    return lines, []

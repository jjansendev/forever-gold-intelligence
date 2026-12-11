"""Session planner: one play session's ordered checklist (docs/SESSION_PLANNER.md).

Inputs: the minutes you have, your gold (default: the account's gold from the latest snapshots, flipping/capital
.bankroll), free bag slots if known, and the characters online. Sources: the eligible Best actions of the house
(services/opportunities.best_actions: read from the board's kept build, `build_id` returned) and the opportunities
between your characters (services/alts.py).

Selection: greedy by expected profit per unit of the scarcer budget (expected profit / max(minutes / minutes
available, capital / gold)), skipping what does not fit; each action left out says why. Stock you already hold and
only sell (idle stock) has no profit figure: it is added after the profit actions while time is left.

Order (fewer trips): every auction-house buy first, grouped by house (yours first); then the mailbox; vendor
errands; crafting; then every post, grouped by house, starting where the buying ended.

Times are YOUR measured times only (docs/TIME_MODEL.md, action_time / migration 20). An action whose time is not
measured is left out unless allow_untimed: then it is listed after the timed ones and the plan says its total time
is incomplete. Profit: p50 = the row's expected profit, p10 = its worst likely profit (the board's worst_case).
Totals are sums of the steps (a sum of p10s is not the plan's 10th percentile: it is more pessimistic).

No automation: the plan is a checklist you execute; every auction-house step is one hardware press per action, by
you, in game.
"""
from __future__ import annotations

import math
from typing import Any

PHASES = ("ah", "mailbox", "vendor", "craft", "post")
PHASE_WORDS = {"ah": "Auction house: buy", "mailbox": "Mailbox", "vendor": "Vendor", "craft": "Craft",
               "post": "Auction house: post"}
TIME_PHASE = {"buy": "ah", "mail": "mailbox", "mail_send": "mailbox", "craft": "craft", "disenchant": "craft",
              "post": "post", "travel": "post", "vendor_buy": "vendor", "vendor_sell": "vendor"}
MAX_ACTIONS = 50
PRESS_NOTE = ("No automation: you do every step. Each auction-house buy and post is one hardware press by you "
              "in game; nothing is bought, posted or mailed by the app.")


def _num(v) -> float | None:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


# ── candidates: one shape for a Best action and an alt row ──────────────────
def _best_steps(r: dict) -> list[dict]:
    """A board row's steps by phase (its kind's plan: buy, mail take, craft, post)."""
    k, buy_at, sell_at, name = r.get("kind"), r.get("buy_at"), r.get("sell_at"), r.get("name") or r.get("item_key")
    plan = r.get("plan") or ""
    steps: list[dict] = []
    if k == "vendor_ah":
        steps.append({"phase": "vendor", "where": "vendor", "text": f"Buy {name} from the vendor"})
    else:
        steps.append({"phase": "ah", "where": buy_at, "one_press_each": True,
                      "text": f"Buy {'the materials' if k in ('craft', 'shuffle') else name} at {buy_at}"})
        steps.append({"phase": "mailbox", "where": "mailbox", "text": f"Take the won auctions ({name}) from the mailbox"})
    if k in ("craft", "shuffle"):
        steps.append({"phase": "craft", "where": "craft", "text": plan or f"Craft {name}"})
    elif k == "disenchant":
        steps.append({"phase": "craft", "where": "craft", "text": f"Disenchant the {name}"})
    if sell_at == "vendor" or k == "ah_vendor":
        steps.append({"phase": "vendor", "where": "vendor", "text": f"Sell {name} to a vendor"})
    else:
        steps.append({"phase": "post", "where": sell_at, "one_press_each": True, "text": f"Post {name} at {sell_at}"})
    return steps


def _attach_minutes(steps: list[dict], tsteps: list[dict] | None) -> None:
    """Spread an action's measured time steps over its plan steps: to the step it is tagged for (alts rows:
    `for_step`), else to the first plan step of its phase (None where no step of it is timed)."""
    if tsteps is None:
        for s in steps:
            s["minutes"] = None
        return
    mins = [0.0] * len(steps)
    for t in tsteps:
        m = float(t.get("count") or 0) * float(t.get("seconds_each") or 0) / 60.0
        i = t.get("for_step")
        if not isinstance(i, int) or not 0 <= i < len(steps):
            ph = TIME_PHASE.get(str(t.get("step")), "post")
            i = next((k for k, s in enumerate(steps) if s["phase"] == ph), len(steps) - 1)
        mins[i] += m
    for k, s in enumerate(steps):
        s["minutes"] = round(mins[k], 2)


def _travel(tsteps: list[dict] | None) -> tuple[float, float | None]:
    """(minutes of travel in an action's measured time, seconds of one trip or None)."""
    tr = [t for t in tsteps or [] if t.get("step") == "travel"]
    m = sum(float(t.get("count") or 0) * float(t.get("seconds_each") or 0) for t in tr) / 60.0
    return m, (float(tr[0]["seconds_each"]) if tr else None)


def from_best(r: dict) -> dict:
    opp = r.get("opp") or {}
    calc_t = (opp.get("calculation") or {}).get("time") or {}
    minutes = _num(opp.get("active_minutes"))
    steps = _best_steps(r)
    _attach_minutes(steps, calc_t.get("steps") if minutes is not None else None)
    cb = r.get("conf_basis") or {}
    return {"id": r["id"], "source": "best_actions", "kind": r.get("kind"), "label": r.get("label"), "name": r.get("name"),
            "houses": sorted({h for h in (r.get("buy_at"), r.get("sell_at")) if h and h != "vendor"}),
            "characters": None, "uses": [], "steps": steps, "p50": r.get("profit"), "p10": r.get("p10"),
            "capital": int(r.get("cost") or 0), "minutes": minutes,
            "minutes_reason": None if minutes is not None else (opp.get("unknown") or {}).get("active_minutes")
            or "time not measured", "time_estimate": bool(calc_t.get("estimate")),
            "conf": r.get("conf"), "data_age_s": cb.get("age_s"), "evidence_class": "estimate",
            "qty": r.get("qty"), "item_key": r.get("item_key"), "proceeds": None,
            "_travel": _travel(calc_t.get("steps") if minutes is not None else None)}


def from_alt(r: dict) -> dict:
    t = r.get("time") or {}
    steps = [dict(s) for s in r.get("steps") or []]
    minutes = _num(t.get("minutes"))
    _attach_minutes(steps, t.get("steps") if minutes is not None else None)
    return {"id": r["id"], "source": "alts", "kind": r["kind"], "label": r.get("label"), "name": r.get("name"),
            "houses": r.get("houses") or [], "characters": [c["id"] for c in r.get("characters") or []],
            "uses": [tuple(u) for u in r.get("uses") or []], "steps": steps,
            "p50": r.get("net_profit"), "p10": r.get("p10"), "capital": int(r.get("capital") or 0), "minutes": minutes,
            "minutes_reason": None if minutes is not None else t.get("reason") or "time not measured",
            "time_estimate": bool(t.get("estimate")), "conf": r.get("conf"), "data_age_s": r.get("data_age_s"),
            "evidence_class": r.get("evidence_class"), "qty": r.get("qty"), "item_key": None,
            "proceeds": r.get("net_proceeds"), "gold_per_day": r.get("expected_gold_per_day"),
            "_travel": _travel(t.get("steps") if minutes is not None else None)}


# ── the plan (pure: tested on its own) ───────────────────────────────────────
def plan_from(cands: list[dict], *, minutes: float, gold: int | None, bag_slots: int | None = None,
              slots: dict[str, int | None] | None = None, home: str | None = None, allow_untimed: bool = False,
              reach: dict[str, bool] | None = None) -> dict:
    """Choose and order. cands: from_best / from_alt shapes. slots: candidate id -> bag slots it needs (None:
    unknown). reach: candidate id -> False when no online character can do it (with its reason in `why`)."""
    if not isinstance(minutes, (int, float)) or isinstance(minutes, bool) or minutes <= 0:
        raise ValueError("minutes must be a positive number")
    if gold is not None and (isinstance(gold, bool) or not isinstance(gold, int) or gold < 0):
        raise ValueError("gold must be copper, 0 or more")
    if bag_slots is not None and (isinstance(bag_slots, bool) or not isinstance(bag_slots, int) or bag_slots < 0):
        raise ValueError("bag_slots must be 0 or more")
    slots = slots or {}
    left_out: list[dict] = []

    def leave(c: dict, reason: str, code: str) -> None:
        left_out.append({"id": c["id"], "source": c["source"], "kind": c["kind"], "name": c.get("name"),
                         "p50": c.get("p50"), "minutes": c.get("minutes"), "capital": c.get("capital"),
                         "code": code, "reason": reason})

    profit: list[dict] = []
    idle: list[dict] = []
    untimed: list[dict] = []
    for c in cands:
        if reach and reach.get(c["id"]) is False:
            leave(c, c.get("_reach_reason") or "no online character can do it", "characters")
        elif c.get("p50") is None:
            if c.get("proceeds") is not None:
                (idle if c["minutes"] is not None else untimed).append(c)
            else:
                leave(c, "no profit figure", "no_profit")
        elif c["p50"] <= 0:
            leave(c, "expected profit is not positive", "no_profit")
        elif c["minutes"] is None:
            untimed.append(c)
        else:
            profit.append(c)

    def density(c: dict) -> float:
        t = c["minutes"] / minutes
        if gold is None or not c["capital"]:
            g = 0.0
        else:
            g = c["capital"] / gold if gold else math.inf
        return c["p50"] / max(t, g, 1e-9)

    t_left: float = float(minutes)
    g_left = gold
    s_left = bag_slots
    used: dict[tuple, str] = {}
    chosen: list[dict] = []
    unchecked_slots: list[str] = []

    def fits(c: dict, timed: bool) -> tuple[str, str] | None:
        if timed and c["minutes"] > t_left + 1e-9:
            return "time", f"time: needs {c['minutes']:g} min, {t_left:.1f} min left"
        if g_left is not None and c["capital"] > g_left:
            return "gold", f"gold: needs {c['capital']}c, {g_left}c left"
        need = slots.get(c["id"])
        if s_left is not None and need is not None and need > s_left:
            return "bag_space", f"bag space: needs {need} slot(s), {s_left} left"
        for u in c.get("uses") or []:
            if u in used:
                return "overlap", f"uses the same stock as {used[u]}"
        return None

    def take(c: dict, timed: bool) -> None:
        nonlocal t_left, g_left, s_left
        if timed:
            t_left -= c["minutes"]
        if g_left is not None:
            g_left -= c["capital"]
        need = slots.get(c["id"])
        if s_left is not None:
            if need is None:
                unchecked_slots.append(c["id"])
            else:
                s_left -= need
        for u in c.get("uses") or []:
            used[u] = c["id"]
        chosen.append({**c, "timed": timed})

    for c in sorted(profit, key=lambda c: (-density(c), c["id"])):
        why = fits(c, True)
        if why:
            leave(c, why[1], why[0])
        else:
            take(c, True)
    for c in sorted(idle, key=lambda c: (-(c.get("gold_per_day") or 0), c["id"])):
        why = fits(c, True)
        if why:
            leave(c, why[1], why[0])
        else:
            take(c, True)
    for c in sorted(untimed, key=lambda c: (-(c.get("p50") or 0), c["id"])):
        if not allow_untimed:
            leave(c, f"time not measured: {c['minutes_reason']}", "untimed")
            continue
        why = fits(c, False)
        if why:
            leave(c, why[1], why[0])
        else:
            take(c, False)

    steps = order_steps(chosen, home)
    timed = [c for c in chosen if c["timed"]]
    # travel: each action's time counts its own trip; walking the ordered checklist, a trip is made once per change
    # of house (the first 'go to' excluded: you start at a house)
    trip_s = next((c["_travel"][1] for c in timed if (c.get("_travel") or (0, None))[1]), None)
    per_action_travel = sum((c.get("_travel") or (0.0, None))[0] for c in timed)
    trips = max(0, sum(1 for s in steps if s["phase"] == "travel") - 1)
    route = (round(sum(c["minutes"] for c in timed) - per_action_travel + trips * trip_s / 60.0, 2)
             if trip_s is not None else None)
    with_profit = [c for c in chosen if c.get("p50") is not None]
    totals = {
        "minutes": round(sum(c["minutes"] for c in timed), 2), "minutes_available": minutes,
        "minutes_left": round(t_left, 2), "time_complete": len(timed) == len(chosen),
        "minutes_route": route, "trips": trips,
        "minutes_route_note": ("the same actions in this order: each change of house is one trip of your measured "
                               "travel time, instead of one trip per action that needs one" if route is not None else
                               "no measured travel in the chosen actions: minutes is the sum of the actions"),
        "untimed_actions": len(chosen) - len(timed),
        "capital": sum(c["capital"] for c in chosen), "gold_available": gold,
        "gold_left": g_left, "bag_slots_left": s_left, "bag_space_unchecked": unchecked_slots,
        "expected_profit": {"p50": sum(int(c["p50"]) for c in with_profit),
                            "p10": (sum(int(c["p10"]) for c in with_profit)
                                    if all(c.get("p10") is not None for c in with_profit) else None),
                            "p10_note": "the sum of each action's worst likely profit: more pessimistic than the "
                                        "plan's own 10th percentile (the actions don't all go wrong together)"},
        "proceeds_from_held_stock": sum(int(c["proceeds"]) for c in chosen if c.get("p50") is None and c.get("proceeds")),
        "basis": {"minutes": "your measured action times (docs/TIME_MODEL.md); an estimate of your pace, not a promise",
                  "p50": "each action's expected profit (Best actions / alts rows): an estimate",
                  "p10": "each action's worst likely profit (the board's worst_case): an estimate",
                  "capital": "gold each action ties up until it sells"}}
    return {"actions": [{k: v for k, v in c.items() if not k.startswith("_")} for c in chosen], "steps": steps,
            "totals": totals, "left_out": left_out,
            "empty_reason": None if chosen else ("nothing fits the time and gold you have" if (profit or idle) else
                                                 "no action has a measured time (allow_untimed lists them anyway)"
                                                 if untimed else "no eligible action right now")}


def order_steps(chosen: list[dict], home: str | None) -> list[dict]:
    """Every chosen action's steps, by phase; AH phases grouped by house (home first for buying, buying's last
    house first for posting); a 'go to' line where the house changes. Each step is labelled an estimate."""
    by_phase: dict[str, list[tuple[int, dict, dict]]] = {p: [] for p in PHASES}
    for i, c in enumerate(chosen):
        for s in c["steps"]:
            by_phase.setdefault(s["phase"], []).append((i, c, s))
    ah_houses: list[str] = []
    for _, _, s in by_phase["ah"]:
        if s.get("where") and s["where"] not in ah_houses:
            ah_houses.append(s["where"])
    if home in ah_houses:
        ah_houses.remove(home)
        ah_houses.insert(0, home)
    post_houses = list(reversed(ah_houses))
    for _, _, s in by_phase["post"]:
        if s.get("where") and s["where"] not in post_houses:
            post_houses.append(s["where"])
    if not ah_houses and home in post_houses:
        post_houses.remove(home)
        post_houses.insert(0, home)

    def hkey(order: list[str]):
        return lambda x: (order.index(x[2]["where"]) if x[2].get("where") in order else len(order), x[0])

    out: list[dict] = []
    here = None
    for ph in PHASES:
        items = by_phase.get(ph) or []
        if ph == "ah":
            items = sorted(items, key=hkey(ah_houses))
        elif ph == "post":
            items = sorted(items, key=hkey(post_houses))
        else:
            items = sorted(items, key=lambda x: (str(x[2].get("character") or ""), x[0]))
        for i, c, s in items:
            if ph in ("ah", "post") and s.get("where") and s["where"] != here:
                out.append({"phase": "travel", "where": s["where"], "action_id": None,
                            "text": f"Go to the auction house: {s['where']}", "minutes": None,
                            "minutes_note": "travel time is counted in the actions that need it (when measured)"})
                here = s["where"]
            out.append({"phase": ph, "phase_label": PHASE_WORDS.get(ph, ph), "where": s.get("where"),
                        "character": s.get("character"), "action_id": c["id"], "action_kind": c["kind"],
                        "text": s["text"], "presses": s.get("presses"), "one_press_each": bool(s.get("one_press_each")),
                        "minutes": s.get("minutes"), "estimate": True,
                        "minutes_basis": ("your measured action times" if c["timed"] else
                                          f"not measured: {c.get('minutes_reason')}")})
    for n, s in enumerate(out, 1):
        s["n"] = n
    return out


# ── gather and plan ──────────────────────────────────────────────────────────
def _slots_needed(svc, c: dict) -> int | None:
    """Bag slots an action's purchases take: stacks of the bought item (its stack size from the item table), for a
    flip, cross-AH or swing; 0 for alt actions (they move or sell what you hold); None where not known."""
    if c["source"] == "alts":
        return 0
    if c["kind"] in ("flip", "cross", "swing") and c.get("item_key") and c.get("qty"):
        try:
            iid = int(str(c["item_key"]).split("|")[0])
            st = (svc.repo.items([iid]).get(iid) or {}).get("stackable")
        except Exception:  # noqa: BLE001
            st = None
        return math.ceil(float(c["qty"]) / st) if st else None
    return None


def session_plan(svc, *, minutes: float, gold: int | None = None, bag_slots: int | None = None,
                 characters: list[int] | None = None, market_id: str | None = None, allow_untimed: bool = False,
                 include_alts: bool = True, n: int = MAX_ACTIONS, **prefs) -> dict:
    """prefs: the Best actions preferences (objective, risk, max_trade_share, max_days, min_conf), passed through."""
    from ..flipping.capital import bankroll
    from .opportunities import best_actions
    market = market_id or svc.default_market()
    if not market:
        raise ValueError("no market: choose your house first")
    gold_basis = "the gold you entered"
    if gold is None:
        try:
            b = bankroll(svc.repo)
            gold, gold_basis = b["copper"], b["note"]
        except Exception as e:  # noqa: BLE001
            gold, gold_basis = None, f"your gold could not be read ({str(e)[:60]})"
        if gold is None:
            gold_basis += ": the gold budget is not applied"
    online = {int(c) for c in characters} if characters else None
    errors: dict[str, str] = {}
    cands: list[dict] = []
    build: dict[str, Any] = {"build_id": None, "built_at": None, "data_key": None}
    try:
        best = best_actions(svc, market, n=n, **prefs, **({"capital": gold} if gold is not None else {}))
        build = {k: best.get(k) for k in ("build_id", "built_at", "data_key")}
        cands += [from_best(r) for r in best["actions"]]
        best_info = {"eligible": best.get("eligible"), "empty_reason": best.get("empty_reason")}
    except Exception as e:  # noqa: BLE001 - the planner still plans the alt actions, and says why
        errors["best_actions"] = str(e)[:200]
        best_info = {"eligible": None, "empty_reason": "Best actions could not be read"}
    alts_info: dict = {"available": None, "unavailable_reason": "not asked (include_alts=False)"}
    if include_alts:
        try:
            from .alts import alt_opportunities
            a = alt_opportunities(svc, character_ids=sorted(online) if online else None)
            alts_info = {"available": a["available"], "unavailable_reason": a.get("unavailable_reason"),
                         "rows": a.get("total", 0)}
            cands += [from_alt(r) for r in a["rows"]]
        except Exception as e:  # noqa: BLE001
            errors["alts"] = str(e)[:200]
            alts_info = {"available": False, "unavailable_reason": f"could not be read ({str(e)[:80]})"}
    reach: dict[str, bool] = {}
    if online is not None:
        at: dict[str, set[int]] = {}
        for c in cands:
            if c["source"] == "alts":
                continue                              # filtered to the online characters already
            missing = [h for h in c["houses"] if not (at.setdefault(h, svc.characters_at(h)) & online)]
            if missing:
                reach[c["id"]] = False
                c["_reach_reason"] = f"no online character can trade at {', '.join(missing)}"
    slots = {c["id"]: _slots_needed(svc, c) for c in cands} if bag_slots is not None else {}
    p = plan_from(cands, minutes=minutes, gold=gold, bag_slots=bag_slots, slots=slots, home=market,
                  allow_untimed=allow_untimed, reach=reach)
    return {"market_id": market, **build, "generated_at": int(svc.clock()),
            "inputs": {"minutes": minutes, "gold": gold, "gold_basis": gold_basis, "bag_slots": bag_slots,
                       "characters": sorted(online) if online else None, "allow_untimed": allow_untimed,
                       "prefs": prefs},
            **p, "sources": {"best_actions": best_info, "alts": alts_info}, "errors": errors,
            "notes": [PRESS_NOTE,
                      "Selection: greedy by expected profit per unit of the scarcer budget (time or gold); held stock "
                      "you only sell is added after, while time is left.",
                      "Order: buy at each auction house (yours first), then the mailbox, vendors, crafting, then post "
                      "at each house (starting where the buying ended).",
                      "Estimates, never guarantees: recheck prices in game before each buy."]}

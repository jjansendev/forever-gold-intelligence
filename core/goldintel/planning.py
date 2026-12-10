"""A deterministic, staged gold plan toward a target (the advisor's `build_gold_plan` tool).

build_gold_plan(svc, market_id, target_copper, horizon_days, constraints) reads the best actions at a house
(services/opportunities.best_actions: eligible rows ranked by risk-adjusted score, each with its expected profit,
worse-case profit p10, days until the gold is back and stop conditions) and sizes positions with the quarter-Kelly
rule of flipping/capital.py (capital.size, capped per item and per item group). Nothing here is a new price or a
new estimate: every number is a row's own, or arithmetic on them that the plan names.

The model (stated in every plan's `assumptions`):
  stages       the horizon is split into 1-3 equal stages; each stage re-sizes on the gold the plan expects at its
               start (the worse-case path is sized on its own, lower, gold)
  rate         a position earns its expected profit (or its p10, on the worse-case path) once per `days` it takes
               the gold to come back, repeated at today's prices and sales rates for the length of the stage:
               an ASSUMPTION (markets move), which is why every stage has a rule to check it
  shortfall    each position's profit per round is taken as roughly normal with p10 as its 10th percentile
               (sd = (EV - p10) / 1.2816), rounds and positions independent: the chance the final gold is under the
               target is a normal approximation from those figures, an estimate and never a guarantee
  worse case   every position at its p10 every round (a pessimistic path, not a floor)
Constraints: no_professions (crafts, shuffles and disenchants left out), max_minutes_per_day (applied only to rows
whose page measured their active minutes; none does today, and the plan then says the time limit cannot be
applied), risk (bold / balanced / cautious: the opportunity layer's risk preference), capital (copper; else the
gold best_actions reads from your snapshots).

`plan_from_actions` is the pure part (synthetic boards in the tests): rows in, plan out.
"""
from __future__ import annotations

import math
from typing import Any

DEFAULT_HORIZON_DAYS = 7
MAX_HORIZON_DAYS = 60
MAX_POSITIONS = 5             # positions per stage (the best by score that capital.size funds)
CANDIDATES = 8                # rows given to the sizer per stage
Z90 = 1.2816                  # p10 = mean - 1.2816 sd for a normal
NO_PROFESSION_KINDS = ("craft", "shuffle", "disenchant")
RISKS = ("bold", "balanced", "cautious")
NO_TIME = ("the time limit cannot be applied: none of these rows has measured active minutes (no strategy page "
           "measures the minutes it takes yet)")
SPECULATIVE = "speculative"


def _f(v: Any) -> float | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        return None
    return float(v)


def _phi(z: float) -> float:
    return 0.5 * (1 + math.erf(z / math.sqrt(2)))


def _g(c: float | None) -> str:
    from .money import format_copper
    return format_copper(int(round(c))) if c is not None else "unknown"


def constraints_of(c: dict | None) -> dict:
    """The constraints in force, validated (a bad value raises ValueError)."""
    c = dict(c or {})
    risk = c.get("risk") or "balanced"
    if risk not in RISKS:
        raise ValueError(f"risk must be one of {', '.join(RISKS)}")
    mm = c.get("max_minutes_per_day")
    if mm is not None and (isinstance(mm, bool) or not isinstance(mm, (int, float)) or mm <= 0):
        raise ValueError("max_minutes_per_day must be a positive number of minutes")
    cap = c.get("capital")
    if cap is not None and (isinstance(cap, bool) or not isinstance(cap, (int, float)) or cap < 0):
        raise ValueError("capital must be copper, 0 or more")
    return {"no_professions": bool(c.get("no_professions")), "max_minutes_per_day": mm, "risk": risk,
            "capital": int(cap) if cap is not None else None}


def row_of(a: dict) -> dict:
    """One best_actions row as the planner reads it (the action's own numbers only)."""
    o = a.get("opp") or {}
    sell: dict = next((x for x in o.get("items") or [] if x.get("role") == "sell"), {})
    st = a.get("stops") or {}
    stops = {k: (st.get(k) or {}).get("value") for k in ("max_buy", "min_sell") if st.get(k)}
    if st.get("expires"):
        stops["rescan_by"] = st["expires"].get("value")
    item = sell.get("item_key") or a.get("item_key")
    try:
        item_id = int(str(item).split(":")[0]) if item is not None else None
    except ValueError:
        item_id = None
    return {"id": a["id"], "kind": a.get("kind"), "name": a.get("name"), "plan": a.get("plan"),
            "cost": _f(a.get("cost")), "profit": _f(a.get("profit")), "p10": _f(a.get("p10")),
            "days": _f(a.get("days")), "conf": _f(a.get("conf")), "qty": a.get("qty") or 1,
            "profession": a.get("profession"), "active_min": _f(o.get("active_minutes")),
            "score": a.get("score"), "stops": stops, "item_id": item_id, "group": a.get("group"),
            "proven": bool(a.get("proven")), "observed_at": o.get("observed_at"), "age_s": o.get("age_s")}


def _usable(rows: list[dict], c: dict, horizon: float) -> tuple[list[dict], dict[str, int], str | None]:
    """Rows the plan may use, what was left out (counted by reason), and the time-limit note."""
    left: dict[str, int] = {}
    out = []

    def skip(why: str) -> None:
        left[why] = left.get(why, 0) + 1
    for r in rows:
        if r["cost"] is None or r["profit"] is None or r["days"] is None or r["cost"] <= 0:
            skip("cost, profit or days unknown")
        elif r["profit"] <= 0:
            skip("no expected profit")
        elif c["no_professions"] and (r["kind"] in NO_PROFESSION_KINDS or r.get("profession")):
            skip("needs a profession")
        elif r["days"] > horizon:
            skip("takes longer than your horizon to sell")
        else:
            out.append(r)
    note = None
    if c["max_minutes_per_day"] is not None:
        timed = [r for r in out if r["active_min"] is not None]
        if not timed:
            note = NO_TIME
        elif len(timed) < len(out):
            note = (f"the time limit is applied only to the {len(timed)} row(s) with measured active minutes; "
                    f"{len(out) - len(timed)} row(s) have none, so their time is unknown")
    return out, left, note


def _size(rows: list[dict], bankroll: float, est: dict, max_minutes: float | None) -> list[dict]:
    """Positions for one stage: the top rows by score, sized by capital.size (quarter-Kelly, capped)."""
    from .flipping import capital as cap
    if bankroll <= 0:
        return []
    cands = rows[:CANDIDATES]
    sized = cap.size([{"key": r["id"], "name": r["name"], "group": r.get("group") or r["id"],
                       "unit_cost": r["cost"] / r["qty"], "units": r["qty"], "profit": r["profit"], "days": r["days"],
                       "proven": r["proven"]} for r in cands], int(bankroll), est)
    by = {x["key"]: x for x in sized["rows"]}
    out: list[dict] = []
    minutes = 0.0
    for r in cands:                                  # the order of the score, not of the sizer
        x = by[r["id"]]
        u = int(x.get("suggested_units") or 0)
        if u <= 0:
            continue
        d = max(cap.MIN_DAYS, r["days"])
        if max_minutes is not None and r["active_min"] is not None:
            need = r["active_min"] * u / r["qty"] / d   # minutes a day at this size
            if minutes + need > max_minutes:
                continue
            minutes += need
        f = u / r["qty"]
        out.append({"id": r["id"], "name": r["name"], "kind": r["kind"], "plan": r["plan"], "units": u,
                    "of_units": r["qty"], "cost": int(round(r["cost"] * f)),
                    "expected_profit": int(round(r["profit"] * f)),
                    "worse_profit": int(round(r["p10"] * f)) if r["p10"] is not None else None,
                    "days_per_round": r["days"], "limited_by": x.get("limited_by"),
                    "test_buy": bool(x.get("test_buy")), "stops": r["stops"], "observed_at": r.get("observed_at"),
                    "conf": r.get("conf"),
                    "_d": d, "_ev": r["profit"] * f, "_lo": (r["p10"] if r["p10"] is not None else r["profit"]) * f})
        if len(out) >= MAX_POSITIONS:
            break
    return out


def _run(rows: list[dict], start: float, lengths: list[float], est: dict, max_minutes: float | None,
         worse: bool) -> tuple[list[tuple[list[dict], float, float]], float]:
    """Walk the stages on one path. Returns ([(positions, gold at start, gain)], variance of the final gold)."""
    gold, var, out = float(start), 0.0, []
    for L in lengths:
        pos = _size(rows, gold, est, max_minutes)
        gain = 0.0
        for p in pos:
            rounds = L / p["_d"]
            gain += (p["_lo"] if worse else p["_ev"]) * rounds
            sd = max(0.0, p["_ev"] - p["_lo"]) / Z90
            var += rounds * sd * sd
        out.append((pos, gold, gain))
        gold += gain
    return out, var


def plan_from_actions(actions: list[dict], *, start_copper: int | None, target_copper: int,
                      horizon_days: float | None = None, constraints: dict | None = None, est: dict | None = None,
                      capital_basis: str | None = None, empty_reason: str | None = None) -> dict:
    """The staged plan from best_actions-shaped rows (pure; see the module docstring)."""
    from .flipping import capital as cap
    c = constraints_of(constraints)
    notes: list[str] = []
    if horizon_days is None:
        horizon = float(DEFAULT_HORIZON_DAYS)
        notes.append(f"no time frame given: {DEFAULT_HORIZON_DAYS} days assumed")
    else:
        horizon = float(min(MAX_HORIZON_DAYS, max(1, horizon_days)))
    est = est or cap.win_estimate([], "trades")
    base: dict[str, Any] = {"target_gold": int(target_copper), "horizon_days": horizon, "constraints": c,
                            "evidence": SPECULATIVE, "notes": notes,
                            "sizing": f"quarter-Kelly (flipping/capital.py), win probability: {est['p_label']}",
                            "assumptions": [
                                "each position repeats once its gold is back, at today's prices and sales rates (an "
                                "assumption: check it at every stage)",
                                "worse case = every position at its worse-case profit (p10) every round",
                                "chance of falling short: a normal approximation from the rows' expected and worse-case "
                                "profits, trades taken as independent; an estimate, never a guarantee",
                                "deposits are only in a row's profit where its page knew them"]}
    if start_copper is None:
        return {**base, "start_gold": None, "stages": [], "statement": None,
                "missing": "your gold is not known: give the gold you start with (capital) to build a plan"}
    start = int(start_copper)
    base.update(start_gold=start, capital_basis=capital_basis)
    if start >= target_copper:
        return {**base, "stages": [], "expected_gold": start, "reachable": True,
                "statement": f"you already have {_g(start)}, at or above the target {_g(target_copper)}"}
    rows = sorted([row_of(a) for a in actions], key=lambda r: -(r.get("score") or 0))
    use, left, time_note = _usable(rows, c, horizon)
    base["left_out"] = left
    if time_note:
        base["time_constraint"] = time_note
    if not use:
        why = empty_reason or ("every row was left out: " + ", ".join(f"{k} ({n})" for k, n in left.items())
                               if left else "no eligible opportunity right now")
        return {**base, "stages": [], "expected_gold": start, "reachable": False,
                "missing": f"no plan can be built: {why}",
                "statement": f"no eligible opportunity fits these constraints right now, so the expected gold stays "
                             f"{_g(start)}; the target {_g(target_copper)} is not reachable on the current data"}
    n = 1 if horizon <= 2 else 2 if horizon <= 4 else 3
    lengths = [horizon / n] * n
    mm = c["max_minutes_per_day"] if time_note != NO_TIME else None
    exp_path, var = _run(use, start, lengths, est, mm, worse=False)
    low_path, _ = _run(use, start, lengths, est, mm, worse=True)
    stages = []
    day = 0.0
    for i, ((pos, g0, gain), (_, w0, wgain)) in enumerate(zip(exp_path, low_path)):
        day += lengths[i]
        e_end, w_end = int(round(g0 + gain)), int(round(w0 + wgain))
        invested = sum(p["cost"] for p in pos)
        nxt = f"stage {i + 2}" if i + 1 < n else "the target check"
        stages.append({
            "stage": i + 1, "from_day": round(day - lengths[i], 1), "to_day": round(day, 1),
            "start_gold": int(round(g0)), "invested_gold": invested, "idle_gold": int(round(g0)) - invested,
            "positions": [{k: v for k, v in p.items() if not k.startswith("_")} for p in pos],
            "checkpoint": {"day": round(day, 1), "expected_gold": e_end, "worse_gold": w_end},
            "move_on": (f"by day {round(day, 1):g}: at {_g(e_end)} or more, go on to {nxt}; under {_g(w_end)} (the worse case), "
                        "stop and re-plan; drop a position when its buy price passes its max_buy or its sale price "
                        "falls under its min_sell; rescan before buying (prices count as current for 12 h)")
            if pos else "nothing to fund at this stage: no row fits the gold (see the rows' costs)"})
    final = int(round(exp_path[-1][1] + exp_path[-1][2]))
    worse = int(round(low_path[-1][1] + low_path[-1][2]))
    sd = math.sqrt(var)
    lo, hi = int(round(final - Z90 * sd)), int(round(final + Z90 * sd))
    if sd > 0:
        p_short = _phi((target_copper - final) / sd)
    else:
        p_short = 0.0 if final >= target_copper else 1.0
    p_short = round(min(0.99, max(0.01, p_short)), 2)
    reachable = final >= target_copper
    rate = exp_path[-1][2] / lengths[-1] if lengths[-1] else 0.0
    out = {**base, "stages": stages, "expected_gold": final, "worse_gold": worse, "range_gold": [lo, hi],
           "range_basis": "10th to 90th percentile of the normal approximation (an estimate)",
           "reachable": reachable, "shortfall_chance": p_short}
    if reachable:
        out["statement"] = (f"expected gold after {horizon:g} day(s): {_g(final)}, at or above the target "
                            f"{_g(target_copper)}; worse case {_g(worse)}; roughly a {p_short:.0%} chance of falling "
                            "short (an estimate from the rows' expected and worse-case profits, never a guarantee)")
    else:
        out["statement"] = (f"expected gold after {horizon:g} day(s): {_g(final)}, under the target {_g(target_copper)}: "
                            f"on the current data the target is not reachable in {horizon:g} day(s). Realistic range "
                            f"{_g(max(0, lo))} to {_g(hi)} (an estimate); worse case {_g(worse)}")
        more = math.ceil((target_copper - final) / rate) if rate > 0 else None
        if more is not None and more <= 365:
            out["more_days_needed"] = more
            out["statement"] += f"; at the last stage's expected rate about {more} more day(s) (an estimate)"
        else:
            out["statement"] += ("; the opportunities found now are far too small for this target (more than a year "
                                 "at the last stage's expected rate)")
    return out


def build_gold_plan(svc, market_id: str, target_copper: int, horizon_days: float | None = None,
                    constraints: dict | None = None) -> dict:
    """The plan for a house from its best actions now (read-only)."""
    from .flipping import capital as cap
    from .services import opportunities as opp
    if isinstance(target_copper, bool) or not isinstance(target_copper, (int, float)) or target_copper <= 0:
        raise ValueError("target must be a positive amount of copper")
    c = constraints_of(constraints)
    b = opp.best_actions(svc, market_id, n=50, risk=c["risk"], capital=c["capital"])
    actions = [dict(a) for a in b["actions"]]
    try:
        hist = cap.flip_history(svc.repo)
    except Exception:  # noqa: BLE001 - no tracker tables: the stated default odds
        hist = []
    est = cap.win_estimate(hist, "flips")
    try:
        groups = cap.groups(svc.repo, [row_of(a)["item_id"] for a in actions])
        sold = cap.sold_items(svc.repo)
    except Exception:  # noqa: BLE001 - groups unknown: each row is its own group
        groups, sold = {}, set()
    for a in actions:
        iid = row_of(a)["item_id"]
        a["group"] = groups.get(iid) or a["id"]
        a["proven"] = iid in sold
    out = plan_from_actions(actions, start_copper=b["capital"]["copper"], target_copper=int(target_copper),
                            horizon_days=horizon_days, constraints=c, est=est, capital_basis=b["capital"]["basis"],
                            empty_reason=b.get("empty_reason"))
    out["market_id"] = market_id
    out["rows_considered"] = len(actions)
    out["ineligible"] = len(b.get("ineligible") or [])
    return out

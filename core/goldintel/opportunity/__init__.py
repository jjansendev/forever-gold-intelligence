"""The opportunity layer: one schema, hard eligibility gates, a score in gold, computed stop conditions
(docs/OPPORTUNITY_LAYER.md). It sits on top of the Opportunities board (services/opportunities.py) and never
recomputes a strategy: `evaluate` takes board rows (with the evidence their pages gave) and the player's
context and preferences, and returns the same rows with `opp`, `eligibility`, `score`, `score_parts` and
`stops` added, split into ranked, unranked, ineligible and needs-recipe lists.

This package imports no service: services/opportunities.py gathers the context and calls it.
"""
from __future__ import annotations

from . import eligibility, schema, score, stops

__all__ = ["eligibility", "schema", "score", "stops", "evaluate", "resolve_prefs", "PREF_KEYS"]

# user_setting keys (read with repo.get_setting; written by the settings route, another module's work)
PREF_KEYS = {"risk": "opp.risk", "objective": "opp.objective", "max_trade_share": "opp.max_trade_share",
             "max_days": "opp.max_days", "min_conf": "opp.min_conf"}


def resolve_prefs(stored: dict | None = None, **given) -> dict:
    """The preferences in force: an explicit argument, else the stored setting, else the default. A bad
    explicit value raises ValueError; a bad stored value falls back to the default and is named in "notes"."""
    stored = stored or {}
    notes: list[str] = []
    basis: dict[str, str] = {}

    def pick(name: str, valid, default):
        v = given.get(name)
        if v is not None:
            if not valid(v):
                raise ValueError(f"bad {name}: {v!r}")
            basis[name] = "given"
            return v
        v = stored.get(name)
        if v is not None:
            if valid(v):
                basis[name] = f"setting {PREF_KEYS[name]}"
                return v
            notes.append(f"setting {PREF_KEYS[name]} = {v!r} is not valid: the default is used")
        basis[name] = "default"
        return default

    def number(lo: float, hi: float, lo_open: bool = True):
        def ok(v) -> bool:
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                return False
            return (lo < v if lo_open else lo <= v) and v <= hi
        return ok

    risk = pick("risk", lambda v: v in score.RISK, score.DEFAULT_RISK)
    objective = pick("objective", lambda v: v in score.OBJECTIVES, score.DEFAULT_OBJECTIVE)
    prof = eligibility.PROFILES[risk]
    out = {"risk": risk, "lambda": score.RISK[risk], "objective": objective,
           "max_trade_share": float(pick("max_trade_share", number(0, 1), eligibility.DEFAULT_MAX_TRADE_SHARE)),
           "max_days": float(pick("max_days", number(0, 365), prof["max_days"])),
           "min_conf": float(pick("min_conf", number(0, 1, lo_open=False), prof["min_conf"])),
           "basis": basis, "notes": notes}
    return out


def evaluate(rows: list[dict], *, prefs: dict, ctx: dict, record: dict | None = None,
             needs_recipe: list[dict] | None = None) -> dict:
    """Gate, score and explain board rows. Each row gets (in place, nothing existing is changed):
      opp          the common schema (schema.Opportunity as a dict), with stops and the reason for its rank
      eligibility  the gates (eligibility.check)
      score, score_parts   the score (2 significant figures) and every term; score None when not ranked
      stops        the stop conditions (stops.compute)
      opportunity_cost     against the best other ranked row the same gold could fund
    The row's evidence (`_ev`) is consumed. Returns the ids: ranked (best first), unranked (eligible, but a
    term of the score is unknown under this objective), ineligible, and the needs-recipe rows.
    `record`: services/track_record.factors() ({kind: {"factor": ...}}); `needs_recipe`: craft rows whose
    recipe nobody who can sell here knows (kept apart: never ranked, shown with what they would score)."""
    now = ctx.get("now")
    record = record or {}
    c = {**ctx, "max_trade_share": prefs["max_trade_share"], "max_days": prefs["max_days"], "min_conf": prefs["min_conf"]}
    ranked: list[dict] = []
    unranked: list[dict] = []
    ineligible: list[dict] = []

    def one(r: dict) -> None:
        ev = r.pop("_ev", None) or {}
        f = (record.get(r["kind"]) or {}).get("factor")
        tm: dict = ev["time"] if isinstance(ev.get("time"), dict) else {}
        parts = score.score_row(r, objective=prefs["objective"], risk=prefs["risk"], delivered=f,
                                active_min=ev.get("active_min"), time_reason=tm.get("reason"),
                                time_basis=tm.get("basis"))
        st = stops.compute(r, ev, max_days=prefs["max_days"], now=now)
        o = schema.from_board_row(r, ev, now)
        o.stops = st
        r["eligibility"] = eligibility.check(r, c, ev, parts.get("ce"))
        r["score_parts"], r["score"], r["stops"] = parts, None, st
        r["opportunity_cost"] = {"value": None, "alternative": None, "reason": "not ranked"}
        r["_o"] = o

    for r in rows:
        one(r)
        if not r["eligibility"]["ok"]:
            ineligible.append(r)
        elif not score.rankable(r["score_parts"]):
            unranked.append(r)
        else:
            ranked.append(r)
    ranked.sort(key=lambda r: (-r["score_parts"]["raw"], -r["gpd_k"], r["id"]))
    why = score.explain([r["score_parts"] for r in ranked])
    costs = score.opportunity_costs([(r["id"], r["cost"], r["score_parts"]["raw"]) for r in ranked])
    for i, r in enumerate(ranked):
        r["score"] = r["score_parts"]["score"]
        r["score_rank"] = i + 1
        r["opportunity_cost"] = costs[r["id"]]
        r["_o"].rank_reason = why[i]
    for r in unranked:
        r["_o"].rank_reason = "not ranked: " + (r["score_parts"].get("unranked") or "a term of the score is unknown")
    for r in ineligible:
        r["_o"].rank_reason = "not ranked: " + "; ".join(r["eligibility"]["reasons"])
    needs = needs_recipe or []
    for r in needs:
        one(r)
        r["score_if_learned"] = r["score_parts"]["score"]
        r["_o"].rank_reason = "not ranked: " + "; ".join(r["eligibility"]["reasons"])
    for r in rows + needs:
        r["opp"] = r.pop("_o").to_dict()
    counts: dict[str, int] = {}
    for r in unranked:
        k = r["score_parts"].get("unranked") or "a term of the score is unknown"
        counts[k] = counts.get(k, 0) + 1
    return {"ranked": [r["id"] for r in ranked], "unranked": [r["id"] for r in unranked],
            "unranked_reasons": [{"reason": k, "n": v} for k, v in sorted(counts.items(), key=lambda x: (-x[1], x[0]))],
            "ineligible": [r["id"] for r in ineligible], "needs_recipe": [r["id"] for r in needs]}

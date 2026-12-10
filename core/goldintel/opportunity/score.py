"""The opportunity score: gold, not points (docs/OPPORTUNITY_LAYER.md).

    EV    = the expected net profit, as the board has it (after the cut, deposits, impact, unsold units)
    CE    = EV - lambda x (EV - P10)         a certainty equivalent: EV less a share of the distance to the
                                             worst likely profit (the board's p10)
    Score = CE / max(T, T_min) x q

lambda is the user's risk aversion (bold 0.25, balanced 0.5, cautious 1.0: cautious ranks on the worst likely
profit itself). T is what the user is short of, the objective:

    gold_per_day   days until the gold is back (never under T_MIN_DAYS)        -> copper a day
    capital        days x gold tied up, in 1,000s                              -> gold a day per 1,000 gold
                   (the board's gpd_k, risk- and quality-adjusted)
    time           hours of your own time, ONLY when the row has them          -> copper an hour

q <= 1 is the data quality: the row's confidence x the share of its predictions the strategy delivered
(services/track_record.py, at most 1; when not measured yet it is left out and the parts say so).

There are no other weights. Liquidity, competition, volatility and freshness are already inside the terms:
liquidity and competition set the days and the expected unsold units (EV), volatility sets P10, freshness and
sample size set the confidence. Weighting them again would count them twice. The only free parameters are the
user's two preferences.

A row whose term is unknown is not scored on a guess: it is returned unranked with the reason.
"""
from __future__ import annotations

import math
from statistics import median

RISK = {"bold": 0.25, "balanced": 0.5, "cautious": 1.0}
OBJECTIVES = ("gold_per_day", "capital", "time")
DEFAULT_RISK = "balanced"
DEFAULT_OBJECTIVE = "gold_per_day"
T_MIN_DAYS = 0.25                 # the board's MIN_DAYS: nothing comes back faster than a trip to the AH
T_MIN_MINUTES = 1.0
PER = 1000.0                      # capital objective: per 1,000 of the gold tied up (as the board's gpd_k)
UNITS = {"gold_per_day": "copper a day", "capital": "gold a day per 1,000 gold tied up",
         "time": "copper an hour of your time"}
NO_TIME = "no time model for this strategy (the minutes it takes are not known): it cannot be ranked by time"


def sig(x: float | None, n: int = 2) -> float | int | None:
    """x to n significant figures (a score is an estimate of estimates: more digits would be false precision)."""
    if x is None:
        return None
    if x == 0 or not math.isfinite(x):
        return 0
    p = n - 1 - int(math.floor(math.log10(abs(x))))
    r = round(x, p)
    return int(r) if p <= 0 else r


def money(c: float) -> str:
    neg = c < 0
    c = int(round(abs(c)))
    g, s, cc = c // 10000, (c // 100) % 100, c % 100
    return ("-" if neg else "") + (f"{g}g " if g else "") + (f"{s}s " if s or g else "") + f"{cc}c"


def score_text(raw: float | None, objective: str) -> str:
    """A score as the player reads it: gold / silver / copper for the money objectives (money.format_copper, 2
    significant figures), the plain ratio for capital (a rate, not an amount)."""
    from ..money import format_copper
    v = sig(raw)
    if v is None:
        return "n/a"
    if objective == "gold_per_day":
        return f"{format_copper(int(v))} a day"
    if objective == "time":
        return f"{format_copper(int(v))} an hour of your time"
    return f"{v:g} {UNITS[objective]}"


def _num(v) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def score_row(row: dict, *, objective: str = DEFAULT_OBJECTIVE, risk: str = DEFAULT_RISK,
              delivered: float | None = None, active_min: float | None = None,
              time_reason: str | None = None, time_basis: str | None = None) -> dict:
    """The score of one board row and every term behind it. `delivered`: the strategy's delivered share
    (0..1) or None when it has no track record yet. `active_min`: minutes of your own time, when known
    (timing.active_minutes); `time_reason`: why they are not, `time_basis`: what they rest on."""
    if objective not in OBJECTIVES:
        raise ValueError(f"objective must be one of {OBJECTIVES}")
    if risk not in RISK:
        raise ValueError(f"risk must be one of {tuple(RISK)}")
    lam = RISK[risk]
    ev, p10, conf = _num(row.get("profit")), _num(row.get("p10")), _num(row.get("conf"))
    days, cost = _num(row.get("days")), _num(row.get("cost"))
    parts: dict = {"objective": objective, "unit": UNITS[objective], "risk": risk, "lambda": lam,
                   "ev": None if ev is None else int(round(ev)), "p10": None if p10 is None else int(round(p10)),
                   "risk_haircut": None, "ce": None, "t": None, "t_unit": None, "t_basis": None,
                   "conf": conf, "delivered": delivered, "delivered_basis": None, "q": None,
                   "raw": None, "score": None, "unranked": None}
    parts["delivered_basis"] = ("the share of its predictions this strategy delivered (track record, at most 1)"
                                if delivered is not None else
                                "no track record for this strategy yet: not scaled (confidence alone)")
    if ev is None or p10 is None:
        parts["unranked"] = "the row has no expected profit or no worst likely profit"
        return parts
    haircut = lam * max(0.0, ev - p10)
    ce = ev - haircut
    parts["risk_haircut"], parts["ce"] = int(round(haircut)), int(round(ce))
    if conf is None:
        parts["unranked"] = "the row has no confidence figure"
        return parts
    q = max(0.0, min(1.0, conf)) * (max(0.0, min(1.0, delivered)) if delivered is not None else 1.0)
    parts["q"] = round(q, 3)

    if objective == "time":
        m = _num(active_min)
        if m is None or m < 0:
            parts["unranked"] = time_reason or NO_TIME
            return parts
        t = max(m, T_MIN_MINUTES) / 60.0
        parts["t"], parts["t_unit"] = round(t, 3), "hours of your time"
        parts["t_basis"] = f"{m:g} active minutes" + (" (the 1 minute floor)" if m < T_MIN_MINUTES else "")
        if time_basis:
            parts["t_detail"] = time_basis
    else:
        if days is None or days <= 0:
            parts["unranked"] = "the row has no days until the gold is back"
            return parts
        d = max(days, T_MIN_DAYS)
        if objective == "capital":
            if cost is None or cost <= 0:
                parts["unranked"] = "the row has no gold tied up to rank by"
                return parts
            t = d * cost / PER
            parts["t"], parts["t_unit"] = round(t, 5), "days x gold tied up / 1,000"
            parts["t_basis"] = f"{d:g} days x {money(cost)} tied up"
        else:
            t = d
            parts["t"], parts["t_unit"] = round(t, 2), "days until the gold is back"
            parts["t_basis"] = f"{d:g} days" + (" (the 6 h floor)" if days < T_MIN_DAYS else "")
    # A certainty equivalent at or under zero is not scaled by q: a doubtful loss is not a smaller loss.
    raw = ce / t * (q if ce > 0 else 1.0)
    parts["raw"], parts["score"] = raw, sig(raw)
    return parts


def rankable(parts: dict) -> bool:
    return parts.get("raw") is not None and parts.get("unranked") is None


_TERMS = (("ev", "expected profit"), ("keep", "risk"), ("speed", "turnover"), ("q", "data quality"))


def _terms(parts: dict) -> dict[str, float]:
    ev, ce, t, q = parts["ev"], parts["ce"], parts["t"], parts["q"]
    return {"ev": float(ev), "keep": (ce / ev) if ev else 0.0, "speed": 1.0 / t if t else 0.0, "q": float(q)}


def _phrase(term: str, parts: dict, ref: dict[str, float], up: bool) -> str:
    if term == "ev":
        return (f"a {'large' if up else 'small'} expected profit ({money(parts['ev'])}, "
                f"typical here {money(ref['ev'])})")
    if term == "keep":
        return (f"{'little' if up else 'a lot'} at risk ({money(parts['risk_haircut'])} taken off for the worst "
                f"likely profit of {money(parts['p10'])})")
    if term == "speed":
        word = {"gold_per_day": ("fast", "slow", "turnover"), "capital": ("light", "heavy", "use of gold x time"),
                "time": ("little", "much", "of your time")}[parts["objective"]]
        return f"{word[0] if up else word[1]} {word[2]} ({parts['t_basis']})"
    return f"{'strong' if up else 'weak'} data (quality {parts['q']:.2f}, typical here {ref['q']:.2f})"


def explain(parts_list: list[dict]) -> list[str]:
    """For ranked rows (best first): one line each naming the two terms that most set its place, measured
    against the typical (median) row of the same list. A single row is described by its own deductions."""
    if not parts_list:
        return []
    terms = [_terms(p) for p in parts_list]
    ref = {k: median(t[k] for t in terms) for k, _ in _TERMS}
    out = []
    for i, (p, t) in enumerate(zip(parts_list, terms)):
        head = f"#{i + 1}: {score_text(p['raw'], p['objective'])}"
        if len(parts_list) == 1:
            out.append(f"{head}: {money(p['ev'])} expected, {money(p['risk_haircut'])} off for risk, over "
                       f"{p['t_basis']}, x {p['q']:.2f} for data quality (the only ranked row).")
            continue
        dev = []
        for k, _ in _TERMS:
            a, b = t[k], ref[k]
            dev.append((abs(math.log(a / b)) if a > 0 and b > 0 else (math.inf if a != b else 0.0), k, a >= b))
        dev.sort(key=lambda d: (-d[0], d[1]))
        top = [d for d in dev[:2] if d[0] > 0.01]
        if not top:
            out.append(f"{head}: close to the typical row on every term.")
            continue
        out.append(f"{head}: mostly " + " and ".join(_phrase(k, p, ref, up) for _, k, up in top) + ".")
    return out


def opportunity_costs(ranked: list[tuple[str, int, float]]) -> dict[str, dict]:
    """ranked: (id, cost, raw score). For each row: its score less the best other score that the same gold
    could fund (an alternative costs no more than the row). Negative: that gold has a better use. None with
    the reason when nothing else fits in that gold."""
    out: dict[str, dict] = {}
    for rid, cost, raw in ranked:
        alts = [(r2, i2) for i2, c2, r2 in ranked if i2 != rid and c2 <= cost]
        if not alts:
            out[rid] = {"value": None, "alternative": None,
                        "reason": "no other ranked opportunity fits in this row's gold"}
            continue
        best, alt = max(alts)
        out[rid] = {"value": sig(raw - best), "alternative": alt, "alternative_score": sig(best),
                    "reason": "this row's score less the best other score the same gold could fund"}
    return out

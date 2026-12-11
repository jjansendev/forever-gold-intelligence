"""Validate the undercut model (market/selling.undercut_rate, EC-04) against your own realised postings.

The model is OPT-IN and stays off (services/items._post_price passes undercut=None). This module measures whether
switching it on would make the predicted days to sell and the predicted expiry rate closer to what really
happened to your auctions, and says whether the evidence supports switching it on. It never switches anything.

Realised postings (your auctions with a known outcome):
  own_auction_track       exact: the addon listed the auction with its id; outcome from your sale / expiry /
                          cancellation mail (or the addon saw it sold). Posted at first_seen.
  own_auction_hist_match  older mail matched to the Blizzard listing it most likely was (status 'matched' only).
                          Posted at snap_first_at.
  Cancelled auctions say nothing about selling and are counted, not used.

For each posting, AS OF the posting time (no later data except the measured share, see below):
  V   demand.estimate(..., now=posted_at): sizing_per_day (the low end, as best_post_price uses)
  s   demand.share(estimate)  (a measured share is read from demand_share as it is now: a small leak, said)
  C   units listed below your unit price in the newest snapshot at or before the posting (auction_observation,
      your own auction excluded by its id); no snapshot within SNAPSHOT_MAX_GAP_MS: the posting is skipped
  u   selling.undercut_pressure(..., now=posted_at); not known -> the posting is not comparable (counted)
  T   the listing length: first_time_left_s when the addon saw it, else the posting rules' duration (assumed)
  predicted days, fixed queue:  C/V + Q/(sV)                      (expiry.days_to_sell)
  predicted days, undercut:     C/(V-u) + Q/(s(V-u))              (u capped at MAX_UNDERCUT_SHARE x V)
  predicted P(expire), each:    1 - E[min(Q, X)]/Q, X ~ Poisson(s x max(0, V' x T - C))   (expiry.p_sell)
Actual days (sold only): outcome time (less the ~1 h sale-mail delay when the outcome came from mail) - posted.

Comparison on the SAME comparable postings (undercut known):
  days error   |predicted - actual| per sold posting; improvement = |err fixed| - |err undercut| (> 0: better)
  expiry       Brier score of P(expire) against expired (1) / sold (0); improvement = Brier fixed - Brier undercut
  intervals    90% percentile intervals from a block bootstrap over ISO weeks (postings in a week are not
               independent: same market moves); deterministic seed
Decision rule (DECISION_RULE): support switching on only when there are >= MIN_WEEKS weeks and >= MIN_SOLD sold
comparable postings, the days-error improvement's 90% interval lies above 0, every held-out week is judged
out of sample (the model has no parameter fitted here: each week is a held-out test; the majority of weeks must
improve), and the expiry Brier improvement's 90% interval does not lie entirely below 0. Otherwise: not supported
(or insufficient evidence). Everything is an estimate; nothing here guarantees a sale or a profit.
"""
from __future__ import annotations

import logging
import math
import random
import statistics
from typing import Any

log = logging.getLogger("goldintel.market.undercut_validation")

DAY_MS = 86_400_000
WEEK_DAYS = 7
SNAPSHOT_MAX_GAP_MS = 3 * 3_600_000     # the snapshot used for the queue at posting time: at most 3 h before it
SALE_MAIL_DELAY_MS = 65 * 60_000        # = calibration.SALE_MAIL_DELAY_MS
MIN_WEEKS = 4
MIN_SOLD = 30
BOOT = 2000
SEED = 20261211
LEVEL = 0.90
DECISION_RULE = (f"switch on only if: >= {MIN_WEEKS} weeks and >= {MIN_SOLD} sold comparable postings; the mean "
                 "days-to-sell absolute-error improvement (fixed minus undercut) has a 90% week-block bootstrap "
                 "interval entirely above 0; more than half of the weeks (each a held-out test: nothing is fitted) "
                 "improve; and the expiry Brier improvement's 90% interval is not entirely below 0")


# ── realised postings ─────────────────────────────────────────────────────────────────────────────
def realised_postings(repo, market_id: str | None = None) -> list[dict]:
    """Your auctions with a sold / expired / cancelled outcome: [{"source", "market_id", "item_id", "quantity",
    "unit", "posted_at", "outcome", "outcome_at", "outcome_source", "auction_ref", "time_left_s"}]."""
    out: list[dict] = []
    where, args = ("AND market_id=?", (market_id,)) if market_id else ("", ())
    try:
        for r in repo.query(
                "SELECT auction_id, market_id, item_id, quantity, buyout, first_seen, first_time_left_s, outcome, "
                "outcome_source, outcome_at, snap_unit FROM own_auction_track WHERE outcome IN "
                f"('sold','expired','cancelled') AND outcome_at IS NOT NULL AND market_id IS NOT NULL {where}", args):
            q = int(r["quantity"] or 0)
            if q <= 0:
                continue
            unit = r["snap_unit"] or (int(r["buyout"]) // q if r["buyout"] else None)
            out.append({"source": "tracked", "market_id": r["market_id"], "item_id": int(r["item_id"]), "quantity": q,
                        "unit": unit, "posted_at": int(r["first_seen"]), "outcome": r["outcome"],
                        "outcome_at": int(r["outcome_at"]), "outcome_source": r["outcome_source"],
                        "auction_ref": f"bz:{r['auction_id']}", "time_left_s": r["first_time_left_s"]})
    except Exception as exc:  # noqa: BLE001 - no tracking table (older database): no postings from it, said by count
        log.debug("undercut validation: own_auction_track unreadable: %s", exc)
    try:
        for r in repo.query(
                "SELECT market_id, item_id, quantity, outcome, outcome_at, auction_ref, snap_first_at, snap_unit "
                "FROM own_auction_hist_match WHERE status='matched' AND snap_first_at IS NOT NULL "
                f"AND outcome IN ('sold','expired','cancelled') {where}", args):
            out.append({"source": "history_match", "market_id": r["market_id"], "item_id": int(r["item_id"]),
                        "quantity": int(r["quantity"]), "unit": r["snap_unit"], "posted_at": int(r["snap_first_at"]),
                        "outcome": r["outcome"], "outcome_at": int(r["outcome_at"]), "outcome_source": "mail",
                        "auction_ref": r["auction_ref"], "time_left_s": None})
    except Exception as exc:  # noqa: BLE001
        log.debug("undercut validation: own_auction_hist_match unreadable: %s", exc)
    return out


def _cheaper_at(repo, p: dict) -> int | None:
    """Units listed below the posting's unit price in the newest snapshot at or before it (its own auction left
    out); None when there is no snapshot close enough."""
    if not p.get("unit"):
        return None
    key = str(p["item_id"])
    row = repo.query("SELECT MAX(observed_at) t FROM auction_observation WHERE market_id=? AND item_key=? AND "
                     "observed_at BETWEEN ? AND ?", (p["market_id"], key, p["posted_at"] - SNAPSHOT_MAX_GAP_MS,
                                                    p["posted_at"]))
    t = row[0]["t"] if row else None
    if t is None:
        return None
    r = repo.query("SELECT COALESCE(SUM(quantity),0) n FROM auction_observation WHERE market_id=? AND item_key=? "
                   "AND observed_at=? AND unit_buyout<? AND auction_ref<>?",
                   (p["market_id"], key, t, int(p["unit"]), p.get("auction_ref") or ""))
    return int(r[0]["n"] or 0)


def _p_expire(v: float, share: float, t_days: float, cheaper: int, q: int) -> float:
    from .expiry import expected_sold_fraction
    lam = share * max(0.0, v * t_days - cheaper)
    return 1.0 - expected_sold_fraction(lam, max(1, q))


def predict(p: dict, v: float | None, share: float, cheaper: int | None, undercut: dict | None,
            t_days: float) -> dict:
    """Both predictions for one posting (pure). -> {"comparable", "why"?, "days_fixed", "days_undercut",
    "p_expire_fixed", "p_expire_undercut", "undercut_per_day"}."""
    from .expiry import days_to_sell
    from .selling import MAX_UNDERCUT_SHARE
    if not v or v <= 0:
        return {"comparable": False, "why": "no demand estimate at posting time"}
    if cheaper is None:
        return {"comparable": False, "why": "no snapshot of the queue at posting time"}
    if not undercut or not undercut.get("known") or undercut.get("per_day") is None:
        return {"comparable": False, "why": "undercut not measurable at posting time: "
                + ((undercut or {}).get("reason") or "no measurement")}
    u = min(max(0.0, float(undercut["per_day"])), MAX_UNDERCUT_SHARE * v)
    q = int(p["quantity"])
    fixed = days_to_sell(q, cheaper, v, share)
    adj = days_to_sell(q, cheaper, v, share, u)
    return {"comparable": True, "days_fixed": fixed, "days_undercut": max(adj or fixed or 0.0, fixed or 0.0),
            "p_expire_fixed": _p_expire(v, share, t_days, cheaper, q),
            "p_expire_undercut": _p_expire(v - u, share, t_days, cheaper, q), "undercut_per_day": round(u, 3)}


def actual_days(p: dict) -> float | None:
    """Days from posting to sale (sold only), the sale-mail delay taken off when the outcome came from mail."""
    if p["outcome"] != "sold":
        return None
    end = p["outcome_at"] - (SALE_MAIL_DELAY_MS if p.get("outcome_source") == "mail" else 0)
    return max(0.0, (end - p["posted_at"]) / DAY_MS)


def collect(repo, now: int, market_id: str | None = None) -> dict:
    """Realised postings with both predictions: {"postings": [...], "counts": {...}}."""
    from . import demand as dm
    from .expiry import DepositRisk
    from .selling import undercut_pressure
    posts = realised_postings(repo, market_id)
    why_not: dict[str, int] = {}
    counts: dict[str, Any] = {"realised": len(posts), "cancelled": 0, "not_comparable": 0, "comparable": 0,
                              "why_not": why_not}
    dr = DepositRisk(repo, now)
    rows = []
    for p in posts:
        if p["outcome"] == "cancelled":
            counts["cancelled"] += 1
            continue
        key = str(p["item_id"])
        try:
            est = dm.estimate(repo, p["market_id"], key, p["posted_at"])
        except Exception as exc:  # noqa: BLE001 - a posting without an estimate is not comparable, counted
            log.debug("undercut validation: estimate failed: %s", exc)
            est = None
        if p.get("time_left_s"):
            t_days = float(p["time_left_s"]) / 86_400
        else:
            t_days = dr.durations()["hours"][dr.duration_code(p["item_id"])] / 24
        pr = predict(p, dm.sizing(est), dm.share(est), _cheaper_at(repo, p),
                     undercut_pressure(repo, p["market_id"], key, p["posted_at"]), t_days)
        if not pr["comparable"]:
            counts["not_comparable"] += 1
            why_not[pr["why"]] = why_not.get(pr["why"], 0) + 1
            continue
        counts["comparable"] += 1
        rows.append({**p, **pr, "actual_days": actual_days(p), "week": p["posted_at"] // (WEEK_DAYS * DAY_MS)})
    return {"postings": rows, "counts": counts}


# ── the comparison (pure) ─────────────────────────────────────────────────────────────────────────
def _interval(by_week: dict[int, list[float]], seed: int = SEED, reps: int = BOOT) -> tuple[float, float] | None:
    weeks = sorted(by_week)
    if not weeks:
        return None
    rng = random.Random(seed)
    means = []
    for _ in range(reps):
        xs = [x for w in (rng.choice(weeks) for _ in weeks) for x in by_week[w]]
        if xs:
            means.append(statistics.fmean(xs))
    if not means:
        return None
    means.sort()
    lo = means[int((1 - LEVEL) / 2 * (len(means) - 1))]
    hi = means[int((1 + LEVEL) / 2 * (len(means) - 1))]
    return round(lo, 4), round(hi, 4)


def _wilson(k: int, n: int, z: float = 1.6449) -> tuple[float, float] | None:
    if n <= 0:
        return None
    ph = k / n
    d = 1 + z * z / n
    c = (ph + z * z / (2 * n)) / d
    h = z * math.sqrt(ph * (1 - ph) / n + z * z / (4 * n * n)) / d
    return round(c - h, 4), round(c + h, 4)


def compare(postings: list[dict], counts: dict | None = None) -> dict:
    """The comparison and the decision for comparable postings (collect()["postings"])."""
    counts = dict(counts or {"realised": len(postings), "comparable": len(postings)})
    base = {"model_switched_on": False, "decision_rule": DECISION_RULE, "counts": counts, "estimate": True,
            "level": LEVEL}
    if not counts.get("realised"):
        return {**base, "status": "no_realised_postings", "supported": None,
                "verdict": "no realised postings: none of your auctions has a sold / expired outcome here "
                           "(the addon's tracked auctions and matched mail are empty); nothing to validate",
                "needs": "your auctions tracked by the addon (0.10.7+) with their sale / expiry mail"}
    if not postings:
        return {**base, "status": "no_comparable_postings", "supported": None,
                "verdict": "realised postings exist but none is comparable (see counts.why_not)"}
    sold = [p for p in postings if p.get("actual_days") is not None]
    done = [p for p in postings if p["outcome"] in ("sold", "expired")]
    d_week: dict[int, list[float]] = {}
    b_week: dict[int, list[float]] = {}
    per_week: dict[int, dict] = {}
    for p in sold:
        imp = abs(p["days_fixed"] - p["actual_days"]) - abs(p["days_undercut"] - p["actual_days"])
        d_week.setdefault(p["week"], []).append(imp)
    for p in done:
        y = 1.0 if p["outcome"] == "expired" else 0.0
        b_week.setdefault(p["week"], []).append((p["p_expire_fixed"] - y) ** 2 - (p["p_expire_undercut"] - y) ** 2)
    for w in sorted(set(d_week) | set(b_week)):
        per_week[w] = {"week_start_day": w * WEEK_DAYS, "sold": len(d_week.get(w, [])), "done": len(b_week.get(w, [])),
                       "days_improvement": round(statistics.fmean(d_week[w]), 4) if d_week.get(w) else None,
                       "brier_improvement": round(statistics.fmean(b_week[w]), 4) if b_week.get(w) else None}

    def mae(key):
        return round(statistics.fmean(abs(p[key] - p["actual_days"]) for p in sold), 4) if sold else None
    expired = sum(1 for p in done if p["outcome"] == "expired")
    days: dict[str, Any] = {"n_sold": len(sold), "actual_mean": round(statistics.fmean(p["actual_days"] for p in sold), 4) if sold else None,
            "predicted_mean_fixed": round(statistics.fmean(p["days_fixed"] for p in sold), 4) if sold else None,
            "predicted_mean_undercut": round(statistics.fmean(p["days_undercut"] for p in sold), 4) if sold else None,
            "mae_fixed": mae("days_fixed"), "mae_undercut": mae("days_undercut"),
            "improvement_mean": round(statistics.fmean(x for v in d_week.values() for x in v), 4) if sold else None,
            "improvement_interval": _interval(d_week)}
    exp: dict[str, Any] = {"n": len(done), "expired": expired, "actual_rate": round(expired / len(done), 4) if done else None,
           "actual_interval": _wilson(expired, len(done)),
           "predicted_rate_fixed": round(statistics.fmean(p["p_expire_fixed"] for p in done), 4) if done else None,
           "predicted_rate_undercut": round(statistics.fmean(p["p_expire_undercut"] for p in done), 4) if done else None,
           "brier_improvement_mean": round(statistics.fmean(x for v in b_week.values() for x in v), 4) if done else None,
           "brier_improvement_interval": _interval(b_week)}
    weeks = len(per_week)
    better = sum(1 for w in per_week.values() if (w["days_improvement"] or 0) > 0)
    di, bi = days["improvement_interval"], exp["brier_improvement_interval"]
    enough = weeks >= MIN_WEEKS and len(sold) >= MIN_SOLD
    supported = bool(enough and di and di[0] > 0 and better * 2 > weeks and not (bi and bi[1] < 0))
    if not enough:
        status, verdict = "insufficient", (f"insufficient evidence: {weeks} week(s), {len(sold)} sold comparable "
                                           f"posting(s) ({MIN_WEEKS} weeks and {MIN_SOLD} sold needed)")
    elif supported:
        status, verdict = "supported", ("the evidence supports switching the undercut model on (the rule holds); "
                                        "the lead decides: this function switches nothing")
    else:
        status, verdict = "not_supported", "the evidence does not support switching the undercut model on"
    return {**base, "status": status, "supported": supported if enough else None, "verdict": verdict,
            "weeks": weeks, "weeks_improved": better, "days_to_sell": days, "expiry": exp,
            "per_week": list(per_week.values())}


def validate(repo, now: int, market_id: str | None = None) -> dict:
    """collect + compare: the whole validation for a database (read-only)."""
    c = collect(repo, now, market_id)
    out = compare(c["postings"], c["counts"])
    out["market_id"] = market_id
    return out

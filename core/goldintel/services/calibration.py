"""Does confidence predict results? Calibration of the recommendation confidence against outcomes.

Every recommendation carries a confidence (conf / conf_effective, market/quote.py's trust model: source
reliability x sample size x market depth x age; High >= 0.70, Medium >= 0.40, Low below, as the dashboard's
trust badge words it). This module measures whether High rows actually do better than Low ones, from two
kinds of evidence that are never mixed:

  replay    the Scorecard's walk-forward replay (flipping/scorecard.py): each signal a rule would have raised
            on a past day, with the confidence the live engine would have given that day's price
            (replay_confidence). Outcome: net return after the AH cut at the daily market value `horizon`
            days later (no deposit: the replay can't know it). A rough check at daily market value, labelled so.
  realised  your own trades: predictions recorded when a line went into the cart (trade_prediction, with the
            confidence the line carried since migration 21) matched to the purchase and sale mail that
            realised them (services/track_record.py). Lines recorded without a confidence are counted and
            left out, never treated as 0.

Per bucket (High / Medium / Low, plus 0.1-wide bins when there are enough signals): n, hit rate (net
return > 0), mean net return with a 90% by-day block-bootstrap interval (scorecard.block_bootstrap_ci),
the mean confidence, and the mean predicted chance of profit where one exists (none of these sources
records one: the field stays null with the reason). The ordering test compares buckets pairwise (High - Medium,
Medium - Low, High - Low) on hit rate and on mean return with a by-day block-bootstrap interval of the
difference.

verdicts() is a pure function: per bucket "well ordered" / "overconfident" / "underconfident" /
"not enough data", with the reason. Nothing here changes a live ranking. mapping() + apply_board() are an
OPT-IN adjustment (setting `opp.calibrate`, default off) from REALISED evidence only, once every bucket it
touches has MIN_REALISED outcomes; each adjusted row says so.
"""
from __future__ import annotations

import math
import random
import statistics
from collections import defaultdict

DAY_MS = 86_400_000
CONF_HIGH = 0.70             # the trust badge's words (web/app.js trustLevel): High >= 0.70
CONF_MEDIUM = 0.40           # Medium >= 0.40, Low below
BUCKETS = (("High", CONF_HIGH, None), ("Medium", CONF_MEDIUM, CONF_HIGH), ("Low", None, CONF_MEDIUM))
ORDER = [b[0] for b in BUCKETS]                      # most confident first
MIN_REALISED = 20            # realised outcomes per bucket before a verdict or an adjustment
BOOT_REPS = 400
SEED = 1729
SETTING = "opp.calibrate"
REPLAY_LABEL = "replay: rough check at daily market value"
REALISED_LABEL = "your realised trades (cart predictions matched to sale mail)"
VERDICT_TEXT = {"well_ordered": "well ordered", "overconfident": "overconfident",
                "underconfident": "underconfident", "not_enough": "not enough data"}


def level(conf: float | None) -> str | None:
    if conf is None:
        return None
    return "High" if conf >= CONF_HIGH else "Medium" if conf >= CONF_MEDIUM else "Low"


def _bin(conf: float) -> int:
    return min(9, max(0, int(conf * 10 + 1e-9)))


def _diff_ci(a: list[tuple[int, float]], b: list[tuple[int, float]], reps: int = BOOT_REPS,
             seed: int = SEED) -> list[float] | None:
    """90% interval of mean(a) - mean(b), resampling whole DAYS (signals on one day share one market).
    None with fewer than 5 values on a side or fewer than 2 distinct days."""
    if len(a) < 5 or len(b) < 5:
        return None
    by: dict[int, list[list[float]]] = defaultdict(lambda: [[], []])
    for d, x in a:
        by[d][0].append(x)
    for d, x in b:
        by[d][1].append(x)
    blocks = [(sum(u), len(u), sum(v), len(v)) for u, v in by.values()]
    if len(blocks) < 2:
        return None
    rng = random.Random(seed)
    k = len(blocks)
    diffs = []
    for _ in range(reps):
        sa = na = sb = nb = 0.0
        for _ in range(k):
            ba = blocks[rng.randrange(k)]
            sa, na, sb, nb = sa + ba[0], na + ba[1], sb + ba[2], nb + ba[3]
        if na and nb:
            diffs.append(sa / na - sb / nb)
    if len(diffs) < reps // 2:
        return None
    diffs.sort()
    n = len(diffs)
    return [round(diffs[int(0.05 * (n - 1))], 4), round(diffs[math.ceil(0.95 * (n - 1))], 4)]


def bucket_stats(sig: list[dict], min_n: int) -> dict:
    """Stats of one bucket's signals: [{day, conf, ret (net return or None), base (baseline or None)}]."""
    from ..flipping.scorecard import block_bootstrap_ci
    n = len(sig)
    rets = [(s["day"], s["ret"]) for s in sig if s.get("ret") is not None]
    wins = sum(1 for s in sig if s.get("win"))
    ex = [(s["day"], s["ret"] - s["base"]) for s in sig if s.get("ret") is not None and s.get("base") is not None]
    out = {"n": n, "wins": wins, "hit_rate": round(wins / n, 3) if n else None,
           "n_with_return": len(rets),
           "mean_net": round(statistics.fmean(x for _, x in rets), 4) if rets else None,
           "net_ci90": block_bootstrap_ci([x for _, x in rets], [d for d, _ in rets]) if rets else None,
           "mean_excess": round(statistics.fmean(x for _, x in ex), 4) if ex else None,
           "excess_ci90": block_bootstrap_ci([x for _, x in ex], [d for d, _ in ex]) if ex else None,
           "mean_conf": round(statistics.fmean(s["conf"] for s in sig), 3) if n else None,
           "days": len({s["day"] for s in sig}), "enough": n >= min_n,
           "mean_predicted_chance": None}
    return out


def table(signals: list[dict], min_n: int, *, predicted_note: str) -> dict:
    """Buckets (High / Medium / Low), 0.1-wide bins, the pairwise ordering tests and the verdicts."""
    by: dict[str, list[dict]] = {b: [] for b in ORDER}
    bins: dict[int, list[dict]] = defaultdict(list)
    for s in signals:
        by[level(s["conf"]) or "Low"].append(s)
        bins[_bin(s["conf"])].append(s)
    buckets = []
    for name, lo, hi in BUCKETS:
        st = bucket_stats(by[name], min_n)
        st.update(bucket=name, lo=lo, hi=hi, predicted_chance_note=predicted_note)
        buckets.append(st)
    deciles = []
    for b in sorted(bins):
        st = bucket_stats(bins[b], min_n)
        st.update(bucket=f"{b / 10:.1f}-{(b + 1) / 10:.1f}", lo=b / 10, hi=(b + 1) / 10 if b < 9 else None)
        deciles.append(st)
    tests = ordering(by)
    return {"signals": len(signals), "buckets": buckets, "deciles": deciles,
            "deciles_shown": sum(1 for d in deciles if d["enough"]) >= 3,
            "tests": tests, "verdicts": verdicts({b["bucket"]: b for b in buckets}, tests, min_n),
            "summary": order_summary({b["bucket"]: b for b in buckets}, tests, min_n)}


def ordering(by: dict[str, list[dict]]) -> list[dict]:
    """Pairwise differences (higher bucket minus lower) in hit rate and mean net return, with by-day intervals."""
    out = []
    for i, a in enumerate(ORDER):
        for b in ORDER[i + 1:]:
            sa, sb = by.get(a) or [], by.get(b) or []
            hit_a = [(s["day"], 1.0 if s.get("win") else 0.0) for s in sa]
            hit_b = [(s["day"], 1.0 if s.get("win") else 0.0) for s in sb]
            ret_a = [(s["day"], s["ret"]) for s in sa if s.get("ret") is not None]
            ret_b = [(s["day"], s["ret"]) for s in sb if s.get("ret") is not None]
            row: dict = {"higher": a, "lower": b, "n_higher": len(sa), "n_lower": len(sb)}
            for metric, xa, xb in (("hit_rate", hit_a, hit_b), ("mean_net", ret_a, ret_b)):
                row[metric] = (round(statistics.fmean(x for _, x in xa) - statistics.fmean(x for _, x in xb), 4)
                               if xa and xb else None)
                row[metric + "_ci90"] = _diff_ci(xa, xb)
            out.append(row)
    return out


METRIC_WORDS = {"hit_rate": "hit rate", "mean_net": "mean net return"}


def _pct(x: float) -> str:
    return f"{x * 100:+.1f} pts" if x is not None else "?"


def verdicts(buckets: dict[str, dict], tests: list[dict], min_n: int) -> dict[str, dict]:
    """Per bucket: {code, verdict, reason}. Pure.

    not_enough      the bucket has fewer than min_n signals, no other bucket with min_n to compare with, or it is
                    out of order by point estimate but every difference's 90% interval includes zero
    overconfident   it did CLEARLY worse (the whole 90% interval of the difference below zero) than a LESS
                    confident bucket on hit rate or mean net return
    underconfident  it did clearly better than a MORE confident bucket
    well_ordered    otherwise: every comparison with a bucket that has min_n is in the expected direction by
                    point estimate on both metrics (the reason says whether the separation is clear)"""
    out = {}
    rank = {b: i for i, b in enumerate(ORDER)}
    for name in ORDER:
        b = buckets.get(name) or {"n": 0}
        if b["n"] < min_n:
            out[name] = _v("not_enough", f"{b['n']} of the {min_n} signals needed")
            continue
        over, under, inverted, clear = [], [], [], []
        compared = 0
        for t in tests:
            if name not in (t["higher"], t["lower"]):
                continue
            other = t["lower"] if t["higher"] == name else t["higher"]
            if (buckets.get(other) or {"n": 0})["n"] < min_n:
                continue
            compared += 1
            sign = 1 if t["higher"] == name else -1           # this bucket minus the other
            for m in ("hit_rate", "mean_net"):
                d, ci = t[m], t[m + "_ci90"]
                if d is None:
                    continue
                d, ci = d * sign, ([ci[0] * sign, ci[1] * sign] if ci else None)
                if ci:
                    ci = sorted(ci)
                desc = f"{METRIC_WORDS[m]} {_pct(d)} vs {other}" + (f" (90% interval {_pct(ci[0])} to {_pct(ci[1])})"
                                                                     if ci else " (no interval: too few days)")
                less_conf = rank[other] > rank[name]
                if less_conf:      # expected: this bucket >= the other
                    if ci and ci[1] < 0:
                        over.append(desc)
                    elif d < 0:
                        inverted.append(desc)
                    elif ci and ci[0] > 0:
                        clear.append(desc)
                else:              # expected: this bucket <= the other
                    if ci and ci[0] > 0:
                        under.append(desc)
                    elif d > 0:
                        inverted.append(desc)
                    elif ci and ci[1] < 0:
                        clear.append(desc)
        if not compared:
            out[name] = _v("not_enough", f"no other bucket has the {min_n} signals needed to compare with")
        elif over:
            out[name] = _v("overconfident", "clearly worse than a less confident bucket: " + "; ".join(over))
        elif under:
            out[name] = _v("underconfident", "clearly better than a more confident bucket: " + "; ".join(under))
        elif inverted:
            out[name] = _v("not_enough", "out of the expected order by point estimate, but within the noise: "
                           + "; ".join(inverted) + ". More signals are needed to tell")
        else:
            out[name] = _v("well_ordered", ("in the expected order, clearly: " + "; ".join(clear)) if clear else
                           "in the expected order by point estimate, but the 90% intervals of the differences include "
                           "zero (not clearly separated)")
    return out


def _v(code: str, reason: str) -> dict:
    return {"code": code, "verdict": VERDICT_TEXT[code], "reason": reason}


def order_summary(buckets: dict[str, dict], tests: list[dict], min_n: int) -> dict:
    """Is High > Medium > Low on hit rate and on mean net return? yes (every adjacent step clearly up),
    in_order (by point estimate only), no (an adjacent step clearly the wrong way), unclear, or not_enough."""
    res: dict[str, dict] = {}
    for m in ("hit_rate", "mean_net"):
        steps = [t for t in tests if ORDER.index(t["lower"]) - ORDER.index(t["higher"]) == 1
                 and (buckets.get(t["higher"]) or {"n": 0})["n"] >= min_n
                 and (buckets.get(t["lower"]) or {"n": 0})["n"] >= min_n and t[m] is not None]
        if not steps:
            res[m] = {"code": "not_enough", "text": "not enough data in two adjacent buckets"}
            continue
        ci = [t[m + "_ci90"] for t in steps]
        if any(c and c[1] < 0 for c in ci):
            code, text = "no", "a more confident bucket did clearly worse than the next one down"
        elif all(c and c[0] > 0 for c in ci):
            code, text = "yes", "each more confident bucket did clearly better than the next one down"
        elif all(t[m] > 0 for t in steps):
            code, text = "in_order", "in order by point estimate; the intervals overlap"
        else:
            code, text = "unclear", "out of order by point estimate, within the noise"
        res[m] = {"code": code, "text": text, "steps": [f"{t['higher']} > {t['lower']}" for t in steps]}
    return res


# ── evidence ──────────────────────────────────────────────────────────────────────────────────────────
def replay_signals(svc, market_id: str, horizon: int) -> tuple[list[dict], dict]:
    """The replay's signals, one per (day, item): several rules firing on the same item and day are one
    recommendation with one outcome (the confidence is the same for all of them)."""
    from ..flipping.scorecard import replay_cached
    rep = replay_cached(svc, market_id, horizon)
    seen: dict[tuple[int, str], dict] = {}
    raw = rep.get("signals") or []
    for s in raw:
        k = (s["day"], s["item_key"])
        if k in seen:
            seen[k]["rules"].append(s["rule"])
            continue
        seen[k] = {"day": s["day"], "item_key": s["item_key"], "conf": s["conf"], "ret": s["net_return"],
                   "base": s["baseline"], "win": s["net_return"] > 0, "rules": [s["rule"]]}
    return list(seen.values()), {"raw_signals": len(raw), "items": rep.get("items"), "days": rep.get("days")}


def realised_signals(repo, now: int) -> tuple[list[dict], dict]:
    """Resolved predictions with a recorded confidence: hit = realised profit > 0, net return = realised profit
    / (buy price x units sold) when the buy price is known (else None, counted)."""
    from .track_record import outcomes
    try:
        rows = outcomes(repo, now)
    except Exception:  # noqa: BLE001 - no trade_prediction table (before migration 15) or no mail yet
        rows = []
    sig, no_conf, unresolved, no_price = [], 0, 0, 0
    for r in rows:
        if not r["units_sold"]:
            unresolved += 1
            continue
        conf = r.get("conf")
        if conf is None:
            no_conf += 1
            continue
        cost = (r.get("buy_price") or 0) * r["units_sold"]
        ret = r["realised"] / cost if cost > 0 else None
        no_price += ret is None
        sig.append({"day": r["created_at"] // DAY_MS, "conf": float(conf), "ret": ret, "base": None,
                    "win": r["realised"] > 0, "predicted": r["predicted"], "realised": r["realised"],
                    "conf_basis": r.get("conf_basis"), "strategy": r["strategy"]})
    return sig, {"predictions": len(rows), "resolved": len(rows) - unresolved, "unresolved": unresolved,
                 "without_conf": no_conf, "without_buy_price": no_price}


def _delivered(t: dict, sig: list[dict]) -> None:
    """Realised buckets also say how much of the predicted profit was delivered (realised / predicted)."""
    for b in t["buckets"]:
        rows = [s for s in sig if level(s["conf"]) == b["bucket"]]
        pred, real = sum(s["predicted"] for s in rows), sum(s["realised"] for s in rows)
        b["predicted"], b["realised"] = (pred, real) if rows else (None, None)
        b["delivered"] = round(real / pred, 3) if pred > 0 else None


# ── opt-in adjustment (realised evidence only) ──────────────────────────────────────────────────────────
def _pav(vals: list[tuple[float, int]]) -> list[float]:
    """Pool-adjacent-violators: the weighted isotonic (non-increasing, most confident first) fit."""
    blocks: list[list[float]] = [[v, w, 1] for v, w in vals]
    i = 0
    while i < len(blocks) - 1:
        if blocks[i][0] < blocks[i + 1][0]:
            a, b = blocks[i], blocks[i + 1]
            w = a[1] + b[1]
            blocks[i] = [(a[0] * a[1] + b[0] * b[1]) / w if w else (a[0] + b[0]) / 2, w, a[2] + b[2]]
            del blocks[i + 1]
            i = max(0, i - 1)
        else:
            i += 1
    out: list[float] = []
    for v, _, k in blocks:
        out += [v] * int(k)
    return out


def mapping(realised_buckets: list[dict], min_n: int = MIN_REALISED) -> dict:
    """Per-bucket scaling from REALISED outcomes, never from the replay. Treats a bucket's mean confidence as the
    chance of profit it claims (an assumption, stated): a bucket whose realised hit rate (isotonic fit over the
    buckets, so a more confident bucket is never mapped below a less confident one) is below its mean
    confidence is scaled down to match; it is never scaled up. Only buckets with min_n outcomes get a factor;
    every bucket must have min_n for the isotonic fit to use it (else only the eligible ones are fitted)."""
    elig = [b for b in realised_buckets if b["n"] >= min_n and b["hit_rate"] is not None and b["mean_conf"]]
    if not elig:
        return {"eligible": False, "factors": {},
                "reason": f"no confidence bucket has {min_n} realised outcomes with a recorded confidence yet"}
    fit = _pav([(b["hit_rate"], b["n"]) for b in elig])
    factors = {}
    for b, h in zip(elig, fit):
        f = round(min(1.0, h / b["mean_conf"]), 3)
        factors[b["bucket"]] = {"factor": f, "n": b["n"], "hit_rate": b["hit_rate"], "fitted_hit_rate": round(h, 3),
                                "mean_conf": b["mean_conf"]}
    missing = [b["bucket"] for b in realised_buckets if b["bucket"] not in factors]
    return {"eligible": True, "factors": factors,
            "reason": "scaled from your realised trades" + (f"; {', '.join(missing)} left as shown (fewer than "
                                                            f"{min_n} outcomes)" if missing else "")}


_MAP_MEMO: dict = {}


def realised_mapping(repo, now: int) -> dict:
    """mapping() of the realised evidence, memoised per hour and per count of predictions and mail."""
    try:
        k = repo.one("SELECT (SELECT COUNT(*) FROM trade_prediction) p, (SELECT COUNT(*) FROM auction_mail) m")
        key = (getattr(repo, "path", id(repo)), now // 3_600_000, k["p"], k["m"])
    except Exception:  # noqa: BLE001 - no table: nothing to calibrate from
        return {"eligible": False, "factors": {}, "reason": "no recorded predictions"}
    if key not in _MAP_MEMO:
        sig, _ = realised_signals(repo, now)
        if len(_MAP_MEMO) > 8:
            _MAP_MEMO.clear()
        _MAP_MEMO[key] = mapping(table(sig, MIN_REALISED, predicted_note="")["buckets"])
    return _MAP_MEMO[key]


def enabled(repo) -> bool:
    try:
        return bool(repo.get_setting(SETTING))
    except Exception:  # noqa: BLE001
        return False


def apply_rows(rows: list[dict], cal: dict) -> int:
    """Scale each row's conf_effective by its bucket's factor (cal = mapping()); every adjusted row keeps
    conf_uncalibrated and says so in `calibration`. Idempotent. Returns how many rows changed."""
    if not cal.get("eligible"):
        return 0
    n = 0
    for r in rows:
        c0 = r.get("conf_effective")
        prev = r.get("calibration") if isinstance(r.get("calibration"), dict) else None
        if prev and prev.get("applied") and c0 == prev.get("conf_after"):
            c0 = r.get("conf_uncalibrated")             # already adjusted: start again from the unadjusted figure
        if c0 is None:
            continue
        lv = level(float(c0))
        f = (cal["factors"].get(lv) or {}) if lv else {}
        if "factor" not in f:
            continue
        after = round(float(c0) * f["factor"], 3)
        r["conf_uncalibrated"] = c0
        r["conf_effective"] = after
        r["calibration"] = {"applied": True, "bucket": lv, "factor": f["factor"], "n": f["n"],
                            "hit_rate": f["hit_rate"], "conf_after": after, "basis": "realised trades",
                            "note": (f"confidence scaled x{f['factor']:g} from your realised trades: {lv} rows made "
                                     f"money on {round(f['hit_rate'] * 100)}% of {f['n']} resolved trades "
                                     f"(setting {SETTING})")}
        n += 1
    return n


def apply_board(repo, board: dict, now: int) -> dict:
    """The opt-in board hook: with `opp.calibrate` on and enough realised evidence, adjust the board's rows (and
    full needs-recipe rows) and add board['calibration']; with it off, nothing changes. Never raises."""
    if not enabled(repo):
        return board
    try:
        cal = realised_mapping(repo, now)
        rows = list(board.get("rows") or []) + [r for r in board.get("needs_recipe") or []
                                                if isinstance(r, dict) and "conf_effective" in r]
        n = apply_rows(rows, cal)
        board["calibration"] = {"setting": SETTING, "applied": n > 0, "rows_adjusted": n, "reason": cal.get("reason"),
                                "factors": cal.get("factors")}
    except Exception as e:  # noqa: BLE001 - calibration must never break the board
        board["calibration"] = {"setting": SETTING, "applied": False, "reason": f"calibration unavailable: {e}"}
    return board


# ── the service ─────────────────────────────────────────────────────────────────────────────────────────
def summary(svc, market_id: str, now: int | None = None, horizon: int = 7) -> dict:
    """GET /api/confidence-calibration: does confidence predict results, from the replay and from your realised trades."""
    from ..flipping.scorecard import MIN_SIGNALS
    now = svc.clock() if now is None else now
    out: dict = {"market_id": market_id, "horizon_days": horizon,
                 "thresholds": {"High": CONF_HIGH, "Medium": CONF_MEDIUM},
                 "min_replay": MIN_SIGNALS, "min_realised": MIN_REALISED}
    try:
        sig, meta = replay_signals(svc, market_id, horizon)
        rep = table(sig, MIN_SIGNALS, predicted_note="the replayed rules give no chance of profit, only a confidence")
        rep.update(label=REPLAY_LABEL, available=True, **meta)
    except Exception as e:  # noqa: BLE001 - say why, never invent a table
        rep = {"label": REPLAY_LABEL, "available": False, "error": f"the replay couldn't run: {e}", "signals": 0,
               "buckets": [], "deciles": [], "tests": [], "verdicts": {}, "summary": {}}
    out["replay"] = rep
    rsig, rmeta = realised_signals(svc.repo, now)
    real = table(rsig, MIN_REALISED, predicted_note="a cart prediction records an expected profit, not a chance; "
                                                     "see delivered (realised / predicted)")
    _delivered(real, rsig)
    real.update(label=REALISED_LABEL, available=True, **rmeta)
    out["realised"] = real
    cal = mapping(real["buckets"])
    out["calibration"] = {"setting": SETTING, "enabled": enabled(svc.repo), **cal,
                          "note": "opt-in, off by default; uses realised trades only, never the replay; scales a "
                                  "bucket's confidence down to its realised hit rate (never up); every adjusted row "
                                  "says so"}
    out["notes"] = [
        f"buckets: High >= {CONF_HIGH:.2f}, Medium >= {CONF_MEDIUM:.2f}, Low below (the trust badge's words)",
        "hit rate = share of signals with a net return above zero; net return = price after the horizon less the "
        "AH cut, vs the price at the signal (replay: daily market values, no deposit; realised: your sale mail "
        "less your purchase)",
        "90% intervals resample whole days: signals on the same day move together",
        f"a verdict needs {MIN_SIGNALS} replayed or {MIN_REALISED} realised signals per bucket",
        "replay signals are one per item and day (several rules firing together count once); the flip rules only "
        "fire above their own minimum confidence (0.25 to 0.6), so Low is mostly the rules with low or no minimum",
        "confidence measures how much to trust the price data, not a promised chance of profit: a well-ordered "
        "table means more trusted rows did better here, not that any row will make money"]
    return out

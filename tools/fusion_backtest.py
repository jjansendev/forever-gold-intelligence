#!/usr/bin/env python3
"""Backtest of the sales-rate fusion SHADOW model (core/goldintel/market/fusion.py, docs/SALES_FUSION.md).

  python3 tools/fusion_backtest.py                       synthetic truth: fused vs current vs single sources
  python3 tools/fusion_backtest.py --items 60 --seed 3   smaller / other seed
  python3 tools/fusion_backtest.py --shadow DB --market M [--today D] [--days 14] [--limit N] [--area us:house:113]
                                                         real data, READ ONLY (sqlite mode=ro): current vs fused per
                                                         item; --out FILE writes the JSON report

The synthetic simulator knows the truth: a true sales rate path per item (a random walk with step changes), the
listing inference with an over-count factor and Poisson noise, a TSM sample (a fraction p of sales, Poisson thinning,
zeros included, a 7-day average), your own sales (a share s of true sales) with an independently measured share, and
the shared-sales floor. House biases vary per house. Standard library only.

SWITCH RULE (printed with every run): the fused model may replace the current one only when, on held-out weeks of your
own realised sales, its MAE is lower with a 95% block-bootstrap interval of the gain excluding 0, and its 80% interval
coverage is within 0.7-0.9. Until then it stays a shadow.
"""
from __future__ import annotations

import argparse
import json
import math
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "core"))

from goldintel.market import fusion as fu  # noqa: E402
from goldintel.market.demand import from_rows  # noqa: E402

DAY0 = 20000
DAY_MS = 86_400_000


# ── random helpers (stdlib) ──────────────────────────────────────────────────────────────────────────────────
def poisson(rng: random.Random, lam: float) -> int:
    if lam <= 0:
        return 0
    if lam > 40:
        return max(0, int(round(rng.gauss(lam, math.sqrt(lam)))))
    lim, k, p = math.exp(-lam), 0, 1.0
    while True:
        p *= rng.random()
        if p <= lim:
            return k
        k += 1


def binom(rng: random.Random, n: int, p: float) -> int:
    if n <= 0 or p <= 0:
        return 0
    if p >= 1:
        return n
    if n > 60:
        return min(n, max(0, int(round(rng.gauss(n * p, math.sqrt(n * p * (1 - p)))))))
    return sum(1 for _ in range(n) if rng.random() < p)


def poisson_q(lam: float, q: float) -> int:
    """Quantile of Poisson(lam)."""
    if lam <= 0:
        return 0
    if lam > 200:
        return max(0, int(round(lam + math.sqrt(lam) * fu.Z80 * (1 if q > 0.5 else -1))))
    k, p = 0, math.exp(-lam)
    c = p
    while c < q:
        k += 1
        p *= lam / k
        c += p
    return k


# ── the simulator ────────────────────────────────────────────────────────────────────────────────────────────
HOUSES = (  # (name, inference over-count, TSM share p)
    ("A", 1.8, 0.30),
    ("B", 1.3, 0.15),
    ("C", 2.5, 0.60),
)


def simulate(n_items: int = 120, n_days: int = 70, seed: int = 1, houses=HOUSES, anchored: float = 0.25,
             tsm: float = 0.7, shared: float = 0.2, steps: float = 0.3, thin: bool = False) -> list[dict]:
    """[{name, f_inf, p_tsm, items: [{inp: ItemInput, truth: {day: log rate}, step_day, rows: [inference rows]}]}]."""
    rng = random.Random(seed)
    out = []
    for name, f_inf, p_tsm in houses:
        items = []
        for i in range(n_items):
            lo, hi = (math.log(0.2), math.log(3)) if thin else (math.log(0.2), math.log(200))
            x = rng.uniform(lo, hi)
            fi = f_inf * math.exp(rng.gauss(0, 0.25))
            pi = min(1.0, p_tsm * math.exp(rng.gauss(0, 0.4)))
            step_day = rng.randint(32, 60) if rng.random() < steps else None
            step_f = rng.choice((0.4, 2.5))
            has_tsm = rng.random() < tsm
            anc = rng.random() < anchored
            sh = rng.random() < shared
            s_own = rng.uniform(0.05, 0.5)
            inp = fu.ItemInput(f"{name}{i}")
            if anc:
                inp.share = fu.Share(min(0.9, s_own * math.exp(rng.gauss(0, 0.15))), 0.2, True, "simulated")
            truth: dict[int, float] = {}
            tsm_hist: list[int] = []
            rows = []
            for t in range(n_days):
                day = DAY0 + t
                x += rng.gauss(0, 0.05)
                if step_day is not None and t == step_day:
                    x += math.log(step_f)
                truth[day] = x
                lam = math.exp(x)
                n = poisson(rng, lam)
                hours = rng.choice((24, 24, 24, 24, 24, 22, 12, 6))
                frac = hours / 24
                n_cov = binom(rng, n, frac)
                if fi >= 1:
                    est = n_cov + poisson(rng, (fi - 1) * lam * frac)
                else:
                    est = binom(rng, n_cov, fi)
                certain = binom(rng, n_cov, 0.1)
                early = max(0, est - certain)
                rough = hours if hours <= 6 else 0
                row = {"day": day, "source": "repo", "sales_est": float(est), "sales_lo": certain,
                       "sales_hi": int(est * 1.3) + 1, "partial": certain, "early": early, "cancels": 0,
                       "ambiguous": int(0.4 * early), "events": est, "span_ms": hours * 3_600_000,
                       "pairs": hours if hours > 6 else 1, "rough_pairs": 1 if rough else 0,
                       "max_gap_ms": (6 if rough else 1) * 3_600_000, "sold_value": 0}
                rows.append(row)
                o = fu.DayObs(inf=row)
                tsm_hist.append(binom(rng, n, pi))
                if has_tsm and t >= 6:
                    o.tsm = round(sum(tsm_hist[-7:]) / 7, 3)
                if anc:
                    o.own, o.own_exposure = binom(rng, n, s_own), 1.0
                if sh:
                    o.shared = binom(rng, n, 0.08) or None
                inp.days[day] = o
            items.append({"inp": inp, "truth": truth, "step_day": None if step_day is None else DAY0 + step_day,
                          "rows": rows, "share_true": s_own if anc else None})
        out.append({"name": name, "f_inf": f_inf, "p_tsm": p_tsm, "items": items})
    return out


# ── evaluation ──────────────────────────────────────────────────────────────────────────────────────────────
def _current(rows: list[dict], day: int, days: int = 14) -> dict | None:
    sel = [r for r in rows if day - days <= r["day"] <= day]
    return from_rows(sel, day) if sel else None


def evaluate(sim: list[dict], bias_to_t: int = 27, eval_from_t: int = 28, holdout_weeks: int = 5) -> dict:
    n_days = max(len(it["truth"]) for h in sim for it in h["items"])
    d0, d_last = DAY0, DAY0 + n_days - 1
    acc: dict = {k: [] for k in ("fused", "current", "tsm", "own_share")}
    cov = {"fused": [], "current": []}
    width = {"fused": [], "current": []}
    thin = {"fused": [], "current": [], "cov_f": [], "cov_c": []}
    lags = {"fused": [], "current": []}
    tsm_zero = 0
    bias_rows = []
    switch_rows = []
    for h in sim:
        items = [it["inp"] for it in h["items"]]
        hb = fu.learn_house_biases(items, d0, d0 + bias_to_t)
        desc = fu.describe_biases(hb)
        bias_rows.append({"house": h["name"], "true_inf": h["f_inf"], "learned_inf": desc["inf"]["factor"],
                          "inf80": [desc["inf"]["lo80"], desc["inf"]["hi80"]], "inf_learned": desc["inf"]["learned"],
                          "true_tsm": h["p_tsm"], "learned_tsm": desc["tsm"]["factor"],
                          "tsm80": [desc["tsm"]["lo80"], desc["tsm"]["hi80"]], "tsm_learned": desc["tsm"]["learned"],
                          "anchored_items": hb.n_anchored, "pooled_items": hb.n_items})
        for it in h["items"]:
            inp, truth = it["inp"], it["truth"]
            f = fu.fuse_item(inp, hb, d0, d_last, path=True)
            fpath = {d: (m, v) for d, m, v in f["path"]}
            cur_by: dict[int, dict | None] = {}
            for day in range(d0 + 14, d_last + 1):
                cur_by[day] = _current(it["rows"], day)
            for day in range(d0 + eval_from_t, d_last + 1):
                x = truth[day]
                m, v = fpath[day]
                sd = math.sqrt(v)
                lo, hi = m - fu.Z80 * sd, m + fu.Z80 * sd
                acc["fused"].append(abs(m - x))
                cov["fused"].append(lo <= x <= hi)
                width["fused"].append(hi - lo)
                c = cur_by[day]
                if c and c["units_per_day"] > 0:
                    cm = math.log(c["units_per_day"])
                    acc["current"].append(abs(cm - x))
                    clo, chi = math.log(max(c["lo80"], 1e-3)), math.log(max(c["hi80"], 1e-3))
                    cov["current"].append(clo <= x <= chi)
                    width["current"].append(chi - clo)
                    if x < math.log(2):
                        thin["current"].append(abs(cm - x))
                        thin["cov_c"].append(clo <= x <= chi)
                if x < math.log(2):
                    thin["fused"].append(abs(m - x))
                    thin["cov_f"].append(lo <= x <= hi)
                o = inp.days.get(day)
                if o and o.tsm is not None:
                    if o.tsm >= fu.EXTERNAL_ZERO:
                        acc["tsm"].append(abs(math.log(o.tsm) - x))
                    else:
                        tsm_zero += 1
                if inp.share is not None:
                    own7 = sum((inp.days[dd].own or 0) for dd in range(day - 6, day + 1))
                    acc["own_share"].append(abs(math.log((own7 + 0.5) / 7 / inp.share.value) - x))
            if it["step_day"] is not None and it["step_day"] + 20 <= d_last:
                # lag: days until the estimate has moved 75% of the true step (log), from its level the day before
                sd_ = it["step_day"]
                target = truth[sd_] - truth[sd_ - 1]
                c_pre = cur_by.get(sd_ - 1)
                pre = {"fused": fpath[sd_ - 1][0],
                       "current": math.log(c_pre["units_per_day"]) if c_pre and c_pre["units_per_day"] > 0 else None}
                for model in ("fused", "current"):
                    if pre[model] is None:
                        continue
                    lag = 20
                    for k in range(0, 20):
                        day = sd_ + k
                        if model == "fused":
                            est = fpath[day][0]
                        else:
                            c = cur_by.get(day)
                            if not c or c["units_per_day"] <= 0:
                                continue
                            est = math.log(c["units_per_day"])
                        if (est - pre[model]) / target >= 0.75:
                            lag = k
                            break
                    lags[model].append(lag)
            # holdout weeks of own realised sales (anchored items)
            if inp.share is not None:
                for w in range(holdout_weeks):
                    cut = d_last - 7 * (holdout_weeks - w)
                    if cut - 13 < d0 + 14:
                        continue
                    real = sum(inp.days[d].own or 0 for d in range(cut + 1, cut + 8))
                    own_tr = sum(inp.days[d].own or 0 for d in range(cut - 13, cut + 1))
                    f_sum = sum(math.exp(fpath[d][0]) for d in range(cut - 13, cut + 1))
                    c_sum = sum((cur_by[d] or {}).get("units_per_day") or 0 for d in range(cut - 13, cut + 1))
                    c_cut = cur_by[cut]
                    if not c_cut or c_sum <= 0 or f_sum <= 0:
                        continue
                    sh_f, sh_c = own_tr / f_sum, own_tr / c_sum
                    m, v = fpath[cut]
                    pf, pc = sh_f * math.exp(m) * 7, sh_c * c_cut["units_per_day"] * 7
                    flo = poisson_q(sh_f * math.exp(m - fu.Z80 * math.sqrt(v)) * 7, 0.1)
                    fhi = poisson_q(sh_f * math.exp(m + fu.Z80 * math.sqrt(v)) * 7, 0.9)
                    switch_rows.append({"block": f"{h['name']}-{w}",
                                        "err_current": abs(math.log((pc + 0.5) / (real + 0.5))),
                                        "err_fused": abs(math.log((pf + 0.5) / (real + 0.5))),
                                        "covered_fused": flo <= real <= fhi})

    def mean(xs):
        return round(sum(xs) / len(xs), 4) if xs else None

    def med(xs):
        return sorted(xs)[len(xs) // 2] if xs else None

    return {"mae_log": {k: mean(v) for k, v in acc.items()}, "n": {k: len(v) for k, v in acc.items()},
            "coverage80": {k: mean([1.0 if c else 0.0 for c in v]) for k, v in cov.items()},
            "mean_log_width80": {k: mean(v) for k, v in width.items()},
            "thin_items": {"mae_fused": mean(thin["fused"]), "mae_current": mean(thin["current"]),
                           "coverage_fused": mean([1.0 if c else 0.0 for c in thin["cov_f"]]),
                           "coverage_current": mean([1.0 if c else 0.0 for c in thin["cov_c"]]),
                           "n": len(thin["fused"])},
            "step_lag_days_median": {k: med(v) for k, v in lags.items()}, "steps": len(lags["fused"]),
            "tsm_zero_days": tsm_zero, "biases": bias_rows, "switch_rule": fu.switch_rule(switch_rows)}


def _print(name: str, r: dict) -> None:
    print(f"\n== {name} ==")
    print("  MAE of log rate (n): " + ", ".join(f"{k} {v} ({r['n'][k]})" for k, v in r["mae_log"].items()))
    print(f"  80% coverage: fused {r['coverage80']['fused']}, current {r['coverage80']['current']}; "
          f"mean log width: fused {r['mean_log_width80']['fused']}, current {r['mean_log_width80']['current']}")
    t = r["thin_items"]
    print(f"  thin (true rate < 2/day, n={t['n']}): MAE fused {t['mae_fused']} current {t['mae_current']}; "
          f"coverage fused {t['coverage_fused']} current {t['coverage_current']}")
    print(f"  step changes ({r['steps']}): median days until the estimate moved 75% of the step: {r['step_lag_days_median']}")
    print(f"  TSM zero figures: {r['tsm_zero_days']} item-days (censored, never log 0)")
    for b in r["biases"]:
        print(f"  house {b['house']}: inference over-count true {b['true_inf']} learned {b['learned_inf']} "
              f"80% {b['inf80']} learned={b['inf_learned']}; TSM share true {b['true_tsm']} learned {b['learned_tsm']} "
              f"80% {b['tsm80']} learned={b['tsm_learned']} (anchored items {b['anchored_items']}, "
              f"pooled {b['pooled_items']})")
    s = r["switch_rule"]
    print(f"  switch rule: {s['verdict']} (n={s['n']}, blocks={s.get('blocks')}, MAE current {s.get('mae_current')} "
          f"fused {s.get('mae_fused')}, gain 95% CI {s.get('gain_ci95')}, fused coverage {s.get('coverage_fused')})"
          + ("" if not s["reasons"] else "; " + "; ".join(s["reasons"])))


def run_sim(items: int, seed: int) -> dict:
    out = {}
    scen = {
        "anchored (25% of items with own sales and an independent share; TSM on 70%)":
            dict(anchored=0.25, tsm=0.7, shared=0.2),
        "no anchors (TSM on 70%, no own sales, no shared floor)": dict(anchored=0.0, tsm=0.7, shared=0.0),
        "inference only (what the real copies hold)": dict(anchored=0.0, tsm=0.0, shared=0.0),
        "thin items (true rate 0.2-3 a day; anchored 25%)": dict(anchored=0.25, tsm=0.7, shared=0.2, thin=True),
    }
    for name, kw in scen.items():
        r = evaluate(simulate(n_items=items, seed=seed, **kw))
        _print(name, r)
        out[name] = r
    print("\nSWITCH RULE: the fused model may replace the current one only when, on held-out weeks of your own realised "
          "sales, its MAE is lower with a 95% block-bootstrap interval excluding 0 AND its 80% coverage is within "
          "0.7-0.9. The synthetic result above is not that evidence: it needs your own sale mail.")
    return out


def run_shadow(db: str, market: str, today: int | None, days: int, limit: int | None, area: str | None,
               out: str | None) -> dict:
    import sqlite3
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    if today is None:
        r = conn.execute("SELECT MAX(day) FROM demand2_daily WHERE market_id=?", (market,)).fetchone()
        today = int(r[0]) if r and r[0] is not None else 0
    rep = fu.shadow_run(conn, market, today, days, limit, area)
    conn.close()
    s = rep["summary"]
    print(json.dumps({k: v for k, v in s.items() if k != "house"}, indent=1))
    print("house biases:", json.dumps(s["house"], indent=1))
    print(f"{'item':>10} {'current (80%)':>26} {'fused (80%)':>26}  sensors / weights")
    for it in rep["items"][:40]:
        c, f = it["current"], it["fused"]
        cs = f"{c['units_per_day']:.1f} ({c['lo80']:.1f}-{c['hi80']:.1f}) {c['label']}" if c else "none"
        fs = f"{f['units_per_day']:.1f} ({f['lo80']:.1f}-{f['hi80']:.1f}) {f['label']}"
        print(f"{it['item_key']:>10} {cs:>26} {fs:>26}  {','.join(f['sensors'])} {f['weights']}")
    print("SWITCH RULE: not evaluable on this database (no own sale mail): the fused model stays a shadow.")
    if out:
        Path(out).write_text(json.dumps(rep, indent=1, default=str), encoding="utf-8")
    return rep


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--items", type=int, default=120)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--shadow", metavar="DB")
    ap.add_argument("--market")
    ap.add_argument("--today", type=int)
    ap.add_argument("--days", type=int, default=14)
    ap.add_argument("--limit", type=int)
    ap.add_argument("--area", help="Umbral house area for TSM figures, e.g. us:house:113")
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    if a.shadow:
        if not a.market:
            ap.error("--shadow needs --market")
        run_shadow(a.shadow, a.market, a.today, a.days, a.limit, a.area, a.out)
    else:
        run_sim(a.items, a.seed)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

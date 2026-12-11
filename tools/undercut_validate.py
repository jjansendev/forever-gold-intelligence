"""Validate the undercut model (market/selling.undercut_rate, EC-04) against your realised postings and print the
comparison with intervals and the decision (core/goldintel/market/undercut_validation.py; docs/UNDERCUT_VALIDATION.md).
It never switches the model on. Read-only, but SQLiteRepository may migrate the file: run it on a copy.

Usage: python3 tools/undercut_validate.py <db> [--market M] [--now MS] [--json]
       python3 tools/undercut_validate.py --synthetic [--json]   (the code path on SYNTHETIC postings only)
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))


def synthetic_postings(n_weeks: int = 6, per_week: int = 20, seed: int = 7, truth: str = "undercut") -> list[dict]:
    """SYNTHETIC postings for exercising compare(): the actual days follow the undercut model (truth "undercut")
    or the fixed queue (truth "fixed"), with noise. Invented numbers, never market data."""
    import random
    from goldintel.market.undercut_validation import DAY_MS, WEEK_DAYS, predict
    rng = random.Random(seed)
    out = []
    for w in range(n_weeks):
        for i in range(per_week):
            v, share, cheaper, q = rng.uniform(4, 20), 0.25, rng.randint(0, 30), rng.randint(1, 5)
            u = {"known": True, "per_day": v * rng.uniform(0.1, 0.6)}
            posted = (3000 + w) * WEEK_DAYS * DAY_MS + i * 3_600_000
            p = {"source": "synthetic", "market_id": "synthetic", "item_id": 1, "quantity": q, "unit": 100,
                 "posted_at": posted, "auction_ref": f"s{w}-{i}"}
            pr = predict(p, v, share, cheaper, u, 3.0)
            base = pr["days_undercut"] if truth == "undercut" else pr["days_fixed"]
            days = base * rng.uniform(0.7, 1.3)
            pe = pr["p_expire_undercut"] if truth == "undercut" else pr["p_expire_fixed"]
            expired = rng.random() < pe
            out.append({**p, **pr, "outcome": "expired" if expired else "sold",
                        "outcome_at": posted + int(days * DAY_MS), "outcome_source": "addon",
                        "actual_days": None if expired else days, "week": posted // (WEEK_DAYS * DAY_MS)})
    return out


def _print(r: dict) -> None:
    c = r["counts"]
    print(f"status: {r['status']}  (model switched on: {r['model_switched_on']})")
    print(f"verdict: {r['verdict']}")
    print(f"postings: realised {c.get('realised')}, cancelled {c.get('cancelled', 0)}, comparable "
          f"{c.get('comparable')}, not comparable {c.get('not_comparable', 0)}")
    for why, n in sorted((c.get("why_not") or {}).items(), key=lambda x: -x[1]):
        print(f"  not comparable: {n} x {why}")
    d, e = r.get("days_to_sell"), r.get("expiry")
    if d:
        print(f"days to sell (sold, n={d['n_sold']}): actual mean {d['actual_mean']}; predicted mean fixed "
              f"{d['predicted_mean_fixed']} / undercut {d['predicted_mean_undercut']}")
        print(f"  MAE fixed {d['mae_fixed']} vs undercut {d['mae_undercut']} days; improvement "
              f"{d['improvement_mean']} (90% week-block interval {d['improvement_interval']})")
    if e:
        print(f"expiry (n={e['n']}): actual {e['actual_rate']} (90% Wilson {e['actual_interval']}); predicted fixed "
              f"{e['predicted_rate_fixed']} / undercut {e['predicted_rate_undercut']}; Brier improvement "
              f"{e['brier_improvement_mean']} (90% {e['brier_improvement_interval']})")
    for w in r.get("per_week") or []:
        print(f"  week from day {w['week_start_day']}: sold {w['sold']}, days improvement {w['days_improvement']}, "
              f"Brier improvement {w['brier_improvement']}")
    print(f"rule: {r['decision_rule']}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("db", nargs="?")
    ap.add_argument("--market")
    ap.add_argument("--now", type=int)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--synthetic", choices=("undercut", "fixed"), nargs="?", const="undercut")
    a = ap.parse_args(argv)
    from goldintel.market import undercut_validation as uv
    if a.synthetic:
        ps = synthetic_postings(truth=a.synthetic)
        r = uv.compare(ps, {"realised": len(ps), "comparable": len(ps), "cancelled": 0, "not_comparable": 0})
        r["data"] = f"SYNTHETIC (truth: {a.synthetic} model)"
    else:
        if not a.db:
            ap.error("a database path (or --synthetic) is needed")
        os.environ.setdefault("GOLDINTEL_NO_KEYCHAIN", "1")
        from goldintel.db.repository import SQLiteRepository
        r = uv.validate(SQLiteRepository(a.db), a.now or int(time.time() * 1000), a.market)
    if a.json:
        print(json.dumps(r, indent=1, default=str))
    else:
        if r.get("data"):
            print(f"data: {r['data']}")
        _print(r)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

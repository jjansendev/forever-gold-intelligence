"""market/demand.gamma_quantile accuracy sweep (vs the CDF it inverts and the kept bisection)."""
import sys
sys.path.insert(0, "/home/claude/bughunt/src/core")
from goldintel.market import demand as DM
for a in (0.001, 0.003, 0.01, 0.03, 0.1, 0.5, 1, 2, 2.9):
    for p in (0.1, 0.5, 0.9):
        x = DM.gamma_quantile(a, p); xb = DM._gamma_quantile_bisect(a, p)
        print(f"a {a:<6} p {p}: newton {x:.6g} P={DM._gamma_p(a, x):.4f} | bisect {xb:.6g} P={DM._gamma_p(a, xb):.4f}")
# what a real row reaches: a = max(a*f, 1e-3) in _posterior; _gamma_q clamps a >= 1e-3
rows = [{"day": 100, "pairs": 1, "rough_pairs": 0, "partial": 0, "early": 0, "events": 0, "sales_est": 0.0,
         "span_ms": 3_600_000, "sales_hi": 0, "sales_lo": 0, "max_gap_ms": 3_600_000, "cancels": 0, "sold_value": 0}]
for today in (100, 120, 140):
    d = DM.from_rows(rows, today)
    print("no sales seen, last row", today - 100, "days ago ->", {k: d[k] for k in ("units_per_day", "lo80", "hi80", "label")})

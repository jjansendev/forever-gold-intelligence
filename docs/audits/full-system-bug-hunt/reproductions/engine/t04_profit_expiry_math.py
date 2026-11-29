"""Independent reference implementations vs the app:
 crafting/profit.calculate, break-even; market/expiry (Poisson sold fraction, expected expiries,
 max_units_within); market/demand gamma quantile; flipping/capital Kelly."""
import math
import random
import sys

sys.path.insert(0, "/home/claude/bughunt/src/core")
from goldintel.crafting import profit as P  # noqa: E402
from goldintel.crafting.valuation import PricePoint  # noqa: E402
from goldintel.fees import FeeModel  # noqa: E402
from goldintel.market import expiry as X  # noqa: E402
from goldintel.market import demand as DM  # noqa: E402
from goldintel.flipping import capital as C  # noqa: E402


class Prices:
    def __init__(self, d):
        self.d = d

    def price(self, iid, variant=None):
        v = self.d.get(iid)
        return None if v is None else PricePoint(v, "current_market", "addon", 1, 0.8)


print("== profit.calculate vs reference")
rc = P.Recipe(1, "r", "p", (P.Reagent(10, 3), P.Reagent(11, 1)), (P.Output(20, 1, 3), P.Output(21, 1, 1)))
res = P.calculate(rc, reagent_prices=Prices({10: 1234, 11: 999}), output_prices=Prices({20: 2500, 21: 101}),
                  fee_model=FeeModel(), house_type="neutral", crafts=7, vendor_sell={21: 30})
mat = (3 * 1234 + 999) * 7
q20 = 2 * 7
g20 = round(2500 * q20)
n20 = g20 - math.ceil(g20 * 0.15)
g21 = round(101 * 7)
n21 = g21 - math.ceil(g21 * 0.15)
v21 = 30 * 7
n21b = max(n21, v21) if v21 < n21 else v21
ref_profit = n20 + n21b - mat
print("app material", res.material_cost, "ref", mat)
print("app profit", res.profit, "ref", ref_profit, "margin", res.margin, "roi", res.roi, "ref roi", ref_profit / mat)
be = res.break_even_unit_price
print("app break-even unit price for output 20:", be, " check: profit at be ->",
      (round(be * q20) - math.ceil(round(be * q20) * 0.15)) + n21b - mat,
      " at be-1 ->", (round((be - 1) * q20) - math.ceil(round((be - 1) * q20) * 0.15)) + n21b - mat)
print("assumptions:", res.assumptions)

print("\n== expected_sold_fraction vs direct E[min(q,X)]/q")
worst = 0
for lam in (0.01, 0.3, 1, 2.5, 7, 20, 60, 300):
    for q in (1, 2, 5, 20, 100):
        ref = sum(min(q, k) * math.exp(k * math.log(lam) - lam - math.lgamma(k + 1)) for k in range(0, int(lam * 5 + 50 + q * 2))) / q
        worst = max(worst, abs(ref - X.expected_sold_fraction(lam, q)))
print("max abs error", worst)

print("\n== expected_expiries vs simulation of 'stop after R expiries in a row'")
random.seed(1)
for p, R in ((0.3, 3), (0.05, 3), (0.8, 1), (0.5, 100)):
    sims = 200000
    tot = 0
    for _ in range(sims):
        e = 0
        while e < R and random.random() >= p:
            e += 1
        tot += e
    print(f"p {p} R {R}: app {X.expected_expiries(p, R):.4f} sim {tot / sims:.4f}")

print("\n== max_units_within vs brute force")
bad = 0
for _ in range(5000):
    H, v, s = random.uniform(0.5, 30), random.uniform(0.1, 50), random.uniform(0.02, 0.99)
    A, pool = random.randint(0, 200), random.randint(1, 300)
    bf = max([n for n in range(0, pool + 1) if X.days_to_sell(n, A + pool - n, v, s) <= H + 1e-9], default=0)
    if bf != X.max_units_within(H, v, s, A, pool):
        bad += 1
print("mismatches", bad)

print("\n== expected_value: units vs sold share")
print(X.expected_value(10000, 10, 0.6, 50))

print("\n== gamma_quantile vs bisection and vs Gamma CDF definition")
worst = 0
for a in (0.001, 0.01, 0.1, 0.5, 1, 2.9, 3, 10, 100):
    for p in (0.1, 0.5, 0.9):
        x = DM.gamma_quantile(a, p)
        worst = max(worst, abs(DM._gamma_p(a, x) - p) if x > 0 else 0)
print("max |P(a, q(p)) - p| =", worst)
# _gamma_q switches to Wilson-Hilferty at a >= 3: error there
for a in (3, 3.5, 5, 10):
    for z in (-1.2816, 1.2816):
        p = 0.5 * (1 + math.erf(z / math.sqrt(2)))
        wh, ex = DM._gamma_q(a, z), DM.gamma_quantile(a, p)
        print(f"a {a} z {z:+}: WH {wh:.4f} exact {ex:.4f} rel err {(wh - ex) / ex:+.3%}")

print("\n== Kelly vs numeric argmax of E[log wealth]")
for p, b, a in ((0.5, 0.4, 0.35), (0.6, 0.2, 0.35), (0.3, 1.0, 0.5)):
    best = max((p * math.log(1 + f * b) + (1 - p) * math.log(1 - f * a), f) for f in [i / 10000 for i in range(0, 9999)]
               if 1 - f * a > 0)[1]
    print(f"p {p} b {b} a {a}: app {C.kelly(p, b, a):.4f} numeric {best:.4f}")
print("wilson_lower(14, 20) =", round(C.wilson_lower(14, 20), 4))

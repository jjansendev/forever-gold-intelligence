"""Reference checks: market/stats.py and fees.py (pure functions). Run with
PYTHONDONTWRITEBYTECODE=1 python3 -I t01_stats_fees.py"""
import math
import random
import sys

sys.path.insert(0, "/home/claude/bughunt/src/core")
from goldintel.market import stats as S  # noqa: E402
from goldintel import fees as F  # noqa: E402
from goldintel.money import ceil_copper  # noqa: E402

print("== weighted_median: even counts")
print("values [10,20] weights [1,1] ->", S.weighted_median([10, 20], [1, 1]), "(conventional median 15; app returns lower)")
print("values [100,300] weights [5,5] ->", S.weighted_median([100, 300], [5, 5]))

print("\n== ENG-016 (audit2) still open? 2 listings: 1c x1 + 100000c x20")
st = S.snapshot_stats([S.Listing(1, 1), S.Listing(100000, 20)])
print("market_value", st.market_value, "min_unit", st.min_unit, "outliers_low", st.outliers_low, "thin", st.thin)
st = S.snapshot_stats([S.Listing(1, 1), S.Listing(100000, 20), S.Listing(100100, 20)])
print("3 listings same case: market_value", st.market_value, "min_unit", st.min_unit, "outliers_low", st.outliers_low)

print("\n== min_unit includes excluded low outliers")
ls = [S.Listing(1, 1)] + [S.Listing(10000 + i, 5) for i in range(10)]
st = S.snapshot_stats(ls)
print("market_value", st.market_value, "min_unit", st.min_unit, "outliers_low", st.outliers_low, "p10", st.p10_unit)


# reference market value: cheapest 15% of kept units, quantity weighted
def ref_mv(listings, frac=0.15):
    pri = [l for l in listings if l.unit > 0 and l.quantity > 0]
    if len(pri) >= 3:
        logs = [math.log(l.unit) for l in pri]
        w = [l.quantity for l in pri]
        # weighted lower median
        def wmed(v, w):
            p = sorted(zip(v, w)); t = sum(w) / 2; a = 0
            for x, ww in p:
                a += ww
                if a >= t - 1e-12:
                    return x
        med = wmed(logs, w)
        mad = wmed([abs(x - med) for x in logs], w)
        if mad < 1e-12:
            kept = [l for l, x in zip(pri, logs) if abs(x - med) <= math.log(10)]
        else:
            mad = max(mad, 0.05)
            kept = [l for l, x in zip(pri, logs) if abs(0.6745 * (x - med) / mad) <= 3.5]
        kept = kept or pri
    else:
        kept = pri
    kept = sorted(kept, key=lambda l: l.unit)
    units = sum(l.quantity for l in kept)
    take = max(1, math.ceil(units * frac))
    acc = val = 0
    for l in kept:
        t = min(l.quantity, take - acc)
        acc += t; val += t * l.unit
        if acc >= take:
            break
    return round(val / acc)


random.seed(7)
bad = 0
for _ in range(3000):
    n = random.randint(1, 12)
    base = random.randint(10, 100000)
    ls = [S.Listing(max(1, int(base * math.exp(random.gauss(0, 0.6)))), random.choice([1, 1, 5, 20, 200])) for _ in range(n)]
    if S.snapshot_stats(ls).market_value != ref_mv(ls):
        bad += 1
print("\n== snapshot_stats market_value vs reference (3000 random snapshots): mismatches =", bad)

print("\n== AH cut: app net (gross - ceil(gross*r)) vs addon net floor(gross*(1-r)) for 1..2,000,000c")
for rate in (0.05, 0.15):
    mism = []
    for v in range(1, 2_000_001):
        app = v - ceil_copper(v * rate)
        lua = math.floor(v * (1 - rate))
        if app != lua:
            mism.append((v, app, lua))
    print(f"rate {rate}: mismatches {len(mism)}", mism[:5])

print("\n== exact-cut check: app cut vs exact ceil with rational arithmetic")
from fractions import Fraction  # noqa: E402
for rate, fr in ((0.05, Fraction(1, 20)), (0.15, Fraction(3, 20))):
    mism = 0
    for v in range(1, 300_001):
        exact = -((-v * fr.numerator) // fr.denominator)   # exact ceil
        if F.ah_cut(v, "neutral" if rate == 0.15 else "faction", F.FeeModel())[0] != exact:
            mism += 1
    print(f"rate {rate}: app ah_cut vs exact ceil mismatches over 1..300000: {mism}")

print("\n== unknown house type -> highest cut (conservative)")
print("cut_rate(None)", F.cut_rate(None), "cut_rate('xyz')", F.cut_rate("xyz"), "cut_rate('horde')", F.cut_rate("horde"))
print("addon CUT table matches app:", F.for_addon())

print("\n== quote(): sell_probability None -> deposit loss 0 even with known deposit")
q = F.quote(10000, house_type="neutral", model=F.FeeModel(), observed_deposit=600)
print("cut", q.cut, "deposit", q.deposit, "expected_deposit_loss", q.expected_deposit_loss, "net_if_sold", q.net_if_sold)

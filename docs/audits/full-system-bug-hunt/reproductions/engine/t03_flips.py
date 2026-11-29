"""flipping/engine.py evaluate_flip end-to-end on crafted inputs (fake repo for the live listings).
(a) 60-day history count vs 30-day median: a one-day spike becomes the resale anchor.
(b) provisional (short-history) items pass the confidence gate on the UNscaled confidence.
(c) signal_for / ranking treat volatility 0.0 as unknown."""
import sys

sys.path.insert(0, "/home/claude/bughunt/src/core")
from goldintel.market.analysis import ItemAnalysis, Flag  # noqa: E402
from goldintel.flipping import engine as E  # noqa: E402
from goldintel.fees import FeeModel  # noqa: E402


class FakeRepo:
    def __init__(self, listings):
        self.l = listings

    def observations(self, m, k, a, b):
        return [{"unit_buyout": u, "quantity": q, "listing_count": 1, "source": "addon", "observed_at": a,
                 "confidence": 1, "batch_id": 1} for u, q in self.l]


def mk(**kw):
    base = dict(market_id="m", item_key="1", name="x", live=True, observed_at=1, source="addon", market_value=120,
                current_min=110, current_median=120, listings=10, units=200, hist_avg_30d=900, hist_median_30d=900,
                days_of_history=11, trends={"7d": None, "14d": None, "30d": None, "60d": None}, volatility_30d=None,
                deviation_from_avg=None, supply_units_typical=200,
                demand={"units_per_day": 40, "sizing_per_day": 30, "lo80": 30, "hi80": 60, "label": "rough",
                        "method": "lifecycle_v2"}, confidence=0.5)
    base.update(kw)
    a = ItemAnalysis(**{k: base[k] for k in ItemAnalysis.__dataclass_fields__ if k in base})
    return a


repo = FakeRepo([(110, 50), (115, 50), (120, 100)])
print("== (a) history: 10 days at ~100c 31-60 days ago + 1 day at 900c inside 30 days -> summary says "
      "days_of_history=11, median_30d=900, volatility None (1 point)")
a = mk()
for s in ("balanced", "aggressive", "rare"):
    o, why = E.evaluate_flip(repo, a, E.STRATEGIES[s], house_type="faction", fee_model=FeeModel())
    if o:
        print(f"{s}: BUY {o.units_available} @<= {o.buy_below}c cost {o.acquisition_cost} resale {o.expected_resale_unit}"
              f" profit {o.expected_net_profit} ROI {o.roi:.0%} conf {o.confidence}")
    else:
        print(s, "rejected:", why)

print("\n== (b) provisional: 3 days of history, short-history mode on, analysis confidence 0.45")
a = mk(days_of_history=3, hist_median_30d=150, volatility_30d=0.05, confidence=0.45)
o, why = E.evaluate_flip(repo, a, E.STRATEGIES["balanced"], house_type="faction", fee_model=FeeModel(), short_history=True)
print("balanced min_confidence", E.STRATEGIES["balanced"].min_confidence, "->",
      ("ACCEPTED with row confidence %s (scaled 0.45*3/7); the gate used 0.45" % o.confidence) if o else why)
a = mk(days_of_history=3, hist_median_30d=150, volatility_30d=0.05, confidence=0.62)
o, why = E.evaluate_flip(repo, a, E.STRATEGIES["conservative"], house_type="faction", fee_model=FeeModel(), short_history=True)
print("conservative min_confidence", E.STRATEGIES["conservative"].min_confidence, "->",
      ("ACCEPTED with row confidence %s (0.62*3/14)" % o.confidence) if o else why)

print("\n== (c) volatility exactly 0.0")
a = mk(days_of_history=20, hist_median_30d=200, market_value=150, volatility_30d=0.0, trends={"30d": 0.0})
print("signal_for vol=0.0  ->", E.signal_for(a).signal)
a.volatility_30d = 0.01
print("signal_for vol=0.01 ->", E.signal_for(a).signal)
from goldintel.crafting import ranking  # noqa: E402
# the preset score term: vol = 1 - min(r.volatility or 0.5, 1)
for v in (0.0, 0.01, None):
    print(f"ranking low-volatility term for volatility={v}: {1 - min(v or 0.5, 1)}")

print("\n== allocate(): partial buys priced at the lot's average unit cost")
opp = E.FlipOpportunity("m", "1", "x", "balanced", 200, 100, 100 * 100 + 0, 300, 0, 10000, 0.3, 1.0, 1, "high", "low",
                        0.8, 1, [], [])
# the lot: 50 units at 50c and 50 at 150c -> acquisition 10000, avg 100
opp.acquisition_cost = 50 * 50 + 50 * 150
allocs, summ = E.allocate([opp], E.CapitalRules(bankroll=10000, max_per_item_pct=0.25))
a0 = allocs[0]
print(f"budget 2500: allocated {a0.units} units for {a0.cost}c (actual cheapest-first cost of {a0.units} units = "
      f"{min(a0.units, 50) * 50 + max(0, a0.units - 50) * 150}c, so {50} units would fit), profit {a0.expected_profit}")

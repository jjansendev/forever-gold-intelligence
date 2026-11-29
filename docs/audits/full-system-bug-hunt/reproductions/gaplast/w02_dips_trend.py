"""LAST: dips() on 5-6 days of history: EWMA seeded with the oldest day + 3% noise floor (MAD of a
steady trend is 0) report a steady decline as a 'dip' with a rebound margin; the 30-day decline filter
needs 7+ days, so nothing marks it as declining and the answer is not labelled rough."""
import sys
sys.path.insert(0, "/home/claude/bughunt/src/core")
from goldintel.db.repository import SQLiteRepository
from goldintel.market.history import HistoryService, epoch_day
from goldintel.markets import canonical_market as cm
from goldintel.market.watch import dips, _ewma
import math

NOW = 1_795_000_000_000; TODAY = epoch_day(NOW); HERE = cm("us", "pvp", "horde")
def day(repo, key, d, value, units=20):
    repo.save_price_daily({"market_id": HERE.market_id, "item_key": str(key), "day": d, "min_unit": value,
                           "p10_unit": value, "median_unit": value, "mean_unit": value, "max_unit": value,
                           "market_value": value, "units_listed": units, "listings": 6, "snapshots": 20,
                           "outliers_removed": 0, "sources": "blizzard_api", "confidence": 0.8, "computed_at": NOW})
for ndays, rate in ((5, 0.04), (6, 0.03), (20, 0.03)):
    repo = SQLiteRepository(); repo.upsert_market(HERE)
    K = 9_500_000 + ndays
    # a steady decline of `rate` per day, no noise, no dump: price(t) = 1000 * (1-rate)^t
    for i in range(ndays + 1):
        day(repo, K, TODAY - ndays + i, round(1000 * (1 - rate) ** i))
    repo.commit()
    out = dips(repo, HistoryService(repo), HERE.market_id, NOW, cut=0.05)
    rows = out["items"] + out["declining"]
    vals = [round(1000 * (1 - rate) ** i) for i in range(ndays + 1)]
    print(f"{ndays} base days, -{rate:.0%}/day {vals}: rough={out['rough']}")
    for r in rows:
        print("   ", {k: r[k] for k in ("price_now", "average", "below_average", "z", "noise",
                                       "rebound_margin_after_cut", "trend_30d", "structural_decline")},
              "-> listed as", "DIP" if r in out["items"] else "declining")
    if not rows:
        print("    not listed")
    print("    yesterday's price", vals[-2], "EWMA 'average'", round(math.exp(_ewma([math.log(v) for v in vals[:-1]]))))

"""LAST: as w02, with day-to-day noise: how often a steady decline (no dump, no rebound coming) is listed
as a dip, 5 and 6 base days, 200 random series each."""
import sys, random, math
sys.path.insert(0, "/home/claude/bughunt/src/core")
from goldintel.db.repository import SQLiteRepository
from goldintel.market.history import HistoryService, epoch_day
from goldintel.markets import canonical_market as cm
from goldintel.market.watch import dips
NOW = 1_795_000_000_000; TODAY = epoch_day(NOW); HERE = cm("us", "pvp", "horde")
def day(repo, key, d, value):
    repo.save_price_daily({"market_id": HERE.market_id, "item_key": str(key), "day": d, "min_unit": value,
                           "p10_unit": value, "median_unit": value, "mean_unit": value, "max_unit": value,
                           "market_value": value, "units_listed": 20, "listings": 6, "snapshots": 20,
                           "outliers_removed": 0, "sources": "blizzard_api", "confidence": 0.8, "computed_at": NOW})
rnd = random.Random(5)
for ndays in (5, 6, 7, 10):
    for rate, noise in ((0.03, 0.02), (0.02, 0.01), (0.0, 0.02)):
        repo = SQLiteRepository(); repo.upsert_market(HERE)
        for s in range(200):
            K = 9_600_000 + s
            for i in range(ndays + 1):
                day(repo, K, TODAY - ndays + i, max(1, round(1000 * math.exp(-rate * i + rnd.gauss(0, noise)))))
        repo.commit()
        out = dips(repo, HistoryService(repo), HERE.market_id, NOW, cut=0.05, limit=1000)
        print(f"{ndays} base days, trend {-rate:+.0%}/day, noise {noise:.0%}: listed as DIP {len(out['items'])}/200, "
              f"as declining {len(out['declining'])}/200")

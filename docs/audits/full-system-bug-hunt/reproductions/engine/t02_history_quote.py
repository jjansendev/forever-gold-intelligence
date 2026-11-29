"""HistoryService.summary / TrustModel median guard: days_of_history counts 60 days while the median
uses 30. Fake repo (no DB)."""
import sys

sys.path.insert(0, "/home/claude/bughunt/src/core")
from goldintel.market.history import HistoryService, DAY_MS  # noqa: E402
from goldintel.market import quote as Q  # noqa: E402


class FakeRepo:
    def __init__(self, rows):
        self.rows = rows

    def price_daily(self, m, k, d0, d1):
        return [r for r in self.rows if d0 <= r["day"] <= d1]

    def query(self, sql, args=()):
        return []          # no auctionhouse.fyi rows


today = 20000
# 5 days of history 40-50 days ago at 100c, then ONE day 2 days ago at 900c (a spike)
rows = [{"day": today - 50 + i, "market_value": 100, "units_listed": 50} for i in range(5)]
rows.append({"day": today - 2, "market_value": 900, "units_listed": 1})
h = HistoryService(FakeRepo(rows))
s = h.summary("m", "1", today)
print("days_of_history", s["days_of_history"], "median_30d", s["median_30d"], "avg_30d", s["avg_30d"])


class A:  # minimal ItemAnalysis stand-in for TrustModel._median
    hist_median_30d = s["median_30d"]
    days_of_history = s["days_of_history"]


tm = Q.TrustModel(None, None, "m", today * DAY_MS)
print("TrustModel._median(min_days=3) ->", tm._median(A, 3),
      "  (expected None: only 1 day inside the 30-day window)")
print("label would read:", f"{A.days_of_history}-day median", "but it is a 1-day 'median'")

# even number of days: statistics.median averages then round() (banker's rounding)
rows2 = [{"day": today - 1, "market_value": 101, "units_listed": 5}, {"day": today, "market_value": 102, "units_listed": 5}]
print("median of [101,102] ->", HistoryService(FakeRepo(rows2)).summary("m", "1", today)["median_30d"], "(101.5 -> banker's round)")
rows3 = [{"day": today - 1, "market_value": 102, "units_listed": 5}, {"day": today, "market_value": 103, "units_listed": 5}]
print("median of [102,103] ->", HistoryService(FakeRepo(rows3)).summary("m", "1", today)["median_30d"], "(102.5 -> 102)")

print("\n== score(): monotone in age? (live basis)")
prev = 2
for age_h in (0, 1, 3, 6, 7, 12, 24, 48, 200):
    c, _ = Q.score(source="addon", snapshots_24h=4, thin=False, age_ms=age_h * 3_600_000, window_ms=6 * 3_600_000,
                   days=14, demand_label="good", volatility=0.05)
    assert c <= prev + 1e-9
    prev = c
    print(f"age {age_h:>3} h -> conf {c}")

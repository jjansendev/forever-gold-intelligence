"""LAST: shortage watch sums units across the latest batch of EVERY scope (addon 'all' + Blizzard
'commodities'), double counting supply; and a stale scope (>12 h) makes all its items 'out of stock'."""
import json, sys
sys.path.insert(0, "/home/claude/bughunt/src/core")
from goldintel.db.repository import SQLiteRepository
from goldintel.ingest.service import IngestService
from goldintel.market.demand import add_rows
from goldintel.market.history import HistoryService, epoch_day
from goldintel.market.lifecycle import FIELDS
from goldintel.markets import canonical_market as cm
from goldintel.market.watch import shortage, _latest_batches

NOW = 1_795_000_000_000; H = 3_600_000; TODAY = epoch_day(NOW)
HERE = cm("us", "pvp", "horde"); ITEM = 9_400_001; OTHER = 9_400_002

def demand(repo, key, day, sold):
    row = dict.fromkeys(FIELDS, 0)
    row.update(sales_est=float(sold), sales_lo=0, sales_hi=sold, partial=0, early=sold, events=max(1, sold),
               span_ms=24 * H, pairs=24, rough_pairs=0, max_gap_ms=H, sold_value=sold * 100)
    add_rows(repo, HERE.market_id, day, "own", {str(key): [row[f] for f in FIELDS]}, replace=True)

def snap(ing, source, t, auctions, scope):
    ing.import_bytes(source, json.dumps({"auctions": [
        {"id": i, "item": {"id": item}, "quantity": q, "unit_price": u, "time_left": "VERY_LONG"}
        for i, item, q, u in auctions]}).encode(), market_id=HERE.market_id, observed_at=t, scope=scope,
        parser="blizzard_api")

def base(repo, ing):
    for j in range(4):   # baseline: 50 units in 4 hourly Blizzard snapshots
        snap(ing, "blizzard_api", NOW - (6 - j) * H, [(100 * j + 1, ITEM, 50, 100)], "commodities")
    for d in range(3):
        demand(repo, ITEM, TODAY - d, 30)

# A: item drops to 15 units (30% of usual: a shortage). Blizzard snapshot at NOW-1h, the user's full
# addon scan (scope 'all') of the same house at NOW-30min shows the same 15 units.
repo = SQLiteRepository(); repo.upsert_market(HERE); ing = IngestService(repo, clock=lambda: NOW)
base(repo, ing)
snap(ing, "blizzard_api", NOW - H, [(901, ITEM, 15, 100)], "commodities")
s_only = shortage(repo, HistoryService(repo), HERE.market_id, NOW)
print("A1 Blizzard only   : latest scopes", [b["scope"] for b in _latest_batches(repo, HERE.market_id, NOW)],
      "flagged", [(x["item_key"], x["listed_now"], x["typical_listed"]) for x in s_only["items"]])
snap(ing, "addon", NOW - H // 2, [(991, ITEM, 15, 100)], "all")
s_both = shortage(repo, HistoryService(repo), HERE.market_id, NOW)
print("A2 + addon full scan: latest scopes", [b["scope"] for b in _latest_batches(repo, HERE.market_id, NOW)],
      "flagged", [(x["item_key"], x["listed_now"], x["typical_listed"]) for x in s_both["items"]],
      "candidates", s_both.get("candidates"))

# B: 'items' scope fresh, 'commodities' scope 13 h old: every commodity counts 0 listed now
repo = SQLiteRepository(); repo.upsert_market(HERE); ing = IngestService(repo, clock=lambda: NOW)
for j in range(4):
    snap(ing, "blizzard_api", NOW - (17 - j) * H, [(100 * j + 1, ITEM, 50, 100)], "commodities")
    snap(ing, "blizzard_api", NOW - (17 - j) * H, [(100 * j + 2, OTHER, 50, 100)], "items")
for j in range(4):    # items scope keeps coming; commodities fetch stopped 13 h ago
    snap(ing, "blizzard_api", NOW - (4 - j) * H, [(500 + j, OTHER, 50, 100)], "items")
for d in range(3):
    demand(repo, ITEM, TODAY - d, 30)
s = shortage(repo, HistoryService(repo), HERE.market_id, NOW)
print("B  stale commodities: latest scopes", [b["scope"] for b in _latest_batches(repo, HERE.market_id, NOW)],
      "flagged", [(x["item_key"], x["listed_now"], x["typical_listed"], x["out_of_stock"]) for x in s["items"]])

# B2: same, but with 3+ days of daily history (daily mode, the normal case after day 3)
def day(repo, key, d, value, units):
    repo.save_price_daily({"market_id": HERE.market_id, "item_key": str(key), "day": d, "min_unit": value,
                           "p10_unit": value, "median_unit": value, "mean_unit": value, "max_unit": value,
                           "market_value": value, "units_listed": units, "listings": 6, "snapshots": 20,
                           "outliers_removed": 0, "sources": "blizzard_api", "confidence": 0.8, "computed_at": NOW})
for d in range(1, 6):
    day(repo, ITEM, TODAY - d, 100, 50); day(repo, OTHER, TODAY - d, 100, 50)
repo.commit()
s = shortage(repo, HistoryService(repo), HERE.market_id, NOW)
print("B2 stale commodities, daily mode:", s["mode"], "latest scopes",
      [b["scope"] for b in _latest_batches(repo, HERE.market_id, NOW)],
      "flagged", [(x["item_key"], x["listed_now"], x["typical_listed"], x["out_of_stock"]) for x in s["items"]])
print("   (ITEM really has 50 units listed in its newest commodities snapshot, 13 h old)")

"""On the DB COPY (read-only): re-derive price_daily.market_value / min / units_listed from raw rows with an
independent implementation (per-snapshot floor-weighted mean -> median over snapshots) and compare."""
import random, sqlite3, sys, statistics
from collections import defaultdict
sys.path.insert(0, "/home/claude/bughunt/src/core")
from goldintel.market.stats import Listing, snapshot_stats
DAY = 86_400_000
db = sqlite3.connect("file:/home/claude/bughunt/work/engine/dv2copy.db?mode=ro", uri=True); db.row_factory = sqlite3.Row
rows = db.execute("SELECT market_id, item_key, day, market_value, min_unit, units_listed, snapshots FROM price_daily "
                  "WHERE market_id='forever.us.house-113' AND day=20783").fetchall()
random.seed(3); sample = random.sample(rows, 400)
mism = []; snapdiff = 0
for r in sample:
    obs = db.execute("SELECT observed_at, source, unit_buyout, quantity, listing_count FROM auction_observation WHERE market_id=? "
                     "AND item_key=? AND observed_at>=? AND observed_at<? AND unit_buyout IS NOT NULL",
                     (r["market_id"], r["item_key"], r["day"] * DAY, (r["day"] + 1) * DAY)).fetchall()
    snaps = defaultdict(list)
    for o in obs: snaps[(o["observed_at"], o["source"])].append(Listing(o["unit_buyout"], o["quantity"], o["listing_count"]))
    st = [snapshot_stats(v) for v in snaps.values()]; st = [s for s in st if s.market_value is not None]
    if not st: continue
    mv = round(statistics.median(s.market_value for s in st)); mn = min(s.min_unit for s in st)
    ul = round(sum(s.units for s in st) / len(st))
    if len(st) != r["snapshots"]: snapdiff += 1
    if (mv, mn, ul) != (r["market_value"], r["min_unit"], r["units_listed"]):
        mism.append((r["item_key"], (r["market_value"], r["min_unit"], r["units_listed"], r["snapshots"]), (mv, mn, ul, len(st))))
print(f"sampled {len(sample)} price_daily rows (house-113, day 20783): mismatches {len(mism)}, snapshot-count differences {snapdiff}")
for m in mism[:8]: print("  ", m)

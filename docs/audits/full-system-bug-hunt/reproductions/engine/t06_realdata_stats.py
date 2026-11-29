"""On the DB COPY: prevalence of (1) two-listing snapshots where one listing is >=10x below the other
(audit2 ENG-016, no outlier screening under 3 listings), (2) snapshots whose raw minimum (current_min,
the cross-AH sell candidate) is an excluded low outlier, (3) rollup_day re-computation vs stored price_daily."""
import sqlite3
import sys
from collections import defaultdict

sys.path.insert(0, "/home/claude/bughunt/src/core")
from goldintel.market.stats import Listing, snapshot_stats  # noqa: E402

db = sqlite3.connect("file:/home/claude/bughunt/work/engine/dv2copy.db?mode=ro", uri=True)
db.row_factory = sqlite3.Row
latest = db.execute("""SELECT market_id, MAX(observed_at) t FROM ingest_batch WHERE complete=1 AND scope='all'
                       GROUP BY market_id""").fetchall()
tot = two = two_bad = minout = items_n = 0
examples = []
for m in latest:
    rows = db.execute("SELECT item_key, unit_buyout, quantity, listing_count FROM auction_observation WHERE market_id=? "
                      "AND observed_at=? AND unit_buyout>0", (m["market_id"], m["t"])).fetchall()
    by = defaultdict(list)
    for r in rows:
        by[r["item_key"]].append(Listing(r["unit_buyout"], r["quantity"], r["listing_count"] or 1))
    for k, ls in by.items():
        items_n += 1
        st = snapshot_stats(ls)
        if len(ls) == 2:
            two += 1
            lo, hi = sorted(l.unit for l in ls)
            if hi >= 10 * lo:
                two_bad += 1
                if len(examples) < 5:
                    examples.append((m["market_id"], k, [(l.unit, l.quantity) for l in ls], st.market_value))
        if st.outliers_low and st.min_unit is not None and st.market_value and st.min_unit * 10 <= st.market_value:
            minout += 1
print(f"latest full scans of {len(latest)} houses: {items_n} items")
print(f"items with exactly 2 listing rows: {two}; of them one >=10x below the other (no screening): {two_bad}")
print("examples (market, item, [(unit, qty)], market_value):")
for e in examples:
    print("  ", e)
print(f"items whose raw minimum (current_min) is an excluded low outlier at <=1/10 of market value: {minout}")

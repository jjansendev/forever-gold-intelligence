import sqlite3, sys, time
c = sqlite3.connect(sys.argv[1]); c.row_factory = sqlite3.Row
M = "forever.us.house-114"
b = c.execute("select batch_id, observed_at, scope from ingest_batch where market_id=? order by observed_at desc limit 1", (M,)).fetchone()
B, T = b["batch_id"], b["observed_at"]
K = c.execute("select item_key from auction_observation where batch_id=? limit 1 offset 500", (B,)).fetchone()[0]
REF = c.execute("select auction_ref from auction_observation where batch_id=? limit 1", (B,)).fetchone()[0]
NOW = T + 1800000; DAY = 86400000
Q = [
 ("latest_snapshot_time (N+1, 15k/build)", "SELECT MAX(observed_at) FROM auction_observation WHERE market_id=? AND item_key=? AND observed_at<=?", (M, K, NOW)),
 ("observations()", "SELECT source, observed_at, quantity, unit_buyout, listing_count, confidence, batch_id FROM auction_observation WHERE market_id=? AND item_key=? AND observed_at>=? AND observed_at<? ORDER BY observed_at", (M, K, NOW-2*DAY, NOW)),
 ("newer_complete_scan_without_item p1", "SELECT b.source, b.scope FROM auction_observation o JOIN ingest_batch b USING (batch_id) WHERE o.market_id=? AND o.item_key=? AND o.observed_at=? LIMIT 1", (M, K, T)),
 ("snapshots_24h", "SELECT COUNT(DISTINCT observed_at) n FROM auction_observation WHERE market_id=? AND item_key=? AND observed_at>? AND observed_at<=?", (M, K, NOW-DAY, NOW)),
 ("refresh_rollups(batch_ids)", "SELECT DISTINCT market_id, item_key, observed_at / ? AS day FROM auction_observation WHERE batch_id IN (?) AND market_id NOT IN (SELECT market_id FROM market WHERE provisional=1)", (DAY, B)),
 ("refresh_rollups(since 2d, full)", "SELECT DISTINCT market_id, item_key, observed_at / ? AS day FROM auction_observation WHERE observed_at >= ? AND market_id NOT IN (SELECT market_id FROM market WHERE provisional=1)", (DAY, NOW-2*DAY)),
 ("rekey _old_pairs LIKE", "SELECT DISTINCT market_id, item_key FROM auction_observation WHERE item_key LIKE ?", ("%|bz:%;%28=%",)),
 ("auto_rekey probe LIKE LIMIT 1", "SELECT 1 x FROM auction_observation WHERE item_key LIKE ? LIMIT 1", ("%|bz:%;%28=%",)),
 ("write_batch same-snapshot refs", "SELECT auction_ref FROM auction_observation WHERE batch_id IN (?)", (B,)),
 ("backfill.candidates", "SELECT o.item_id, SUM(o.quantity) units FROM auction_observation o LEFT JOIN external_fetch f ON f.source='ahfyi' AND f.market_id=o.market_id AND f.item_key=o.item_key WHERE o.market_id=? AND o.observed_at>=? AND instr(o.item_key, '|')=0 AND o.source<>'ahfyi' AND (f.fetched_at IS NULL OR f.fetched_at < CASE WHEN f.status='ok' THEN ? ELSE ? END) GROUP BY o.item_id ORDER BY units DESC LIMIT ?", (M, NOW-3*DAY, NOW, NOW, 300)),
 ("cheapest_listing_age first-seen", "SELECT MIN(observed_at) t FROM auction_observation WHERE market_id=? AND item_key=? AND auction_ref=?", (M, K, REF)),
 ("item_detail obs groups", "SELECT observed_at, source, COUNT(*) rows, SUM(quantity) units, MIN(unit_buyout) min_unit FROM auction_observation WHERE market_id=? AND item_key=? AND observed_at>=? GROUP BY observed_at, source ORDER BY observed_at DESC LIMIT 100", (M, K, NOW-60*DAY)),
 ("calibration probe batch+ref", "SELECT auction_ref, item_key, quantity, unit_buyout, time_left FROM auction_observation WHERE batch_id=? AND auction_ref IN (?)", (B, REF)),
 ("flow.backfill", "SELECT batch_id FROM ingest_batch WHERE source='blizzard_api' AND complete=1 AND batch_id NOT IN (SELECT batch_id FROM supply_flow_batch) AND EXISTS (SELECT 1 FROM auction_observation o WHERE o.batch_id=ingest_batch.batch_id) ORDER BY observed_at", ()),
 ("datafile keys price_daily", "SELECT item_key, MAX(units_listed) u FROM price_daily WHERE market_id=? AND day>=? GROUP BY item_key ORDER BY u DESC LIMIT ?", (M, NOW//DAY-30, 2000)),
 ("prune provisional price_daily", "DELETE FROM price_daily WHERE day < ? AND market_id IN (SELECT market_id FROM market WHERE provisional=1)", (NOW//DAY-35,)),
 ("prune demand2_daily", "DELETE FROM demand2_daily WHERE day < ?", (NOW//DAY-30,)),
 ("prune supply_flow_daily", "DELETE FROM supply_flow_daily WHERE day < ?", (NOW//DAY-30,)),
 ("hours.prune batch", "DELETE FROM price_hourly_batch WHERE batch_id IN (SELECT batch_id FROM ingest_batch WHERE observed_at < ?)", (NOW-40*DAY,)),
 ("rekey distinct days per key", "SELECT DISTINCT observed_at / 86400000 AS day FROM auction_observation WHERE market_id=? AND item_key=?", (M, K)),
 ("house_match rollup set", "SELECT DISTINCT item_key, observed_at / 86400000 AS day FROM auction_observation WHERE market_id=? AND observed_at >= ?", (M, NOW-31*DAY)),
 ("fingerprint (every cached GET)", "SELECT (SELECT IFNULL(MAX(batch_id),0) FROM ingest_batch WHERE source!='ahfyi') b, (SELECT COUNT(*) FROM recipe) r, (SELECT IFNULL(MAX(tx_id),0) FROM gold_transaction) t", ()),
]
run = "--run" in sys.argv
for name, sql, p in Q:
    plan = [r[3] for r in c.execute("EXPLAIN QUERY PLAN " + sql, p)]
    line = f"[{name}]\n   plan: " + " | ".join(plan)
    if run and not sql.startswith("DELETE"):
        t = time.perf_counter(); n = len(c.execute(sql, p).fetchall()); line += f"\n   run: {time.perf_counter()-t:.3f}s rows={n}"
    print(line)

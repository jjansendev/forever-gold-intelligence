"""Query-plan checks (D3): the busiest read shapes of the dashboard and the background jobs, and a check that none of
them reads a whole big table.

HOT_QUERIES were copied from the code (the module named with each one), with literals as in the code and `?` for
the bound values; a page traced on a 14-day database (380 MB) ran each of them up to ~8,000 times. Keep an entry
in step when its query changes: tests/test_db_plans.py runs every entry against a freshly migrated database and
fails when one does a full SCAN of a table in BIG_TABLES (a SCAN through a COVERING INDEX reads only that index:
allowed). GET /api/db/health runs the same check against your own database (with its statistics), where a scan of a
big table that is still small (under SMALL_TABLE_ROWS rows by sqlite_stat1) isn't reported: SQLite rightly reads a
small table whole.

Known whole-table reads, on purpose and not listed here: the Status page's totals (SUM(rows_accepted) over every
import), Settings → Data quality (rejections by reason), the scorecard's deposit medians over all your sale mail
(scorecard._deposits) and the import log's GROUP BY over every batch. The ledger by character
(ledger.summary(character_id=...)) is listed: it must keep using ix_tx_time.
"""
from __future__ import annotations

import itertools
import re
import sqlite3

BIG_TABLES = ("auction_observation", "price_daily", "price_hourly", "demand2_daily", "ingest_batch", "auction_mail",
              "community_sales", "ingest_rejection", "gold_transaction", "inventory_snapshot")
SMALL_TABLE_ROWS = 10_000

_DEMAND_FIELDS = ("sales_est, sales_lo, sales_hi, partial, early, cancels, ambiguous, events, span_ms, pairs, "
                  "rough_pairs, max_gap_ms, sold_value")
_V3 = "(?),(?),(?)"
_P3 = "(?,?),(?,?),(?,?)"
_K = '["1","2","3"]'           # a json_each list of item keys

# name -> (sql, params, where it comes from)
HOT_QUERIES: dict[str, tuple[str, tuple, str]] = {
    # ── raw listings (auction_observation) ──
    "raw rows of an item in a window": (
        """SELECT batch_id, quantity, unit_buyout, listing_count FROM auction_observation
           WHERE market_id=? AND item_key=? AND observed_at BETWEEN ? AND ?""",
        ("m", "1", 0, 1), "market/analysis.py _scan_churn"),
    "raw rows of an item (observations)": (
        """SELECT source, observed_at, quantity, unit_buyout, stack_buyout, listing_count, confidence, batch_id
               FROM auction_observation WHERE market_id=? AND item_key=? AND observed_at>=? AND observed_at<?
               ORDER BY observed_at""", ("m", "1", 0, 1), "db/repository.py observations"),
    "newest observation of an item": (
        "SELECT MAX(observed_at) FROM auction_observation WHERE market_id=? AND item_key=? AND observed_at<=?",
        ("m", "1", 0), "db/repository.py latest_snapshot_time"),
    "snapshots of an item in 24 h": (
        "SELECT COUNT(DISTINCT observed_at) n FROM auction_observation WHERE market_id=? "
        "AND item_key=? AND observed_at>? AND observed_at<=?", ("m", "1", 0, 1), "market/history.py snapshots_24h"),
    "batch of an item's newest observation": (
        """SELECT b.source, b.scope FROM auction_observation o JOIN ingest_batch b USING (batch_id)
               WHERE o.market_id=? AND o.item_key=? AND o.observed_at=? LIMIT 1""",
        ("m", "1", 0), "db/repository.py newer_complete_scan_without_item"),
    "listings of many items at one snapshot": (
        """SELECT item_key, unit_buyout, stack_buyout, quantity, listing_count FROM auction_observation
                   WHERE market_id=? AND observed_at=? AND item_key IN (SELECT value FROM json_each(?))
                   ORDER BY item_key, observed_at, obs_id""", ("m", 0, _K), "market/analysis.py listings_at_many"),
    "prefetch: newest observation per key": (
        "SELECT v.column1, (SELECT MAX(o.observed_at) FROM auction_observation o WHERE o.market_id=? "
        "AND o.item_key=v.column1 AND o.observed_at<=?), (SELECT MAX(o.observed_at) FROM "
        f"auction_observation o WHERE o.market_id=? AND o.item_key=v.column1) FROM (VALUES {_V3}) v",
        ("m", 0, "m", "1", "2", "3"), "market/prefetch.py _load_latest"),
    "prefetch: rows of the newest observations": (
        f"""SELECT o.item_key, o.source, o.observed_at, o.quantity, o.unit_buyout, o.stack_buyout,
                               o.listing_count, o.confidence, o.batch_id FROM (VALUES {_P3}) v
                        CROSS JOIN auction_observation o ON o.market_id=? AND o.item_key=v.column1 AND o.observed_at=v.column2
                        ORDER BY o.item_key, o.obs_id""", ("1", 0, "2", 0, "3", 0, "m"), "market/prefetch.py _load_rows"),
    "prefetch: snapshots in 24 h per key": (
        f"""SELECT v.column1, (SELECT COUNT(DISTINCT o.observed_at) FROM auction_observation o
                        WHERE o.market_id=? AND o.item_key=v.column1 AND o.observed_at>v.column2-? AND o.observed_at<=v.column2)
                        FROM (VALUES {_P3}) v""", ("m", 86_400_000, "1", 0, "2", 0, "3", 0), "market/prefetch.py _load_rows"),
    "raw rows of a batch": (
        "SELECT auction_ref FROM auction_observation WHERE batch_id IN (?)", (1,), "db/repository.py write_batch"),
    # ── import batches (ingest_batch) ──
    "analysis data token": (
        "SELECT (SELECT IFNULL(MAX(batch_id),0) FROM ingest_batch WHERE source!='ahfyi') b, "
        "(SELECT value FROM user_setting WHERE key='rollup_version') v", (), "market/analysis.py data_token"),
    "batches of a house": (
        "SELECT batch_id, source, scope, complete, observed_at FROM ingest_batch WHERE market_id=?",
        ("m",), "market/prefetch.py _load_batches"),
    "newer complete scan of the same kind": (
        """SELECT b.observed_at FROM ingest_batch b WHERE b.market_id=? AND b.source=? AND b.scope=?
               AND b.complete=1 AND b.observed_at>? AND b.observed_at<=?
               ORDER BY b.observed_at DESC LIMIT 1""", ("m", "addon", "all", 0, 1),
        "db/repository.py newer_complete_scan_without_item"),
    "newest complete scan of a house": (
        """SELECT MAX(observed_at) t FROM ingest_batch WHERE market_id=? AND observed_at<=?
                                 AND complete=1 AND source!='ahfyi'""", ("m", 0), "market/history.py _newest_scan"),
    "full scans for scan churn": (
        """SELECT batch_id, observed_at FROM ingest_batch WHERE market_id=? AND complete=1 AND scope='all'
             AND status='ok' AND source NOT IN ('ahfyi','blizzard_api') AND observed_at BETWEEN ? AND ?
             ORDER BY observed_at""", ("m", 0, 1), "market/analysis.py _scan_churn"),
    "last scan of a house": (
        """SELECT observed_at, source, complete FROM ingest_batch WHERE market_id=? AND status!='failed'
                             AND scope='all' ORDER BY observed_at DESC LIMIT 1""", ("m",), "services/crossah.py last_scan"),
    "Blizzard batches to prune": (
        "SELECT batch_id FROM ingest_batch WHERE source='blizzard_api' AND observed_at < ? AND observed_at >= ?",
        (0, 0), "maintenance.py prune"),
    # ── daily prices (price_daily) ──
    "daily prices of an item": (
        "SELECT * FROM price_daily WHERE market_id=? AND item_key=? AND day BETWEEN ? AND ? ORDER BY day",
        ("m", "1", 0, 1), "db/repository.py price_daily"),
    "latest daily row per item of a house": (
        """SELECT item_key, p10_unit, market_value, units_listed FROM (
                 SELECT item_key, p10_unit, market_value, units_listed,
                        ROW_NUMBER() OVER (PARTITION BY item_key ORDER BY day DESC) rn
                 FROM price_daily WHERE market_id=? AND day>=?) WHERE rn=1""", ("m", 0), "services/crossah.py"),
    "most-listed items of a house": (
        "SELECT item_key, MAX(units_listed) u FROM price_daily WHERE market_id=? AND day>=? AND day<? "
        "GROUP BY item_key ORDER BY u DESC LIMIT ?", ("m", 0, 1, 10), "flipping/scorecard.py"),
    "daily values of listed items": (
        "SELECT item_key, day, market_value v FROM price_daily WHERE market_id=? AND day>=? AND market_value>0 "
        "AND item_key IN (SELECT value FROM json_each(?))", ("m", 0, _K), "market/selling.py, flipping/scorecard.py"),
    "daily depth of listed items": (
        "SELECT item_key, day, listings, units_listed, snapshots, sources FROM price_daily "
        "WHERE market_id=? AND day>=? AND item_key IN (SELECT value FROM json_each(?))", ("m", 0, _K),
        "flipping/scorecard.py"),
    # ── demand (demand2_daily) ──
    "demand of an item": (
        f"""SELECT day, source, {_DEMAND_FIELDS} FROM demand2_daily
                          WHERE market_id=? AND item_key=? AND day BETWEEN ? AND ?""", ("m", "1", 0, 1),
        "market/demand.py daily"),
    "prefetch: demand of many items": (
        f"SELECT item_key, day, source, {_DEMAND_FIELDS} FROM demand2_daily WHERE market_id=? AND item_key IN "
        "(?,?,?) AND day BETWEEN ? AND ? ORDER BY item_key, day, source", ("m", "1", "2", "3", 0, 1),
        "market/prefetch.py demand_daily"),
    "demand of a house": (
        f"""SELECT item_key, day, source, {_DEMAND_FIELDS} FROM demand2_daily
                            WHERE market_id=? AND day BETWEEN ? AND ?""", ("m", 0, 1), "market/demand.py estimate_market"),
    "sales rates of a house": (
        "SELECT item_key, day, source, sales_est, partial, early, events, span_ms, pairs, rough_pairs "
        "FROM demand2_daily WHERE market_id=? AND day BETWEEN ? AND ? ORDER BY item_key, day, source", ("m", 0, 1),
        "market/demand.py rates_market (market/impact.py)"),
    "scorecard demand evidence": (
        "SELECT item_key, day, SUM(sales_est) s, SUM(span_ms) sp, SUM(pairs) n FROM demand2_daily "
        "WHERE market_id=? AND day>=? AND item_key IN (SELECT value FROM json_each(?)) "
        "GROUP BY item_key, day", ("m", 0, _K), "flipping/scorecard.py"),
    # ── shared sales (community_sales) ──
    "shared sales floor": (
        "SELECT item_key, SUM(units) u, COUNT(*) n FROM community_sales WHERE market_id=? AND day>=? AND day<=? "
        "AND item_key IN (SELECT value FROM json_each(?)) GROUP BY item_key", ("m", 0, 1, _K),
        "market/demand.py _with_shared_floor"),
    "shared sale prices": (
        "SELECT item_key, day, median_unit FROM community_sales WHERE market_id=? AND day>=? "
        "AND item_key IN (SELECT value FROM json_each(?))", ("m", 0, _K), "market/selling.py"),
    # ── your mail (auction_mail): ix_mail_market_time, migration 17 ──
    "your sale deposits at a house": (
        "SELECT item_id, quantity, deposit FROM auction_mail WHERE kind='sale' AND deposit>0 "
        "AND quantity>0 AND item_id IS NOT NULL AND market_id=?", ("m",), "market/expiry.py"),
    "your recent sales at a house": (
        "SELECT item_id, occurred_at, quantity, gross FROM auction_mail WHERE kind='sale' AND market_id=? AND "
        "occurred_at>=? AND quantity>0 AND gross>0 AND CAST(item_id AS TEXT) IN (SELECT value FROM json_each(?))",
        ("m", 0, _K), "market/selling.py"),
    "your purchases of items": (
        "SELECT item_id, occurred_at, quantity FROM auction_mail WHERE kind='purchase' AND item_id IN (?,?)",
        (1, 2), "farming/realized.py"),
    # ── ledger and inventory ──
    "ledger of a character": (
        "SELECT occurred_at, amount, category, confidence FROM gold_transaction WHERE duplicate_of IS NULL AND "
        "category<>'transfer' AND occurred_at>=? AND occurred_at<? AND character_id=?", (0, 1, 1),
        "ledger/ledger.py summary"),
    "ledger of a period": (
        "SELECT occurred_at, amount, category, confidence FROM gold_transaction WHERE duplicate_of IS NULL AND "
        "category<>'transfer' AND occurred_at>=? AND occurred_at<?", (0, 1), "ledger/ledger.py summary"),
    "latest inventory of a character": (
        """SELECT s.location, s.item_id, s.quantity, s.observed_at FROM inventory_snapshot s
               JOIN (SELECT location, MAX(observed_at) t FROM inventory_snapshot WHERE character_id=? GROUP BY location) m
                 ON s.location=m.location AND s.observed_at=m.t
               WHERE s.character_id=? ORDER BY s.location, s.item_id""", (1, 1), "db/app_repo.py latest_inventory"),
}


_N = itertools.count(1)


def plan_of(conn, sql: str, params: tuple) -> list[str]:
    """SQLite's plan for `sql`. The text is made unique: Python's statement cache would otherwise hand back an
    EXPLAIN prepared before an index was added or dropped, with the plan of then."""
    return [r[3] for r in conn.execute(f"EXPLAIN QUERY PLAN {sql} /* plan {next(_N)} */", params).fetchall()]


_SCAN = re.compile(r"^SCAN (\w+)(?: AS \w+)?(.*)$")


def full_scans(plan: list[str]) -> list[str]:
    """The names a plan reads from end to end (SCAN without a covering index): a table, or the alias the statement
    gave it ("SCAN o"; `aliases` maps it back)."""
    out = []
    for d in plan:
        m = _SCAN.match(d)
        if m and "COVERING INDEX" not in m.group(2):
            out.append(m.group(1))
    return out


_ALIAS = re.compile(r"\b(?:FROM|JOIN)\s+(\w+)(?:\s+(?:AS\s+)?(?!WHERE|ON|USING|JOIN|LEFT|INNER|CROSS|GROUP|ORDER|LIMIT)(\w+))?",
                    re.I)


def aliases(sql: str) -> dict[str, str]:
    """{name or alias used in a plan: table} for the tables a statement reads."""
    out: dict[str, str] = {}
    for t, a in _ALIAS.findall(sql):
        out[t] = t
        if a:
            out[a] = t
    return out


def _row_estimate(conn, table: str) -> int | None:
    try:
        r = conn.execute("SELECT stat FROM sqlite_stat1 WHERE tbl=? AND idx IS NULL", (table,)).fetchone() or \
            conn.execute("SELECT stat FROM sqlite_stat1 WHERE tbl=?", (table,)).fetchone()
    except sqlite3.Error:
        return None
    try:
        return int(str(r[0]).split()[0]) if r else None
    except (ValueError, IndexError):
        return None


def plan_check(conn, *, ignore_small: bool = True, queries: dict | None = None) -> list[dict]:
    """Each hot query: its plan, and the big tables it reads whole ("full_scans": a finding when not empty).
    `ignore_small`: a big table SQLite's statistics say has fewer than SMALL_TABLE_ROWS rows isn't reported."""
    out: list[dict] = []
    for name, (sql, params, src) in (queries or HOT_QUERIES).items():
        try:
            plan = plan_of(conn, sql, params)
        except sqlite3.Error as e:
            out.append({"name": name, "source": src, "error": str(e)[:200], "plan": [], "full_scans": []})
            continue
        names = aliases(sql)
        scans = []
        for t in full_scans(plan):
            table = names.get(t, t)
            if table not in BIG_TABLES:
                continue
            if ignore_small:
                n = _row_estimate(conn, table)
                if n is not None and n < SMALL_TABLE_ROWS:
                    continue
            scans.append(table)
        out.append({"name": name, "source": src, "plan": plan, "full_scans": sorted(set(scans))})
    return out

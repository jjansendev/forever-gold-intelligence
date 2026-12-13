"""Keeps the database small so every page stays fast.

- Raw listings of Blizzard houses that are not (yet) matched to one of your markets are only needed
  for matching, which compares against a scan taken within 2 hours: older ones are deleted.
- Raw listings older than RETENTION_DAYS (default 10: hourly and daily summaries and demand pairs are built at
  import, and the longest raw read is the 7-day scan-churn fallback) are deleted; Blizzard snapshots after 4 days
  (GOLDINTEL_BLIZZARD_RETENTION_DAYS): they're paired for demand when imported. Daily aggregates (price_daily) are
  kept forever, so charts, 30-day medians and trends are unaffected; demand estimates use 7 days.
Deletes run in small chunks (at most DELETE_SLICE_ROWS rows per transaction, GB-051) so the dashboard
keeps answering while they run. A database with auto_vacuum=INCREMENTAL (every new one, decision 12;
an existing one after Settings -> Compact) gets the freed pages back after each prune.
A database backup is written before Compact and once a day (goldintel/backup.py).
History tables are bounded too (GB-099): inventory snapshots (decision 11), the import log, supply-flow pairing
marks, deal alerts with their signal tags, `alerts.active.*` marks, and Advisor conversations.
Your own addon scans are archived before their raw listings are deleted (H3, db/archive.py): appended to
`<db>-archive/raw-YYYY-MM.csv.gz` and fsynced first; a batch whose archive write fails is not deleted (tried again
next run). Blizzard snapshots are deleted without archiving, as before.

Upkeep (db/health.py), every UPKEEP_EVERY_S on the maintenance thread: the slow-query counts are written to
db_slow_query, the write-ahead log is checkpointed (PASSIVE; TRUNCATE past 128 MB), and once a week, while the app
serves and the dashboard has been unused for 10 minutes, the full integrity check runs (setting db.integrity).

Clock sanity (GB-011): retention is measured from min(now, newest data + CLOCK_SLACK_MS), so a clock
that runs ahead never deletes the newest listings; a recorded run in the future (the clock was
corrected backwards) counts as "due now", so maintenance, statistics and the daily backup resume.
"""
from __future__ import annotations

import logging
import os
import sqlite3
import threading

from .db import archive, health
from .db.repository import SQLiteRepository, now_ms
from .writer import WRITER, background

log = logging.getLogger("goldintel.maintenance")
DAY_MS = 86_400_000
PROVISIONAL_KEEP_MS = 6 * 3_600_000
EVERY_MS = 3_600_000
DELETE_SLICE_ROWS = 20_000                 # rows per delete transaction (one short write turn each)
FULL_PASS_MS = 7 * DAY_MS                  # an unbounded retention pass this often (GB-092)
CLOCK_SLACK_MS = DAY_MS                    # retention never reaches past the newest data by more than this
INCREMENTAL_VACUUM_PAGES = 2_000           # pages returned to the disk per write turn (~8 MB at 4 KB pages)
RAW_CHANGED = "raw.changed_at"             # set when raw listings were deleted (or put back by archive-restore)
UPKEEP_EVERY_S = 300                       # slow-query log flush, WAL checkpoint, integrity check when due


# Inventory history (decision 11, GB-019): per character and place, the newest INVENTORY_KEEP_NEWEST snapshots
# plus the newest of each day for INVENTORY_DAILY_DAYS days. Bags are snapshotted at every login and logout
# (twice per /reload) and the bank at every visit, so without this the table only grew.
INVENTORY_KEEP_NEWEST = 10
INVENTORY_DAILY_DAYS = 30
# The import log (GB-099): rejected-row details for REJECTION_KEEP_DAYS; batches whose raw rows are gone, after
# ingest_log_days(). The newest batch of each house, source and scope always stays (status: "last seen").
REJECTION_KEEP_DAYS = 30
# The small append-only tables (GB-099 remainder): supply-flow pairing marks once their batch's raw rows are gone
# and older than every supply_flow_daily window; deal alerts (and the signal tags that describe them) after
# alert_history_days(); Advisor conversations beyond the newest advisor_keep_conversations() that are also older
# than advisor_keep_days(); `alerts.active.<key>` marks older than a day (they mean nothing after that, GB-101).
FLOW_MARK_KEEP_DAYS = 35


def _env_int(name: str, default: int, minimum: int) -> int:
    try:
        return max(minimum, int(os.environ.get(name, str(default))))
    except ValueError:
        return default


def alert_history_days() -> int:
    """Days deal alerts and their signal tags are kept (GOLDINTEL_ALERT_HISTORY_DAYS, at least 30: the
    Scorecard's horizons and the 'announced once' check need far less)."""
    return _env_int("GOLDINTEL_ALERT_HISTORY_DAYS", 365, 30)


def advisor_keep_conversations() -> int:
    return _env_int("GOLDINTEL_ADVISOR_KEEP_CONVERSATIONS", 50, 1)


def advisor_keep_days() -> int:
    return _env_int("GOLDINTEL_ADVISOR_KEEP_DAYS", 90, 7)


def ingest_log_days() -> int:
    """Days an import batch's record is kept after its raw rows are gone (GOLDINTEL_INGEST_LOG_DAYS,
    at least 35: longer than every window that reads batches). A payload re-delivered after that is no
    longer recognised as a duplicate; its raw rows are pruned again and daily rows never get worse (GI-056)."""
    try:
        return max(35, int(os.environ.get("GOLDINTEL_INGEST_LOG_DAYS", "90")))
    except ValueError:
        return 90


RAW_RETENTION_DEFAULT = 10                 # 21 before 0.17.0; a shorter window takes effect at the next run


def retention_days() -> int:
    try:
        return max(8, int(os.environ.get("GOLDINTEL_RAW_RETENTION_DAYS", str(RAW_RETENTION_DEFAULT))))
    except ValueError:
        return RAW_RETENTION_DEFAULT


def blizzard_retention_days() -> int:
    try:
        return max(2, int(os.environ.get("GOLDINTEL_BLIZZARD_RETENTION_DAYS", "4")))
    except ValueError:
        return 4


def _delete_batches(repo: SQLiteRepository, where: str, params: tuple, *, slice_rows: int | None = None) -> int:
    """Delete the raw rows of whole import batches (uses the batch index, never a table scan), in
    transactions of at most `slice_rows` rows (GB-051: one chunk of 50 Blizzard snapshots used to be
    4.4 M rows in a single 16 s write that no save could get past). Batches of your own scans are archived
    first (H3); one whose archive write failed keeps its rows."""
    slice_rows = slice_rows or DELETE_SLICE_ROWS
    found = repo.query(f"SELECT batch_id, source FROM ingest_batch WHERE {where}", params)
    own = [r["batch_id"] for r in found if r["source"] in archive.ARCHIVE_SOURCES]
    safe = archive.archive_batches(repo, own) if own else set()
    if len(safe) < len(own):
        log.warning("maintenance: %d batch(es) of your scans couldn't be archived: their raw listings are kept "
                    "until the archive can be written", len(own) - len(safe))
    ids = [r["batch_id"] for r in found if r["source"] not in archive.ARCHIVE_SOURCES or r["batch_id"] in safe]
    total = 0
    for bid in ids:
        while True:
            with background("maintenance: prune", conn=repo.conn):   # one short turn per slice: your saves go first
                cur = repo.conn.execute(
                    "DELETE FROM auction_observation WHERE rowid IN (SELECT rowid FROM auction_observation "
                    "WHERE batch_id=? LIMIT ?)", (bid, slice_rows))
                repo.commit()                           # short transactions: the dashboard keeps answering
            total += max(0, cur.rowcount)
            if cur.rowcount < slice_rows:
                break
    return total


def _newest_data(repo: SQLiteRepository, now: int) -> int | None:
    r = repo.conn.execute("SELECT MAX(observed_at) FROM ingest_batch").fetchone()
    return r[0] if r and r[0] else None


def effective_now(repo: SQLiteRepository, now: int) -> int:
    """The time retention is measured from: never more than CLOCK_SLACK_MS past the newest data
    (GB-011: a clock a year ahead used to delete every raw listing in one run)."""
    newest = _newest_data(repo, now)
    if newest is None:
        return now
    return min(now, max(newest, 0) + CLOCK_SLACK_MS)


def prune(repo: SQLiteRepository, now: int | None = None, *, force: bool = False) -> dict:
    now = now or now_ms()
    last = repo.get_setting("maintenance") or {}
    last_at = last.get("at") or 0
    clock_back = last_at > now + 5 * 60_000            # recorded in the future: the clock was corrected
    if clock_back:
        log.warning("maintenance: the last run is recorded %.1f h in the future (the clock was wrong); "
                    "running now", (last_at - now) / 3_600_000)
    if not force and not clock_back and now - last_at < EVERY_MS and not repo.get_setting("db.compact_requested"):
        return last
    ref = effective_now(repo, now)
    if ref < now - CLOCK_SLACK_MS:
        log.info("maintenance: the newest data is %.1f days old: raw listings kept relative to it",
                 (now - ref) / DAY_MS)
    pruned_until = min(last.get("pruned_until", 0), ref) if clock_back else last.get("pruned_until", 0)
    full_at = last.get("full_at") or 0
    keep_days = retention_days()
    shortened = keep_days < (last.get("retention_days") or keep_days)   # the window got shorter: catch up at once
    full = force or full_at > now or now - full_at >= FULL_PASS_MS or clock_back or shortened
    since = 0 if full else pruned_until - DAY_MS       # look back a day in case batches arrived late
    cutoff = ref - keep_days * DAY_MS
    removed_prov = _delete_batches(
        repo, "market_id IN (SELECT market_id FROM market WHERE provisional=1) AND observed_at < ? "
              "AND observed_at >= ?", (ref - PROVISIONAL_KEEP_MS, since if last.get("prov_done") and not full else 0))
    # the full pass (GB-092) skips batches whose rows are gone already (an index probe each)
    has_rows = " AND EXISTS (SELECT 1 FROM auction_observation o WHERE o.batch_id=ingest_batch.batch_id)" if full else ""
    removed_old = _delete_batches(repo, "observed_at < ? AND observed_at >= ?" + has_rows,
                                  (cutoff, 0 if full else max(0, since - keep_days * DAY_MS)))
    # Blizzard snapshots are only needed raw to pair them for demand (done at import) and for a
    # few days of re-rollups: an hour of a big house is ~250k rows
    bz_cut = ref - blizzard_retention_days() * DAY_MS
    removed_old += _delete_batches(repo, "source='blizzard_api' AND observed_at < ? AND observed_at >= ?" + has_rows,
                                   (bz_cut, 0 if full else max(0, since - keep_days * DAY_MS)))
    today = int(ref // DAY_MS)
    _tail_prune(repo, today)
    history = {}
    for name, fn in (("inventory_snapshots", prune_inventory), ("ingest_log", prune_ingest_log),
                     ("supply_flow_marks", prune_flow_marks), ("deal_alerts", prune_alert_history),
                     ("advisor_messages", prune_advisor_history)):
        try:
            n = fn(repo, ref)
        except Exception as e:  # noqa: BLE001 - one table's retention must not stop the rest of maintenance
            log.warning("maintenance: %s: %s", name, e)
            continue
        if n:
            history[name] = n
    out = {"at": now, "removed_provisional": removed_prov, "removed_old": removed_old, "retention_days": keep_days,
           "pruned_until": ref, "prov_done": True, "full_at": now if full else full_at}
    if history:
        out["removed_history"] = history
        log.info("maintenance: history retention: %s", history)
    if ref != now:
        out["clock_clamped_to"] = ref
    if removed_prov or removed_old:
        log.info("maintenance: %s", out)
        repo.set_setting(RAW_CHANGED, now)          # cached analyses re-read the newest observation (market/analysis.py)
        freed = incremental_vacuum(repo)
        if freed:
            out["freed_pages"] = freed
    # Query statistics: without them SQLite guesses which index to use and some pages read far more
    # than they need. Full stats weekly (a few seconds, sampled), PRAGMA optimize in between.
    last_an = repo.get_setting("db.analyzed_at") or 0
    try:
        with background("maintenance: statistics", conn=repo.conn):
            if now - last_an > 7 * DAY_MS or last_an > now + 5 * 60_000 or not _has_stats(repo):
                analyze(repo)
                repo.set_setting("db.analyzed_at", now)
            elif removed_prov or removed_old:
                repo.conn.execute("PRAGMA optimize")
    except Exception as e:  # noqa: BLE001
        log.warning("maintenance: statistics: %s", e)
    # Compacting rewrites the whole file and makes other writers wait (imports, syncs), so it runs only
    # when you start it in Settings → Compact database. Background workers pause meanwhile (they'd
    # only queue up behind it and fail); your own saves still queue and are retried.
    if repo.get_setting("db.compact_requested"):
        with WRITER.pause_background("compact"):
            res = compact_database(repo, now)
        out["compact"] = res
        repo.set_setting("db.compact_result", res)
        repo.set_setting("db.compact_requested", False)      # cleared when done: the card shows "compacting" until then
        repo.commit()
    _set_if_changed(repo, "maintenance", out)
    return out


def upkeep(repo: SQLiteRepository, now: int | None = None) -> dict:
    """The database's small upkeep (module doc): slow-query log, WAL checkpoint, the weekly integrity check when
    due and idle. Each step on its own; none inside a transaction. Recorded in the setting db.upkeep."""
    now = now or now_ms()
    out: dict = {"at": now}
    if repo.conn.in_transaction:
        repo.conn.commit()
    with health.where("maintenance: upkeep"):
        try:
            out["slow_flushed"] = health.flush_slow(
                repo, now, turn=lambda: background("maintenance: slow-query log", conn=repo.conn))
        except Exception as e:  # noqa: BLE001
            log.warning("maintenance: slow-query log: %s", e)
        try:
            out["checkpoint"] = health.checkpoint(repo)
        except Exception as e:  # noqa: BLE001
            log.warning("maintenance: checkpoint: %s", e)
        try:
            integ = health.maybe_integrity(repo, now)
            if integ is not None:
                out["integrity"] = {k: integ.get(k) for k in ("ok", "seconds", "stopped") if k in integ}
        except Exception as e:  # noqa: BLE001
            log.warning("maintenance: integrity check: %s", e)
    try:
        repo.set_setting("db.upkeep", out)
    except Exception as e:  # noqa: BLE001
        log.info("maintenance: upkeep not recorded: %s", e)
    return out


def incremental_vacuum(repo: SQLiteRepository, *, max_turns: int = 200) -> int:
    """Return free pages to the disk on a database with auto_vacuum=INCREMENTAL (decision 12), a
    bounded number of pages per write turn. Nothing on other databases. Returns pages freed."""
    try:
        if repo.conn.execute("PRAGMA auto_vacuum").fetchone()[0] != 2:
            return 0
    except Exception:  # noqa: BLE001
        return 0
    freed = 0
    for _ in range(max_turns):
        before = repo.conn.execute("PRAGMA freelist_count").fetchone()[0]
        if not before:
            break
        with background("maintenance: return free space", conn=repo.conn):
            repo.conn.execute(f"PRAGMA incremental_vacuum({INCREMENTAL_VACUUM_PAGES})").fetchall()
            if repo.conn.in_transaction:
                repo.conn.commit()
        after = repo.conn.execute("PRAGMA freelist_count").fetchone()[0]
        freed += max(0, before - after)
        if after >= before:
            break
    return freed


def _set_if_changed(repo, key: str, value) -> None:
    if repo.get_setting(key) != value:
        repo.set_setting(key, value)


def _tail_prune(repo: SQLiteRepository, today: int) -> None:
    """The small derived tables, in one short write turn."""
    with background("maintenance: derived tables", conn=repo.conn):
        _tail_prune_rows(repo, today)


def _tail_prune_rows(repo: SQLiteRepository, today: int) -> None:
    # raid events: keep what was measured around them (prices, listings, estimated sales) before the
    # sales estimates below are pruned at 30 days; the Events page shows it at later events
    try:
        from .eventplaybook import record as record_events
        record_events(repo, today * DAY_MS)
    except Exception as e:  # noqa: BLE001 - pruning goes on without it
        log.warning("maintenance: event measurements: %s", e)
    # houses you don't trade on: the shared data re-supplies 30 days whenever one gets matched
    repo.conn.execute("DELETE FROM price_daily WHERE day < ? AND market_id IN (SELECT market_id FROM market WHERE provisional=1)",
                      (today - 35,))
    repo.conn.execute("DELETE FROM demand2_daily WHERE day < ?", (today - 30,))
    repo.conn.execute("DELETE FROM supply_flow_daily WHERE day < ?", (today - 30,))      # market/flow.py
    from .sources.external_sales import prune as prune_external
    prune_external(repo, today)                                                          # sources/external_sales.py
    try:
        from .market.hours import prune as prune_hours
        prune_hours(repo, today)                                                         # market/hours.py
    except Exception as e:  # noqa: BLE001
        log.warning("maintenance: hourly rollups: %s", e)
    repo.conn.commit()


def prune_inventory(repo: SQLiteRepository, ref: int) -> int:
    """Inventory snapshots beyond decision 11 (newest INVENTORY_KEEP_NEWEST per character and place, plus the
    newest of each day for INVENTORY_DAILY_DAYS days up to `ref`). Returns rows deleted."""
    times: dict[tuple, list[int]] = {}
    for r in repo.query("SELECT DISTINCT character_id, location, observed_at FROM inventory_snapshot "
                        "ORDER BY character_id, location, observed_at DESC"):
        times.setdefault((r["character_id"], r["location"]), []).append(int(r["observed_at"]))
    since = ref - INVENTORY_DAILY_DAYS * DAY_MS
    total = 0
    for (cid, loc), ts in times.items():
        if len(ts) <= INVENTORY_KEEP_NEWEST:
            continue
        keep = set(ts[:INVENTORY_KEEP_NEWEST])
        days: set[int] = set()
        for t in ts:                                  # newest first: the first of each day is its newest
            if t >= since and t // DAY_MS not in days:
                days.add(t // DAY_MS)
                keep.add(t)
        drop = [t for t in ts if t not in keep]
        for i in range(0, len(drop), 500):
            chunk = drop[i:i + 500]
            with background("maintenance: inventory history", conn=repo.conn):
                cur = repo.conn.execute(
                    f"DELETE FROM inventory_snapshot WHERE character_id=? AND location=? "
                    f"AND observed_at IN ({','.join('?' * len(chunk))})", (cid, loc, *chunk))
                repo.commit()
            total += max(0, cur.rowcount)
    return total


def prune_ingest_log(repo: SQLiteRepository, ref: int) -> int:
    """The import log (GB-099): rejected-row details older than REJECTION_KEEP_DAYS, and batches older than
    ingest_log_days() whose raw rows are gone, that no ledger entry points at and that aren't the newest of
    their house, source and scope. Their accepted-row counts are added to `ingest_log.pruned` so the
    observation total on Status stays what it was. Returns batches deleted."""
    with background("maintenance: import log", conn=repo.conn):
        repo.conn.execute("DELETE FROM ingest_rejection WHERE batch_id IN "
                          "(SELECT batch_id FROM ingest_batch WHERE observed_at < ?)",
                          (ref - REJECTION_KEEP_DAYS * DAY_MS,))
        repo.commit()
    ledger = {r["batch_id"] for r in repo.query(
        "SELECT DISTINCT batch_id FROM gold_transaction WHERE batch_id IS NOT NULL")}
    rows = [r for r in repo.query(
        """SELECT b.batch_id, b.rows_accepted FROM ingest_batch b WHERE b.observed_at < ? AND b.market_id IS NOT NULL
           AND NOT EXISTS (SELECT 1 FROM auction_observation o WHERE o.batch_id=b.batch_id)
           AND EXISTS (SELECT 1 FROM ingest_batch n WHERE n.market_id=b.market_id AND n.source=b.source
                       AND n.scope=b.scope AND n.observed_at > b.observed_at)""",
        (ref - ingest_log_days() * DAY_MS,)) if r["batch_id"] not in ledger]
    deleted = 0
    for i in range(0, len(rows), 500):
        chunk = rows[i:i + 500]
        ids = [r["batch_id"] for r in chunk]
        ph = ",".join("?" * len(ids))
        with background("maintenance: import log", conn=repo.conn):
            repo.conn.execute(f"DELETE FROM ingest_rejection WHERE batch_id IN ({ph})", ids)
            cur = repo.conn.execute(f"DELETE FROM ingest_batch WHERE batch_id IN ({ph})", ids)
            st = repo.get_setting("ingest_log.pruned") or {}
            repo.set_setting("ingest_log.pruned", {
                "batches": int(st.get("batches") or 0) + max(0, cur.rowcount),
                "rows_accepted": int(st.get("rows_accepted") or 0) + sum(int(r["rows_accepted"] or 0) for r in chunk)})
            repo.commit()
        deleted += max(0, cur.rowcount)
    return deleted


def _table_exists(repo: SQLiteRepository, name: str) -> bool:
    return repo.conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


def prune_flow_marks(repo: SQLiteRepository, ref: int) -> int:
    """supply_flow_batch rows (one per Blizzard batch paired for supply flow) whose batch no longer has raw
    rows (so it can never be paired again) and is older than FLOW_MARK_KEEP_DAYS, or whose batch record is
    gone. A batch whose raw rows are still kept keeps its mark, so it is never paired twice."""
    if not _table_exists(repo, "supply_flow_batch"):
        return 0
    with background("maintenance: supply-flow marks", conn=repo.conn):
        cur = repo.conn.execute(
            """DELETE FROM supply_flow_batch WHERE NOT EXISTS
                 (SELECT 1 FROM auction_observation o WHERE o.batch_id=supply_flow_batch.batch_id)
               AND (NOT EXISTS (SELECT 1 FROM ingest_batch b WHERE b.batch_id=supply_flow_batch.batch_id)
                    OR (SELECT observed_at FROM ingest_batch b WHERE b.batch_id=supply_flow_batch.batch_id) < ?)""",
            (ref - FLOW_MARK_KEEP_DAYS * DAY_MS,))
        repo.commit()
    return max(0, cur.rowcount)


def prune_alert_history(repo: SQLiteRepository, ref: int) -> int:
    """Deal alerts announced more than alert_history_days() before `ref`, unless the deal is still active (its
    `alerts.active.<key>` mark is less than a day old: it is what stops a second announcement), then the signal
    tags no kept alert announcement refers to; then `alerts.active.<key>` marks older than a day (alerts.py
    treats those as absent). Returns deal alerts + tags + marks deleted."""
    cutoff = ref - alert_history_days() * DAY_MS
    active_since = ref - DAY_MS
    total = 0
    marks = {r["key"]: r["value"] for r in repo.query(
        "SELECT key, value FROM user_setting WHERE key LIKE 'alerts.active.%'")}

    def mark_t(v) -> float | None:
        try:
            return float(v)
        except (TypeError, ValueError):
            return None
    live = {k[len("alerts.active."):] for k, v in marks.items() if (mark_t(v) or 0) >= active_since}
    stale = [k for k, v in marks.items() if mark_t(v) is None or (mark_t(v) or 0) < active_since]
    if _table_exists(repo, "deal_alert"):
        old = [r["alert_key"] for r in repo.query("SELECT alert_key FROM deal_alert WHERE created_at < ?", (cutoff,))
               if r["alert_key"] not in live]
        for i in range(0, len(old), 500):
            chunk = old[i:i + 500]
            with background("maintenance: alert history", conn=repo.conn):
                cur = repo.conn.execute(f"DELETE FROM deal_alert WHERE alert_key IN ({','.join('?' * len(chunk))})", chunk)
                repo.commit()
            total += max(0, cur.rowcount)
    if _table_exists(repo, "signal_tag"):
        with background("maintenance: alert history", conn=repo.conn):
            # a tag describes one announcement (alert_key, created_at): kept while that announcement is
            cur = repo.conn.execute(
                "DELETE FROM signal_tag WHERE created_at < ? AND NOT EXISTS (SELECT 1 FROM deal_alert d WHERE "
                "d.alert_key=signal_tag.alert_key AND d.created_at=signal_tag.created_at)", (cutoff,))
            repo.commit()
        total += max(0, cur.rowcount)
    for i in range(0, len(stale), 500):
        chunk = stale[i:i + 500]
        with background("maintenance: alert marks", conn=repo.conn):
            cur = repo.conn.execute(f"DELETE FROM user_setting WHERE key IN ({','.join('?' * len(chunk))})", chunk)
            repo.commit()
        total += max(0, cur.rowcount)
    return total


def prune_advisor_history(repo: SQLiteRepository, ref: int) -> int:
    """Whole Advisor conversations (never part of one) that are neither among the newest
    advisor_keep_conversations() nor had a message in the last advisor_keep_days(). Returns messages deleted."""
    if not _table_exists(repo, "advisor_message"):
        return 0
    keep_n, since = advisor_keep_conversations(), ref - advisor_keep_days() * DAY_MS
    convs = repo.query("SELECT conversation_id c, MAX(created_at) t FROM advisor_message GROUP BY conversation_id "
                       "ORDER BY t DESC, MAX(msg_id) DESC")
    drop = [r["c"] for r in convs[keep_n:] if (r["t"] or 0) < since]
    total = 0
    for i in range(0, len(drop), 200):
        chunk = drop[i:i + 200]
        with background("maintenance: advisor history", conn=repo.conn):
            cur = repo.conn.execute(
                f"DELETE FROM advisor_message WHERE conversation_id IN ({','.join('?' * len(chunk))})", chunk)
            repo.commit()
        total += max(0, cur.rowcount)
    return total


def _has_stats(repo: SQLiteRepository) -> bool:
    try:
        return bool(repo.conn.execute("SELECT 1 FROM sqlite_stat1 LIMIT 1").fetchone())
    except Exception:  # noqa: BLE001 - no sqlite_stat1 table yet
        return False


def analyze(repo: SQLiteRepository) -> float:
    """Collect query statistics (sampled: seconds even on a big database). The first ANALYZE creates
    sqlite_stat1, which changes the schema cookie: the "already migrated" stamp is renewed (GB-094),
    so the next process doesn't migrate (and back up) again."""
    import time as _t
    t = _t.monotonic()
    repo.commit()
    was_current = repo.path != ":memory:" and repo.schema_is_current()
    repo.conn.execute("PRAGMA analysis_limit = 1000")
    repo.conn.execute("ANALYZE")
    repo.conn.commit()
    if was_current and not repo.schema_is_current():
        repo.stamp_schema()
    return round(_t.monotonic() - t, 1)


def db_stats(repo: SQLiteRepository) -> dict:
    ps = repo.conn.execute("PRAGMA page_size").fetchone()[0]
    pc = repo.conn.execute("PRAGMA page_count").fetchone()[0]
    fl = repo.conn.execute("PRAGMA freelist_count").fetchone()[0]
    return {"size_mb": round(ps * pc / 1e6), "free_mb": round(ps * fl / 1e6)}


def compact_database(repo: SQLiteRepository, now: int) -> dict:
    """Settings → Compact database: the raw-listings index (if still the old one), fresh query
    statistics, then VACUUM (rewrites the file: drops empty pages left by pruning, puts each table's
    pages back together). Needs free disk about the size of the database."""
    import shutil
    import time as _t
    t0 = _t.monotonic()
    before = db_stats(repo)
    out: dict = {"at": now, "before_mb": before["size_mb"], "free_before_mb": before["free_mb"], "steps": []}
    if repo.path != ":memory:":                    # GI-020: a snapshot first (skipped with a warning when disk is short)
        from .backup import create_backup
        repo.commit()
        bk = create_backup(repo.path, "pre-compact", repo=repo)
        out["backup"] = {k: bk.get(k) for k in ("state", "name", "reason", "detail") if bk.get(k) is not None}
        if bk.get("state") == "ok":
            out["steps"].append("backup")
    try:
        with background("compact: observation index", conn=repo.conn):
            idx = compact_observation_index(repo)
        if idx:
            out["observation_index"] = idx
            out["steps"].append("index")
        with background("compact: statistics", conn=repo.conn):
            out["analyze_s"] = analyze(repo)
        out["steps"].append("statistics")
        disk = shutil.disk_usage(os.path.dirname(os.path.abspath(repo.path))).free / 1e6
        if disk < before["size_mb"] * 1.2:
            out["vacuum"] = f"skipped: needs about {round(before['size_mb'] * 1.2)} MB free disk, {round(disk)} MB free"
        else:
            # GB-023: every write of this process stops first (background turns are paused; worker
            # cycles in flight finish), the VACUUM runs in the write turn, and it waits for a writer
            # of another process rather than failing after 60 s. Writes that arrive meanwhile queue
            # (user saves) or retry while the pause lasts (settings: AppRepoMixin.set_setting).
            q = WRITER.quiesce()
            if q["busy"]:
                out["vacuum_waited_for"] = q["busy"]
            t = _t.monotonic()
            from .db.repository import exclusive_activity
            was_current = repo.schema_is_current()
            with background("compact: vacuum", conn=repo.conn), exclusive_activity("VACUUM (Compact)"):
                repo.conn.execute("PRAGMA busy_timeout = 600000")
                try:
                    if repo.conn.execute("PRAGMA auto_vacuum").fetchone()[0] != 2:
                        # decision 12: an existing database switches to incremental only here, in a
                        # Compact you started (the VACUUM below rewrites the file anyway)
                        repo.conn.execute("PRAGMA auto_vacuum = INCREMENTAL")
                        out["auto_vacuum"] = "incremental"
                    repo.conn.execute("VACUUM")
                    repo.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                finally:
                    repo.conn.execute("PRAGMA busy_timeout = 60000")
            if was_current and not repo.schema_is_current():
                repo.stamp_schema()
            out["vacuum_s"] = round(_t.monotonic() - t, 1)
            out["steps"].append("vacuum")
        repo.set_setting("db.analyzed_at", now)
    except Exception as e:  # noqa: BLE001
        log.warning("compact: %s", e)
        out["error"] = str(e)[:300]
    after = db_stats(repo)
    out.update({"after_mb": after["size_mb"], "seconds": round(_t.monotonic() - t0, 1)})
    log.info("compact database: %s", out)
    return out


def compact_observation_index(repo: SQLiteRepository) -> dict | None:
    """One-off for databases from before the narrow dedup key: rebuild auction_observation without
    its wide UNIQUE constraint (~50 B less per raw row; repository.rebuild_observation_index). Runs here,
    right after a prune, when the table is smallest; skipped while free disk is short of twice the table."""
    if not repo.observation_index_is_old():
        return None
    import shutil
    from pathlib import Path
    lo, hi = repo.conn.execute("SELECT MIN(obs_id), MAX(obs_id) FROM auction_observation").fetchone()
    need = 2 * 240 * ((hi or 0) - (lo or 0) + 1)          # ~235 B per raw row today, copied once (+ WAL)
    if repo.path != ":memory:":
        free = shutil.disk_usage(Path(repo.path).resolve().parent).free
        if free < need:
            log.warning("maintenance: not rebuilding the observation index yet: %d MB free, %d MB needed",
                        free // 1_000_000, need // 1_000_000)
            return {"rebuilt": False, "reason": f"needs {need // 1_000_000} MB free disk"}
    log.info("maintenance: rebuilding the raw listings table with the smaller dedup index (one-off)")
    res = repo.rebuild_observation_index()
    log.info("maintenance: %s", res)
    return res


class MaintenanceWorker:
    def __init__(self, db_path: str, every_s: float = 3600, first_delay_s: float = 120,
                 upkeep_s: float = UPKEEP_EVERY_S) -> None:
        self.db_path, self.every_s, self.first_delay_s, self.upkeep_s = db_path, every_s, first_delay_s, upkeep_s
        self._wake = threading.Event()

    def trigger(self) -> None:
        self._wake.set()

    def start(self) -> threading.Thread:
        from . import supervisor

        def once() -> None:
            repo = SQLiteRepository(self.db_path)
            try:
                with health.where("maintenance"):
                    prune(repo)                           # does its work once an hour (EVERY_MS) or when asked
                try:
                    from .backup import maybe_daily
                    maybe_daily(self.db_path, repo)          # GI-020: one backup a day (online, rotating)
                except Exception as e:  # noqa: BLE001
                    log.error("daily backup failed: %s", e)
                upkeep(repo)                              # every cycle: slow-query log, WAL, integrity when due
            finally:
                repo.close()

        def loop(w: "supervisor.Worker") -> None:
            self._wake.wait(self.first_delay_s)
            while True:
                self._wake.clear()
                w.run(once)                               # never kills the server; failures back off
                w.sleep(min(self.every_s, self.upkeep_s), self._wake)

        return supervisor.spawn("maintenance", loop)


# ── catch-up (0.26.x) ──────────────────────────────────────────────────────
# When the hourly prune falls behind (it deletes DELETE_SLICE_ROWS rows per write turn, and each turn waits behind
# Blizzard snapshot imports), raw listings pile up past the retention window: one database reached 196 M rows and
# every page slowed to minutes. Deleting that backlog row by row would touch every index for every row; copying the
# rows to keep into a fresh table is far quicker. catch_up_prune() does that while Gold Intel is closed
# (cli: catch-up-prune). It removes exactly what prune() would (the same three rules and cutoffs), archives your
# own scans first as prune() does, and runs in ONE transaction: it completes or leaves the database as it was.

def _overdue_where(repo: SQLiteRepository, now: int) -> tuple[str, tuple, dict]:
    """The batches prune() would delete now: a WHERE clause over ingest_batch, its parameters, and the cutoffs."""
    ref = effective_now(repo, now)
    cuts = {"ref": ref, "provisional_before": ref - PROVISIONAL_KEEP_MS,
            "raw_before": ref - retention_days() * DAY_MS,
            "blizzard_before": ref - blizzard_retention_days() * DAY_MS}
    where = ("(market_id IN (SELECT market_id FROM market WHERE provisional=1) AND observed_at < ?) "
             "OR observed_at < ? OR (source='blizzard_api' AND observed_at < ?)")
    return where, (cuts["provisional_before"], cuts["raw_before"], cuts["blizzard_before"]), cuts


def catch_up_plan(repo: SQLiteRepository, now: int | None = None) -> dict:
    """What catch_up_prune would remove and keep (rows by the import log's counts: no scan of the big table)."""
    now = now or now_ms()
    where, params, cuts = _overdue_where(repo, now)
    has_rows = "EXISTS (SELECT 1 FROM auction_observation o WHERE o.batch_id=b.batch_id)"
    drop = repo.conn.execute(f"SELECT COUNT(*), COALESCE(SUM(rows_accepted),0) FROM ingest_batch b "
                             f"WHERE ({where}) AND {has_rows}", params).fetchone()
    keep = repo.conn.execute(f"SELECT COUNT(*), COALESCE(SUM(rows_accepted),0) FROM ingest_batch b "
                             f"WHERE NOT ({where}) AND {has_rows}", params).fetchone()
    return {"remove_scans": drop[0], "remove_rows_about": drop[1], "keep_scans": keep[0], "keep_rows_about": keep[1],
            "retention_days": retention_days(), "blizzard_retention_days": blizzard_retention_days(), **cuts}


def catch_up_prune(repo: SQLiteRepository, now: int | None = None) -> dict:
    """Remove the overdue raw listings by copying the rows to keep into a fresh auction_observation (same rows,
    same obs_id, same indexes) in one transaction. Your own scans among the removed are archived first; any that
    can't be archived are kept. Gold Intel must be closed (the caller checks): writers would wait for the whole copy."""
    import re
    import time as _time
    now = now or now_ms()
    t0 = _time.time()
    plan = catch_up_plan(repo, now)
    where, params, cuts = _overdue_where(repo, now)
    c = repo.conn
    found = c.execute(f"SELECT batch_id, source FROM ingest_batch b WHERE ({where}) AND EXISTS "
                      f"(SELECT 1 FROM auction_observation o WHERE o.batch_id=b.batch_id)", params).fetchall()
    own = [r[0] for r in found if r[1] in archive.ARCHIVE_SOURCES]
    safe = archive.archive_batches(repo, own) if own else set()
    drop = [r[0] for r in found if r[1] not in archive.ARCHIVE_SOURCES or r[0] in safe]
    unarchived = len(own) - len(safe)
    if not drop:
        return {**plan, "removed_rows": 0, "kept_rows": None, "unarchived_kept": unarchived, "seconds": 0.0}
    cols = ", ".join(r[1] for r in c.execute("PRAGMA table_info(auction_observation)"))
    seq = (c.execute("SELECT seq FROM sqlite_sequence WHERE name='auction_observation'").fetchone() or [0])[0]
    ddl = c.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='auction_observation'").fetchone()[0]
    # the narrow layout (ux_obs_batch_ref) is what every database ends up with: the old wide UNIQUE goes here too
    ddl = re.sub(r"--[^\n]*", "", ddl)                 # the schema's comments mention the old UNIQUE: not a constraint
    new_ddl = re.sub(r",\s*UNIQUE\s*\(\s*source\s*,\s*market_id\s*,\s*auction_ref\s*,\s*observed_at\s*\)", "", ddl)
    new_ddl = new_ddl.replace("auction_observation", "auction_observation_new", 1)
    if "UNIQUE" in new_ddl.upper():
        raise RuntimeError("unexpected auction_observation layout; not rebuilding")
    total = c.execute("SELECT COUNT(*) FROM auction_observation").fetchone()[0]
    repo.commit()
    fk = c.execute("PRAGMA foreign_keys").fetchone()[0]
    ts = c.execute("PRAGMA temp_store").fetchone()[0]
    c.execute("PRAGMA foreign_keys = OFF")             # the copy keeps every row's batch and market as they are
    c.execute("PRAGMA temp_store = FILE")              # building the indexes sorts tens of millions of rows: on disk
    try:
        c.execute("BEGIN IMMEDIATE")
        c.execute("CREATE TEMP TABLE catch_up_drop (batch_id INTEGER PRIMARY KEY)")
        c.executemany("INSERT INTO catch_up_drop VALUES (?)", [(b,) for b in drop])
        c.execute("DROP TABLE IF EXISTS auction_observation_new")
        c.execute(new_ddl)
        kept = c.execute(f"INSERT INTO auction_observation_new ({cols}) SELECT {cols} FROM auction_observation "
                         f"WHERE batch_id NOT IN (SELECT batch_id FROM temp.catch_up_drop) ORDER BY obs_id").rowcount
        c.execute("DROP TABLE auction_observation")
        c.execute("ALTER TABLE auction_observation_new RENAME TO auction_observation")
        c.execute("UPDATE sqlite_sequence SET seq=MAX(seq, ?) WHERE name='auction_observation'", (seq,))
        c.execute("CREATE INDEX IF NOT EXISTS ix_obs_item_time ON auction_observation (market_id, item_key, observed_at)")
        c.execute("CREATE UNIQUE INDEX IF NOT EXISTS ux_obs_batch_ref ON auction_observation (batch_id, auction_ref)")
        c.execute("DROP TABLE temp.catch_up_drop")
        c.commit()
    except BaseException:
        c.rollback()
        c.execute("DROP TABLE IF EXISTS temp.catch_up_drop")
        raise
    finally:
        c.execute(f"PRAGMA foreign_keys = {'ON' if fk else 'OFF'}")
        c.execute(f"PRAGMA temp_store = {int(ts)}")
    last = repo.get_setting("maintenance") or {}
    repo.set_setting("maintenance", {**last, "at": now, "pruned_until": cuts["ref"], "full_at": now,
                                     "prov_done": True, "retention_days": retention_days(),
                                     "removed_old": total - kept, "catch_up": True})
    repo.set_setting(RAW_CHANGED, now)
    repo.commit()
    try:
        analyze(repo)                                  # fresh statistics for the new table
        repo.set_setting("db.analyzed_at", now)
    except Exception as e:  # noqa: BLE001
        log.warning("maintenance: statistics after catch-up: %s", e)
    try:
        c.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
    except sqlite3.Error as e:
        log.warning("maintenance: checkpoint after catch-up: %s", e)
    out = {**plan, "removed_rows": total - kept, "kept_rows": kept, "unarchived_kept": unarchived,
           "seconds": round(_time.time() - t0, 1)}
    log.info("maintenance: catch-up: %s", out)
    return out

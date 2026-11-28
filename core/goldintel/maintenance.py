"""Keeps the database small so every page stays fast.

- Raw listings of Blizzard houses that are not (yet) matched to one of your markets are only needed
  for matching, which compares against a scan taken within 2 hours: older ones are deleted.
- Raw listings older than RETENTION_DAYS (default 21) are deleted; Blizzard snapshots after 4 days
  (GOLDINTEL_BLIZZARD_RETENTION_DAYS): they're paired for demand when imported. Daily aggregates (price_daily) are
  kept forever, so charts, 30-day medians and trends are unaffected; demand estimates use 7 days.
Deletes run in small chunks so the dashboard keeps answering while they run.
A database backup is written before Compact and once a day (goldintel/backup.py).
"""
from __future__ import annotations

import logging
import os
import threading

from .db.repository import SQLiteRepository, now_ms
from .writer import WRITER, background

log = logging.getLogger("goldintel.maintenance")
DAY_MS = 86_400_000
PROVISIONAL_KEEP_MS = 6 * 3_600_000
EVERY_MS = 3_600_000


def retention_days() -> int:
    try:
        return max(8, int(os.environ.get("GOLDINTEL_RAW_RETENTION_DAYS", "21")))
    except ValueError:
        return 21


def blizzard_retention_days() -> int:
    try:
        return max(2, int(os.environ.get("GOLDINTEL_BLIZZARD_RETENTION_DAYS", "4")))
    except ValueError:
        return 4


def _delete_batches(repo: SQLiteRepository, where: str, params: tuple) -> int:
    """Delete the raw rows of whole import batches (uses the batch index, never a table scan)."""
    ids = [r["batch_id"] for r in repo.query(f"SELECT batch_id FROM ingest_batch WHERE {where}", params)]
    total = 0
    for i in range(0, len(ids), 50):
        chunk = ids[i:i + 50]
        with background("maintenance: prune", conn=repo.conn):   # one short turn per chunk: your saves go first
            cur = repo.conn.execute(f"DELETE FROM auction_observation WHERE batch_id IN ({','.join('?' * len(chunk))})",
                                    chunk)
            repo.commit()                               # short transactions: the dashboard keeps answering
        total += cur.rowcount
    return total


def prune(repo: SQLiteRepository, now: int | None = None, *, force: bool = False) -> dict:
    now = now or now_ms()
    last = repo.get_setting("maintenance") or {}
    if not force and now - (last.get("at") or 0) < EVERY_MS and not repo.get_setting("db.compact_requested"):
        return last
    since = last.get("pruned_until", 0) - DAY_MS       # look back a day in case batches arrived late
    keep_days = retention_days()
    cutoff = now - keep_days * DAY_MS
    removed_prov = _delete_batches(
        repo, "market_id IN (SELECT market_id FROM market WHERE provisional=1) AND observed_at < ? "
              "AND observed_at >= ?", (now - PROVISIONAL_KEEP_MS, since if last.get("prov_done") else 0))
    removed_old = _delete_batches(repo, "observed_at < ? AND observed_at >= ?", (cutoff, max(0, since - keep_days * DAY_MS)))
    # Blizzard snapshots are only needed raw to pair them for demand (done at import) and for a
    # few days of re-rollups: an hour of a big house is ~250k rows
    bz_cut = now - blizzard_retention_days() * DAY_MS
    removed_old += _delete_batches(repo, "source='blizzard_api' AND observed_at < ? AND observed_at >= ?",
                                   (bz_cut, max(0, since - keep_days * DAY_MS)))
    today = int(now // DAY_MS)
    _tail_prune(repo, today)
    out = {"at": now, "removed_provisional": removed_prov, "removed_old": removed_old, "retention_days": keep_days,
           "pruned_until": now, "prov_done": True}
    if removed_prov or removed_old:
        log.info("maintenance: %s", out)
    # Query statistics: without them SQLite guesses which index to use and some pages read far more
    # than they need. Full stats weekly (a few seconds, sampled), PRAGMA optimize in between.
    last_an = repo.get_setting("db.analyzed_at") or 0
    try:
        with background("maintenance: statistics", conn=repo.conn):
            if now - last_an > 7 * DAY_MS or not _has_stats(repo):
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


def _set_if_changed(repo, key: str, value) -> None:
    if repo.get_setting(key) != value:
        repo.set_setting(key, value)


def _tail_prune(repo: SQLiteRepository, today: int) -> None:
    """The small derived tables, in one short write turn."""
    with background("maintenance: derived tables", conn=repo.conn):
        _tail_prune_rows(repo, today)


def _tail_prune_rows(repo: SQLiteRepository, today: int) -> None:
    repo.conn.execute("DELETE FROM demand_daily")             # demand v1 tables: no longer used
    repo.conn.execute("DELETE FROM demand_repo_daily")
    # houses you don't trade on: the shared data re-supplies 30 days whenever one gets matched
    repo.conn.execute("DELETE FROM price_daily WHERE day < ? AND market_id IN (SELECT market_id FROM market WHERE provisional=1)",
                      (today - 35,))
    repo.conn.execute("DELETE FROM demand2_daily WHERE day < ?", (today - 30,))
    repo.conn.execute("DELETE FROM supply_flow_daily WHERE day < ?", (today - 30,))      # market/flow.py
    try:
        from .market.hours import prune as prune_hours
        prune_hours(repo, today)                                                         # market/hours.py
    except Exception as e:  # noqa: BLE001
        log.warning("maintenance: hourly rollups: %s", e)
    repo.conn.commit()


def _has_stats(repo: SQLiteRepository) -> bool:
    try:
        return bool(repo.conn.execute("SELECT 1 FROM sqlite_stat1 LIMIT 1").fetchone())
    except Exception:  # noqa: BLE001 - no sqlite_stat1 table yet
        return False


def analyze(repo: SQLiteRepository) -> float:
    """Collect query statistics (sampled: seconds even on a big database)."""
    import time as _t
    t = _t.monotonic()
    repo.commit()
    repo.conn.execute("PRAGMA analysis_limit = 1000")
    repo.conn.execute("ANALYZE")
    repo.conn.commit()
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
            t = _t.monotonic()
            with background("compact: vacuum", conn=repo.conn):
                repo.conn.execute("VACUUM")
                repo.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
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
    def __init__(self, db_path: str, every_s: float = 3600, first_delay_s: float = 120) -> None:
        self.db_path, self.every_s, self.first_delay_s = db_path, every_s, first_delay_s
        self._wake = threading.Event()

    def trigger(self) -> None:
        self._wake.set()

    def start(self) -> threading.Thread:
        from . import supervisor

        def once() -> None:
            repo = SQLiteRepository(self.db_path)
            try:
                prune(repo)
                try:
                    from .backup import maybe_daily
                    maybe_daily(self.db_path, repo)          # GI-020: one backup a day (online, rotating)
                except Exception as e:  # noqa: BLE001
                    log.error("daily backup failed: %s", e)
            finally:
                repo.close()

        def loop(w: "supervisor.Worker") -> None:
            self._wake.wait(self.first_delay_s)
            while True:
                self._wake.clear()
                w.run(once)                               # never kills the server; failures back off
                self._wake.wait(w.wait_s(self.every_s))

        return supervisor.spawn("maintenance", loop)

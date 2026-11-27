"""Keeps the database small so every page stays fast.

- Raw listings of Blizzard houses that are not (yet) matched to one of your markets are only needed
  for matching, which compares against a scan taken within 2 hours: older ones are deleted.
- Raw listings older than RETENTION_DAYS (default 21) are deleted; Blizzard snapshots after 4 days
  (GOLDINTEL_BLIZZARD_RETENTION_DAYS): they're paired for demand when imported. Daily aggregates (price_daily) are
  kept forever, so charts, 30-day medians and trends are unaffected; demand estimates use 7 days.
Deletes run in small chunks so the dashboard keeps answering while they run.
"""
from __future__ import annotations

import logging
import os
import threading

from .db.repository import SQLiteRepository, now_ms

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
        cur = repo.conn.execute(f"DELETE FROM auction_observation WHERE batch_id IN ({','.join('?' * len(chunk))})",
                                chunk)
        repo.commit()                                   # short transactions: the dashboard keeps answering
        total += cur.rowcount
    return total


def prune(repo: SQLiteRepository, now: int | None = None, *, force: bool = False) -> dict:
    now = now or now_ms()
    last = repo.get_setting("maintenance") or {}
    if not force and now - (last.get("at") or 0) < EVERY_MS:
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
    repo.conn.execute("DELETE FROM demand_daily")             # demand v1 tables: no longer used
    repo.conn.execute("DELETE FROM demand_repo_daily")
    # houses you don't trade on: the shared data re-supplies 30 days whenever one gets matched
    repo.conn.execute("DELETE FROM price_daily WHERE day < ? AND market_id IN (SELECT market_id FROM market WHERE provisional=1)",
                      (today - 35,))
    repo.conn.execute("DELETE FROM demand2_daily WHERE day < ?", (today - 30,))
    repo.conn.execute("DELETE FROM supply_flow_daily WHERE day < ?", (today - 30,))      # market/flow.py
    repo.conn.commit()
    out = {"at": now, "removed_provisional": removed_prov, "removed_old": removed_old, "retention_days": keep_days,
           "pruned_until": now, "prov_done": True}
    if removed_prov or removed_old:
        repo.conn.execute("PRAGMA optimize")
        log.info("maintenance: %s", out)
    # The one-off rebuild locks the database for minutes on a big one (imports and update checks fail
    # meanwhile), so it runs only when you start it in Settings → Compact database.
    if repo.get_setting("db.compact_requested"):
        repo.set_setting("db.compact_requested", False)
        repo.commit()
        idx = compact_observation_index(repo)
        if idx:
            out["observation_index"] = idx
            repo.set_setting("db.compact_result", {**idx, "at": now})
    repo.set_setting("maintenance", out)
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
        def loop() -> None:
            self._wake.wait(self.first_delay_s)
            while True:
                self._wake.clear()
                repo = SQLiteRepository(self.db_path)
                try:
                    prune(repo)
                except Exception as e:  # noqa: BLE001 - never kill the server
                    log.error("maintenance failed: %s", e)
                finally:
                    repo.close()
                self._wake.wait(self.every_s)

        t = threading.Thread(target=loop, name="goldintel-maintenance", daemon=True)
        t.start()
        return t

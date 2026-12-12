"""Background history backfill from auctionhouse.fyi.

For each market you trade in that auctionhouse.fyi also covers, fetch 7 days of daily history and
the latest observed price for the items you have seen, busiest first. Paced under the anonymous
limit (60 requests/minute per their docs); honours 429 Retry-After. Your own scans always take
priority for a given day; auctionhouse.fyi fills only the days you don't have.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from typing import Callable

from ..db.repository import SQLiteRepository, now_ms
from ..markets import Market
from .http import HttpClient, HttpError, RateLimited

log = logging.getLogger("goldintel.backfill")
REFETCH_AFTER_MS = 6 * 3_600_000      # their public data is hourly with 7 days of history
EMPTY_REFETCH_MS = 3 * 86_400_000     # an item they had nothing for (or errored on): ask again in 3 days
SPARSE_DAYS_PER_ITEM = 1.5            # below this, a run is mostly wasted: next run in a day, not an hour
DEFAULT_SPACING_S = 1.25              # ~48 requests/minute, under the 60/minute anonymous limit
DEFAULT_BUDGET = 300                  # items per run
SETTING = "ahfyi_backfill"


def ahfyi_market(m: Market) -> str | None:
    """auctionhouse.fyi market id for one of ours, or None if they don't cover it."""
    if m.ruleset in ("normal", "pvp", "rp") and m.faction in ("alliance", "horde") and not m.provisional:
        return f"forever.{m.ruleset}.{m.faction}.{m.region}"
    return None


def candidates(repo: SQLiteRepository, market_id: str, now: int, limit: int) -> list[int]:
    """Plain (non-variant) items seen in this market in the last 3 days, busiest first, that
    haven't been fetched recently. From the daily rollups (units listed x snapshots a day, days with a scan
    of yours or the shared data), not the raw listings: GB-154, reading every raw row of the house took 1.7 s
    per market and run."""
    rows = repo.query(
        """SELECT CAST(p.item_key AS INTEGER) item_id, SUM(p.units_listed * p.snapshots) units FROM price_daily p
           LEFT JOIN external_fetch f ON f.source='ahfyi' AND f.market_id=p.market_id AND f.item_key=p.item_key
           WHERE p.market_id=? AND p.day>=? AND instr(p.item_key, '|')=0 AND p.item_key GLOB '[0-9]*'
             AND p.sources<>'ahfyi'
             AND (f.fetched_at IS NULL OR f.fetched_at < CASE WHEN f.status='ok' THEN ? ELSE ? END)
           GROUP BY p.item_key ORDER BY units DESC, item_id LIMIT ?""",
        (market_id, (now - 3 * 86_400_000) // 86_400_000, now - REFETCH_AFTER_MS, now - EMPTY_REFETCH_MS, limit))
    return [r["item_id"] for r in rows]


def run_backfill(db_path: str, *, http: HttpClient | None = None, budget: int = DEFAULT_BUDGET,
                 spacing_s: float = DEFAULT_SPACING_S, sleep: Callable[[float], None] = time.sleep,
                 clock: Callable[[], int] = now_ms) -> dict:
    from ..services import Services
    from .community import fetch_ahfyi_item
    http = http or HttpClient(timeout=30, retries=1, sleep=sleep, max_wait_s=90)
    repo = SQLiteRepository(db_path)
    status = {"state": "running", "started_at": clock(), "done": 0, "total": 0, "days": 0, "errors": 0,
              "markets": [], "source": "auctionhouse.fyi"}
    try:
        markets = [m for m in (repo.get_market(r["market_id"]) for r in repo.query("SELECT market_id FROM market"))
                   if m and ahfyi_market(m)]
        work = [(m, ahfyi_market(m), i) for m in markets
                for i in candidates(repo, m.market_id, clock(), budget)][:budget]
        status["total"], status["markets"] = len(work), [m.market_id for m in markets]
        repo.set_setting(SETTING, status)
        batches: list[int] = []
        for n, (m, ext, item_id) in enumerate(work, 1):
            try:
                res = fetch_ahfyi_item(repo, http, ext, item_id, now=clock())
                status["days"] += res["days"]
                if res["observation"] is not None and res["observation"].batch_id:
                    batches.append(res["observation"].batch_id)
            except RateLimited as e:
                log.warning("auctionhouse.fyi rate limit; pausing %ss", e.retry_after_s)
                status["state"] = "paused (rate limited)"
                repo.set_setting(SETTING, status)
                sleep(min(e.retry_after_s, 300))
                status["state"] = "running"
            except (HttpError, OSError, ValueError) as e:
                status["errors"] += 1
                repo.conn.execute("INSERT OR REPLACE INTO external_fetch VALUES (?,?,?,?,?)",
                                  ("ahfyi", m.market_id, str(item_id), clock(), "error"))
                repo.commit()          # never hold the write lock across the pause and the next download
                if status["errors"] >= 20 and status["errors"] > n // 2:
                    status["state"] = "stopped (too many errors)"
                    status["last_error"] = str(e)
                    break
            status["done"] = n
            if n % 10 == 0:
                repo.set_setting(SETTING, status)
            sleep(spacing_s)
        if batches:
            Services(repo, clock).refresh_rollups(batch_ids=batches)
        if status["state"] == "running":
            status["state"] = "idle"
        status["finished_at"] = clock()
        repo.set_setting(SETTING, status)
        return status
    finally:
        repo.close()


class BackfillWorker:
    """Runs a backfill shortly after start and then every `every_s` seconds."""

    def __init__(self, db_path: str, every_s: float = 3600, first_delay_s: float = 20) -> None:
        self.db_path, self.every_s, self.first_delay_s = db_path, every_s, first_delay_s
        self._wake = threading.Event()
        self._lock = threading.Lock()
        self.thread: threading.Thread | None = None

    def trigger(self) -> None:
        self._wake.set()

    def start(self) -> threading.Thread:
        from .. import supervisor

        def once() -> float:
            from ..writer import catching_up
            if catching_up():                            # optional: your own data first
                log.info("backfill: waiting, the app is catching up on new data")
                return 600.0
            with self._lock:
                st = run_backfill(self.db_path)
            log.info("backfill: %s/%s items, %s days", st["done"], st["total"], st["days"])
            return next_wait(st, self.every_s)

        def loop(w: "supervisor.Worker") -> None:
            self._wake.wait(self.first_delay_s)
            while True:
                self._wake.clear()
                ok, wait = w.run(once)                   # never kills the server; failures back off
                w.sleep(wait if ok else self.every_s, self._wake)

        self.thread = supervisor.spawn("backfill", loop)
        return self.thread


def next_wait(status: dict, every_s: float) -> float:
    """auctionhouse.fyi covers Forever thinly (often 0-1 days per item): when a run brings back little,
    wait a day instead of an hour, so the app isn't making hundreds of near-empty requests hourly."""
    done = status.get("done") or 0
    if done >= 20 and (status.get("days") or 0) / done < SPARSE_DAYS_PER_ITEM:
        return max(every_s, 86_400)
    return every_s


def enabled() -> bool:
    return os.environ.get("GOLDINTEL_AHFYI_BACKFILL", "1") != "0"

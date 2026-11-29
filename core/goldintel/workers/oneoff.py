"""One-off jobs started in the background at start (moved from api/server.py, GI-057): the
(batch_id, auction_ref) index on old databases, the variant re-key after an update, and the demand /
supply-flow / hour-of-day backfills."""
from __future__ import annotations

import logging
import time

from ..db.repository import SQLiteRepository
from . import cache_changed

log = logging.getLogger("goldintel.api")


def _batch_ref_index(db_path: str) -> None:
    """One-off at start (GI-019): an old-layout database without the (batch_id, auction_ref) index gets
    it now, in the background, so calibration and history matching probe instead of scanning."""
    try:
        repo = SQLiteRepository(db_path)
    except Exception as e:  # noqa: BLE001 - tried again at the next start
        log.warning("observation index: %s", e)
        return
    try:
        if repo.has_batch_ref_index():
            return
        from ..writer import background
        log.info("observation index: adding (batch_id, auction_ref) to the raw listings (old layout; one-off)")
        with background("observation index"):
            res = repo.ensure_batch_ref_index()
        log.info("observation index: %s", res)
    except Exception as e:  # noqa: BLE001
        log.warning("observation index not built: %s", e)
    finally:
        repo.close()


def _rekey_variants(db_path: str) -> None:
    """One-off after updating (GI-033): listings stored under the old per-auction variant keys move to the
    canonical keys, after a backup, in background write slices (ingest/variants.auto_rekey). Not done
    (no backup possible) -> tried again at the next start."""
    from ..ingest.variants import auto_rekey
    from ..writer import background
    time.sleep(20)                       # after the start-up work (index, backfills) has had its turn
    try:
        repo = SQLiteRepository(db_path)
    except Exception as e:  # noqa: BLE001 - tried again at the next start
        log.warning("variant re-key skipped: %s", e)
        return
    try:
        res = auto_rekey(db_path, repo, turn=lambda what: background(what, conn=repo.conn))
        if res["state"] in ("done", "waiting"):
            log.info("variant re-key: %s", res)
    except Exception as e:  # noqa: BLE001 - leaves the stamp unset: tried again at the next start
        log.warning("variant re-key failed: %s", e)
    finally:
        repo.close()


def _demand_backfill(db_path: str) -> None:
    """One-off after updating: pair Blizzard snapshots imported before demand was pre-computed."""
    from ..market.demand import backfill
    try:
        repo = SQLiteRepository(db_path)
    except Exception as e:  # noqa: BLE001 - one-off; tried again at the next start
        log.warning("demand backfill skipped: %s", e)
        return
    try:
        t = time.monotonic()
        n = backfill(repo)
        if n:
            log.info("demand: paired %s older snapshots in %.1fs", n, time.monotonic() - t)
            cache_changed()
        from ..market.flow import backfill as flow_backfill
        t = time.monotonic()
        if flow_backfill(repo):
            log.info("supply flow: paired older snapshots in %.1fs", time.monotonic() - t)
            cache_changed()
    except Exception as e:  # noqa: BLE001
        log.warning("demand backfill failed: %s", e)
    finally:
        repo.close()
    _hours_backfill(db_path)


def _hours_backfill(db_path: str) -> None:
    """One-off after updating: fold the raw Blizzard snapshots still kept into price_hourly (market/hours.py)."""
    from ..market.hours import backfill
    try:
        repo = SQLiteRepository(db_path)
    except Exception as e:  # noqa: BLE001 - one-off; tried again at the next start
        log.warning("hour-of-day backfill skipped: %s", e)
        return
    try:
        t = time.monotonic()
        r = backfill(repo)
        if r["snapshots"] or r["pairs"]:
            log.info("hour-of-day: %s snapshots, %s pairs in %.1fs", r["snapshots"], r["pairs"], time.monotonic() - t)
            cache_changed()
    except Exception as e:  # noqa: BLE001
        log.warning("hour-of-day backfill failed: %s", e)
    finally:
        repo.close()

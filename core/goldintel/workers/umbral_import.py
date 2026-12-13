"""The Umbral Market price import (sources/umbral_market.py explains the mode): ingest, roll the day up, keep only
the newest snapshots. Registered with umbral_market at start, so the source module needs no ingest import."""
from __future__ import annotations

from typing import Any

from ..db.repository import SQLiteRepository
from ..ingest.service import IngestService
from ..services import Services
from ..sources import umbral_market


def import_house(repo: SQLiteRepository, doc: Any, market_id: str, observed_at: int, now: int) -> dict:
    """Store one house's summary snapshot (this computer only), roll its day up, and drop all but the newest
    KEEP_BATCHES summary snapshots of that market. Returns {batch_id, accepted, rejected, duplicate, report}."""
    raw, rep = umbral_market.normalise(doc)
    res = IngestService(repo, clock=lambda: now).import_bytes(
        umbral_market.SOURCE, raw, market_id=market_id, observed_at=observed_at, complete=True, scope="all",
        note="Umbral Market house summary (modelled depth)")
    out = {"batch_id": res.batch_id, "accepted": res.accepted, "rejected": res.rejected,
           "duplicate": res.duplicate_batch, "report": rep}
    if res.batch_id and not res.duplicate_batch:
        Services(repo, lambda: now).refresh_rollups(batch_ids=[res.batch_id])
        out["dropped"] = umbral_market.drop_old(repo, market_id)
    return out


def install() -> None:
    umbral_market.IMPORTER[:] = [import_house]

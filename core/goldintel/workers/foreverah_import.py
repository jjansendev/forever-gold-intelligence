"""The Forever AH price import (sources/forever_ah.py explains the mode): ingest a house's hourly market list as its
snapshot, roll the day up, keep only the newest raw snapshots. Registered with forever_ah at start, so the source
module needs no ingest import."""
from __future__ import annotations

from ..db.repository import SQLiteRepository
from ..ingest.service import IngestService
from ..services import Services
from ..sources import forever_ah


def import_snapshot(repo: SQLiteRepository, market_id: str, got: dict, now: int) -> dict:
    raw, rep = forever_ah.summary_doc(got["rows"])
    res = IngestService(repo, clock=lambda: now).import_bytes(
        forever_ah.SOURCE, raw, market_id=market_id, observed_at=got["snapshot_at"] or now,
        complete=bool(got["complete"]), scope="all" if got["complete"] else "item-list",
        note="Forever AH market list (modelled depth)")
    out = {"batch_id": res.batch_id, "accepted": res.accepted, "rejected": res.rejected,
           "duplicate": res.duplicate_batch, "report": rep}
    if res.batch_id and not res.duplicate_batch:
        Services(repo, lambda: now).refresh_rollups(batch_ids=[res.batch_id])
        out["dropped"] = forever_ah.drop_old(repo, market_id)
    return out


def install() -> None:
    forever_ah.IMPORTER[:] = [import_snapshot]

"""Snapshot pairing after an import's commit (moved from writer.py, GI-057: the writer queue is
infrastructure the DB layer uses; this job is market logic that runs on the writer's job thread)."""
from __future__ import annotations

import logging
import threading

from .. import writer as _writer          # looked up at call time, as when this lived in writer.py

log = logging.getLogger("goldintel.writer")


# ── snapshot pairing after the import's commit ─────────────────────────────────
_PAIRING: set = set()
_PAIRING_LOCK = threading.Lock()


def defer_snapshot_pairing(repo, batch_id: int) -> bool:
    """Hour-of-day folding, demand and supply-flow pairing of a stored snapshot (market/hours.py,
    demand.py, flow.py; ~2 s for a 100k-listing snapshot) as a post-commit job instead of on the
    importing thread. Only when the app's job thread runs for this database and the caller has no
    transaction of its own open (inside one, the batch isn't visible to the job yet). False: do it
    inline. A snapshot whose job never ran (the app stopped) is paired by the start-up backfill."""
    path = getattr(repo, "path", None)
    if not (_writer.JOBS.running() and path and path != ":memory:" and path == _writer.JOBS.db_path) or repo.conn.in_transaction:
        return False
    with _PAIRING_LOCK:
        _PAIRING.add(int(batch_id))
    _writer.JOBS.submit("snapshot pairing", _pair_pending)
    return True


def _pair_pending(repo) -> None:
    from .demand import record_pair
    from .flow import record_flow
    from .hours import record_batch
    with _PAIRING_LOCK:
        ids = sorted(_PAIRING)
        _PAIRING.clear()
    if not ids:
        return
    q = ",".join("?" * len(ids))
    order = [r["batch_id"] for r in repo.query(f"SELECT batch_id FROM ingest_batch WHERE batch_id IN ({q}) "
                                               f"ORDER BY observed_at, batch_id", ids)]
    for bid in order:                    # oldest first: each snapshot pairs with the one before it
        try:
            with _writer.background("snapshot pairing", conn=repo.conn):
                record_batch(repo, bid)
                record_pair(repo, bid)
                record_flow(repo, bid)
                if repo.conn.in_transaction:
                    repo.conn.commit()
        except Exception as e:  # noqa: BLE001 - the start-up backfill pairs it later
            log.warning("pairing snapshot %s: %s", bid, e)
            if repo.conn.in_transaction:
                repo.conn.rollback()

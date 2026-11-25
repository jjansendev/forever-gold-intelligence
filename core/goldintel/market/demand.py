"""Pre-computed demand from Blizzard snapshots.

Demand used to be worked out per item on every page load by re-reading a week of hourly snapshots
(hundreds of thousands of rows for a busy item). Instead, each new Blizzard snapshot is compared
once, at import, with the previous complete snapshot of the same house and scope:

  removed  = units of auctions present before and gone now that had >= 12 h left (LONG/VERY_LONG):
             sold OR cancelled, so an upper bound on sales (same rule as before)
  span     = the time between the two snapshots, for every item listed in either of them

and added to demand_daily(market, item, day). estimate_demand() then sums a few small rows.

A snapshot that arrives out of order (its successor was already paired with its predecessor) is
skipped rather than double-counted.
"""
from __future__ import annotations

import logging
from collections import defaultdict

from ..db.repository import SQLiteRepository
from .history import epoch_day

log = logging.getLogger("goldintel.demand")
MAX_PAIR_GAP_MS = 48 * 3_600_000
EARLY = ("LONG", "VERY_LONG")


def record_pair(repo: SQLiteRepository, batch_id: int) -> str:
    """Compare a Blizzard batch with its predecessor and add the result to demand_daily.
    Idempotent: a batch is processed once (ingest_batch.demand_prev records the outcome)."""
    b = repo.one("SELECT batch_id, market_id, source, scope, observed_at, complete, demand_prev "
                 "FROM ingest_batch WHERE batch_id=?", (batch_id,))
    if b is None or b["demand_prev"] is not None:
        return "done"
    if b["source"] != "blizzard_api" or not b["complete"]:
        return _mark(repo, batch_id, -1, "not a complete Blizzard snapshot")
    sel = ("SELECT batch_id, observed_at, demand_prev FROM ingest_batch WHERE market_id=? AND source='blizzard_api' "
           "AND scope=? AND complete=1 AND status='ok' AND batch_id<>? AND observed_at {op} ? ORDER BY observed_at {o} LIMIT 1")
    args = (b["market_id"], b["scope"], batch_id, b["observed_at"])
    a = repo.one(sel.format(op="<", o="DESC"), args)
    nxt = repo.one(sel.format(op=">", o="ASC"), args)
    if a is None:
        return _mark(repo, batch_id, -1, "first snapshot")
    if nxt is not None and nxt["demand_prev"] == a["batch_id"]:
        return _mark(repo, batch_id, -1, "arrived out of order")
    gap = b["observed_at"] - a["observed_at"]
    if gap <= 0 or gap > MAX_PAIR_GAP_MS:
        return _mark(repo, batch_id, -1, "gap too long")
    after = {r["auction_ref"] for r in repo.query("SELECT auction_ref FROM auction_observation WHERE batch_id=?", (batch_id,))}
    items_after = {r["item_key"] for r in repo.query(
        "SELECT DISTINCT item_key FROM auction_observation WHERE batch_id=?", (batch_id,))}
    removed: dict[str, int] = defaultdict(int)
    for r in repo.query("SELECT auction_ref, item_key, quantity, time_left FROM auction_observation WHERE batch_id=?",
                        (a["batch_id"],)):
        removed[r["item_key"]] += 0
        if r["auction_ref"] not in after and r["time_left"] in EARLY:
            removed[r["item_key"]] += r["quantity"]
    for k in items_after:
        removed.setdefault(k, 0)
    day = epoch_day(b["observed_at"])
    repo.conn.executemany(
        """INSERT INTO demand_daily (market_id, item_key, day, removed_units, span_ms, pairs) VALUES (?,?,?,?,?,1)
           ON CONFLICT(market_id, item_key, day) DO UPDATE SET removed_units=removed_units+excluded.removed_units,
             span_ms=span_ms+excluded.span_ms, pairs=pairs+1""",
        [(b["market_id"], k, day, n, gap) for k, n in removed.items()])
    return _mark(repo, batch_id, a["batch_id"], "paired")


def _mark(repo: SQLiteRepository, batch_id: int, prev: int, outcome: str) -> str:
    repo.conn.execute("UPDATE ingest_batch SET demand_prev=? WHERE batch_id=?", (prev, batch_id))
    repo.conn.commit()
    return outcome


def backfill(repo: SQLiteRepository, limit: int | None = None) -> int:
    """Process Blizzard batches imported before demand was pre-computed (oldest first)."""
    q = ("SELECT batch_id FROM ingest_batch WHERE demand_prev IS NULL AND source='blizzard_api' "
         "ORDER BY observed_at" + (f" LIMIT {int(limit)}" if limit else ""))
    ids = [r["batch_id"] for r in repo.query(q)]
    for i in ids:
        record_pair(repo, i)
    # Non-Blizzard batches never need pairing; mark them so the "pending" check stays cheap.
    repo.conn.execute("UPDATE ingest_batch SET demand_prev=-1 WHERE demand_prev IS NULL AND source<>'blizzard_api'")
    repo.conn.commit()
    return len(ids)


def pending(repo: SQLiteRepository, market_id: str, since: int) -> bool:
    return repo.one("SELECT 1 FROM ingest_batch WHERE market_id=? AND source='blizzard_api' AND demand_prev IS NULL "
                    "AND observed_at>=? LIMIT 1", (market_id, since)) is not None


def summed(repo: SQLiteRepository, market_id: str, item_key: str, day_from: int, day_to: int) -> dict | None:
    """Per day, this computer's own pairs or the data repo's, whichever covers more of the day."""
    r = repo.one(
        """SELECT SUM(removed_units) removed, SUM(span_ms) span, SUM(pairs) pairs FROM (
             SELECT removed_units, span_ms, pairs,
                    ROW_NUMBER() OVER (PARTITION BY day ORDER BY pairs DESC, own DESC) rn FROM (
               SELECT day, removed_units, span_ms, pairs, 1 own FROM demand_daily
                 WHERE market_id=? AND item_key=? AND day BETWEEN ? AND ?
               UNION ALL
               SELECT day, removed_units, span_ms, pairs, 0 own FROM demand_repo_daily
                 WHERE market_id=? AND item_key=? AND day BETWEEN ? AND ?))
           WHERE rn=1""", (market_id, item_key, day_from, day_to) * 2)
    return dict(r) if r and r["pairs"] else None

"""Match Blizzard's numbered auction houses to your markets using your own scans.

Blizzard's Forever API lists 15 houses (5 Alliance, 5 Horde, 5 Blackwater) and every ruleset
returns all of them, so the API alone can't say which house is "US PvP Horde". A Blizzard
snapshot of the same house as your in-game scan shares most exact listings
(item, stack size, unit price); a different house shares almost none. A house is matched only
when its overlap is high and clearly beats every other house of that faction.
"""
from __future__ import annotations

import logging

from ..db.repository import SQLiteRepository, now_ms

log = logging.getLogger("goldintel.house_match")
WINDOW_MS = 2 * 3_600_000      # Blizzard snapshot within 2h of your scan
MIN_OVERLAP = 0.30             # share of the smaller listing set found in the other
MIN_MARGIN = 3.0               # best must beat the runner-up by this factor
MIN_LISTINGS = 200             # need a reasonably complete scan to judge


def _listing_set(repo: SQLiteRepository, batch_ids: list[int]) -> set[tuple]:
    if not batch_ids:
        return set()
    q = ",".join("?" * len(batch_ids))
    return {(r["item_key"], r["quantity"], r["unit_buyout"]) for r in repo.query(
        f"SELECT item_key, quantity, unit_buyout FROM auction_observation WHERE batch_id IN ({q}) "
        f"AND unit_buyout IS NOT NULL", batch_ids)}


def _nearest_batches(repo: SQLiteRepository, market_id: str, source: str, at: int) -> list[int]:
    """Batch ids of the source's snapshot closest to `at` (items + commodities taken together)."""
    r = repo.one(f"SELECT observed_at FROM ingest_batch WHERE market_id=? AND source=? AND ABS(observed_at-?)<=? "
                 f"ORDER BY ABS(observed_at-?) LIMIT 1", (market_id, source, at, WINDOW_MS, at))
    if not r:
        return []
    return [b["batch_id"] for b in repo.query(
        "SELECT batch_id FROM ingest_batch WHERE market_id=? AND source=? AND ABS(observed_at-?)<=600000",
        (market_id, source, r["observed_at"]))]


def merge_house(repo: SQLiteRepository, house_market: str, target_market: str) -> int:
    """Re-home a provisional Blizzard house's data into the matched market."""
    with repo.conn:
        # a listing the target already has (same source, time and auction): keep the target's copy
        repo.conn.execute("""DELETE FROM auction_observation WHERE obs_id IN (
            SELECT o.obs_id FROM ingest_batch hb
            JOIN ingest_batch tb ON tb.market_id=? AND tb.source=hb.source AND tb.observed_at=hb.observed_at
            JOIN auction_observation o ON o.batch_id=hb.batch_id
            JOIN auction_observation t ON t.batch_id=tb.batch_id AND t.auction_ref=o.auction_ref
            WHERE hb.market_id=?)""", (target_market, house_market))
        repo.conn.execute("UPDATE OR IGNORE auction_observation SET market_id=? WHERE market_id=?", (target_market, house_market))
        repo.conn.execute("DELETE FROM auction_observation WHERE market_id=?", (house_market,))
        n = repo.conn.execute("UPDATE ingest_batch SET market_id=? WHERE market_id=?", (target_market, house_market)).rowcount
        # keep the house's history (30 days from the shared data): the target's own days win
        cols = [r["name"] for r in repo.conn.execute("PRAGMA table_info(price_daily)").fetchall() if r["name"] != "market_id"]
        repo.conn.execute(f"INSERT OR IGNORE INTO price_daily (market_id, {', '.join(cols)}) "
                          f"SELECT ?, {', '.join(cols)} FROM price_daily WHERE market_id=?", (target_market, house_market))
        repo.conn.execute("DELETE FROM price_daily WHERE market_id=?", (house_market,))
        repo.conn.execute("UPDATE OR IGNORE demand2_daily SET market_id=? WHERE market_id=?", (target_market, house_market))
        repo.conn.execute("DELETE FROM demand2_daily WHERE market_id=?", (house_market,))
        repo.conn.execute("UPDATE OR IGNORE price_hourly SET market_id=? WHERE market_id=?", (target_market, house_market))
        repo.conn.execute("DELETE FROM price_hourly WHERE market_id=?", (house_market,))
        repo.conn.execute("UPDATE market_alias SET market_id=?, verified=1 WHERE market_id=?", (target_market, house_market))
        for t in ("external_daily", "external_fetch", "watchlist", "price_alert", "portfolio_position", "data_quality_issue"):
            repo.conn.execute(f"UPDATE OR IGNORE {t} SET market_id=? WHERE market_id=?", (target_market, house_market))
            # what's left conflicted with a row the target already has (same key): the target's row wins;
            # left behind it would point at a market that no longer exists (GI-090)
            left = repo.conn.execute(f"DELETE FROM {t} WHERE market_id=?", (house_market,)).rowcount
            if left:
                log.info("merge %s -> %s: %d %s row(s) already in the target, kept the target's", house_market,
                         target_market, left, t)
        # a character whose home was the provisional house (the reference would block deleting it)
        repo.conn.execute("UPDATE character SET home_market_id=? WHERE home_market_id=?", (target_market, house_market))
        repo.conn.execute("DELETE FROM market WHERE market_id=?", (house_market,))
    return n


def match_houses(repo: SQLiteRepository, now: int | None = None) -> list[dict]:
    """Try to match every unmatched provisional house; merge clear matches. Returns a report."""
    from ..services import Services
    now = now or now_ms()
    houses = [m for m in (repo.get_market(r["market_id"]) for r in
                          repo.query("SELECT market_id FROM market WHERE provisional=1")) if m]
    targets = [m for m in (repo.get_market(r["market_id"]) for r in
                           repo.query("SELECT DISTINCT market_id FROM ingest_batch WHERE source='addon' AND complete=1")) if m
               and not m.provisional]
    report = []
    for t in targets:
        scan = repo.one("SELECT observed_at FROM ingest_batch WHERE market_id=? AND source='addon' AND complete=1 "
                        "ORDER BY observed_at DESC LIMIT 1", (t.market_id,))
        mine = _listing_set(repo, [b["batch_id"] for b in repo.query(
            "SELECT batch_id FROM ingest_batch WHERE market_id=? AND source='addon' AND observed_at=?",
            (t.market_id, scan["observed_at"]))])
        if len(mine) < MIN_LISTINGS:
            report.append({"market": t.market_id, "result": "scan too small to match", "listings": len(mine)})
            continue
        scores = []
        for h in houses:
            if h.faction != t.faction:
                continue
            theirs = _listing_set(repo, _nearest_batches(repo, h.market_id, "blizzard_api", scan["observed_at"]))
            if not theirs:
                continue
            overlap = len(mine & theirs) / min(len(mine), len(theirs))
            scores.append((overlap, h))
        scores.sort(key=lambda x: -x[0])
        entry = {"market": t.market_id, "candidates": [{"house": h.market_id, "overlap": round(o, 3)} for o, h in scores]}
        if not scores:
            entry["result"] = "no Blizzard snapshot within 2h of your latest scan"
        elif scores[0][0] >= MIN_OVERLAP and (len(scores) == 1 or scores[0][0] >= MIN_MARGIN * max(scores[1][0], 0.01)):
            best = scores[0][1]
            merge_house(repo, best.market_id, t.market_id)
            houses = [h for h in houses if h.market_id != best.market_id]
            entry["result"] = f"matched {best.market_id} -> {t.market_id}"
            repo.add_quality_issue("house_matched", f"{best.market_id} merged into {t.market_id} "
                                                    f"(overlap {scores[0][0]:.2f})", t.market_id)
            log.info(entry["result"])
        else:
            entry["result"] = "no clear match yet"
        report.append(entry)
    matched = [e["market"] for e in report if str(e.get("result", "")).startswith("matched")]
    if matched:
        svc = Services(repo, lambda: now)
        for mk in matched:                    # rebuild the merged market's aggregates only
            rows = repo.query("SELECT DISTINCT item_key, observed_at / 86400000 AS day FROM auction_observation "
                              "WHERE market_id=? AND observed_at >= ?", (mk, now - 31 * 86_400_000))
            for r in rows:
                svc.h.rollup_day(mk, r["item_key"], int(r["day"]))
        repo.commit()
        repo.set_setting("rollup_version", now)
    repo.set_setting("house_match", {"at": now, "report": report})
    return report

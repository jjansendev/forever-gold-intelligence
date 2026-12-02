"""Disenchants of units the Flip or the Craft Tracker holds (disenchanting/tracker.py explains the rules).

Kept apart from tracker.py, which reads the Flip and Craft Trackers: the trackers read this module, so it
imports neither of them (no import cycle).
"""
from __future__ import annotations

import logging

log = logging.getLogger("goldintel.disenchanting")


# ── who owns a disenchanted unit: the Craft or the Flip Tracker ─────────────
def _owners(repo, events: list[dict]) -> dict[int, str]:
    """de_id -> 'craft' when you had crafted that item before the disenchant (a recipe of yours makes it),
    else 'flip' when you had bought it on the AH before; others are in neither tracker."""
    ids = sorted({e["item_id"] for e in events if e.get("item_id")})
    if not ids:
        return {}
    q = ",".join("?" * len(ids))
    crafted = {r["item_id"]: r["t"] for r in repo.query(
        f"SELECT o.item_id, MIN(l.occurred_at) t FROM craft_log l JOIN recipe_output o USING (recipe_id) "
        f"WHERE o.item_id IN ({q}) GROUP BY o.item_id", ids)}
    bought = {r["item_id"]: r["t"] for r in repo.query(
        f"SELECT item_id, MIN(occurred_at) t FROM auction_mail WHERE kind='purchase' AND item_id IN ({q}) "
        f"GROUP BY item_id", ids)}
    out = {}
    for e in events:
        iid, at = e.get("item_id"), e["occurred_at"]
        if not iid:
            continue
        if crafted.get(iid) is not None and crafted[iid] <= at:
            out[e["de_id"]] = "craft"
        elif bought.get(iid) is not None and bought[iid] <= at:
            out[e["de_id"]] = "flip"
    return out


def coverage(repo, tracker: str) -> tuple[list[dict], dict[int, int]]:
    """(the disenchants the tracker takes off automatically, {de_id: removal_id} of those your own
    'disenchanted' removals already cover). A removal you entered covers the latest disenchants of that
    item at or before it, one unit each."""
    try:
        events = repo.query("SELECT de_id, occurred_at, item_id FROM de_event WHERE item_id IS NOT NULL "
                            "ORDER BY occurred_at, de_id")
    except Exception as exc:  # noqa: BLE001 - a database without the table (before migration 12)
        log.warning("disenchant records unreadable: %r", exc)
        return [], {}
    if not events:
        return [], {}
    own = _owners(repo, events)
    mine = [e for e in events if own.get(e["de_id"]) == tracker]
    covered: dict[int, int] = {}
    manual = repo.query("SELECT removal_id, item_id, quantity, created_at FROM tracker_removal "
                        "WHERE tracker=? AND reason='disenchanted' ORDER BY created_at, removal_id", (tracker,))
    for m in manual:
        left = m["quantity"]
        for e in reversed(mine):
            if left <= 0:
                break
            if e["item_id"] == m["item_id"] and e["occurred_at"] <= m["created_at"] and e["de_id"] not in covered:
                covered[e["de_id"]] = m["removal_id"]
                left -= 1
    return [e for e in mine if e["de_id"] not in covered], covered


def de_removals(repo, tracker: str) -> list[dict]:
    """tracker_removal-shaped rows (one unit each, reason 'disenchanted', removal_id None, de_event_id set)
    for the Flip ('flip') or Craft ('craft') Tracker: the disenchants of items that tracker holds."""
    auto, _ = coverage(repo, tracker)
    return [{"removal_id": None, "de_event_id": e["de_id"], "tracker": tracker, "item_id": e["item_id"], "quantity": 1,
             "reason": "disenchanted", "value": None, "note": "disenchanted in game (addon)",
             "created_at": e["occurred_at"]} for e in auto]

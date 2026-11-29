"""Realised farming income: what your recorded farming sessions actually brought in (GI-096).

The session GPH in engine.py values the loot at today's market price, assuming it all sells. This
module says what did sell, from your own records only:

- coin looted in the session (observed by the addon);
- AH sales of the items you looted, from the auction mail the addon reads (auction_mail, kind
  'sale': the money attached, i.e. after the AH cut);
- minus the session's recorded consumables.

Matching (stated in every result): sales of an item are matched first-in, first-out to the units
of that item you got, in time order. Units come from farming sessions (at the session start) and
from AH purchases (auction_mail, kind 'purchase'), so units you bought to flip are not counted as
farming income. A sale is only matched to units you had before it. Sales by any of your characters
count (farmers often mail the loot to a seller alt). Units you got another way (crafting, trades,
stock older than your records) are not known, so a sale of them is matched to the oldest known
units: the result says so. Vendor sales are not itemised in the ledger and are not counted, so a
session whose loot you vendored shows less realised income than it made.
"""
from __future__ import annotations

import json
from collections import defaultdict

from ..db.repository import SQLiteRepository

HOUR_MS = 3_600_000

BASIS = ("coin looted + AH sales of the looted items (auction mail, after the AH cut), matched first-in "
         "first-out against the units you farmed or bought, − consumables. Vendor sales aren't itemised, so "
         "they're not counted.")


def _sale_net(r) -> int | None:
    """What the sale earned: gross - cut. The sale mail's money also carries the refunded deposit, which was
    your own gold paid at posting: it is never income (GB-029, decision 6). The flip and craft trackers'
    rule (flipping/tracker._proceeds)."""
    from ..flipping.tracker import _proceeds
    v = _proceeds({"gross": r["gross"], "cut": r["cut"], "net": r["net"], "deposit": r["deposit"]})
    return None if v is None else int(v)


def realized_by_session(repo: SQLiteRepository, session_ids: list[int] | None = None) -> dict[int, dict]:
    """{session_id: {...}} for every ended session (or the ones given): looted units, units sold,
    realised AH proceeds, realised total and realised GPH."""
    sessions = {s["session_id"]: s for s in repo.query(
        "SELECT session_id, started_at, ended_at, consumables_cost, notes FROM farming_session "
        "WHERE ended_at IS NOT NULL AND ended_at > started_at")}
    loot = defaultdict(list)                 # item -> [(t, qty, session_id)]
    for r in repo.query("SELECT i.session_id, i.item_id, i.quantity FROM farming_session_item i "
                        "JOIN farming_session s USING (session_id) WHERE s.ended_at IS NOT NULL AND i.quantity > 0"):
        s = sessions.get(r["session_id"])
        if s:
            loot[r["item_id"]].append((s["started_at"], int(r["quantity"]), r["session_id"]))
    out: dict[int, dict] = {}
    for sid, s in sessions.items():
        try:
            coin = int((json.loads(s["notes"] or "{}") or {}).get("lootCopper", 0) or 0)
        except (ValueError, TypeError, AttributeError):
            coin = 0
        out[sid] = {"session_id": sid, "hours": (s["ended_at"] - s["started_at"]) / HOUR_MS, "coin": coin,
                    "consumables": int(s["consumables_cost"] or 0), "units_looted": 0, "units_sold": 0,
                    "units_sold_no_amount": 0, "ah_sales": 0, "last_sale_at": None}
    for iid, lots in loot.items():
        for _, q, sid in lots:
            out[sid]["units_looted"] += q
    items = list(loot)
    for i in range(0, len(items), 500):
        chunk = items[i:i + 500]
        marks = ",".join("?" * len(chunk))
        buys = defaultdict(list)
        for r in repo.query(f"SELECT item_id, occurred_at, quantity FROM auction_mail WHERE kind='purchase' "
                            f"AND item_id IN ({marks})", chunk):
            buys[r["item_id"]].append((r["occurred_at"], int(r["quantity"] or 0), None))
        sales = defaultdict(list)
        for r in repo.query(f"SELECT item_id, occurred_at, quantity, gross, cut, net, deposit FROM auction_mail WHERE kind='sale' "
                            f"AND item_id IN ({marks}) ORDER BY occurred_at", chunk):
            sales[r["item_id"]].append(r)
        for iid in chunk:
            if not sales.get(iid):
                continue
            # every known unit of this item in time order: [t, left, session or None (bought)]
            lots = sorted([[t, q, sid] for t, q, sid in loot[iid] + buys.get(iid, []) if q > 0], key=lambda x: x[0])
            for sale in sales[iid]:
                want = int(sale["quantity"] or 0)
                net = _sale_net(sale)
                if want <= 0:
                    continue
                for lot in lots:
                    if want <= 0 or lot[0] > sale["occurred_at"]:
                        break
                    if lot[1] <= 0:
                        continue
                    take = min(want, lot[1])
                    lot[1] -= take
                    want -= take
                    sid = lot[2]
                    if sid is None or sid not in out:
                        continue                      # a unit you bought: not farming income
                    o = out[sid]
                    o["units_sold"] += take
                    if net is None:
                        o["units_sold_no_amount"] += take
                    else:
                        # this sale's proceeds split by units, rounded down (never more than was received)
                        o["ah_sales"] += net * take // int(sale["quantity"])
                    o["last_sale_at"] = max(o["last_sale_at"] or 0, sale["occurred_at"])
    for o in out.values():
        o["realized_total"] = o["coin"] + o["ah_sales"] - o["consumables"]
        o["realized_gph"] = round(o["realized_total"] / o["hours"]) if o["hours"] > 0 else None
        o["sold_share"] = round(o["units_sold"] / o["units_looted"], 3) if o["units_looted"] else None
        o["hours"] = round(o["hours"], 3)
    if session_ids is not None:
        keep = set(session_ids)
        out = {k: v for k, v in out.items() if k in keep}
    return out


def by_zone(sessions: list[dict], realized: dict[int, dict]) -> dict[str, dict]:
    """Pooled realised GPH per zone: total realised income / total hours (not a median: a session
    whose loot hasn't sold yet pulls it down, which is what happened)."""
    acc: dict[str, dict] = {}
    for s in sessions:
        r = realized.get(s["session_id"])
        if not r:
            continue
        z = acc.setdefault(s.get("zone") or "unknown", {"hours": 0.0, "total": 0, "looted": 0, "sold": 0})
        z["hours"] += r["hours"]
        z["total"] += r["realized_total"]
        z["looted"] += r["units_looted"]
        z["sold"] += r["units_sold"]
    return {k: {"realized_gph": round(v["total"] / v["hours"]) if v["hours"] > 0 else None,
                "sold_share": round(v["sold"] / v["looted"], 3) if v["looted"] else None}
            for k, v in acc.items()}

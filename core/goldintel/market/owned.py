"""The price of one of your own auctions, from what the addon recorded (GI-031 follow-up).

The addon reads each auction with C_AuctionHouse.GetOwnedAuctionInfo. Its `buyoutAmount` is per unit
for a commodity (a stackable: thread, fish, gems...) and for the whole auction otherwise: that is what
the addon's live reader (Data.lua ns.ownedAuctionPrice) uses, and the in-game screenshot of 2026-11-28
confirms it (326 Aquadynamic Fish Attractors: buyoutAmount 454 = 4s 54c each, as the AH shows; release
checklist C-06).

Each owned-auction line is 'itemID,qty,buyout,status,timeLeft,auctionID[,unit]' (companion/importer.py
parse_owned_line). Every addon version wrote it so that:
  unit present   buyout = the whole auction, unit = per unit (the addon knew whether it is a commodity)
  unit empty     buyout = the raw buyoutAmount, as the game gave it (schema 1 always; schema 2 while the
                 game hadn't said whether the item is a commodity)
The importer stores both as they came (own_auction.buyout / unit_price): the observation is kept
as recorded. The reading of a row without a unit is decided here, at read time, from what the app
knows about the item, because that knowledge grows after the import (a later Blizzard commodity
snapshot, the addon's item catalogue). Before this, the app read every such row as a whole-auction
buyout and divided it by the quantity a second time: a commodity's unit price came out qty x too low
(1c instead of 4s 54c), and its "pays after the cut" and expected profit with it.

Is it a commodity? In order: item.is_commodity when a source set it; the item in a Blizzard
'commodities' snapshot (the commodity endpoint lists nothing else); the addon catalogue's stack size
(stackable = commodity, the addon's own rule); the item in a Blizzard item-auction snapshot (not a
commodity). None of these: unknown, and the row's unit price is not shown rather than guessed.
"""
from __future__ import annotations

from typing import Iterable

# how far back the snapshot evidence is looked up (commodity status doesn't change; this bounds the work)
EVIDENCE_MS = 14 * 86_400_000

BASIS_ADDON = "addon"            # the addon sent the unit (or a single unit: both readings agree)
BASIS_COMMODITY = "commodity"    # the raw buyout is per unit: the app knows the item is a commodity
BASIS_ITEM = "item"              # the raw buyout is the whole auction: the app knows it is not
BASIS_UNKNOWN = "unknown"        # neither: no unit price


def _evidence(repo, item_id: int, since: int, commodities: bool) -> bool:
    """The item in a recent Blizzard commodity snapshot (commodities=True), or in a Blizzard item-auction
    snapshot (False: scope 'items', or 'all' as the data repo files them; the addon's own 'all' scans
    hold both kinds and say nothing)."""
    cond = "b.scope='commodities'" if commodities else "b.source='blizzard_api' AND b.scope IN ('items','all')"
    row = repo.one(
        f"""SELECT EXISTS(SELECT 1 FROM auction_observation o JOIN ingest_batch b ON b.batch_id=o.batch_id
                          WHERE o.market_id=m.market_id AND o.item_key=? AND o.observed_at>=? AND {cond}) hit
            FROM (SELECT DISTINCT market_id FROM ingest_batch b WHERE {cond}) m
            ORDER BY hit DESC LIMIT 1""", (str(item_id), since))
    return bool(row and row["hit"])


def commodity_status(repo, item_ids: Iterable[int], now: int | None = None) -> dict[int, bool | None]:
    """item id -> True (commodity), False (not), None (unknown)."""
    ids = sorted({int(i) for i in item_ids if i})
    if not ids:
        return {}
    import time
    since = (now if now is not None else int(time.time() * 1000)) - EVIDENCE_MS
    info = {r["item_id"]: r for r in repo.query(
        f"SELECT item_id, is_commodity, stackable FROM item WHERE item_id IN ({','.join('?' * len(ids))})", ids)}
    out: dict[int, bool | None] = {}
    for i in ids:
        r = info.get(i) or {}
        if r.get("is_commodity") is not None:
            out[i] = bool(r["is_commodity"])
        elif (r.get("stackable") or 0) > 1:
            out[i] = True
        elif _evidence(repo, i, since, True):
            out[i] = True
        elif r.get("stackable") == 1 or _evidence(repo, i, since, False):
            out[i] = False
        else:
            out[i] = None
    return out


def resolve(buyout: int | None, quantity: int, unit_price: int | None, commodity: bool | None) -> dict:
    """One owned-auction row as stored -> {unit, total, basis}: unit and total in copper (None: unknown).

    >>> resolve(454, 326, None, True)            # Aquadynamic Fish Attractor x326 at 4s 54c each
    {'unit': 454, 'total': 148004, 'basis': 'commodity'}
    """
    qty = max(1, int(quantity or 1))
    raw = int(buyout) if buyout else None
    if unit_price:
        return {"unit": int(unit_price), "total": raw if raw else int(unit_price) * qty, "basis": BASIS_ADDON}
    if raw is None:
        return {"unit": None, "total": None, "basis": BASIS_UNKNOWN}
    if qty == 1:
        return {"unit": raw, "total": raw, "basis": BASIS_ADDON}
    if commodity is True:
        return {"unit": raw, "total": raw * qty, "basis": BASIS_COMMODITY}
    if commodity is False:
        return {"unit": raw / qty, "total": raw, "basis": BASIS_ITEM}
    return {"unit": None, "total": None, "basis": BASIS_UNKNOWN}

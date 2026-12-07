"""How far an item's vendor sell price can be trusted for an AH -> vendor trade.

Where the price comes from (item.source / verification):
  - "client": your WoW client said it (the addon's GetItemInfo sellPrice; source 'addon', 'confirmed'). The game
    can change a price in a hotfix, so a client reading has an age.
  - "catalog": Forever's game files (the data repo's catalogue) or Blizzard's static data. Those can be out of
    date: on 2026-12-07 the catalogue still had 2g 50s for Lich's Index Finger and Golem Heart while the client
    said 50s.

The market check: a listing under the vendor price is free money for anyone who walks it to a vendor, so it
doesn't last. When DISPUTE_UNITS or more units sit under the vendor price in your latest scan AND the cheapest
listing was under it on DISPUTE_DAYS of the previous DISPUTE_WINDOW days, players are not doing that, and the
likeliest reason is that the vendor pays less than we think.

A row with a doubt is not offered as a trade (Opportunities, alerts, briefing, the game's list) and is shown
apart on Vendor Flips with the reason, until your client confirms the price again (or the listings go).
"""
from __future__ import annotations

from ..market.history import DAY_MS

CLIENT_FRESH_DAYS = 7          # a client reading younger than this isn't questioned by the market check alone
DISPUTE_UNITS = 20
DISPUTE_WINDOW = 3             # earlier days looked at
DISPUTE_DAYS = 2               # of which this many had the cheapest listing under the vendor price
DISPUTE_MARGIN = 0.98          # "under" = below 98% of the vendor price (rounding, the odd stray listing)


def basis(item_row: dict) -> str:
    return "client" if (item_row.get("source") == "addon" and item_row.get("verification") == "confirmed") else "catalog"


def check(repo, market_id: str, rows: list[dict], now: int) -> None:
    """Adds to each AH -> vendor row (item_id, vendor_sell, units): vendor_basis, vendor_checked_at (client
    readings), vendor_days_under (earlier days with the cheapest listing under the vendor price) and
    vendor_doubt (None or the reason)."""
    if not rows:
        return
    ids = sorted({int(r["item_id"]) for r in rows})
    meta = {}
    for i in range(0, len(ids), 500):
        chunk = ids[i:i + 500]
        for m in repo.query(f"SELECT item_id, source, verification, updated_at FROM item WHERE item_id IN "
                            f"({','.join('?' * len(chunk))})", tuple(chunk)):
            meta[m["item_id"]] = dict(m)
    today = int(now // DAY_MS)
    lows: dict[int, list] = {}
    for i in range(0, len(ids), 500):
        chunk = ids[i:i + 500]
        for d in repo.query(f"""SELECT CAST(item_key AS INTEGER) item_id, day, min_unit FROM price_daily
                                WHERE market_id=? AND day BETWEEN ? AND ? AND item_key IN ({','.join('?' * len(chunk))})""",
                            (market_id, today - DISPUTE_WINDOW, today - 1, *[str(x) for x in chunk])):
            lows.setdefault(d["item_id"], []).append(d["min_unit"])
    for r in rows:
        m = meta.get(int(r["item_id"]), {})
        b = basis(m)
        r["vendor_basis"] = b
        r["vendor_checked_at"] = m.get("updated_at") if b == "client" else None
        vs = r.get("vendor_sell") or 0
        under = sum(1 for lo in lows.get(int(r["item_id"]), []) if lo is not None and lo < vs * DISPUTE_MARGIN)
        r["vendor_days_under"] = under
        disputed = (r.get("units") or 0) >= DISPUTE_UNITS and under >= DISPUTE_DAYS
        fresh = b == "client" and now - (m.get("updated_at") or 0) < CLIENT_FRESH_DAYS * DAY_MS
        if b == "catalog":
            r["vendor_doubt"] = ("vendor price from the game files, not confirmed by your WoW client: hover the item "
                                 "in game (or open a vendor with it in your bags) and save")
        elif disputed and not fresh:
            days = int((now - (m.get("updated_at") or 0)) // DAY_MS)
            r["vendor_doubt"] = (f"{r.get('units')} units sit under this vendor price and it has been so on {under} of "
                                 f"the last {DISPUTE_WINDOW} days: the vendor probably pays less now (your client last "
                                 f"confirmed it {days} days ago). Check it at a vendor, then save")
        else:
            r["vendor_doubt"] = None

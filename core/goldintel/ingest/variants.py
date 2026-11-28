"""One item-variant key for every source (GI-033).

An item key is "<itemID>" or "<itemID>|<variant>". Sources described variants differently, so the same
variant never joined across them, and per-auction details split one variant into thousands of keys:

  addon scans     item string field 7 (random suffix)        -> sfx:<suffixID>
  Blizzard API    bonus_lists + modifiers (type=value)        -> was bz:<bonus ids>;<type=value,...>
  auctionhouse.fyi encoded key                                -> fyi:<n>

Canonical form (what every new observation is stored under):
  * a random suffix -> "sfx:<suffixID>" (unchanged)
  * Blizzard: "bz:<sorted bonus ids>;<type=value,...>" WITHOUT the modifiers that describe the single
    auction rather than the item (PER_AUCTION_MODIFIERS, type 28: a different value on nearly every
    listing, 143,160 distinct keys in the audited database). Nothing left -> the base item.
  * fyi:<n> is kept as it is (its meaning is not documented)

Not changed on purpose: the addon's key stays the random suffix only. Whether Forever's random suffix
shows up in item-string field 7 or as a bonus id is UNVERIFIED (C-14); keying addon rows by bonus ids
before that check could move ordinary items off their base key.
"""
from __future__ import annotations

import re

_BZ = re.compile(r"^bz:([0-9.\-]*)(;.*)?$")


PER_AUCTION_MODIFIERS = frozenset({28})


def blizzard(bonus_lists, modifiers) -> str | None:
    """Blizzard item.bonus_lists + item.modifiers -> canonical variant (None = base item)."""
    bl = sorted(int(b) for b in (bonus_lists or []) if str(b).lstrip("-").isdigit())
    mods = sorted(((m.get("type"), m.get("value")) for m in (modifiers or []) if isinstance(m, dict)
                   and m.get("type") not in PER_AUCTION_MODIFIERS), key=lambda x: (str(x[0]), str(x[1])))
    if not bl and not mods:
        return None
    return "bz:" + ".".join(str(b) for b in bl) + ";" + ",".join(f"{t}={v}" for t, v in mods)


def canonical(variant: str | None) -> str | None:
    """Any stored variant string -> its canonical form (None = the base item)."""
    if not variant:
        return None
    m = _BZ.match(variant)
    if m:
        bl = [b for b in m.group(1).split(".") if b]
        mods = []
        for part in (m.group(2) or ";")[1:].split(","):
            t, eq, v = part.partition("=")
            if eq and t.lstrip("-").isdigit() and int(t) in PER_AUCTION_MODIFIERS:
                continue
            if part:
                mods.append(part)
        if not bl and not mods:
            return None
        return "bz:" + ".".join(bl) + ";" + ",".join(mods)
    return variant


def from_item_string(item_string: str) -> str | None:
    """'item:itemID:enchant:gem1:gem2:gem3:gem4:suffixID:...' -> 'sfx:<suffixID>' for a random-suffix
    item, else None (see the module note on C-14)."""
    if not item_string or not item_string.startswith("item:"):
        return None
    f = item_string.split(":")
    if len(f) > 7 and f[7] not in ("", "0"):
        return f"sfx:{f[7]}"
    return None


def canonical_key(item_key: str) -> str:
    base, _, variant = item_key.partition("|")
    v = canonical(variant or None)
    return base if not v else f"{base}|{v}"


def rekey_history(repo, *, chunk: int = 2000) -> dict:
    """Re-label stored observations from old-style variant keys (with per-auction modifiers) to the
    canonical key, then rebuild the canonical keys' daily aggregates from those raw rows. Raw rows are
    re-labelled, never deleted; the old keys' price_daily rows are left as they were (their raw rows may
    be gone already: GI-056). Heavy on big databases: run on purpose, not at start-up."""
    like = [f"%|bz:%;%{t}=%" for t in sorted(PER_AUCTION_MODIFIERS)]
    keys = sorted({r["item_key"] for q in like for r in repo.query(
        "SELECT DISTINCT item_key FROM auction_observation WHERE item_key LIKE ?", (q,))})
    moved, cells = 0, set()
    for i in range(0, len(keys), chunk):
        with repo.conn:
            for k in keys[i:i + chunk]:
                new = canonical_key(k)
                if new == k:
                    continue
                for r in repo.query("SELECT DISTINCT market_id, observed_at / 86400000 AS day FROM auction_observation "
                                    "WHERE item_key=?", (k,)):
                    cells.add((r["market_id"], new, int(r["day"])))
                moved += repo.conn.execute("UPDATE auction_observation SET item_key=? WHERE item_key=?", (new, k)).rowcount
    if cells:
        from ..services import Services
        svc = Services(repo)
        for m, k, d in sorted(cells):
            svc.h.rollup_day(m, k, d)
        repo.commit()
    return {"keys": len(keys), "rows": moved, "rollups": len(cells)}

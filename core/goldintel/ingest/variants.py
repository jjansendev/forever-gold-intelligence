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


def _old_pairs(repo) -> list[tuple[str, str]]:
    """(market_id, item_key) pairs stored under an old-style key (one pass over the raw listings)."""
    like = [f"%|bz:%;%{t}=%" for t in sorted(PER_AUCTION_MODIFIERS)]
    return sorted({(r["market_id"], r["item_key"]) for q in like for r in repo.query(
        "SELECT DISTINCT market_id, item_key FROM auction_observation WHERE item_key LIKE ?", (q,))})


def rekey_history(repo, *, chunk: int = 200, turn=None) -> dict:
    """Re-label stored observations from old-style variant keys (with per-auction modifiers) to the
    canonical key, then rebuild the canonical keys' daily aggregates from those raw rows. Raw rows are
    re-labelled, never deleted; the old keys' price_daily rows are left as they were (their raw rows may
    be gone already: GI-056). One pass finds the old keys; every update then goes by (market, key), the
    raw listings' index, in short transactions of `chunk` keys. `turn(what)`: a context manager each
    write slice runs in (the writer queue's background turn when the app runs it).

    Resumable (GB-012): each relabel slice records the (market, canonical key, day) cells it touched in
    `rekey_pending` in the SAME transaction; phase 2 removes each cell with the commit of its rollup.
    A re-key interrupted anywhere continues with what is left at the next call."""
    import contextlib
    turn = turn or (lambda what: contextlib.nullcontext())
    pairs = _old_pairs(repo)
    moved = 0
    for i in range(0, len(pairs), chunk):
        with turn("rekey variants"):
            with repo.conn:
                for m, k in pairs[i:i + chunk]:
                    new = canonical_key(k)
                    if new == k:
                        continue
                    repo.conn.execute(
                        "INSERT OR IGNORE INTO rekey_pending (market_id, item_key, day) "
                        "SELECT DISTINCT market_id, ?, observed_at / 86400000 FROM auction_observation "
                        "WHERE market_id=? AND item_key=?", (new, m, k))
                    moved += repo.conn.execute("UPDATE auction_observation SET item_key=? WHERE market_id=? AND item_key=?",
                                               (new, m, k)).rowcount
    rollups = rebuild_pending(repo, chunk=chunk, turn=turn)
    return {"keys": len({k for _, k in pairs}), "rows": moved, "rollups": rollups}


def pending_cells(repo) -> int:
    try:
        r = repo.one("SELECT COUNT(*) n FROM rekey_pending")
    except Exception:  # noqa: BLE001 - no table (a database not migrated by this version)
        return 0
    return int((r or {}).get("n") or 0)


def rebuild_pending(repo, *, chunk: int = 200, turn=None) -> int:
    """Phase 2: rebuild the daily prices of every cell in rekey_pending, `chunk` per write slice;
    each cell leaves the table in the commit that stored its rollup."""
    import contextlib
    turn = turn or (lambda what: contextlib.nullcontext())
    done = 0
    h = None
    while True:
        todo = [(r["market_id"], r["item_key"], int(r["day"])) for r in repo.query(
            "SELECT market_id, item_key, day FROM rekey_pending ORDER BY market_id, item_key, day LIMIT ?", (chunk,))]
        if not todo:
            return done
        if h is None:
            from ..market.history import HistoryService      # the rollups only (was Services(repo).h; GI-057)
            h = HistoryService(repo)
        with turn("rekey variants: daily prices"):
            for m, k, d in todo:
                h.rollup_day(m, k, d)
            repo.conn.executemany("DELETE FROM rekey_pending WHERE market_id=? AND item_key=? AND day=?", todo)
            repo.commit()
        done += len(todo)


REKEY_SETTING = "variants.rekeyed"
PROGRESS_SETTING = "variants.rekey_progress"      # {"backup", "at"}: the one backup this re-key uses (GB-010)
REPAIR_SETTING = "variants.rekey_repair"          # one-off check for re-keys interrupted by older versions
BACKUP_REUSE_S = 600                              # a backup this recent (e.g. pre-migrate) covers the re-key


def _missing_cells(repo, turn=None) -> int:
    """Re-keys interrupted by older versions left canonical bz: keys without daily prices for the days
    they moved (GB-012). Queue every (market, bz key, day) with raw listings but no price_daily row, up
    to yesterday (today's are rolled up as usual). One read pass over the raw listings (outside any
    write turn), once per database."""
    import contextlib
    import time as _t
    turn = turn or (lambda what: contextlib.nullcontext())
    today = int(_t.time() * 1000) // 86_400_000
    rows = repo.query(
        "SELECT DISTINCT o.market_id, o.item_key, o.observed_at / 86400000 AS day FROM auction_observation o "
        "WHERE o.item_key LIKE '%|bz:%' AND o.observed_at < ? AND NOT EXISTS (SELECT 1 FROM price_daily p "
        "WHERE p.market_id=o.market_id AND p.item_key=o.item_key AND p.day=o.observed_at / 86400000)",
        (today * 86_400_000,))
    if rows:
        with turn("rekey variants: repair"):
            repo.conn.executemany("INSERT OR IGNORE INTO rekey_pending (market_id, item_key, day) VALUES (?,?,?)",
                                  [(r["market_id"], r["item_key"], int(r["day"])) for r in rows])
            repo.commit()
    return len(rows)


def auto_rekey(db_path: str, repo, *, backup=None, now=None, turn=None, recent=None) -> dict:
    """Once per database, in the background after an update (GI-033): move listings stored under the
    old per-auction variant keys to the canonical keys, after a backup. Without a backup (no disk,
    another backup running) nothing is changed and it is tried again at the next start.
    One backup per re-key (GB-010): a backup of the last 10 minutes (the pre-update or pre-migrate one)
    is reused, and the backup used is recorded before the work starts, so a restart while it runs
    continues without another full copy. Marked done only when nothing is left (GB-012).
    {"state": "done" | "nothing" | "already" | "waiting", ...}; the result is kept in settings."""
    import time as _t
    now = now or (lambda: int(_t.time() * 1000))
    stamp = repo.get_setting(REKEY_SETTING)
    if stamp and not pending_cells(repo):
        if stamp.get("state") in ("nothing", "done") and not repo.get_setting(REPAIR_SETTING):
            n = _missing_cells(repo, turn)
            repo.set_setting(REPAIR_SETTING, {"at": now(), "cells": n})
            repo.commit()
            if n:
                rebuild_pending(repo, turn=turn)
                return {**stamp, "state": "repaired", "rollups": n}
        return {**stamp, "state": "already"}
    like = [f"%|bz:%;%{t}=%" for t in sorted(PER_AUCTION_MODIFIERS)]
    has_old = any(repo.one("SELECT 1 x FROM auction_observation WHERE item_key LIKE ? LIMIT 1", (q,)) for q in like)
    if not has_old and not pending_cells(repo):
        res = {"state": "nothing", "at": now(), "rows": 0}
        repo.set_setting(REKEY_SETTING, res)
        repo.set_setting(REPAIR_SETTING, {"at": now(), "cells": 0, "skipped": "nothing to re-key"})
        repo.commit()
        return res
    progress = repo.get_setting(PROGRESS_SETTING) or {}
    if progress.get("backup"):
        b = {"state": "ok", "name": progress["backup"], "reused": True}        # this re-key's own, from before
    else:
        if recent is None:
            from ..backup import recent_backup as recent
        r = recent(db_path, BACKUP_REUSE_S) if db_path != ":memory:" else None
        if r:
            b = {"state": "ok", "name": r["name"], "reused": True}
        else:
            if backup is None:
                from ..backup import create_backup as backup
            b = backup(db_path, "rekey-variants")
        if (b or {}).get("state") != "ok":
            return {"state": "waiting", "reason": (b or {}).get("detail") or (b or {}).get("reason") or "no backup"}
        repo.set_setting(PROGRESS_SETTING, {"backup": b.get("path") or b.get("name"), "at": now()})
        repo.commit()
    out = rekey_history(repo, turn=turn)
    if pending_cells(repo):
        return {"state": "waiting", "reason": "daily prices still to rebuild"}
    res = {"state": "done", "at": now(), **out, "backup": b.get("path") or b.get("name"),
           **({"backup_reused": True} if b.get("reused") else {})}
    repo.set_setting(REKEY_SETTING, res)
    repo.set_setting(REPAIR_SETTING, {"at": now(), "cells": 0, "skipped": "re-keyed by this version"})
    repo.conn.execute("DELETE FROM user_setting WHERE key=?", (PROGRESS_SETTING,))
    repo.commit()
    return res

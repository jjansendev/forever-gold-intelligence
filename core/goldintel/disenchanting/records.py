"""The addon's disenchant records (GoldIntelDB.characters[*].disenchants, addon Disenchant.lua) -> de_event / de_mat.

One record per successful Disenchant cast:
    k    the addon's key for the record ("<cast time>.<n>"): with the character, the record's identity
    t    cast time (server seconds)
    id   the disenchanted item (absent: the client didn't say which item the cast targeted)
    l    its item string (random suffix -> the variant key), q quality, il item level (from the game)
    m    materials received: {[item id] = quantity} (or a list of {id, qty})
    src  "loot" (read from the loot window) | "chat" (from the loot messages) | absent (nothing seen)
    o    1: still open when the game saved (the loot may come later); cut 1: closed by a /reload before
         the loot was read
Re-importing the same file (or a newer copy of the same record) never adds a second row: the record is
found by its fingerprint and each material keeps the larger quantity seen (the addon only ever adds).
"""
from __future__ import annotations

MAX_MATS = 12            # distinct materials per record (a disenchant gives one to three)
MAX_QTY = 1000           # units of one material per record


def _int(v):
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)) and v == v and abs(v) < 2**53:
        return int(v)
    if isinstance(v, str):
        try:
            return int(v)
        except ValueError:
            return None
    return None


def parse_mats(m) -> dict[int, int]:
    """{item id: qty} from the record's m ({id = qty} or {{id, qty}, ...}); bad entries are left out."""
    out: dict[int, int] = {}
    pairs = []
    if isinstance(m, dict):
        pairs = list(m.items())
    elif isinstance(m, list):
        pairs = [tuple(x[:2]) for x in m if isinstance(x, (list, tuple)) and len(x) >= 2]
    for k, v in pairs:
        iid, q = _int(k), _int(v)
        if iid and iid > 0 and q and 0 < q <= MAX_QTY:
            out[iid] = max(out.get(iid, 0), q)
        if len(out) >= MAX_MATS:
            break
    return out


def parse(r, t_ms) -> dict | None:
    """One SavedVariables record -> the row to store, or None when it can't be used (no key or no time).
    t_ms: the importer's time reader (seconds or ms -> ms, None when invalid)."""
    if not isinstance(r, dict):
        return None
    key = r.get("k")
    t = t_ms(r.get("t"))
    if not isinstance(key, (str, int, float)) or isinstance(key, bool) or t is None:
        return None
    key = str(key)[:32]
    if not key:
        return None
    iid = _int(r.get("id"))
    if iid is not None and iid <= 0:
        iid = None
    variant = None
    link = r.get("l")
    if iid and isinstance(link, str) and "item:" in link:
        from ..ingest.variants import from_item_string
        try:
            variant = from_item_string(link[link.find("item:"):][:200].split("|")[0])
        except (ValueError, TypeError):
            variant = None
    q, il = _int(r.get("q")), _int(r.get("il"))
    src = r.get("src") if r.get("src") in ("loot", "chat") else "none"
    open_ = bool(_int(r.get("o"))) or bool(_int(r.get("cut")))
    return {"key": key, "at": t, "item_id": iid, "item_key": (f"{iid}|{variant}" if variant else str(iid)) if iid else None,
            "quality": q if q is not None and 0 <= q <= 7 else None,
            "item_level": il if il is not None and 0 < il < 1000 else None,
            "src": src, "complete": 0 if open_ else 1, "mats": parse_mats(r.get("m"))}


def store(repo, character_id: int, rec: dict, now: int) -> int:
    """Insert or update one parsed record; returns its de_id."""
    fp = f"{character_id}|{rec['key']}"
    c = repo.conn
    c.execute(
        "INSERT INTO de_event (character_id, occurred_at, item_id, item_key, quality, item_level, mats_source, complete, "
        "source, imported_at, fingerprint) VALUES (?,?,?,?,?,?,?,?,'addon',?,?) ON CONFLICT(fingerprint) DO UPDATE SET "
        "item_id=COALESCE(de_event.item_id, excluded.item_id), item_key=COALESCE(de_event.item_key, excluded.item_key), "
        "quality=COALESCE(de_event.quality, excluded.quality), item_level=COALESCE(de_event.item_level, excluded.item_level), "
        "mats_source=CASE WHEN excluded.mats_source='loot' OR de_event.mats_source='none' THEN excluded.mats_source "
        "ELSE de_event.mats_source END, complete=MAX(de_event.complete, excluded.complete)",
        (character_id, rec["at"], rec["item_id"], rec["item_key"], rec["quality"], rec["item_level"], rec["src"],
         rec["complete"], now, fp))
    de_id = int(c.execute("SELECT de_id FROM de_event WHERE fingerprint=?", (fp,)).fetchone()[0])
    for mid, q in rec["mats"].items():
        c.execute("INSERT INTO de_mat (de_id, item_id, quantity) VALUES (?,?,?) ON CONFLICT(de_id, item_id) DO UPDATE SET "
                  "quantity=MAX(de_mat.quantity, excluded.quantity)", (de_id, mid, q))
    return de_id

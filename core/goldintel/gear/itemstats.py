"""Item stats the game reported (addon Gear.lua -> GoldIntelDB.itemStats -> item_link_stats).

Forever's client files (the data repo's gear export -> catalog_item) lack many items, and random-suffix
variants have no fixed stats there. The addon asks the client (GetItemStats) for every weapon/armour
link it sees and keeps the answer per variant, so Upgrades for you can score them:
  1. in game     - item_link_stats for the listing's exact variant
  2. game files  - catalog_item (Forever's stat budget model)
  3. unknown     - "stats vary - not seen in game yet" (random suffix) or left out.

Variant key ("item_string"): "<itemID>:<suffix>:<bonus ids>" - the addon's ns.itemStatKey. AH keys map
onto it: "id" and "id|bz:;28=N" (a modifier only) -> "id::"; "id|bz:12919;..." (Blizzard bonus lists,
how Forever's API encodes a random suffix) -> "id::12919"; "id|sfx:N" (older addon scans) -> "id:N:".
"""
from __future__ import annotations

import json
import logging

from ..companion.svparser import as_list
from . import rules

log = logging.getLogger("goldintel.gear")

SOURCE_GAME = "in game"
SOURCE_FILES = "game files"
SOURCE_VARY = "stats vary — not seen in game yet"

# the client's equip location -> InventoryType (the numbers catalog_item.inv_type uses)
EQUIP_LOC = {"INVTYPE_HEAD": 1, "INVTYPE_NECK": 2, "INVTYPE_SHOULDER": 3, "INVTYPE_BODY": 4, "INVTYPE_CHEST": 5,
             "INVTYPE_WAIST": 6, "INVTYPE_LEGS": 7, "INVTYPE_FEET": 8, "INVTYPE_WRIST": 9, "INVTYPE_HAND": 10,
             "INVTYPE_FINGER": 11, "INVTYPE_TRINKET": 12, "INVTYPE_WEAPON": 13, "INVTYPE_SHIELD": 14,
             "INVTYPE_RANGED": 15, "INVTYPE_CLOAK": 16, "INVTYPE_2HWEAPON": 17, "INVTYPE_BAG": 18,
             "INVTYPE_TABARD": 19, "INVTYPE_ROBE": 20, "INVTYPE_WEAPONMAINHAND": 21, "INVTYPE_WEAPONOFFHAND": 22,
             "INVTYPE_HOLDABLE": 23, "INVTYPE_AMMO": 24, "INVTYPE_THROWN": 25, "INVTYPE_RANGEDRIGHT": 26,
             "INVTYPE_QUIVER": 27, "INVTYPE_RELIC": 28}

# what the stats check compares: the stat budget (primary stats) and the armour tables
CHECK_STATS = ("str", "agi", "sta", "int", "spi", "armor")


def _int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _num(v):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return v


# ── keys ───────────────────────────────────────────────────────────────────────────────────────
def make_key(item_id: int, suffix: str | int | None = None, bonus_ids=()) -> str:
    b = ".".join(str(x) for x in sorted({int(x) for x in bonus_ids if _int(x)}))
    s = "" if suffix in (None, "", 0, "0") else str(suffix)
    return f"{int(item_id)}:{s}:{b}"


def parse_key(key: str) -> dict | None:
    """'4566::12919' -> {item_id, suffix_id, unique, bonus_ids}; None if malformed."""
    parts = str(key).split(":")
    if len(parts) != 3 or not parts[0].isdigit():
        return None
    sfx, _, uniq = parts[1].partition(".")
    if sfx and _int(sfx) is None:
        return None
    bonus = [_int(b) for b in parts[2].split(".") if b] if parts[2] else []
    if any(b is None for b in bonus):
        return None
    return {"item_id": int(parts[0]), "suffix_id": _int(sfx) if sfx else None, "unique": _int(uniq),
            "suffix": parts[1] or None, "bonus_ids": sorted(bonus)}


def key_from_link(link: str | None) -> str | None:
    """An item link / item string -> the variant key (same rules as the addon's ns.itemStatKey)."""
    i = (link or "").find("item:")
    if i < 0:
        return None
    s = link[i + 5:]
    end = len(s)
    for ch in ("|", "[", " "):
        j = s.find(ch)
        if j >= 0:
            end = min(end, j)
    f = s[:end].split(":")
    iid = _int(f[0])
    if not iid or iid <= 0:
        return None
    suffix = _int(f[6]) if len(f) > 6 else None
    unique = _int(f[7]) if len(f) > 7 else None
    sfx = None
    if suffix:
        sfx = f"{suffix}.{unique}" if suffix < 0 and unique else str(suffix)
    n = _int(f[12]) if len(f) > 12 else None
    bonus = [b for b in (_int(x) for x in f[13:13 + n]) if b] if n and n > 0 else []
    return make_key(iid, sfx, bonus)


def key_from_item_key(item_key: str) -> str | None:
    """An AH item key -> the variant key, None when its variant can't be told (e.g. auctionhouse.fyi ids)."""
    base, _, var = str(item_key).partition("|")
    if not base.isdigit():
        return None
    if not var:
        return make_key(int(base))
    if var.startswith("bz:"):
        bl = var[3:].split(";", 1)[0]
        ids = [_int(b) for b in bl.split(".") if b]
        if any(b is None for b in ids):
            return None
        return make_key(int(base), None, ids)
    if var.startswith("sfx:") and _int(var[4:]):
        return make_key(int(base), _int(var[4:]))
    return None


# ── import ─────────────────────────────────────────────────────────────────────────────────────
def import_saved(repo, saved, *, ms) -> int:
    """GoldIntelDB.itemStats -> item_link_stats. Each variant is replaced only by a newer reading.
    Returns the number of rows written. Old SavedVariables without the cache: nothing to do."""
    if not isinstance(saved, dict):
        return 0
    have = {r["item_string"]: r["observed_at"] for r in repo.query("SELECT item_string, observed_at FROM item_link_stats")}
    rows = []
    for key, e in saved.items():
        if not isinstance(e, dict):
            continue
        p = parse_key(key)
        t = _num(e.get("t"))
        if p is None or not t:
            continue
        t = ms(t)
        k = make_key(p["item_id"], p["suffix"] if p["suffix_id"] else None, p["bonus_ids"])
        if have.get(k) is not None and have[k] >= t:
            continue
        st = e.get("s") if isinstance(e.get("s"), dict) else {}
        st = {str(a): float(v) for a, v in st.items() if _num(v) is not None and len(str(a)) <= 64}
        d = as_list(e.get("d")) if isinstance(e.get("d"), (list, dict)) else None
        dmin, dmax = (d[0], d[1]) if isinstance(d, list) and len(d) == 2 and all(_num(x) for x in d) else (None, None)
        armor = _num(e.get("a"))
        if armor is None:
            armor = st.get("RESISTANCE0_NAME")
        speed = _num(e.get("sp"))
        rows.append((k, p["item_id"], p["suffix_id"], json.dumps(p["bonus_ids"]) if p["bonus_ids"] else None,
                     json.dumps(st, sort_keys=True), int(armor) if armor else None, dmin, dmax,
                     speed if speed and 0 < speed < 10 else None, EQUIP_LOC.get(e.get("e")),
                     _int(e.get("c")), _int(e.get("sc")), _int(e.get("r")), _int(e.get("q")), _int(e.get("l")), t))
        have[k] = t
    repo.conn.executemany("INSERT OR REPLACE INTO item_link_stats VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    return len(rows)


# ── lookups ────────────────────────────────────────────────────────────────────────────────────
def rows_for_items(repo, item_ids) -> dict[str, dict]:
    """Every in-game reading for these items, by variant key."""
    ids = sorted({int(i) for i in item_ids})
    out: dict[str, dict] = {}
    for j in range(0, len(ids), 500):
        chunk = ids[j:j + 500]
        for r in repo.query(f"SELECT * FROM item_link_stats WHERE item_id IN ({','.join('?' * len(chunk))})", chunk):
            out[r["item_string"]] = dict(r)
    return out


def synth_catalog(row: dict, item: dict | None) -> dict | None:
    """A catalog_item-shaped record for an item the client files lack, from what the game told us.
    AllowableClass isn't known this way (None = no class restriction checked)."""
    if row.get("inv_type") is None or row.get("class_id") not in (rules.WEAPON, 4):
        return None
    item = item or {}
    return {"item_id": row["item_id"], "name": item.get("name"), "quality": row.get("quality") or item.get("quality"),
            "item_level": row.get("item_level") or item.get("item_level"), "class_id": row["class_id"],
            "subclass_id": row.get("subclass_id") if row.get("subclass_id") is not None else item.get("subclass_id"),
            "inv_type": row["inv_type"], "allow_class": None,
            "req_level": row.get("req_level") or item.get("required_level"), "armor": None, "stats": None,
            "dmg_min": None, "dmg_max": None, "speed_ms": None, "random_stats": None, "from_game": True}


def ingame_profile(row: dict, cat: dict | None) -> dict:
    """Scoring profile from an in-game reading (same shape as upgrades.profile)."""
    try:
        raw = json.loads(row.get("stats") or "{}")
    except (TypeError, ValueError):
        raw = {}
    st: dict = {}
    for k, v in raw.items():
        key = rules.INGAME_STAT.get(k, k)
        st[key] = st.get(key, 0) + v
    ig_dps = st.pop("weapon_dps", None)
    if row.get("armor"):
        st["armor"] = row["armor"]
    elif "armor" not in st and (cat or {}).get("armor") and not (cat or {}).get("from_game"):
        st["armor"] = cat["armor"]
    dps = None
    if row.get("dmg_max") and row.get("speed"):
        dps = round(((row.get("dmg_min") or 0) + row["dmg_max"]) / 2 / row["speed"], 2)
    dps = dps or (round(ig_dps, 2) if ig_dps else None) or rules.weapon_dps(cat or {})
    return {"known": True, "vary": False, "stats": st, "dps": dps, "source": SOURCE_GAME,
            "basis": "in game: the stats the game reported for this exact item/variant (addon, GetItemStats)",
            "observed_at": row.get("observed_at")}


# ── the check: in-game stats vs the client-file budget model, for base items in both ───────────
def _files_stats(cat: dict) -> dict | None:
    try:
        d = json.loads(cat["stats"]) if cat.get("stats") else None
    except (TypeError, ValueError):
        return None
    if not isinstance(d, dict) or not isinstance(d.get("base"), dict):
        return None
    out = {k: v for k, v in d["base"].items() if k in CHECK_STATS and v}
    if cat.get("armor"):
        out["armor"] = cat["armor"]
    return out


def _game_stats(row: dict) -> dict:
    try:
        raw = json.loads(row.get("stats") or "{}")
    except (TypeError, ValueError):
        raw = {}
    out: dict = {}
    for k, v in raw.items():
        key = rules.INGAME_STAT.get(k)
        if key in CHECK_STATS and v:
            out[key] = out.get(key, 0) + v
    if row.get("armor"):
        out["armor"] = row["armor"]
    return out


def stats_check(repo, *, examples: int = 8) -> dict:
    """Compare the game's own stats with the client-file budget stats (primary stats + armour) for every
    base item (no suffix, no bonus ids) present in both. -> {compared, matching, mismatches: [...], by_stat}."""
    rows = repo.query("""SELECT s.item_id, s.stats g_stats, s.armor g_armor, s.observed_at, k.stats, k.armor,
                                COALESCE(i.name, k.name) name
                         FROM item_link_stats s JOIN catalog_item k ON k.item_id=s.item_id
                         LEFT JOIN item i ON i.item_id=s.item_id
                         WHERE s.suffix_id IS NULL AND s.bonus_ids IS NULL AND k.stats IS NOT NULL
                           AND COALESCE(k.random_stats, 0)=0""")
    compared = matching = 0
    by_stat: dict[str, int] = {}
    bad = []
    for r in rows:
        files = _files_stats(dict(r))
        if files is None:
            continue
        game = _game_stats({"stats": r["g_stats"], "armor": r["g_armor"]})
        compared += 1
        diff = sorted(k for k in set(files) | set(game) if abs((files.get(k) or 0) - (game.get(k) or 0)) > 0.5)
        if not diff:
            matching += 1
            continue
        for k in diff:
            by_stat[k] = by_stat.get(k, 0) + 1
        bad.append({"item_id": r["item_id"], "name": r["name"], "game_files": files, "in_game": game, "differs": diff})
    bad.sort(key=lambda b: (-len(b["differs"]), b["item_id"]))
    return {"compared": compared, "matching": matching, "mismatched": compared - matching,
            "by_stat": by_stat, "mismatches": bad[:examples],
            "variants_in_game": (repo.one("SELECT COUNT(*) n FROM item_link_stats") or {"n": 0})["n"],
            "basis": "Items without a random suffix that are in both: the stats the game reported (addon, "
                     "GetItemStats) vs Forever's client files (stat budget: StatPercentEditor × RandPropPoints; "
                     "armour: ItemArmorTotal × ArmorLocation × ItemArmorQuality). Compared: Strength, Agility, "
                     "Stamina, Intellect, Spirit and armour; equal within 0.5."}


def log_check(repo) -> dict:
    c = stats_check(repo, examples=3)
    if c["compared"]:
        log.info("item stats check: %d base items in game and in the client files, %d match, %d differ (%s)%s",
                 c["compared"], c["matching"], c["mismatched"],
                 ", ".join(f"{k} {n}" for k, n in sorted(c["by_stat"].items())) or "-",
                 "".join(f"; e.g. {m['item_id']} {m['name'] or ''}: files {m['game_files']} vs game {m['in_game']}"
                         for m in c["mismatches"]))
    else:
        log.info("item stats check: no base item in both the game's stats and the client files yet")
    return c

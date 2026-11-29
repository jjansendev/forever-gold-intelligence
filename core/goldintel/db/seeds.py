"""Built-in rows every database gets (GI-057, P4-07): moved out of migrate() and out of the domain
modules, so the database layer imports no domain code to fill them in.

  * map names of the Classic/Era world maps (map_name; the game's own names, recorded by the addon, win)
  * the professions (profession; PROFESSIONS is in db/app_repo.py with the other reference data)
  * the built-in recurring content events (content_event; you can delete one: it comes back on the next
    start, as it always did)
  * Retail vendor prices are never trusted (item.vendor_sell of blizzard_static_retail rows)

migrate() calls after_schema() right after schema.sql, then after_migrations() after the numbered steps
(the same places and order as before; each seed commits itself as before). Opening an already-migrated
database calls seed_if_missing(), which only reads unless a built-in row is missing (GI-021).
world_maps.py and events.py re-export CLASSIC_MAPS / seed and BUILT_IN / seed under their old names.
"""
from __future__ import annotations

# Names of the Classic/Era world maps (uiMapID -> zone), so maps read as zones, not numbers. These IDs are
# the game's own (C_Map), the same on Era clients; the addon still records the names it sees in game
# (those win, e.g. for maps WoW: Forever adds). Facts of the game client, not data about prices.
CLASSIC_MAPS = {
    947: "Azeroth", 1414: "Kalimdor", 1415: "Eastern Kingdoms",
    1411: "Durotar", 1412: "Mulgore", 1413: "The Barrens", 1416: "Alterac Mountains", 1417: "Arathi Highlands",
    1418: "Badlands", 1419: "Blasted Lands", 1420: "Tirisfal Glades", 1421: "Silverpine Forest",
    1422: "Western Plaguelands", 1423: "Eastern Plaguelands", 1424: "Hillsbrad Foothills", 1425: "The Hinterlands",
    1426: "Dun Morogh", 1427: "Searing Gorge", 1428: "Burning Steppes", 1429: "Elwynn Forest", 1430: "Deadwind Pass",
    1431: "Duskwood", 1432: "Loch Modan", 1433: "Redridge Mountains", 1434: "Stranglethorn Vale",
    1435: "Swamp of Sorrows", 1436: "Westfall", 1437: "Wetlands", 1438: "Teldrassil", 1439: "Darkshore",
    1440: "Ashenvale", 1441: "Thousand Needles", 1442: "Stonetalon Mountains", 1443: "Desolace", 1444: "Feralas",
    1445: "Dustwallow Marsh", 1446: "Tanaris", 1447: "Azshara", 1448: "Felwood", 1449: "Un'Goro Crater",
    1450: "Moonglade", 1451: "Silithus", 1452: "Winterspring", 1453: "Stormwind City", 1454: "Orgrimmar",
    1455: "Ironforge", 1456: "Thunder Bluff", 1457: "Darnassus", 1458: "Undercity", 1459: "Alterac Valley",
    1460: "Warsong Gulch", 1461: "Arathi Basin",
}

# Recurring and dated content events shipped with the app (events.py plans around them).
BUILT_IN_EVENTS = [
    {"key": "stv-fishing-weekly", "name": "Stranglethorn Fishing Extravaganza (Sundays 2-4 pm realm time)",
     "day": 20765, "recurs": "weekly:6", "categories": "fishing_gear",
     "note": "Weekly fishing tournament in Booty Bay; needs fishing skill 225 in Forever.",
     "source": "method.gg / lfcarry.com WoW Forever fishing tournament guides; Blizzard support article 44811"},
    {"key": "darkmoon-faire-monthly", "name": "Darkmoon Faire (a week from the Monday after the month's first Saturday)",
     "day": 20766, "recurs": "dmf", "categories": "darkmoon_turnins",
     "note": "Alternates Elwynn Forest and Mulgore. First faire Nov 9 2026 (Elwynn); next Dec 7 (Mulgore).",
     "source": "kami-labs.fr, lfcarry.com, warcrafttavern.com WoW Forever Darkmoon Faire guides"},
    {"key": "forever-raids-2026-12-09", "name": "Raids unlock: Barrow Deeps, Hyjal Summit, Onyxia's Lair",
     "day": 20796, "categories": "raid_consumables,consumable_mats",
     "note": "Three level-60 raids (10, 20 and 40 players) open at once, weekly resets.",
     "source": "Blizzard: news.blizzard.com/en-us/article/24303862 (BlizzCon 2026 Forever panel recap)"},
]

_RETAIL_VENDOR_SELL = ("UPDATE item SET vendor_sell=NULL WHERE source='blizzard_static_retail' "
                       "AND verification!='confirmed' AND vendor_sell IS NOT NULL "
                       "AND item_id NOT IN (SELECT item_id FROM catalog_item WHERE sell IS NOT NULL)")


def seed_maps(conn) -> None:
    """Fill in names for maps the addon hasn't named (never overwrites a name from the game)."""
    conn.executemany("INSERT OR IGNORE INTO map_name (map_id, name, source) VALUES (?,?,'built-in')",
                     list(CLASSIC_MAPS.items()))
    conn.commit()


def seed_events(repo, now: int) -> None:
    for e in BUILT_IN_EVENTS:
        repo.conn.execute("INSERT OR IGNORE INTO content_event (key, name, day, categories, note, source, created_at, recurs) "
                          "VALUES (?,?,?,?,?,?,?,?)", (e["key"], e["name"], e["day"], e["categories"], e["note"],
                                                       e["source"], now, e.get("recurs")))
    repo.commit()


def after_schema(conn) -> None:
    """migrate(), right after schema.sql: map names, and no Retail vendor prices. The caller commits."""
    seed_maps(conn)
    # Retail's static item data has Retail vendor prices (Thornstone Sledgehammer 27g vs 1.94g on
    # Forever): never trusted. Forever's client data / the addon fill the real ones.
    conn.execute(_RETAIL_VENDOR_SELL)


def after_migrations(repo, now: int) -> None:
    """migrate(), after the numbered steps: professions and the built-in events."""
    repo.seed_professions()
    seed_events(repo, now)


def seed_if_missing(repo, now: int) -> None:
    """The seeds of migrate(), read first: they write only when a built-in row is missing (e.g. you
    deleted a built-in event: it comes back on the next start, as it always did)."""
    from .app_repo import PROFESSIONS
    c = repo.conn
    have = {r[0] for r in c.execute("SELECT map_id FROM map_name")}
    if any(m not in have for m in CLASSIC_MAPS):
        seed_maps(c)
    have = {r[0] for r in c.execute("SELECT profession_id FROM profession")}
    if any(i not in have for i, _n, _k in PROFESSIONS):
        repo.seed_professions()
    have = {r[0] for r in c.execute("SELECT key FROM content_event WHERE key IS NOT NULL")}
    if any(e["key"] not in have for e in BUILT_IN_EVENTS):
        seed_events(repo, now)
    if c.execute("SELECT 1 FROM item WHERE source='blizzard_static_retail' AND verification!='confirmed' "
                 "AND vendor_sell IS NOT NULL AND item_id NOT IN (SELECT item_id FROM catalog_item "
                 "WHERE sell IS NOT NULL) LIMIT 1").fetchone():
        c.execute(_RETAIL_VENDOR_SELL)
        c.commit()

"""Realistic farming data, shaped exactly like what the addon writes to SavedVariables (World.lua
positions/drops, Farming.lua sessions) and what Everloot's public feeds return (corpus sightings,
drop-rate rollups, map bounds), plus a Blizzard snapshot so items have prices.

Real Classic ids: Durotar (uiMap 1411) and The Barrens (1413); Peacebloom/Silverleaf/Earthroot
nodes (objects 1618/1617/1619) and Copper Vein (1731); Mottled Boar (npc 3098) and Plainstrider
(npc 3244). The numbers (spots, drop counts, session loot) are invented for the test but follow the
addon's rules (one position per ~1% map cell, drops counted per loot window, sessions from bag gains).
Used by core/tests/test_pipeline_farming.py and tools for manual checks on a copy of a real DB.
"""
from __future__ import annotations

import json
import random
from datetime import datetime, timezone

HORDE = "forever.us.pvp.horde"
CHAR = "Player-5826-0ABCDEF1"

# item id: (name, quality, vendor sell, stack, class, subclass)
ITEMS = {
    2447: ("Peacebloom", 1, 10, 20, 7, 9),
    765: ("Silverleaf", 1, 5, 20, 7, 9),
    2449: ("Earthroot", 1, 10, 20, 7, 9),
    2770: ("Copper Ore", 1, 5, 20, 7, 7),
    2835: ("Rough Stone", 1, 2, 20, 7, 7),
    774: ("Malachite", 2, 100, 20, 7, 7),
    769: ("Chunk of Boar Meat", 1, 4, 10, 7, 8),
    2934: ("Ruined Leather Scraps", 0, 3, 10, 7, 6),
    4865: ("Ruined Pelt", 0, 5, 5, 15, 0),
}
NODES = {1618: ("Peacebloom", 2447), 1617: ("Silverleaf", 765), 1619: ("Earthroot", 2449), 1731: ("Copper Vein", 2770)}
MOBS = {3098: ("Mottled Boar", 1, 3), 3244: ("Plainstrider", 7, 9)}


def lua(v, ind: int = 1) -> str:
    """Python -> Lua table text the way WoW writes SavedVariables."""
    pad = "\t" * ind
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, str):
        return '"' + v.replace("\\", "\\\\").replace('"', '\\"') + '"'
    if isinstance(v, list):
        return "{\n" + "".join(f"{pad}{lua(x, ind + 1)}, -- [{i + 1}]\n" for i, x in enumerate(v)) + "\t" * (ind - 1) + "}"
    if isinstance(v, dict):
        out = []
        for k, x in v.items():
            key = f"[{k}]" if isinstance(k, int) else f'["{k}"]'
            out.append(f"{pad}{key} = {lua(x, ind + 1)},\n")
        return "{\n" + "".join(out) + "\t" * (ind - 1) + "}"
    raise TypeError(type(v))


def _iso(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def addon_db(now_s: int, seed: int = 7) -> dict:
    """GoldIntelDB with a Horde character, its positions, drop records and four finished sessions."""
    r = random.Random(seed)
    positions, drops = {}, {}

    def spot(kind, ref, mp, x, y, name=None, lv=None, n=1):
        x, y = round(x, 2), round(y, 2)
        key = f"{kind}:{ref}:{mp}:{int(x + 0.5)}:{int(y + 0.5)}"
        positions[key] = {"k": kind, "id": ref, "map": mp, "x": x, "y": y, "t": now_s - r.randint(3600, 5 * 86400),
                          "n": n, **({"name": name} if name else {}), **({"lv": lv} if lv else {})}

    for oid, (name, item) in NODES.items():
        for _ in range(14 if oid != 1731 else 8):
            spot("object", oid, 1411, r.uniform(35, 62), r.uniform(10, 70), f"node: {name}", n=r.randint(1, 3))
        w = r.randint(40, 90)
        items = {item: {"d": w, "q": w * r.randint(1, 3)}}
        if oid == 1731:
            items[2835] = {"d": int(w * 0.45), "q": int(w * 0.45) * 2}
            items[774] = {"d": max(1, w // 25), "q": max(1, w // 25)}
        drops[f"object:{oid}"] = {"w": w, "items": items}
    for nid, (name, lo, hi) in MOBS.items():
        mp = 1411 if nid == 3098 else 1413
        for _ in range(20):
            spot("npc", nid, mp, r.uniform(40, 60), r.uniform(20, 60), name, r.randint(lo, hi), n=r.randint(1, 4))
        w = r.randint(60, 120)
        drops[f"npc:{nid}"] = {"w": w, "cw": w, "c": w * r.randint(3, 12),
                               "items": {769: {"d": int(w * 0.6), "q": int(w * 0.6)},
                                         2934: {"d": int(w * 0.3), "q": int(w * 0.3)},
                                         4865: {"d": int(w * 0.1), "q": int(w * 0.1)}}}
    # an off-map coordinate the importer must drop (the addon can report 0-100 only; guard anyway)
    positions["npc:3098:1411:200:50"] = {"k": "npc", "id": 3098, "map": 1411, "x": 200.0, "y": 50.0, "t": now_s, "n": 1}
    sessions = []
    for i, (zone, hrs, items, loot) in enumerate([
            ("Durotar", 1.0, {2447: 34, 765: 28, 2449: 12, 2770: 9, 2835: 5}, 1840),
            ("Durotar", 0.75, {2447: 22, 765: 25, 2449: 15, 769: 11}, 2210),
            ("Durotar", 1.5, {2447: 51, 765: 40, 2449: 19, 2770: 14, 774: 1}, 3120),
            ("The Barrens", 1.25, {769: 31, 2934: 18, 4865: 6}, 6400)]):
        start = now_s - (i + 1) * 86400
        sessions.append({"id": f"{CHAR}-{start}", "char": CHAR, "startT": start, "endT": start + int(hrs * 3600),
                         "startMoney": 1_000_000 + i * 10_000, "endMoney": 1_000_000 + i * 10_000 + loot,
                         "zone": zone, "items": items, "lootCopper": loot, "otherCopper": 0})
    return {
        "schema": 1, "addonVersion": "0.10.7", "clientBuild": "1.60.1.71037",
        "accountKey": "fixture-account", "savedAt": now_s,
        "maps": {1411: "Durotar", 1413: "The Barrens"},
        "items": {iid: {"name": n, "q": q, "sell": s, "stack": st, "cls": c, "sub": sub, "t": now_s}
                  for iid, (n, q, s, st, c, sub) in ITEMS.items()},
        "characters": {CHAR: {"info": {"name": "Grukk", "class": "WARRIOR", "race": "Orc", "level": 14,
                                       "faction": "horde", "region": "us", "guid": CHAR, "t": now_s},
                              "money": {"copper": 1_034_000, "t": now_s}}},
        "positions": positions, "drops": drops, "sessions": sessions,
        "npcLevels": {3098: {"n": "Mottled Boar", "lo": 1, "hi": 3, "t": now_s}},
    }


def addon_export(now_s: int, seed: int = 7) -> bytes:
    return ("GoldIntelDB = " + lua(addon_db(now_s, seed)) + "\n").encode()


def everloot_world(now_ms: int, seed: int = 11) -> list[dict]:
    """Records like /api/corpus/public (kinds npc_sighting, object_sighting, map_bounds)."""
    r = random.Random(seed)
    recs = [{"kind": "map_bounds", "mapId": 1411, "continentId": 1, "left": -4300.0, "top": 1100.0,
             "right": -400.0, "bottom": -4700.0, "capturedAt": _iso(now_ms - 86_400_000)},
            {"kind": "map_bounds", "mapId": 1413, "continentId": 1, "left": -3600.0, "top": 2100.0,
             "right": 3000.0, "bottom": -8500.0, "capturedAt": _iso(now_ms - 86_400_000)}]
    for oid in NODES:
        for _ in range(25):
            recs.append({"kind": "object_sighting", "objectId": oid, "mapId": 1411, "x": r.uniform(30, 65),
                         "y": r.uniform(5, 75), "capturedAt": _iso(now_ms - r.randint(1, 30) * 86_400_000)})
    for nid, (name, lo, hi) in MOBS.items():
        for _ in range(30):
            recs.append({"kind": "npc_sighting", "npcId": nid, "mapId": 1411 if nid == 3098 else 1413,
                         "x": r.uniform(35, 65), "y": r.uniform(15, 65), "positionKind": "npc", "reaction": "hostile",
                         "level": r.randint(lo, hi), "name": name, "capturedAt": _iso(now_ms - r.randint(1, 30) * 86_400_000)})
    # friendly NPCs and legacy unknown positions are not farming targets: the importer skips them
    recs.append({"kind": "npc_sighting", "npcId": 3188, "mapId": 1411, "x": 52.0, "y": 43.0, "positionKind": "npc",
                 "reaction": "friendly", "name": "Master Gadrin", "capturedAt": _iso(now_ms)})
    recs.append({"kind": "npc_sighting", "npcId": 3098, "mapId": 1411, "x": 10.0, "y": 10.0, "positionKind": "unknown",
                 "capturedAt": _iso(now_ms)})
    return recs


def everloot_drops() -> list[dict]:
    """Records like /api/rollups/drops ('kills' = loot windows)."""
    out = []
    for oid, (name, item) in NODES.items():
        out.append({"itemId": item, "sourceObjectId": oid, "sourceName": name, "kills": 1200, "rate": 1.0, "tier": "verified"})
    out.append({"itemId": 2835, "sourceObjectId": 1731, "sourceName": "Copper Vein", "kills": 1200, "rate": 0.48, "tier": "verified"})
    out.append({"itemId": 774, "sourceObjectId": 1731, "sourceName": "Copper Vein", "kills": 1200, "rate": 0.04, "tier": "reported"})
    for nid, (name, _, _) in MOBS.items():
        out.append({"itemId": 769, "sourceNpcId": nid, "sourceName": name, "kills": 800, "rate": 0.55, "tier": "verified"})
        out.append({"itemId": 2934, "sourceNpcId": nid, "sourceName": name, "kills": 800, "rate": 0.28, "tier": "verified"})
    return out


# copper per unit; several listings per item so the market value is well defined
PRICES = {2447: 18, 765: 14, 2449: 30, 2770: 45, 2835: 9, 774: 260, 769: 12, 2934: 6, 4865: 15}


def blizzard_snapshot(seed: int = 3) -> bytes:
    r = random.Random(seed)
    auctions, aid = [], 1_000_000
    for iid, p in PRICES.items():
        for _ in range(12):
            aid += 1
            q = r.choice([5, 10, 20])
            auctions.append({"id": aid, "item": {"id": iid}, "quantity": q,
                             "unit_price": int(p * r.uniform(0.95, 1.25)), "time_left": "LONG"})
    return json.dumps({"auctions": auctions}).encode()


def next_snapshot(first: bytes, seed: int = 55) -> bytes:
    """The same house a while later, as the real AH can produce it (GB-200): some auctions are gone (sold
    out, cancelled or expired), some were partly bought (same id and unit price, smaller quantity), the
    rest are unchanged, and new listings have new, higher ids. An auction never changes price or grows."""
    r = random.Random(seed)
    before = json.loads(first)["auctions"]
    aid = max(a["id"] for a in before)
    out = []
    for a in before:
        x = r.random()
        if x < 0.2:
            continue                                                  # gone
        a = dict(a)
        if x < 0.45 and a["quantity"] > 1:
            a["quantity"] -= r.randint(1, a["quantity"] - 1)          # partly bought
        out.append(a)
    for iid, p in PRICES.items():
        for _ in range(r.randint(1, 3)):                              # fresh listings
            aid += 1
            out.append({"id": aid, "item": {"id": iid}, "quantity": r.choice([5, 10, 20]),
                        "unit_price": int(p * r.uniform(0.95, 1.25)), "time_left": "VERY_LONG"})
    return json.dumps({"auctions": out}).encode()


def _market(market_id: str):
    """canonical_market() for a market id such as forever.us.pvp.horde (or forever.us.pvp.r-<realm>.alliance)."""
    from goldintel.markets import canonical_market
    parts = market_id.split(".")
    realm = parts[3][2:] if len(parts) == 5 and parts[3].startswith("r-") else None
    m = canonical_market(parts[1], parts[2], parts[-1], realm)
    if m.market_id != market_id:
        raise ValueError(f"not a canonical market id: {market_id!r}")
    return m


def load(repo, now_ms: int, market: str = HORDE) -> dict:
    """Everything above into `repo` (addon import, Everloot feeds, two Blizzard snapshots of `market`: the
    second one 1 h 50 min after the first, derived from it as the real AH would change it)."""
    from goldintel.companion.importer import import_export
    from goldintel.ingest.service import IngestService
    from goldintel.sources.community import save_drop_rates, save_world_records
    if repo.get_market(market) is None:
        repo.upsert_market(_market(market))              # the market asked for (it used to be horde always)
    rep = import_export(repo, addon_export(now_ms // 1000), default_ruleset="pvp")
    counts = {"vendor": 0, "npc_sighting": 0, "object_sighting": 0, "map_bounds": 0, "skipped": 0}
    save_world_records(repo, everloot_world(now_ms), counts)
    rates = save_drop_rates(repo, everloot_drops())
    repo.commit()
    ing = IngestService(repo, clock=lambda: now_ms)
    first = blizzard_snapshot(seed=(2 * 3_600_000) % 97)
    for back, doc in ((2 * 3_600_000, first), (600_000, next_snapshot(first))):   # paired for demand
        ing.import_bytes("blizzard_api", doc, market_id=market, observed_at=now_ms - back, scope="commodities")
    return {"import": rep, "everloot": counts, "rates": rates}

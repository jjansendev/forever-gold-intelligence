"""A synthetic realm for the between-characters and session planner tests (SYNTHETIC: no real prices, items or
characters). Three houses (Horde, Neutral, Alliance) scanned daily for a week; three characters on one realm.

Item ids 94xxxxx and recipe id 9400100 are made up. Money is copper."""
from __future__ import annotations

import json

from goldintel.db.repository import SQLiteRepository
from goldintel.ingest.service import IngestService
from goldintel.market.history import DAY_MS
from goldintel.markets import canonical_market
from goldintel.services import Services

NOW = 1_795_000_000_000
H = 3_600_000
HORDE, NEUTRAL, ALLIANCE = "forever.us.pvp.horde", "forever.us.pvp.neutral", "forever.us.pvp.alliance"
HERB, POTION, ORE, ARMOR, CLOTH = 9_400_001, 9_400_002, 9_400_003, 9_400_004, 9_400_005
RECIPE = 9_400_100
REALM = "Synthrealm"

PRICES = {   # unit buyout per house
    HORDE: {HERB: 100, POTION: 1000, ORE: 1000, ARMOR: 1000, CLOTH: 500},
    NEUTRAL: {HERB: 100, POTION: 1000, ORE: 2000, ARMOR: 1000, CLOTH: 500},
    ALLIANCE: {HERB: 100, POTION: 1000, ORE: 1000, ARMOR: 3000, CLOTH: 500},
}


def _scan(ing, market, ts, prices, tag):
    step = int(tag[1:]) % 2 if tag[1:].isdigit() else 0          # listings change daily: demand evidence
    obs = [{"item_id": item, "quantity": 20, "unit_buyout": unit + i + step, "auction_ref": f"{tag}:{item}:{i}"}
           for item, unit in prices.items() for i in range(3)]
    ing.import_bytes("addon", json.dumps({"observed_at": ts, "complete": True, "observations": obs},
                                         sort_keys=True).encode(), parser="json", market_id=market, scope="all")


def build(*, inventory: bool = True) -> Services:
    repo = SQLiteRepository()
    for f in ("horde", "neutral", "alliance"):
        repo.upsert_market(canonical_market("us", "pvp", f))
    ing = IngestService(repo, clock=lambda: NOW)
    for d in range(6, -1, -1):
        ts = NOW - d * DAY_MS - H
        for m, tag in ((HORDE, "h"), (NEUTRAL, "n"), (ALLIANCE, "a")):
            _scan(ing, m, ts - (H if m == NEUTRAL else 0), PRICES[m], f"{tag}{d}")
    names = {HERB: ("Synthetic Herb", 20, 1), POTION: ("Synthetic Draught", 20, 1), ORE: ("Synthetic Ore", 20, 1),
             ARMOR: ("Synthetic Mail Vest", 1, 0), CLOTH: ("Synthetic Cloth", 20, 1)}
    repo.conn.executemany("INSERT OR REPLACE INTO item (item_id, name, stackable, is_commodity, source, updated_at) "
                          "VALUES (?,?,?,?,'test',?)", [(i, n, st, c, NOW) for i, (n, st, c) in names.items()])
    pid = repo.profession_id("Alchemy")
    repo.upsert_recipe(recipe_id=RECIPE, name="Synthetic Draught", profession_id=pid, reagents=[(HERB, 2)],
                       outputs=[(POTION, 1, 1)], source="test", verification="confirmed")
    holder = repo.upsert_character("Holder", "us", faction="horde", realm=REALM, home_market_id=HORDE)
    crafter = repo.upsert_character("Crafter", "us", faction="horde", realm=REALM, home_market_id=HORDE)
    ally = repo.upsert_character("Ally", "us", faction="alliance", realm=REALM, home_market_id=ALLIANCE)
    repo.set_known_recipes(crafter, [RECIPE], NOW - DAY_MS)
    if inventory:
        # CLOTH held 20 days (an older record too); the rest seen now
        repo.replace_inventory(holder, "bank", {CLOTH: 40}, NOW - 20 * DAY_MS)
        repo.replace_inventory(holder, "bank", {CLOTH: 40}, NOW - 2 * H)
        repo.replace_inventory(holder, "bags", {HERB: 10, ORE: 5, ARMOR: 2}, NOW - H)
        repo.replace_inventory(ally, "bags", {HERB: 1}, NOW - H)
    repo.commit()
    svc = Services(repo, clock=lambda: NOW)
    svc.refresh_rollups(NOW - 10 * DAY_MS)
    svc._ids = {"holder": holder, "crafter": crafter, "ally": ally}     # type: ignore[attr-defined]
    return svc


def add_times(svc: Services) -> None:
    """Measured action times (action_time, migration 20) for the Holder: buys, posts and mail takes 10 s apart,
    3 trips between the houses of 120 s, and two craft batches of 4 casts 3 s apart. SYNTHETIC."""
    cid = svc._ids["holder"]                      # type: ignore[attr-defined]
    t0 = NOW - 2 * DAY_MS
    rows = []
    for k, action in enumerate(("buy", "post", "mail")):
        for i in range(6):
            s = t0 + k * H + i * 10_000
            rows.append((cid, action, s, s, 1, None))
    for trip in range(3):
        s = t0 + 5 * H + trip * H
        rows += [(cid, "ah_open_faction", s, s, 1, None), (cid, "ah_close", s + 60_000, s + 60_000, 1, None),
                 (cid, "ah_open_neutral", s + 180_000, s + 180_000, 1, None)]
    for b in range(2):
        s = t0 + 10 * H + b * H
        rows.append((cid, "craft", s, s + 9_000, 4, RECIPE))
    svc.repo.conn.executemany("INSERT INTO action_time VALUES (?,?,?,?,?,?)", rows)
    svc.repo.commit()

"""Community data sources.

auctionhouse.fyi (player scans; public reads need no key). Per openapi.json (2026-11-24):
  GET /api/v1/ah/{market}/{itemKey} -> {market, item, row:[unit|null, qty, observedAtMs]|null,
                                        days:[[epochDay, low, last, qty]], ...}
  US PvP markets: forever.pvp.alliance.us, forever.pvp.horde.us

Everloot (CC BY-SA 4.0 — attribution must be shown where its data appears). Per openapi.json:
  GET /api/rollups/drops   rates[]: sourceNpcId, sourceObjectId, itemId, kills, drops, rate,
                           rateLow, rateHigh, settled, reporters, tier (reported|verified|confirmed)
                           NOTE: kills = loot windows opened; rate = drops/loot windows.
  GET /api/corpus/public?kinds=vendor,npc_sighting,object_sighting
  Limits: 30 req/h per IP without a key (EVERLOOT_API_KEY raises this).
"""
from __future__ import annotations

import json
import os
from typing import Iterator

from ..db.repository import SQLiteRepository, now_ms
from ..ingest.service import IngestService
from ..markets import parse_ahfyi_market
from ..models import clean_name
from .http import HttpClient, HttpError

AHFYI_BASE = "https://auctionhouse.fyi/api/v1"
EVERLOOT_BASE = "https://everloot.app"
US_PVP_MARKETS = ("forever.pvp.alliance.us", "forever.pvp.horde.us")


def ahfyi_item_price(http: HttpClient, market: str, item_key: int) -> dict:
    return http.get_json(f"{AHFYI_BASE}/ah/{market}/{int(item_key)}")


def fetch_ahfyi_item(repo: SQLiteRepository, http: HttpClient, market: str, item_id: int,
                     now: int | None = None) -> dict:
    """One auctionhouse.fyi read: stores the latest observed row as an observation (source 'ahfyi')
    and the daily history in external_daily. Returns {"observation": BatchResult|None, "days": n}."""
    now = now or now_ms()
    m = parse_ahfyi_market(market)
    if repo.get_market(m.market_id) is None:
        repo.upsert_market(m)
    repo.add_market_alias("ahfyi", market, m.market_id, verified=True)
    doc = ahfyi_item_price(http, market, item_id)
    key = str(item_id)
    days = 0
    for d in doc.get("days") or []:
        if not isinstance(d, list) or len(d) < 4 or d[0] is None:
            continue
        day, low, last, qty = (int(x) if x is not None else None for x in d[:4])
        repo.conn.execute(
            """INSERT INTO external_daily VALUES (?,?,?,?,?,?,?,?)
               ON CONFLICT(source, market_id, item_key, day) DO UPDATE SET low=excluded.low, last=excluded.last,
                 quantity=excluded.quantity, fetched_at=excluded.fetched_at""",
            ("ahfyi", m.market_id, key, day, low, last, qty, now))
        days += 1
        own = repo.one("SELECT market_value FROM price_daily WHERE market_id=? AND item_key=? AND day=?",
                       (m.market_id, key, day))
        if own and own["market_value"] and last and abs(last - own["market_value"]) / own["market_value"] > 0.25:
            if not repo.one("SELECT 1 FROM data_quality_issue WHERE kind='source_disagreement' AND market_id=? "
                            "AND item_key=? AND day=?", (m.market_id, key, day)):
                repo.add_quality_issue("source_disagreement",
                                       f"own={own['market_value']}; ahfyi_last={last}", m.market_id, key, day)
    row = doc.get("row")
    obs = None
    if row and row[0] is not None:
        unit, qty, at = int(row[0]), int(row[1]), int(row[2])
        payload = json.dumps({"observed_at": at, "complete": False, "observations": [
            {"item_id": item_id, "quantity": max(1, qty), "unit_buyout": unit,
             "auction_ref": f"fyi-api:{market}:{item_id}:{at}", "listing_count": 1}]}).encode()
        # stored under source 'ahfyi' so that source's reliability/freshness rules apply
        obs = IngestService(repo).import_bytes("ahfyi", payload, parser="json", market_id=m.market_id,
                                               scope="item-list", note=f"auctionhouse.fyi api {market}")
    repo.conn.execute("INSERT OR REPLACE INTO external_fetch VALUES (?,?,?,?,?)",
                      ("ahfyi", m.market_id, key, now, "ok" if (days or obs) else "no_data"))
    repo.commit()
    return {"observation": obs, "days": days}


def import_ahfyi_item(repo: SQLiteRepository, http: HttpClient, market: str, item_id: int):
    """Backwards-compatible wrapper: returns the observation BatchResult (or None)."""
    return fetch_ahfyi_item(repo, http, market, item_id)["observation"]


class Everloot:
    def __init__(self, http: HttpClient | None = None, api_key: str | None = None) -> None:
        self.http = http or HttpClient()
        self.key = api_key or os.environ.get("EVERLOOT_API_KEY")

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.key}"} if self.key else {}

    def pages(self, path: str, params: dict | None = None, list_key: str = "records",
              max_pages: int = 20) -> Iterator[tuple[dict, list]]:
        url = f"{EVERLOOT_BASE}{path}"
        p = {"limit": 5000 if self.key else 500, **(params or {})}
        for _ in range(max_pages):
            doc = self.http.get_json(url, p, self._headers())
            if doc.get("unreachable"):
                raise HttpError(503, url)       # Everloot: lists are empty *because unknown*
            yield doc, doc.get(list_key) or []
            nxt = doc.get("next")
            if not nxt:
                return
            url, p = nxt, None


def save_drop_rates(repo: SQLiteRepository, rates: list[dict]) -> int:
    """Everloot drop rates: drops per loot window opened (their 'kills' counts loot windows)."""
    n = 0
    for r in rates:
        if not r.get("itemId") or not r.get("kills") or r.get("rate") is None:
            continue
        npc, obj = r.get("sourceNpcId"), r.get("sourceObjectId")
        repo.conn.execute(
            "DELETE FROM loot_table_entry WHERE COALESCE(npc_id,-1)=? AND COALESCE(object_id,-1)=? AND item_id=? "
            "AND source LIKE 'everloot:%'", (npc if npc is not None else -1, obj if obj is not None else -1,
                                             int(r["itemId"])))
        repo.conn.execute(
            """INSERT INTO loot_table_entry (npc_id, object_id, item_id, drop_rate, sample_size, source, verification)
               VALUES (?,?,?,?,?,?,?)""",
            (npc, obj, int(r["itemId"]), float(r["rate"]), int(r["kills"]),
             "everloot:rate=drops/loot_windows", r.get("tier") or "reported"))
        if r.get("sourceName") and (npc is not None or obj is not None):
            repo.conn.execute("UPDATE world_position SET name=? WHERE name IS NULL AND kind=? AND ref_id=?",
                              (clean_name(str(r["sourceName"]))[:120], "npc" if npc is not None else "object",
                               npc if npc is not None else obj))
        n += 1
    return n


def sync_everloot_drops(repo: SQLiteRepository, ev: Everloot, max_pages: int = 20) -> int:
    n = 0
    for doc, rates in ev.pages("/api/rollups/drops", list_key="rates", max_pages=max_pages):
        _save_attribution(repo, doc)
        n += save_drop_rates(repo, rates)
    repo.commit()
    return n


def save_disenchant_bands(repo: SQLiteRepository, doc: dict) -> int:
    """Everloot disenchant bands: which materials an item of a class/quality/item-level band gives."""
    if doc.get("unreachable"):
        raise HttpError(503, "everloot disenchant data unreachable")
    n = 0
    for b in doc.get("bands") or []:
        bid = str(b.get("bandId") or f"{b.get('itemClass')}:{b.get('quality')}:{b.get('minLevel')}-{b.get('maxLevel')}")
        mats = [m for m in b.get("materials") or [] if m.get("itemId") and m.get("perDisenchant") is not None]
        repo.conn.execute(
            """INSERT INTO disenchant_band VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(band_id) DO UPDATE SET
               item_class=excluded.item_class, quality=excluded.quality, min_level=excluded.min_level,
               max_level=excluded.max_level, label=excluded.label, windows=excluded.windows,
               fetched_at=excluded.fetched_at""",
            (bid, b.get("itemClass"), b.get("quality"), b.get("minLevel"), b.get("maxLevel"), b.get("label"),
             b.get("windows"), "everloot", now_ms()))
        repo.conn.execute("DELETE FROM disenchant_material WHERE band_id=?", (bid,))
        for m in mats:
            repo.conn.execute("INSERT INTO disenchant_material VALUES (?,?,?,?)",
                              (bid, int(m["itemId"]), m.get("chance"), float(m["perDisenchant"])))
        n += 1
    _save_attribution(repo, doc)
    repo.commit()
    return n


def _iso_ms(v) -> int:
    """Everloot timestamps are ISO strings ('2026-11-04T12:00:00.000Z'); older data used epoch numbers."""
    if v is None:
        return now_ms()
    if isinstance(v, (int, float)):
        return int(v if v > 1e11 else v * 1000)
    try:
        from datetime import datetime
        return int(datetime.fromisoformat(str(v).replace("Z", "+00:00")).timestamp() * 1000)
    except ValueError:
        return now_ms()


WORLD_KINDS = "vendor,npc_sighting,object_sighting,map_bounds"
POSITION_KINDS = {"npc", "interaction", "vignette", "player"}   # Everloot positionKind values we accept
# fields that would mark a vendor item as bought with something other than gold (Everloot's naming for
# them is UNVERIFIED: checklist C-13); any of them set -> not a gold price
EXTENDED_COST_KEYS = ("extendedCost", "costItems", "currency", "currencies", "itemCost", "tokens")


def save_world_records(repo: SQLiteRepository, recs: list[dict], counts: dict[str, int]) -> None:
    for r in recs:
        k = r.get("kind")
        ts = _iso_ms(r.get("capturedAt"))
        try:
            if k == "vendor" and r.get("vendorNpcId"):
                for it in r.get("items") or []:
                    # GI-044: a 0c price (sold for tokens / another currency) or an extended cost is not a
                    # gold price: counted as skipped, never stored as "free"
                    if it.get("itemId") and (not isinstance(it.get("priceCopper"), (int, float))
                                             or it["priceCopper"] <= 0 or any(it.get(x) for x in EXTENDED_COST_KEYS)):
                        counts["vendor_items_skipped"] = counts.get("vendor_items_skipped", 0) + 1
                        continue
                    if it.get("itemId") and it.get("priceCopper") is not None:
                        repo.add_vendor_price(int(r["vendorNpcId"]), f"npc {r['vendorNpcId']}", int(it["itemId"]),
                                              int(it["priceCopper"]), 1, bool(it.get("limitedStock")), ts, "everloot")
                counts["vendor"] += 1
            elif k in ("npc_sighting", "object_sighting"):
                ref = r.get("npcId") if k == "npc_sighting" else r.get("objectId")
                if ref is None or r.get("mapId") is None or r.get("x") is None or r.get("y") is None:
                    continue
                if k == "npc_sighting" and r.get("positionKind") not in POSITION_KINDS:
                    continue                    # Everloot: legacy unknown positions are not spawn points
                if k == "npc_sighting" and r.get("reaction") == "friendly":
                    continue                    # farming routes are about mobs and nodes
                repo.conn.execute(
                    "INSERT OR IGNORE INTO world_position VALUES (?,?,?,?,?,?,?,?,?)",
                    ("npc" if k == "npc_sighting" else "object", int(ref), clean_name(r.get("name")), int(r["mapId"]),
                     round(float(r["x"]), 2), round(float(r["y"]), 2), r.get("level"), "everloot", ts))
                counts[k] += 1
            elif k == "map_bounds" and r.get("mapId") is not None:
                repo.conn.execute(
                    """INSERT INTO map_bounds VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(map_id) DO UPDATE SET
                       left_=excluded.left_, top_=excluded.top_, right_=excluded.right_, bottom_=excluded.bottom_,
                       captured_at=excluded.captured_at""",
                    (int(r["mapId"]), r.get("continentId"), float(r["left"]), float(r["top"]), float(r["right"]),
                     float(r["bottom"]), "everloot", ts))
                counts["map_bounds"] += 1
        except (TypeError, ValueError, KeyError):
            counts["skipped"] += 1


def sync_everloot_world(repo: SQLiteRepository, ev: Everloot, max_pages: int = 20) -> dict[str, int]:
    """Vendor prices, mob/node positions (coordinates 0-100 per map) and map extents."""
    counts = {"vendor": 0, "npc_sighting": 0, "object_sighting": 0, "map_bounds": 0, "skipped": 0}
    for doc, recs in ev.pages("/api/corpus/public", {"kinds": WORLD_KINDS}, max_pages=max_pages):
        _save_attribution(repo, doc)
        save_world_records(repo, recs, counts)
    repo.commit()
    return counts


def _save_attribution(repo: SQLiteRepository, doc: dict) -> None:
    if doc.get("attribution"):
        repo.set_setting("attribution.everloot", doc["attribution"])

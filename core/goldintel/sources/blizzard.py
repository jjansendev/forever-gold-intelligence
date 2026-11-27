"""Blizzard Battle.net Game Data API client for WoW: Forever.

UNDOCUMENTED by Blizzard; shape per community testing (blizzard.pinta.land/forever,
us.forums.blizzard.com thread 60334, Everloot PR #867), checked 2026-11-24:
  namespace  dynamic-forever-{region}
  rulesets   1 PvP, 2 Normal, 3 Roleplay, 15 Roleplay PvP
  index      /data/wow/ruleset/{id}/auctions/            (trailing slash REQUIRED)
  house      /data/wow/ruleset/{id}/auctions/{houseId}
  commods    /data/wow/ruleset/{id}/auctions/{houseId}/commodities
Every ruleset currently returns the same 15 houses; the ruleset does not filter.

Credentials come only from the environment: BLIZZARD_CLIENT_ID / BLIZZARD_CLIENT_SECRET.
"""
from __future__ import annotations

import base64
import logging
import os
import time
from dataclasses import dataclass

from ..db.repository import SQLiteRepository, now_ms
from ..ingest.service import IngestService
from ..markets import provisional_blizzard_house
from ..models import BatchResult
from .http import HttpClient, HttpError

log = logging.getLogger("goldintel.blizzard")
RULESETS = {"pvp": 1, "normal": 2, "rp": 3, "rppvp": 15}
TOKEN_URL = "https://oauth.battle.net/token"


class MissingCredentials(RuntimeError):
    pass


@dataclass
class HouseRef:
    house_id: int
    name: str


class BlizzardClient:
    def __init__(self, region: str = "us", http: HttpClient | None = None,
                 client_id: str | None = None, client_secret: str | None = None) -> None:
        self.region = region.lower()
        self.http = http or HttpClient()
        self.client_id = client_id or os.environ.get("BLIZZARD_CLIENT_ID")
        self.client_secret = client_secret or os.environ.get("BLIZZARD_CLIENT_SECRET")
        self._token: str | None = None
        self._token_exp = 0.0
        self.base = f"https://{self.region}.api.blizzard.com"

    def _auth(self) -> dict[str, str]:
        if not self.client_id or not self.client_secret:
            raise MissingCredentials("set BLIZZARD_CLIENT_ID and BLIZZARD_CLIENT_SECRET (see docs/INSTALLATION.md)")
        if not self._token or time.time() > self._token_exp - 60:
            basic = base64.b64encode(f"{self.client_id}:{self.client_secret}".encode()).decode()
            r = self.http.request("POST", TOKEN_URL, body=b"grant_type=client_credentials",
                                  headers={"Authorization": f"Basic {basic}",
                                           "Content-Type": "application/x-www-form-urlencoded"}).json()
            self._token = r["access_token"]
            self._token_exp = time.time() + float(r.get("expires_in", 3600))
        return {"Authorization": f"Bearer {self._token}"}

    def _ns(self, kind: str = "dynamic") -> dict[str, str]:
        return {"namespace": f"{kind}-forever-{self.region}", "locale": "en_US"}

    def list_houses(self, ruleset_id: int) -> list[HouseRef]:
        doc = self.http.get_json(f"{self.base}/data/wow/ruleset/{ruleset_id}/auctions/", self._ns(), self._auth())
        return [HouseRef(int(h["id"]), str(h.get("name") or "")) for h in doc.get("auctions", [])]

    def house_raw(self, ruleset_id: int, house_id: int, commodities: bool) -> tuple[bytes, int]:
        path = f"/data/wow/ruleset/{ruleset_id}/auctions/{house_id}" + ("/commodities" if commodities else "")
        r = self.http.get(self.base + path, self._ns(), self._auth())
        return r.body, _last_modified_ms(r.headers.get("last-modified")) or now_ms()

    def item(self, item_id: int, retail_fallback: bool = True) -> tuple[dict | None, str]:
        """Item metadata. ~43% of auctioned ids are missing from Forever static data; the Retail
        static namespace is used as a *flagged* fallback (stats may differ)."""
        try:
            return self.http.get_json(f"{self.base}/data/wow/item/{item_id}",
                                      self._ns("static"), self._auth()), "blizzard_static_forever"
        except HttpError as e:
            if e.status != 404 or not retail_fallback:
                raise
        try:
            return self.http.get_json(f"{self.base}/data/wow/item/{item_id}",
                                      {"namespace": f"static-{self.region}", "locale": "en_US"},
                                      self._auth()), "blizzard_static_retail"
        except HttpError as e:
            if e.status == 404:
                return None, "missing"
            raise


def _last_modified_ms(v: str | None) -> int | None:
    if not v:
        return None
    from email.utils import parsedate_to_datetime
    try:
        return int(parsedate_to_datetime(v).timestamp() * 1000)
    except (TypeError, ValueError):
        return None


def house_market(repo: SQLiteRepository, region: str, house_id: int, name: str) -> str:
    """Market a Blizzard house's data goes to: your verified market if matched, else a provisional one."""
    alias = f"{region}:house:{house_id}"
    known = repo.one("SELECT market_id FROM market_alias WHERE source='blizzard' AND external_id=? AND verified=1",
                     (alias,))
    if known and repo.get_market(known["market_id"]):
        return known["market_id"]
    m = provisional_blizzard_house(region, house_id, name)
    if repo.get_market(m.market_id) is None:
        repo.upsert_market(m)
    repo.add_market_alias("blizzard", alias, m.market_id, verified=False)
    return m.market_id


def item_record(repo: SQLiteRepository, iid: int, doc: dict, src: str, updated_at: int) -> None:
    q = (doc.get("quality") or {}).get("type") if isinstance(doc.get("quality"), dict) else doc.get("quality")
    quality = {"POOR": 0, "COMMON": 1, "UNCOMMON": 2, "RARE": 3, "EPIC": 4, "LEGENDARY": 5}.get(q, q)
    repo.upsert_item(iid, name=doc.get("name"), quality=quality if isinstance(quality, int) else None,
                     item_level=doc.get("level"), required_level=doc.get("required_level"),
                     # Retail's static data has Retail vendor prices (often 10-50x Classic's): never use them
                     vendor_sell=doc.get("sell_price") if src == "blizzard_static_forever" else None,
                     source=src, updated_at=updated_at,
                     verification="reported" if src == "blizzard_static_forever" else "unverified",
                     class_id=_cls(doc.get("class", doc.get("item_class"))),
                     subclass_id=_cls(doc.get("subclass", doc.get("item_subclass"))))


def _cls(v) -> int | None:
    """Item class/subclass id from the data repo (an int) or a Blizzard item document ({'id': n})."""
    v = v.get("id") if isinstance(v, dict) else v
    return v if isinstance(v, int) else None


def sync_auctions(repo: SQLiteRepository, client: BlizzardClient, ruleset: str = "pvp") -> list[tuple[str, str, BatchResult]]:
    """Fetch every house (items + commodities) and import it. Houses are stored as provisional
    markets (forever.us.house-<id>) because the house -> ruleset/faction mapping is unverified."""
    rid = RULESETS[ruleset]
    out = []
    ing = IngestService(repo)
    for h in client.list_houses(rid):
        target = house_market(repo, client.region, h.house_id, h.name)
        for commodities in (False, True):
            raw, ts = client.house_raw(rid, h.house_id, commodities)
            res = ing.import_bytes("blizzard_api", raw, market_id=target, observed_at=ts,
                                   scope="commodities" if commodities else "items",
                                   note=f"ruleset {rid} house {h.house_id} {h.name}")
            out.append((target, "commodities" if commodities else "items", res))
    return out


def sync_item_metadata(repo: SQLiteRepository, client: BlizzardClient, item_ids: list[int]) -> dict[str, int]:
    counts = {"blizzard_static_forever": 0, "blizzard_static_retail": 0, "missing": 0}
    for iid in item_ids:
        doc, src = client.item(iid)
        counts[src] += 1
        if doc is None:
            repo.add_quality_issue("missing_item", f"item {iid} not in Forever or Retail static data", item_key=str(iid))
            continue
        item_record(repo, iid, doc, src, now_ms())
        repo.commit()          # one item at a time: no write lock held while the next item downloads
    repo.commit()
    return counts

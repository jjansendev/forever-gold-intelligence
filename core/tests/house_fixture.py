"""Synthetic scans and Blizzard snapshots for the house-mapping tests (no real market data)."""
from __future__ import annotations

import json
import random

from goldintel.db.repository import SQLiteRepository
from goldintel.ingest.service import IngestService
from goldintel.markets import canonical_market
from goldintel.sources.blizzard import house_market

DAY = 86_400_000
H = 3_600_000
T0 = 20_800 * DAY                      # a UTC midnight
MINE = "forever.us.pvp.horde"
HORDE, ALLIANCE, NEUTRAL = "Horde Auction House", "Alliance Auction House", "Blackwater Auction House"
SKIP = {"house_audit", "house_merge_backup", "sqlite_sequence", "user_setting", "schema_migrations"}


def book(seed: int, n: int = 400, items: int = 300) -> list[tuple]:
    r = random.Random(seed)
    return [(9_000_000 + r.randint(1, items), r.choice([1, 5, 10, 20]), r.randint(50, 50_000)) for _ in range(n)]


def churn(rows: list[tuple], seed: int, keep: float = 0.8, new: int = 60) -> list[tuple]:
    """The same house a little later: some listings gone, some new."""
    r = random.Random(seed)
    return [x for x in rows if r.random() < keep] + book(seed + 10_000, new)


def similar(rows: list[tuple], seed: int, same: float = 0.9) -> list[tuple]:
    """Another house with nearly the same book (same items and prices; a few listings differ by 1c)."""
    r = random.Random(seed)
    return [x if r.random() < same else (x[0], x[1], x[2] + 1) for x in rows]


def new_repo(*markets) -> SQLiteRepository:
    repo = SQLiteRepository()
    for m in markets or (("us", "pvp", "horde"),):
        repo.upsert_market(canonical_market(*m))
    return repo


def scan(repo, at: int, rows: list[tuple], market: str = MINE) -> None:
    obs = [{"item_id": i, "quantity": q, "unit_buyout": u, "auction_ref": f"gi:{at}:{k}"} for k, (i, q, u) in enumerate(rows)]
    IngestService(repo, clock=lambda: at + 1000).import_bytes(
        "addon", json.dumps({"observed_at": at, "complete": True, "observations": obs}).encode(), parser="json", market_id=market)


def snapshot(repo, hid: int, name: str, at: int, rows: list[tuple], ids: list[int] | None = None, region: str = "us") -> str:
    """A Blizzard snapshot of house `hid`, filed where the importer files it (sources/blizzard.house_market)."""
    target = house_market(repo, region, hid, name)
    auctions = [{"id": (ids[k] if ids else hid * 1_000_000 + (at // H % 100_000) * 1000 + k), "item": {"id": i}, "quantity": q,
                 "unit_price": u, "time_left": "LONG"} for k, (i, q, u) in enumerate(rows)]
    IngestService(repo, clock=lambda: at + 1000).import_bytes(
        "blizzard_api", json.dumps({"auctions": auctions}).encode(), market_id=target, observed_at=at, scope="commodities")
    return target


def round_(repo, at: int, mine: list[tuple], houses: list[tuple]) -> None:
    """One scan of yours at `at` and each house's snapshot half an hour later."""
    scan(repo, at, mine)
    for hid, name, rows in houses:
        snapshot(repo, hid, name, at + H // 2, rows)


def dump(repo, skip=SKIP) -> dict:
    """Every row of every table (content, order-free), without the audit trail and settings."""
    out = {}
    for t in [r["name"] for r in repo.query("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]:
        if t in skip:
            continue
        out[t] = sorted(repr(tuple(r.values())) for r in repo.query(f"SELECT * FROM {t}"))
    return out


def audit(repo, kinds=("promote", "demote", "confirm", "undo", "reject")) -> list[tuple]:
    q = ",".join("?" * len(kinds))
    return [(r["kind"], r["actor"], r["house"], r["market_id"]) for r in repo.query(
        f"SELECT kind, actor, house, market_id FROM house_audit WHERE kind IN ({q}) ORDER BY audit_id", kinds)]

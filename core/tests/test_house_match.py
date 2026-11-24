"""Matching Blizzard's numbered houses to your markets from your own scans."""
import json
import random

from goldintel.db.repository import SQLiteRepository
from goldintel.ingest.service import IngestService
from goldintel.markets import canonical_market, provisional_blizzard_house
from goldintel.sources.blizzard import BlizzardClient, sync_auctions
from goldintel.sources.house_match import match_houses
from goldintel.sources.http import HttpClient, Response

NOW = 1_795_000_000_000
MINE = "forever.us.pvp.horde"


def listings(seed, n=400):
    r = random.Random(seed)
    return [(9_000_000 + r.randint(1, 300), r.choice([1, 5, 10, 20]), r.randint(50, 50_000)) for _ in range(n)]


def setup(repo, my_rows, houses):
    repo.upsert_market(canonical_market("us", "pvp", "horde"))
    ing = IngestService(repo, clock=lambda: NOW + 10**9)
    obs = [{"item_id": i, "quantity": q, "unit_buyout": u, "auction_ref": f"gi:{k}"} for k, (i, q, u) in enumerate(my_rows)]
    ing.import_bytes("addon", json.dumps({"observed_at": NOW, "complete": True, "observations": obs}).encode(),
                     parser="json", market_id=MINE)
    for hid, name, rows in houses:
        m = provisional_blizzard_house("us", hid, name)
        repo.upsert_market(m)
        repo.add_market_alias("blizzard", f"us:house:{hid}", m.market_id, verified=False)
        auctions = [{"id": hid * 10_000 + k, "item": {"id": i}, "quantity": q, "unit_price": u, "time_left": "LONG"}
                    for k, (i, q, u) in enumerate(rows)]
        ing.import_bytes("blizzard_api", json.dumps({"auctions": auctions}).encode(), market_id=m.market_id,
                         observed_at=NOW + 1_800_000, scope="commodities")


def test_clear_match_is_merged_and_future_syncs_land_in_your_market():
    repo = SQLiteRepository()
    mine = listings(1)
    same_house = mine[:330] + listings(9, 60)          # 30 min later: most listings still there, some churn
    setup(repo, mine, [(110, "Horde Auction House", same_house), (111, "Horde Auction House", listings(2)),
                       (120, "Alliance Auction House", mine)])          # different faction is never considered
    rep = match_houses(repo, NOW + 3_600_000)
    assert rep[0]["result"] == f"matched forever.us.house-110 -> {MINE}"
    assert repo.get_market("forever.us.house-110") is None
    assert repo.one("SELECT COUNT(*) n FROM auction_observation WHERE market_id=? AND source='blizzard_api'", (MINE,))["n"] > 300
    assert repo.get_market("forever.us.house-111") is not None and repo.get_market("forever.us.house-120") is not None
    # next sync imports house 110 directly into your market
    def transport(method, url, headers, body, timeout):
        if "oauth" in url:
            return Response(200, b'{"access_token":"t","expires_in":3600}')
        if url.split("?")[0].endswith("/auctions/"):
            return Response(200, json.dumps({"auctions": [{"id": 110, "name": "Horde Auction House"}]}).encode())
        return Response(200, json.dumps({"auctions": [{"id": 5, "item": {"id": 2589}, "quantity": 1, "unit_price": 7,
                                                       "time_left": "LONG"}]}).encode())
    res = sync_auctions(repo, BlizzardClient(http=HttpClient(transport, sleep=lambda s: None), client_id="a", client_secret="b"))
    assert {m for m, _, _ in res} == {MINE}


def test_ambiguous_or_weak_overlap_is_not_merged():
    repo = SQLiteRepository()
    mine = listings(1)
    setup(repo, mine, [(110, "Horde Auction House", mine[:150] + listings(3, 250)),
                       (111, "Horde Auction House", mine[150:290] + listings(4, 260))])
    rep = match_houses(repo, NOW)
    assert rep[0]["result"] == "no clear match yet"
    assert repo.get_market("forever.us.house-110") and repo.get_market("forever.us.house-111")


def test_small_scan_is_not_used():
    repo = SQLiteRepository()
    setup(repo, listings(1, 50), [(110, "Horde Auction House", listings(1, 50))])
    assert repo and match_houses(repo, NOW)[0]["result"] == "scan too small to match"

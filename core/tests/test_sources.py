"""M3 tests: source clients against recorded/fake responses (no network).
Response shapes follow the documented/observed formats cited in goldintel/sources/*.py."""
import json

import pytest

from goldintel.db.repository import SQLiteRepository
from goldintel.sources.blizzard import BlizzardClient, MissingCredentials, sync_auctions, sync_item_metadata
from goldintel.sources.community import Everloot, import_ahfyi_item, sync_everloot_drops, sync_everloot_world
from goldintel.sources.http import HttpClient, HttpError, RateLimited, Response, redact


class FakeTransport:
    def __init__(self, routes):
        self.routes, self.calls = routes, []

    def __call__(self, method, url, headers, body, timeout):
        self.calls.append((method, url, headers))
        for prefix, resp in self.routes:
            if url.startswith(prefix):
                r = resp(url) if callable(resp) else resp
                return r
        return Response(404, b"{}")


def J(obj, status=200, headers=None):
    return Response(status, json.dumps(obj).encode(), headers or {})


def client(routes, **kw):
    t = FakeTransport(routes)
    return HttpClient(t, sleep=lambda s: None, **kw), t


# ── http layer ─────────────────────────────────────────────────────────────
def test_retry_on_5xx_then_success():
    seq = iter([Response(503, b""), J({"ok": 1})])
    http, t = client([("https://x", lambda u: next(seq))])
    assert http.get_json("https://x/a") == {"ok": 1} and len(t.calls) == 2


def test_rate_limit_honours_retry_after_and_gives_up_when_too_long():
    http, _ = client([("https://x", J({}, 429, {"retry-after": "3600"}))])
    with pytest.raises(RateLimited) as e:
        http.get("https://x/a")
    assert e.value.retry_after_s == 3600


def test_4xx_not_retried():
    http, t = client([("https://x", J({}, 404))])
    with pytest.raises(HttpError):
        http.get("https://x/a")
    assert len(t.calls) == 1


def test_redact_secrets():
    assert "abc" not in redact("https://h/p?access_token=abc&x=1")


# ── Blizzard ───────────────────────────────────────────────────────────────
HOUSES = {"auctions": [{"key": {"href": "..."}, "name": "Alliance Auction House", "id": 110},
                       {"key": {"href": "..."}, "name": "Blackwater Auction House", "id": 123}]}


def bz_routes():
    items = {"auctions": [{"id": 1, "item": {"id": 15000}, "buyout": 50000, "quantity": 1, "time_left": "LONG"}]}
    comms = {"auctions": [{"id": 2, "item": {"id": 2589}, "unit_price": 150, "quantity": 20, "time_left": "LONG"}]}
    return [
        ("https://oauth.battle.net/token", J({"access_token": "tok", "expires_in": 86399})),
        ("https://us.api.blizzard.com/data/wow/ruleset/1/auctions/?", J(HOUSES)),
        ("https://us.api.blizzard.com/data/wow/ruleset/1/auctions/110/commodities", J(comms)),
        ("https://us.api.blizzard.com/data/wow/ruleset/1/auctions/110", J(items)),
        ("https://us.api.blizzard.com/data/wow/ruleset/1/auctions/123/commodities", J({})),
        ("https://us.api.blizzard.com/data/wow/ruleset/1/auctions/123", J({})),
    ]


def test_blizzard_requires_env_credentials(monkeypatch):
    monkeypatch.delenv("BLIZZARD_CLIENT_ID", raising=False)
    monkeypatch.delenv("BLIZZARD_CLIENT_SECRET", raising=False)
    http, _ = client(bz_routes())
    with pytest.raises(MissingCredentials):
        BlizzardClient(http=http).list_houses(1)


def test_blizzard_sync_pvp_creates_provisional_markets():
    http, t = client(bz_routes())
    repo = SQLiteRepository()
    res = sync_auctions(repo, BlizzardClient(http=http, client_id="id", client_secret="sec"), "pvp")
    assert {m for m, _, _ in res} == {"forever.us.house-110", "forever.us.house-123"}
    m = repo.get_market("forever.us.house-123")
    assert m.provisional and m.house_type == "neutral"
    assert sum(r.accepted for *_, r in res) == 2
    ns_urls = [u for _, u, _ in t.calls if "api.blizzard.com" in u]
    assert all("namespace=dynamic-forever-us" in u for u in ns_urls)
    assert all("/auctions/?" in u for u in ns_urls if u.split("?")[0].endswith("/auctions/"))
    # token requested once and never put in a URL
    assert sum("oauth.battle.net" in u for _, u, _ in t.calls) == 1
    assert not any("=tok" in u or "access_token" in u for _, u, _ in t.calls)
    assert any(h.get("Authorization") == "Bearer tok" for _, _, h in t.calls)


def test_item_metadata_falls_back_to_retail_and_flags_it():
    routes = [("https://oauth.battle.net/token", J({"access_token": "t", "expires_in": 3600})),
              ("https://us.api.blizzard.com/data/wow/item/2589?namespace=static-forever-us",
               J({"name": "Linen Cloth", "quality": {"type": "COMMON"}, "sell_price": 13})),
              ("https://us.api.blizzard.com/data/wow/item/77?namespace=static-us", J({"name": "X", "quality": {"type": "RARE"}})),
              ]
    http, _ = client(routes)
    repo = SQLiteRepository()
    counts = sync_item_metadata(repo, BlizzardClient(http=http, client_id="a", client_secret="b"), [2589, 77, 78])
    assert counts == {"blizzard_static_forever": 1, "blizzard_static_retail": 1, "missing": 1}
    assert repo.items([77])[77]["verification"] == "unverified"
    assert repo.quality_issues("missing_item")


# ── auctionhouse.fyi ───────────────────────────────────────────────────────
def test_ahfyi_item_import():
    at = 1_795_000_000_000
    http, _ = client([("https://auctionhouse.fyi/api/v1/ah/forever.pvp.horde.us/2589",
                       J({"market": "forever.pvp.horde.us", "item": 2589, "row": [140, 600, at],
                          "days": [[20775, 120, 140, 600]], "volume": [], "now": at + 5}))])
    repo = SQLiteRepository()
    r = import_ahfyi_item(repo, http, "forever.pvp.horde.us", 2589)
    assert r.accepted == 1
    obs = repo.observations("forever.us.pvp.horde", "2589", at, at + 1)
    assert obs[0]["source"] == "ahfyi" and obs[0]["unit_buyout"] == 140
    assert import_ahfyi_item(repo, http, "forever.pvp.horde.us", 2589) is not None  # dedup -> duplicate batch


def test_ahfyi_no_observation_returns_none():
    http, _ = client([("https://auctionhouse.fyi", J({"row": None}))])
    assert import_ahfyi_item(SQLiteRepository(), http, "forever.pvp.alliance.us", 1) is None


# ── Everloot ───────────────────────────────────────────────────────────────
def test_everloot_drops_paging_and_attribution():
    p2 = "https://everloot.app/api/rollups/drops?offset=1"
    routes = [
        (p2, J({"rates": [{"sourceNpcId": 5, "itemId": 2589, "kills": 40, "drops": 10, "rate": 0.25, "tier": "verified"}],
                "next": None})),
        ("https://everloot.app/api/rollups/drops", J({"rates": [
            {"sourceNpcId": 5, "itemId": 2592, "kills": 100, "drops": 30, "rate": 0.3, "tier": "confirmed"},
            {"sourceNpcId": 6, "itemId": 1, "kills": 0, "drops": 0, "rate": 0}],
            "attribution": {"licence": "CC BY-SA 4.0"}, "next": p2})),
    ]
    http, _ = client(routes)
    repo = SQLiteRepository()
    assert sync_everloot_drops(repo, Everloot(http)) == 2
    rows = repo.query("SELECT * FROM loot_table_entry ORDER BY item_id")
    assert rows[0]["verification"] == "verified" and rows[0]["sample_size"] == 40
    assert repo.get_setting("attribution.everloot")["licence"] == "CC BY-SA 4.0"


def test_everloot_unreachable_is_not_treated_as_empty():
    http, _ = client([("https://everloot.app", J({"unreachable": True, "rates": []}))])
    with pytest.raises(HttpError):
        sync_everloot_drops(SQLiteRepository(), Everloot(http))


def test_everloot_world_positions_and_vendors():
    """Record shapes per everloot.app/docs/api/records/* (capturedAt is an ISO string)."""
    http, _ = client([("https://everloot.app/api/corpus/public", J({"records": [
        {"kind": "vendor", "vendorNpcId": 1, "capturedAt": "2026-11-04T12:00:00.000Z", "items": [{"itemId": 3371, "priceCopper": 4}]},
        {"kind": "npc_sighting", "npcId": 9, "name": "Boar", "mapId": 1411, "x": 50.1, "y": 40.2, "level": 5,
         "positionKind": "npc", "reaction": "hostile", "capturedAt": "2026-11-04T12:00:00.000Z"},
        {"kind": "npc_sighting", "npcId": 11, "name": "Guard", "mapId": 1411, "x": 5, "y": 5,
         "positionKind": "npc", "reaction": "friendly", "capturedAt": "2026-11-04T12:00:00.000Z"},   # not farmable
        {"kind": "npc_sighting", "npcId": 12, "name": "Old", "mapId": 1411, "x": 5, "y": 5,
         "capturedAt": "2026-11-04T12:00:00.000Z"},         # legacy unknown position kind -> not a spawn point
        {"kind": "object_sighting", "objectId": 1731, "name": "Copper Vein", "mapId": 1411, "x": 10, "y": 20,
         "capturedAt": "2026-11-04T12:00:00.000Z"},
        {"kind": "map_bounds", "mapId": 1411, "continentId": 1, "left": -2000, "top": 1000, "right": 1500, "bottom": -1350,
         "capturedAt": "2026-11-04T12:00:00.000Z"},
        {"kind": "npc_sighting", "npcId": 10, "capturedAt": "2026-11-04T12:00:00.000Z"},  # no coordinates -> skipped
    ], "next": None}))])
    repo = SQLiteRepository()
    c = sync_everloot_world(repo, Everloot(http))
    assert c == {"vendor": 1, "npc_sighting": 1, "object_sighting": 1, "map_bounds": 1, "skipped": 0}
    assert repo.vendor_buy_prices()[3371][0] == 4
    row = repo.one("SELECT captured_at FROM world_position WHERE ref_id=9")
    assert row["captured_at"] == 1_793_793_600_000
    assert repo.one("SELECT right_ - left_ w FROM map_bounds WHERE map_id=1411")["w"] == 3500


def test_everloot_world_sync_resumes_within_rate_budget(tmp_path):
    import os
    from goldintel.sources.everloot_sync import run_world_sync
    db = str(tmp_path / "w.db")
    SQLiteRepository(db).close()
    rec = lambda i: {"kind": "object_sighting", "objectId": i, "name": "Vein", "mapId": 1, "x": i % 100, "y": 1,  # noqa: E731
                     "capturedAt": "2026-11-04T12:00:00.000Z"}

    def page(url):
        off = int(url.split("offset=")[1].split("&")[0])
        recs = [rec(off + i) for i in range(2)] if off < 6 else []
        return J({"records": recs, "total": 6, "next": f"https://everloot.app/api/corpus/public?offset={off + 2}" if off + 2 < 6 else None})
    http, t = client([("https://everloot.app/api/corpus/public", page)])
    os.environ.pop("EVERLOOT_API_KEY", None)
    st = run_world_sync(db, http=http, max_pages=2, clock=lambda: 1000)
    assert st["state"] == "waiting" and st["offset"] == 4 and len(t.calls) == 2      # budget used; resumes later
    st = run_world_sync(db, http=http, max_pages=2, clock=lambda: 2000)
    assert st["state"] == "complete" and st["offset"] == 6 and st["counts"]["object_sighting"] == 6
    assert run_world_sync(db, http=http, max_pages=2, clock=lambda: 3000)["state"] == "complete"
    assert len(t.calls) == 3                                                          # no refetch within a day

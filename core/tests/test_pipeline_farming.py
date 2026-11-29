"""Farming Rankings and Farming Routes end to end on realistic data (farming_fixture.py): the addon's
positions, drop records and sessions through the SavedVariables importer, Everloot's feeds through
their savers, prices from a Blizzard snapshot, then the API the two pages call."""
import json

import pytest

import farming_fixture as F
from goldintel.api.server import App
from goldintel.db.repository import SQLiteRepository, now_ms

NOW = now_ms()          # the App reads prices with the real clock


@pytest.fixture(scope="module")
def app(tmp_path_factory):
    db = str(tmp_path_factory.mktemp("farm") / "farm.db")
    repo = SQLiteRepository(db)
    out = F.load(repo, NOW)
    from goldintel.services import Services
    Services(repo, lambda: NOW).refresh_rollups()
    repo.close()
    a = App(db)
    a.loaded = out
    return a


def get(app, path, **q):
    return app.dispatch("GET", path, {"market": F.HORDE, **{k: str(v) for k, v in q.items()}}, b"")


def test_fixture_imports_like_the_addon(app):
    rep = app.loaded["import"]
    assert rep.sessions == 4 and rep.characters == 1
    assert rep.positions == 90                          # the off-map coordinate (x=200) is dropped
    assert app.loaded["everloot"]["npc_sighting"] == 60  # friendly NPCs and unknown positions skipped
    assert app.loaded["everloot"]["map_bounds"] == 2


def test_farming_rankings(app):
    d = get(app, "/api/farming")
    r = d["rankings"]
    zones = {z["zone"]: z for z in r["highest_gph"]}
    assert set(zones) == {"Durotar", "The Barrens"}
    assert zones["Durotar"]["sessions"] == 3 and zones["Durotar"]["evidence"] == "observed"
    assert zones["The Barrens"]["evidence"] == "observed (few sessions)"
    assert zones["Durotar"]["category"] == "herb" and zones["The Barrens"]["category"] == "cooking"
    assert [z["zone"] for z in r["profession_materials"]] == ["Durotar"]
    assert len(d["sessions"]) == 4
    for s in d["sessions"]:
        assert s["item_value_priced_share"] == 1.0 and not s["unpriced_items"]
        assert s["gph_net_estimated"] > s["gph_raw"] > 0 and s["data_as_of"]
    # first Durotar session (1 h): coin 1840 + items valued from the snapshot, minus the AH cut
    first = min((s for s in d["sessions"] if s["zone"] == "Durotar"), key=lambda s: s["hours"] != 1.0)
    assert first["raw_gold"] == 1840 and first["hours"] == 1.0
    assert 34 * 18 <= first["item_value"] <= 2 * (34 * 18 + 28 * 14 + 12 * 30 + 9 * 45 + 5 * 9)


def test_world_maps_and_level_filter(app):
    w = get(app, "/api/world")
    maps = {m["name"]: m for m in w["maps"]}
    assert maps["Durotar"]["things"] == 5 and maps["Durotar"]["with_drops"] == 5 and maps["Durotar"]["has_bounds"]
    d = get(app, "/api/world", map_id=1411)
    things = {t["ref_id"]: t for t in d["things"]}
    boar = things[3098]
    assert (boar["min_level"], boar["max_level"], boar["level_source"]) == (1, 3, "you")
    assert boar["coin"]["used"] and boar["coin"]["source"] == "your loot"
    assert set(boar["sources"].split(",")) == {"addon", "everloot"}
    # Everloot's larger sample gives the rate; your own loot gives the stack size
    pb = things[1618]["materials"][0]
    assert pb["source"].startswith("Everloot (stack size from your loot") and pb["avg_qty"] >= 1
    # a level 11-17 character: the level 1-3 boars go, nodes (no level) stay
    d = get(app, "/api/world", map_id=1411, level_min=11, level_max=17)
    assert {t["ref_id"] for t in d["things"]} == {1617, 1618, 1619, 1731}


def test_route_plan_and_estimate(app):
    r = get(app, "/api/farming/route", map_id=1411, refs="object:1618,object:1617,object:1619,object:1731")
    assert r["route"] and r["map_yards"] == [3900, 5800] and r["zone"] == "Durotar"
    assert 1 <= len(r["stops"]) <= 30 and sum(s["spots"] for s in r["stops"]) == len(r["points"])
    ev = r["evaluation"]
    assert ev["gold_per_hour"] is None and ev["loop_value"] > 0
    assert ev["notes"][0].startswith("enter your speed")          # map size is known: only speed is missing
    r = get(app, "/api/farming/route", map_id=1411, refs="object:1618,object:1617,object:1619,object:1731",
            speed=7, gather_s=5)
    ev = r["evaluation"]
    assert ev["loop_minutes"] and ev["gold_per_hour"] > 0
    assert not any("stack size per drop unknown" in n for n in ev["notes"])
    assert ev["your_sessions_here"]["sessions"] == 3
    mob = get(app, "/api/farming/route", map_id=1413, refs="npc:3244", speed=7, kill_s=20)["evaluation"]
    assert mob["coin_per_loop"] > 0 and mob["gold_per_hour"] > 0


def test_active_route_round_trip(app):
    body = json.dumps({"map_id": 1411, "refs": ["object:1618", "object:1617"], "name": "Durotar herbs", "speed": "7"}).encode()
    a = app.dispatch("POST", "/api/farming/route/active", {}, body)["active"]
    assert a["map_id"] == 1411 and a["stops"] >= 2
    assert app.dispatch("POST", "/api/farming/route/active", {}, json.dumps({"clear": True}).encode())["active"] is None


def test_second_snapshot_is_one_the_real_auction_house_can_produce():
    """GB-200: the second snapshot used to reuse every auction id with a new price (91/108) and larger
    quantities (36/108). Now each auction either vanished, was partly bought (same price, fewer units) or
    is unchanged, and new listings have new ids."""
    first = F.blizzard_snapshot(seed=(2 * 3_600_000) % 97)
    a = {x["id"]: x for x in json.loads(first)["auctions"]}
    b = {x["id"]: x for x in json.loads(F.next_snapshot(first))["auctions"]}
    kept, new = set(a) & set(b), set(b) - set(a)
    assert all(b[i]["unit_price"] == a[i]["unit_price"] and b[i]["item"] == a[i]["item"] for i in kept)
    assert all(b[i]["quantity"] <= a[i]["quantity"] for i in kept)
    assert min(new) > max(a)
    gone = set(a) - set(b)
    partial = {i for i in kept if b[i]["quantity"] < a[i]["quantity"]}
    assert gone and partial and new and kept - partial


def test_load_honours_the_market_argument(tmp_path):
    from goldintel.db.repository import SQLiteRepository as Repo
    repo = Repo(str(tmp_path / "a.db"))
    ally = "forever.us.pvp.alliance"
    assert repo.get_market(ally) is None
    F.load(repo, NOW, market=ally)
    assert repo.get_market(ally) is not None
    rows = repo.query("SELECT market_id, COUNT(DISTINCT batch_id) n FROM auction_observation "
                      "WHERE source='blizzard_api' GROUP BY market_id")
    assert [(r["market_id"], r["n"]) for r in rows] == [(ally, 2)]
    repo.close()

"""Farming route -> stops for the in-game map, the active route, and its place in GoldIntelData.lua."""
import math
import random

from goldintel.companion import datafile
from goldintel.db.repository import SQLiteRepository
from goldintel.farming.engine import plan_route, route_stops
from goldintel.services import Services


def pts(n=120, seed=1):
    r = random.Random(seed)
    out = []
    for c in range(8):                                   # 8 clusters of spots around the map
        cx, cy = 15 + 70 * r.random(), 15 + 70 * r.random()
        for _ in range(n // 8):
            out.append({"x": cx + r.uniform(-1.5, 1.5), "y": cy + r.uniform(-1.5, 1.5), "kind": "object", "name": f"Herb {c % 3}"})
    return out


def test_stops_follow_the_tour_and_are_capped():
    p = pts()
    rt = plan_route([(q["x"], q["y"]) for q in p], map_width_yards=3000, map_height_yards=2000)
    stops = route_stops(p, rt["order"], map_width_yards=3000, map_height_yards=2000)
    assert 6 <= len(stops) <= 30
    assert sum(s["spots"] for s in stops) == len(p)
    assert [s["n"] for s in stops] == list(range(1, len(stops) + 1))
    assert all(0 <= s["x"] <= 100 and 0 <= s["y"] <= 100 and s["what"].startswith("Herb") for s in stops)
    many = route_stops(p, rt["order"], map_width_yards=30000, map_height_yards=20000, max_stops=5)
    assert len(many) <= 5


def test_unknown_map_size_uses_percent_radius():
    p = pts(40, seed=3)
    rt = plan_route([(q["x"], q["y"]) for q in p])
    stops = route_stops(p, rt["order"])
    assert 1 <= len(stops) <= 30 and sum(s["spots"] for s in stops) == 40


def world(repo):
    p = pts()
    for i, q in enumerate(p):
        repo.conn.execute("INSERT INTO world_position VALUES (?,?,?,?,?,?,?,?,?)",
                          ("object", 1617 + (i % 2), "Silverleaf" if i % 2 else "Peacebloom", 1411, q["x"], q["y"], None, "everloot", 0))
    repo.conn.execute("INSERT OR REPLACE INTO map_name VALUES (1411, 'Durotar', 'test')")
    repo.conn.execute("INSERT INTO map_bounds (map_id, left_, top_, right_, bottom_, source, captured_at) VALUES (1411, 0, 0, 3000, 2000, 'test', 0)")
    repo.commit()


def test_active_route_is_written_for_the_addon():
    repo = SQLiteRepository()
    world(repo)
    svc = Services(repo)
    a = svc.set_active_route({"map_id": 1411, "refs": [("object", 1617), ("object", 1618)], "name": "Herbs"})
    assert a["stops"] >= 3 and svc.active_route()["name"] == "Herbs"
    d = datafile.build(svc)
    r = d["route"]
    assert r["map"] == 1411 and r["zone"] == "Durotar" and r["yards"] == [3000, 2000] and len(r["stops"]) == a["stops"]
    x, y, spots, what = r["stops"][0]
    assert 0 <= x <= 100 and spots >= 1 and isinstance(what, str)
    assert 'route={map=1411' in datafile.render(d).replace(" ", "")
    svc.set_active_route(None)
    assert "route" not in datafile.build(svc)


def test_route_endpoint(tmp_path):
    import json
    from goldintel.api.server import App
    db = str(tmp_path / "r.db")
    repo = SQLiteRepository(db)
    world(repo)
    repo.close()
    app = App(db)
    out = app.dispatch("POST", "/api/farming/route/active", {}, json.dumps({"map_id": 1411, "refs": ["object:1617"], "name": "P"}).encode())
    assert out["active"]["map_id"] == 1411
    assert app.dispatch("GET", "/api/farming/route/active", {}, b"")["active"]["name"] == "P"
    assert app.dispatch("POST", "/api/farming/route/active", {}, json.dumps({"clear": True}).encode())["active"] is None

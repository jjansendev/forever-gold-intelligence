"""P3-08 feature gaps (GI-096, GI-053 remainder, GI-091) and P5-06 pieces with a server side (GI-082):
watchlist remove, portfolio close/sell/delete with the realised result, realised farming income,
the bundled recipe snapshot for an offline first run, and the Neutral ⇄ Faction empty state."""
import json
import shutil
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

from make_sample_db import build  # noqa: E402

from goldintel import supervisor  # noqa: E402
from goldintel.api.server import ApiError, App  # noqa: E402
from goldintel.db.repository import SQLiteRepository  # noqa: E402
from goldintel.farming.realized import by_zone, realized_by_session  # noqa: E402

HORDE = "forever.us.pvp.horde"
NEUTRAL = "forever.us.pvp.neutral"
HOUR = 3_600_000


@pytest.fixture(scope="module")
def sample(tmp_path_factory):
    return build(str(tmp_path_factory.mktemp("fg") / "sample.db"))


@pytest.fixture
def db(sample, tmp_path):
    p = str(tmp_path / "copy.db")
    shutil.copy(sample, p)
    return p


@pytest.fixture(autouse=True)
def fresh_registry():
    supervisor.reset()
    yield
    supervisor.reset()


def call(app, method, path, query=None, body=b""):
    return app.dispatch(method, path, query or {}, body if isinstance(body, bytes) else json.dumps(body).encode())


# ── watchlist remove ────────────────────────────────────────────────────────
def test_watchlist_add_and_remove(db):
    app = App(db)
    keys = lambda: {(w["market_id"], w["item_key"]) for w in call(app, "GET", "/api/watchlist")}  # noqa: E731
    before = keys()
    call(app, "POST", "/api/watchlist", body={"market_id": HORDE, "item_key": "2589"})
    call(app, "POST", "/api/watchlist", body={"market_id": NEUTRAL, "item_key": "2589"})
    assert keys() == before | {(HORDE, "2589"), (NEUTRAL, "2589")}
    assert call(app, "POST", "/api/watchlist/delete", body={"market_id": HORDE, "item_key": "2589"}) == {"ok": True}
    assert keys() == before | {(NEUTRAL, "2589")}          # only that one, at that market
    with pytest.raises(ApiError) as e:                      # already gone: says so
        call(app, "POST", "/api/watchlist/delete", body={"market_id": HORDE, "item_key": "2589"})
    assert e.value.status == 404


def test_watchlist_rejects_bad_input_with_400(db):
    app = App(db)
    for body in ({"market_id": HORDE}, {"market_id": HORDE, "item_key": ""}, {"market_id": "nope", "item_key": "1"}):
        with pytest.raises(ApiError) as e:
            call(app, "POST", "/api/watchlist", body=body)
        assert e.value.status == 400                        # was a 500 KeyError without item_key (APP-014)
    with pytest.raises(ApiError) as e:
        call(app, "POST", "/api/watchlist/delete", body={"market_id": HORDE})
    assert e.value.status == 400


# ── portfolio close / sell / delete ─────────────────────────────────────────
def _position(app, qty=10, cost="1g"):
    call(app, "POST", "/api/portfolio", body={"market_id": HORDE, "item_key": "2589", "quantity": qty, "unit_cost": cost})
    return max(p["position_id"] for p in call(app, "GET", "/api/portfolio")["positions"])


def test_partial_sale_on_the_ah_splits_the_position_and_records_the_realised_result(db):
    app = App(db)
    d0 = call(app, "GET", "/api/portfolio")
    pid = _position(app)                                    # 10 at 1g = 10g cost
    r = call(app, "POST", f"/api/portfolio/{pid}/close", body={"quantity": 4, "unit_sale": "1g 50s", "sold_via": "ah"})
    # faction house: 5% cut of 15000 = 750 per unit -> 14250 received per unit
    assert r["unit_sale"] == 15000 - 750 == 14250
    assert r["realized"] == (14250 - 10000) * 4 == 17000
    d = call(app, "GET", "/api/portfolio")
    by = {p["position_id"]: p for p in d["positions"]}
    assert by[pid]["status"] == "open" and by[pid]["quantity"] == 6      # the rest stays open
    sold = by[r["position_id"]]
    assert sold["status"] == "sold" and sold["quantity"] == 4 and sold["unit_sale"] == 14250 and sold["closed_at"]
    assert sold["realized"] == 17000 and d["realized_total"] - d0["realized_total"] == 17000
    assert d["open_cost"] - d0["open_cost"] == 6 * 10000   # only what's still open


def test_full_close_at_a_received_price_and_write_off(db):
    app = App(db)
    d0 = call(app, "GET", "/api/portfolio")
    a, b = _position(app, 3, "2g"), _position(app, 2, "50s")
    r = call(app, "POST", f"/api/portfolio/{a}/close", body={"unit_sale": "1g 80s", "sold_via": "net"})
    assert r["position_id"] == a and r["realized"] == (18000 - 20000) * 3 == -6000      # a loss is a loss
    call(app, "POST", f"/api/portfolio/{b}/close", body={"status": "written_off"})
    d = call(app, "GET", "/api/portfolio")
    by = {p["position_id"]: p for p in d["positions"]}
    assert by[b]["status"] == "written_off" and by[b]["realized"] == -2 * 5000
    assert d["realized_total"] - d0["realized_total"] == -6000 - 10000 and d["open_cost"] == d0["open_cost"]
    with pytest.raises(ApiError) as e:                      # closing twice
        call(app, "POST", f"/api/portfolio/{a}/close", body={"unit_sale": "1g"})
    assert e.value.status == 409


def test_neutral_house_cut_and_bad_close_input(db):
    app = App(db)
    call(app, "POST", "/api/portfolio", body={"market_id": NEUTRAL, "item_key": "2589", "quantity": 2, "unit_cost": "1g"})
    pid = max(p["position_id"] for p in call(app, "GET", "/api/portfolio")["positions"])
    for body, status in (({"quantity": 3, "unit_sale": "1g"}, 400), ({"quantity": 0, "unit_sale": "1g"}, 400),
                         ({"unit_sale": "lots"}, 400), ({}, 400), ({"status": "gifted"}, 400),
                         ({"unit_sale": "1g", "sold_via": "mail"}, 400)):
        with pytest.raises(ApiError) as e:
            call(app, "POST", f"/api/portfolio/{pid}/close", body=body)
        assert e.value.status == status, body
    with pytest.raises(ApiError) as e:
        call(app, "POST", "/api/portfolio/99999/close", body={"unit_sale": "1g"})
    assert e.value.status == 404
    r = call(app, "POST", f"/api/portfolio/{pid}/close", body={"unit_sale": "2g", "sold_via": "ah"})
    assert r["unit_sale"] == 20000 - 3000                  # 15% at the neutral house


def test_delete_a_position_entered_by_mistake(db):
    app = App(db)
    pid = _position(app)
    assert call(app, "POST", f"/api/portfolio/{pid}/delete", body={}) == {"ok": True}
    assert all(p["position_id"] != pid for p in call(app, "GET", "/api/portfolio")["positions"])
    with pytest.raises(ApiError) as e:
        call(app, "POST", f"/api/portfolio/{pid}/delete", body={})
    assert e.value.status == 404


# ── realised farming income ─────────────────────────────────────────────────
def _farm(repo, sid, start, hours, items, coin=0, consumables=0, zone="Test Zone"):
    repo.conn.execute("INSERT INTO farming_session (session_id, started_at, ended_at, consumables_cost, zone, notes, source) "
                      "VALUES (?,?,?,?,?,?,?)", (sid, start, start + int(hours * HOUR), consumables, zone,
                                                 json.dumps({"lootCopper": coin}), "test"))
    for iid, q in items.items():
        repo.conn.execute("INSERT INTO farming_session_item VALUES (?,?,?)", (sid, iid, q))


def _mail(repo, kind, t, iid, qty, net=None, gross=None, cut=None, n=[0]):
    n[0] += 1
    cid = repo.one("SELECT character_id FROM character LIMIT 1")["character_id"]
    repo.conn.execute("INSERT INTO auction_mail (character_id, kind, occurred_at, item_id, quantity, gross, cut, net, fingerprint) "
                      "VALUES (?,?,?,?,?,?,?,?,?)", (cid, kind, t, iid, qty, gross, cut, net, f"t{n[0]}"))


def test_realised_income_matches_sales_first_in_first_out_and_skips_bought_units(tmp_path):
    repo = SQLiteRepository(str(tmp_path / "r.db"))
    repo.conn.execute("INSERT INTO character (name, realm, region) VALUES ('Farmer', 'Forever', 'us')")
    T = 1_000 * HOUR
    _farm(repo, 1, T, 2, {100: 10}, coin=5000, consumables=1000)          # 10 units, 2 h
    _mail(repo, "purchase", T + 3 * HOUR, 100, 5)                         # 5 bought to flip
    _farm(repo, 2, T + 5 * HOUR, 1, {100: 4})                              # 4 more, 1 h
    _mail(repo, "sale", T + 1 * HOUR, 100, 2, net=1900)                   # during session 1: its units
    _mail(repo, "sale", T + 6 * HOUR, 100, 12, net=12000)                  # 8 left of #1, then 4 of the bought
    _mail(repo, "sale", T + 7 * HOUR, 100, 3, gross=3000, cut=150)        # bought 1 left, then 2 of #2
    _mail(repo, "sale", T + 8 * HOUR, 100, 1)                              # no amount: counted as sold, no value
    repo.commit()
    r = realized_by_session(repo)
    s1, s2 = r[1], r[2]
    assert s1["units_looted"] == 10 and s1["units_sold"] == 10 and s1["sold_share"] == 1.0
    assert s1["ah_sales"] == 1900 + 12000 * 8 // 12 == 9900
    assert s1["realized_total"] == 5000 + 9900 - 1000 == 13900 and s1["realized_gph"] == 13900 / 2
    assert s2["units_sold"] == 3 and s2["units_sold_no_amount"] == 1
    assert s2["ah_sales"] == (3000 - 150) * 2 // 3 == 1900 and s2["realized_gph"] == 1900
    assert s2["sold_share"] == 0.75
    z = by_zone([{"session_id": 1, "zone": "Test Zone"}, {"session_id": 2, "zone": "Test Zone"}], r)
    assert z["Test Zone"]["realized_gph"] == round((13900 + 1900) / 3)    # pooled over 3 hours
    assert z["Test Zone"]["sold_share"] == round(13 / 14, 3)


def test_a_sale_before_the_loot_is_not_matched(tmp_path):
    repo = SQLiteRepository(str(tmp_path / "r.db"))
    repo.conn.execute("INSERT INTO character (name, realm, region) VALUES ('Farmer', 'Forever', 'us')")
    T = 1_000 * HOUR
    _mail(repo, "sale", T - HOUR, 100, 5, net=5000)                        # old stock, sold before the session
    _farm(repo, 1, T, 1, {100: 5})
    repo.commit()
    r = realized_by_session(repo)[1]
    assert r["units_sold"] == 0 and r["ah_sales"] == 0 and r["realized_gph"] == 0


def test_farming_page_shows_realised_next_to_the_estimate(db):
    repo = SQLiteRepository(db)
    s = repo.one("SELECT session_id, started_at, ended_at, zone FROM farming_session WHERE ended_at IS NOT NULL "
                 "ORDER BY started_at LIMIT 1")    # the oldest: first in, first out
    iid = repo.one("SELECT item_id FROM farming_session_item WHERE session_id=?", (s["session_id"],))
    if iid is None:
        repo.conn.execute("INSERT INTO farming_session_item VALUES (?, 2589, 5)", (s["session_id"],))
        iid = {"item_id": 2589}
    _mail(repo, "sale", s["ended_at"] + HOUR, iid["item_id"], 1, net=777)
    repo.commit()
    d = call(App(db), "GET", "/api/farming", {"market": HORDE})
    sess = next(x for x in d["sessions"] if x["session_id"] == s["session_id"])
    assert sess["realized"]["units_sold"] == 1 and sess["realized_sales"] == sess["realized"]["ah_sales"] > 0
    assert "gph_net_estimated" in sess and "realized_gph" in sess["realized"]
    zone = next(z for z in d["rankings"]["highest_gph"] if z["zone"] == s["zone"])
    assert "realized_gph" in zone and "vendor" in d["realized_basis"].lower()
    # the zone uses the session table's rule (UI review H2): a figure only from sessions whose own figure is shown
    shown = [x for x in d["sessions"] if x["zone"] == s["zone"] and x["gph"]["gph_realised_so_far"] is not None]
    assert (zone["realized_gph"] is None) == (not shown)
    if not shown:
        assert zone["realised_note"] in {x["gph"]["realised_note"] for x in d["sessions"] if x["zone"] == s["zone"]} \
            or zone["realised_note"].startswith("no session here")


# ── planner: bundled recipe snapshot for an offline first run (GI-053) ─────────
@pytest.mark.perf  # wall-clock bound (GB-185)
def test_planner_works_offline_from_the_bundled_snapshot(tmp_path, monkeypatch):
    from goldintel.services import Services
    from goldintel.sources import catalog_fetch, hub

    def offline(*a, **k):
        raise AssertionError("no network on the first run when the snapshot is there")
    monkeypatch.setattr(hub, "ensure_recipe_catalog", offline)
    meta = catalog_fetch.bundled_meta()
    assert meta and meta["build"] and len(meta["sha256"]) == 64
    repo = SQLiteRepository(str(tmp_path / "p.db"))
    t0 = time.monotonic()
    d = Services(repo).leveling(None, None, "Alchemy", 60)
    assert time.monotonic() - t0 < Services.BUNDLED_WAIT_S + 2
    assert d.get("plan") is not None and d["recipes_in_database"] > 0
    assert d["recipe_source"]["kind"] == "bundled" and d["recipe_source"]["build"] == meta["build"]
    assert repo.get_setting("recipes.bundled")["sha256"] == meta["sha256"]
    assert repo.get_setting("hub.recipes_sha") is None      # so the data-repo sync still replaces it


def test_bundled_snapshot_checksum_is_enforced(tmp_path, monkeypatch):
    from goldintel.sources import catalog_fetch
    real = catalog_fetch.bundled_meta()
    monkeypatch.setattr(catalog_fetch, "bundled_meta", lambda: {**real, "sha256": "0" * 64})
    repo = SQLiteRepository(str(tmp_path / "p.db"))
    assert "checksum" in catalog_fetch.import_bundled(repo)
    assert repo.one("SELECT COUNT(*) n FROM recipe_catalog")["n"] == 0  # nothing half-imported


def test_bundled_snapshot_can_be_switched_off(monkeypatch):
    from goldintel.sources import catalog_fetch
    monkeypatch.setenv("GOLDINTEL_BUNDLED_RECIPES", "0")
    assert catalog_fetch.bundled_meta() is None


# ── Neutral ⇄ Faction empty state (GI-082) ──────────────────────────────────
def test_cross_ah_says_why_there_is_no_pair(db):
    repo = SQLiteRepository(db)
    repo.conn.execute("INSERT INTO market (market_id, region, ruleset, faction, house_type, provisional) "
                      "VALUES ('forever.us.house-114', 'us', NULL, 'horde', 'faction', 0)")
    repo.conn.execute("INSERT INTO market (market_id, region, ruleset, faction, house_type, provisional) "
                      "VALUES ('forever.us.house-110', 'us', NULL, 'alliance', 'faction', 1)")
    repo.commit()
    from goldintel.services import Services
    s = Services(repo)
    assert "ruleset" in s.no_pair_reason("forever.us.house-114") and "provisional" not in s.no_pair_reason("forever.us.house-114")
    assert "provisional" in s.no_pair_reason("forever.us.house-110")
    d = call(App(db), "GET", "/api/cross-ah", {"market": "forever.us.house-114"})
    assert d["pairs"] == [] and "ruleset" in d["no_pair_reason"]

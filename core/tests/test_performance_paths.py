"""Keeping it fast: scoped rollups, provisional houses skipped, raw-data retention, response cache."""
import json

from goldintel.api.server import App
from goldintel.db.repository import SQLiteRepository
from goldintel.ingest.service import IngestService
from goldintel.maintenance import prune
from goldintel.markets import canonical_market, provisional_blizzard_house
from goldintel.services import Services

DAY, H = 86_400_000, 3_600_000
NOW = 1_795_000_000_000


def scan(ing, market, ts, items, tag):
    obs = [{"item_id": i, "quantity": 5, "unit_buyout": 100 + i % 50, "auction_ref": f"{tag}:{i}"} for i in items]
    return ing.import_bytes("addon", json.dumps({"observed_at": ts, "complete": True, "observations": obs}).encode(),
                            parser="json", market_id=market, scope="all")


def setup(tmp_path):
    db = str(tmp_path / "p.db")
    repo = SQLiteRepository(db)
    repo.upsert_market(canonical_market("us", "pvp", "horde"))
    repo.upsert_market(provisional_blizzard_house("us", 110, "Blizzard house 110"))
    return db, repo, IngestService(repo, clock=lambda: NOW)


def test_rollups_are_scoped_to_new_batches_and_skip_provisional(tmp_path):
    _, repo, ing = setup(tmp_path)
    old = scan(ing, "forever.us.pvp.horde", NOW - H, range(1, 101), "a")
    prov = scan(ing, "forever.us.house-110", NOW - H, range(1, 101), "p")
    svc = Services(repo, clock=lambda: NOW)
    assert svc.refresh_rollups(batch_ids=[old.batch_id, prov.batch_id]) == 100      # provisional skipped
    new = scan(ing, "forever.us.pvp.horde", NOW, range(1, 11), "b")
    assert svc.refresh_rollups(batch_ids=[new.batch_id]) == 10                     # only what the batch touched
    assert repo.one("SELECT COUNT(*) n FROM price_daily WHERE market_id='forever.us.house-110'")["n"] == 0
    assert repo.get_setting("rollup_version") == NOW


def test_prune_keeps_recent_and_daily_history(tmp_path, monkeypatch):
    monkeypatch.setenv("GOLDINTEL_RAW_RETENTION_DAYS", "21")
    _, repo, ing = setup(tmp_path)
    svc = Services(repo, clock=lambda: NOW)
    ancient = scan(ing, "forever.us.pvp.horde", NOW - 30 * DAY, range(1, 6), "old")
    recent = scan(ing, "forever.us.pvp.horde", NOW - DAY, range(1, 6), "new")
    svc.refresh_rollups(batch_ids=[ancient.batch_id, recent.batch_id])
    scan(ing, "forever.us.house-110", NOW - 10 * H, range(1, 6), "pold")
    scan(ing, "forever.us.house-110", NOW - H, range(1, 6), "pnew")
    out = prune(repo, NOW, force=True)
    assert out["removed_old"] == 5 and out["removed_provisional"] == 5
    left = {r["observed_at"] for r in repo.query("SELECT DISTINCT observed_at FROM auction_observation")}
    assert left == {NOW - DAY, NOW - H}
    assert repo.one("SELECT COUNT(*) n FROM price_daily WHERE day=?", ((NOW - 30 * DAY) // DAY,))["n"] == 5  # history kept
    assert prune(repo, NOW + 60_000)["at"] == NOW                                  # at most hourly


def test_response_cache_invalidates_on_new_data_and_posts(tmp_path):
    db, repo, ing = setup(tmp_path)
    b = scan(ing, "forever.us.pvp.horde", NOW - H, range(1, 21), "a")
    Services(repo, clock=lambda: NOW).refresh_rollups(batch_ids=[b.batch_id])
    app = App(db, clock=lambda: NOW)
    q = {"market": "forever.us.pvp.horde"}
    first = app.dispatch("GET", "/api/items", q, b"")
    assert app.dispatch("GET", "/api/items", q, b"") is first                      # served from cache
    b2 = scan(ing, "forever.us.pvp.horde", NOW, range(21, 31), "b")
    Services(repo, clock=lambda: NOW).refresh_rollups(batch_ids=[b2.batch_id])
    again = app.dispatch("GET", "/api/items", q, b"")
    assert again is not first and len(again) == 30                                # new data -> recomputed
    app.dispatch("POST", "/api/settings", {}, json.dumps({"ruleset": "pvp"}).encode())
    assert app.dispatch("GET", "/api/items", q, b"") is not again                  # any write clears it
    st = app.dispatch("GET", "/api/status", {}, b"")
    assert st["counts"]["observations"] == 30

"""The sales-rate fusion wired in SHADOW mode (services/fusion_shadow.py, GET /api/demand/fused, the opt-in `fused`
key; docs/SALES_FUSION.md). It must change no live number: with demand.fusion_shadow on and a kept run, every page
and the in-game data file are what they were with it off (the `fused` key aside), and the golden board is unchanged.
The run is never computed in a request. Data: tools/make_sample_db.py (SYNTHETIC) and SYNTHETIC TSM figures."""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

from make_sample_db import build as make_db  # noqa: E402

from goldintel.api.server import ApiError, App  # noqa: E402
from goldintel.db.repository import now_ms  # noqa: E402
from goldintel.services import fusion_shadow as fz  # noqa: E402

H, N = "forever.us.pvp.horde", "forever.us.pvp.neutral"
NOW = now_ms()


@pytest.fixture(scope="module")
def base(tmp_path_factory):
    return make_db(str(tmp_path_factory.mktemp("fz") / "sample.db"))


@pytest.fixture
def app(base, tmp_path, monkeypatch):
    p = str(tmp_path / "s.db")
    shutil.copy(base, p)
    monkeypatch.setattr(fz, "KICK", [])
    fz.REQUESTED.clear()
    fz.ERRORS.clear()
    fz._MEMO.clear()
    a = App(p, clock=lambda: NOW)
    a.local.keep_conn = True
    yield a
    a.release_thread()
    fz.REQUESTED.clear()
    fz.ERRORS.clear()


def get(app, path, **q):
    return app.dispatch("GET", path, {k: str(v) for k, v in q.items()}, b"")


def test_cold_cache_answers_building_and_never_computes_in_the_request(app, monkeypatch):
    kicks = []
    monkeypatch.setattr(fz, "KICK", [lambda: kicks.append(1)])
    monkeypatch.setattr(fz, "compute", lambda *a, **k: pytest.fail("computed inside the request"))
    r = get(app, "/api/demand/fused", market=H)
    assert r["status"] == "building" and r["shadow"] is True and r["evidence_class"] == "estimate"
    assert kicks == [1] and (H, 14) in fz.REQUESTED
    svc = app.services()
    assert fz.due(svc, NOW) == [(H, 14)]


def test_a_kept_run_is_served_with_its_age_and_trimmed_to_limit(app):
    svc = app.services()
    assert fz.build(svc.repo, H, 14, NOW - 5000)["kept"] is True
    r = get(app, "/api/demand/fused", market=H, limit=3)
    assert r["status"] == "ready" and not r["stale"] and r["age_s"] == 5
    assert len(r["items"]) == 3 and r["items_total"] >= 3
    it = r["items"][0]
    assert {"current", "fused", "name"} <= set(it) and it["fused"]["units_per_day"] is not None
    assert r["switch_rule"]["verdict"] == "stay_shadow" and r["switch_rule"]["reasons"]
    assert r["house"]["inf"]["learned"] is False and "not learned" in r["house"]["inf"]["text"]
    assert r["credits"] == [] and r["tsm_used"] is False           # no TSM figure in the sample: no credit
    assert fz.due(svc, NOW) == []


def test_new_data_makes_it_stale_and_queues_a_rebuild(app):
    svc = app.services()
    fz.build(svc.repo, H, 14, NOW)
    assert get(app, "/api/demand/fused", market=H)["stale"] is False
    later = App(app.db_path, clock=lambda: NOW + 86_400_000)          # the UTC day moved: the window changed
    later.local.keep_conn = True
    try:
        r = get(later, "/api/demand/fused", market=H)
        assert r["status"] == "ready" and r["stale"] is True and r["rebuilding"] is True
        assert (H, 14) in fz.due(later.services(), NOW + 86_400_000)
    finally:
        later.release_thread()


def test_a_failed_build_is_reported(app, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("synthetic failure")
    monkeypatch.setattr(fz, "compute", boom)
    rep = fz.build_many(app.services().repo, [(H, 14)], NOW)
    assert fz.after_build(rep) is False
    r = get(app, "/api/demand/fused", market=H)
    assert r["status"] == "error" and "synthetic failure" in r["error"]


@pytest.mark.parametrize("q,status", [({"days": 6}, 400), ({"days": 31}, 400), ({"limit": 0}, 400),
                                      ({"limit": 5001}, 400), ({"days": "x"}, 400),
                                      ({"market": "forever.us.pvp.nowhere"}, 404)])
def test_route_validates_its_parameters(app, q, status):
    with pytest.raises(ApiError) as e:
        get(app, "/api/demand/fused", **{"market": H, **q})
    assert e.value.status == status


def test_prebuild_builds_and_keeps_the_requested_runs(app):
    from goldintel.workers import prebuild
    svc = app.services()
    rep = prebuild.run(svc, [], fusion=[(H, 14), (N, 7)], now=NOW)
    assert rep["fusion"][f"{H}@14"]["kept"] and rep["fusion"][f"{N}@7"]["kept"]
    assert fz.after_build(rep["fusion"]) is True
    assert get(app, "/api/demand/fused", market=N, days=7)["status"] == "ready"


def test_child_arguments_carry_the_fusion_runs(monkeypatch):
    from goldintel.workers import prebuild
    seen = {}

    class P:
        returncode, stdout, stderr = 0, b'{"houses": {}}\n', b""
    monkeypatch.setattr(prebuild.subprocess, "run", lambda args, **k: seen.setdefault("args", args) and P())
    prebuild.run_child("/x.db", [], fusion=[(H, 14)])
    assert "--no-houses" in seen["args"] and f"--fusion={H}@14" in seen["args"]
    got = {}
    monkeypatch.setattr(prebuild, "run", lambda svc, houses, **k: got.update(houses=houses, **k) or {})
    monkeypatch.setattr("goldintel.db.repository.SQLiteRepository", lambda p: type("R", (), {"close": lambda s: None})())
    prebuild.main(["/x.db", "--no-houses", f"--fusion={H}@14"])
    assert got["houses"] == [] and got["fusion"] == [(H, 14)]


def test_tsm_figures_in_the_run_are_credited(app):
    from goldintel.sources import external_sales as xs
    repo = app.services().repo
    repo.add_market_alias("blizzard", "us:house:113", H, verified=True)
    keys = [r["item_key"] for r in repo.query("SELECT DISTINCT item_key FROM demand2_daily WHERE market_id=?", (H,))]
    xs.store(repo, "umbral", "house", "us:house:113", {k: (3.0, 0.4, 100, 100, None) for k in keys}, NOW - 3_600_000, NOW)
    repo.set_setting("external_sales.umbral", True)
    repo.commit()
    fz.build(repo, H, 14, NOW)
    r = get(app, "/api/demand/fused", market=H)
    assert r["tsm_used"] is True and r["house_area"] == "us:house:113"
    assert [c["url"] for c in r["credits"]] == ["https://umbralmarket.com/forever", "https://tradeskillmaster.com"]
    assert any("tsm_house" in (it["fused"]["weights"] or {}) for it in r["items"])
    from goldintel.sources.external_read import own_only
    with own_only():                                 # the in-game file's scope: no figure, no house area
        assert fz.house_area_for(repo, H) is None


def test_fused_key_only_with_the_setting_on(app):
    svc = app.services()
    fz.build(svc.repo, H, 14, NOW)
    off = get(app, "/api/items/9000003", market=H)
    assert "fused" not in off["analysis"]["demand"]
    app.dispatch("POST", "/api/settings", {}, json.dumps({"demand.fusion_shadow": True}).encode())
    on = get(app, "/api/items/9000003", market=H)
    f = on["analysis"]["demand"]["fused"]
    assert f["shadow"] is True and set(fz.FUSED_KEYS) <= set(f)
    assert get(app, "/api/items/9000003/signals", market=H)["demand"]["fused"]["shadow"] is True
    with pytest.raises(ApiError):
        app.dispatch("POST", "/api/settings", {}, json.dumps({"demand.fusion_shadow": "yes"}).encode())


# the shadow key, and a board's build identity: the setting is an input of the kept builds' stamp
# (services/prebuilt.input_stamp), so turning it on rebuilds the board once, under a new id, with the same numbers
_NOT_NUMBERS = {"fused", "build_id", "from_store", "built_at", "age_s"}


def _strip(x):
    if isinstance(x, dict):
        return {k: _strip(v) for k, v in x.items() if k not in _NOT_NUMBERS}
    if isinstance(x, list):
        return [_strip(v) for v in x]
    return x


PAGES = [("/api/overview", {"market": H}), ("/api/flips", {"market": H}), ("/api/crafting", {"market": H}),
         ("/api/cross-ah", {"market": H}), ("/api/opportunities", {"market": H}),
         ("/api/opportunities/best", {"market": H, "n": 5}), ("/api/items", {"market": H, "limit": 50}),
         ("/api/items/9000003", {"market": H}), ("/api/items/9000003/signals", {"market": H}),
         ("/api/items/9000007", {"market": H}), ("/api/signals/shortage", {"market": H}),
         ("/api/swing", {"market": H}), ("/api/vendor-flips", {"market": H}), ("/api/inventory-health", {}),
         ("/api/item-sales", {"market": H, "item": "9000003"}), ("/api/item-tip/9000003", {"market": H})]


def test_with_fusion_shadow_on_every_live_number_is_identical(app):
    """Every page with a demand rate, sizing, ranking or days to sell, and the in-game data file: the same with
    demand.fusion_shadow on and a kept run (only the shadow `fused` key is added)."""
    from goldintel.companion import datafile
    from goldintel.services import Services
    svc = app.services()

    def snap():
        app._invalidate()
        pages = {p: _strip(json.loads(json.dumps(get(app, p, **q), default=str))) for p, q in PAGES}
        return pages, datafile.render(datafile.build(Services(svc.repo, clock=lambda: NOW), NOW))
    snap()                       # a first visit has side effects of its own (a price alert fires): settle them
    off_pages, off_file = snap()
    for m in (H, N):
        fz.build(svc.repo, m, 14, NOW)
    app.dispatch("POST", "/api/settings", {}, json.dumps({"demand.fusion_shadow": True}).encode())
    assert "fused" in get(app, "/api/items/9000003", market=H)["analysis"]["demand"]
    on_pages, on_file = snap()
    for p in off_pages:
        assert on_pages[p] == off_pages[p], p
    assert on_file == off_file


def test_golden_board_unchanged_with_the_setting_on():
    import opportunity_fixture as fx
    from goldintel.services import opportunities as opp
    golden = json.loads((Path(__file__).parent / "fixtures" / "opportunity_board_golden.json").read_text(encoding="utf-8"))
    svc = fx.full_market()
    svc.repo = fx.StubRepo({"demand.fusion_shadow": True})
    assert json.loads(json.dumps(opp.build(svc, fx.H))) == golden

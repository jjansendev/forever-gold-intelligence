"""Perf pass 2: the background pre-build after new data, the kept results it leaves (services/prebuilt.py) and one
build per refresh for the Opportunities board and Best actions (services/opportunities.current_build).

* A kept result is served only while current (same data_key, same input stamp, under an hour, no live window crossed)
  and is then the built result: the same JSON as a build at the same moment, ages moved on when served later.
* The board and Best actions (and the layered board) always carry the same build_id, whichever is asked first, so
  every board row is one Best actions evaluated (the dashboard's "not checked" case cannot arise).
Data: tools/make_sample_db.py (SYNTHETIC).
"""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

from make_sample_db import build as make_db  # noqa: E402

import goldintel.services as services  # noqa: E402
from goldintel.db.repository import SQLiteRepository  # noqa: E402
from goldintel.services import Services  # noqa: E402
from goldintel.services import opportunities as opp  # noqa: E402
from goldintel.services import prebuilt  # noqa: E402
from goldintel.workers import prebuild  # noqa: E402

H = "forever.us.pvp.horde"
MIN = 60_000


@pytest.fixture(scope="module")
def base(tmp_path_factory):
    return make_db(str(tmp_path_factory.mktemp("pre") / "sample.db"))


@pytest.fixture
def path(base, tmp_path):
    p = str(tmp_path / "s.db")
    shutil.copy(base, p)
    return p


@pytest.fixture(autouse=True)
def _memo_on():
    """As the running app: the services memo on (kept results are read on a memo miss)."""
    was, was_kept = services.MEMO_ENABLED[0], prebuilt.ENABLED[0]
    services.MEMO_ENABLED[0], prebuilt.ENABLED[0] = True, True
    services.bump_settings_epoch()
    opp._RECENT.clear()
    yield
    services.MEMO_ENABLED[0], prebuilt.ENABLED[0] = was, was_kept
    services.bump_settings_epoch()
    opp._RECENT.clear()


def _newest(p) -> int:
    r = SQLiteRepository(p)
    try:
        return int(r.one("SELECT MAX(observed_at) t FROM ingest_batch WHERE market_id=? AND source!='ahfyi'", (H,))["t"])
    finally:
        r.close()


def _svc(p, t):
    return Services(SQLiteRepository(p), clock=lambda: t)


def _js(o) -> str:
    return json.dumps(o, sort_keys=True, default=str)


CALLS = [("flips", (H, "balanced"), {}), ("search_items", (H,), {"limit": 200}), ("search_items", (H,), {"limit": 300}),
         ("crafting", (H,), {}), ("cross_ah", (H,), {})]


def _fresh(s, name, args, kw):
    """The call built from the data (no memo, no kept result)."""
    services.bump_settings_epoch()
    prebuilt.ENABLED[0] = False
    try:
        return getattr(s, name)(*args, **kw)
    finally:
        prebuilt.ENABLED[0] = True
        services.bump_settings_epoch()


def test_a_kept_result_is_exactly_the_built_one(path):
    t = _newest(path) + 30 * MIN
    s = _svc(path, t)
    rep = prebuild.run(s, [H])
    assert set(rep["houses"][H]["kept"]) >= {"flips", "search_items", "crafting", "cross_ah"}
    for name, args, kw in CALLS:
        services.bump_settings_epoch()                       # a cold memo: the kept result is read
        hits = prebuilt.SERVED["hits"]
        got = getattr(s, name)(*args, **kw)
        assert prebuilt.SERVED["hits"] == hits + 1, f"{name} served from what the pre-build kept"
        assert _js(got) == _js(_fresh(s, name, args, kw)), f"{name}: the kept result is the built one"
    # the pages made of them: Overview and the briefing are the same JSON either way (Overview's price alerts keep
    # state between two calls, last_value / last_triggered_at: compared apart from them)
    for page in ("overview", "briefing"):
        services.bump_settings_epoch()
        got = dict(getattr(s, page)(H))
        ref = dict(_fresh(s, page, (H,), {}))
        assert [a.get("alert_id") for a in got.pop("alerts", [])] == [a.get("alert_id") for a in ref.pop("alerts", [])]
        assert _js(got) == _js(ref)


def test_a_kept_result_served_later_has_its_ages_moved_on(path):
    t = _newest(path) + 10 * MIN
    prebuild.run(_svc(path, t), [H])
    built = _fresh(_svc(path, t), "flips", (H, "balanced"), {})
    later = _svc(path, t + 20 * MIN)
    services.bump_settings_epoch()
    hits = prebuilt.SERVED["hits"]
    got = later.flips(H, "balanced")
    assert prebuilt.SERVED["hits"] == hits + 1
    pairs = [(a.get("age"), b.get("age")) for a, b in zip(got["opportunities"] + got["signals"],
                                                          built["opportunities"] + built["signals"])]
    aged = [(a, b) for a, b in pairs if isinstance(b, int)]
    assert aged and all(a == b + 20 * 60 for a, b in aged), "every age is 20 minutes older, as a build now would say"


def test_a_kept_result_is_not_served_once_anything_it_rests_on_changed(path):
    t = _newest(path) + 10 * MIN
    s = _svc(path, t)
    prebuild.run(s, [H])

    def served(svc) -> bool:
        services.bump_settings_epoch()
        hits = prebuilt.SERVED["hits"]
        svc.flips(H, "balanced")
        return prebuilt.SERVED["hits"] == hits + 1

    assert served(s)
    s.repo.set_setting("last_scheduled_sync", {"at": t})       # a status key: nothing computed from it
    assert served(s)
    assert not served(_svc(path, t + 61 * MIN)), "over an hour old: built again"
    s.repo.set_setting("opp.risk", "cautious")                 # one of your settings: the stamp changed
    assert not served(s)
    prebuild.run(s, [H])
    assert served(s)
    s.repo.set_setting("rollup_version", t + 1)                 # new price data (the data_key)
    assert not served(s)
    assert H in prebuild.due(s), "the warmer's check sees it"


def test_a_kept_result_is_not_served_across_a_live_window(path):
    newest = _newest(path)
    t0 = newest + 60 * MIN + 50 * MIN                          # blizzard_api prices live for 2 h (sample: a sync)
    prebuild.run(_svc(path, t0), [H])
    later = _svc(path, t0 + 20 * MIN)                           # 2 h 10 min: past the window, 20 min after the build
    services.bump_settings_epoch()
    hits = prebuilt.SERVED["hits"]
    later.flips(H, "balanced")
    assert prebuilt.SERVED["hits"] == hits, "the prices stopped being live since the build: built again"


def test_the_store_holds_one_row_per_kept_call(path):
    t = _newest(path) + 10 * MIN
    s = _svc(path, t)
    prebuild.run(s, [H])
    s.repo.set_setting("rollup_version", t + 1)
    prebuild.run(s, [H])
    n = s.repo.one("SELECT COUNT(*) n FROM opportunity_snapshot WHERE market_id LIKE 'prebuilt|%'")["n"]
    assert n == len(prebuild.specs(s, H)), "replaced on every build: bounded by the calls kept"
    assert prebuild.run(s, [H])["houses"][H] == {"skipped": "current"}


# ── one build per refresh: the board and Best actions ─────────────────────────────────────────────────
def _app(path, t):
    from goldintel.api.server import App
    return App(path, clock=lambda: t)


def _seen(best) -> set:
    """Every row id Best actions evaluated (web/app.js gateIndex), when its answer lists them all."""
    return {r["id"] for r in best["actions"]} | {r["id"] for r in best["ineligible"]} | set(best["unranked"]) | {
        r["id"] for r in best["needs_recipe"]}


@pytest.mark.parametrize("first", ["board", "best", "layered", "prebuild"])
def test_the_board_and_best_actions_always_share_one_build(path, first):
    t = _newest(path) + 20 * MIN
    app = _app(path, t)
    s = app.services()
    M = {"market": H}
    calls = {"board": lambda: app.dispatch("GET", "/api/opportunities", M, b""),
             "best": lambda: app.dispatch("GET", "/api/opportunities/best", {**M, "n": "50"}, b""),
             "layered": lambda: app.dispatch("GET", "/api/opportunities", {**M, "rank": "score"}, b""),
             "prebuild": lambda: prebuild.run(s, [H])}
    calls[first]()
    board, best, layered = calls["board"](), calls["best"](), calls["layered"]()
    assert board["build_id"] and board["build_id"] == best["build_id"] == layered["build_id"]
    assert board["data_key"] == best["data_key"] and board["built_at"] == best["built_at"]
    assert best["eligible"] <= len(best["actions"]), "n=50 lists every eligible row"
    assert {r["id"] for r in board["rows"]} <= _seen(best), "every board row was evaluated by Best actions"
    # new data: both move to one new build
    s.repo.set_setting("rollup_version", t + 1)
    app._cache.clear()
    best2, board2 = calls["best"](), calls["board"]()
    assert best2["build_id"] == board2["build_id"] != board["build_id"]
    # rebuilt on request (fresh=1): Best actions follows the board
    app._cache.clear()
    b3 = app.dispatch("GET", "/api/opportunities", {**M, "fresh": "1"}, b"")
    app._cache.clear()
    assert calls["best"]()["build_id"] == b3["build_id"]


def test_best_actions_on_the_kept_build_equal_a_fresh_build(path):
    t = _newest(path) + 20 * MIN
    s = _svc(path, t)
    drop = ("build_id", "data_key", "built_at", "from_store")
    for prefs in ({}, {"risk": "cautious"}, {"capital": 50_000, "objective": "capital"}):
        ref = opp._best_from_layered(s, H, opp.build(s, H, rank="score", eligible_only=True, layer=True, **prefs), 50)
        for _ in range(2):                                      # built (and kept in the process), then reused
            got = opp.best_actions(s, H, 50, **prefs)
            assert _js({k: v for k, v in got.items() if k not in drop}) == _js(ref)
        opp.board_for(s, H, t)                                  # stored
        got = opp.best_actions(s, H, 50, **prefs)
        assert got["from_store"] is True
        assert _js({k: v for k, v in got.items() if k not in drop}) == _js(ref)
    lay = opp.layered_board(s, H, rank="score", now=t)
    ref = opp.build(s, H, rank="score", layer=True)
    ref["built_at"] = t
    opp.freshen(s.repo, ref, t)                                  # as the server served the layer before: built now
    keep = lambda b: {k: v for k, v in b.items() if k not in drop + ("freshness",)}  # noqa: E731
    rows = lambda b: [{k: v for k, v in r.items() if k not in ("conf_effective", "conf_basis", "stale")}  # noqa: E731
                      for r in b["rows"]]
    assert _js(rows(lay)) == _js(rows(ref)) and _js({**keep(lay), "rows": 0}) == _js({**keep(ref), "rows": 0})


def test_best_actions_on_an_older_build_rank_on_the_confidence_now(path):
    """A build served 50 minutes later: Best actions gates and scores on each row's confidence aged to now
    (conf_effective), the figure a build now gives, never the build-time one; conf_basis keeps the built figure."""
    t0 = _newest(path) + 5 * MIN
    t1 = t0 + 50 * MIN
    opp.board_for(_svc(path, t0), H, t0)                        # the stored build
    s = _svc(path, t1)
    got = opp.best_actions(s, H, 50)
    assert got["from_store"] is True and got["built_at"] == t0
    services.bump_settings_epoch()
    ref = opp._best_from_layered(s, H, opp.build(s, H, rank="score", eligible_only=True, layer=True), 50)
    now_conf = {a["id"]: a["conf"] for a in ref["actions"]}
    assert got["actions"]
    for a in got["actions"]:
        assert a["conf"] == a["conf_effective"] <= a["conf_basis"]["built"]
        if a["id"] in now_conf:
            # both sides are rounded to 3 decimals after a decay that is itself rounded: within 0.0025 (a 0.0015
            # bound failed at some times of day on f9070a7 and earlier, before any 0.26.0 change)
            assert abs(a["conf"] - now_conf[a["id"]]) <= 0.0025, (a["id"], a["conf"], now_conf[a["id"]])
    assert any(a["conf_basis"]["decay"] < 1 for a in got["actions"]), "the build is older: aged"


def test_the_plain_board_is_unchanged_by_the_kept_evidence(path):
    """build() without the layer is the golden board; the stored body adds only the layer's evidence under _full."""
    t = _newest(path) + 20 * MIN
    s = _svc(path, t)
    plain = opp.build(s, H)
    served = opp.board_for(s, H, t)
    extra = ("built_at", "data_key", "build_id", "freshness")
    rows = [{k: v for k, v in r.items() if k not in ("conf_effective", "conf_basis", "stale")} for r in served["rows"]]
    assert _js(rows) == _js(plain["rows"])
    assert _js({k: v for k, v in served.items() if k not in extra + ("rows",)}) == _js(
        {k: v for k, v in plain.items() if k != "rows"})
    assert "_full" not in served and "_full" not in opp.load(s.repo, H) and "_ev" not in json.dumps(served)


def test_the_warmer_prebuilds_after_new_data_and_not_again(path):
    from goldintel.workers.warmer import CacheWarmer
    t = _newest(path) + 20 * MIN
    app = _app(path, t)
    w = CacheWarmer(app)
    s = app.services()
    assert w.prebuild(s)["houses"][H]["kept"]
    assert w.prebuild(s) is None, "nothing new: nothing rebuilt"
    s.repo.set_setting("rollup_version", t + 1)
    assert w.prebuild(s)["houses"][H]["build_id"]


def test_a_kept_result_stands_in_while_new_data_is_rebuilt(path):
    """0.26.0: on a busy database new data arrives every few minutes, so the kept result was never current and the
    Trading Desk rebuilt in the foreground and timed out. A result only newer data has overtaken now stands in,
    marked kept_stale and never memoised; a changed setting, a crossed live window or 3 h of age still rebuild."""
    t = _newest(path) + 10 * MIN
    s = _svc(path, t)
    prebuild.run(s, [H])

    def stood_in(svc) -> bool:
        services.bump_settings_epoch()
        n = prebuilt.SERVED["stale"]
        with prebuilt.stand_ins():                              # a display-only page request
            out = svc.flips(H, "balanced")
        return prebuilt.SERVED["stale"] == n + 1 and "kept_stale" in out

    s.repo.set_setting("rollup_version", t + 1)                 # new price data: not current any more
    assert stood_in(s)
    assert stood_in(s), "not memoised: looked up again, so the rebuilt result replaces it at once"
    services.bump_settings_epoch()
    n = prebuilt.SERVED["stale"]
    assert "kept_stale" not in s.flips(H, "balanced") and prebuilt.SERVED["stale"] == n, \
        "outside a display-only request (a board build that is stored): always built from current data"
    s.repo.set_setting("opp.risk", "cautious")                 # one of your settings: never stands in
    assert not stood_in(s)


def test_a_stale_stand_in_never_crosses_a_live_window(path):
    newest = _newest(path)
    t0 = newest + 60 * MIN + 50 * MIN                          # blizzard_api prices live for 2 h (sample: a sync)
    s0 = _svc(path, t0)
    prebuild.run(s0, [H])
    s0.repo.set_setting("rollup_version", t0 + 1)
    later = _svc(path, t0 + 20 * MIN)                           # past the live window since the build
    services.bump_settings_epoch()
    n = prebuilt.SERVED["stale"]
    with prebuilt.stand_ins():
        later.flips(H, "balanced")
    assert prebuilt.SERVED["stale"] == n


def test_overview_never_writes_and_its_farm_panel_is_kept(path):
    """0.26.0: Overview re-checked price alerts with an UPDATE + commit on every page view, which waits for every
    background writer, so the Trading Desk timed out behind imports. A page view now only reads; and Overview's
    farming panel is a kept call like the others."""
    t = _newest(path) + 10 * MIN
    s = _svc(path, t)
    assert "farming" in prebuilt.NAMES and any(n == "farming" for n, _ in prebuild.specs(s, H))
    s.repo.conn.execute("INSERT INTO price_alert (market_id, item_key, direction, threshold, active, created_at) "
                        "VALUES (?, ?, 'above', 1, 1, ?)", (H, "2589", t))
    s.repo.commit()
    before = s.repo.conn.total_changes
    s.overview(H)
    assert s.repo.conn.total_changes == before

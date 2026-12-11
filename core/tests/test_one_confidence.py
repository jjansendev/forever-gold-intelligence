"""One confidence per opportunity row on every surface (0.24.0, docs/ECONOMICS_CHANGES.md).

The stored board kept the confidence of the moment it was built; served days later it still read "High" while
Best actions, built now, said 0.03 because the prices had gone stale. Now every surface (the board as served,
Best actions, the in-game file, the advisor) shows `conf_effective`: the row's confidence aged to now, never
higher than the stale-adjusted figure the eligibility gates use. Data: tools/make_sample_db.py (SYNTHETIC).
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

from make_sample_db import build as make_db  # noqa: E402

from goldintel.companion import datafile  # noqa: E402
from goldintel.db.repository import SQLiteRepository  # noqa: E402
from goldintel.services import Services  # noqa: E402
from goldintel.services import opportunities as opp  # noqa: E402

H = "forever.us.pvp.horde"
HOUR = 3_600_000
EPS = 0.0025   # confidences are rounded to 3 decimals after a rounded decay (0.0015 failed at some UTC hours on f9070a7)


@pytest.fixture(autouse=True)
def _no_memo():
    """These tests move the clock by days on one database: the running app's page memo (services._shared, kept up to
    15 min of wall time, keyed by the data, not the clock) would hand back a page computed at another time. Another
    test can leave it switched on, so it is switched off here."""
    import goldintel.services as services
    was = services.MEMO_ENABLED[0]
    services.MEMO_ENABLED[0] = False
    yield
    services.MEMO_ENABLED[0] = was


@pytest.fixture(scope="module")
def repo(tmp_path_factory):
    return SQLiteRepository(make_db(str(tmp_path_factory.mktemp("conf") / "sample.db")))


def _at(repo, t):
    return Services(repo, clock=lambda: t)


def _newest(repo):
    return int(repo.one("SELECT MAX(observed_at) t FROM ingest_batch WHERE market_id=? AND source!='ahfyi'", (H,))["t"])


def _stored_board(repo, t):
    """A board built and stored at time t (as the dashboard or the cache warmer does)."""
    s = _at(repo, t)
    b = opp.build(s, H)
    b["built_at"], b["data_key"] = t, opp.data_key(repo)
    opp.save(repo, H, b, b["data_key"], t)
    return b


def _live(repo, t):
    """Every row as the opportunity layer evaluates it at t: the confidence Best actions gates on."""
    b = opp.build(_at(repo, t), H, layer=True)
    return {r["id"]: r["conf"] for r in b["rows"] + list(b.get("needs_recipe") or [])}


def _check_not_above(rows, live, conf_of):
    seen = 0
    for r in rows:
        if r["id"] in live:
            seen += 1
            assert conf_of(r) <= live[r["id"]] + EPS, (r["id"], conf_of(r), live[r["id"]])
    return seen


def test_a_board_served_68_hours_later_never_shows_its_build_time_confidence(repo):
    t0 = _newest(repo) + 30 * 60_000
    built = _stored_board(repo, t0)
    high = {r["id"]: r["conf"] for r in built["rows"]}
    assert max(high.values()) >= 0.6, "fresh sample data: the build-time confidence is high"
    later = t0 + 68 * HOUR
    served = opp.board_for(_at(repo, later), H, later, store=False)
    assert not served.get("from_store"), "over an hour old: built again, not served from the store"
    live = _live(repo, later)
    assert _check_not_above(served["rows"], live, lambda r: r["conf_effective"]) >= 1
    for r in served["rows"]:
        cb = r["conf_basis"]
        assert r["stale"] is True and cb["stale"] is True and cb["age_s"] >= 67 * 3600
        assert r["conf_effective"] < high.get(r["id"], 1.0), "below the build-time figure"
        assert r["conf_effective"] <= r["conf"], "never above the build's own figure"
    assert served["freshness"]["stale"] is True


def test_within_the_hour_the_stored_board_is_aged_never_above_the_live_figure(repo):
    t0 = _newest(repo) + 5 * 60_000
    _stored_board(repo, t0)
    later = t0 + 50 * 60_000
    served = opp.board_for(_at(repo, later), H, later, store=False)
    assert served.get("from_store") is True
    live = _live(repo, later)
    assert _check_not_above(served["rows"], live, lambda r: r["conf_effective"]) >= 3
    for r in served["rows"]:
        assert r["conf_effective"] <= r["conf"], "aging only ever lowers a confidence"
        assert r["conf_basis"]["built"] == r["conf"] and 0 < r["conf_basis"]["decay"] <= 1


def test_a_stored_board_is_rebuilt_when_a_live_window_is_crossed(repo):
    newest = _newest(repo)
    t0 = newest + HOUR + 50 * 60_000                       # 1 h 50 min: blizzard_api prices still live (2 h)
    b = _stored_board(repo, t0)
    scan = opp._newest_scans(repo, [H])[H]
    later = t0 + 20 * 60_000                               # 2 h 10 min: past the window, under an hour since the build
    assert scan[1] == "blizzard_api", "the sample's newest scan is a Blizzard sync (2 h live window)"
    assert not opp.stored_current(opp.load(repo, H), b["data_key"], later, scan)
    assert opp.stored_current(opp.load(repo, H), b["data_key"], t0 + 60_000, scan)


def test_best_actions_and_the_layer_show_their_own_live_figure(repo):
    t = _newest(repo) + 68 * HOUR
    s = _at(repo, t)
    best = opp.best_actions(s, H, 50)
    live = _live(repo, t)
    for a in best["actions"]:
        assert a["conf_effective"] == a["conf"] and a["conf_basis"]["decay"] == 1.0
    _check_not_above(best["actions"], live, lambda r: r["conf_effective"])
    t = _newest(repo) + 10 * 60_000
    best = opp.best_actions(_at(repo, t), H, 50)
    assert best["actions"], "fresh sample data: something is eligible"
    for a in best["actions"]:
        assert a["conf_effective"] == a["conf"] and a["stale"] is False


def test_the_game_file_carries_the_same_aged_confidence(repo):
    t0 = _newest(repo) + 30 * 60_000
    _stored_board(repo, t0)
    later = t0 + 68 * HOUR
    s = _at(repo, later)
    rows = datafile.opportunity_rows(s, H, "horde")
    assert rows
    live = _live(repo, later)
    board = opp.board_for(s, H, later, store=False)
    by_key = {(r["item_key"], r["kind"]): r for r in board["rows"]}
    kinds = {v: k for k, v in datafile._OPP_KIND.items()}
    for x in rows:
        r = next(v for (key, kind), v in by_key.items() if kind == kinds[x["k"]] and str(key).split("|")[0] == str(x["id"]))
        assert x["cf"] <= round(live.get(r["id"], 1.0) * 100) + 0.15, "the file never shows more than the live figure"
        assert x["cf"] == int(round(r["conf_effective"] * 100))
        assert x.get("st") == 1 and x["ag"] >= 67 * 60, "a stale row says so in game, with its age"


def test_the_advisor_quotes_the_same_figure(repo):
    from goldintel.advisor.tools import build_tools
    t0 = _newest(repo) + 30 * 60_000
    _stored_board(repo, t0)
    later = t0 + 68 * HOUR
    s = _at(repo, later)
    out = build_tools(s, H, None, "balanced")["get_opportunities"].fn(limit=10)
    live = _live(repo, later)
    assert out["rows"]
    for r in out["rows"]:
        assert r["conf"] <= live.get(r["id"], 1.0) + EPS and r["confidence"] == r["conf"]
        assert r.get("stale") is True

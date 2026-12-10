"""Overhaul slice 4: the in-game Home board is the dashboard's board (companion/datafile.py opportunity_rows).

Each exported row carries the board's recommendation id (`ri`), so the same id names the same row, with the same
numbers, in the game and on the Trading Desk; `ba` is the row's place in the Desk's "Best actions now" (the same call
GET /api/opportunities/best makes with no query: the saved preferences), `nx` the limits it fails, as letters. The
keys are additive: the file's format number is unchanged and an older addon reads only the keys it knows.
Data: tools/make_sample_db.py (SYNTHETIC)."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

from make_sample_db import build as make_db  # noqa: E402

from goldintel.api.server import App  # noqa: E402
from goldintel.companion import datafile  # noqa: E402

H = "forever.us.pvp.horde"


@pytest.fixture(scope="module")
def app(tmp_path_factory):
    return App(make_db(str(tmp_path_factory.mktemp("parity") / "sample.db")))


@pytest.fixture(scope="module")
def rows(app):
    return datafile.opportunity_rows(app.services(), H, "horde")


def test_the_same_id_shows_the_same_numbers_as_the_dashboards_board(app, rows):
    board = app.dispatch("GET", "/api/opportunities", {"market": H}, b"")
    by_id = {r["id"]: r for r in board["rows"]}
    assert rows and all(isinstance(r.get("ri"), str) for r in rows)
    for x in rows:
        r = by_id[x["ri"]]                                   # the same id on the dashboard's board
        assert x["p"] == int(r["profit"]) and x["g"] == int(r["gpd"]) and x["w"] == int(r["p10"])
        assert x["dy"] == round(float(r["days"]), 1) and str(r["item_key"]).split("|")[0] == str(x["id"])
        conf = r.get("conf_effective", r.get("conf"))
        assert x.get("cf") == (None if conf is None else int(round(conf * 100)))
    # the order is the board's (gold per day): the game's rank is the dashboard's rank
    order = [r["id"] for r in board["rows"]]
    assert [x["ri"] for x in rows[:datafile.OPP_ROWS]] == [i for i in order if i in {x["ri"] for x in rows}][:len(rows)]


def test_best_actions_carry_the_desks_ranks(app, rows):
    best = app.dispatch("GET", "/api/opportunities/best", {"market": H}, b"")
    want = {a["id"]: i + 1 for i, a in enumerate(best["actions"])}
    assert want, "the sample data has eligible actions"
    got = {x["ri"]: x["ba"] for x in rows if "ba" in x}
    assert got == want, "every best action is in the file, with the Desk's place"


def test_rows_outside_your_limits_say_which(app, rows):
    best = app.dispatch("GET", "/api/opportunities/best", {"market": H}, b"")
    inel = {x["id"]: x["failed"] for x in best["ineligible"]}
    marked = {x["ri"]: x["nx"] for x in rows if "nx" in x}
    assert marked, "the sample data has a row that fails a limit"
    for rid, letters in marked.items():
        assert rid in inel
        assert letters == "".join(datafile._GATE_LETTER[g] for g in inel[rid] if g in datafile._GATE_LETTER)
        assert "ba" not in next(x for x in rows if x["ri"] == rid), "an ineligible row is never a best action"


def test_a_best_action_below_the_first_rows_is_appended_with_its_rank(app, monkeypatch):
    s = app.services()
    full = datafile.opportunity_rows(s, H, "horde")
    best = [x for x in full if "ba" in x]
    last = max(best, key=lambda x: full.index(x))
    monkeypatch.setattr(datafile, "OPP_ROWS", 1)
    cut = datafile.opportunity_rows(s, H, "horde")
    ids = [x["ri"] for x in cut]
    assert last["ri"] in ids and len(cut) <= 1 + datafile.BEST_N
    tail = next(x for x in cut if x["ri"] == last["ri"])
    assert full.index(last) >= 1 and ids.index(last["ri"]) >= 1, "the sample's last best action is below the first row"
    assert tail["rk"] == full.index(last) + 1, "the board rank, so the game numbers it as the dashboard does"


def test_the_marks_are_extra_a_failure_keeps_the_board(app, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("layer down")
    monkeypatch.setattr(datafile, "best_marks", boom)
    rows = datafile.opportunity_rows(app.services(), H, "horde")
    assert rows and not any("ba" in x or "nx" in x for x in rows) and all("ri" in x for x in rows)


def test_additive_keys_keep_the_format_and_fit_the_budget(app, rows):
    assert datafile.FORMAT == 2, "additive keys only: the format number the addon checks is unchanged"
    out = datafile.build(app.services())
    lua = datafile.render(out)
    assert 'ri = "' in lua or 'ri="' in lua
    # byte cost of the new keys per house: well under one section budget (docs/INGAME_TABS.md: 48 KB)
    extra = sum(len(datafile.to_lua({k: x[k]})) for x in rows for k in ("ri", "ba", "nx", "rk") if k in x)
    assert extra < 8 * 1024, extra


def test_an_unknown_confidence_is_left_out_never_zero(app, monkeypatch):
    """L1: a board row with no confidence is written without cf, so the game says "Unrated" (never 0%)."""
    from goldintel.services import opportunities as opp
    s = app.services()
    board = opp.board_for(s, H, s.clock())
    rows = [dict(r) for r in board["rows"][:3]]
    assert len(rows) == 3
    rows[0]["conf_effective"] = None                    # known to be unknown: no fallback to the build's figure
    rows[1].pop("conf_effective", None)
    rows[1]["conf"] = None                              # an older build's row with no figure
    rows[2]["conf_effective"] = 0.0                     # a real zero stays a zero
    monkeypatch.setattr(opp, "board_for", lambda *a, **k: {**board, "rows": rows})
    monkeypatch.setattr(datafile, "best_marks", lambda *a, **k: ({}, {}, []))
    out = datafile.opportunity_rows(s, H, "horde")
    by_id = {x["ri"]: x for x in out}
    assert "cf" not in by_id[rows[0]["id"]] and "cf" not in by_id[rows[1]["id"]]
    assert by_id[rows[2]["id"]]["cf"] == 0
    lua = datafile.to_lua(by_id[rows[0]["id"]])
    assert "cf" not in lua

"""The Opportunities board (services/opportunities.py): every strategy on one measure, stored per house,
served from the store when built from the current data, and sent to the game (datafile opportunity_rows).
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
from goldintel.services import opportunities as opp  # noqa: E402

H = "forever.us.pvp.horde"


@pytest.fixture(scope="module")
def app(tmp_path_factory):
    return App(make_db(str(tmp_path_factory.mktemp("opp") / "sample.db")))


def test_every_strategy_lands_on_the_same_measure(app):
    s = app.services()
    b = opp.build(s, H)
    assert not b["errors"]
    kinds = {r["kind"] for r in b["rows"]}
    assert {"flip", "cross", "craft", "shuffle"} <= kinds
    for r in b["rows"]:
        assert r["cost"] > 0 and r["profit"] > 0 and r["days"] >= opp.MIN_DAYS
        assert abs(r["gpd"] - r["profit"] / r["days"]) <= 0.01 * r["gpd"] + 1    # days shown rounded to 0.01
        assert abs(r["gpd_k"] * r["cost"] / 1000 - r["gpd"]) <= 1          # gpd shown in whole copper
        assert r["p10"] <= r["profit"], "the worst likely is never above the expected profit"
        assert r["plan"]
    gpd = [r["gpd"] for r in b["rows"]]
    assert gpd == sorted(gpd, reverse=True), "most gold per day first"


def test_figures_come_from_the_strategy_pages_unchanged(app):
    s = app.services()
    b = opp.build(s, H)
    f = s.flips(H)["opportunities"][0]
    row = next(r for r in b["rows"] if r["kind"] == "flip" and r["item_key"] == f["item_key"])
    assert row["profit"] == f["expected_net_profit"] and row["cost"] == f["acquisition_cost"]
    assert row["cart"]["max"] == f["buy_below"] and row["cart"]["q"] == int(f["units_available"])
    x = s.cross_ah(H)["opportunities"][0]
    xr = next(r for r in b["rows"] if r["kind"] == "cross" and r["item_key"] == x["item_key"])
    assert xr["profit"] == x["profit"] and xr["buy_at"] == x["buy_market"] and xr["sell_at"] == x["sell_market"]
    c = next(r for r in b["rows"] if r["kind"] == "craft")
    assert c["cart"] is None and c["qty"] >= 1, "crafts open their page (their cart is the reagents)"


def test_worst_case_widens_with_volatility_time_and_low_confidence():
    base = opp.worst_case(100, 1000, 0.9, 0.05, 1)
    assert opp.worst_case(100, 1000, 0.9, 0.20, 1) < base
    assert opp.worst_case(100, 1000, 0.9, 0.05, 9) < base
    assert opp.worst_case(100, 1000, 0.3, 0.05, 1) < base
    assert base < 100


def test_the_api_stores_the_board_and_serves_it_from_the_store(app):
    s = app.services()
    app._cache.clear()
    first = app.dispatch("GET", "/api/opportunities", {"market": H}, b"")
    assert not first.get("from_store") and first["rows"]
    stored = opp.load(s.repo, H)
    assert stored and stored["data_key"] == opp.data_key(s.repo)
    app._cache.clear()                                   # as after a restart: the response cache is empty
    again = app.dispatch("GET", "/api/opportunities", {"market": H}, b"")
    served = ("conf_effective", "conf_basis", "stale")        # aged to the moment of serving (freshen), never stored
    plain = lambda rows: [{k: v for k, v in r.items() if k not in served} for r in rows]  # noqa: E731
    assert again.get("from_store") is True and plain(again["rows"]) == plain(first["rows"])
    assert all("conf_effective" in r for r in again["rows"]) and "conf_effective" not in str(opp.load(s.repo, H))
    app._cache.clear()
    fresh = app.dispatch("GET", "/api/opportunities", {"market": H, "fresh": "1"}, b"")
    assert not fresh.get("from_store")


def test_the_game_file_carries_the_boards_best_rows(app):
    s = app.services()
    rows = datafile.opportunity_rows(s, H, "horde")
    assert rows and len(rows) <= datafile.OPP_ROWS
    kinds = {r["k"] for r in rows}
    assert "x" in kinds and "c" in kinds
    x = next(r for r in rows if r["k"] == "x")
    assert x["at"] == "n" and x["to"] == "h" and x["q"] > 0 and x["b"] > 0
    out = datafile.build(s)
    assert out["markets"]["horde"].get("opp"), "in the data file"
    assert "opp = {" in datafile.render(out) or "opp={" in datafile.render(out)

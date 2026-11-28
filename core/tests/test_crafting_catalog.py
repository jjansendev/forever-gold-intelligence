"""Crafting from the shared recipe database (follow-up item 5).

The `recipe` table holds only the recipes the addon captured from an open profession window
(GetRecipeSchematic). The data repo's recipe database (recipe_catalog, ~2,500 recipes) was used only by
the Profession Planner, so a character who never opened a profession window (or a data-repo-only
database like dv2: 0 recipes, 6 known ids) got an empty Crafting page and Crafting tab.

Now Services.crafting(catalog=True) also ranks the catalogue's recipes that make an item. Every row
says `known` (one of your characters knows it) and `recipe_source` (addon | catalog); crafted
materials are still costed only through your own recipes; the budget plan plans only known recipes.
The Crafting page (API default) and the in-game Crafting tab use it (unknown rows: `nk`); the core
file's markets[kind].recipes stays your recipes (in game: "your best recipe for this item").

Data: tools/make_sample_db.py (SYNTHETIC) plus synthetic catalogue rows.
"""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
from make_sample_db import build as sample_db

from goldintel.companion import datafile
from goldintel.db.repository import SQLiteRepository, now_ms
from goldintel.services import CATALOG_SOURCE, Services

HORDE = "forever.us.pvp.horde"
NEW = 9200001          # catalogue only: Sample Healing Potion from one cheap material


def _catalog(repo):
    rows = [(NEW, "Catalogue Potion", "Alchemy", json.dumps([[9000003, 1]]), 9000006, 1.0),
            (9100001, "Smelt Test Bar", "Mining", json.dumps([[9000001, 2]]), 9000002, 1.0),   # also captured
            (9200002, "Poison", "Poisons", json.dumps([[9000003, 1]]), 9000006, 1.0),          # not priced
            (9200003, "Enchant", "Enchanting", json.dumps([[9000003, 1]]), None, None)]          # makes no item
    for r in rows:
        repo.conn.execute("INSERT INTO recipe_catalog (recipe_id, name, profession, skill_line, reagents, makes_item, makes_qty, learn, "
                          "yellow, green, grey) VALUES (?,?,?,0,?,?,?,'trainer',1,1,1)", r)
    repo.commit()


@pytest.fixture()
def svc(tmp_path):
    repo = SQLiteRepository(sample_db(str(tmp_path / "s.db")))
    _catalog(repo)
    now = now_ms()
    yield Services(repo, clock=lambda: now)
    repo.close()


def test_catalogue_recipes_are_ranked_and_flagged(svc):
    plain = svc.crafting(HORDE)
    assert {r["recipe_id"] for r in plain["all"]} == {9100001, 9100002, 9100003}       # unchanged default
    res = svc.crafting(HORDE, catalog=True)
    rows = {r["recipe_id"]: r for r in res["all"]}
    assert set(rows) == {9100001, 9100002, 9100003, NEW}                    # no duplicate, no Poisons/no-item
    assert rows[NEW]["known"] is False and rows[NEW]["recipe_source"] == "catalog"
    assert all(rows[i]["known"] and rows[i]["recipe_source"] == "addon" for i in (9100001, 9100002, 9100003))
    assert res["catalog"] == {"included": True, "recipes": 1, "yours": 3}
    # the same numbers for your own recipes with or without the catalogue
    for r in plain["all"]:
        assert (rows[r["recipe_id"]]["material_cost"], rows[r["recipe_id"]]["profit"]) == (r["material_cost"], r["profit"])
    # the new recipe: one 9000003 in, one 9000006 out: material cost = that material's unit cost
    new = rows[NEW]
    assert new["complete"] and new["material_cost"] == new["reagents"][0]["unit_cost"] * 1
    assert any(r.get("recipe_id") == NEW and r.get("known") is False for r in res["best_immediate"] + res["best_bulk"]
               + res["unprofitable"])
    # one character's view: only what it knows
    assert NEW not in {r["recipe_id"] for r in svc.crafting(HORDE, character_id=1, catalog=True)["all"]}


def test_budget_plan_never_plans_an_unknown_recipe(svc):
    res = svc.crafting(HORDE, catalog=True, budget=10_000_000)
    planned = {c["recipe_id"] for c in res["budget_plan"]["crafts"]}
    assert planned and NEW not in planned, planned


def test_catalog_recipe_shape(svc):
    rs = {r.recipe_id: r for r in svc._catalog_recipes()}
    assert set(rs) == {NEW, 9100001}
    r = rs[NEW]
    assert r.profession == "Alchemy" and r.source == CATALOG_SOURCE and r.outputs[0].expected()[0] == 1.0


def test_data_file_tab_shows_it_flagged_core_list_stays_yours(svc, monkeypatch):
    from goldintel.companion import ingame
    from goldintel.companion.ingame import crafting as tab
    monkeypatch.setattr(ingame, "discover", lambda: [("crafting", tab)])
    d = datafile.build(svc)
    assert NEW not in d["markets"]["horde"]["recipes"] and 9100002 in d["markets"]["horde"]["recipes"]
    rows = {r["rid"]: r for r in d["ext"]["crafting"]["houses"]["horde"]["rows"]}
    assert rows[NEW].get("nk") == 1 and "nk" not in rows[9100002]


def test_crafting_route_includes_the_catalogue_by_default(svc):
    from goldintel.api.server import App
    app = App(svc.repo.path)
    r = app.dispatch("GET", "/api/crafting", {"market": HORDE}, b"")
    assert r["catalog"]["included"] is True
    r = app.dispatch("GET", "/api/crafting", {"market": HORDE, "catalog": "0"}, b"")
    assert r["catalog"]["included"] is False

"""GB-035 remainder (ADD-005): recipes of a profession you dropped entirely are removed, for that
character only. The addon notes the drop from the skill lines the client reports (profDropped, see
tools/addon_test/test_recipes_window.lua); the importer removes that profession and its recipes."""
from goldintel.companion.importer import import_export
from goldintel.db.repository import SQLiteRepository

from test_import_poison import G, base, ch, dump


def _known(repo, cid):
    return repo.known_recipe_ids(cid)


def test_dropped_profession_removes_its_recipes_for_that_character_only(tmp_path):
    repo = SQLiteRepository(str(tmp_path / "p.db"))
    db = base()
    import_export(repo, dump(db))
    cid = repo.one("SELECT character_id FROM character WHERE guid=?", (G,))["character_id"]
    other = repo.upsert_character("Alt", "us", faction="horde", guid="Player-0-0FFFFFFF")
    repo.set_known_recipes(other, [9100001], 1)
    repo.set_profession(other, repo.profession_id("Mining"), 100, 150, 1)
    repo.commit()
    assert 9100001 in _known(repo, cid)
    db = base()
    db["savedAt"] = 1795020000
    del ch(db)["professions"]["Mining"]
    del ch(db)["recipes"][9100001]
    ch(db)["profDropped"] = {"Mining": 1795019000}
    rep = import_export(repo, dump(db))
    assert 9100001 not in _known(repo, cid)
    assert "Mining" not in {p["name"] for p in repo.character_professions(cid)}
    assert any("Mining dropped" in w for w in rep.warnings)
    assert 9100001 in _known(repo, other)                         # the other character keeps it
    assert "Mining" in {p["name"] for p in repo.character_professions(other)}
    repo.close()


def test_a_drop_older_than_the_stored_profession_reading_is_ignored(tmp_path):
    repo = SQLiteRepository(str(tmp_path / "q.db"))
    db = base()
    ch(db)["profDropped"] = {"Mining": 1794000000}                # before the Mining reading (1795000000)
    import_export(repo, dump(db))
    cid = repo.one("SELECT character_id FROM character WHERE guid=?", (G,))["character_id"]
    assert 9100001 in _known(repo, cid)
    ch(db)["profDropped"] = {"Mining": "x", "Nonsense": 5}         # unreadable: skipped, import goes on
    import_export(repo, dump(db))
    assert 9100001 in _known(repo, cid)
    repo.close()

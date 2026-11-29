"""GI-112 (SEC-015, C-24): WoW markup in names from outside the app (data repo, Blizzard, Everloot, the addon's
saved data) is removed at import, so a crafted name can never colour, link or texture text in the game, break
a line of GoldIntelData.lua, or show raw escape codes on the dashboard. Names stored before are cleaned once
by migration 11; the data file cleans display names again on the way out."""
import sqlite3

import pytest

from goldintel.companion import datafile
from goldintel.companion.importer import import_export
from goldintel.db.repository import SQLiteRepository
from goldintel.models import clean_name
from goldintel.sources import hub
from goldintel.sources.blizzard import item_record

HOSTILE = [
    ("|cffff0000Linen Cloth|r", "Linen Cloth"),
    ("|cff1eff00|Hitem:15210:0:0:0|h[Raider Shortsword]|h|r", "Raider Shortsword"),
    ("Free gold |TInterface\\Icons\\INV_Misc_Coin_01:0|t here", "Free gold here"),
    ("|Hurl:evil|hclick me|h", "click me"),
    ("Two||Pipes", "Two/Pipes"),
    ("Line\nbreak\x00and\x07bell", "Line break and bell"),
    ("broken |c tail |", "broken c tail"),
    ("|cnIQ4:Epic|r name|nnext", "Epic namenext"),
    ('quote " and \\ backslash', 'quote " and \\ backslash'),
    ("Plain Name", "Plain Name"),
]


@pytest.mark.parametrize("raw,clean", HOSTILE)
def test_gi112_clean_name(raw, clean):
    out = clean_name(raw)
    assert out == clean
    assert "|" not in out and not any(ord(c) < 32 for c in out)
    assert clean_name(out) == out                           # idempotent


def test_gi112_non_strings_pass_through():
    assert clean_name(None) is None and clean_name("") == "" and clean_name(5) == 5


def test_gi112_every_import_path_stores_plain_names(tmp_path):
    repo = SQLiteRepository(str(tmp_path / "n.db"))
    # Blizzard / data repo items (item_record -> upsert_item)
    item_record(repo, 9000001, {"name": HOSTILE[0][0], "quality": "COMMON"}, "blizzard_static_forever", 1)
    # data repo recipe catalog
    hub.import_recipe_catalog(repo, {"format": 1, "recipes": [
        {"id": 1, "name": HOSTILE[2][0], "profession": "Tailoring", "skill": 1, "reagents": [[9000002, 1]],
         "yellow": 1, "green": 2, "grey": 3}],
        "items": {"9000002": {"name": HOSTILE[1][0], "sell": 5}}})
    # Everloot sightings
    from goldintel.sources.community import save_world_records
    counts: dict = {"npc_sighting": 0, "skipped": 0}
    save_world_records(repo, [{"kind": "npc_sighting", "npcId": 77, "name": HOSTILE[3][0], "mapId": 1, "x": 1,
                               "y": 2, "positionKind": "npc"}], counts)
    repo.commit()
    assert repo.one("SELECT name FROM item WHERE item_id=9000001")["name"] == "Linen Cloth"
    assert repo.one("SELECT name FROM catalog_item WHERE item_id=9000002")["name"] == "Raider Shortsword"
    assert repo.one("SELECT name FROM recipe_catalog WHERE recipe_id=1")["name"] == "Free gold here"
    assert repo.one("SELECT name FROM world_position WHERE ref_id=77")["name"] == "click me"
    for t in ("item", "catalog_item", "recipe_catalog"):
        assert repo.one(f"SELECT COUNT(*) n FROM {t} WHERE instr(name, '|') > 0")["n"] == 0


def test_gi112_addon_saved_names_are_plain(tmp_path):
    from pathlib import Path
    fix = (Path(__file__).parent / "fixtures" / "GoldIntel_sample.lua").read_text()
    # an item catalogue entry with markup (the item names the addon saw)
    assert '\n\t["items"] = {\n' in fix
    txt = fix.replace('\n\t["items"] = {\n', '\n\t["items"] = {\n\t\t[9000099] = { ["name"] = '
                      '"|cffff0000Evil|r |TInterface\\\\x:0|tItem", ["q"] = 1 },\n', 1)
    repo = SQLiteRepository(str(tmp_path / "a.db"))
    import_export(repo, txt.encode())
    row = repo.one("SELECT name FROM item WHERE item_id=9000099")
    assert row is not None and row["name"] == "Evil Item"


def test_gi112_migration_cleans_names_stored_before(tmp_path):
    p = tmp_path / "old.db"
    repo = SQLiteRepository(str(p))
    repo.close()
    c = sqlite3.connect(p)
    c.execute("INSERT INTO item (item_id, name, source, verification, updated_at) VALUES (1, ?, 'x', 'unverified', 1)",
              (HOSTILE[1][0],))
    c.execute("INSERT INTO item (item_id, name, source, verification, updated_at) VALUES (2, 'Fine', 'x', 'unverified', 1)")
    c.execute("DELETE FROM schema_migrations WHERE version=11")
    c.execute("PRAGMA user_version = 0")                    # as a database from before this version
    c.commit()
    c.close()
    from goldintel.db import repository as R
    R._MIGRATED.clear()
    repo = SQLiteRepository(str(p))
    assert repo.one("SELECT name FROM item WHERE item_id=1")["name"] == "Raider Shortsword"
    assert repo.one("SELECT name FROM item WHERE item_id=2")["name"] == "Fine"
    assert 11 in {r["version"] for r in repo.query("SELECT version FROM schema_migrations")}


def test_gi112_data_file_names_are_plain_and_valid_lua():
    data = {"markets": {"horde": {"deals": [{"id": 1, "n": HOSTILE[1][0], "b": 5}],
                                  "cross": [{"id": 2, "n": "a||b|r\n", "k": "2|sfx:5"}]}},
            "route": {"name": "|cffffffffRoute|r", "zone": "Zone|T x|t"}}
    s = datafile.render(data)
    assert "|c" not in s and "|H" not in s and "|T" not in s
    assert '"2|sfx:5"' in s                                  # item keys are data, never touched
    assert data["markets"]["horde"]["deals"][0]["n"] == "Raider Shortsword"
    assert data["markets"]["horde"]["cross"][0]["n"] == "a/b"
    assert data["route"] == {"name": "Route", "zone": "Zone"}
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
    import luarun
    if luarun.find_lib():
        L = luarun.Lua()
        assert L.run((s + 'assert(GoldIntelData.markets.horde.deals[1].n == "Raider Shortsword")').encode(), "t") is None
        L.close()


def test_gi112_dashboard_gets_the_plain_name(tmp_path):
    from goldintel.services import Services
    repo = SQLiteRepository(str(tmp_path / "d.db"))
    item_record(repo, 9000003, {"name": "|cff9d9d9dJunk|r"}, "blizzard_static_forever", 1)
    repo.commit()
    assert Services(repo).names(["9000003"]).get("9000003") == "Junk"

"""Sync follow-up: item stats stubs. Once the app acknowledged an itemStats entry the addon keeps only
{ t, u } of it (format 3). The importer skips stubs, never touches a stored row because of one, and
tells the addon (ack.rs) when a stub's reading is not in this database; every ack names the database
(ack.db) so the addon can tell a new one. All data is SYNTHETIC."""
import json

from goldintel.companion import datafile
from goldintel.companion.importer import ack_for_addon, db_id, import_export
from goldintel.db.repository import SQLiteRepository

from test_sync_sections import T0, repo_at, save, world

Q = "SELECT * FROM item_link_stats ORDER BY item_string"


def rows(repo):
    return [tuple(r) for r in repo.query(Q)]


def stubbed(w: dict, every: int = 1, dt: int = 0) -> dict:
    """The same save after the addon cut acknowledged entries down (every n-th; the rest stay whole)."""
    for i, (k, e) in enumerate(list(w["itemStats"].items())):
        if i % every == 0:
            w["itemStats"][k] = {"t": e["t"] + dt, "u": e["u"] + 500}
    w["savedAt"] += 2000
    return w


def test_stubs_are_skipped_and_stored_rows_stay_as_they_were(tmp_path):
    repo = repo_at(tmp_path)
    import_export(repo, save(world()))
    before = rows(repo)
    assert len(before) == 40
    rep = import_export(repo, save(stubbed(world())))
    assert rep.stat_stubs == 40 and rep.stat_stubs_unknown == 0 and rep.item_stats == 0
    assert rows(repo) == before                                  # nothing replaced, nothing deleted
    assert "rs" not in ack_for_addon(repo)["acc-syn-1"]
    assert not [w for w in rep.warnings if "item stats" in w]
    # a mix of stubs and whole entries, one of them a new reading
    w = stubbed(world(), every=2)
    w["itemStats"]["9000001::"]["t"] = T0 + 77
    w["itemStats"]["9000001::"]["s"]["STA"] = 50
    del w["itemStats"]["9000001::"]["s"]["ITEM_MOD_STAMINA_SHORT"]
    rep = import_export(repo, save(w))
    assert rep.stat_stubs == 20 and rep.item_stats == 1
    after = rows(repo)
    assert len(after) == 40 and [r for r in after if r[0] != "9000001::"] == [r for r in before if r[0] != "9000001::"]
    assert json.loads(repo.one("SELECT stats FROM item_link_stats WHERE item_string='9000001::'")["stats"])["ITEM_MOD_STAMINA_SHORT"] == 50


def test_a_database_without_the_readings_asks_for_a_resend(tmp_path):
    old, new = repo_at(tmp_path, "old.db"), repo_at(tmp_path, "new.db")
    import_export(old, save(world()))
    data = save(stubbed(world()))
    rep = import_export(new, data)                               # a fresh database gets only stubs
    assert rep.stat_stubs == 40 and rep.stat_stubs_unknown == 40
    assert rows(new) == []                                       # no empty rows made from stubs
    assert ack_for_addon(new)["acc-syn-1"]["rs"] == 1
    assert any("item stats: 40 reading(s)" in w for w in rep.warnings)
    # the same file again: still asked (a section with unknown stubs is never skipped as unchanged)
    rep = import_export(new, data)
    assert "itemStats" not in rep.unchanged and ack_for_addon(new)["acc-syn-1"]["rs"] == 1
    # the addon dropped its stubs and read the items again: whole entries, the request ends
    w = world(t=T0 + 5000)
    rep = import_export(new, save(w))
    assert rep.item_stats == 40 and rep.stat_stubs == 0
    assert "rs" not in ack_for_addon(new)["acc-syn-1"]
    assert [r[:-1] for r in rows(new)] == [r[:-1] for r in rows(old)]     # the same readings (but their time)


def test_a_stub_newer_than_the_stored_reading_is_unknown_too(tmp_path):
    """A restored backup: the row is there but older than what the stub stands for."""
    repo = repo_at(tmp_path)
    import_export(repo, save(world()))
    before = rows(repo)
    rep = import_export(repo, save(stubbed(world(), dt=3600)))
    assert rep.stat_stubs_unknown == 40 and rows(repo) == before
    assert ack_for_addon(repo)["acc-syn-1"]["rs"] == 1


def test_unchanged_stubbed_section_is_skipped_like_any_other(tmp_path):
    repo = repo_at(tmp_path)
    import_export(repo, save(world()))
    data = save(stubbed(world()))
    assert import_export(repo, data).unchanged == ["items"]
    rep = import_export(repo, data)
    assert rep.unchanged == ["itemStats", "items"] and "rs" not in ack_for_addon(repo)["acc-syn-1"]


def test_every_ack_names_its_database(tmp_path):
    a, b = repo_at(tmp_path, "a.db"), repo_at(tmp_path, "b.db")
    assert db_id(a) is None and ack_for_addon(a) == {}
    import_export(a, save(world()))
    import_export(b, save(world()))
    ida, idb = ack_for_addon(a)["acc-syn-1"]["db"], ack_for_addon(b)["acc-syn-1"]["db"]
    assert isinstance(ida, str) and len(ida) == 16 and ida != idb
    import_export(a, save(stubbed(world())))
    assert ack_for_addon(a)["acc-syn-1"]["db"] == ida             # stable for the life of the database
    assert SQLiteRepository(str(tmp_path / "a.db")).get_setting("db.id") == ida
    # written into the game's data file as plain fields an older addon ignores
    lua = datafile.to_lua({"ack": ack_for_addon(a)})
    assert f'db="{ida}"' in lua.replace(" ", "") and "t=" in lua
    # an ack an older database stored as a number gets the id too once there is one
    a.set_setting("sv_ack", {"old-1": 1795000000})
    assert ack_for_addon(a) == {"old-1": {"t": 1795000000, "skip": [], "db": ida}}


def test_older_formats_read_as_before(tmp_path):
    """Formats 1 and 2 know no stubs: an entry without `s` there is imported as it always was."""
    for schema in (1, 2):
        repo = repo_at(tmp_path, f"s{schema}.db")
        w = world(schema=schema)
        w["itemStats"]["9000001::"] = {"t": T0, "u": T0}
        rep = import_export(repo, save(w))
        assert rep.stat_stubs == 0 and rep.item_stats == 40
        assert json.loads(repo.one("SELECT stats FROM item_link_stats WHERE item_string='9000001::'")["stats"]) == {}
    # format 3 without stubs, and with: the same table
    a, b = repo_at(tmp_path, "a.db"), repo_at(tmp_path, "b.db")
    import_export(a, save(world()))
    import_export(b, save(world()))
    import_export(b, save(stubbed(world())))
    assert rows(a) == rows(b)

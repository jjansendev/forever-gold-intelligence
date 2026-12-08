"""Sync Y1: the importer skips the sections whose text is unchanged since the last import (itemStats,
items) - only when skipping provably gives the same database - and parses everything on any doubt.
Sync Y2: itemStats in export format 3 (short stat codes) imports exactly like the long keys.
All data is SYNTHETIC (same shape as a real save; no real file is used)."""
import json
import sqlite3

import pytest

from goldintel.companion import importer, statcodes
from goldintel.companion.importer import SKIP_SETTING, import_export
from goldintel.companion.svparser import assemble, parse_saved_variables, split_sections
from goldintel.db.repository import SQLiteRepository

T0 = 1_795_000_000


def lua(v, ind=0) -> str:
    """A value written the way WoW writes SavedVariables (one entry per line, trailing commas)."""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, str):
        return '"' + v.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'
    pad = "\t" * (ind + 1)
    if isinstance(v, list):
        body = "".join(f"{pad}{lua(x, ind + 1)},\n" for x in v)
    else:
        body = "".join(f"{pad}[{lua(k)}] = {lua(x, ind + 1)},\n" if isinstance(k, str) else
                       f"{pad}[{k}] = {lua(x, ind + 1)},\n" for k, x in v.items())
    return "{\n" + body + "\t" * ind + "}"


def save(db: dict, char: dict | None = None) -> bytes:
    out = "\nGoldIntelDB = " + lua(db) + "\n"
    if char is not None:
        out += "GoldIntelCharDB = " + lua(char) + "\n"
    return out.replace("\n", "\r\n").encode()


def stats_entry(i: int, t: int, short: bool = False) -> dict:
    s = {"ITEM_MOD_STAMINA_SHORT": i % 7 + 1, "RESISTANCE0_NAME": 30 + i, "ITEM_MOD_FISHING_SHORT": 2,
         "ITEM_MOD_SOMETHING_NEW_SHORT": 1}                           # no code: kept as the game gave it
    if short:
        s = {statcodes.STAT_CODES.get(k, k): v for k, v in s.items()}
    return {"q": 2, "c": 4, "r": 10 + i % 30, "u": t + 50, "t": t, "sc": 2, "a": 30 + i, "l": 20,
            "e": "INVTYPE_WRIST", "s": s}


def world(n: int = 40, *, short: bool = False, t: int = T0, schema: int = 3) -> dict:
    return {
        "schema": schema, "accountKey": "acc-syn-1", "savedAt": t + 1000, "addonVersion": "0.17.2",
        "errors": [{"t": t, "where": "page:Cart", "err": "x.lua:1: bad argument #1 to 'SetText' ({text})"}],
        "items": {9_000_000 + i: {"name": f"Synthetic {{Item}} \"{i}\" -- not a comment", "q": 2, "ilvl": 20,
                                  "req": 15, "sell": 100 + i, "stack": 1, "cls": 4, "sub": 2, "t": t}
                  for i in range(n)},
        "itemStats": {f"{9_000_000 + i}::{'' if i % 3 else '12919'}": stats_entry(i, t, short) for i in range(n)},
        "vendors": {91_000: {"name": "Syn Vendor", "zone": "Nowhere", "t": t, "items": {9_000_001: [500, 1, 0]}}},
        "npcLevels": {92_000: {"lo": 10, "hi": 12, "t": t, "n": "Syn Mob"}},
        "characters": {}, "settings": {"ui": {"scale": 1}}, "scans": [], "sessions": [],
    }


def repo_at(tmp_path, name="i.db"):
    return SQLiteRepository(str(tmp_path / name))


def dump(repo) -> dict:
    """Every table but the import's own status settings."""
    out = {}
    for (t,) in repo.conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"):
        if t == "schema_migrations":
            continue
        cols = [c[1] for c in repo.conn.execute(f"PRAGMA table_info({t})")
                if c[1] not in ("created_at", "applied_at")]           # when the database was made
        rows = [tuple(r) for r in repo.conn.execute(f"SELECT {', '.join(cols)} FROM {t}")]
        if t == "user_setting":
            rows = [r for r in rows if r[0] not in (SKIP_SETTING, "last_addon_import", "sv_receipt", "db.id")]
        out[t] = sorted(rows, key=repr)
    return out


# ── the split ─────────────────────────────────────────────────────────────────────────────────────
def test_split_gives_each_section_and_reassembles_to_the_same_parse():
    text = save(world(), {"ui": {"x": 1}}).decode()
    sp = split_sections(text)
    assert sp is not None
    keys = [k for k, _ in sp["entries"]]
    assert {"items", "itemStats", "errors", "schema", "vendors"} <= set(keys)
    assert [n for n, _ in sp["globals"]] == ["GoldIntelDB", "GoldIntelCharDB"]
    full = parse_saved_variables(text)
    assert parse_saved_variables(assemble(sp, set(keys))) == full
    part = parse_saved_variables(assemble(sp, set(keys) - {"itemStats", "items"}))
    assert part["GoldIntelCharDB"] == full["GoldIntelCharDB"]
    assert part["GoldIntelDB"] == {k: v for k, v in full["GoldIntelDB"].items() if k not in ("itemStats", "items")}
    for k, raw in sp["entries"]:                  # each piece is exactly one entry
        assert parse_saved_variables("GoldIntelDB = {" + raw + "}")["GoldIntelDB"] == {k: full["GoldIntelDB"][k]}


@pytest.mark.parametrize("text", [
    'GoldIntelDB = { ["a"] = 1, -- a comment\n ["b"] = 2 }',
    "GoldIntelDB = { ['a'] = 1 }",
    'GoldIntelDB = { ["a"] = [[long]] }',
    'GoldIntelDB = { ["a"] = { 1, 2 }',                      # unbalanced
    'GoldIntelDB = { ["a"] = 1 } }',
    'GoldIntelDB = { ["a"] = "unterminated }',
    'GoldIntelDB = { 1, 2 }',                                 # positional at depth 1
    'GoldIntelDB = { [1] = 2 }',                              # non-string key
    'GoldIntelDB = { ["a"] = 1, ["a"] = 2 }',                 # a key twice
    'GoldIntelDB = { ["a"] = 1 ["b"] = 2 }',                  # no separator
    'GoldIntelDB = { ["a"] = 1 }\nGoldIntelDB = { }',
    'Other = { ["a"] = 1 }',                                  # no GoldIntelDB
    'GoldIntelDB = 5',
    'GoldIntelDB = { ["a\\"b"] = 1 }',                        # an escape in a depth-1 key
])
def test_split_says_none_on_any_doubt(text):
    assert split_sections(text) is None


def test_split_handles_braces_quotes_and_escapes_inside_strings():
    text = ('GoldIntelDB = {\n["a"] = "x } { y, z; \\" -- [[ q",\n["b"] = { ["c"] = "}}}", ["d"] = { 1, "{" } },\n'
            '["e"] = -1.5e3;\n}\nGoldIntelCharDB = nil\n')
    sp = split_sections(text)
    assert [k for k, _ in sp["entries"]] == ["a", "b", "e"]
    assert parse_saved_variables(assemble(sp, {"a", "b", "e"})) == parse_saved_variables(text)
    assert parse_saved_variables(assemble(sp, {"b"}))["GoldIntelDB"] == {"b": {"c": "}}}", "d": [1, "{"]}}


# ── the skip ──────────────────────────────────────────────────────────────────────────────────────
def test_unchanged_sections_are_skipped_and_give_identical_tables(tmp_path, monkeypatch):
    monkeypatch.setattr(importer, "now_ms", lambda: T0 * 1000 + 5_000_000)
    files = [save(world()), save(world()), save(world(schema=3, t=T0)), save(world())]
    full, skip = repo_at(tmp_path, "full.db"), repo_at(tmp_path, "skip.db")
    for i, f in enumerate(files):
        a = import_export(full, f, skip_unchanged=False)
        b = import_export(skip, f)
        assert a.unchanged == []
        assert b.unchanged == ([] if i == 0 else ["itemStats", "items"])
        assert dump(full) == dump(skip)
    assert b.sections["items"] == "unchanged" and b.sections["itemStats"] == "unchanged"
    assert b.items == 0 and b.item_stats == 0 and a.items == 40
    assert skip.one("SELECT count(*) n FROM item_link_stats")["n"] == 40


def test_a_changed_section_is_imported_again(tmp_path):
    repo = repo_at(tmp_path)
    w = world()
    import_export(repo, save(w))
    w["items"][9_000_003]["name"] = "Renamed"
    w["items"][9_000_003]["t"] = T0 + 10
    rep = import_export(repo, save(w))
    assert rep.unchanged == ["itemStats"] and rep.items == 40
    assert repo.one("SELECT name FROM item WHERE item_id=9000003")["name"] == "Renamed"
    w["itemStats"]["9000004::"]["t"] = T0 + 20
    w["itemStats"]["9000004::"]["s"]["STA"] = 99
    del w["itemStats"]["9000004::"]["s"]["ITEM_MOD_STAMINA_SHORT"]
    rep = import_export(repo, save(w))
    assert rep.unchanged == ["items"] and rep.item_stats == 1
    st = json.loads(repo.one("SELECT stats FROM item_link_stats WHERE item_string='9000004::'")["stats"])
    assert st["ITEM_MOD_STAMINA_SHORT"] == 99


def test_a_table_changed_outside_the_import_means_a_full_import(tmp_path):
    repo = repo_at(tmp_path)
    data = save(world())
    import_export(repo, data)
    # another writer (data hub, Blizzard API) touched an item: re-importing would put the addon's back
    repo.conn.execute("UPDATE item SET name='Other source', source='blizzard' WHERE item_id=9000001")
    repo.conn.execute("DELETE FROM item_link_stats WHERE item_string='9000002::'")
    repo.conn.commit()
    rep = import_export(repo, data)
    assert rep.unchanged == []
    assert repo.one("SELECT name FROM item WHERE item_id=9000001")["name"].startswith("Synthetic")
    assert repo.one("SELECT 1 FROM item_link_stats WHERE item_string='9000002::'")
    assert import_export(repo, data).unchanged == ["itemStats", "items"]


def test_a_table_changed_between_the_parse_and_the_write_lock_is_parsed_then(tmp_path, monkeypatch):
    repo = repo_at(tmp_path)
    data = save(world())
    import_export(repo, data)
    real = importer._recheck_skips

    def meddle(r, db, plan, dropped):
        r.conn.execute("DELETE FROM item WHERE item_id=9000004")
        real(r, db, plan, dropped)
    monkeypatch.setattr(importer, "_recheck_skips", meddle)
    rep = import_export(repo, data)
    assert rep.unchanged == ["itemStats"]
    assert repo.one("SELECT 1 FROM item WHERE item_id=9000004")


def test_no_skip_without_certainty(tmp_path):
    repo = repo_at(tmp_path)
    # items without their own time are stamped with each save's time: never skipped
    w = world()
    for e in w["items"].values():
        del e["t"]
    import_export(repo, save(w))
    w["savedAt"] += 100
    assert import_export(repo, save(w)).unchanged == ["itemStats"]
    # a file the split doubts (a comment): parsed whole, and the stored state for the account is dropped
    data = save(world())
    import_export(repo, data)
    commented = data.replace(b"GoldIntelDB = {", b"-- written by hand\r\nGoldIntelDB = {", 1)
    assert import_export(repo, commented).unchanged == []
    assert "acc-syn-1" not in (repo.get_setting(SKIP_SETTING) or {})
    assert import_export(repo, data).unchanged == []
    assert import_export(repo, data).unchanged == ["itemStats", "items"]
    # no account key: nothing recorded, nothing skipped
    w = world()
    del w["accountKey"]
    import_export(repo, save(w))
    assert import_export(repo, save(w)).unchanged == []


def test_a_section_with_bad_records_or_values_is_never_skipped(tmp_path):
    repo = repo_at(tmp_path)
    w = world()
    text = save(w).replace(b'["sell"] = 100,', b'["sell"] = 1e999,', 1)      # a value the parser leaves out
    import_export(repo, text)
    assert import_export(repo, text).unchanged == ["itemStats"]
    # a new app version (or another schema) re-imports everything once
    data = save(world())
    import_export(repo, data)
    monkey = importer.SKIP_FORMAT
    try:
        importer.SKIP_FORMAT = monkey + 1
        assert import_export(repo, data).unchanged == []
    finally:
        importer.SKIP_FORMAT = monkey


def test_failed_import_records_nothing(tmp_path, monkeypatch):
    repo = repo_at(tmp_path)
    data = save(world())

    def boom(*_a, **_k):
        raise sqlite3.OperationalError("disk I/O error")
    monkeypatch.setattr(importer, "_import_diagnostics", boom)
    with pytest.raises(sqlite3.OperationalError):
        import_export(repo, data)
    assert (repo.get_setting(SKIP_SETTING) or {}) == {}
    monkeypatch.undo()
    assert import_export(repo, data).unchanged == []
    assert import_export(repo, data).unchanged == ["itemStats", "items"]


def test_parse_errors_still_name_the_real_line(tmp_path):
    repo = repo_at(tmp_path)
    good = save(world())
    import_export(repo, good)
    bad = good.replace(b'["schema"] = 3,', b'["schema"] = os.exit(),', 1)
    with pytest.raises(ValueError) as e:
        import_export(repo, bad)
    line = bad.decode().split("\n").index(next(x for x in bad.decode().split("\n") if "os.exit" in x)) + 1
    assert f"line {line}:" in str(e.value)
    # also inside a section parsed on its own (itemStats)
    bad = good.replace(b'["sc"] = 2,', b'["sc"] = io.open(),', 1)
    with pytest.raises(ValueError) as e:
        import_export(repo, bad)
    line = bad.decode().split("\n").index(next(x for x in bad.decode().split("\n") if "io.open" in x)) + 1
    assert f"line {line}:" in str(e.value)


# ── format 3: short stat codes ───────────────────────────────────────────────────────────────────
def test_short_and_long_stat_keys_import_identically(tmp_path):
    a, b, c = repo_at(tmp_path, "a.db"), repo_at(tmp_path, "b.db"), repo_at(tmp_path, "c.db")
    import_export(a, save(world(schema=2)))                   # an older addon: long keys
    import_export(b, save(world(short=True)))                 # format 3, converted
    mixed = world()
    for i, (k, e) in enumerate(world(short=True)["itemStats"].items()):
        if i % 2:
            mixed["itemStats"][k] = e                         # half converted (the addon converts gradually)
    import_export(c, save(mixed))
    q = "SELECT * FROM item_link_stats ORDER BY item_string"
    ra = [tuple(r) for r in a.query(q)]
    assert ra == [tuple(r) for r in b.query(q)] == [tuple(r) for r in c.query(q)]
    st = json.loads(a.one("SELECT stats FROM item_link_stats WHERE item_string='9000001::'")["stats"])
    assert set(st) == {"ITEM_MOD_STAMINA_SHORT", "RESISTANCE0_NAME", "ITEM_MOD_FISHING_SHORT", "ITEM_MOD_SOMETHING_NEW_SHORT"}


def test_conversion_of_an_imported_entry_changes_nothing(tmp_path):
    """The addon converts entries in place (same t): the import writes nothing for them."""
    repo = repo_at(tmp_path)
    import_export(repo, save(world()))
    before = [tuple(r) for r in repo.query("SELECT * FROM item_link_stats ORDER BY item_string")]
    rep = import_export(repo, save(world(short=True)))
    assert rep.unchanged == ["items"] and rep.item_stats == 0
    assert [tuple(r) for r in repo.query("SELECT * FROM item_link_stats ORDER BY item_string")] == before


def test_expand_keeps_unknown_and_prefers_long():
    assert statcodes.expand({"INT": 3, "ITEM_MOD_X_SHORT": 1}) == {"ITEM_MOD_INTELLECT_SHORT": 3, "ITEM_MOD_X_SHORT": 1}
    assert statcodes.expand({"INT": 3, "ITEM_MOD_INTELLECT_SHORT": 4}) == {"ITEM_MOD_INTELLECT_SHORT": 4}
    assert statcodes.expand("junk") == "junk"
    assert len(set(statcodes.STAT_CODES.values())) == len(statcodes.STAT_CODES)
    assert not set(statcodes.STAT_CODES.values()) & set(statcodes.STAT_CODES)


def test_schema_3_is_read_and_4_is_refused(tmp_path):
    repo = repo_at(tmp_path)
    assert import_export(repo, b'GoldIntelDB = { ["schema"] = 3 }').schema == 3
    with pytest.raises(ValueError, match="newer Gold Intel addon"):
        import_export(repo, b'GoldIntelDB = { ["schema"] = 4 }')

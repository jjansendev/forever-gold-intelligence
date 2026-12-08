"""Honest ack (GI-001, P2-01): the app acknowledges only what it stored, and the addon deletes only that.
Python + Lua round trip: the importer's ack goes through the real GoldIntelData.lua writer and the
real addon's pruneImported (tools/addon_test mock)."""
import sys
from pathlib import Path

import pytest

from goldintel.companion import datafile
from goldintel.companion.importer import ack_for_addon, import_export, receipts_for_addon
from goldintel.db.repository import SQLiteRepository

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import luarun  # noqa: E402

FIX = (Path(__file__).parent / "fixtures" / "GoldIntel_sample.lua").read_text()
SAVED = 1795004000


def with_save(text, saved=SAVED, key="acc-1"):
    return text.replace('["schema"] = 1,', f'["schema"] = 1,\n\t["accountKey"] = "{key}",\n\t["savedAt"] = {saved},', 1)


def unknown_faction(text):
    """INT-003: UnitFactionGroup was nil at the scan and the scanning character is not in the file."""
    return text.replace('["id"] = "Player-0-0A1B2C3D-1795001000",', '["id"] = "Player-9-STRANGER-1795001000",', 1) \
               .replace('["faction"] = "horde",\n\t\t\t["zone"] = "Orgrimmar"', '["faction"] = "unknown",\n\t\t\t["zone"] = "Orgrimmar"', 1)


def test_skipped_scan_is_named_and_not_acked():
    txt = with_save(unknown_faction(FIX))
    assert '"unknown"' in txt and "STRANGER" in txt
    repo = SQLiteRepository()
    rep = import_export(repo, txt.encode())
    assert rep.scans_imported == 0
    assert rep.skipped_scans == ["Player-9-STRANGER-1795001000"]
    assert ack_for_addon(repo) == {"acc-1": {"t": SAVED, "skip": ["Player-9-STRANGER-1795001000"],
                                             "db": repo.get_setting("db.id")}}       # + the database's id (stubs)
    rc = receipts_for_addon(repo)["acc-1"]
    assert rc["ok"] == 1 and rc["skipped"] == 1 and "unknown faction" in rc["msg"]


def test_unknown_faction_resolved_from_the_scanning_character():
    """The scan id names the character: its faction files the scan instead of skipping it."""
    txt = with_save(FIX.replace('["faction"] = "horde",\n\t\t\t["zone"] = "Orgrimmar"',
                                '["faction"] = "unknown",\n\t\t\t["zone"] = "Orgrimmar"', 1))
    repo = SQLiteRepository()
    rep = import_export(repo, txt.encode())
    assert rep.scans_imported == 1 and rep.skipped_scans == []
    assert repo.one("SELECT market_id FROM ingest_batch")["market_id"] == "forever.us.pvp.horde"


def test_older_file_does_not_move_the_ack_back():
    repo = SQLiteRepository()
    import_export(repo, with_save(FIX, SAVED + 100).encode())
    import_export(repo, with_save(FIX, SAVED).encode())
    assert ack_for_addon(repo)["acc-1"]["t"] == SAVED + 100


def test_legacy_number_ack_is_exported_in_the_new_shape():
    repo = SQLiteRepository()
    repo.set_setting("sv_ack", {"old-1": 1795000000})
    assert ack_for_addon(repo) == {"old-1": {"t": 1795000000, "skip": []}}


def test_data_file_carries_format_2_ack_receipt_and_ext_version():
    from goldintel.services import Services
    repo = SQLiteRepository()
    import_export(repo, with_save(unknown_faction(FIX)).encode())
    st = datafile.user_state(Services(repo), SAVED * 1000)
    assert st["ack"]["acc-1"]["skip"] == ["Player-9-STRANGER-1795001000"]
    assert st["receipt"]["acc-1"]["skipped"] == 1
    assert "receipt" in datafile.USER_KEYS and datafile.FORMAT == 2
    full = datafile.build(Services(repo), SAVED * 1000)
    assert full["v"] == 2 and full["ext"] == {"v": datafile.EXT_VERSION}


def test_newer_export_schema_is_refused_with_a_clear_message():
    repo = SQLiteRepository()
    with pytest.raises(ValueError, match="newer Gold Intel addon"):
        import_export(repo, FIX.replace('["schema"] = 1,', '["schema"] = 4,', 1).encode())
    assert import_export(repo, FIX.replace('["schema"] = 1,', '["schema"] = 2,', 1).encode()).scans_imported == 1


LUA_ROUND_TRIP = r'''
dofile(TEST_DIR .. "/mock_wow.lua")
MOCK.time = SAVED + 60
%(sv)s
%(data)s
local ns = {}
for line in io.lines(ADDON_DIR .. "/GoldIntel.toc") do
  line = line:gsub("\r", "")
  if line ~= "" and not line:match("^#") and line ~= "GoldIntelData.lua" then
    local chunk = assert(loadfile(ADDON_DIR .. "/" .. line))
    chunk("GoldIntel", ns)
  end
end
fire("ADDON_LOADED", "GoldIntel")
local ids = {}
for _, sc in ipairs(GoldIntelDB.scans) do ids[#ids + 1] = sc.id end
RESULT = table.concat(ids, ",")
local f = assert(io.open(OUT, "w")); f:write(RESULT); f:close()
'''


@pytest.mark.skipif(luarun.find_lib() is None, reason="liblua 5.4 not installed")
def test_round_trip_addon_keeps_the_skipped_scan(tmp_path):
    """INT-003 inverted: the never-imported scan used to be pruned at the next login."""
    from goldintel.services import Services
    sv = with_save(unknown_faction(FIX))
    sv = sv.replace("GoldIntelCharDB = nil", "")
    repo = SQLiteRepository()
    import_export(repo, sv.encode())
    data = datafile.build(Services(repo), SAVED * 1000)
    lua_data = datafile.render(data)
    out = tmp_path / "out.txt"
    src = (f"ADDON_DIR = {str(ROOT / 'addon' / 'GoldIntel')!r}; TEST_DIR = {str(ROOT / 'tools' / 'addon_test')!r}; "
           f"OUT = {str(out)!r}; SAVED = {SAVED}\n") + LUA_ROUND_TRIP % {"sv": sv, "data": lua_data}
    lua = luarun.Lua()
    err = lua.run(src.encode(), "roundtrip.lua")
    lua.close()
    assert err is None, err
    # the failed (empty) scan was acked and pruned; the skipped one stays
    assert out.read_text() == "Player-9-STRANGER-1795001000"

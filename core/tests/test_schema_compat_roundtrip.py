"""GB-146 (INT-019) round trip: an older addon that loads saved data from a newer Gold Intel (higher export
schema) keeps that file as the newer version wrote it (schema stamp included), so the importer sees the
real schema and decides: a newer schema is refused with a clear message (nothing half-imported); the
addon's own schema still imports."""
import sys
from pathlib import Path

import pytest

from goldintel.companion.importer import SUPPORTED_SCHEMA, import_export
from goldintel.db.repository import SQLiteRepository

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import luarun  # noqa: E402

FIX = (Path(__file__).parent / "fixtures" / "GoldIntel_sample.lua").read_text()

SESSION = r'''
dofile(TEST_DIR .. "/mock_wow.lua")
%(sv)s
local ns = {}
for line in io.lines(ADDON_DIR .. "/GoldIntel.toc") do
  line = line:gsub("\r", "")
  if line ~= "" and not line:match("^#") and line ~= "GoldIntelData.lua" then
    assert(loadfile(ADDON_DIR .. "/" .. line))("GoldIntel", ns)
  end
end
fire("ADDON_LOADED", "GoldIntel")
fire("PLAYER_LOGIN")
advance(10)
ns.logError("session", "something")
fire("PLAYER_LOGOUT")
local f = assert(io.open(OUT, "w"))
f:write(serializeSV("GoldIntelDB", GoldIntelDB))
f:write(serializeSV("GoldIntelCharDB", GoldIntelCharDB or {}))
f:close()
'''


def run_session(tmp_path, sv: str) -> str:
    out = tmp_path / "saved.lua"
    src = (f"ADDON_DIR = {str(ROOT / 'addon' / 'GoldIntel')!r}; TEST_DIR = {str(ROOT / 'tools' / 'addon_test')!r}; "
           f"OUT = {str(out)!r}\n") + SESSION % {"sv": sv.replace("GoldIntelCharDB = nil", "")}
    lua = luarun.Lua()
    if not lua.is51:
        src = "LUA51_EMULATE = true\n" + src
    err = lua.run(src.encode(), "schema_compat.lua")
    lua.close()
    assert err is None, err
    return out.read_text()


@pytest.mark.skipif(luarun.find_lib() is None, reason="liblua not installed")
def test_gb146_newer_schema_survives_an_older_addon_and_the_importer_refuses_it(tmp_path):
    newer = SUPPORTED_SCHEMA + 1
    saved = run_session(tmp_path, FIX.replace('["schema"] = 1,', f'["schema"] = {newer},', 1))
    assert f'["schema"] = {newer},' in saved, "the older addon must not downgrade the stamp"
    assert '"something"' not in saved, "nothing from the read-only session is written"
    repo = SQLiteRepository()
    with pytest.raises(ValueError, match="newer Gold Intel addon"):
        import_export(repo, saved.encode())
    assert repo.one("SELECT COUNT(*) AS n FROM ingest_batch")["n"] == 0


@pytest.mark.skipif(luarun.find_lib() is None, reason="liblua not installed")
def test_gb146_own_schema_round_trips_and_imports(tmp_path):
    saved = run_session(tmp_path, FIX)
    assert f'["schema"] = {SUPPORTED_SCHEMA},' in saved
    rep = import_export(SQLiteRepository(), saved.encode())
    assert rep.schema == SUPPORTED_SCHEMA and rep.scans_imported >= 1

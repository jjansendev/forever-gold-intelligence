"""The in-game addon, checked offline: every file parses, uses only Lua 5.1 syntax (WoW's version),
and the behaviour tests in tools/addon_test pass against a mock WoW API (needs liblua 5.4)."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
import luarun  # noqa: E402

import os  # noqa: E402

# CI sets GOLDINTEL_REQUIRE_LUA=1: a missing liblua is then a failure, not a silent skip (GI-028)
if luarun.find_lib() is None and os.environ.get("GOLDINTEL_REQUIRE_LUA") == "1":
    raise RuntimeError("liblua 5.4 not found but GOLDINTEL_REQUIRE_LUA=1 (install liblua5.4-0)")
pytestmark = pytest.mark.skipif(luarun.find_lib() is None, reason="liblua 5.4 not installed")


def test_addon_files_parse_and_use_lua51_syntax():
    assert luarun.check_addon() == []


def test_addon_behaviour():
    assert luarun.run_addon_tests() is None


def test_addon_save_file_imports_cleanly(tmp_path):
    """Round trip: the addon's data after every feature, written like WoW writes SavedVariables,
    must import with the real importer (scans, searches, mail, sessions, positions, ack)."""
    from goldintel.companion.importer import import_export
    from goldintel.db.repository import SQLiteRepository
    sv = tmp_path / "GoldIntel.lua"
    assert luarun.run_addon_tests(str(sv)) is None
    repo = SQLiteRepository(str(tmp_path / "gi.db"))
    rep = import_export(repo, sv.read_bytes())
    assert rep.characters == 1 and rep.scans_imported == 2 and rep.mail == 2 and rep.sessions == 1, rep.__dict__
    assert repo.get_setting("sv_ack")
    kinds = {r["kind"] for r in repo.query("SELECT kind FROM auction_mail")}
    assert kinds == {"sale", "expired"}

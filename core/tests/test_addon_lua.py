"""The in-game addon, checked offline: every file parses, uses only Lua 5.1 syntax (WoW's version),
and the behaviour tests in tools/addon_test pass against a mock WoW API. Runs on Lua 5.1 / LuaJIT when
installed, else on Lua 5.4 with the 5.1 emulation layer (tools/addon_test/compat51.lua)."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
import luarun  # noqa: E402

import os  # noqa: E402

# CI sets GOLDINTEL_REQUIRE_LUA=1: a missing liblua is then a failure, not a silent skip (GI-028)
if os.environ.get("GOLDINTEL_REQUIRE_LUA") == "1" and luarun.require_ok():
    raise RuntimeError(f"GOLDINTEL_REQUIRE_LUA=1: {luarun.require_ok()}")
pytestmark = pytest.mark.skipif(luarun.find_lib() is None, reason="no liblua (5.1 or 5.4) installed")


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
    # one scan: the visit's searches (no full scan of the addon's own since 0.27: Auctionator's)
    assert rep.characters == 1 and rep.scans_imported == 1 and rep.mail == 2 and rep.sessions == 1, rep.__dict__
    assert repo.get_setting("sv_ack")
    kinds = {r["kind"] for r in repo.query("SELECT kind FROM auction_mail")}
    assert kinds == {"sale", "expired"}


# ── Lua 5.1 fidelity (P6-04, GI-100, TST-006) ─────────────────────────────────────────────────────
def _run(src: str, emulate: bool = True) -> str | None:
    lua = luarun.Lua()
    pre = ""
    if emulate and lua.emulates51:
        pre = f"dofile({str(luarun.TEST_DIR / 'compat51.lua')!r})\n"
    try:
        return lua.run((pre + src).encode(), "probe.lua")
    finally:
        lua.close()


def test_runtime_is_described_and_51_preferred():
    lua = luarun.Lua()
    try:
        d = lua.describe()
        assert lua.path in d
        if lua.is51:
            assert not lua.emulates51 and lua.version in ("5.1", "LuaJIT")
        else:
            assert lua.emulates51 and "emulation" in d
    finally:
        lua.close()
    # a 5.1 library anywhere in the candidates wins over 5.4
    assert luarun.CANDIDATES.index(luarun.CANDIDATES_51[0]) < luarun.CANDIDATES.index(luarun.CANDIDATES_54[0])


def test_emulation_layer_behaves_like_wow_51():
    """On 5.1 itself these hold natively; on 5.4 the emulation layer makes them hold."""
    err = _run("""
      assert(table.unpack == nil and table.move == nil and math.type == nil and utf8 == nil and bit32 == nil)
      assert(unpack({7, 8}) == 7)
      assert(tostring(6 / 2) == "3", tostring(6 / 2))
      assert(tostring(0.1) == "0.1" and tostring(1e15) == "1e+15" and tostring(-0.5) == "-0.5")
      assert(string.format("%d", 2.7) == "2" and string.format("%d", -2.7) == "-2")
      assert(("%5.1f|%x|%d%%|%s"):format(1.5, 255.9, 3.99, "x") == "  1.5|ff|3%|x")
      assert(not pcall(load, "return 1"))
      assert(loadstring("return 41")() + 1 == 42)
      assert(string.rep("ab", 2) == "abab")
      assert(math.abs(math.log(math.exp(2)) - 2) < 1e-12)
      if _COMPAT51 then   -- arguments real 5.1 silently ignores: the emulation makes relying on them an error
        assert(not pcall(string.rep, "a", 2, ","))
        assert(not pcall(math.log, 8, 2))
        assert(not pcall(xpcall, print, print, 1))
      end
    """)
    assert err is None, err


def test_emulation_catches_52_only_code():
    """Each of these works on 5.4 and fails in WoW: it must fail in the tests too."""
    lua = luarun.Lua()
    native51 = lua.is51
    lua.close()
    snippets = ["local a, b = table.unpack({1, 2})", "return math.type(1)", "return utf8.char(72)",
                "return load('return 1')"]
    if not native51:                                   # real 5.1 ignores the separator instead
        snippets.append("return string.rep('a', 3, ',')")
    for snippet in snippets:
        assert _run(snippet) is not None, snippet


def test_lint_rejects_52_syntax_and_escapes():
    bad = {"local x = 7 // 2": "integer division", "local y = 1 & 3": "bitwise &", "goto done": "goto",
           "::done::": "label", 'local s = "\\x41"': "hex escape", 'local s = "a\\z  b"': "\\z escape",
           'local s = "\\u{48}"': "\\u{} escape"}
    for code, what in bad.items():
        problems = luarun.lint51(code)
        assert problems and what in problems[0], (code, problems)
    ok = ['local s = "ok\\\\x"', "-- 7 // 2 in a comment", "local s = '%d // %s'", 'local s = [[\\x41]]',
          "local u = ('x'):upper()", "if a ~= b then end"]
    for code in ok:
        assert luarun.lint51(code) == [], code


def test_require_lua51_fails_rather_than_skips(monkeypatch):
    lua = luarun.Lua()
    is51 = lua.is51
    lua.close()
    monkeypatch.setenv("GOLDINTEL_REQUIRE_LUA51", "1")
    assert (luarun.require_ok() is None) == is51
    monkeypatch.setenv("GOLDINTEL_LUA_LIB", "/nonexistent/liblua.so")
    assert "no liblua" in luarun.require_ok()

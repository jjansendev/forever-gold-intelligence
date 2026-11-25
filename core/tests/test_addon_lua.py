"""The in-game addon, checked offline: every file parses, uses only Lua 5.1 syntax (WoW's version),
and the behaviour tests in tools/addon_test pass against a mock WoW API (needs liblua 5.4)."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
import luarun  # noqa: E402

pytestmark = pytest.mark.skipif(luarun.find_lib() is None, reason="liblua 5.4 not installed")


def test_addon_files_parse_and_use_lua51_syntax():
    assert luarun.check_addon() == []


def test_addon_behaviour():
    assert luarun.run_addon_tests() is None

"""Sync Y2: the addon's short stat codes (Gear.lua ns.STAT_CODES) and the app's (statcodes.py) are the
same table, and a format-3 save written by the addon itself imports with the game's own keys."""
import json
import re
from pathlib import Path

import pytest

from goldintel.companion import statcodes
from goldintel.companion.importer import import_export
from goldintel.db.repository import SQLiteRepository

ROOT = Path(__file__).resolve().parents[2]


def lua_codes() -> dict:
    text = (ROOT / "addon" / "GoldIntel" / "Gear.lua").read_text(encoding="utf-8")
    m = re.search(r"ns\.STAT_CODES = \{(.*?)\n\}", text, re.S)
    assert m, "ns.STAT_CODES table not found in Gear.lua"
    return dict(re.findall(r'([A-Z0-9_]+)\s*=\s*"([A-Z0-9]+)"', m.group(1)))


def test_addon_and_app_codes_are_identical():
    assert lua_codes() == statcodes.STAT_CODES


def test_every_stat_key_the_app_scores_has_a_code():
    from goldintel.gear.rules import INGAME_PCT, INGAME_STAT
    assert set(INGAME_STAT) | set(INGAME_PCT) <= set(statcodes.STAT_CODES)


def test_addon_written_format_3_imports_with_the_games_keys(tmp_path, monkeypatch):
    import sys
    sys.path.insert(0, str(ROOT / "tools"))
    import luarun
    if luarun.find_lib() is None:
        pytest.skip("liblua not installed")
    monkeypatch.setenv("GI_TEST_ONLY", "test_zz_export")
    sv = tmp_path / "GoldIntel.lua"
    assert luarun.run_addon_tests(str(sv)) is None
    text = sv.read_text(encoding="utf-8")
    assert '["STR"] = 4' in text and '["schema"] = 3' in text            # the addon wrote format 3
    repo = SQLiteRepository(str(tmp_path / "rt.db"))
    rep = import_export(repo, sv.read_bytes())
    assert rep.schema == 3
    row = repo.one("SELECT stats FROM item_link_stats WHERE item_string='15210:1017:'")
    assert json.loads(row["stats"]) == {"ITEM_MOD_STRENGTH_SHORT": 4.0}

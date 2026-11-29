"""Extension test harness for in-game tabs (docs/INGAME_TABS.md): test one section + one tab in isolation.

    data_path = write_file(tmp_path, [("demo", demo_module)], svc=svc)     # Python export -> real Lua file
    snap = render_tab(data_path, "Demo", extra=[TAB_DEMO])                # mock client renders the tab
    assert snap["tables"][0]["rows"][0][1] == "3g"                         # what the player would see

write_file builds the sections strictly (a contract violation raises ExtensionError) on top of a small
core file, or of the real datafile.build(svc) with full=True (the same houses and core keys the game
gets). render_tab boots the whole addon in tools/addon_test/mock_wow.lua with that file as
GoldIntelData.lua, loads the extra tab files (a real tab's file is already in the TOC), opens the tab and
returns ns.tabs.snapshot(): state, message, header ("Data as of ..."), stale, action bar, and every
table's header, rows (cell texts, after the default sort) and empty text.
"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ADDON = ROOT / "addon" / "GoldIntel"
TEST_DIR = ROOT / "tools" / "addon_test"
TAB_DEMO = TEST_DIR / "tabs" / "TabDemo.lua"
sys.path.insert(0, str(ROOT / "tools"))
import luarun  # noqa: E402

from goldintel.companion import datafile, ingame  # noqa: E402
from goldintel.companion.trustexport import FORMAT_MINOR  # noqa: E402

NOW_MS = 1_795_600_000_000          # the mock client's clock (mock_wow.lua MOCK.time), in ms


def core_file(now_ms: int = NOW_MS, houses: dict | None = None) -> dict:
    """The smallest core data file the addon accepts (D.ok()), one market per house."""
    houses = houses or {"horde": "forever-us.horde", "alliance": "forever-us.alliance", "neutral": "forever-us.neutral"}
    return {"v": datafile.FORMAT, "vm": FORMAT_MINOR, "t": now_ms // 1000, "vendor": {}, "recipes": {},
            "markets": {k: {"id": m, "t": now_ms // 1000, "cur": 1, "items": {}, "tr": {}, "deals": [], "watch": [],
                            "cross": [], "vendorFlips": [], "toVendor": [], "recipes": {}} for k, m in houses.items()},
            "ext": {"v": datafile.EXT_VERSION}}


def build_data(modules, svc=None, now_ms: int = NOW_MS, houses: dict | None = None, full: bool = False,
               strict: bool = True) -> dict:
    """The data file dict with `modules` ([(file name, module)]) as its only sections."""
    if full:
        orig = ingame.discover
        ingame.discover = lambda: list(modules)
        try:
            if strict:
                ext_orig = ingame.build_sections
                ingame.build_sections = lambda *a, **k: ext_orig(*a, **{**k, "strict": True})
                try:
                    return datafile.build(svc, now_ms)
                finally:
                    ingame.build_sections = ext_orig
            return datafile.build(svc, now_ms)
        finally:
            ingame.discover = orig
    data = core_file(now_ms, houses)
    hs = {k: mk["id"] for k, mk in data["markets"].items()}
    data["ext"], _ = ingame.build_sections(svc, now_ms, hs, data, modules, strict=strict, ext_version=datafile.EXT_VERSION)
    return data


def write_file(dirpath, modules, **kw) -> Path:
    """build_data(...) written as a real GoldIntelData.lua (datafile.write) in dirpath."""
    p = Path(dirpath) / datafile.FILE
    datafile.write(p, build_data(modules, **kw))
    return p


def _lua_list(paths) -> str:
    return "{" + ",".join(repr(str(p)) for p in paths) + "}"


def render_tab(data_path, tab: str, extra=(), *, now: int | None = NOW_MS // 1000, faction: str = "Horde",
               ah_open: bool = False, script: str | None = None) -> dict:
    """Boot the addon in the mock client with data_path as GoldIntelData.lua, open `tab`, return its snapshot.
    script: Lua source of `return function(ns, snap) ... return {...} end`, run after the first render."""
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "snap.json"
        head = (f"ADDON_DIR = {str(ADDON)!r}; TEST_DIR = {str(TEST_DIR)!r}; DATA_PATH = {str(data_path)!r}\n"
                f"EXTRA = {_lua_list(extra)}; TAB = {tab!r}; OUT_PATH = {str(out)!r}\n"
                f"NOW = {int(now) if now else 'nil'}; FACTION = {faction!r}; AH_OPEN = {'true' if ah_open else 'false'}\n")
        if script:
            head += "SCRIPT = [==[" + script + "]==]\n"
        L = luarun.Lua()
        if L.emulates51:
            head += "LUA51_EMULATE = true\n"           # same 5.1 library as run.lua and CI's real 5.1 (GB-173)
        try:
            err = L.run(head.encode() + (TEST_DIR / "tabharness.lua").read_bytes(), "tabharness.lua")
        finally:
            L.close()
        if err:
            raise RuntimeError(err)
        return json.loads(out.read_text())

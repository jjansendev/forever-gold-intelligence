"""One version source (GI-083): the addon TOC; every other copy matches it."""
from __future__ import annotations

import importlib.util
import re
from pathlib import Path

from goldintel import version

ROOT = Path(__file__).resolve().parents[2]


def _tool():
    spec = importlib.util.spec_from_file_location("check_version", ROOT / "tools" / "check_version.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_every_copy_matches_the_toc():
    assert _tool().check() == []


def test_runtime_reads_the_toc(monkeypatch):
    toc = re.search(r"^## Version:\s*(\S+)", (ROOT / "addon/GoldIntel/GoldIntel.toc").read_text(), re.M).group(1)
    assert version.addon_version() == toc
    monkeypatch.delenv("GOLDINTEL_APP_VERSION", raising=False)
    assert version.app_version() == toc and version.server_header() == f"GoldIntel/{toc}"
    from goldintel.appupdate import REPO_ROOT, toc_version
    assert toc_version(REPO_ROOT) == toc
    monkeypatch.setenv("GOLDINTEL_APP_VERSION", "9.9.9")                 # a stamped Windows build
    assert version.app_version() == "9.9.9" and version.addon_version() == toc


def test_api_version_and_server_header_carry_it(tmp_path):
    from goldintel.api.server import App, make_handler
    from goldintel.sources.http import USER_AGENT
    app = App(str(tmp_path / "v.db"))
    v = app.dispatch("GET", "/api/version", {}, b"")
    assert v["addon_version"] == version.addon_version() and v["app_version"] == version.app_version()
    assert make_handler(app, None).server_version == version.server_header()
    assert USER_AGENT.startswith(f"ForeverGoldIntel/{version.app_version()} ")


def test_write_syncs_a_stale_copy(tmp_path, monkeypatch):
    mod = _tool()
    toc = tmp_path / "GoldIntel.toc"
    toc.write_text("## Interface: 16001\n## Version: 1.2.3\n")
    lua = tmp_path / "Core.lua"
    lua.write_text('local ADDON, ns = ...\nns.VERSION = "1.0.0"\n')
    monkeypatch.setattr(mod, "ROOT", tmp_path)
    monkeypatch.setattr(mod, "TOC", toc)
    monkeypatch.setattr(mod, "COPIES", ((lua, mod.COPIES[0][1]),))
    assert mod.check() == ["Core.lua: 1.0.0 (the TOC says 1.2.3)"]
    assert mod.check(write=True) == [] and 'ns.VERSION = "1.2.3"' in lua.read_text()

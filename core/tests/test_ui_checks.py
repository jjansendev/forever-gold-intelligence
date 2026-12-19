"""The dashboard's token contrast check (tools/ui_contrast.py, UI roadmap Stage 0) runs with the suite: it reads
web/app.css and addon/GoldIntel/Style.lua only (no browser, no server) and fails on a contrast failure that is not in
tools/ui_baseline.json, or when the addon's mirrored palette values drift from the dashboard tokens."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_ui_token_contrast_no_new_failures():
    r = subprocess.run([sys.executable, str(ROOT / "tools" / "ui_contrast.py")], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=60, cwd=ROOT)
    assert r.returncode == 0, r.stdout[-4000:] + r.stderr[-2000:]
    assert "contrast failures:" in r.stdout


def test_dashboard_stage_u_js():
    """tools/web_test/test_stage_u.js: the UI of the 0.21.0 fields (best-action limits, farming GPH figures and audit,
    post price when the cost is unknown, demand caveats, Blizzard houses plan-then-confirm) on the tiny DOM."""
    import shutil

    import pytest
    if shutil.which("node") is None:
        pytest.skip("node is not installed")
    r = subprocess.run(["node", str(ROOT / "tools" / "web_test" / "test_stage_u.js")], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=120, cwd=ROOT)
    assert r.returncode == 0, r.stdout[-4000:] + r.stderr[-2000:]
    assert "\nFAIL " not in "\n" + r.stdout and " passed" in r.stdout


def test_addon_palette_parity_covers_the_whole_palette():
    """UI roadmap Stage 9 (audit L10): every ui.C colour with a dashboard token is compared, and a drift in any of
    them (not only bad / dim) is a failure."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("ui_contrast", ROOT / "tools" / "ui_contrast.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    css = (ROOT / "web" / "app.css").read_text("utf-8")
    lua = (ROOT / "addon" / "GoldIntel" / "Style.lua").read_text("utf-8")
    assert {"bg", "panel", "raised", "text", "muted", "dim", "gold", "good", "bad", "warn", "info", "btnHover", "trim"} <= set(mod.MIRROR)
    _, fails, _ = mod.check(css, lua)
    assert not [k for k in fails if k.startswith("addon ")], fails
    drifted = lua.replace('btnHover = rgb("37291A")', 'btnHover = rgb("38291A")').replace('gold = rgb("FFD100")', 'gold = rgb("FFD101")')
    _, fails, _ = mod.check(css, drifted)
    assert {"addon btnHover != --raised-2", "addon gold != --gold"} <= set(fails), fails

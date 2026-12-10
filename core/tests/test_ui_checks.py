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

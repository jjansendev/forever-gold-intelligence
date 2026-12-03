"""Cart line identity in the dashboard (tools/web_test/test_cart_variants.js): variant rows are their own cart
lines (TAB-APPB-008, TAB-APPC-008), a bought line added again is a new line (TAB-PAR-006), and the Neutral ⇄
Faction + Cart limit and profit (TAB-APPB-006/007). Skipped without node."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_cart_variants_js_suite():
    r = subprocess.run(["node", str(ROOT / "tools" / "web_test" / "test_cart_variants.js")], capture_output=True,
                       text=True, encoding="utf-8", errors="replace", timeout=120, cwd=ROOT)
    assert r.returncode == 0, r.stdout[-4000:] + r.stderr[-2000:]
    assert "\nFAIL " not in "\n" + r.stdout and " passed" in r.stdout

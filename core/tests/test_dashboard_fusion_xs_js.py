"""Dashboard side of the external-sales contract of f9070a7 and the sales-rate fusion panel in shadow mode
(tools/web_test/test_fusion_xs.js): the status payload's keyed credits and credits_table, the flag_house kind, the
external_none_recorded / own_floor caveats in words, credits on advisor answers and My sales, and the Scorecard's
"Sales-rate fusion (shadow)" panel in each state with its settings toggle. web/app.js under plain node on the tiny
DOM stub. Skipped without node."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_fusion_xs_ui_js():
    r = subprocess.run(["node", str(ROOT / "tools" / "web_test" / "test_fusion_xs.js")], capture_output=True, text=True,
                       timeout=120, cwd=ROOT)
    assert r.returncode == 0, r.stdout[-4000:] + r.stderr[-2000:]
    assert "\nFAIL " not in "\n" + r.stdout and " passed" in r.stdout

"""The JS tests of the independent UI review fixes (tools/web_test/test_review_fix.js): the Desk board's column
priorities and phone stacking, stale money greyed in every unit, the quote header's stale sell quote, the order
ticket's default buy limit (the lower of the ask and break-even) and when Add to cart is the suggested action, wide
tables that fit at 1024, short money coloured by unit and the depth ladder's limit in the standard money format.
Rendered from synthetic payloads under plain node on the tiny DOM stub. Skipped without node."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_dashboard_review_fix_js():
    r = subprocess.run(["node", str(ROOT / "tools" / "web_test" / "test_review_fix.js")], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=120, cwd=ROOT)
    assert r.returncode == 0, r.stdout[-4000:] + r.stderr[-2000:]
    assert "\nFAIL " not in "\n" + r.stdout and " passed" in r.stdout

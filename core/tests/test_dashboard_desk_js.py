"""The trading-desk redesign's JS tests (tools/web_test/test_desk.js): navigation map and old addresses, the
desk strip's "no data" rule, chart gaps and ranges, the AH depth ladder and buy plan, the scanner's filters,
paging and column picker. web/app.js under plain node on the tiny DOM stub. Skipped without node."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_dashboard_desk_js():
    r = subprocess.run(["node", str(ROOT / "tools" / "web_test" / "test_desk.js")], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=120, cwd=ROOT)
    assert r.returncode == 0, r.stdout[-4000:] + r.stderr[-2000:]
    assert "\nFAIL " not in "\n" + r.stdout and " passed" in r.stdout

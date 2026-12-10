"""The Trading Desk as command centre (tools/web_test/test_command_desk.js, 0.24.0): Best actions first with one line
a row and arrow keys, Start session (the addon's Guided session rules; into the cart, never a buy), the board's
one-chip limit reasons, one confidence per row (conf_effective; stale never "High"), days spelled out, the side
column and no KPI row repeating the account strip. web/app.js under plain node on the tiny DOM stub. Skipped
without node."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_dashboard_command_desk_js():
    r = subprocess.run(["node", str(ROOT / "tools" / "web_test" / "test_command_desk.js")], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=120, cwd=ROOT)
    assert r.returncode == 0, r.stdout[-4000:] + r.stderr[-2000:]
    assert "\nFAIL " not in "\n" + r.stdout and " passed" in r.stdout

"""The JS tests of the UI review wave 3 fixes (tools/web_test/test_wave3.js): house confirm and dialog focus, one
realised-GPH rule, info popovers on a focus scroll, Best actions verdicts on the board, expired rows and the score
label, rendered from synthetic payloads under plain node on the tiny DOM stub. Skipped without node."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_dashboard_wave3_js():
    r = subprocess.run(["node", str(ROOT / "tools" / "web_test" / "test_wave3.js")], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=120, cwd=ROOT)
    assert r.returncode == 0, r.stdout[-4000:] + r.stderr[-2000:]
    assert "\nFAIL " not in "\n" + r.stdout and " passed" in r.stdout

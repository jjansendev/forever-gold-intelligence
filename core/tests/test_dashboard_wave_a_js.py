"""The 0.25.0 wave A wiring JS tests (tools/web_test/test_wave_a.js): one build id for board and Best actions, rconf on cart lines;: web/app.js under plain node on the
tiny DOM stub, no browser and no npm packages. Skipped without node."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_wave_a_wiring_js():
    r = subprocess.run(["node", str(ROOT / "tools" / "web_test" / "test_wave_a.js")], capture_output=True, text=True,
                       timeout=120, cwd=ROOT)
    assert r.returncode == 0, r.stdout[-4000:] + r.stderr[-2000:]
    assert "\nFAIL " not in "\n" + r.stdout and " passed" in r.stdout

"""The Events page's JS tests (tools/web_test/test_events.js): the raid playbook view, measured results, the
announced schedule, the resistance-playbook choice and the raid badge on Alerts/Crafting rows. web/app.js under
plain node on the tiny DOM stub. Skipped without node."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_events_page_js():
    r = subprocess.run(["node", str(ROOT / "tools" / "web_test" / "test_events.js")], capture_output=True, text=True,
                       timeout=120, cwd=ROOT)
    assert r.returncode == 0, r.stdout[-4000:] + r.stderr[-2000:]
    assert "\nFAIL " not in "\n" + r.stdout and " passed" in r.stdout

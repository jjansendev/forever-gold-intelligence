"""The dashboard's JS regression tests (tools/web_test/test_app.js): web/app.js runs under plain node on
a tiny DOM stub (tools/web_test/dom.js), no browser and no npm packages. Covers GB-037 (controls show
the error and go back to the server's state), GB-039 (ages on kept copies), GB-115 (polls stop), GB-121 (boot
message while /api/status is slow), GB-122/123/124/160 (strategy, costs editor, sync line, capital),
GB-116 (only the deals shown are marked seen), GB-117 (cart card) and the app-update header wheel (states,
fast/slow polling, the restart-unreachable-reload sequence, reduced motion). Skipped without node."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_dashboard_js_suite():
    r = subprocess.run(["node", str(ROOT / "tools" / "web_test" / "test_app.js")], capture_output=True, text=True,
                       timeout=120, cwd=ROOT)
    assert r.returncode == 0, r.stdout[-4000:] + r.stderr[-2000:]
    assert "\nFAIL " not in "\n" + r.stdout and " passed" in r.stdout

"""The external-demand marker and provider credit JS tests (tools/web_test/test_xs_credits.js): the "ext" mark on
every list's demand rate that is TSM's (or blended with / flagged against it), and the payload's credits once per page
or table as visible links, none without an external row. web/app.js under plain node on the tiny DOM stub, no browser
and no npm packages. Skipped without node."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_xs_credits_ui_js():
    r = subprocess.run(["node", str(ROOT / "tools" / "web_test" / "test_xs_credits.js")], capture_output=True, text=True,
                       timeout=120, cwd=ROOT)
    assert r.returncode == 0, r.stdout[-4000:] + r.stderr[-2000:]
    assert "\nFAIL " not in "\n" + r.stdout and " passed" in r.stdout

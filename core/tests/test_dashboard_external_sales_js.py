"""The external sales UI JS tests (tools/web_test/test_external_sales.js): the Settings card, the item page's External
sales card, demand chips and markers, the Data health panel and the Scorecard's bias check, with the credits rendered
as visible links on every surface. web/app.js under plain node on the tiny DOM stub, no browser and no npm packages.
Skipped without node."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_external_sales_ui_js():
    r = subprocess.run(["node", str(ROOT / "tools" / "web_test" / "test_external_sales.js")], capture_output=True, text=True,
                       timeout=120, cwd=ROOT)
    assert r.returncode == 0, r.stdout[-4000:] + r.stderr[-2000:]
    assert "\nFAIL " not in "\n" + r.stdout and " passed" in r.stdout

"""External sales review fixes, dashboard side (tools/web_test/test_xs_review.js): every demand rate marked and the
Market Scanner's bare-array rows credited from their kinds (xsCreditsForRows), advisor answers' credits as links, CSV
exports that keep a marked rate numeric with an External demand column and the credits as footer rows, and one
external_house chip on the item page. web/app.js under plain node on the tiny DOM stub. Skipped without node."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_xs_review_ui_js():
    r = subprocess.run(["node", str(ROOT / "tools" / "web_test" / "test_xs_review.js")], capture_output=True, text=True,
                       timeout=120, cwd=ROOT)
    assert r.returncode == 0, r.stdout[-4000:] + r.stderr[-2000:]
    assert "\nFAIL " not in "\n" + r.stdout and " passed" in r.stdout

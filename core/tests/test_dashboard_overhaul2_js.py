"""The JS tests of Overhaul slices 2 and 3 (tools/web_test/test_overhaul2.js): the item page as one instrument (quote
header, order ticket Buy / Post, Tab order), the side panel's compact quote, table column priority with the picker and
CSV, per-table sort memory, short money (sign kept, exact value in the tooltip, name and CSV), why chips and shared
flags, rendered from synthetic payloads under plain node on the tiny DOM stub. Skipped without node."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_dashboard_overhaul2_js():
    r = subprocess.run(["node", str(ROOT / "tools" / "web_test" / "test_overhaul2.js")], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=120, cwd=ROOT)
    assert r.returncode == 0, r.stdout[-4000:] + r.stderr[-2000:]
    assert "\nFAIL " not in "\n" + r.stdout and " passed" in r.stdout

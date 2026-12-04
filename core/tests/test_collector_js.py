"""The shared-sales collector (collector/: a Cloudflare Worker) under Node's test runner, with node:sqlite
standing in for Cloudflare D1. Skipped where Node 22+ isn't installed."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _node_has_sqlite() -> bool:
    if not shutil.which("node"):
        return False
    r = subprocess.run(["node", "-e", "require('node:sqlite')"], capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=30)
    return r.returncode == 0


@pytest.mark.skipif(not _node_has_sqlite(), reason="needs Node 22+ (node:sqlite)")
def test_collector_worker():
    r = subprocess.run(["node", "--test", str(ROOT / "collector" / "test" / "collector.test.mjs")], capture_output=True,
                       text=True, encoding="utf-8", errors="replace", timeout=120, cwd=ROOT / "collector")
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-2000:]

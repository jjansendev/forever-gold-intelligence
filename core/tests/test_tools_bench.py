"""tools/bench_api.py times cold pages (GB-186): the in-process memos are cleared before each page, and the
shopping-list page gets a real items= value instead of a 400."""
from __future__ import annotations

import importlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _bench():
    sys.path.insert(0, str(ROOT / "tools"))
    return importlib.import_module("bench_api")


def test_make_cold_forgets_what_the_previous_page_computed(tmp_path):
    bench = _bench()
    from make_sample_db import build
    from goldintel.flipping import scorecard
    from goldintel.market import analysis
    app = bench.App(build(str(tmp_path / "s.db")))
    m = app.services().default_market()
    app.dispatch("GET", "/api/flips", {"market": m}, b"")
    assert analysis._CACHE                                       # flips left analyses behind ...
    app._cache.clear()                                           # ... which the old bench_api kept
    assert analysis._CACHE
    bench.make_cold(app)
    assert not analysis._CACHE and not app._cache and not scorecard._MEMO and not scorecard._REPLAY


def test_every_page_is_requested_with_valid_parameters(tmp_path):
    bench = _bench()
    from make_sample_db import build
    app = bench.App(build(str(tmp_path / "s.db")))
    recipe = bench.first_recipe(app)
    page = next(p for p in bench.PAGES if p.startswith("/api/shopping-list"))
    path, _, extra = page.partition("&")
    k, _, v = extra.replace("{recipe}", recipe).partition("=")
    out = app.dispatch("GET", path, {"market": app.services().default_market(), k: v}, b"")
    assert isinstance(out, dict)                                 # not ApiError(400, "items=... is required")

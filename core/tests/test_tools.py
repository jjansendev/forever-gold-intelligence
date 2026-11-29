"""Developer tools in tools/:
- bench_api.py times cold pages (GB-186): the in-process memos are cleared before each page, and the
  shopping-list page gets a real items= value instead of a 400;
- make_perf_db.py ends with the app's own prune, so its raw tables are production-shaped (GB-201);
- lua_lint.py without arguments lints the addon, and never passes on 0 files (11_TEST_COVERAGE §7.9)."""
from __future__ import annotations

import importlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _tool(name):
    sys.path.insert(0, str(ROOT / "tools"))
    return importlib.import_module(name)


def _bench():
    return _tool("bench_api")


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


def _raw_blizzard(path, before_ms):
    import sqlite3
    c = sqlite3.connect(path)
    try:
        return c.execute("SELECT COUNT(*) FROM auction_observation WHERE source='blizzard_api' AND observed_at < ?",
                         (before_ms,)).fetchone()[0]
    finally:
        c.close()


def test_make_perf_db_prunes_raw_snapshots_like_production(tmp_path, monkeypatch, capsys):
    import time
    from goldintel import maintenance
    perf = _tool("make_perf_db")
    monkeypatch.delenv("GOLDINTEL_BLIZZARD_RETENTION_DAYS", raising=False)
    keep = maintenance.blizzard_retention_days()
    small = ["--days", str(keep + 2), "--items", "120", "--listings", "60"]
    pruned, raw = str(tmp_path / "p.db"), str(tmp_path / "r.db")
    perf.main([pruned, *small])
    perf.main([raw, *small, "--keep-raw"])
    out = capsys.readouterr().out
    cut = int(time.time() * 1000) - (keep + 1) * 86_400_000        # a day inside the pruned range
    assert "prune" in out and "removed" in out
    assert _raw_blizzard(pruned, cut) == 0                          # production keeps `keep` days raw ...
    assert _raw_blizzard(raw, cut) > 0                              # ... --keep-raw keeps every snapshot


def test_lua_lint_without_arguments_lints_the_addon(capsys):
    lint = _tool("lua_lint")
    assert lint.main([]) == 0
    n = int(capsys.readouterr().out.strip().splitlines()[-1].split()[0])
    assert n >= len(list((ROOT / "addon" / "GoldIntel").glob("*.lua"))) > 10


def test_lua_lint_fails_on_nothing_to_lint_and_on_problems(tmp_path, monkeypatch):
    lint = _tool("lua_lint")
    monkeypatch.setattr(lint, "DEFAULT_GLOBS", ())
    assert lint.main([]) == 1                                       # was: "0 file(s)", exit 0
    bad = tmp_path / "bad.lua"
    bad.write_text("local function f()\n  if x then\nend\n")
    assert lint.main([str(bad)]) == 1
    assert lint.main([str(tmp_path / "missing.lua")]) == 1

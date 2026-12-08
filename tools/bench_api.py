"""Time every dashboard GET request against a database, cold: before each page the response cache AND
every in-process memo (services' heavy-result memo, the analysis cache, the Neutral/Faction, scorecard,
replay and impact memos) are cleared, so a page never reuses what the page before it computed (GB-186).
--warm keeps them (the second visit's cost, what a dashboard user sees after warming).

Usage: python3 tools/bench_api.py perf.db [--market forever.us.pvp.horde] [--profile /api/overview] [--warm]
"""
from __future__ import annotations

import argparse
import cProfile
import os
import pstats
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "core"))
for k in ("GOLDINTEL_EVERLOOT", "GOLDINTEL_AHFYI_BACKFILL", "GOLDINTEL_GUIDES_FEED", "GOLDINTEL_HUB_WORKER", "GOLDINTEL_ALERTS"):
    os.environ[k] = "0"

from goldintel import services as _services  # noqa: E402
from goldintel.api.server import App  # noqa: E402
from goldintel.flipping import scorecard as _scorecard  # noqa: E402
from goldintel.market import analysis as _analysis  # noqa: E402
from goldintel.market import impact as _impact  # noqa: E402

PAGES = [
    "/api/status", "/api/markets", "/api/overview", "/api/briefing", "/api/items?q=", "/api/items/{item}",
    "/api/flips", "/api/cross-ah", "/api/cross-ah&capital=5000000", "/api/vendor-flips", "/api/crafting",
    "/api/leveling", "/api/shuffles", "/api/farming", "/api/world", "/api/deals", "/api/my-items",
    "/api/scorecard", "/api/shopping-list&items={recipe}:5", "/api/guides", "/api/ledger",
    "/api/characters", "/api/portfolio", "/api/watchlist", "/api/alerts", "/api/settings", "/api/meta",
    "/api/swing", "/api/events/1/plan", "/api/events/2/plan", "/api/events/3/plan", "/api/posting-rules",
    "/api/sales", "/api/hub", "/api/version", "/api/flips&short=1",
]


def make_cold(app: App) -> None:
    """Forget everything a previous request computed in this process (the database's page cache stays)."""
    app._cache.clear()
    _services.bump_settings_epoch()                    # services._MEMO (when enabled)
    _services._CROSS_MEMO.clear()
    _analysis.invalidate()
    _scorecard._MEMO.clear()
    _scorecard._REPLAY.clear()
    _impact._MEMO.clear()
    try:                                               # static reference cache (db/refcache.py)
        from goldintel.db import refcache as _refcache
        _refcache.invalidate()
    except (ImportError, AttributeError):
        pass


def first_recipe(app: App) -> str:
    """A recipe the shopping-list page can price (the page refuses an empty items=)."""
    r = app.services().repo.one("SELECT MIN(recipe_id) r FROM recipe")
    return str(r["r"]) if r and r["r"] is not None else "1"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("db")
    ap.add_argument("--market", default="forever.us.pvp.horde")
    ap.add_argument("--item", default="9100010")
    ap.add_argument("--profile")
    ap.add_argument("--only")
    ap.add_argument("--warm", action="store_true", help="keep the in-process memos between pages")
    ap.add_argument("--at-latest", action="store_true",
                    help="run as if now were 30 min after the database's newest observation (an old copy behaves as live)")
    a = ap.parse_args()
    if a.at_latest:
        import sqlite3
        c = sqlite3.connect(a.db)
        newest = c.execute("SELECT MAX(observed_at) FROM auction_observation").fetchone()[0] or 0
        c.close()
        offset = newest / 1000 + 1800 - time.time()
        real = time.time
        time.time = lambda: real() + offset            # type: ignore[assignment]
        print(f"clock moved {offset / 86400:+.1f} days", flush=True)
    t0 = time.perf_counter()
    app = App(a.db)
    print(f"{(time.perf_counter() - t0) * 1000:9.0f} ms  (open the database and build the app)", flush=True)
    recipe = first_recipe(app)
    rows = []
    for page in PAGES:
        if a.only and a.only not in page:
            continue
        path, _, extra = page.partition("&")
        path = path.replace("{item}", a.item)
        extra = extra.replace("{recipe}", recipe)
        path, _, q = path.partition("?")
        query = {"market": a.market}
        for part in (q + "&" + extra).split("&"):
            if "=" in part:
                k, v = part.split("=", 1)
                query[k] = v
        if a.warm:
            app._cache.clear()                         # still no response cache: the page is computed
        else:
            make_cold(app)
        prof = cProfile.Profile() if a.profile and a.profile == page else None
        t = time.perf_counter()
        try:
            if prof:
                prof.enable()
            app.dispatch("GET", path, query, b"")
            err = ""
        except Exception as e:  # noqa: BLE001
            err = f"  ERROR {e}"[:80]
        finally:
            if prof:
                prof.disable()
        ms = (time.perf_counter() - t) * 1000
        rows.append((ms, page, err))
        print(f"{ms:9.0f} ms  {page}{err}", flush=True)
        if prof:
            pstats.Stats(prof).sort_stats("cumulative").print_stats(25)
    print(f"\ntotal {sum(r[0] for r in rows) / 1000:.1f}s; slowest: " +
          ", ".join(f"{p} {ms:.0f}ms" for ms, p, _ in sorted(rows, reverse=True)[:6]))


if __name__ == "__main__":
    main()

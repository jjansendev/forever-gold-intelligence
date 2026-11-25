"""Time every dashboard GET request against a database, cold (no response cache).

Usage: python3 tools/bench_api.py perf.db [--market forever.us.pvp.horde] [--profile /api/overview]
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

from goldintel.api.server import App  # noqa: E402

PAGES = [
    "/api/status", "/api/markets", "/api/overview", "/api/briefing", "/api/items?q=", "/api/items/{item}",
    "/api/flips", "/api/cross-ah", "/api/cross-ah&capital=5000000", "/api/vendor-flips", "/api/crafting",
    "/api/leveling", "/api/shuffles", "/api/farming", "/api/world", "/api/deals", "/api/my-items",
    "/api/scorecard", "/api/best-days", "/api/shopping-list&items=", "/api/guides", "/api/ledger",
    "/api/characters", "/api/portfolio", "/api/watchlist", "/api/alerts", "/api/settings", "/api/meta",
    "/api/swing", "/api/events/1/plan", "/api/events/2/plan", "/api/events/3/plan", "/api/posting-rules",
    "/api/sales", "/api/hub", "/api/version", "/api/flips&short=1",
]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("db")
    ap.add_argument("--market", default="forever.us.pvp.horde")
    ap.add_argument("--item", default="9100010")
    ap.add_argument("--profile")
    ap.add_argument("--only")
    a = ap.parse_args()
    app = App(a.db)
    rows = []
    for page in PAGES:
        if a.only and a.only not in page:
            continue
        path, _, extra = page.partition("&")
        path = path.replace("{item}", a.item)
        path, _, q = path.partition("?")
        query = {"market": a.market}
        for part in (q + "&" + extra).split("&"):
            if "=" in part:
                k, v = part.split("=", 1)
                query[k] = v
        if "best-days" in path:
            query["item"] = a.item
        app._cache.clear()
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

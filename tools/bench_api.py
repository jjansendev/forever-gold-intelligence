"""Time every dashboard GET request against a database, cold and warm, the way the running app serves them.

The services memo is ON (as `serve()` switches it on: GF-15, the old --warm recomputed every page).
- cold: before each run the response cache AND every in-process memo (services' heavy-result memo, the analysis
  cache, the Neutral/Faction, scorecard, replay and impact memos, the reference cache) are cleared, so a
  page never reuses what the page before it computed (GB-186). What the first visit after a start or after new
  data costs when the warmer has not run.
- warm: only the response cache is cleared (the memos stay): what a second visit to a page costs once the memo
  holds what it needs.
Each is the median of --repeat runs (default 3). Peak resident size (ru_maxrss) is printed after every page.

Kept results (services/prebuilt.py, the stored board build) live in the database, not in the process, so "cold"
reads them when they are current, as the app does after a restart. --prebuild first runs the background pre-build
the cache warmer runs after a scan (workers/prebuild.run, timed and printed) so the cold column is "the first visit
after a scan"; --no-prebuilt never reads kept results (every cold page builds, as before perf pass 2).

Usage: python3 tools/bench_api.py perf.db [--market M] [--only SUBSTR ...] [--repeat 3] [--mode both|cold|warm]
                                  [--profile PAGE] [--at-latest] [--json out.json] [--no-memo]
                                  [--prebuild] [--no-prebuilt]
--warm is --mode warm (kept for old scripts). The default market is the app's own default (Services.default_market).
"""
from __future__ import annotations

import argparse
import cProfile
import json
import os
import pstats
import re
try:
    import resource                 # POSIX only: peak RSS is reported as unknown on Windows
except ImportError:
    resource = None  # type: ignore[assignment]
import statistics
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
from goldintel.services import prebuilt as _prebuilt  # noqa: E402

PAGES = [
    "/api/status", "/api/markets", "/api/overview", "/api/briefing", "/api/items?q=", "/api/items/{item}",
    "/api/flips", "/api/flips&strategy=balanced", "/api/cross-ah", "/api/cross-ah&min_roi=0.15",
    "/api/cross-ah&capital=5000000", "/api/vendor-flips", "/api/crafting",
    "/api/leveling", "/api/shuffles", "/api/farming", "/api/world", "/api/deals", "/api/my-items",
    "/api/scorecard", "/api/shopping-list&items={recipe}:5", "/api/guides", "/api/ledger",
    "/api/characters", "/api/portfolio", "/api/watchlist", "/api/alerts", "/api/settings", "/api/meta",
    "/api/swing", "/api/events/1/plan", "/api/events/2/plan", "/api/events/3/plan", "/api/posting-rules",
    "/api/sales", "/api/hub", "/api/version", "/api/flips&short=1",
    # GF-15: the pages the old list lacked
    "/api/opportunities", "/api/opportunities&fresh=1", "/api/opportunities/best", "/api/crafting/cooldowns",
    "/api/crafting/catalog", "/api/signals/demand-jumps", "/api/signals/gaps", "/api/signals/shortage",
    "/api/signals/flow", "/api/pipeline/health", "/api/disenchant", "/api/inventory-health",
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
    from goldintel.services import opportunities as _opp
    _opp._RECENT.clear()                               # a board build not stored (kept in the process)
    try:                                               # static reference cache (db/refcache.py)
        from goldintel.db import refcache as _refcache
        _refcache.invalidate()
    except (ImportError, AttributeError):
        pass


def first_recipe(app: App) -> str:
    """A recipe the shopping-list page can price (the page refuses an empty items=)."""
    r = app.services().repo.one("SELECT MIN(recipe_id) r FROM recipe")
    return str(r["r"]) if r and r["r"] is not None else "1"


def page_request(page: str, market: str, item: str, recipe: str) -> tuple[str, dict]:
    """(path, query) of one PAGES entry."""
    path, _, extra = page.partition("&")
    path = path.replace("{item}", item)
    extra = extra.replace("{recipe}", recipe)
    path, _, q = path.partition("?")
    query = {"market": market}
    for part in (q + "&" + extra).split("&"):
        if "=" in part:
            k, v = part.split("=", 1)
            query[k] = v
    return path, query


def rss_mb() -> float | None:
    """Peak resident size of this process so far, in MB (ru_maxrss: KB on Linux, bytes on macOS); None on Windows."""
    if resource is None:
        return None
    r = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return r / (1024 * 1024) if sys.platform == "darwin" else r / 1024


def _round(v: float | None) -> int | None:
    return None if v is None else round(v)


def _fmt_rss(v: float | None) -> str:
    return "unknown (no resource module)" if v is None else f"{v:.0f} MB"


_STMTS: list[int] = [0]
_SHAPES: dict[str, list] = {}           # statement shape -> [count, first page]; filled only with --sql-top
_SQL_TOP = [0]


def _count_statements() -> None:
    """Count every SQL statement the app's connections run (the repository's trace callback, which also sees cursor
    executes): the 'stmts' column. With --sql-top, statements are also grouped by shape (numbers and strings
    folded) to show which queries a page repeats."""
    from goldintel.db import repository as _repo

    orig = _repo._watch

    def watch(repo) -> None:
        orig(repo)
        inner = getattr(repo, "_trace_cb", None)

        def cb(sql: str) -> None:
            _STMTS[0] += 1
            if _SQL_TOP[0]:
                shape = re.sub(r"\s+", " ", re.sub(r"'[^']*'|\b\d+\b", "?", sql))[:220]
                e = _SHAPES.get(shape)
                if e is None:
                    _SHAPES[shape] = [1]
                else:
                    e[0] += 1
            if inner is not None:
                inner(sql)
        try:
            repo.conn.set_trace_callback(cb)
        except Exception:  # noqa: BLE001
            return
        repo._trace_cb = cb

    _repo._watch = watch


def _time(app: App, path: str, query: dict, prof: cProfile.Profile | None) -> tuple[float, str]:
    """Wall-clock ms of one request (and its error, if any). CPU time is added to _CPU_MS (a loaded machine's wall
    time is noisy: the CPU column is the steadier one)."""
    t = time.perf_counter()
    c = time.process_time()
    try:
        if prof:
            prof.enable()
        app.dispatch("GET", path, query, b"")
        err = ""
    except Exception as e:  # noqa: BLE001
        err = f"ERROR {e}"[:80]
    finally:
        if prof:
            prof.disable()
    _CPU_MS.append((time.process_time() - c) * 1000)
    return (time.perf_counter() - t) * 1000, err


_CPU_MS: list[float] = []

CONTENTION_MARKET = "bench.contention"     # rows written under a market no page reads, deleted at the end
CONTENTION_ROWS = 20_000                   # rows per write transaction (a Blizzard snapshot is 70k-170k rows)
CONTENTION_KEEP = 5                        # each transaction also deletes the rows of the one this many before it
CONTENTION_PAUSE_S = 0.5                   # between transactions


def contention_writer(db: str) -> None:
    """The second process of --contention: until SIGTERM, in one write transaction each (BEGIN IMMEDIATE ... COMMIT):
    INSERT CONTENTION_ROWS rows into auction_observation and DELETE the rows written CONTENTION_KEEP transactions
    before (as an import followed by retention pruning: the table stays the same size, the WAL keeps churning); then
    a PASSIVE checkpoint, as SQLite's auto-checkpoint runs, whose result shows how many WAL frames the readers kept
    it from copying back. The rows belong to a market no page reads, so no page's answer changes (foreign keys are
    off on this connection). On SIGTERM it deletes its rows, checkpoints and prints one JSON line."""
    import signal
    import sqlite3
    stop = [False]
    signal.signal(signal.SIGTERM, lambda *_: stop.__setitem__(0, True))
    c = sqlite3.connect(db, timeout=60, isolation_level=None)
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA synchronous=NORMAL")
    c.execute("PRAGMA busy_timeout=60000")
    c.execute("PRAGMA wal_autocheckpoint=0")          # checkpoints are run (and measured) below
    txn_ms: list[float] = []
    wait_ms: list[float] = []
    pinned: list[int] = []
    wal_max = 0
    n = 0
    t_start = time.time()
    while not stop[0]:
        rows = [(-1 - n, "blizzard_api", CONTENTION_MARKET, str(10_000 + i % 5000), 10_000 + i % 5000, None,
                 f"b{n}:{i}", 1 + i % 20, 100 + i, None, None, "LONG", 1, 1_700_000_000_000 + n * 60_000, 0.9)
                for i in range(CONTENTION_ROWS)]
        t0 = time.perf_counter()
        c.execute("BEGIN IMMEDIATE")
        t1 = time.perf_counter()
        c.executemany("""INSERT INTO auction_observation (batch_id, source, market_id, item_key, item_id, item_level,
                 auction_ref, quantity, unit_buyout, stack_buyout, bid, time_left, listing_count, observed_at, confidence)
                 VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", rows)
        if n >= CONTENTION_KEEP:
            c.execute("DELETE FROM auction_observation WHERE batch_id=?", (-1 - (n - CONTENTION_KEEP),))
        c.execute("COMMIT")
        t2 = time.perf_counter()
        wait_ms.append((t1 - t0) * 1000)
        txn_ms.append((t2 - t1) * 1000)
        _busy, log, done = c.execute("PRAGMA wal_checkpoint(PASSIVE)").fetchone()
        pinned.append(max(0, (log or 0) - (done or 0)))
        try:
            wal_max = max(wal_max, os.path.getsize(db + "-wal"))
        except OSError:
            pass
        n += 1
        time.sleep(CONTENTION_PAUSE_S)
    for b in range(max(0, n - CONTENTION_KEEP), n):
        c.execute("DELETE FROM auction_observation WHERE batch_id=?", (-1 - b,))
    c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    c.close()
    q = lambda v, p: round(sorted(v)[min(len(v) - 1, int(p * len(v)))], 1) if v else None   # noqa: E731
    print(json.dumps({"transactions": n, "rows_each": CONTENTION_ROWS, "seconds": round(time.time() - t_start, 1),
                      "txn_ms_p50": q(txn_ms, 0.5), "txn_ms_max": q(txn_ms, 1.0),
                      "lock_wait_ms_max": q(wait_ms, 1.0), "wal_mb_max": round(wal_max / 1e6, 1),
                      "frames_not_checkpointed_p50": q(pinned, 0.5), "frames_not_checkpointed_max": q(pinned, 1.0)}),
          flush=True)


def main(argv: list[str] | None = None) -> list[dict]:
    ap = argparse.ArgumentParser()
    ap.add_argument("db")
    ap.add_argument("--market", default=None, help="default: the app's default market")
    ap.add_argument("--item", default="9100010")
    ap.add_argument("--profile")
    ap.add_argument("--only", action="append", help="pages containing this text (repeatable)")
    ap.add_argument("--repeat", type=int, default=3)
    ap.add_argument("--mode", choices=("both", "cold", "warm"), default="both")
    ap.add_argument("--warm", action="store_true", help="same as --mode warm")
    ap.add_argument("--no-memo", action="store_true", help="services memo off (the old bench; not how the app runs)")
    ap.add_argument("--json", help="write the results here")
    ap.add_argument("--prebuild", action="store_true",
                    help="run the pre-build the warmer runs after a scan (workers/prebuild.run) before the pages")
    ap.add_argument("--no-prebuilt", action="store_true", help="never read kept results: every cold page builds")
    ap.add_argument("--sql-top", type=int, default=0,
                    help="after each page, print its N most repeated statement shapes (cold run)")
    ap.add_argument("--contention", action="store_true",
                    help="while measuring, a second process repeatedly INSERTs batches into auction_observation "
                         "inside write transactions (contention_writer); its transaction and checkpoint figures are printed")
    ap.add_argument("--writer-only", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--at-latest", action="store_true",
                    help="run as if now were 30 min after the database's newest observation (an old copy behaves as live)")
    a = ap.parse_args(argv)
    if a.writer_only:
        contention_writer(a.db)
        return []
    mode = "warm" if a.warm else a.mode
    _services.MEMO_ENABLED[0] = not a.no_memo
    if a.at_latest:
        import sqlite3
        c = sqlite3.connect(a.db)
        newest = c.execute("SELECT MAX(observed_at) FROM auction_observation").fetchone()[0] or 0
        c.close()
        offset = newest / 1000 + 1800 - time.time()
        real = time.time
        time.time = lambda: real() + offset            # type: ignore[assignment]
        print(f"clock moved {offset / 86400:+.1f} days", flush=True)
    _count_statements()
    _SQL_TOP[0] = a.sql_top
    writer = None
    if a.contention:
        import subprocess
        writer = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), a.db, "--writer-only"],
                                  stdout=subprocess.PIPE, text=True)
        time.sleep(2.0)                                  # let it start writing
    t0 = time.perf_counter()
    app = App(a.db)
    # measure the whole Desk build: the live route answers 'building' after its 25 s budget, which made a longer
    # build read as exactly 25.0 s here
    app.OVERVIEW_BUDGET_S = 3600.0
    if a.profile == "overview":                     # the build runs on its own thread: profile it there
        real_build = app._ov_build

        def profiled(ent, market_id):
            prof = cProfile.Profile()
            try:
                prof.runcall(real_build, ent, market_id)
            finally:
                print("--- Desk build thread ---", flush=True)
                pstats.Stats(prof).sort_stats("cumulative").print_stats(45)
                pstats.Stats(prof).sort_stats("tottime").print_stats(25)
        app._ov_build = profiled
    market = a.market or app.services().default_market() or "forever.us.pvp.horde"
    print(f"{(time.perf_counter() - t0) * 1000:9.0f} ms  (open the database and build the app); market {market}; "
          f"memo {'on' if _services.MEMO_ENABLED[0] else 'off'}; load {os.getloadavg()[0]:.2f}", flush=True)
    recipe = first_recipe(app)
    _prebuilt.ENABLED[0] = not a.no_prebuilt
    pre = None
    if a.prebuild:
        from goldintel.workers import prebuild as _prebuild
        make_cold(app)
        t1, c1 = time.perf_counter(), time.process_time()
        rep = _prebuild.run(app.services(), [market])
        pre = {"ms": round((time.perf_counter() - t1) * 1000), "cpu_ms": round((time.process_time() - c1) * 1000),
               "rss_mb": _round(rss_mb()), "report": rep}
        print(f"{pre['ms']:9d} ms  pre-build after a scan (cpu {pre['cpu_ms']} ms, rss {_fmt_rss(rss_mb())}): {rep}",
              flush=True)
    rows: list[dict] = []
    print(f"{'cold ms':>9} {'cold cpu':>9} {'warm ms':>9} {'stmts':>7} {'rss MB':>7}  page", flush=True)
    for page in PAGES:
        if a.only and not any(o in page for o in a.only):
            continue
        path, query = page_request(page, market, a.item, recipe)
        cold: list[float] = []
        warm: list[float] = []
        cold_cpu: list[float] = []
        stmts: list[int] = []
        err = ""
        for i in range(max(1, a.repeat) if mode in ("both", "cold") else 0):
            make_cold(app)
            prof = cProfile.Profile() if a.profile == page and i == 0 else None
            _SHAPES.clear()
            s0 = _STMTS[0]
            ms, err = _time(app, path, query, prof)
            stmts.append(_STMTS[0] - s0)
            cold.append(ms)
            cold_cpu.append(_CPU_MS[-1])
            if a.sql_top and i == 0:
                for shape, (n,) in sorted(_SHAPES.items(), key=lambda kv: -kv[1][0])[:a.sql_top]:
                    print(f"      {n:7d}  {shape}", flush=True)
            if prof:
                pstats.Stats(prof).sort_stats("cumulative").print_stats(30)
        if mode == "warm":
            make_cold(app)
            _time(app, path, query, None)              # fill the memos once
        for _ in range(max(1, a.repeat) if mode in ("both", "warm") else 0):
            app._cache.clear()                         # no response cache: the page is computed from the memos
            ms, err2 = _time(app, path, query, None)
            warm.append(ms)
            err = err or err2
        row = {"page": page, "cold_ms": round(statistics.median(cold)) if cold else None,
               "warm_ms": round(statistics.median(warm)) if warm else None,
               "cold_cpu_ms": round(statistics.median(cold_cpu)) if cold_cpu else None,
               "statements": round(statistics.median(stmts)) if stmts else None,
               "rss_mb": _round(rss_mb()), "error": err}
        rows.append(row)
        fmt = lambda v: f"{v:9.0f}" if v is not None else f"{'-':>9}"   # noqa: E731
        st = f"{row['statements']:7d}" if row["statements"] is not None else f"{'-':>7}"
        print(f"{fmt(row['cold_ms'])} {fmt(row['cold_cpu_ms'])} {fmt(row['warm_ms'])} {st} {row['rss_mb']:7d}  {page}  {err}",
              flush=True)
    key = "cold_ms" if mode != "warm" else "warm_ms"
    print(f"\ntotal {key} {sum(r[key] or 0 for r in rows) / 1000:.1f}s; peak RSS {_fmt_rss(rss_mb())}; slowest: " +
          ", ".join(f"{r['page']} {r[key]}ms" for r in sorted(rows, key=lambda r: -(r[key] or 0))[:6]))
    try:                                               # the longest single statement of a per-house bulk read
        from goldintel.market import prefetch as _pf
        longest = round(_pf.READ_MAX_MS[0], 1)
        print(f"longest single per-house bulk read: {longest} ms", flush=True)
    except (ImportError, AttributeError):
        longest = None
    contention = None
    if writer is not None:
        writer.terminate()
        try:
            out, _ = writer.communicate(timeout=300)     # it deletes its rows first
            contention = json.loads(out.strip().splitlines()[-1]) if out.strip() else None
        except Exception as e:  # noqa: BLE001
            writer.kill()
            contention = {"error": str(e)}
        print(f"contention writer: {contention}", flush=True)
    if a.json:
        Path(a.json).write_text(json.dumps({"db": a.db, "market": market, "repeat": a.repeat, "mode": mode,
                                            "peak_rss_mb": _round(rss_mb()), "prebuild": pre,
                                            "kept_served": dict(_prebuilt.SERVED), "contention": contention,
                                            "longest_bulk_read_ms": longest,
                                            "pages": rows}, indent=1))
    return rows


if __name__ == "__main__":
    main()

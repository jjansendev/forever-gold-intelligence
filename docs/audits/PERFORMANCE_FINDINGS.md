# Gold Intel: performance findings

Audited 2026-12-09. Every number below is **measured** (with the command) or marked **not measured**. Code measured:
commit `3870a5f` (0.19.0), exported with `git archive HEAD core tools` to a scratch folder so that other workstreams'
edits did not change it mid-run; where the shared working copy was measured it says so.

## 1. Setup

| | |
|---|---|
| Machine | 2 CPUs, 8 GB, Python 3.13.18, shared with five other agents (load average 0.7-1.8 during runs): treat every figure as ±30% |
| Synthetic database | copy of `/tmp/audit/perf.db`: 364 MB, 1.65M `auction_observation` rows, 902 batches, 109k `price_daily`, 75k `demand2_daily`, 2,508 items, 3 own recipes, 2,510 catalogue recipes, markets `forever.us.pvp.{horde,alliance,neutral}` |
| Real-data database | copy of `/tmp/econ/econ.db` (public data repo through the app's importer): 880 MB, 3.70M observations, 48 batches, 891k `price_daily`, 837k `demand2_daily`, 7,573 items, 2,510 catalogue recipes, market `forever.us.house-113`. No addon data (no characters, recipes, mail, inventory) |
| Clock | moved to 30 minutes after the newest observation (as `tools/bench_api.py --at-latest` does), so prices are current |
| Method | `App(db)` then `app.dispatch("GET", path, {"market": m}, b"")`, as `tools/bench_api.py` does. **Cold** = `bench_api.make_cold(app)` before each page (response cache, services memo, analysis cache, scorecard, impact and reference caches cleared; SQLite's page cache stays). The wrapper script only adds pages `bench_api.PAGES` lacks and prints `ru_maxrss` |

Not covered by these numbers: a personal database with years of inventory snapshots, mail and ledger rows (neither
sample has addon data), the real HTTP path (threads, the warm process), Windows, and the in-game client.

## 2. Measurements

### 2.1 Cold pages at `3870a5f` (ms; two runs on the real-data copy)

| Page | Real data, run 1 | Real data, run 2 | Synthetic |
|---|---|---|---|
| `/api/overview` | 4,849 | 5,782 | 2,606 |
| `/api/briefing` | 5,802 | 5,283 | 903 |
| `/api/flips` | 4,699 | 3,230 | 705 |
| `/api/crafting` | 3,206 | 2,242 | 355 |
| `/api/signals/flow` | 1,534 | 1,607 | 322 |
| `/api/items` (empty query) | 1,403 | 1,042 | 106 |
| `/api/disenchant` | 1,001 | 610 | 1 |
| `/api/swing` | 689 | 539 | 356 |
| `/api/cross-ah` | 2 (no Neutral data in this sample) | 1 | 1,959 |
| `/api/opportunities` | 26 (reads the kept snapshot) | 17 | 21 |
| `/api/inventory-health` | 10 | 10 | 143 |
| `/api/shuffles`, `/api/vendor-flips`, `/api/deals` | ≤ 15 | ≤ 10 | ≤ 19 |

Command: `python3 bench.py <db copy> <market>` (the wrapper described in §1), with `GOLDINTEL_NO_KEYCHAIN=1` and the
network workers switched off.

`tools/bench_api.py <synthetic copy> --at-latest` on the **working copy** (other agents' edits present): total
8.4 s and 11.1 s in two runs for its 36 pages; slowest Overview 1.8-2.3 s, Neutral ⇄ Faction 1.4-1.9 s.

`docs/ARCHITECTURE.md` §4b reports "All pages, cold, total 0.6 s" and Overview 0.16 s on its own 680 MB synthetic
database. **Not reproduced** on either database here.

### 2.2 Revisit

With `services.MEMO_ENABLED[0] = True` (as `serve()` sets it) and only the response cache cleared, a second
`/api/overview` on the real-data copy took **4 ms** (profiled: 6,778 function calls). The response cache and the
warmer normally answer before that. So the cost is the first build after a start or after new data.

`tools/bench_api.py --warm` does not show this: it never enables the memo, so its second-visit column recomputes
(finding GF-15).

### 2.3 Where the time goes (cProfile, real-data copy, cold, `3870a5f`)

`/api/flips` (6.1 s under the profiler, 5.4M calls):

| Function | Cumulative |
|---|---|
| `market/impact.py:73` `_calibrate` → `market/demand.py:411` `rates_market` | 3.4 s (46,844 `_posterior` and `_best_per_day` calls; 432 queries, 1.3 s in `sqlite3` execute and 0.8 s in fetch) |
| `flipping/scorecard.py:268` `replay` (via `scorecard.apply` → `demotions` → `evaluate`) | 0.7-1.1 s |
| 400 × `market/analysis.py:363` `_analyse_item` | 0.9 s |

`/api/overview` (7.6 s under the profiler): `services/flips.py:347` `flips` 6.2 s of it, then
`services/items.py:17` `search_items` 1.4 s. Overview also builds Crafting (`services/overview.py:167`).

`/api/crafting` (4.5 s under the profiler): `crafting/ranking.py:104` `_rank` 4.4 s: 2,300 × `crafting/profit.py:76`
`calculate` → 7,938 price lookups → 2,690 `_analyse_item` (3.0 s), `market/prefetch.py:136` `_load_rows` 0.9 s.

### 2.4 The flip scan being widened (working copy)

At `3870a5f` the scan is 400 items (GF-01). Another workstream is changing it to every item. On the real-data copy
the working copy measured: at 14:11 UTC `/api/overview` 46.9 s, `/api/briefing` 32.8 s, `/api/flips` 29.6 s,
`/api/opportunities` 28.4 s (a mid-edit state); at 14:20 UTC `/api/flips` 6.9 s, `/api/overview` 10.7 s,
`/api/crafting` 4.2 s. The final figure must be measured on the integrated tree.

### 2.5 Query plans

`db.plans.plan_check(conn)` on both copies: 34 hot queries, **0** with a full scan of a big table (measured). The
time in §2.3 is row volume and Python work, not a missing index.

### 2.6 Memory

Peak resident size (`resource.getrusage().ru_maxrss`): 37 MB after opening; on the real-data copy 398 MB after the
first Overview, 513 MB after all pages once, 600-650 MB after a second round. On the synthetic copy 243-280 MB. This
includes the 256 MB memory-mapped read window and the SQLite page cache (`docs/ARCHITECTURE.md` §4b: 64 MB cache,
256 MB mmap). **Not measured**: the warm process (`api/warmproc.py`), which holds its own memos; the real server
with request threads; Windows.

Bounded by bytes (`memsize.approx_size`): response cache 96 MB (`api/server.py:549`), services memo 64 MB
(`services/__init__.py`). Bounded by entry count only: analysis cache 20,000 entries (`market/analysis.py:194`),
impact memo 64 keys, cross-AH and scorecard memos.

### 2.7 Addon (mock only)

`python3 tools/luarun.py` prints: "full scan 60000 rows: 1037 ms CPU (17.3 us/row), 123 frames"; "login 0.5 ms;
pages (ms): Home 0.2, Deals 0.2, Cart 1.5, Sell 2.1, Snipe 1.7, Scan 2.1"; "Mine refresh median 6.51 ms (100
auctions, 3 x 4,000 mail records)". Lua 5.4 on this machine, not the client's 5.1. In-client frame cost: **not
measured** (checklist C-100).

## 3. Targeted changes

Each: what to change, how to measure before and after, and the guard test. None was implemented (read-only audit).

### P-1 Demand rates for the impact model: only what is needed
- **Evidence:** `market/impact.py:76-78` calls `dm.rates_market(repo, market_id, now, days=7, min_rate=0.95)` for the
  whole house, then keeps the top `SAMPLE` items. On the real-data copy that is 2.9-3.4 s and 46,844 posterior
  computations to calibrate one constant `k`.
- **Change:** rank candidates by a cheap SQL aggregate first (sum of `sales_est` over 7 days per item from
  `demand2_daily`, `ORDER BY … LIMIT SAMPLE × 3`), then compute posteriors for those keys only; or store a per-house
  7-day rate summary when pairing runs at import (`market/pairing.py`).
- **Measure:** `python3 tools/bench_api.py <real-size copy> --market <m> --at-latest --only /api/flips --profile /api/flips`
  before and after; cumulative time of `impact._calibrate`.
- **Must not change:** `k` and `items` from `impact.calibrate` on the perf database (compare the dict before/after).
- **Guard:** in `core/tests/test_db_perf.py`, count statements and `_posterior` calls for `impact.calibrate` on a
  2,500-item `make_perf_db.py` database; in `test_engine_logic.py`, equality of the calibrated `k`.

### P-2 Keep the impact model across the hour boundary
- **Evidence:** `market/impact.py:65` memo key `(data_token, market_id, now // 3_600_000)`: the model is rebuilt every
  clock hour even when no data arrived, and the response cache's fingerprint can then pay P-1 again.
- **Change:** key on the data token and market only; refresh when the token changes (keep a 24 h ceiling).
- **Measure:** two `/api/flips` builds one simulated hour apart with no new batch; second should not call `_calibrate`.
- **Guard:** `core/tests/test_memo_shared.py`: `_calibrate` called once across an hour boundary without new data.

### P-3 Crafting in the page warmer
- **Evidence:** `workers/warmer.py:108-116` `seed` lists Opportunities, Overview, Flips, Briefing, Neutral ⇄ Faction
  and the shortage watch. Crafting is absent; cold it is 2.2-3.2 s on the real-data copy with the 2,510-recipe
  catalogue (tab audit APPC-016: "documented only"). Overview builds Crafting internally (`services/overview.py:167`),
  so with the services memo on, a warmed Overview already paid for it in the same process; the separate warm process
  (`api/warmproc.py`) does not share that memo with the server.
- **Change:** add `("/api/crafting", {"market": m})` with the dashboard's default query to `seed`; confirm the
  query string matches what `web/app.js` sends, or the cache key differs.
- **Measure:** start `serve`, wait for the warmer, then time the first `GET /api/crafting` from the dashboard
  (`/api/perf` records slow requests: `App.note_timing`).
- **Guard:** extend `core/tests/test_performance_paths.py::test_warmer_seeds_default_pages_on_a_fresh_start`.

### P-4 Scorecard replay off the flips path
- **Evidence:** `flipping/scorecard.py:268` `replay` costs 0.7-1.1 s inside every cold `flips()` (through
  `scorecard.apply`, which demotes rules that lost on replay).
- **Change:** compute demotions in a post-commit job after rollups (`writer.py` post-commit queue) and store them;
  `flips()` reads the stored result. Until the first job has run, apply no demotion and say so in the response.
- **Measure:** cumulative time of `scorecard.apply` in the P-1 profile.
- **Must not change:** which rows are demoted on the sample database.
- **Guard:** `core/tests/test_strategy_v2.py` (demotion equality) and a statement-count guard in `test_db_perf.py`.

### P-5 A benchmark that can be trusted
- **Evidence:** GF-15: `tools/bench_api.py` lacks `/api/opportunities`, `/api/disenchant`, `/api/signals/*`,
  `/api/inventory-health`; `--warm` runs with the memo off; defaults fit only the synthetic database.
- **Change:** page list from `CacheWarmer.seed` plus the navigation; `MEMO_ENABLED[0] = True` in `--warm`; default
  market from `Services.default_market()`; print database size, row counts, commit and load average; `--json`.
- **Guard:** a test that `bench_api.PAGES` includes every path in `CacheWarmer.seed`; thresholds in the CI
  `parity` job, which already builds a 7-day database with `tools/make_perf_db.py`.

### P-6 Memory: report it, then bound it
- **Evidence:** §2.6. No endpoint reports resident size or the count-bounded caches' sizes.
- **Change:** `/api/perf` adds RSS and `approx_size` of each cache; bound `market/analysis._CACHE` by estimated
  bytes as the response cache is.
- **Measure:** RSS after the §2.1 run, before and after; and the same inside `api/warmproc.py`.
- **Guard:** `core/tests/test_perf_pass.py`: the analysis cache stays under its byte limit after 30,000 inserts.

### P-7 SQLite writer contention
- **Evidence (read, not measured):** one writer queue with priorities (`writer.py`: USER, JOB, BACKGROUND), rollups
  commit in 0.25 s slices, user saves retry for 3 minutes (doc: ARCHITECTURE §4b). `test_writer_perf.py`,
  `test_performance_paths.py::test_rollups_let_other_writers_in`, `test_gb166_locked_reads.py` exist; I did not run them.
- **Not measured:** save latency during an import of a 70,000-listing scan on a large personal database; writers in
  other processes (the CLI, a second tool) are outside the queue.
- **Change:** none proposed without a measurement. Measure first: p50/p99 of `POST /api/cart` while
  `import-sv` of a large file runs, on a personal-size database.
- **Guard:** the measurement as a `perf`-marked test in `core/tests/test_writer_perf.py`.

### P-8 Retention on a personal database
- **Evidence (read, not measured):** raw listings 10 days, Blizzard snapshots 4 days, provisional houses 6 h
  (`maintenance.py:39,95-110`); inventory snapshots newest 10 plus one a day for 30 days (`maintenance.py:52-53`);
  deletes in 20,000-row slices; incremental vacuum; own scans archived before deletion (`db/archive.py`).
- **Not measured:** prune time and database growth over months with real addon data; neither sample has any.
- **Change:** none proposed. Measure on a copy of a real personal database (never committed): `db_stats`, the
  `GET /api/db/health` report, and a forced `maintenance.prune(repo, force=True)` timing.
- **Guard:** `core/tests/test_retention_integrity.py`, `test_history_retention.py` (exist).

## 4. Order

P-5 first (so every later change is measured the same way), then P-1 and P-2 (largest share of Overview, Briefing
and Flips), P-3 (Crafting first paint), P-4, P-6. P-7 and P-8 are measurements to take on a real personal database.
The widened flip scan (GF-01) should not ship without P-1 or an agreed budget.

## 5. Performance pass, 2026-12-09 (agent P)

Measured with the fixed `tools/bench_api.py` (P-5 done: services memo ON as `serve()` has it; cold = every memo and
the response cache cleared before each run, warm = response cache cleared only; median of 3; `cold cpu` = process
CPU time, steadier than wall time on this shared 2-CPU machine; ru_maxrss; `--json`; the default market from
`Services.default_market()`; new pages: `/api/opportunities` (stored and `fresh=1`), `/api/opportunities/best`,
`/api/crafting/cooldowns`, `/api/crafting/catalog`, `/api/signals/{demand-jumps,gaps,shortage,flow}`,
`/api/pipeline/health`, `/api/disenchant`, `/api/inventory-health`). Real-data copy of `/tmp/econ/econ.db`
(`market.provisional=0`), house-113, `--at-latest --repeat 3`. **Before** = the integrated working tree with this
pass's files at HEAD (it lacks the slow-decline check now wired into Flipping, ~0.12 s); **after** = this pass.
Command: `python3 tools/bench_api.py <copy> --at-latest --repeat 3 --json out.json`, load average ~1.9.

| Page | cold before (ms) | cold after | cold CPU before | after | warm before | after |
|---|---|---|---|---|---|---|
| `/api/overview` | 10,403 | 8,643 | 9,660 | 8,530 | 1 | 1 |
| `/api/briefing` | 10,384 | 8,791 | 9,798 | 8,660 | 2 | 2 |
| `/api/flips` (balanced) | 8,669 | 7,489 | 7,990 | 7,244 | 3 | 3 |
| `/api/flips&short=1` | 9,181 | 7,197 | 8,452 | 7,110 | 3 | 3 |
| `/api/opportunities&fresh=1` | 11,208 | 9,123 | 9,981 | 8,858 | 1,495 | 9 |
| `/api/opportunities/best` | 10,262 | 9,107 | 9,869 | 8,971 | 1,451 | 15 |
| `/api/crafting` | 2,353 | 2,474 | 2,283 | 2,383 | 18 | 19 |
| `/api/signals/flow` | 1,847 | 1,820 | 1,806 | 1,777 | 1,474 | 1 |
| `/api/swing` | 645 | 692 | 626 | 678 | 615 | 0 |
| `/api/disenchant` | 827 | 811 | 827 | 804 | 660 | 0 |
| `/api/signals/shortage` | 3,081 | 3,199 | 3,059 | 3,156 | 1 | 1 |
| Peak RSS (all pages, 3 rounds) | 637 MB | 630 MB | | | | |

Functions (single runs, same copy): `demand.rates_market(days=7, min_rate=0.95)` 3.26 s -> 1.46 s; `impact.calibrate`
2.52 s -> 1.73 s cold, and now once per data version instead of once per clock hour; whole-house
`demand.estimate_market` 11.7 s (11.0 s CPU), **unchanged** (gamma quantiles and the per-item estimate dicts
dominate; every tuple-based variant tried gave no measurable gain, so none was kept).

Outputs are identical: the JSON of 17 pages x 2 houses (flips, overview, briefing, opportunities fresh and best,
crafting, signals flow/dips/shortage/gaps/demand-jumps, swing, disenchant, cross-ah, items) hashed the same before and
after (sha256 of the sorted JSON, frozen clock).

Changes: P-1 `rates_market` reads one plain-tuple scan of the 9 columns it needs (same arithmetic, same order; the
row-dict code is kept as `_rates_market_rows` for calibrated shared days and as the test reference). P-2 the impact
memo key is (data token, house, day, book snapshot) instead of the clock hour. Shared-sales floor read once per
prefetch scope instead of once per item (5,942 statements per Flipping build). Prefetch keeps listing rows as tuples
(one dict per answer instead of three). Flipping reads its key list in one statement instead of two. `swing`,
`disenchant_finder`, `signals_flow`, `signals_dips` are memoised like the other heavy builders (Opportunities warm
1.5 s -> 15 ms). The signal pages' trust fields are read inside a prefetch scope (`/api/signals/flow` on a 120-item
synthetic house: 906 -> 23 statements). P-3 the warmer pre-builds `/api/opportunities/best?market=M&n=5` (the
dashboard's own request) after each new snapshot, so the panel is a response-cache hit. Guard:
`core/tests/test_perf_budget.py` (statement budgets per page and per-item growth on `make_perf_db.py` databases,
plus same-answer tests for every changed path).

Targets not met, and why: cold Flipping <= 4 s (now ~7.5 s) and Overview <= 3 s (~8.6 s): the whole-market scan
analyses 5,947 items; ~60% of the remaining time is `market/analysis.py` / `market/history.py` per-item work
(snapshot statistics, demand estimate, 60-day summary) outside this pass's files, and Overview includes a cold
Flipping by construction. Best actions cold ~9 s (target 5 s), for the same reason; after the warmer it is a cached
response. `estimate_market` whole house stays ~11-12 s (target 10 s). RSS did not grow (637 -> 630 MB).
Next: per-item `_scan_churn` raw-row reads and `house_type` per row in `services/crossah.py _cross_evaluate`
(72 + 144 statements on the 120-item synthetic house), and a bulk path for `history.snapshot_at` / `summary`.

## 6. Perf pass 2, 2026-12-11: pre-build after new data, one build per refresh

**What the first request computed (profile).** `python3 tools/bench_api.py <copy> --at-latest --mode cold --only
/api/overview --profile /api/overview` on a copy of `/tmp/econ/econ.db` (`market.provisional=0`, house-113, 5,947 item
keys): Overview 14.9 s under the profiler, of which `services/flips.py flips` 13.6 s (cumulative), and inside it
`market/analysis.py _analyse_item` 9.1 s for 5,947 items (`history.live_price` 3.6 s, `snapshot_at` 3.3 s,
`demand.estimate` 2.8 s), `impact.calibrate` 1.9 s; then `search_items(limit=200)` 1.1-1.4 s (the movers). Crafting
and Neutral ⇄ Faction are ~0 here (no recipes known, no Neutral data) but 2-3 s on a personal database (§2.1). Every
cold Overview, Flipping, briefing and Best actions paid the whole-house Flipping build; Best actions also rebuilt the
board (1.4 s after Flipping) separately from the stored board.

**Why it was paid on a visit.** The results lived only in process memory (services memo, 15 min; response cache,
30 min), so a restart, the memo's quarter hour or the first visit after new data built them in the foreground. The
stored Opportunities board was the only result kept in the database.

**Change (no algorithm changed, no number changed).**
* `workers/prebuild.py`: after new data has settled, the cache warmer (`workers/warmer.py`, its own low-priority
  process when the app runs a warm process) builds per house, once: the Opportunities board build and the kept
  results of `flips(m, "balanced")` (+ the saved strategy), `search_items(m, limit=200|300)`, `crafting(m)`,
  `cross_ah(m)`. One run at a time; writes are short background write turns; never on the import's thread.
* `services/prebuilt.py`: the kept results, in `opportunity_snapshot` rows keyed `prebuilt|<call>` (no migration;
  one row per call, replaced on each build). The services memo reads one on a miss only while it is current: same
  `data_key`, same input stamp (your settings minus status keys, plus count / newest row of the tables your own data
  lives in), under 1 h, no live-window or 12 h limit crossed; and only results that read back from JSON unchanged are
  kept. Ages are moved on by the time since the build (`api/ages.shift_ages`), as the response cache does.
* `services/opportunities.current_build`: one build per house and refresh; the board, Best actions and the layered
  board come from it and carry the same `build_id` (docs/OPPORTUNITY_LAYER.md, "One build per refresh").

**Measured** (`python3 tools/bench_api.py /tmp/perf2/econ.db --at-latest --mode both --repeat 3 [--json]`, medians
of 3, load average 0.7-1.0, Python 3.13, 2 CPUs). *Before* = commit 298ca04 (exported with `git archive`); *after,
no pre-build* = this pass with `--no-prebuilt` (what a visit costs when nothing is kept yet); *after a scan* = this
pass with `--prebuild` (the warmer's pre-build ran first: 11.7 s, 11.5 s CPU, once per new data). Cold = every
in-process memo and the response cache cleared before each run (as after a restart).

| Page | cold before (ms) | after, no pre-build | after a scan | warm before / after |
|---|---|---|---|---|
| `/api/overview` | 9,123 | 8,964 | **29** | 1 / 1 |
| `/api/flips` | 7,645 | 7,644 | **32** | 5 / 4 |
| `/api/flips&strategy=balanced` | 8,092 | 7,931 | **23** | 5 / 3 |
| `/api/briefing` | 9,038 | 9,425 | **33** | 2 / 1 |
| `/api/opportunities/best` | 10,489 | 11 (reads the board's stored build) | **7** | 15 / 7 |
| `/api/opportunities&fresh=1` | 9,451 | 9,265 | 1,518 (board from kept results) | 12 / 12 |
| `/api/opportunities` | 4 | 4 | 4 | 3 / 3 |
| `/api/flips&short=1` (not kept) | 7,415 | 7,593 | 7,444 | 3 / 3 |
| `/api/crafting` (page's own arguments, not kept) | 3,093 | 2,305 | 2,606 | 25 / 17 |
| all 50 pages, cold total | 81.4 s | 68.2 s | 26.4 s | |
| Peak RSS (ru_maxrss, all pages x 3) | 639 MB | 637 MB | 635 MB (516 MB after the pre-build) | |

Over HTTP after a restart (`serve` on the copy, warmer off, kept results from the warmer's run before the restart):
first `GET /api/overview` 20 ms, `/api/flips?strategy=balanced` 8 ms, `/api/opportunities` 6 ms,
`/api/opportunities/best?n=5` 9 ms, `/api/briefing` 9 ms; control `/api/flips&short=1` 7.3 s. With the warmer on, its
pre-build ran in the child process in 10.8 s and then the 7 seeded pages in 2.9 s.

Targets: cold Overview and Flipping under 1.5 s after a scan: **met** (29 ms, 23-32 ms). Before the pre-build has
run (the first ~minute after new data settles: SETTLE_S 60 s + the build), or for calls not kept (other strategies,
`short=1`, the Crafting page's own arguments, item search), a cold page still builds as before (7-9 s on this
house): making that build itself fast needs the per-item analysis (`market/analysis.py`, `market/history.py`:
bulk `snapshot_at` / `live_price` / demand estimate) to work on the whole house at once, which was outside this
pass's files.

**Memory.** Kept results are in the database, not the process; the pre-build runs in a child process when the app has
one. In the process: the last unstored board build per house (`opportunities._RECENT`, at most 8) and one lock per
house. Peak RSS unchanged (above).

**Guards.** `core/tests/test_prebuild.py`: kept result == a build at the same moment (Flipping, movers, Crafting,
Neutral ⇄ Faction, Overview, briefing); ages moved on when served later; not served after new data, a settings
change, an hour, or a live window crossed (served after a status-key change); one store row per kept call; board,
Best actions and the layered board share `build_id` whichever is asked first, after new data and after `fresh=1`;
Best actions and the layered board on the kept build equal a fresh layered build; the plain board unchanged; the
warmer pre-builds after new data and not again.

## 7. Perf pass 3, 2026-12-12: whole-house reads per house

**The production report.** On a personal database of 8.4 GB whose WAL reached 3 GB while Blizzard snapshots were
imported every few minutes, each per-item query took 2-9 s instead of milliseconds, so a Trading Desk build that runs
thousands of them took tens of minutes to hours. **Not reproduced here**: the copy fits in this machine's page cache,
so the same queries stay sub-millisecond (§7.4). What was measured is how many statements a build issues and how long
a reader holds a snapshot; the change cuts the first by 7-28x per page.

### 7.1 Where the repeated queries came from (measured with `tools/bench_api.py --sql-top`, house-113, before)

| Query (as logged) | Source | Per cold build |
|---|---|---|
| `SELECT MAX(observed_at) FROM auction_observation WHERE market_id=? AND item_key=? AND observed_at<=?` | `market/history.median_observed_at` (the newest raw observation behind a median's last day: `until` is the end of that day, which the scope's "latest <= now" did not answer) | 5,637 (Overview), 5,720 (fresh board), 1,595 (Crafting) |
| `SELECT day, market_value FROM price_daily WHERE market_id=? AND item_key=? ... market_value>0` | `market/watch.item_slow_decline` in the Flipping loop | 1,072 |
| `SELECT batch_id, quantity, unit_buyout, listing_count FROM auction_observation WHERE market_id=? AND item_key=? AND observed_at BETWEEN ? AND ?` (the one in the user's log) | `market/analysis._scan_churn`, per item whose sales estimate is missing, on a house with 2+ complete non-Blizzard full scans (your addon scans, the Neutral house) | 0 on this copy (no such scans); one per item on the user's database |
| `SELECT item_key, MAX(u) u FROM (... price_daily ... UNION ALL ... external_daily ...)` | `services/flips.flips` (`busiest`: the keys to scan) | 1 per Flipping build, 0.48 s read on 127k keys |
| `SELECT a.item_key, a.market_value v0, b.market_value vh FROM price_daily a JOIN price_daily b ...` | `flipping/scorecard._day_pairs` via `recorded()` (plus one `price_daily` query per recorded buy signal) | one per signal day (0 here: no recorded signals) |
| `SELECT o.observed_at, o.auction_ref, ... b.scope FROM auction_observation o JOIN ingest_batch b ...` | `services/items.cleared`, per candidate in `vendor_flips` | one per candidate (0 here: no vendor prices) |
| `SELECT p.item_key ... WHERE p.day=(SELECT MAX(day) ... correlated)` | `services/items.search_items` (the movers) | 1, 0.66 s |

The wall time of a cold build on this copy is **Python work, not SQL** (profile of a cold Flipping build after the
change: item analyses 3.7 s, of which live price and snapshot statistics 1.5 s, demand estimate 1.2 s, 60-day summary
0.5 s; impact calibration 1.0 s; scorecard replay 0.7 s; SQL about 1.2 s in all).

### 7.2 Change (no number changed)

* `market/prefetch.py` (the per-house scope every whole-house loop already opened): per key it now reads every
  distinct observation time since the start of yesterday (one `GROUP BY item_key, observed_at` per 500 keys on the
  covering index `ix_obs_item_time`) and answers from it the newest observation at or before any moment since then
  (`latest_snapshot_time` for any `until`, `latest_between` for `median_observed_at`, also for an older median day
  when the newest observation decides) and the 24 h snapshot count of an item seen today; the old per-key probes run
  only for keys with nothing in that window. `rows_at` hands the newest snapshot's rows to `history._snapshots`,
  `analysis._book_listings` and `current_listings` as stored tuples (no dict per row). `daily_priced` serves
  `watch.item_slow_decline` / `item_break` from the 60 days already read. `churn_removed` computes
  `_scan_churn` for every key of the scope from one read per full scan through `ux_obs_batch_ref`, keeping two
  scans' (quantity, price) counts in memory at a time. Every bulk statement is fetched whole and timed
  (`prefetch.READ_MAX_MS`).
* Scopes added where a whole-house loop ran without one: `services/farming.farming` (looted items),
  `services/flips.vendor_flips` (now two passes: analyses in a scope, then `cleared_many`, 16 items per statement),
  `flipping/engine.check_alerts` (one scope per house of the active alerts).
* `services/flips.busiest_keys`: the UNION statement's answer from `price_daily` 6 days per statement plus one
  `external_daily` statement, merged in Python (same order: MAX ignores NULL, NULL last, ties by key).
* `services/items.search_items`: each item's newest daily row from one grouped pass on the primary-key index
  (0.66 s -> 0.21 s), the same rows and total order.
* `market/demand.rates_market`: the house scan read 50,000 rows per statement along the primary key, each page
  ending at a whole item and fetched whole, so no read stays open while the rates are computed.
* `flipping/scorecard.recorded`: the signals' later values in one statement per 500 items and the house's values on
  the signal days 8 days per statement; `_baseline`'s mean is an `fsum`, so the row order does not matter.
* The context is built per call (a scope lives for one loop and reads the data as it is then); nothing new is
  memoised across calls, so a build after new data never sees old rows.

### 7.3 Measured (cold, no kept results: `python3 tools/bench_api.py <copy> --at-latest --mode cold --no-prebuilt --repeat 3`)

Copy of `/tmp/econ/econ.db` (`market.provisional=0`), Python 3.13, 2 CPUs, load 0.3-1.3. *Before* = HEAD `7bc332f`
exported with `git archive` and run with the same `bench_api.py`. ms (median of 3) / SQL statements of one cold build.

| Page (house-113, 5,947 keys) | before | after | before, contention | after, contention |
|---|---|---|---|---|
| `/api/overview` | 8,839 / 6,997 | 7,848 / 317 | 8,744 / 7,018 | 8,006 / 338 |
| `/api/flips&strategy=balanced` | 7,629 / 6,931 | 7,187 / 251 | 7,568 / 6,952 | 7,478 / 271 |
| `/api/crafting` | 2,475 / 1,737 | 2,196 / 142 | 2,328 / 1,742 | 2,248 / 148 |
| `/api/crafting/catalog` | 2,676 / 1,912 | 2,433 / 170 | 2,659 / 1,921 | 2,449 / 178 |
| `/api/items?q=` (search) | 1,073 / 117 | 419 / 16 | 1,025 / 117 | 416 / 16 |
| `/api/opportunities&fresh=1` (board build) | 9,135 / 7,277 | 8,686 / 597 | 8,918 / 7,307 | 8,795 / 627 |
| `/api/cross-ah` (no Neutral data here) | 0 / 8 | 0 / 8 | 0 / 8 | 0 / 8 |
| `/api/farming`, `/api/vendor-flips`, `/api/alerts` (no addon data) | 0 / 17, 8, 1 | 0 / 18, 8, 1 | | |

House-116 (5.5k keys, repeat 1): Overview 3,682 ms / 4,402 -> 3,622 / 546; Flipping 3,279 / 4,335 -> 3,142 / 481;
search 254 / 120 -> 165 / 19. All 50 pages once (house-113): 64.5 s -> 61.9 s; the signal pages also read less
(gaps 932 -> 43 statements, shortage 610 -> 37, flow 326 -> 27, demand jumps 230 -> 30). Not changed: `/api/events/3/plan`
(5,818 statements) and `/api/disenchant` (777), outside this pass.

**Contention setup** (`--contention`): a second process repeats, until stopped, BEGIN IMMEDIATE; INSERT 20,000 rows
into `auction_observation`; DELETE the rows it wrote five transactions earlier; COMMIT; PASSIVE checkpoint; 0.5 s
pause (the rows belong to a market no page reads, so no answer changes; it deletes them at the end). Before: 152
transactions in 98 s, 116 ms each (p50), WAL up to 94 MB, frames left behind by a checkpoint p50 0 / max 4,522;
after: 143 in 92 s, 116 ms, WAL up to 83 MB, p50 0 / max 2,410. With the copy in the page cache, the pages' times
moved by under 5% under this load, before and after.

**Read transactions.** A monitor process wrote one row every 20 ms and ran a PASSIVE checkpoint, timing how long
some reader kept frames from being copied back, while Overview, Flipping, Crafting, search and a board build ran
cold: before, the longest pinned span was **1,795 ms** (then 1,597, 1,552; pinned 60% of the time); after, **636 ms**
(596, 556; 45%). The longest single statement of a per-house bulk read was **158 ms** (house-113; 42 ms on
house-116). The before spans are consistent with the house's demand scan being read row by row while the rates were computed
(0.57 s of SQL plus the Python work per row; now paged) and the 0.5-0.7 s `busiest` and search statements (now split
or rewritten); which reader the remaining ~0.6 s spans belong to was not isolated.

**Memory** (`ru_maxrss`): peak 601 MB before -> 457 MB after for the pages above (house-113, 3 rounds); all 50 pages
556 -> 557 MB; house-116 258 -> 259 MB. Under 1 GB. The new per-scope data is the observation times since yesterday
(an `array('q')` per key: 66k times for house-113) and, for scan churn, two scans' counts at a time.

### 7.4 Targets

* Statements: **met**, 12-28x fewer on the whole-house pages (Overview 22x, Flipping 28x, board build 12x, Crafting
  12x, search 7x).
* Cold Overview under 3 s on this copy without kept results: **not met** (7.8 s). The remaining time is Python work
  per item (§7.1); reaching 3 s needs the per-item analysis itself (snapshot statistics, demand estimate, summary)
  vectorised per house, the impact calibration and scorecard replay kept per data version, or fewer items analysed.
  The pre-build of perf pass 2 (§6) still serves the first visit after new data from kept results (~30 ms).
* Whether the statement cut removes the production slowdown is **not measured**: it needs the user's 8.4 GB
  database with a 3 GB WAL on its own disk. Each statement removed was one random index walk on that disk.

### 7.5 Indexes: none added

* `ix_obs_item_time (market_id, item_key, observed_at)` (183 MB here) covers the observation-time read;
  `ux_obs_batch_ref (batch_id, auction_ref)` (97 MB) already serves "the rows of one scan" for the churn read, so an
  index on `(market_id, batch_id)` would add nothing (a batch belongs to one house). It would cost about 25-30 bytes
  per listing (~100 MB here, ~1 GB at 8.4 GB) and one more B-tree insert per listing on every import, the step that
  is already the bottleneck.
* A covering index for the snapshot rows (the newest snapshot's listings) would copy most of `auction_observation`
  (380 MB here): not justified.
* Open question, not measured: `demand2_daily`'s 7-day scan reads every retained day of the house along its primary
  key; an index on `(market_id, day)` would shorten it but needs a sort by item and adds a write per demand row.

### 7.6 Guards

`core/tests/test_house_context_equivalence.py`: Flipping (two modes), Crafting, Neutral ⇄ Faction (two), item search
(two), Farming, vendor flips, price alerts and the scorecard's recorded signals on the synthetic sample (extended with
an item last seen yesterday, one last seen days ago, a future observation, addon full scans with listings gone, price
alerts on both houses, recorded buy signals, vendor prices) are deeply equal with the per-house context on and off;
every new scope answer equals the query it replaces (latest at 11 moments, newest in 7 windows, 24 h count, priced
daily rows); scan churn per scan == per item on both houses; `cleared_many` == `cleared`; `busiest_keys` == the UNION
statement (with NULL quantities, variants, future days, every limit); paged `rates_market` == the row reference at
page sizes 1, 3, 7, 50,000; a whole-house build issues no per-item `auction_observation` query beyond the keys outside
the window, and never the per-item churn query. Real data: the JSON of 17 pages x 2 houses hashed the same before
and after (frozen clock).

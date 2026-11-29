# 08 — Performance defects (Gold Intel, snapshot f739b56)

Agent: dbperf. Scope:
- query counts and per-request cost of the heavy routes
- the in-game data file (full build and write cadence) and the warm process
- caches and memos, history growth and pruning
- worker polling, writer contention
- addon timers (Lua read only)

Measured, not estimated, unless a line says otherwise. Read-only: the instrumentation lives in
`/home/claude/bughunt/work/dbperf/` and wraps `src` from the outside (sqlite trace callbacks, monkey-patched context
managers, tracemalloc).

## Method, data and machine caveat

- **Databases.**
  - A copy of `/tmp/dv2.db`: 5.39 M raw rows (≈21 h of 15 Blizzard houses), 634k `price_daily`, old observation
    layout, no characters or recipes. It was migrated with the current code (2.6 s).
  - A 14-day synthetic database from `tools/make_perf_db.py --days 14 --listings 4000`: 2.85 M rows, 2 characters.
  - Throw-away databases for the micro-benchmarks.
  - One copy at a time; all deleted at the end.
- **Clock.** Pinned to the newest batch + 30 min (dv2) or + 10 min (synthetic), so freshness rules behave as on a live
  install.
- **Harnesses** (all in `work/dbperf/`):

  | Harness | What it measures |
  |---|---|
  | `bench_routes.py` | `App.compute_get` per route, cold then warm in one process, `MEMO_ENABLED` on as in `serve()`; counts every SQL statement and every write statement |
  | `bench_datafile.py` | `companion.datafile.build` plus render; statement counts, writes, RSS, optional tracemalloc |
  | `bench_rollups.py`, `bench_prune.py`, `bench_rekey.py`, `bench_insert.py` | rollups, prune, variant re-key and snapshot write; the turn length is timed by wrapping `background()` |
  | `bench_inventory.py` | synthetic inventory history |
  | `memo_check.py` | memo effectiveness |
  | `eqp.py` | EXPLAIN QUERY PLAN with timings |
  | `repro_*.py` | reproductions |

- **Machine.** Linux container, 2 vCPU Intel Xeon @ 2.10 GHz, 7 GB RAM, Python 3.13.18, SQLite 3.53.1.
  - Other audit agents ran on the same machine at the same time, so treat timings as ±30 %.
  - The user's Mac ran the datafile build in 15.7 s against my 30.9 s, so its CPU-bound work is about 2× faster.
  - The user's Mac also has a 3× larger database and real contention, which the log shows.
- **Limitation.** dv2 has no characters, recipes, ledger or long history.
  - Leveling, crafting-for-a-character and flips ("needs 7+ days of history") return little on it.
  - The synthetic database has history but only 3 recipes.
  - The heavy-route numbers are therefore lower bounds for those pages. The user-reported figures are quoted where
    they exist.

## Summary of measurements

| What | Measured | Queries | Notes |
|---|---|---|---|
| `/api/overview` cold / warm (dv2) | 4.90 s / 0.02 s | 5,125 / 25 | 932× `MAX(observed_at)`, 866× `observations()` |
| `/api/briefing` cold / warm | 3.38 s / 0.06 s | 5,629 / 16 | |
| `/api/crafting` (catalog=True default) cold / warm | 4.90 s / 1.47 s | 28,467 / 6,699 | not memoised: PERF-002 |
| `Services.crafting(m, catalog=True)` 1st / 2nd call | 2.37 s / 0.83 s | | result 19.4 MB > memo cap |
| `/api/signals/shortage` cold / warm | 1.80 s / 1.53 s | 3,468 / 1,007 | not memoised |
| `/api/flips` (dv2, short history) | 0.20 s / 0.01 s | 12 / 4 | dv2 has too little history to rank |
| `/api/leveling` (synthetic) cold / warm | 0.48 s / 0.13 s | 956 / 17 | 156× per-item lookups ×3 |
| Datafile full build (dv2) | **30.9 s** build + 0.1 s render; 383 KB Lua | **98,622** | 0 writes; max RSS 360 MB; tracemalloc peak 170 MB |
| Snapshot write, 176,363 listings | 2.7 s (one transaction) | | + pairing 4.8 s (hours 0.7, demand 2.5, flow 1.6) |
| `refresh_rollups`, 4 newest batches | 14.8 s, 82,890 cells, **one** turn | 165,773 SELECT, 82,883 INSERT, 462 commits | 0.18 ms per cell |
| Variant re-key (dv2) | 76.9 s: 88,691 keys, 604,250 rows, 173,845 rollups | | 889 + 870 turns, longest 1.73 s |
| Prune of 5.56 M rows | 19.5 s total; **one turn 16.1 s** | | file stays 1,584 MB, 336,527 free pages |
| Open of a migrated DB: fresh process / same process | 0.011 s / 0.001 s | | stamp check works |

---

## Findings, by real-world impact

### PERF-001 · High · CONFIRMED (code + measurement) — Inventory history is never pruned, and the "latest holdings" queries are quadratic in it; one of them runs on every in-game data-file build

- **Location:**
  - `core/goldintel/companion/ingame/intel.py:101-113` (`_held`: `WHERE observed_at=(SELECT MAX(observed_at) … s2.character_id=… AND s2.location=…)` with no outer filter)
  - `core/goldintel/services.py:725-728` (`item_detail`'s `held`, same shape)
  - Growth: `companion/importer.py:913-926` keeps every snapshot (only an *empty* location is deleted) and
    `db/app_repo.py:152-154`.
  - Source of new snapshots: `addon/GoldIntel/Collectors.lua:373-379` (bags at every PLAYER_LOGIN and PLAYER_LOGOUT,
    so twice per `/reload`) and `:386-399` (bank at every visit, debounced 0.5 s).
- **Measured** (`work/dbperf/bench_inventory.py`, `bench_inventory.out`). Synthetic table: 3 characters × 4
  locations × 150 items × S snapshots, with the real DDL and primary key `(character_id, location, item_id, observed_at)`:

  | snapshots per char/location | rows | intel `_held` | item_detail `held` | the JOIN form (trackers, inventory_health) |
  |---|---|---|---|---|
  | 1 | 1,800 | 16 ms | 0 ms | 2 ms |
  | 3 | 5,400 | 133 ms | 1 ms | 2 ms |
  | 10 | 18,000 | **1,479 ms** | 10 ms | 4 ms |
  | 30 | 54,000 | **12,864 ms** | 86 ms | 9 ms |
  | 300 | 540,000 | not run (quadratic: hours) | **9,950 ms** | 76 ms |

- **Expected:** Reading "what is held now" costs about the same whatever the age of the install.
- **Actual:**
  - The correlated `MAX(observed_at)` subquery is evaluated per row and scans the whole (character, location) range
    of the primary key, so the cost is O(n²) in snapshots.
  - `intel._held` runs inside `companion/ingame` on every full data-file build, in the child process: rebuilds run
    every ≥5 minutes while data arrives.
  - The `JOIN (SELECT … GROUP BY character_id, location)` form used elsewhere is linear and fast.
- **Impact:**
  - After about 30 logins/reloads/bank visits per character (a week or two of play), every in-game data-file build
    spends more than 10 s on this one query.
  - At a few hundred it dominates the build and the item-detail page (10 s).
  - It keeps getting worse, because nothing prunes the table.
- **Suggested fix:** Use the JOIN form (or `ROW_NUMBER()`) in both places, and keep only the newest snapshot per
  (character, location), or the newest N.

### PERF-002 · Medium · CONFIRMED (measurement) — The default crafting result (catalog=True) is larger than the memo's per-item cap, so it is never memoised and every consumer rebuilds it

- **Location:**
  - `core/goldintel/services.py:80` (`_MEMO_ITEM_MAX_BYTES = 16 MiB`) and `:111-114` (bigger results are returned
    unmemoised)
  - `services.py:1849-1850` (`@_shared crafting`)
  - `api/server.py:718` (`catalog` defaults to on)
- **Measured** (`work/dbperf/memo_check.py`, dv2 copy, memo on):
  ```
  crafting(catalog=True): first 2.37s, second 0.83s, approx_size 19.4 MB (memo item cap 17 MB), json 19.5 MB, memo entries 0
  flips: first 2.50s, second 0.01s, approx_size 0.4 MB, memo entries 1
  ```
  - Route: `/api/crafting` cold 4.90 s with 28,467 queries, warm 1.47 s with 6,699 queries.
- **Expected:** The `@_shared` memo serves Crafting, Overview's best craft, Briefing and the warmer from one build
  ("one build serves all of them").
- **Actual:**
  - The catalog list ("all", about 2,500 recipes) pushes the result past 16 MiB. Each of those callers recomputes it.
  - The user reported 2.1 s per house. In the datafile child, `BuildMemo` pickles the 19 MB result per house again.
- **Impact:** Seconds of CPU per page view or warm cycle, per house. It also crowds out the GIL of the server
  process when the warm process is off (Windows).
- **Suggested fix:** Memoise the slim result: drop `all` or keep it separately, since the API pops `all` anyway
  (server.py:728-730). Alternatively, raise the cap for this function.

### PERF-003 · Medium · CONFIRMED (measurement) — The in-game data-file full build is ~99k queries of per-item lookups, and is rebuilt up to every 5 minutes

- **Location:**
  - `core/goldintel/companion/datafile.py:349-450` (`build`)
  - `:213-292` (`bulk_items`: per-item price views)
  - `:825-951` (`DataFileWorker`: check every 120 s, `min_gap_s` 300, gap = max(300 s, 3 × last build))
- **Measured** (`work/dbperf/bench_datafile.py`, dv2 copy, three houses: 4,506 / 4,422 / 2,564 items):
  - Build 30.9 s; 98,622 SQL statements, 0 writes; max RSS 360 MB. With tracemalloc: Python heap peak 170 MB,
    current 37 MB after the build.
  - Top statements:
    ```
    15,071  SELECT MAX(observed_at) FROM auction_observation WHERE market_id=? AND item_key=? …   (latest_snapshot_time)
    10,659  SELECT day, last FROM external_daily WHERE source='ahfyi' …                           (HistoryService.summary)
     9,435  SELECT day, source, sales_est … FROM demand2_daily …
     9,144  SELECT source, observed_at, quantity … FROM auction_observation …                     (observations())
     5,596  newer_complete_scan_without_item / 5,596 snapshots_24h / 3,842 + 3,839 ingest_batch lookups
    ```
  - Each lookup is an index probe (<1 ms, see 06 DB-017). The cost is their number: about 8 per item across 11.5k
    items.
- **Real cadence:** The user's log doesn't record successful file writes, so the actual rewrites per hour can't be
  counted. That number is UNVERIFIED.
  - By code, any new batch (the hub delivers about every 15 min) or any change to the cart, shopping list, plan or
    rules changes the token.
  - The rebuild then runs 5 min after the previous one (or 3 × its duration). At the user's 15.7 s that means up to 12
    full builds an hour: about 3 min of a core, plus a 600 KB `GoldIntelData.lua` (evidence file: 593,524 bytes) and
    a `.addondata.json` rewrite each time.
- **Impact:** Steady background CPU and disk writes while the game runs. Combined with PERF-001, the build time grows
  with play history.
- **Suggested fix:** Fetch per-house aggregates in bulk: one `GROUP BY item_key` for latest times and
  24-hour snapshot counts, and one pass over `external_daily`/`demand2_daily` per house. Skip the rebuild when only
  user state changed (the quick write already covers that).

### PERF-004 · Medium · CONFIRMED (log) — The warm process is busy about half of the time after a restart; one Overview pre-build took 237 s

- **Location:** `core/goldintel/api/server.py:2210-2330` (`CacheWarmer`), `api/warmproc.py`.
- **Evidence:** server.log, 16:29:05–16:49:58 (21 min): 10 "pre-built" runs totalling **655.2 s**, which is 52 % of
  one core at nice 10. Examples:
  - `pre-built 1 page(s) in 237.1s` (16:34:55, for Overview)
  - 80.7 s, 57.3 s, 57.1 s, 55.7 s, 39.2 s, 36.9 s
  - In the older untimestamped part of the log, 972 pre-build runs.
- **Cause:**
  - Every new batch changes the fingerprint and pokes the warmer: hub files, own sync, addon scans. Up to 12 recent
    pages are rebuilt.
  - Each heavy page is mostly per-item N+1 work (PERF-005), and crafting is never memoised (PERF-002).
  - In the warm child, its reads contend with the writer storms of DB-006.
- **KNOWN:** GI-052 moved the warmer into a low-priority child. This is the residual cost, not a regression.
- **Impact:** Laptop CPU, fan and battery. Pages the user opens while a pre-build is running wait for it
  (single-flight).
- **Suggested fix:** Debounce on "data settled" (no new batch for N minutes) rather than per batch. Pre-build only the
  1–3 pages actually open, and cut the per-item query count (PERF-005).

### PERF-005 · Medium · CONFIRMED (measurement) — N+1 query pattern in the heavy pages; some results are not memoised at all

- **Location:**
  - The per-item price view `market/history.py` (`current_price`, `snapshots_24h` at 141-146, `summary` at 217-225)
  - `db/repository.py:638-667` (`latest_snapshot_time`, `newer_complete_scan_without_item`)
  - Callers: `Services.overview` (2822), `briefing` (2581), `signals_shortage`, the leveling item loop
- **Measured** (dv2 cold, `bench_routes.py`):
  - Overview 4.90 s with 5,125 statements (932 `MAX(observed_at)`, 866 `observations()`, 466 scope lookups).
  - Briefing 3.38 s with 5,629.
  - `signals/shortage` 1.80 s with 3,468, and still **1.53 s with 1,007 statements warm**, because it isn't `@_shared`.
  - Leveling (synthetic): 956 statements, 156 items × 6.
- **Impact:** The user's log shows `slow request: GET /api/overview took 45.9s`, `/api/briefing 19.5s`,
  `/api/crafting 6.0s`, `/api/inventory-health 7.8s` and `/api/cross-ah 17.8s`. Most of those were under contention,
  but the N+1 pattern multiplies the cost of every busy-wait.
- **Suggested fix:** Batch the per-item reads per house: one query for the latest snapshot time of all keys, and one
  for 24-hour counts. Memoise `signals_shortage` too.

### PERF-006 · Medium · CONFIRMED (measurement) — Prune transactions are sized by batch count, not rows: one "short" chunk deleted 4.4 M rows in a single 16 s write; freed space is never returned without a manual Compact

- **Location:** `core/goldintel/maintenance.py:40-51` (chunks of 50 batches, one turn and one commit each) and
  `:54-100`.
- **Measured** (`work/dbperf/bench_prune.py`, dv2 copy, clock moved 5 days ahead):
  ```
  prune at clock+5d: 19.5s; rows 5563166 -> 0
    turn 'maintenance: prune': 3x, 19.4s total, longest 16.13s
  freelist pages after: 336527 file MB 1584
  ```
  - At the current clock (nothing to delete) a prune costs 0.8 s.
- **Expected:** "Deletes run in small chunks so the dashboard keeps answering while they run" (module docstring).
- **Actual:**
  - 50 Blizzard snapshots are 50 × 100–250k rows. After the app was off for a few days, or on the first run after an
    update, a single chunk is a multi-second to multi-minute write. It is in one turn, and user saves can't get in
    because the chunk is a single statement.
  - The deleted pages stay in the file (about 1.4 GB free here; the user's DB went 6,391 → 4,459 MB only through
    Compact). Compact needs about 2× the DB in free disk, including the WAL.
- **Impact:** Lock stalls after downtime. The database file only grows, and backups (DB-001/002) copy only used pages,
  but the free disk the file occupies is what makes the low-disk skips likely.
- **Suggested fix:** Delete in row-bounded slices (for example `obs_id` ranges of about 50k per transaction) with
  `handoff`. Consider `PRAGMA incremental_vacuum` with `auto_vacuum=INCREMENTAL` on new databases.

### PERF-007 · Medium · CONFIRMED — Writer-queue starvation of equal-priority jobs (performance view of DB-006)

- Measured: `refresh_rollups` over 4 batches holds **one** turn for 14.8 s (82,890 cells). Synthetic repro: a
  BACKGROUND writer waits 9.7 s behind a 10 s job that "hands off" every 0.25 s.
- Real log: 42 waits totalling 1,499.5 s in 21 minutes; the longest were 157.6 s, 151.1 s and 150.6 s; rollup turns
  were held for 144.9 s, 115.0 s and 102.0 s.
- Root cause and fix: see 06_DATABASE_BUGS.md **DB-006**.

### PERF-008 · Low · CONFIRMED (stress reproduction) — The response cache's LRU is reordered outside its lock; a store that iterates it can raise "OrderedDict mutated during iteration"

- **Location:**
  - `core/goldintel/api/server.py:509-516` (cache hit → `_touch` without `self._lock`)
  - `:558-562` (`move_to_end`), `:564-581` (`_store` iterates `self._cache` under the lock, line 575)
  - `:454-460` (`_invalidate` clears without the lock)
- **Reproduction:** `work/dbperf/repro_cache_race.py` (`repro_cache_race.out`). Three threads hitting and one storing
  for 8 s: `RuntimeErrors in _store: 250 OrderedDict mutated during iteration`.
- **Impact:**
  - When it happens, the page build that just finished is thrown away: `_store` raises, so the request gets a 500 and
    every waiter on that key gets the same error.
  - The dashboard fires several cached GETs in parallel when it loads a page, so this can occur in normal use, if
    rarely.
- **Suggested fix:** Take `self._lock` in `_touch` and `_invalidate`, or iterate over `list(self._cache)`.

### PERF-009 · Low · CONFIRMED (code) — The heavy-results memo is invalidated by every auctionhouse.fyi item, unlike the page cache

- **Location:**
  - `core/goldintel/services.py:97-98` (`_shared` key: `SELECT IFNULL(MAX(batch_id),0) FROM ingest_batch`, with no
    source filter)
  - Compare `market/analysis.py:169` and `api/server.py:366`, which both use `WHERE source!='ahfyi'` because
    "auctionhouse.fyi top-ups arrive one item per second during a backfill"
  - `sources/community.py:73-77` creates one batch per item
  - `sources/backfill.py:24-25`: 300 items per run, 1.25 s apart
- **Impact:**
  - For about 6 minutes of every backfill run, each memoised flips, cross, crafting or farming result is discarded
    about once a second.
  - Any page or pre-build in that window recomputes from scratch. The real log shows the backfill running
    (`backfill: 300/300 items` at 16:49:15).
- **Suggested fix:** Use the same key as `data_token` (exclude `ahfyi`), or reuse `data_token()` directly.

### PERF-010 · Low · CONFIRMED (log + code) — Backup footprint: five rotating full copies of a 4.5 GB database, each a full read taking 30–70 s

- **Location:** `core/goldintel/backup.py:36` (`KEEP_DEFAULT = 5`), `:134-207`, `:219-228` (daily).
- **Evidence:** Three copies in the real log took 30.7 s, 60.5 s and 70.0 s (4,548, 4,591 and 4,730 MB). Five copies
  come to about 23 GB of disk beside the database.
- **Impact:**
  - Disk pressure on the user's Mac. The log's Compact reported 1,822 MB of free pages *inside* the DB, and the
    backups' low-disk skips depend on the free disk outside it.
  - A daily full read contends with imports.
  - Made worse by DB-001 and DB-002, which add unplanned copies.
- **Suggested fix:** Default keep to 2–3 for databases over 1 GB, or keep a single daily plus one pre-change copy.

### PERF-011 · Low · CONFIRMED (code + measurement) — The autowatcher opens a new database connection every 3 s even when the SavedVariables file hasn't changed

- **Location:** `core/goldintel/companion/autowatch.py:101-113` (the `SQLiteRepository(...)` open happens before the
  `os.stat` signature check) and `:189-197` (3 s loop).
- **Measured:** An in-process open of a migrated DB costs about 1 ms: 6 PRAGMAs including `journal_mode=WAL` and
  `mmap_size`, plus the watchdog trace hook. That is 28,800 opens a day, each also reading `user_setting` in
  `set_status`.
- **Impact:** Small CPU and file-descriptor churn. It never takes the write lock when idle (`set_status` writes only on
  change).
- **Suggested fix:** Stat the file first, and open the DB only when the signature changed.

### PERF-012 · Info · CONFIRMED (measurement) — Snapshot import cost

- `write_batch` of 176,363 listings took 2.7 s in one transaction on the dv2 copy (old layout: wide UNIQUE,
  `ix_obs_item_time`, `ix_obs_batch`).
- Pairing afterwards took 4.8 s (hours 0.7 s, demand 2.5 s, flow 1.6 s).
- Real log: `write turn of blizzard_api snapshot held 40.3s / 34.4s`. That is contention and a 3× larger DB on the
  user's disk. See DB-008.

### PERF-013 · Info · CONFIRMED (measurement) — Raw storage per listing, and retention

- dv2: 5.39 M rows use 532 MB of table, 357 MB for the old wide UNIQUE index (30 %), 261 MB for `ix_obs_item_time`
  and 59 MB for `ix_obs_batch`. About 225 B per row.
- All 15 Blizzard houses are non-provisional on dv2, so raw rows are kept for 4 days
  (`GOLDINTEL_BLIZZARD_RETENTION_DAYS`). At about 6 M rows a day that is a steady state of 16–24 M rows.
- That matches the user's 16 M rows and 4.5 GB. It is bounded; the wide index goes away with Compact's index rebuild
  (GI-019, KNOWN).

### PERF-014 · Info · CONFIRMED (measurement) — `backfill.candidates` reads the whole market's raw rows each run

- `sources/backfill.py:35-46`: `SEARCH o USING INDEX ix_obs_item_time (market_id=?)` plus temp B-trees, **1.74 s per
  market** on dv2.
- Runs hourly or daily per eligible market. Low impact; it could use `price_daily` (units per item, last 3 days)
  instead.

### PERF-015 · Info · CONFIRMED (code) — Variant re-key and migrations are acceptable in isolation

- Re-key: 76.9 s on dv2 (88,691 keys, 604,250 rows relabelled, 173,845 cells re-rolled), with the longest single turn
  1.73 s.
- Migrate of dv2: 2.6 s. Repeat opens: 1–11 ms.
- The real-world problems are the backups around them (DB-001/002) and the interrupted case (DB-003).

### PERF-016 · Info · CONFIRMED (code review) — Addon timers and OnUpdate handlers: no defect found

| Handler | Behaviour |
|---|---|
| `Shell.lua:750-753` | 1 s accumulator; runs only while the window is shown |
| `AHButton.lua:83-86` | 1 s; while the AH button is visible |
| `RouteMap.lua:326-329` | 0.2 s while the world map is open |
| `RouteMap.lua:176` | 0.25 s ticker, only while a route is active; cancelled in `R.stop` (182-184) |
| `Gear.lua:327` | stats queue; 50 items per frame; the frame hides when the queue drains (316-320) |
| `Collectors.lua:68` | name queue; 0.1 s ticker, 25 per tick |
| `Scanner.lua:264` | 3 s watchdog during a scan only |

- The deeper addon review belongs to the addon agents (`02_ADDON_BUGS.md`).
- The SavedVariables growth relevant here is the inventory snapshots: one per login/logout/bank visit, which feeds
  PERF-001.

## Unbounded caches and memos (checked)

| Cache | Bound | Verdict |
|---|---|---|
| API response cache (`App._cache`) | 300 entries, 96 MB, 12 MB per item; 300 s TTL plus serve-stale 1,800 s | bounded; race in PERF-008 |
| `services._MEMO` | 48 entries, 64 MB, 16 MiB per item, 15 min TTL | bounded; misses in PERF-002 and PERF-009 |
| `market/analysis._CACHE` / `_TOKENS` | keyed by data token plus minute; cleared by `invalidate()` | not size-bounded, but keyed per minute; **POTENTIAL** slow growth between invalidations (not measured) |
| `services._CROSS_MEMO`, `flipping/scorecard._MEMO`, `_REPLAY` | module dicts | small (last evaluation); not measured |
| `BuildMemo` (datafile) | per build, discarded | pickles crafting (~19 MB) per house: part of the 360 MB RSS |
| `.addondata.json` | one file, rewritten per full build | bounded (size of one build) |
| `App._recent` | 30 keys | bounded |
| `repository._MIGRATED`, `_OPEN` (WeakSet) | per database / weak | bounded |

## Appendix — per-file inspection register

| File | Status | Findings |
|---|---|---|
| core/goldintel/companion/ingame/intel.py | inspected | PERF-001 |
| core/goldintel/companion/importer.py | partially (inventory, owned, transaction) | PERF-001 |
| core/goldintel/companion/datafile.py | inspected | PERF-003 |
| core/goldintel/companion/autowatch.py | inspected | PERF-011 |
| core/goldintel/services.py | partially (memo, rollups, overview, briefing, crafting, leveling, item_detail SQL) | PERF-001, 002, 005, 007, 009 |
| core/goldintel/market/history.py, market/analysis.py | partially (per-item views, data_token, caches) | PERF-005, PERF-009 |
| core/goldintel/db/repository.py | inspected | PERF-005, PERF-015 |
| core/goldintel/api/server.py | partially (cache, warmer, workers, sync) | PERF-004, PERF-008 |
| core/goldintel/api/warmproc.py | inspected | PERF-004 |
| core/goldintel/writer.py | inspected | PERF-007 |
| core/goldintel/maintenance.py | inspected | PERF-006 |
| core/goldintel/backup.py | inspected | PERF-010 |
| core/goldintel/sources/backfill.py, sources/community.py | inspected | PERF-009, PERF-014 |
| core/goldintel/ingest/service.py, ingest/variants.py | inspected | PERF-012, PERF-015 |
| core/goldintel/supervisor.py, alerts.py, guides/service.py, sources/{hub,everloot_sync,questdb}.py, appupdate.py | worker loop intervals only | no defect (hub every 900 s adaptive ≥60 s, alerts 120 s, guides/everloot 3,600 s, questdb 24 h, app update check) |
| addon/GoldIntel/{Shell,AHButton,RouteMap,Gear,Collectors,Scanner}.lua | timers / OnUpdate only | PERF-016 |
| addon/GoldIntel/* (other) | excluded: addon agents' scope | — |
| web/app.js | excluded except the Backups card (DB-010) | — |

Every database copy used for these measurements was deleted at the end. Scripts and outputs are kept in
`/home/claude/bughunt/work/dbperf/`.

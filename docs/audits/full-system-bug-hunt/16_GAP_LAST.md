# 16 — Last coverage gaps: the 4 partly-read modules and the 4 test helpers

Agent: **gaplast**. Snapshot: `/home/claude/bughunt/src` (main @ f739b56), read-only. Work dir: `/home/claude/bughunt/work/gaplast/` (port 8874 assigned; no server was needed). Every Python run used `python3 -B` (and pytest with `-p no:cacheprovider`); no DB copy was made (all reproductions use in-memory databases built with the repo's own `SQLiteRepository`, `IngestService` and test helpers). Main (`/home/claude/forever-gold-intelligence` @ 1ee9d57) was read with `git diff` only: **none of the 8 files, nor `market/demand.py` or `maintenance.py`, changed after the snapshot**, so every finding below is OPEN on main.

Scope (from 15 §4 Q2 / §6.10): read **in full, line by line**
- production: `core/goldintel/market/hours.py` (509 lines), `market/shrinkage.py` (396), `market/watch.py` (285), `data-repo/recipes.py` (468) — every defect category of the brief §3, and the end-to-end trace of §4 (callers: `ingest/service.py:105-118`, `writer.py:371-408`, `market/demand.py:36-66`, `maintenance.py:114-127`, `api/server.py:308-340,2396-2440`, `companion/ingame/intel.py:133-150,190-200`, `services.py:1988-2000,2066-2090`, `crafting/safeguards.py:107-140`, `sources/hub.py:348,413`);
- test infrastructure: `core/tests/conftest.py` (126), `core/tests/farming_fixture.py` (189), `core/tests/ingame_harness.py` (95), `tools/make_perf_db.py` (129) — defects that make tests pass wrongly, leak state, diverge from production or hide bugs.

**Result: 9 new findings (LAST-001 … LAST-009): 2 Medium, 3 Low, 4 Info.** 8 CONFIRMED (7 by a reproduction I ran, 1 by code analysis), 1 HIGH CONFIDENCE. None duplicates an existing GB row (checked by reading the cited code against 10's table; related rows are cross-referenced). Integrated into 10 as **GB-193 … GB-201**.

| ID | GB | Sev | Class | Title |
|---|---|---|---|---|
| LAST-002 | GB-193 | Medium | CONFIRMED (repro w02, w03) | Dips: with 5–6 days of history a steady decline is listed as a "dip" with a rebound margin |
| LAST-001 | GB-194 | Medium | CONFIRMED (repro w01) | Shortage watch sums the newest batch of every scope: an addon full scan doubles supply; a stale scope makes its items "out of stock" |
| LAST-003 | GB-195 | Low | CONFIRMED (repro h01) | Hour of day: a snapshot that arrives out of order has its interval's sales added twice by the start-up backfill |
| LAST-004 | GB-196 | Low | CONFIRMED (repro s01) | Borrowed demand: house size averages today's partial day, biasing every scaled rate |
| LAST-005 | GB-197 | Low | HIGH CONFIDENCE (code + bundled output) | recipes.py equip-spell stats read `EffectBasePoints`, a column this build's SpellEffect evidently lacks: `fx` is empty for all 7,898 gear items |
| LAST-006 | GB-198 | Info | CONFIRMED (repro h02) | Hour of day in :30 / :45 time zones: every hour bucket is 30–45 minutes off its label |
| LAST-007 | GB-199 | Info | CONFIRMED (repro c01) | conftest network guard misses attempts outside a function-scoped test (module/session fixtures, stray threads, subprocesses) |
| LAST-008 | GB-200 | Info | CONFIRMED (repro f01) | farming_fixture: its two Blizzard snapshots reuse auction ids with new prices and larger quantities (impossible on the real AH), so demand is noise |
| LAST-009 | GB-201 | Info | CONFIRMED (code) | make_perf_db keeps every day of raw Blizzard snapshots (production keeps 4) and never runs maintenance: raw-table timings are pessimistic |

---

## 1. Findings

### LAST-002 — Dips: with 5–6 days of history a steady decline is listed as a "dip" with a rebound margin
- **Area:** ENG. **Severity:** Medium. **Classification:** CONFIRMED (reproduction run).
- **Location:** `core/goldintel/market/watch.py:39` (`DECLINE_MIN_DAYS = 7`), `:171-176` (`_ewma` seeded with the oldest value), `:232-239` (z = level gap / MAD of daily returns, floor 0.03), `:248-249` (trend filter only with 7+ days), `:262-273` (row and `rebound_margin_after_cut`), `:203` (the "rough" label only below 5 days).
- **Reproduction:** `work/gaplast/w02_dips_trend.py` → `w02.out`; `work/gaplast/w03_dips_trend_noise.py` → `w03.out`.
  ```
  5 base days, -4%/day [1000, 960, 922, 885, 849, 815]: rough=False
      {'price_now': 815, 'average': 953, 'below_average': 0.145, 'z': -5.23, 'noise': 0.03,
       'rebound_margin_after_cut': 0.111, 'trend_30d': None, 'structural_decline': False} -> listed as DIP
  6 base days, -3%/day ...: 'average': 950, 'z': -4.39, 'rebound_margin_after_cut': 0.083 -> listed as DIP
  20 base days, -3%/day ...: 'trend_30d': -0.599, 'structural_decline': True -> listed as declining
  ```
  With noise (200 random series each, `w03.out`): trend −3 %/day, noise 2 %: **136/200 listed as DIP at 5 days, 174/200 at 6 days, 0/200 at 7 days (191/200 correctly "declining")**; trend −2 %/day, noise 1 %: 1 and 6 DIPs at 5/6 days; flat price with 2 % noise: 0 DIPs at any depth.
- **Expected:** an item that has fallen a few percent every day, with no dump and no supply spike, is not a dip; either it is filtered as declining or the answer says the decline filter could not run.
- **Actual:** three things combine. (1) `_ewma(xs)` starts at `xs[0]`; with a 14-day span and 5–6 points the "average" is still more than half the oldest day's price (953 when yesterday was 849). (2) A steady trend has constant daily returns, so their MAD is 0 and `sd` takes the 0.03 floor, inflating |z|. (3) The structural-decline filter needs `DECLINE_MIN_DAYS = 7`, so on 5–6 days `trend30` is `None` and nothing marks the item. The answer is not labelled rough either (rough applies only to 3–4 days). The row shows "14.5 % below average" and an 11 % rebound margin after the cut.
- **Evidence:** the runs above; 05 already noted, without an id, that the z-score divides a level gap by return noise (05 "Modelling note (watch.py:232-245)"). This finding is the concrete failure on short history, which that note didn't reproduce.
- **Impact:** the Dips page (and anything reading `/api/signals/dips`) recommends buying items that are simply falling, with a positive "rebound margin", for every house in its 5th and 6th day of daily history (a new install, a new house, or a house whose published history is short). Money-misleading signal; the user's own DB has only 2 days today (15 §5.1), so the window is ahead.
- **Suggested fix:** seed the EWMA with the mean or median of the first few days (or require ~span/2 points), and when `len(recent) < DECLINE_MIN_DAYS` either label the answer rough or test the trend with what is there (e.g. a monotone-run or slope check on 5+ days).

### LAST-001 — Shortage watch sums the newest batch of every scope
- **Area:** ENG. **Severity:** Medium. **Classification:** CONFIRMED (reproduction run; trigger B POTENTIAL in frequency).
- **Location:** `core/goldintel/market/watch.py:44-59` (`_latest_batches`: newest complete batch per scope within 12 h of the newest), `:78-85` (units of all of them summed per item), `:134-137` (candidates `cur <= 0.4 * usual`), `:148-151` (`price_now` None when `cur` is 0, so the "price already reacted" check is skipped). Also `:55-56`: the second lookup drops the `status='ok'` and `source!='ahfyi'` filters of the first.
- **Reproduction:** `work/gaplast/w01_shortage_scopes.py` → `w01.out`:
  ```
  A1 Blizzard only   : latest scopes ['commodities'] flagged [('9400001', 15, 50.0)]
  A2 + addon full scan: latest scopes ['all', 'commodities'] flagged [] candidates 0
  B  stale commodities: latest scopes ['items'] flagged []
  B2 stale commodities, daily mode: daily latest scopes ['items'] flagged [('9400001', 0, 50, True)]
     (ITEM really has 50 units listed in its newest commodities snapshot, 13 h old)
  ```
- **Expected:** "listed now" is the item's units in the newest snapshot that covers it, counted once.
- **Actual:**
  - **A (double count):** the addon's full scans are stored with `scope='all'` (`companion/importer.py:1165`) and Blizzard / data-repo snapshots of the same house with `scope='commodities'`/`'items'` (`sources/blizzard.py:151`, `sources/hub.py:122`, `own_sync.py:125`), under the same canonical market once the house is matched. When the user's full scan is within 12 h of the newest Blizzard snapshot, both are summed: a drop from 50 to 15 units reads as 30 (60 % of usual) and the shortage is not reported (A2: 0 candidates). Every `listed_now`, `ratio` and `days_of_cover` shown in that window is doubled.
  - **B (stale scope):** a scope whose newest snapshot is more than 12 h older than another scope's is dropped, and every item of it counts 0 listed now. In daily mode (the normal case from day 3), every selling item of that scope is flagged `out_of_stock` with `price_change` None, though it has 50 units listed (B2).
- **Evidence:** runs above; the market identity in `markets.py:1-10` and `sources/own_sync.py`/`hub.py` (`house_market`) map both sources to one market id.
- **Impact:** A hides real shortages (the watch's whole purpose) for up to 12 h after every full addon scan; B produces false "out of stock — buy before the price reacts" signals for a whole scope when one Blizzard endpoint fails for 12 h+.
- **Suggested fix:** take, per item, the units of the newest batch whose scope covers it (prefer one source family per house), and treat items of a stale or missing scope as unknown rather than 0.

### LAST-003 — Hour of day: an out-of-order snapshot's interval gets its sales added twice
- **Area:** ENG. **Severity:** Low. **Classification:** CONFIRMED (reproduction run); the concurrent-writer variant POTENTIAL (code analysis).
- **Location:** `core/goldintel/market/demand.py:51-52` ("arrived out of order": marked without calling `add_pair_sales`, `:62-66`), so `price_hourly_batch.sales` stays 0; `core/goldintel/market/hours.py:180-196` (`backfill` pairs every `sales=0` batch with its immediate predecessor), `:140-142`, `:157-160` (sales added, cover capped at 60 min).
- **Reproduction:** `work/gaplast/h01_hours_out_of_order.py` → `h01.out` (snapshots a at T0, b at T0+2h, then c at T0+1h arrives late; then `hours.backfill`):
  ```
  after a, b      : {(20775, 11): (8.0, 60), (20775, 12): (8.0, 60)}
  after late c    : ... | demand2_prev of c: {'demand2_prev': -1, ...} | price_hourly_batch.sales of c: {'sales': 0}
  backfill        : {'snapshots': 0, 'pairs': 1}
  after backfill  : {(20775, 11): (16.0, 60), (20775, 12): (8.0, 60)}
  ```
- **Expected:** the interval [a, c) is already covered by the pair (a, b); the late snapshot adds nothing (as demand.py decides).
- **Actual:** the start-up backfill (`api/server.py:2420` → `_hours_backfill`) pairs c with a and adds that hour's sales again; the cover stays capped at 60 min, so the hour's sales rate doubles (8 → 16).
- **Second path (POTENTIAL):** the backfill runs on its own connection at every start (`api/server.py:2396-2440`) while the job thread may fold and pair the same new batch (`writer.py:386-408`). `_done()` / the `sales` mark are read and written in separate statements without a write turn (`hours.py:63-70,140-165`), so both can fold or add the same batch.
- **Impact:** the "busiest / quietest hour" of the sales-by-hour profile is biased towards hours that received late snapshots (data-repo files arriving after own-sync ones, re-downloads). Price and supply hours are unaffected.
- **Suggested fix:** mark `price_hourly_batch.sales = 1` whenever demand.py declines a pair (out of order, first snapshot), or make the backfill apply demand.py's out-of-order rule; do the check-and-mark inside one write transaction.

### LAST-004 — Borrowed demand: house size includes today's partial day
- **Area:** ENG. **Severity:** Low. **Classification:** CONFIRMED (reproduction run).
- **Location:** `core/goldintel/market/shrinkage.py:188-201` (`_house_sizes`: `day BETWEEN today-7 AND today`, averaged over the days each house has), used by `demand()` `:282-293` and `_demand_fit()` `:254-269` (every other house's rate × size_here / size_there).
- **Reproduction:** `work/gaplast/s01_house_sizes_partial_day.py` → `s01.out` (both houses sell exactly 1,000 units a day; at 03:00 UTC one house already has today's first 3 hours):
  ```
  house sizes (units/day): {'alliance': 1000.0, 'horde': 890.6} | ratio A/B 0.891 (same size really: 1.0)
  ```
- **Expected:** the two houses are the same size (ratio 1.0).
- **Actual:** today's partial day counts as a whole day for the house that has it (own sync is minutes behind; data-repo houses lag by hours), so that house looks up to ~12 % smaller and every borrowed rate is scaled down by the same factor, more so just after midnight UTC.
- **Impact:** thin items' demand estimates on the item page (`services.item_signals`) and in the budget plan (`services._shrink_and_impact`, `crafting/safeguards.py`) are biased low (or high, for the lagging house).
- **Suggested fix:** use only finished days (`day < today`), or scale today by the hours it covers.

### LAST-005 — recipes.py: equip-spell stats read a column this build doesn't have
- **Area:** INT (data-repo pipeline). **Severity:** Low. **Classification:** HIGH CONFIDENCE (code analysis + the bundled build output; the CSV header itself is not available offline).
- **Location:** `data-repo/recipes.py:331-338` (`v = _i(r.get("EffectBasePoints")) + (1 if _i(r.get("EffectDieSides")) > 0 else 0)`; `if v:` keeps the stat) vs `:152`, where the same SpellEffect table's amount is read as `EffectBasePointsF` (and gives the right counts: Smelt Bronze 2, arrows 200 in the bundled file). Untested: `core/tests/test_recipes_pipeline.py:114-115` has only `TriggerType=0` item effects, and its SpellEffect rows carry only `EffectBasePointsF`.
- **Reproduction (read-only inspection of the bundled output):** `core/goldintel/data/recipes.json.gz` (build 1.60.1.71139, data repo bd3bcc9): **7,898 gear items, 0 with `fx`**, although `gear_fields.equip_effects` is `true` (ItemEffect present). Command and output in this report's §2 note; not a re-run of the network job.
- **Expected:** "Equip:" stat spells (aura → stat via `_aura_stat`) appear under `fx`, as `hub.py:413` stores them (`"equip": v.get("fx")`).
- **Actual:** with no `EffectBasePoints` column, `v` is 0 or 1; every aura is dropped or counted as 1, and the bundled file has no `fx` at all. In this build most stats arrive through the StatModifier budget path, so the loss is limited to stats that are still equip spells (which ones remain on Forever is unknown).
- **Impact:** "Upgrades for you" scores such equip-only stats as 0 (related to GB-169, a different mapping defect).
- **Suggested fix:** read `EffectBasePointsF` (falling back to `EffectBasePoints` + die sides for old exports) and log the SpellEffect columns like the ItemSparse ones. **Offline check D-01:** list the SpellEffect CSV header for build 1.60.1.71139 and count TriggerType=1 item effects.

### LAST-006 — Hour of day in :30 / :45 time zones: buckets off by 30–45 minutes
- **Area:** EDGE. **Severity:** Info. **Classification:** CONFIRMED (reproduction run).
- **Location:** `core/goldintel/market/hours.py:93` (UTC hour slots), `:239-245` (`_local_map`: epoch hour → local `d.hour`).
- **Reproduction:** `work/gaplast/h02_halfhour_tz.py` → `h02.out`: `Asia/Kolkata UTC slot 00:00-01:00 -> bucket 5 (really 05:30-06:30 local)`; the same with `tzoffset=330`, `America/St_Johns` (20:30-21:30 → 20) and `Asia/Kathmandu` (05:45-06:45 → 5).
- **Expected:** "best hour to buy: 5" means 05:00–06:00 local, or the profile says the hour starts at :30/:45.
- **Actual:** each bucket is labelled with the local hour it starts in, so the advice is 30–45 minutes late for India, Iran, Afghanistan, Nepal, Myanmar, Newfoundland and parts of Australia.
- **Impact:** small; only users in those zones. Distinct from GB-100 (fixed offset vs DST in game).
- **Suggested fix:** show the bucket as "05:30–06:30" when the zone's offset isn't a whole hour (or note it in `basis`).

### LAST-007 — conftest network guard misses attempts outside a function-scoped test
- **Area:** TEST. **Severity:** Info. **Classification:** CONFIRMED (reproduction run on a copy of the conftest in the work dir).
- **Location:** `core/tests/conftest.py:17` (module-global `_attempts`), `:118-126` (`_no_network` clears the list at the start of every test and checks it at the end), `:82-84` (only this process's `socket` is patched).
- **Reproduction:** `work/gaplast/t_guard/` (a copy of `conftest.py` plus `test_guard_gap.py`; the guard refuses the connect itself, so nothing is sent), output `work/gaplast/c01.out`:
  ```
  PASSED test_guard_gap.py::test_uses_module_fixture        <- attempt in a module-scoped fixture: erased
  ERROR at teardown of test_same_attempt_in_function_body_fails_as_designed
  ```
- **Expected (docstring):** "no test may reach the network … a test fails even when the code under test swallows the error".
- **Actual:**
  - An attempt made while a module- or session-scoped fixture is set up runs before the per-test `del _attempts[:]` and is erased. Teardown of such fixtures runs after the last check. The suite has 10 module-scoped fixtures (e.g. `test_intel_section.py:117,126`, `test_deals_section.py:40`, `test_api_advisor.py:26`).
  - An attempt from a background thread left by an earlier test is charged to whichever test is running, or erased between tests.
  - Child processes are not guarded at all: `WarmProcess` in `test_writer_perf.py`, the Windows `selftest`, `git` in `appupdate`.
  None of these is known to reach the network today.
- **Impact:** the P6-04 guarantee is weaker than documented; a regression in those places would pass CI silently (or fail an unrelated test).
- **Suggested fix:** record attempts with the current test's node id (and check once more at session end), and set the proxy/offline environment for child processes too (e.g. `GOLDINTEL_*` switches off, `GIT_ALLOW_PROTOCOL=file`).

### LAST-008 — farming_fixture: two Blizzard snapshots that the real AH could never produce
- **Area:** TEST. **Severity:** Info. **Classification:** CONFIRMED (reproduction run).
- **Location:** `core/tests/farming_fixture.py:160-169` (`blizzard_snapshot`: ids always start at 1,000,001, price and quantity drawn from the seed), `:186-188` (two snapshots with seeds 78 and 55, 1 h 50 min apart, so they are paired for demand); `:178-179` (`load(market=…)` upserts horde whatever market is passed).
- **Reproduction:** `work/gaplast/f01_farming_snapshots.py` → `f01.out`:
  ```
  auctions 108/108, same ids 108; same id with a new unit price: 91; quantity grew: 36; shrank (read as partial sales): 38
  demand2_daily sales_est from the fixture's 2 snapshots: {'2447': 35.0, '2449': 25.0, '2770': 25.0, ... '774': 60.0}
  ```
- **Expected (docstring):** data "shaped exactly like" the real sources.
- **Actual:** every auction keeps its id while its unit price changes (91 of 108) and its quantity grows (36), which the real AH never does. Demand pairing turns that noise into 25–60 sales per item. `load()` with another market would also import the snapshot into a market it never created.
- **Impact:** test_pipeline_farming's figures that depend on liquidity rest on fabricated demand. Its current assertions are mostly value and route checks, so nothing fails today. A demand/lifecycle regression would not be caught by this "realistic" end-to-end test.
- **Suggested fix:** derive the second snapshot from the first (remove some auctions, shrink some quantities, add new ids), and upsert `canonical_market` from the `market` argument.

### LAST-009 — make_perf_db: raw retention and maintenance differ from production
- **Area:** TEST (perf tooling). **Severity:** Info. **Classification:** CONFIRMED (code analysis).
- **Location:** `tools/make_perf_db.py:89-109` (DAYS × 24 hourly Blizzard snapshots per house, all kept), `:118-123` (rollups only; no `maintenance.prune`); production `core/goldintel/maintenance.py:33-37,66-70` (Blizzard raw kept 4 days, others 21).
- **Expected:** a "realistic-SCALE" database has what a real install keeps.
- **Actual:** the 14-day perf DB used by 06/08 (`--days 14 --listings 4000`) holds ≈ 2.7 M raw Blizzard rows; a real install keeps ≈ 0.77 M at the same churn. `price_hourly`, `demand2_daily` and so on also keep their full depth (no prune).
- **Impact:** timings of raw-table queries measured on it are pessimistic by up to ~3.5× (e.g. backfill candidates, re-rollups), and the prune path itself is never exercised by perf work. The headline measurements (GB-019 inventory snapshots, GB-043 writer waits) are not raw-retention bound, so their conclusions stand.
- **Suggested fix:** call `maintenance.prune(repo, now, force=True)` at the end, or add `--keep-raw` to choose.

---

## 2. Notes (no finding)

- **hours.py:** import-time fold, idempotency marks, the permutation test (range statistic over the eligible hours under within-day shuffles, p = (ge+1)/(perms+1)), `_capped` (terminates; caps hold), `_window` (30 local days in any zone, DST through ZoneInfo), and `prune` (31 days; batch marks 38 days, beyond the 21-day raw retention so no re-fold) checked; no defect beyond LAST-003/006. The module docstring says each slot is compared with "the same local day's median", but the code (and the `basis` text users see) uses a centred ±12 h window; doc-only, not counted. `_ZONE_WARNED` grows with every distinct unknown zone name, but names are limited to 64 characters by `api/server.py:312`.
- **shrinkage.py:** the precision formulas match the docstring; `_shape_from_lo` bisection direction is right (q10/mean rises with the shape); the contradiction test uses both sides' noise; `_FITS` is cleared at 256 entries with no iteration, so it is safe under the GIL. Peer sampling takes the first 400 group members in catalog order and base keys only (variants never peer), a modelling limit, not counted.
- **watch.py:** besides LAST-001/002, the snapshot-mode comment says "oldest of the last 4 days" but the query takes the newest 8 (`:104-110`); `rebound_margin_after_cut` leaves out deposits (the GB-174 family).
- **recipes.py:** `fetch` retries 404s on optional tables 5× (30 s each); all 12 optional tables exist for 1.60.1.71139 (`gear_fields`), so no time is lost today. `learn` maps AcquireMethod 2 ("granted when you learn the profession") to "trainer"; whether Forever uses 2 can't be checked offline (no CSV), not counted. Bundled-output inspection command: `python3 -B -c "import gzip,json; d=json.loads(gzip.open('core/goldintel/data/recipes.json.gz').read()); g=[v for v in d['items'].values() if 'inv' in v]; print(len(g), sum(1 for v in g if v.get('fx')))"` → `7898 0`.
- **ingame_harness.py:** builds sections through the same `ingame.build_sections` / `datafile.write` as production. The `full=True` monkeypatches hit the module attributes that `datafile.build` and `build_sections` resolve at call time, so `strict` is really applied. The non-full path passes the raw Services instead of `BuildMemo`, a harmless divergence, since BuildMemo forwards every attribute. Its Lua side is `tabharness.lua`, whose CI failure is GB-173; nothing new.
- **conftest.py `_restore_app_state`:** every name in `_APP_STATE` has a `None` class default (`api/server.py:1229-1241`, `452`), so restoring to `None` when the module wasn't imported yet is correct. `App._cache_epoch` and module caches are not reset, but every memo key includes the repository's unique `cache_id` (`db/repository.py:204`), so results don't leak between tests.

## 3. Reproduction index (`/home/claude/bughunt/work/gaplast/`)

| Script | Output | Finding |
|---|---|---|
| `w01_shortage_scopes.py` | `w01.out` | LAST-001 |
| `w02_dips_trend.py`, `w03_dips_trend_noise.py` | `w02.out`, `w03.out` | LAST-002 |
| `h01_hours_out_of_order.py` | `h01.out` | LAST-003 |
| `s01_house_sizes_partial_day.py` | `s01.out` | LAST-004 |
| `h02_halfhour_tz.py` | `h02.out` | LAST-006 |
| `t_guard/conftest.py` (copy) + `t_guard/test_guard_gap.py` | `c01.out` | LAST-007 |
| `f01_farming_snapshots.py` | `f01.out` | LAST-008 |

All were run against the snapshot with `python3 -B` and in-memory databases. Nothing was written under `src/`.

## Appendix — per-file inspection register

| File | Lines | Status | How | Findings |
|---|---|---|---|---|
| `core/goldintel/market/hours.py` | 509 | **inspected (full)** — gaplast | every line read; callers traced (ingest/service, writer job, demand.record_pair, maintenance, server routes and start-up backfill, ingame/intel); repro h01, h02 | LAST-003 (GB-195), LAST-006 (GB-198) |
| `core/goldintel/market/shrinkage.py` | 396 | **inspected (full)** — gaplast | every line read; callers traced (services.item_signals, _shrink_and_impact, crafting/safeguards); repro s01 | LAST-004 (GB-196) |
| `core/goldintel/market/watch.py` | 285 | **inspected (full)** — gaplast | every line read; scopes traced to importer/blizzard/hub/own_sync; repro w01, w02, w03 | LAST-001 (GB-194), LAST-002 (GB-193) |
| `data-repo/recipes.py` | 468 | **inspected (full)** — gaplast | every line read; output checked against the bundled `recipes.json.gz`; consumers `sources/hub.py:348,413`, `services.py:2190-2250` | LAST-005 (GB-197) |
| `core/tests/conftest.py` | 126 | **inspected (full)** — gaplast | read as code; guard exercised on a copy (c01); App defaults checked | LAST-007 (GB-199) |
| `core/tests/farming_fixture.py` | 189 | **inspected (full)** — gaplast | read as code; fixture loaded into an in-memory DB (f01) | LAST-008 (GB-200) |
| `core/tests/ingame_harness.py` | 95 | **inspected (full)** — gaplast | read as code; compared with `datafile.build` / `ingame.build_sections` / `BuildMemo` | — (GB-173 is its Lua side) |
| `tools/make_perf_db.py` | 129 | **inspected (full)** — gaplast | read as code; compared with `maintenance.prune` retention | LAST-009 (GB-201) |

Supporting files read for tracing (already "inspected" in AUDIT_PROGRESS, status unchanged): `market/demand.py:30-80`, `market/stats.py:19-130`, `market/analysis.py:100-175`, `writer.py:360-410`, `ingest/service.py:48-120`, `maintenance.py:20-130`, `markets.py:1-60`, `models.py:20-55`, `api/server.py:300-340,2120-2200,2349-2440`, `companion/datafile.py:290-380`, `companion/ingame/__init__.py:118-170`, `companion/ingame/intel.py:125-200`, `sources/hub.py:100-130`, `crafting/safeguards.py:100-140`, `services.py:1985-2090`, `tests/test_signals.py`, `tests/test_recipes_pipeline.py:60-120`, `tests/test_pipeline_farming.py`.

**Not fixed — awaiting approval.** This pass changed only this report, the register files listed in 10/12/15/00/AUDIT_PROGRESS, and scratch files in `work/gaplast/`.

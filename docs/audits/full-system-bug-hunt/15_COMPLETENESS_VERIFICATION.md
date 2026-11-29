# 15 — Completeness verification (independent verifier)

Agent: **verify**. I produced none of the findings; this report checks the audit itself.
Snapshot: `/home/claude/bughunt/src` (main @ f739b56), read-only. Work dir: `/home/claude/bughunt/work/verify/` (port 8873). Main repo `/home/claude/forever-gold-intelligence` (1ee9d57) read with `git log/diff/show` only.

**What I did:**
1. Integrated 13 (SVC-001..012) and 14 (GAP-001..015, TEST-Q-001..007) into 10 as GB-167 … GB-192. I deduplicated first, by reading the code, and updated totals in 10, 12, 02, 03 and AUDIT_PROGRESS.
2. Re-ran 52 reproductions from every agent against the snapshot, including every Critical/High, and the full pytest and luarun suites. I re-read 30 code-analysis claims at their file:line. I checked TEST-Q-001 against the real GitHub Actions history.
3. Ran a duplicate scan over the whole register (titles + file:line overlap).
4. Answered the 14 completeness questions and built a coverage matrix.

**Verdict, up front:** the audit is **not complete**. It is close to complete as a static plus mock-runtime defect audit of the snapshot. It is not complete as evidence that the system works on the real client, platforms and data. See §6.

---

## 0. Rules deviations and housekeeping

| Item | Detail | Source impact |
|---|---|---|
| Bytecode caches inside `src/` | Earlier agents wrote gitignored caches: `__pycache__/` in 18 directories (`core/goldintel/**`, `core/tests`, `tools`, `windows`) and `core/.mypy_cache/`. 14 reports one rewritten `crafting/__pycache__/budget.cpython-313.pyc`. | None. `git status --short` is **clean** (checked before and after my runs); only ignored files differ. I ran everything with `PYTHONDONTWRITEBYTECODE=1` and pytest with `-p no:cacheprovider`. After my runs, `find src -newer` showed nothing but `.git` (git refreshes its own index stat cache on `git status`). |
| Network | `gh run list` / `gh run view --log-failed` against `jjansendev/forever-gold-intelligence`. These are read-only GitHub API calls, run because the task explicitly asked for them. Nothing else touched the network. | None |
| DB copies | No 1.5 GB copy was made. I used copies of the synthetic `work/gapfiles/sample.db` (3 MB) only, and deleted them after each run. | None |
| Other agents' work dirs | Not written. Scripts that write next to themselves were copied into `work/verify/{db,edge,sec,gap}/` and their paths rewritten. | — |

## 1. Integration of 13 and 14 (Task 1)

The full decision table is in 10 §1.3. In short, the 34 raw items plus 1 new one become:

| Outcome | Items |
|---|---|
| **New canonical (26): GB-167 … GB-192** | GAP-001→167, GAP-003→168, GAP-002→169, SVC-002(+SVC-011)→170, SVC-001→171, TEST-Q-001→172, **VER-001→173 (new, found by verify)**, SVC-008→174, GAP-009→175, SVC-009→176, GAP-005→177, SVC-007→178, GAP-008→179, SVC-005→180, GAP-006→181, GAP-007→182, GAP-004→183, SVC-003(+SVC-004)→184, TEST-Q-004→185, GAP-011→186, TEST-Q-005→187, GAP-012→188, GAP-013→189, GAP-014→190, GAP-015→191, SVC-012→192 |
| Merged into existing ids (6) | SVC-006, SVC-010 → GB-114; GAP-010 → GB-098; TEST-Q-002 → GB-057; TEST-Q-003 → GB-156; TEST-Q-007 → GB-125 |
| Merged with each other (2) | SVC-004 → SVC-003 (same key builder, `services.py:99`); SVC-011 → SVC-002 (same rows, `services.py:592-603`) |
| Observation, no id (1) | TEST-Q-006 (missing regression tests) → 10 §4 |

**Status on main** for the new rows: of their files, only `services.py` changed after the snapshot (`git diff f739b56 HEAD`, b5c2345: unit price via `market/owned.py`). I read that diff: the status, time-left and undercut logic of SVC-002/011 is unchanged. `tabharness.lua:41`, `test_migrations.py:63` and `ci.yml` (no `fetch-depth`) are byte-identical on main. All 26 rows are **OPEN on main**.

Files updated: 10 (rows, §1.3, §2.1, §3 totals, §4, §7), 12 ("Additions after verification", A.1–A.7, plus one dependency row), 02 (§8), 03 (§7), AUDIT_PROGRESS (rows plus a new coverage summary; previous version in `work/verify/AUDIT_PROGRESS.before_verify.md`; script `work/verify/scripts/merge_progress_13_14.py`). The master before my change is kept in `work/verify/10_MASTER.before.md`; scripts: `scripts/newrows.py`, `scripts/integrate_master.py`, `scripts/master_sections.py`.

## 2. Independent verification of claims (Task 2)

### 2.1 Reproductions re-run (52 tried, 50 reproduced, 2 not completed, 0 contradicted)

Every run used the snapshot. Outputs are in `work/verify/` (file names in the Output column).

| # | GB (ID) | Sev | Command (from `work/verify/`) | Reproduced | Notes |
|---|---|---|---|---|---|
| 1 | GB-001 (ENG-001) | Critical | `python3 -I ../engine/t02_history_quote.py`; `../engine/t03_flips.py` | **yes** | Byte-identical to t02.out / t03.out. "rare: BUY 200 @<= 570c … resale 900 … ROI 635%"; `days_of_history 6 median_30d 900`. Code re-read: `history.py:238` `len(series)` vs `vals30`; `quote.py:223`; `engine.py:104,130-135`. |
| 2 | GB-017 (ENG-002) | Medium | t03 (b) | yes | "ACCEPTED with row confidence 0.193 … the gate used 0.45"; `engine.py:134` passes `a.confidence`. |
| 3 | GB-028/029/057/061/064/065 (ENG-005/003/007/006/010/011) | Med/Low | `../engine/t08_misc.py` | yes | identical to t08.out |
| 4 | GB-027 (ENG-004) | Medium | `../engine/t09_worth.py` | yes | identical to t09.out |
| 5 | GB-002 (ADD-509) | High | `python3 ../addonui/run.py ../addonui/r09_next_key_on_tabs.lua` | **yes** | "page on screen: TabAuctions … Next action key ran: postNext / the button itself ran: queryOwned". Code: `Selling.lua:830-837` uses `A.currentTab()`, not the shown page. |
| 6 | GB-003 (ADD-511) | High | `../addonui/run.py …/r11_refused_search_want.lua` | **yes** | "target is still 2589 want now 10 \| bar status: nil"; "Buy would buy: 50x … (every unit under the max)" |
| 7 | GB-005 (ADD-512) | Medium | r12 | yes | "target want: nil \| Buy would buy: 500x" |
| 8 | GB-046 (ADD-501) | Medium | r01 | yes | `Shell.lua:541: attempt to index a nil value (local 'nav')` |
| 9 | GB-045 (ADD-503) | Medium | r03 | yes | offset 15 → 0 after an AH result and after a minute |
| 10 | GB-071 (ADD-516) | Low | r13 | yes | "Linen Cloth was never searched" |
| 11 | GB-004 (APP-003) | High | `node v_app003_cart_wipe.js` (Playwright, server on 8873, synthetic DB) | **yes** | before [Linen, Wool] → after one "+ Cart": [Copper Ore] |
| 12 | GB-004 (INT-001) | High | `python3 -I v_cart_race.py` (App.dispatch) | **yes** | in-game key `g1795600000772` deleted and sent to the game as cartDone |
| 13 | GB-036 (APP-001) | Medium | `bash v_app001_cart_variant.sh` | yes | `client id = NaN JSON = {"id":null}`; POST saved 0 (also wiped the 1 existing line: GB-004) |
| 14 | GB-038 (APP-005) | Medium | `bash v_app005_portfolio.sh` | yes | After changing the market id to the sample DB's `forever.us.pvp.horde`: "open_value_live 83000 … Unrealized = -93000" |
| 15 | GB-067 (APP-012) | Low | `node v_app_money_roundtrip.js` | yes | identical (123456 → 123000) |
| 16 | GB-025, GB-021, GB-076 (INT-002/005/010) | Med/Low | `python3 -I ../integration/scenarios.py` | yes | q stays 5 after the game says 40; 2 rows for one sale; level 60 → 52 |
| 17 | GB-030 (INT-007) | Medium | `../integration/vendor_units.py` | yes | 10 (per purchase of 200) vs 1 per unit |
| 18 | GB-080 (INT-014) | Low | `../integration/nonfinite.py` | yes | `-inf … attempt to perform arithmetic on a nil value (global 'inf')` |
| 19 | GB-006 (INT-003) | Medium | `python3 ../integration/run_lua.py …/t_cartbought.lua` | yes | "left to buy of cA = 20 (15 already bought)" |
| 20 | GB-032 (INT-009 / ADD-001) | Medium | `run_lua.py t_bounds_ack2.lua`; `../addoncore/run.py t02_bounds_ack_table.lua --evidence` | yes | format-2 ack: items removed 0; 25000 of 25000 left (identical to t02.out). Code: `Bounds.lua:23` `type(ack) ~= "number"`. Note: t02 needs `--evidence` (without it the stub data file has no `t=`; the report did not say so). |
| 21 | GB-013 (ADD-002 / INT-004) | Medium | `t_mail_dupes.lua`; `t03_mail_k_collect.lua` | yes | "visit 2: recorded 0 (expected 1)". Output differs only in `pairs()` order. |
| 22 | GB-014 (INT-006) | Medium | `t_streak_boundary.lua` | yes | "ns.expireStreak = 0" |
| 23 | GB-015 (ADD-003) | Medium (POTENTIAL) | `t06_commodity_mixed_row.lua` | yes (mock) | identical; the Forever grouping is still UNVERIFIED (C-24) |
| 24 | GB-007 (DB-001) | High | `python3 -I db/repro_fingerprint.py` ×3 | **yes** | 3 processes give 3 fingerprints: `80c37b…`, `2a7412…`, `af2841…` |
| 25 | GB-012 (DB-003) | Medium | `db/repro_rekey_interrupt.py` | yes | "price_daily rows for canonical key '2589': 0" |
| 26 | GB-044 (DB-005) | Medium | `db/repro_watchdog.py` | yes | the waiting victim thread is reported as the holder |
| 27 | GB-024 (DB-007) | Medium | `db/repro_fkcheck_migration.py` | yes | IntegrityError on starts 1 and 2 |
| 28 | GB-110 (PERF-008) | Low | `db/repro_cache_race.py` | yes | 223 "OrderedDict mutated during iteration" (250 in the original run) |
| 29 | GB-094 (DB-011) | Low | `db/repro_stamp.py` | **not completed** | It is a multi-step driver (`<db> <step>`) whose step sequence is not documented in 06; I didn't reconstruct it. Code-level claim not contradicted. |
| 30 | GB-019 (PERF-001) | High | `python3 -I ../dbperf/bench_inventory.py` | **yes** | 30 snapshots: intel query 11,647 ms (12,864 ms originally). Code re-read: `intel.py:104-106` is the benchmarked SQL verbatim. The only DELETE of `inventory_snapshot` is `importer.py:923`, for an emptied location. |
| 31 | GB-011 (EDGE-001) | High | `python3 edge/e05_clock_jump.py` | **yes** | "removed_old: 6 left: 0"; "SKIPPED (thinks it ran less than an hour ago)"; "maybe_daily after correction: None"; "before_migrate would treat it as fresh: True" |
| 32 | GB-016 (EDGE-004) | Medium | `edge/e03_sv_fuzz.py` | yes, **count corrected** | **26/73** shapes abort the whole import (09 says 30; its own e03.out also has 26 FAIL lines; the other 4 failures are per-scan and isolated). Corrected in 10. |
| 33 | GB-074 (EDGE-008) | Low | `edge/e04_future_state.py` | yes | identical |
| 34 | GB-026, GB-100 (EDGE-009/011) | Low | `edge/e12_cart_full_and_dst.py` | yes | "cart full (100 lines)"; dashboard hour 14 vs in-game 13 |
| 35 | GB-075, GB-102 (EDGE-010/014) | Low | `edge/e14_tabreq_accounts_and_inode.py` | yes | 20 of A's requests stay queued; "no such table: user_setting" after re-create |
| 36 | GB-008/009 (EDGE-003/002) | Medium | `edge/e07_backup_interrupt.py` | **not completed** | It needs a privileged tmpfs `mount` ("mount point does not exist"); I didn't run privileged mounts. Code read for GB-008: `backup.py:154-169` deletes before the copy at 180. Not contradicted. |
| 37 | GB-041 (SEC-001) | Medium | `bash sec/main_encoded_get.sh` (my server); `python3 -I sec/remote_bypass.py` | yes | `/api/%70rofile` 200 vs `/api/profile` 403; `/api/%61pp-update` 200 on the remote view |
| 38 | GB-104 (SEC-005) | Low | `sec/perms_check.py` | yes | backup 0o644, dir 0o755, DB 0o600 |
| 39 | GB-105 (SEC-006) | Low | `sec/remote_fdleak.py` | yes | fds 8 → 141 after 1000 requests |
| 40 | GB-171 (SVC-001) | Medium | `python3 gap/r01_scorecard_crash.py` | yes | `services.py:2774 … TypeError` (code re-read: `hi` NULL when no rows in `day>d0 AND day<=d0+h`, guard checks only `at_h`) |
| 41 | GB-114 (SVC-006) | Low | `gap/r02_item_names_digits.py` | yes | `'²' -> ValueError`; 30 digits → OverflowError |
| 42 | GB-180 (SVC-005) | Low | `gap/r03_guide_link_ids.py` | yes | "long ids equal: True" |
| 43 | GB-184 (SVC-003/004) | Low | `gap/r04_memo_keys.py` | yes | 3 memo keys for one flips result; page-call crafting 0 entries |
| 44 | GB-170 (SVC-002) | Medium | `gap/r05_my_auctions_ended.py` | yes | "status: active … seen h ago: 120 undercut: True" |
| 45 | GB-178, GB-114 (SVC-007/010) | Low | `gap/r06_misc.py` | yes | "my_items table value: None"; "capital_plan('yolo') -> KeyError" |
| 46 | GB-167 (GAP-001) | Medium | `gap/g01_cart_recheck.py` | yes | "flags=['stale', 'moved_down'] buy_now=10000 profit_now=4750". Code: `cartcheck.py:113` stores `p["value"] or q.value or p["last"]`; `:175` compares `p["value"] or p["last"]`. |
| 47 | GB-169 (GAP-002) | Medium (POTENTIAL) | `gap/g02_ingame_hit.py` | yes | score 26.5 (files) vs 11.5, `unscored: ['hit_rating']` |
| 48 | GB-168 (GAP-003) | Medium | `gap/g05_grounding.py` | yes | only `15g` marked `[unverified]`. Code: `advisor.py:248` `copper % 10000 == 0 and abs(n - copper) < 10000`. |
| 49 | GB-182 (GAP-007) | Low | `gap/g08_guides.py` | yes | "1,200 gold/hr → 2000000" (200g) |
| 50 | GB-183 (GAP-004) | Low | `gap/g06_craft_rebuilds.py` | yes | 6 crafting() calls when over budget (2 within) |
| 51 | GB-189 (GAP-013) | Info | `gap/g03_memsize.py` | yes | approx 1,282 vs json 1,000,651 |
| 52 | **GB-172 (TEST-Q-001)** | High | `gh run list -R jjansendev/forever-gold-intelligence --limit 10`; `gh run view 46193603242 --log-failed`; `gh run view 46167638960` | **yes, in the real CI** | Every one of the last 12 "Tests" runs on main **failed**, including run 46193603242 at exactly f739b56. The log: `core/tests/test_migrations.py:63: AssertionError: assert 1 >= 30`. The Windows nightly 46167638960 (2026-11-28, first one after the gate was added) failed on the same test, and its `build` job was skipped. The 7 earlier Windows builds that succeeded predate the gate (f3fc431). Classification raised to CONFIRMED. The same logs show a further defect, GB-173 (VER-001; §2.4). Log saved: `gh_46193603242_failed.log`. |
| — | Full suites | — | `pytest -q -p no:cacheprovider core/tests` (from src, env isolated); `python3 tools/luarun.py` | — | **1064 passed, 2 skipped** (141 s). GB-052's flaky test passed this time, consistent with "1 in 3". luarun: Lua 5.4 + 5.1 emulation, **232 passed, 0 failed**. Logs: `pytest_full.log`, `luarun.log`. |

**Result:** 52 tried, **50 reproduced**, 2 not completed (harness limits, not contradicted), **0 contradicted**. All 9 Critical/High defects were reproduced or confirmed from real CI logs: GB-001, 002, 003, 004, 007, 011, 019, 172, 173. One count was corrected (GB-016: 26/73, not 30/73).

### 2.2 Code-analysis claims re-read at file:line (30 checked, 29 agree, 1 reclassified)

| GB | Claim | Re-read at | Verdict |
|---|---|---|---|
| GB-018 | Shopping List page saves localStorage to the server on open | `app.js:3659` `store.get`, `:3670-3672` `paintList → saveServer`, `:3714` `paintList()` on render; `server.py:1757-1766` replaces | agree |
| GB-055 | Sniper threshold `profit * lot`, lot = min(totalQuantity, 100) | `Sniper.lua:31-35,109-110`, rows from browse results (`readList`, `minPrice`) | code agrees, but the defect depends on `BrowseResultInfo.totalQuantity` spanning several prices on Forever. That is not proven by code, docs or evidence → **CONFIRMED → HIGH CONFIDENCE**, in-client check V-01 |
| GB-069 | `houseOf` falls back to 'horde' | `app.js:1908-1911` `: "horde"` | agree |
| GB-082 | Mail name index goes stale | `Mail.lua:24-33` rebuilt only on "NAMES"; `Scanner.lua:180-182` and `Collectors.lua:24-27` add names without emitting it (only `Collectors.lua:52` emits) | agree |
| GB-084 | World positions stop silently at the cap | `World.lua:60` `if ns.positionCount >= MAX_POINTS then return end` | agree |
| GB-087 | ADDON_LOADED hard-codes 'GoldIntel' | `Data.lua:22-23`, `Bounds.lua:84-85` | agree |
| GB-095 | Leveling `held` not filtered by character | `services.py:2300-2307` (no `character_id` in the SQL) | agree |
| GB-098 | Piecemeal commits | `app_repo.py:46-49` `set_setting` commits itself; `server.py:880-886` set_setting + UPDATE; `:1318-1325` test_notify with no lock | agree |
| GB-106 | Global pairing limit | `remote.py:44` `ALL_PER_MIN = 30`; `:110` global check | agree |
| GB-108 | `startswith("http://localhost")` | `importer.py:1181` (accepts `http://localhost.evil.example`) | agree |
| GB-111 | Memo key uses MAX(batch_id) over every ingest_batch | `services.py:97-100` | agree |
| GB-115 | Polls never stop when unreachable | `app.js:3396`, `:3433` (`if (!d …) poll()`) | agree |
| GB-117 | Dead `|| true` filter | `app.js:2051` | agree |
| GB-122 | flip_strategy read, never writable | `alerts.py:61`, `services.py:2596`; not in `server.py:1108-1111` SETTINGS; no writer in `app.js` | agree |
| GB-125 | quickScanBlocked never read | the only reference is the write at `AHPanel.lua:380` | agree |
| GB-053 | .dockerignore excludes addon, Dockerfile copies the TOC | `.dockerignore:9` `addon`, `Dockerfile:14`. No Docker daemon (`/var/run/docker.sock` missing), so not built | agree; stays HIGH CONFIDENCE |
| GB-019 | Snapshots never pruned | see 2.1 #30 | agree |
| GB-032 | ackTime expects a number | `Bounds.lua:19-26` | agree |
| GB-001 / GB-017 | see 2.1 #1–2 | | agree |
| GB-171 (SVC-001) | NULL `hi` | `services.py:2765-2774` | agree |
| GB-170 (SVC-011 part) | time_left as of seen_at | `services.py:603` | agree |
| GB-174 (SVC-008) | swing profit without deposit | `services.py:496` `profit = round(exp_sell*(1-cut)*units - cost)` | agree |
| GB-177 (GAP-005) | stock capped to 0 with no holding | `tracker.py:186-191` | agree |
| GB-181 (GAP-006) | quota before filter | `upgrades.py:465-473` | agree |
| GB-098 (GAP-010 part) | recheck writes outside `_user_write` | `server.py:1749-1751` | agree |
| GB-190 (GAP-014) | upsert omits url/date/source/kind | `guides/service.py:83-86` | agree |
| GB-191 (GAP-015) | comment says "say so", code floors silently | `parsers.py:84-89` | agree |
| GB-167 (GAP-001) | see 2.1 #46 | `cartcheck.py:109-114,170-183` | agree |
| GB-168 (GAP-003) | see 2.1 #48 | `advisor.py:228-251` | agree |
| GB-045 / GB-130 | both are the SetRows reset | `Tabs.lua:437-441`; `TabAuctions.lua:127-131`; `TabIntel.lua:165-171` | agree, **merged** (§3) |

### 2.3 Classification changes in the master register

| GB | From → to | Evidence |
|---|---|---|
| GB-172 (TEST-Q-001) | HIGH CONFIDENCE → **CONFIRMED** | real CI logs (2.1 #52) |
| GB-055 (ADD-019) | CONFIRMED → **HIGH CONFIDENCE** | depends on an unproven Forever payload (2.2) |
| GB-016 (EDGE-004) | stays CONFIRMED; **count 30/73 → 26/73** | 2.1 #32 |
| GB-130 | retired, **merged into GB-045** | 2.2, §3 |

No severity was changed on existing rows. I found no reproduction that failed to show the reported behaviour.

### 2.4 New defect found during verification

**GB-173 (VER-001) · High · CONFIRMED (real GitHub Actions logs): the tab-section test harness is incompatible with real Lua 5.1, so 11 tests fail in every CI run.**
- **Location:** `tools/addon_test/tabharness.lua:41`, `local fn = assert(load(SCRIPT, "script"))()`. In Lua 5.1, `load` takes a function; `loadstring` takes a string. The repo's own `compat51.lua:23` says so.
- **Why only CI fails:** CI sets `GOLDINTEL_REQUIRE_LUA51=1` and installs `liblua5.1-0`, and `tools/luarun.py:29-36` prefers 5.1. Locally (Lua 5.4 + emulation) the same tests pass.
- **Evidence:** runs 46193603242 (at f739b56) and 46194998979. Each Python version has 12 failures: `tabharness.lua:48: bad argument #1 to 'load' (function expected, got string)` in `test_auctions_section` (2), `test_crafting_section` (1), `test_deals_section` (5), `test_ingame_sections` (1) and `test_intel_section` (2), plus GB-172.
- **Impact:** with GB-172, the "Tests" workflow cannot go green. Fixing the shallow clone alone still leaves 11 failures, and the Windows release gate (`needs: [tests]`, reusing ci.yml) stays blocked. The tab tests have therefore never passed on WoW's Lua version.
- **Suggested fix:** use `(loadstring or load)(SCRIPT, "script")` in the harness.
- **Positive side-finding from the same logs:** inside `test_addon_lua.py`, the addon's own suite ran on **real Lua 5.1.5** in CI: "addon tests: 232 passed, 0 failed" (252 on the later commit). That closes much of the "only Lua 5.4 emulation" gap for the addon code itself.

## 3. Duplicate check across the whole register (Task 3)

Method: `work/verify/scripts/dupcheck.py`, run over all 166 pre-existing rows. It flags pairs whose cited file:line ranges overlap (±3 lines) or whose titles are more than 55 % similar (difflib). Output: `dup_pass1.txt`, 84 candidate pairs. I reviewed every pair:
- **1 merged.** GB-130 (ADD-508) → GB-045 (ADD-503). The defect is in one line, `Tabs.lua:440` (`if not same then self.offset = 0`), and one fix in `SetRows` covers both callers.
- **83 kept separate.** Their overlap is a shared helper or file region with different mechanisms and fixes. Examples:
  - backup.py: GB-007, 008, 009, 010, 011, 093, 104, 112.
  - cart: GB-004, 006, 025, 026, 036, 070.
  - GB-003 / GB-005: both reach the nil-quantity buy plan at `Selling.lua:602-605`, from different triggers.
  - GB-057 / GB-058, GB-101 / GB-107, GB-020 / GB-022 / GB-118: already justified in 10 §1.2.

The 26 new rows were checked against all 166 old ones, and against each other, by the same method plus reading:
- 6 merged into old ids and 2 merged into each other (§1).
- GAP-004 (GB-183), SVC-003 (GB-184) and GAP-013 (GB-189) relate to GB-047 but are different code with different fixes, so they stay separate and are cross-referenced.

**Register after the check: 191 canonical defects, no known remaining duplicates.**

## 4. Final completeness verification — questions 1–14

| # | Question | Answer | Evidence |
|---|---|---|---|
| 1 | Every relevant directory inspected? | **Yes.** All 38 directories in `git ls-files` have rows, and every directory has at least one file inspected in full. | AUDIT_PROGRESS (343 rows = `git ls-files \| wc -l`); matrix §5 |
| 2 | Every relevant file inspected? | **Yes after 16** (gaplast read the last 8 files in full: 226 inspected in full + 117 test files run with assertions reviewed = 343; §8). Before 16: **Almost.** 343/343 files have a status, with **0 never inspected** (34 before 13/14) and **0 excluded**. The 3 earlier exclusions were inspected by 14: budget.py, blizzard.py, app.css. Still short of full: **4 source files partly read** (`market/hours.py`, `market/shrinkage.py`, `market/watch.py`, `data-repo/recipes.py`); **4 files only executed** (`core/tests/conftest.py`, `farming_fixture.py`, `ingame_harness.py`, `tools/make_perf_db.py`). 117 test files had their assertions scanned and read where relevant, not line by line. "Inspected" is self-reported by each agent; I spot-checked it through 30 code re-reads (§2.2), not file by file. | AUDIT_PROGRESS coverage summary |
| 3 | Workflows traced? | **Yes, for the main ones:** 03 §4 (major workflows), 04 §1 (pathway map: game → SV → importer → DB → data file → game), 09 §3 (scenario matrix), 13 (every services.py function traced to its route, advisor tool or in-game section). In-client steps are mock-only. | 03, 04, 09, 13 |
| 4 | Event handlers reviewed? | **Yes in code, mock-only at runtime.** 02a has the event table (every `ns.on` / `RegisterEvent`); inventory checked bus/TOC wiring. Event *order* and payloads on Forever are UNVERIFIED (e.g. GB-033 `/reload` at the AH, GB-086 pre-login handlers). | 02a §Event table; 01 wiring scans |
| 5 | Shared contracts compared? | **Yes.** 04 §2 has every shared SV / data-file field. Reproductions run with the real evidence file: the format-2 ack (GB-032), cartBought (GB-006), vendor units (GB-030), names (GB-031). The data-repo ↔ core parity has a test. | 04 §2; `work/integration/` |
| 6 | DB operations inspected? | **Yes.** 06 covers schema, migrations, writer queue, backup, maintenance and EXPLAIN QUERY PLAN of the hot statements; dbperf grep-audited every SQL statement in the code. 13/14 added services.py and the gap modules. | 06; AUDIT_PROGRESS |
| 7 | Calculations verified? | **Yes, on crafted inputs.** 05 §1 formula inventory, with reproductions t01–t09 (I re-ran t02, t03, t08, t09: identical). Real-data prevalence could not be measured: the only DB copy has 2 days of history. | 05; §2.1 |
| 8 | UI components investigated? | **Yes.** Addon: 02b per-frame / per-tab checklist (mock client) and a screenshot review. Dashboard: 32/32 routes in the Playwright smoke (03 §3), with 4 pages "unable to verify" for lack of data. No in-client rendering. | 02b, 03 |
| 9 | Tests executed? | **Yes.** pytest 1064 passed / 2 skipped (my run; 11's run had 1 flaky failure), luarun 232/232, ruff/mypy/lua_lint (11), plus the **real CI history**: every Tests run red (GB-172, GB-173), and the addon suite passing on real Lua 5.1.5. | §2.1; 11 §1 |
| 10 | Edge cases covered? | **Yes, for the brief's list:** 09 §3 (clock jumps, poison records, two instances, interrupted backups, DST, cart full, multi-account), the fuzz of 73 SV shapes, non-finite values. | 09 |
| 11 | Integration failure scenarios examined? | **Yes:** partial / half-written SV (GB-077, GB-040), unusable data file (GB-006), stale page vs importer (GB-004), refused AH requests (GB-003, GB-071), restart / update paths (GB-020, GB-022, GB-009). Network-source failures (Blizzard API, data repo, Everloot) only by code and existing tests. | 04, 09 |
| 12 | Confidence levels assigned? | **Yes, every one of the 191 rows** has CONFIRMED / HIGH CONFIDENCE / POTENTIAL / UNVERIFIED with its evidence type. My sample found 1 over-classification (GB-055) and 1 under-classification (GB-172). | 10 §2, §3 |
| 13 | Duplicates checked? | **Yes:** 10 §1.1 (14 merges), 10 §1.3 (8 merges of 13/14 items plus GB-130), and §3 here (an automated scan of all pairs plus a manual review). | 10; `dup_pass1.txt` |
| 14 | Unverified areas documented? | **Yes:** §6 below, 02 §7/§8.1, 05 §3, 07 App. C, 09 §5 (in-client checks), 11 §6–7. The new checks V-01 and V-02 were added. | as listed |

## 5. Coverage matrix

Rows are directory × subsystem (the "Component" column of AUDIT_PROGRESS) × file category. Columns give the inspection status, then how many files had tests or reproductions run, then how many have at least one finding. "Inspected fully" is the agents' own status, after merging (§4 Q2). Generated by `work/verify/scripts/coverage_matrix.py` from AUDIT_PROGRESS.

| Directory | Subsystem | Category | Files | Inspected fully | Tests run + assertions reviewed | Partially | Executed only | Excluded | Never | Files with tests/repros run | Files with findings |
|---|---|---|---|---|---|---|---|---|---|---|---|
| `.github/workflows` | CI | build | 2 | 2 | 0 | 0 | 0 | 0 | 0 | 1 | 2 |
| `/` | Hosted mode | build | 1 | 1 | 0 | 0 | 0 | 0 | 0 | 0 | 1 |
| `/` | Hosted mode | config | 2 | 2 | 0 | 0 | 0 | 0 | 0 | 0 | 2 |
| `/` | Mac packaging | build | 1 | 1 | 0 | 0 | 0 | 0 | 0 | 1 | 1 |
| `/` | Repo config | config | 3 | 3 | 0 | 0 | 0 | 0 | 0 | 2 | 2 |
| `/` | Repo config | docs | 1 | 1 | 0 | 0 | 0 | 0 | 0 | 1 | 0 |
| `addon/GoldIntel` | Addon | config | 1 | 1 | 0 | 0 | 0 | 0 | 0 | 1 | 1 |
| `addon/GoldIntel` | Addon | docs | 1 | 1 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| `addon/GoldIntel` | Addon | source | 32 | 32 | 0 | 0 | 0 | 0 | 0 | 31 | 29 |
| `core` | Repo config | config | 2 | 2 | 0 | 0 | 0 | 0 | 0 | 2 | 0 |
| `core/goldintel` | Companion core | source | 28 | 28 | 0 | 0 | 0 | 0 | 0 | 28 | 19 |
| `core/goldintel/advisor` | Advisor (LLM) | source | 3 | 3 | 0 | 0 | 0 | 0 | 0 | 3 | 1 |
| `core/goldintel/api` | Companion API | source | 5 | 5 | 0 | 0 | 0 | 0 | 0 | 5 | 4 |
| `core/goldintel/companion` | Companion integration | source | 6 | 6 | 0 | 0 | 0 | 0 | 0 | 6 | 4 |
| `core/goldintel/companion/ingame` | Companion integration | source | 5 | 5 | 0 | 0 | 0 | 0 | 0 | 5 | 4 |
| `core/goldintel/crafting` | Engine: crafting | source | 12 | 12 | 0 | 0 | 0 | 0 | 0 | 12 | 5 |
| `core/goldintel/data` | Bundled data | assets | 2 | 2 | 0 | 0 | 0 | 0 | 0 | 2 | 0 |
| `core/goldintel/db` | Database | source | 4 | 4 | 0 | 0 | 0 | 0 | 0 | 4 | 3 |
| `core/goldintel/farming` | Engine: farming | source | 4 | 4 | 0 | 0 | 0 | 0 | 0 | 4 | 2 |
| `core/goldintel/flipping` | Engine: flipping | source | 6 | 6 | 0 | 0 | 0 | 0 | 0 | 6 | 4 |
| `core/goldintel/gear` | Engine: gear | source | 4 | 4 | 0 | 0 | 0 | 0 | 0 | 4 | 3 |
| `core/goldintel/guides` | Guides | assets | 1 | 1 | 0 | 0 | 0 | 0 | 0 | 1 | 0 |
| `core/goldintel/guides` | Guides | source | 2 | 2 | 0 | 0 | 0 | 0 | 0 | 2 | 1 |
| `core/goldintel/ingest` | Ingest | source | 4 | 4 | 0 | 0 | 0 | 0 | 0 | 4 | 3 |
| `core/goldintel/ledger` | Engine: ledger | source | 2 | 2 | 0 | 0 | 0 | 0 | 0 | 2 | 1 |
| `core/goldintel/market` | Engine: market | source | 19 | 19 (16 before 16) | 0 | 0 (3) | 0 | 0 | 0 | 19 | 15 (14) |
| `core/goldintel/sources` | External sources | source | 12 | 12 | 0 | 0 | 0 | 0 | 0 | 12 | 9 |
| `core/tests` | Python tests | tests | 94 | 10 (7) | 84 | 0 | 0 (3) | 0 | 0 | 94 | 17 (15) |
| `core/tests/fixtures` | Python tests | tests | 1 | 1 | 0 | 0 | 0 | 0 | 0 | 1 | 0 |
| `data-repo` | Data-repo pipeline | config | 1 | 1 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| `data-repo` | Data-repo pipeline | docs | 1 | 1 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| `data-repo` | Data-repo pipeline | source | 3 | 3 (2) | 0 | 0 (1) | 0 | 0 | 0 | 3 | 3 (2) |
| `data-repo/.github/workflows` | Data-repo pipeline | build | 1 | 1 | 0 | 0 | 0 | 0 | 0 | 0 | 1 |
| `docs` | Docs | docs | 14 | 14 | 0 | 0 | 0 | 0 | 0 | 14 | 0 |
| `macos` | Mac packaging | assets | 1 | 1 | 0 | 0 | 0 | 0 | 0 | 1 | 0 |
| `macos` | Mac packaging | build | 3 | 3 | 0 | 0 | 0 | 0 | 0 | 0 | 2 |
| `macos` | Mac packaging | source | 1 | 1 | 0 | 0 | 0 | 0 | 0 | 0 | 1 |
| `tools` | Dev tooling | source | 11 | 11 (10) | 0 | 0 | 0 (1) | 0 | 0 | 11 | 3 (2) |
| `tools/addon_test` | Lua tests | tests | 37 | 4 | 33 | 0 | 0 | 0 | 0 | 37 | 4 |
| `tools/addon_test/tabs` | Lua tests | tests | 1 | 1 | 0 | 0 | 0 | 0 | 0 | 1 | 0 |
| `web` | Web dashboard | source | 3 | 3 | 0 | 0 | 0 | 0 | 0 | 2 | 1 |
| `windows` | Windows packaging | assets | 1 | 1 | 0 | 0 | 0 | 0 | 0 | 1 | 0 |
| `windows` | Windows packaging | build | 4 | 4 | 0 | 0 | 0 | 0 | 0 | 0 | 2 |
| `windows` | Windows packaging | source | 1 | 1 | 0 | 0 | 0 | 0 | 0 | 0 | 1 |
| **all** | | | **343** | **226** (218) | **117** | **0** (4) | **0** (4) | **0** | **0** | **323** | **151** (146) |

| Category | Files | inspected | tests: run + assertions reviewed | partially | executed | excluded | gap |
|---|---|---|---|---|---|---|---|
| source | 167 | 167 (162) | 0 | 0 (4) | 0 (1) | 0 | 0 |
| tests | 133 | 16 (13) | 117 | 0 | 0 (3) | 0 | 0 |
| config | 9 | 9 | 0 | 0 | 0 | 0 | 0 |
| build | 12 | 12 | 0 | 0 | 0 | 0 | 0 |
| docs | 17 | 17 | 0 | 0 | 0 | 0 | 0 |
| assets | 5 | 5 | 0 | 0 | 0 | 0 | 0 |

**Not fully covered, by name:** `market/hours.py`, `market/shrinkage.py`, `market/watch.py`, and `data-repo/recipes.py` (partly read); `core/tests/conftest.py`, `core/tests/farming_fixture.py`, `core/tests/ingame_harness.py`, and `tools/make_perf_db.py` (executed, never read as code). **After 16: none** — all 8 were read in full by gaplast (§8).

### 5.1 Areas that could not be tested, and why

| Area | Why not | What it leaves open | Mitigation |
|---|---|---|---|
| **In-client WoW behaviour** (Forever 1.60.1, Interface 16001) | No client in this environment. Everything ran on `tools/addon_test/mock_wow.lua`. | Payloads and event order: C-01 durations, C-24 commodity grouping, `GetItemInfoInstant`, throttle events, `ERR_AUCTION_SOLD_S`, hardware-event / protected-call rules (C-02/03/05/07), `/reload` event order, browse `totalQuantity` (V-01), `GetItemStats` rating keys (V-02). 23 POTENTIAL and 4 UNVERIFIED rows hinge mostly on these. | In-client check lists: 02 §7 / §8.1, 05 §3, 07 App. C, 09 §5, `docs/RELEASE_CHECKLIST.md` |
| **The user's SavedVariables (WTF)** | Access denied (RULES.md) | Real SV shapes; the two account keys (INT-018); whether poison records (GB-016) exist in the real file | Only the app's last `GoldIntelData.lua` and the logs were available |
| **Representative database** | `/tmp/dv2.db` has 2 days of Blizzard data and no characters, recipes, mail or ledger. I used a 3 MB synthetic DB. | How common history-dependent defects are (GB-001, GB-017, GB-059); crafting, shuffles, disenchant and upgrades pages on real data; real-size performance beyond what 08 measured | Crafted inputs and synthetic DBs; 08's measurements on the 4.5 GB-scale copy |
| **Docker** | No Docker daemon (`/var/run/docker.sock` missing) | GB-053 not built (stays HIGH CONFIDENCE) | Code reading |
| **macOS runtime** | Linux container | osascript notifications (GB-107), Keychain, launchd, WKWebView start race (GB-119), `start-mac.command` on a real Mac | Code reading; the user's Mac logs |
| **Windows runtime** | Linux container | Installer, PowerShell toasts (GB-101), `os.replace` over open files, service mode. The real Windows CI build has been blocked since the gate (GB-172/173), so no recent Windows build exists either. | Code reading; CI history |
| **Real Lua 5.1** | Not installable here without network | Locally only the 5.4 emulation ran. **Partly closed:** the CI logs show the addon suite passing on real 5.1.5, and the tab harness failing (GB-173). The tab-section tests have never passed on 5.1. | `gh run view --log-failed` |
| **Network-dependent paths** | RULES.md forbids network beyond the test suite | Blizzard API sync, own-house sync (GB-179), data-repo hub sync, Everloot, auctionhouse.fyi backfill, QuestDB, guide feed, app self-update (git fetch / installer download), LLM providers (GB-168 only through offline grounding functions), Discord webhooks (GB-153) | Code reading and the existing tests with stubs |
| **CI runs** | Read-only `gh` was allowed and done | Can't re-run CI, nor run on a fixed branch. GB-052's flake rate in CI is unknown: it didn't appear in the 2 failed-run logs I read. | Real run history (§2.1 #52) |
| **Destructive / privileged scenarios** | Not run: kill -9 during a migration; tmpfs disk-full (e07 needs `mount`); git self-update and rollback | GB-008/009 rest on 09's own run and the code | — |
| **Main @ 1ee9d57** | Read-only by instruction | The post-snapshot fixes and their new tests (`test_owned_unit.py`, `test_owned_merge.lua`, `test_uiresize.lua`) were checked by reading only. The real CI ran them: run 46194998979 at 1ee9d57 shows 12 failures, all GB-172/173, so the new tests passed there. | CI log |

---

## 6. FINAL OUTPUT

### 6.1 Files
- **Total in the snapshot: 343** (`git ls-files`; one AUDIT_PROGRESS row each).
- **Inspected in full: 218** → **226 after 16** (gaplast read the 8 files below in full; §8).
- **Test files run, with assertions scanned and read where relevant: 117.**
- **Partly read: 4** → **0 after 16** (`market/hours.py`, `market/shrinkage.py`, `market/watch.py`, `data-repo/recipes.py`).
- **Executed only, never read as code: 4** → **0 after 16** (`core/tests/conftest.py`, `core/tests/farming_fixture.py`, `core/tests/ingame_harness.py`, `tools/make_perf_db.py`).
- **Excluded: 0.** The three earlier exclusions were overturned when 14 inspected the files:
  - `crafting/budget.py`: the reason "covered by audit2 and tests" didn't hold; it gave GAP-012.
  - `sources/blizzard.py`: the reason "out of integration's scope" didn't hold; it gave GAP-008.
  - `web/app.css`: style only. The reason held; 14 inspected it anyway (selector cross-check, no defect).
- **Never inspected: 0** (34 before 13/14).

### 6.2 Bugs (canonical, 10_MASTER_BUG_REGISTER.md)

| | Count |
|---|---|
| **Total canonical defects** | **191** (GB-001 … GB-192; GB-130 retired into GB-045) → **200 after 16** (GB-193 … GB-201) |
| Critical / High / Medium / Low / Info | 1 / 8 / 51 / 99 / 32 → **1 / 8 / 53 / 102 / 36** |
| **CONFIRMED** | **152** → **160** (reproduction run, conclusive code analysis, log/screenshot evidence or real CI logs) |
| **HIGH CONFIDENCE** | **12** → **13** |
| **POTENTIAL** | **23** |
| **UNVERIFIED** | **4** |
| Observations without an id (not defects) | 7 (10 §4) |
| Raw findings behind them | 186 (01–11) + 34 (13, 14) + 1 (verify) = 221 = 191 canonical + 23 merged as duplicates/aliases (14 by consolidate, 8 from 13/14, GB-130) + 7 observations; **after 16: + 9 (LAST-001 … 009) = 230 = 200 canonical + 23 + 7** |

### 6.3 Critical and High (9)

| GB | ID | Sev | Defect | Verification |
|---|---|---|---|---|
| GB-001 | ENG-001 | **Critical** | Flip engine accepts a 30-day median resting on 1 day, using a 60-day count; volatility None passes. One 900c print over 100c history → "buy 200 at ≤570c". | re-run, identical |
| GB-002 | ADD-509 | High | "Next action" key runs the hidden AH page's action | re-run |
| GB-003 | ADD-511 | High | A refused search overwrites the previous target's buy quantity (nil = every unit) | re-run |
| GB-004 | APP-003 + INT-001 | High | Dashboard cart save tombstones every line it doesn't hold (wipe on a failed load; in-game lines deleted) | re-run, both repros |
| GB-007 | DB-001 + APP-002 | High | Pre-migration backup fingerprint hashes function addresses → a full DB copy on every new process | re-run (3 fingerprints) |
| GB-011 | EDGE-001 | High | A clock that runs ahead deletes all raw listings, then stalls maintenance and backups | re-run |
| GB-019 | PERF-001 | High | Inventory snapshots never pruned; quadratic "latest holdings" query on every data-file build | re-run (11.6 s at 30 snapshots) |
| **GB-172** | TEST-Q-001 | High | CI shallow clone fails the historical-migration test on every run; the Windows release gate is blocked | **real CI logs** |
| **GB-173** | VER-001 | High | Tab harness `load(string)` fails on real Lua 5.1: 11 CI failures per run | **real CI logs** |

### 6.4 Major functional failures (a feature that doesn't do what it says)
- Unchanged from 00 §4, with one correction: GB-016 now reads 26 of 73 fuzzed shapes, not 30.
  - Covered there: GB-002, GB-004, GB-016, GB-018, GB-031, GB-032, GB-036, GB-037, GB-040, GB-052, GB-053, GB-118, GB-122, GB-123.
- New from 13/14 and verify:
  - **GB-172 + GB-173:** the Tests workflow can't pass, and the Windows release gate is blocked (real CI history: 12/12 recent runs red; the Windows build skipped).
  - **GB-171:** the Scorecard page crashes (500) for every signal whenever one BUY signal's item has no price in its horizon.
  - **GB-168:** the advisor's "[unverified]" safeguard lets invented round gold/silver amounts through.
  - **GB-170:** My auctions shows ended auctions as active and undercut, in the dashboard and in game.
  - **GB-180:** "Add guide link" says saved but drops the link.
  - **GB-169 (POTENTIAL):** gear upgrades ignore hit, crit and defense stats read in game.

### 6.5 Data-integrity issues
- All of 00 §5: lost or duplicated mail records, cart / request sync, history and DB, backups.
- New:
  - **GB-179:** own-house sync files EU house data under a new US provisional market.
  - **GB-190:** corrections to curated guides never reach an existing DB.
  - **GB-180:** user guide links lost.
  - **GB-177:** crafted stock dropped from open stock and cost (derived data).
  - **GB-167:** a cart re-check reports a price drop that didn't happen.

### 6.6 Security issues
- **Unchanged.** 13 and 14 added no security defect.
- Medium:
  - **GB-041:** percent-encoded paths bypass the GI-084 token check and the remote-view blocklist. Re-run: `/api/%70rofile` → 200 vs 403.
  - **GB-042:** no local authentication.
- Low/Info: GB-103 … GB-109 and GB-151 … GB-153.
- I re-ran SEC-001, SEC-005 and SEC-006 and they reproduced.
- Prior-audit items still open: GI-026, GI-101, GI-110, GI-027 (by design), GI-007 residual.

### 6.7 Performance issues
- From 00 §7: GB-019, GB-043, GB-047, GB-048, GB-049, GB-050, GB-051, GB-110 … GB-113.
- New:
  - **GB-184:** the Crafting page call is never memoised (unhashable kwargs), and one flips result is stored 3 times.
  - **GB-183:** the in-game crafting section rebuilds the 19 MB crafting result up to 3× per house.
  - **GB-188:** the budget plan silently caps at 20,000 crafts; 4.6 s with 200 recipes.
  - **GB-189:** memo size estimates can be off by orders of magnitude.
  - **GB-192:** the cross-AH memo ignores the settings epoch (UNVERIFIED).
- GI-107: deep-copy cost still open.

### 6.8 Remaining testing gaps
- Everything in §5.1: in-client behaviour, the user's SV, a representative DB, Docker, macOS, Windows, network paths, destructive scenarios, and running main's tests.
- Plus test-suite quality:
  - **GB-185:** 10+ wall-clock assertions outside the `perf` marker.
  - **GB-187:** parity and real-data tests never run in CI.
  - **TEST-Q-006:** no regression tests for GB-167, 168, 169, 177, 182, 183.
  - Tests that encode defects: GB-057, GB-125, GB-156.
  - The tab-section tests have never passed on real Lua 5.1 (GB-173).
  - The dashboard (`web/app.js`) has no automated test in CI.

### 6.9 Top 20 defects to address (re-evaluated with 13/14; money-losing and data loss first)

| # | GB | ID(s) | Sev | Why it is here |
|---|---|---|---|---|
| 1 | GB-001 | ENG-001 | Critical | Recommends buying at up to 5.7× the real price on thin history |
| 2 | GB-002 | ADD-509 | High | One key press can post, cancel or buy something not on screen |
| 3 | GB-003 | ADD-511 | High | Buy can take the wrong quantity, up to every unit under the max |
| 4 | GB-005 | ADD-512 | Medium | A Home deal click buys every listing under the price |
| 5 | GB-004 | APP-003 / INT-001 | High | Whole-cart loss and silent loss of in-game cart lines |
| 6 | GB-006 | INT-003 | Medium | Bought counters wiped, so the same line is bought twice |
| 7 | **GB-167** | GAP-001 | Medium | **New.** Re-check shows a false price drop and inflated profit on cart lines, which invites a buy |
| 8 | GB-014 | INT-006 / ADD-011 | Medium | The expiry stop rule misses expiries, so another deposit is lost |
| 9 | GB-017 | ENG-002 | Medium | Low-confidence flips pass the strategy's own threshold |
| 10 | GB-007 | DB-001 / APP-002 | High | Unplanned 4.5 GB backups push out good restore points |
| 11 | GB-011 | EDGE-001 | High | A clock jump deletes all raw listings and silently stops backups |
| 12 | GB-008 | EDGE-003 | Medium | A failed backup deletes a good one |
| 13 | GB-012 | DB-003 | Medium | An interrupted re-key loses variant price history |
| 14 | GB-013 | ADD-002 / INT-004 | Medium | Sales never recorded, so profit and calibration are undercounted |
| 15 | GB-016 | EDGE-004 / SEC-003 | Medium | One bad record stops all addon→app sync (26/73 fuzzed shapes) |
| 16 | GB-018 | APP-006 | Medium | Opening Shopping List wipes the in-game list |
| 17 | **GB-170** | SVC-002 (+SVC-011) | Medium | **New.** Ended auctions shown active and undercut, inviting needless cancel and repost (deposits); listed value inflated |
| 18 | GB-019 | PERF-001 | High | Data-file builds get slower with every login, forever |
| 19 | **GB-172** | TEST-Q-001 | High | **New.** CI can never pass, and the Windows release gate is blocked: no safety net for any fix above |
| 20 | **GB-173** | VER-001 | High | **New.** The second, independent CI blocker. Fix it with GB-172, otherwise CI stays red |

**Dropped from the previous top 20 (now 21–25):** GB-009 (EDGE-002, `.partial` orphans), GB-010 (DB-002, repeated re-key backups), GB-015 (ADD-003, POTENTIAL until C-24), GB-020 (EDGE-005, needs a second `serve` plus a pending restore). Next after those: **GB-168** (advisor grounding; only matters if an LLM is configured) and GB-171 (Scorecard crash).

### 6.10 Can the audit be considered complete?

**No, not yet.** All prompts ran, and that alone doesn't make it complete. What holds and what doesn't:

**What is complete:**
- Every one of the 343 files has an inspection status, with none never inspected and none excluded.
- All 191 defects have a classification with evidence.
- Duplicates were checked across the whole register.
- An independent re-run of 52 reproductions from every agent matched in 50 cases, with 2 not completed and **0 contradicted**. 30 code re-reads matched in 29 cases, with 1 reclassified.
- Every Critical and High defect is reproduced, or confirmed from real CI logs.

**What prevents calling it complete:**
1. ~~**4 source files only partly read** and 4 helper/tool files never read.~~ **Closed by 16 (gaplast): all 8 read in full, 9 new defects GB-193 … GB-201 (§8).** Originally: That is short of the brief's rule: "do not mark complete until every relevant source file has been inspected or explicitly excluded".
2. **Test assertions were scanned, not read line by line**, for 117 files.
3. Verification itself found a **new High defect (GB-173)** that the earlier agents missed. They had no real Lua 5.1 and no CI access. So residual undiscovered defects are likely in the areas that could not be run.
4. **No in-client verification.** 27 POTENTIAL/UNVERIFIED rows and several CONFIRMED-in-mock rows depend on Forever payloads and event order (§5.1). Until the in-client checks are done, the addon findings describe the code's behaviour under the mock, not the game's.
5. **No representative data, no user SV, no macOS / Windows / Docker runtime, no network paths.** Prevalence and platform-specific failures are unknown.
6. "Inspected" is self-reported. I sampled it (30 re-reads), and did not re-inspect files one by one.

**To close it:**
- ~~Read the 4 partial modules and the test helpers.~~ Done (16, §8).
- Run the in-client checks (02 §7/§8.1, 05 §3, 07 App. C, 09 §5, RELEASE_CHECKLIST C-01…C-24, V-01, V-02).
- Run the reproductions for the history-dependent findings against a real-history DB.
- Get one green CI run after GB-172/GB-173 are fixed (on approval).

**Not fixed — awaiting approval.** This verification changed only reports and files in `work/verify/`. No source, config, schema, dependency or test was modified. Nothing in 12_REMEDIATION_ROADMAP.md will be done without your explicit go-ahead.

## 7. Notes for the main session (memory)
Learned in this task (from the GitHub Actions history, not from memory): the project's CI "Tests" workflow on GitHub (`jjansendev/forever-gold-intelligence`) has failed on every push since at least 2026-11-28 20:36 UTC. Windows installer builds have been blocked since the release gate was added (f3fc431). This may be worth remembering for later sessions.

## 8. Update after 16_GAP_LAST (gaplast agent)

The last coverage gap named in §4 Q2 and §6.10 item 1 is closed. The gaplast agent read in full, line by line:
- the 4 partly-read source files: `market/hours.py`, `market/shrinkage.py`, `market/watch.py`, `data-repo/recipes.py`;
- the 4 executed-only helpers: `core/tests/conftest.py`, `core/tests/farming_fixture.py`, `core/tests/ingame_harness.py`, `tools/make_perf_db.py`.

The report is `16_GAP_LAST.md`, the scripts are in `work/gaplast/`, and every reproduction ran on in-memory databases with `python3 -B`.

| | Before 16 | After 16 |
|---|---|---|
| Files inspected in full | 218 | **226** |
| Test files run + assertions reviewed | 117 | 117 |
| Partly read | 4 | **0** |
| Executed only | 4 | **0** |
| Excluded / never inspected | 0 / 0 | 0 / 0 |
| Canonical defects | 191 | **200** (GB-193 … GB-201) |
| Critical / High / Medium / Low / Info | 1 / 8 / 51 / 99 / 32 | **1 / 8 / 53 / 102 / 36** |
| CONFIRMED / HIGH CONFIDENCE / POTENTIAL / UNVERIFIED | 152 / 12 / 23 / 4 | **160 / 13 / 23 / 4** |
| Raw findings | 221 | **230** |

New rows, all OPEN on main (none of the files changed after f739b56):

| GB | ID | Sev | Class | Title |
|---|---|---|---|---|
| GB-193 | LAST-002 | Medium | CONFIRMED | Dips on 5–6 days of history list a steady decline as a dip with a rebound margin. Reproduced on 136–174 of 200 noisy series; 0 at 7 days. |
| GB-194 | LAST-001 | Medium | CONFIRMED | Shortage watch sums the newest batch of every scope. An addon full scan doubles supply, and a stale scope reads as out of stock. |
| GB-195 | LAST-003 | Low | CONFIRMED | Hour-of-day sales are added twice for out-of-order snapshots by the start-up backfill. |
| GB-196 | LAST-004 | Low | CONFIRMED | Borrowed-demand house size includes today's partial day (ratio 0.891 for equal houses). |
| GB-197 | LAST-005 | Low | HIGH CONFIDENCE | recipes.py reads equip-spell amounts from a column this build lacks: 0 of 7,898 gear items have `fx`. Needs offline check D-01. |
| GB-198 | LAST-006 | Info | CONFIRMED | Hour buckets are 30–45 min off in :30/:45 time zones. |
| GB-199 | LAST-007 | Info | CONFIRMED | conftest's network guard misses module/session-fixture, stray-thread and child-process attempts. |
| GB-200 | LAST-008 | Info | CONFIRMED | farming_fixture's two snapshots reuse auction ids with new prices, so demand is fabricated. |
| GB-201 | LAST-009 | Info | CONFIRMED | make_perf_db keeps all raw Blizzard days and never prunes, so perf timings are pessimistic. |

**Top 20 (§6.9): unchanged.**
- **GB-193** is money-misleading: it shows falling items as buying chances. It was weighed against the list. It is a signal page with no buy action, and it only bites in a house's 5th and 6th day of daily history.
- So it ranks **after GB-020 and before GB-168** among the "21+" items. The other 8 rank below.

**§6.10 re-assessed:**
- Item 1 (unread files) is **resolved**. Every file in the snapshot is now inspected in full, or is a test file that was run with its assertions reviewed.
- Items 2–6 stand unchanged: the test assertions were scanned rather than read line by line, there is no in-client verification, there are no representative data or platforms, and "inspected" is self-reported.
- The verdict is therefore still **not complete as evidence that the system works on the real client, platforms and data**. It is **complete as a static plus mock-runtime file-coverage audit of the snapshot**.


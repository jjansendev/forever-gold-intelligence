# Reproductions re-run after remediation wave R1 (fix agent `leftover2`, 2026-11-29)

**What was run.** Every reproduction under `reproductions/` that still runs on current code was run against two trees:
- **main**: `34e76d1`, with the wave R1 fixes merged.
- **after**: branch `fix/leftover2`.

**How it was run:**
- Each tree was exported with `git archive` into a scratch folder.
- The scripts' `/home/claude/bughunt/{src,work}` paths were rewritten to point at it, and their ports were changed to 8893.
- Throwaway sample databases were used; nothing touched the user's data.
- HTTP and browser reproductions run as a signed-in client (decision 8 put `/api/*` behind a sign-in):
  - curl uses the session cookie from a one-time `localauth.login_url` link, made from the install's secret as the launchers do.
  - Playwright first opens that link.
  - The scripts are otherwise unchanged.

**Result columns:**
- "**Fixed**": the defect no longer shows.
- "**Still reproduces**": it does.
- "n/r": not runnable here, with the reason given.

Per-run outputs were compared main → after. The only differences were in timestamps, inodes and paths, except where a row says otherwise.

## Results

| GB | Reproduction | On main (before leftover2) | After leftover2 |
|---|---|---|---|
| GB-001, GB-017 | engine/t02_history_quote.py, t03_flips.py | Fixed: `days_of_history 1`, `_median(min_days=3) -> None`; unknown volatility rejects; 3 days rejected | same |
| GB-028, 029, 057, 061, 064, 065 | engine/t08_misc.py. Adapted: the fake sale row gains `deposit`, which `realized.py` now reads | Fixed: A 9500, B −8 h/−1 h, C 1113, D `sales_hi 14`, G `none seen`. F: routes no longer use HistoricalProvider (GB-028), so F's direct call prints as before | same |
| GB-143 | engine/t08_misc.py (E) | **Still reproduces**: `[('near grey', 51.0)]`. Dead code: owner **dash** (dead code) | same, not touched |
| GB-027 | engine/t09_worth.py | n/r as written: the fake services object has no `repo`, which the fixed `worth.item_value` (sell quote) needs. Covered by `test_bughunt_engine2.py` GB-027 | — |
| ENG-012/013/017 (t01, t04, t05) | engine/t01, t04, t05 | Fixed: median 15.0; mv 100000 with the outlier excluded; Newton = bisect; Wilson–Hilferty error 5e-13. t01's "25 mismatches" are against the old reference, which had no outlier screen below 3 listings | same |
| — | engine/t06, t07 | n/r: they need the 1.5 GB realistic DB copy (perf's). t07 was "not a defect" | — |
| GB-002, 003, 005, 045, 046, 071 and the rest of addonui | addonui/r01–r13 | All fixed: r01 errors 0; r02 stays shown; r03/r08 keep their offset; r04 sorts by name; r05 keeps the session; r06/r06b no `prep` global; r07 no duplicate lines; r09 Next = queryOwned; r10 docked; r11/r12/r13 want 20 / busy status / Linen kept | same |
| GB-013, 015, 032, 033, 034 (addon) | addoncore/t01–t09 (t01 and t02 with `--evidence`) | All fixed: t02 ack table trims; t03 visit 2 recorded 1; t04 still prepared; t05 no `prep`; t06 others' lowest 90; t07 own listing excluded, late answer complete, PostCommodity; t08 search kept at logout; t09 old auction not measured | same |
| GB-006, 013, 014, 031, 032 | integration/t_cartbought, t_mail_dupes, t_streak_boundary, t_names, t_bounds_ack2 (.lua) | Fixed: every "expected the bug" check now FAILs (bug gone). t_evidence: loads, 0 errors | same. GB-006 remainder (no cartBought at all) is fixed here: `test_trade_buyqty.lua` gb006_reset_db… |
| GB-021, 025, 076 | integration/scenarios.py | GB-025 fixed (q 5 → 40); GB-076 fixed (60, older_ignored). GB-021: the script feeds pre-fix mail records without `u`, which are still told apart by the 10-minute bucket on purpose (decision 4, legacy keys honoured). New addon records carry `u` (`importer.mail_fingerprint`) | same |
| GB-030 | integration/vendor_units.py | Fixed in the data file: `datafile.build` uses `vendor_buy_prices()` (per unit). The script re-runs the old SQL by hand | same |
| GB-080 | integration/nonfinite.py | Fixed: non-finite values are written as `nil`, no load error | same |
| GB-004 (INT-001) | integration/cart_race.py, verify/v_cart_race.py | Fixed: the in-game key is kept, no tombstone | same |
| INT-011 | integration/autowatch_partial.py | Fixed: tick 2 imports the completed file | same |
| — | integration/roundtrip, cache_roundtrip, parse_evidence, render_real | Hold (idempotent, byte-identical, renders) | same |
| GB-148 S4/S5, GB-046 | edge/lua/e01_empty_sweep.lua | S0–S4 fixed (S4: 0 failures, 1 logged note). **S5 (wrong types inside the SavedVariables) still reproduces: boot error `Collectors.lua:362`, 32 failing calls, 5 logged errors** | **Fixed**: S5 0 failures, 0 errors (Core.lua type-safe load, Shell `settings.ui`). Test `test_sv_damage.lua` |
| GB-148 S5 | edge/lua/e01b_trace.lua | **Still reproduces**: `go("Buy","Deals")` → `Shell.lua:92 attempt to compare string with number` (a sub-list saved as a name) | **Fixed**: `true nil`. Test `test_sv_damage.lua` damaged_window_settings… |
| GB-073 | edge/lua/e11_mail_collect_lag.lua | Fixed: 1 take, "Took 10g" | same |
| GB-016 | edge/py/e03_sv_fuzz.py | Fixed: all 73 shapes import with an ack | same |
| GB-074 | edge/py/e04_future_state.py | Fixed: the correct newer save wins, the future stamp is ignored | same |
| GB-011 | edge/py/e05_clock_jump.py | Fixed: nothing removed at +1 year; maintenance runs after the correction; daily backup made; keep=3 keeps 3 manual | same |
| legacy watch (decision 5) | edge/py/e06_legacy_watch.py | Fixed: the watcher survives a partial file and imports | same |
| GB-101 (EDGE-013) | edge/py/e09_alert_growth.py | Fixed: a failed toast is not "sent" | same |
| GB-026, GB-100 | edge/py/e12_cart_full_and_dst.py | Fixed app side: warning + receipt `cart: 1` with msg. The game's login print of it was the remainder | **Fixed** in game too: login print when `cart > 0` (`test_prune_skip.lua` gb026_login_print…) |
| GB-075, GB-102 | edge/py/e14_tabreq_accounts_and_inode.py. Adapted: `done_for_file()` and `account=` of current main replace the snapshot's inline export | Fixed: each account's 60 exported, 0 re-applied, re-created DB migrates | same |
| GB-114 (scenario 1/3) | edge/py/e02_fresh_routes.py, e02b_sample_odd.py | Fresh DB: 0 × 500. **Odd inputs: still 1 kind of 500** (`OverflowError … app_repo.py:48`): owner **dash** (API input validation) | same, not touched |
| GB-020 | edge/py/e13_restore_second_instance.sh (signed-in curl) | Fixed: the second start refuses before applying the restore; no swap | same |
| GB-022 | edge/py/e10_two_instances.sh | Small DB: guard works (as on the snapshot). The big-DB race (e10b, 619 MB) is n/r here (disk); the code now takes an atomic pidfile lock first (`cli.serve_safely` / `instance.acquire`) | same |
| GB-008/009 | edge/py/e07_backup_interrupt.py | n/r: needs a privileged tmpfs mount (also not completed by verify) | — |
| — | edge/py/e08_dv2_probe.py, e10b | n/r: realistic DB copy (perf's) | — |
| GB-171 | gapservices/r01_scorecard_crash.py | Fixed: `OK … status 'no data'` | same |
| GB-114 (SVC-006/010) | gapservices/r02_item_names_digits.py; r06 (capital_plan 'yolo') | **Still reproduces** at the service level (ValueError `'²'`, OverflowError, KeyError 'yolo'): owner **dash** (API input validation, in progress on fix/dash) | same, not touched |
| GB-180 | gapservices/r03_guide_link_ids.py | **Still reproduces** (`long ids equal: True`): owner **dash** (guide links) | same |
| GB-184 | gapservices/r04_memo_keys.py | **Still reproduces** (3 flips memo keys; page-call crafting 0 entries): owner **perf** (memo) | same |
| GB-170 | gapservices/r05_my_auctions_ended.py | Fixed: status `ended`, not undercut. The script then crashes on its own `time_left_h` arithmetic | same |
| GB-178 | gapservices/r06_misc.py (a) | Fixed in `my_items` (uses `table_for`). The script calls the old `DisenchantTable` directly | same |
| GB-167 | gapfiles/g01_cart_recheck.py | Fixed: change 0.0, no `moved_down` | same |
| GB-169 | gapfiles/g02_ingame_hit.py | Fixed: in-game 26.5 = files | same |
| GB-189 | gapfiles/g03_memsize.py | **Still reproduces** (approx 1,282 vs 1,000,651): owner **perf** (memo) | same |
| GB-168 | gapfiles/g05_grounding.py | Fixed: every number marked | same |
| GB-183 | gapfiles/g06_craft_rebuilds.py | **Still reproduces** (6 `crafting()` calls over budget): owner **perf** (datafile build / memo) | not re-run (perf's) |
| GB-182 | gapfiles/g08_guides.py | **Still reproduces** (`1,200 gold/hr → 2000000`): owner **dash** (gold/hr parsing) | same |
| GB-200 | gaplast/f01 | Fixed (fixture demand from consistent snapshots) | same |
| GB-195 | gaplast/h01 | Fixed: no double count after backfill | same |
| GB-198 | gaplast/h02 | Fixed by labelling: the buckets keep UTC hour slots by design, and the zone's minute offset (`tzm`, `hours.slot_offset`) labels them hh:30 | same |
| GB-196 | gaplast/s01 | Fixed: ratio 1.0 | same |
| GB-194 | gaplast/w01 | Fixed: stale scopes not flagged | same |
| GB-193 | gaplast/w02, w03 | Fixed: falling items listed as declining, not DIP | same |
| GB-199 | gaplast/t_guard (with the current conftest + netguard) | Fixed: the module-fixture attempt is caught | — |
| GB-007 | dbperf/repro_fingerprint.py, companion/repro/app002 (×2) | Fixed: one fingerprint across processes | same |
| GB-110 | dbperf/repro_cache_race.py | Fixed: 0 RuntimeErrors | same |
| GB-024 | dbperf/repro_fkcheck_migration.py | Fixed: both starts open | same |
| GB-012 | dbperf/repro_rekey_interrupt.py | Fixed: resumed, 1 daily row | same |
| GB-044 | dbperf/repro_watchdog.py | Fixed: the waiter is not reported as holder | same |
| GB-043 | dbperf/repro_writer_starve.py | Fixed: wait 0.7 s (was 9.7) | same |
| GB-094 | dbperf/repro_stamp.py (steps seed, open, analyze, open, open, index, open) | Fixed for ANALYZE (no migrate after it). The `index` step's raw DROP/CREATE INDEX still makes the next open migrate, but the app's own index builds (`ensure_batch_ref_index`) renew the stamp. Not an app path | — |
| — | dbperf bench_* / memo_check / eqp | n/r: benchmarks on the realistic DB, owner **perf** | — |
| GB-041 | security/remote_bypass.py; main_encoded_get.sh (signed-in cookie, `Sec-Fetch-Site: same-site`) | Fixed: every encoded path gets 403 (remote: blocked/CSRF; local: CSRF) | same |
| GB-042 (SEC-002) | security/local_user_writes.sh | Fixed: no credential → `/api/csrf` gives no token; POSTs "unauthorised" | same |
| GB-104 | security/perms_check.py | Fixed: backups 0600, dir 0700 | same |
| GB-105 | security/remote_fdleak.py | Fixed: fds 8 → 9 | same |
| GB-016/SEC-003 | security/svparse_cases.py, lua_roundtrip.py | Fixed: inf / huge int / unhashable key import; bool key renders as nil | same |
| GB-036 | companion/repro/app001_cart_variant.sh, verify/v_app001 (signed-in) | Fixed: nothing is wiped (3 lines kept). The page itself no longer sends `id: null`: `web/app.js` parses the variant key (GB-036). The script posts null by hand and the server refuses that line | same |
| GB-004 (APP-003) | companion/repro/app003_cart_wipe.js, verify/v_app003 (Playwright, signed in) | Fixed: `[Linen, Wool, Copper Ore]` after a failed load + one "+ Cart" | same |
| GB-038 | companion/repro/app005_portfolio.sh, verify/v_app005 | Fixed in the service: `services.py` compares live positions only. The script still computes the old KPI formula from raw fields | same |
| GB-067 | verify/v_app_money_roundtrip.js | Fixed: editable defaults use the exact `fmtGold`, guarded by `test_bughunt_engine2.py` GB-067. The script tests the display-only `moneyText`, which still rounds by design | same |
| GB-114 family | companion/repro/post_battery.sh (signed in) | **Still reproduces**: 500 on `/api/recipes/1/bands` {} and 'x', `/api/tracker/remove` value 'abc', `/api/guides/state` 'zz', `/api/alert-settings` 'zz'. Owner **dash** (API input validation) | same, not touched |
| GB-166 | `core/tests/test_gb166_locked_reads.py` (new: the original scenario) | Does not reproduce: in a "fresh process" with another connection holding the write lock, GET /api/version, /status and /overview answer at once. It also passes on the snapshot f739b56; the logged errors predate it | same (test added) |

**Not reproductions:**
- tooling: `inventory/*`, `consolidate/*`, `verify/scripts/*`, `gapfiles/t01,t02,g04,g07,g09`
- screenshots: `companion/shifted_server.py`

These were not run.

## Still reproducing on main, by owner
- **dash:**
  - GB-114: r02, r06 capital_plan, e02b, post_battery
  - GB-143: t08 E, dead code
  - GB-180: r03
  - GB-182: g08
- **perf:**
  - GB-183: g06
  - GB-184: r04
  - GB-189: g03
- **leftover2 (fixed here):**
  - GB-148 S5: e01 S5, e01b
  - The in-game half of GB-026 (e12)

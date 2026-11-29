# 11 — Test coverage

Agent: inventory. All results below were produced on the snapshot in this session (Python 3.13.18, Linux, 2 CPUs);
logs in `/home/claude/bughunt/work/inventory/`. CI runs Python 3.11/3.12 and a real Lua 5.1; this machine has only
liblua 5.4, so the addon tests ran on 5.4 **with the 5.1 emulation layer** (what a dev machine runs; CI's 5.1 leg was
not reproducible here).

## 1. Suite results

| Check | Command | Result | Time |
|---|---|---|---|
| Python tests | `cd src/core && python3 -m pytest -q -p no:cacheprovider -rfE` | **1063 passed, 1 failed, 2 skipped** (1,066 collected) | 216.6 s |
| Python tests, 2nd run (under coverage) | `PYTHONPATH=tools STDCOV_OUT=… python3 -m pytest -q -p no:cacheprovider -p stdcov core/tests` | **1064 passed, 2 skipped** | 215.6 s |
| Flaky test, isolated ×3 | `pytest tests/test_writer_perf.py::test_warm_process_returns_exactly_what_the_api_computes` | pass / **fail** / pass → APP-908 | 3–7 s |
| Addon Lua tests | `python3 tools/luarun.py` | syntax + 5.1 lint clean for 31 files; **addon tests: 232 passed, 0 failed**; perf "Mine refresh median 3.45 ms" | 10.2 s |
| Lua structural lint | `python3 tools/lua_lint.py addon/GoldIntel/*.lua tools/addon_test/*.lua tools/addon_test/tabs/*.lua` | 69 files, 0 problems (without arguments: "0 file(s)", exit 0) | <1 s |
| ruff 0.16.9 | `ruff check --no-cache .` | All checks passed | <1 s |
| mypy 2.3.1 ratchet | `python3 tools/mypy_ratchet.py` | "mypy: 358 errors (baseline 358)", exit 0 | 7.6 s |
| API docs | `python3 tools/gen_api_docs.py --check` | exit 0 (docs/API.md current, 128 routes) | — |
| Version | `python3 tools/check_version.py` | "version 0.12.0 everywhere" | — |
| UI smoke (`tools/ui_smoke.js`) | — | **not run**: needs Playwright (not installed) and a server; no network allowed to install | — |

Skipped tests (by design, need a copy of a real DB): `test_intel_section.py:255` (GOLDINTEL_PARITY_DB),
`test_deals_section.py:380` (GI_DEALS_DB). Ran because local data exists: `test_hub_validation.py::
test_real_data_repo_passes_validation` (`/tmp/gidata`), `test_migrations.py` (git history present).
Slowest: test_migrations 12.9 s, test_upgrades gear round trip 12.0 s, hub validation 8.8 s, addon SV import 6.5 s.
Marked `perf` (wall-clock): 5 tests in 2 files; the flaky APP-908 test is **not** marked `perf`.

## 2. Python line coverage (tools/stdcov.py, sys.monitoring)

**TOTAL 21,494 / 23,871 = 90.0 %** (the prior audit measured 87.0 % total and 67 % for api/server.py, GI-059; server
is now 87.7 %). Executable lines = line numbers of every code object. Not counted: code that runs in child processes
(`api/warmproc.py` child `main`, `companion/datafile._child_main`, `appupdate.run_selftest`'s CLI), so those
files read lower than they are exercised.

| Coverage | Covered / executable | Module |
|---|---|---|
| 40.2% | 97 / 241 | `core/goldintel/cli.py` |
| 56.7% | 68 / 120 | `core/goldintel/sources/everloot_sync.py` |
| 66.2% | 86 / 130 | `core/goldintel/api/warmproc.py` |
| 73.4% | 174 / 237 | `core/goldintel/advisor/providers.py` |
| 74.3% | 81 / 109 | `core/goldintel/logsetup.py` |
| 76.4% | 146 / 191 | `core/goldintel/maintenance.py` |
| 76.9% | 286 / 372 | `core/goldintel/backup.py` |
| 77.8% | 84 / 108 | `core/goldintel/sources/backfill.py` |
| 79.3% | 73 / 92 | `core/goldintel/recovery.py` |
| 80.2% | 178 / 222 | `core/goldintel/alerts.py` |
| 80.2% | 77 / 96 | `core/goldintel/userwrite.py` |
| 81.6% | 169 / 207 | `core/goldintel/guides/service.py` |
| 83.1% | 340 / 409 | `core/goldintel/appupdate.py` |
| 83.3% | 100 / 120 | `core/goldintel/crafting/safeguards.py` |
| 85.0% | 34 / 40 | `core/goldintel/version.py` |
| 85.1% | 405 / 476 | `core/goldintel/advisor/advisor.py` |
| 85.2% | 109 / 128 | `core/goldintel/secrets_store.py` |
| 87.1% | 54 / 62 | `core/goldintel/markets.py` |
| 87.2% | 136 / 156 | `core/goldintel/ingest/parsers.py` |
| 87.3% | 131 / 150 | `core/goldintel/cartcheck.py` |
| 87.4% | 180 / 206 | `core/goldintel/crafting/tracker.py` |
| 87.4% | 187 / 214 | `core/goldintel/sources/hub_validate.py` |
| 87.7% | 1911 / 2179 | `core/goldintel/api/server.py` |
| 87.8% | 352 / 401 | `core/goldintel/sources/hub.py` |
| 87.9% | 29 / 33 | `core/goldintel/shutdown.py` |
| 87.9% | 87 / 99 | `core/goldintel/ingest/service.py` |
| 87.9% | 87 / 99 | `core/goldintel/sources/own_sync.py` |
| 88.0% | 81 / 92 | `core/goldintel/sources/catalog_fetch.py` |
| 88.5% | 161 / 182 | `core/goldintel/companion/ingame/intel.py` |
| 88.6% | 256 / 289 | `core/goldintel/flipping/crossah.py` |
| 88.7% | 126 / 142 | `core/goldintel/market/lifecycle.py` |
| 88.9% | 136 / 153 | `core/goldintel/companion/autowatch.py` |
| 88.9% | 185 / 208 | `core/goldintel/gear/itemstats.py` |
| 89.5% | 280 / 313 | `core/goldintel/writer.py` |
| 89.8% | 106 / 118 | `core/goldintel/sources/http.py` |
| 90.2% | 451 / 500 | `core/goldintel/db/repository.py` |
| 90.2% | 74 / 82 | `core/goldintel/market/impact.py` |
| 90.4% | 179 / 198 | `core/goldintel/sources/questdb.py` |
| 90.5% | 901 / 996 | `core/goldintel/companion/importer.py` |
| 90.6% | 674 / 744 | `core/goldintel/companion/datafile.py` |
| 90.6% | 368 / 406 | `core/goldintel/gear/upgrades.py` |
| 90.7% | 176 / 194 | `core/goldintel/crafting/valuation.py` |
| 91.3% | 126 / 138 | `core/goldintel/market/durations.py` |
| 91.3% | 116 / 127 | `core/goldintel/inventory_health.py` |
| 92.0% | 185 / 201 | `core/goldintel/api/remote.py` |
| 92.1% | 199 / 216 | `core/goldintel/companion/ingame/auctions.py` |
| 92.4% | 159 / 172 | `core/goldintel/market/flow.py` |
| 92.5% | 209 / 226 | `core/goldintel/companion/ingame/crafting.py` |
| 92.6% | 175 / 189 | `core/goldintel/posting.py` |
| 92.6% | 88 / 95 | `core/goldintel/farming/realized.py` |
| 92.7% | 166 / 179 | `core/goldintel/sources/community.py` |
| 92.9% | 286 / 308 | `core/goldintel/market/demand.py` |
| 93.2% | 2272 / 2438 | `core/goldintel/services.py` |
| 93.3% | 249 / 267 | `core/goldintel/events.py` |
| 93.3% | 14 / 15 | `core/goldintel/memsize.py` |
| 93.4% | 338 / 362 | `core/goldintel/market/calibration.py` |
| 93.5% | 116 / 124 | `core/goldintel/sources/blizzard.py` |
| 93.7% | 177 / 189 | `core/goldintel/companion/svparser.py` |
| 93.7% | 89 / 95 | `core/goldintel/ingest/variants.py` |
| 93.7% | 179 / 191 | `core/goldintel/flipping/capital.py` |
| 94.0% | 78 / 83 | `core/goldintel/fees.py` |
| 94.0% | 284 / 302 | `core/goldintel/flipping/engine.py` |
| 94.1% | 289 / 307 | `core/goldintel/market/shrinkage.py` |
| 94.2% | 113 / 120 | `core/goldintel/market/deposits.py` |
| 94.2% | 194 / 206 | `core/goldintel/farming/engine.py` |
| 94.3% | 83 / 88 | `core/goldintel/worth.py` |
| 94.4% | 287 / 304 | `core/goldintel/market/expiry.py` |
| 94.5% | 86 / 91 | `core/goldintel/crafting/leveling.py` |
| 94.5% | 121 / 128 | `core/goldintel/market/stats.py` |
| 94.7% | 179 / 189 | `core/goldintel/gear/rules.py` |
| 94.7% | 18 / 19 | `core/goldintel/world_maps.py` |
| 94.7% | 90 / 95 | `core/goldintel/market/disenchant.py` |
| 95.1% | 98 / 103 | `core/goldintel/sources/house_match.py` |
| 95.3% | 161 / 169 | `core/goldintel/supervisor.py` |
| 95.5% | 107 / 112 | `core/goldintel/companion/ingame/deals.py` |
| 95.7% | 44 / 46 | `core/goldintel/privacy.py` |
| 95.7% | 266 / 278 | `core/goldintel/crafting/budget.py` |
| 95.9% | 234 / 244 | `core/goldintel/market/watch.py` |
| 96.0% | 143 / 149 | `core/goldintel/ledger/ledger.py` |
| 96.0% | 385 / 401 | `core/goldintel/market/hours.py` |
| 96.2% | 179 / 186 | `core/goldintel/crafting/levelguide.py` |
| 96.3% | 156 / 162 | `core/goldintel/market/forecast.py` |
| 96.3% | 158 / 164 | `core/goldintel/db/app_repo.py` |
| 96.4% | 132 / 137 | `core/goldintel/market/history_match.py` |
| 96.4% | 186 / 193 | `core/goldintel/market/history.py` |
| 96.4% | 27 / 28 | `core/goldintel/trust_rows.py` |
| 96.6% | 56 / 58 | `core/goldintel/models.py` |
| 96.7% | 203 / 210 | `core/goldintel/crafting/ranking.py` |
| 96.8% | 276 / 285 | `core/goldintel/crafting/shuffle.py` |
| 97.0% | 163 / 168 | `core/goldintel/farming/route_value.py` |
| 97.1% | 169 / 174 | `core/goldintel/crafting/profit.py` |
| 97.2% | 35 / 36 | `core/goldintel/money.py` |
| 97.3% | 142 / 146 | `core/goldintel/flipping/tracker.py` |
| 97.4% | 301 / 309 | `core/goldintel/market/quote.py` |
| 97.4% | 152 / 156 | `core/goldintel/companion/trustexport.py` |
| 97.7% | 379 / 388 | `core/goldintel/flipping/scorecard.py` |
| 97.7% | 211 / 216 | `core/goldintel/market/analysis.py` |
| 97.8% | 87 / 89 | `core/goldintel/crafting/madecredit.py` |
| 98.2% | 54 / 55 | `core/goldintel/crafting/plancredit.py` |
| 98.3% | 59 / 60 | `core/goldintel/api/httpguard.py` |

### Functions never executed by any test (all modules)

```
advisor/advisor.py: 6 functions never executed
   78:get_item_market, 120:list_cross_ah_flips, 125:list_gold_guides, 132:get_character, 142:ledger_summary, 146:capital_plan
advisor/providers.py: 1 functions never executed
   284:provider_from_env
alerts.py: 2 functions never executed
   190:run, 270:start
api/server.py: 8 functions never executed
   2536:start_background_sync, 2576:main, 443:release_open_write, 2105:_results_changed, 2125:save, 2131:_save, 2150:channel, 2250:handler
api/warmproc.py: 1 functions never executed
   45:main
appupdate.py: 8 functions never executed
   474:_reexec, 524:restart_in_place, 532:restart_argv, 68:channel, 91:trigger, 485:default_busy, 490:default_probe, 526:go
backup.py: 3 functions never executed
   345:background_quick_check, 422:start_fresh, 350:run
cli.py: 3 functions never executed
   193:_alive_goldintel, 223:claim_pidfile, 233:selftest
companion/autowatch.py: 1 functions never executed
   181:retry
companion/importer.py: 3 functions never executed
   127:rollback, 130:executescript, 142:__setattr__
crafting/safeguards.py: 1 functions never executed
   21:other_houses_price
crafting/shuffle.py: 1 functions never executed
   77:consider
crafting/valuation.py: 2 functions never executed
   105:__init__, 110:price
db/app_repo.py: 1 functions never executed
   208:recipe_rows
db/repository.py: 1 functions never executed
   565:resolve_market_alias
flipping/capital.py: 1 functions never executed
   227:rows_from_cross
gear/rules.py: 1 functions never executed
   170:_w
guides/service.py: 5 functions never executed
   244:__init__, 249:trigger, 253:start, 256:once, 264:loop
logsetup.py: 3 functions never executed
   98:_mac_launchd_log, 107:_trim, 115:_redirect_std
maintenance.py: 2 functions never executed
   227:trigger, 233:once
market/demand.py: 1 functions never executed
   139:pending
market/disenchant.py: 1 functions never executed
   126:export
market/durations.py: 1 functions never executed
   152:posting_code
market/history.py: 1 functions never executed
   41:explain
market/impact.py: 1 functions never executed
   36:net_after_impact
market/lifecycle.py: 2 functions never executed
   44:_exposure_before_expiry, 196:add
market/quote.py: 1 functions never executed
   138:fixed_quote
recovery.py: 1 functions never executed
   139:run
secrets_store.py: 1 functions never executed
   36:_run
services.py: 1 functions never executed
   540:buy_quote
sources/backfill.py: 5 functions never executed
   105:__init__, 111:trigger, 114:start, 117:once, 123:loop
sources/everloot_sync.py: 7 functions never executed
   96:run_disenchant, 120:run_everloot, 132:__init__, 138:trigger, 142:start, 145:once, 152:loop
sources/hub.py: 1 functions never executed
   519:trigger
sources/questdb.py: 1 functions never executed
   243:trigger
supervisor.py: 1 functions never executed
   119:beat
```

Reading the list:
- **Background-worker loops never run in tests** (only their `once`/`sync` bodies are called directly):
  `EverlootWorker` (everloot_sync.py:132-152, plus `run_everloot`/`run_disenchant`), ahfyi `BackfillWorker`
  (backfill.py:105-123), guide refresh worker (guides/service.py:244-264), `maintenance.trigger/once`, `alerts.run/start`,
  `backup.background_quick_check/run/start_fresh`, `recovery.run`, hub/questdb `trigger`, `server.start_background_sync`
  (hosted scheduled sync) and the app-update thread callbacks (`save/_save/channel`, server.py:2125-2150).
- **Restart/update paths**: `appupdate._reexec, restart_in_place, restart_argv, go, default_busy, default_probe`.
- **CLI**: `cli.selftest`, `claim_pidfile`, `_alive_goldintel` (single-instance guard) — 40 % of cli.py.
- **Advisor tool functions**: `advisor.py:78-146` (`get_item_market, list_cross_ah_flips, list_gold_guides,
  get_character, ledger_summary, capital_plan`) — the tools an LLM can call are never invoked in tests.
- **Import robustness**: `importer.py:127-142` (`rollback`, `executescript`, `__setattr__` of the transaction guard).
- `flipping/capital.rows_from_cross` (reached from services.py:2807, capital ranking with cross-AH rows),
  `crafting/shuffle.consider`, `market/history.explain`, `market/disenchant.export`, `market/demand.pending`,
  `supervisor.beat`, `secrets_store._run` (keychain subprocess), `logsetup._redirect_std/_trim/_mac_launchd_log`.
- Dead code (APP-907) shows up here too.

## 3. Lua coverage (measured for this audit)

The project has no Lua coverage tool. `work/inventory/luacov.py` runs the unchanged `tools/addon_test/run.lua`
through `tools/luarun.py`'s `Lua` class with a `debug.sethook` line+call hook (nothing written under `src/`).
Line numbers count as executable when they hold code other than `end`/`else`/`}`/`)`/`do`/`then` (approximation:
multi-line table constructors count each line), so the % is indicative; **function-level** numbers are exact (a
function counts as run when its `linedefined` was entered). Under the hook the timing test `test_perf.lua ::
mine_page_refresh_is_fast_with_full_history` fails (157 ms > 10 ms target) because of the hook overhead only — 231/232
otherwise.

**TOTAL ≈ 92.6 % of lines (7,483 / 8,082)**

| Lines | Functions run / defined | File | Never-called functions (line:name; `<anon>` = closures/handlers) |
|---|---|---|---|
| 66.7% | 6/11 | `addon/GoldIntel/AHButton.lua` | 12:ago, 21:lastScanTime, 40:tooltip (+2 anon) |
| 73.5% | 44/57 | `addon/GoldIntel/Collectors.lua` | 210:plainName, 240:ns.debugRecipe, 410:merchantItem (+10 anon) |
| 80.9% | 13/14 | `addon/GoldIntel/World.lua` | 24:rememberMap |
| 82.2% | 28/35 | `addon/GoldIntel/TabDeals.lua` | 104:money, 106:flipTip, 117:crossTip, 129:toVendorTip, 133:fromVendorTip (+2 anon) |
| 84.7% | 3/5 | `addon/GoldIntel/Diagnostics.lua` | — (+2 anon) |
| 85.9% | 52/74 | `addon/GoldIntel/TabAuctions.lua` | 32:pct, 94:appURL (+20 anon) |
| 86.6% | 7/10 | `addon/GoldIntel/Tooltip.lua` | 173:onSet, 204:addDrops (+1 anon) |
| 86.7% | 12/13 | `addon/GoldIntel/Farming.lua` | 101:ns.sessionVendorValue |
| 88.3% | 32/36 | `addon/GoldIntel/Core.lua` | — (+4 anon) |
| 88.7% | 19/21 | `addon/GoldIntel/Scanner.lua` | — (+2 anon) |
| 88.9% | 13/27 | `addon/GoldIntel/Options.lua` | — (+14 anon) |
| 91.0% | 50/62 | `addon/GoldIntel/TabCraft.lua` | 31:appURL, 60:openRecipe (+10 anon) |
| 91.8% | 31/39 | `addon/GoldIntel/Extras.lua` | 406:paint (+7 anon) |
| 94.3% | 50/74 | `addon/GoldIntel/Style.lua` | 528:b:GetChecked, 566:f:GetValue (+22 anon) |
| 94.8% | 28/32 | `addon/GoldIntel/TabIntel.lua` | — (+4 anon) |
| 95.0% | 85/90 | `addon/GoldIntel/Selling.lua` | 278:ns.pendingPostQty, 360:ns.skipNext (+3 anon) |
| 95.1% | 36/36 | `addon/GoldIntel/Sniper.lua` | — |
| 95.4% | 72/112 | `addon/GoldIntel/Shell.lua` | 830:Sh.toggleAH (+39 anon) |
| 95.7% | 35/51 | `addon/GoldIntel/RouteMap.lua` | — (+16 anon) |
| 96.2% | 16/23 | `addon/GoldIntel/UI.lua` | — (+7 anon) |
| 97.6% | 50/52 | `addon/GoldIntel/Data.lua` | 271:D.value, 520:D.resetSeen |
| 97.9% | 49/53 | `addon/GoldIntel/AHPanel.lua` | 711:A.refresh, 712:A.build, 713:A.toggle (+1 anon) |
| 98.4% | 8/10 | `addon/GoldIntel/Press.lua` | 31:ns.inPress (+1 anon) |
| 98.7% | 23/32 | `addon/GoldIntel/Gear.lua` | — (+9 anon) |
| 99.4% | 24/24 | `addon/GoldIntel/Deposits.lua` | — |
| 99.8% | 47/51 | `addon/GoldIntel/Tabs.lua` | — (+4 anon) |
| 100.0% | 13/13 | `addon/GoldIntel/Bounds.lua` | — |
| 100.0% | 9/10 | `addon/GoldIntel/Helpers.lua` | — (+1 anon) |
| 100.0% | 9/9 | `addon/GoldIntel/Mail.lua` | — |
| 100.0% | 13/14 | `addon/GoldIntel/Professions.lua` | — (+1 anon) |

Notable untested addon paths: the **tooltip fallback** `onSet` via `OnTooltipSetItem` (Tooltip.lua:173-180 — the mock
provides `TooltipDataProcessor`, so which branch Forever actually takes is not tested: in-client check), `addDrops`
(Tooltip.lua:204), vendor collection `merchantItem` (Collectors.lua:410), `/gi recipe` (`ns.debugRecipe`), world-map
`rememberMap` (World.lua:24), AH scan-button tooltip and `lastScanTime` (AHButton.lua), `Sh.toggleAH` (`/gi panel`),
Deals-tab tooltips (`flipTip`, `crossTip`, `toVendorTip`, `fromVendorTip`), `ns.pendingPostQty` (posting cap),
`ns.skipNext` (Sell "Skip" action), Options panel widget callbacks (13 of 27 functions never run).

## 4. Tests → subsystems

| Subsystem | Python test files | Lua test files |
|---|---|---|
| API routes, CSRF, remote | test_routes_all (128-route smoke), test_csrf, test_remote_hardening, test_api_advisor, test_network_guard, test_wire_gaps | — |
| Import / SavedVariables / data file / in-game sections | test_addon_datafile, test_addon_lua, test_addon_scan_merge, test_import_atomicity, test_import_identity, test_ack_protocol, test_datafile_ages, test_datafile_shared_lists, test_ingame_sections, test_auctions_section, test_crafting_section, test_deals_section, test_intel_section, test_ingame_trust_export, test_trust_*, test_live, test_unverified_houses, test_auction_mail | test_zz_export, test_ingame_trust(_legacy), test_cart_sync, test_account_key, test_events_merge, test_prune_skip, test_unverified_house |
| Market engines | test_market_data, test_calibration, test_demand_v2, test_hours, test_forecast, test_history_match, test_signals, test_strategy_v2, test_strategies_can_fire, test_engine_logic, test_engines | test_usual_price |
| Fees / durations / deposits / posting | test_fees_durations, test_deposits, test_posting, test_crafting_and_fees | test_fees_durations, test_posting_v2 |
| Crafting | test_craft_budget, test_craft_tracker, test_crafting_catalog, test_level_guide, test_planner_made_items, test_shuffles, test_recipes_pipeline | test_tabcraft |
| Flipping / cross-AH / capital | test_cross_ah, test_flip_tracker, test_parity_features | test_tabdeals, test_sniper, test_selling, test_confirm |
| Farming / world / route | test_pipeline_farming, test_route_map | test_route |
| Gear / upgrades | test_upgrades, test_item_link_stats | test_gear, test_itemstats |
| Sources (Blizzard, hub, Everloot, ahfyi) | test_sources, test_hub, test_hub_history, test_hub_validation, test_house_match, test_backfill, test_data_repo_parity | — |
| DB, migrations, writer, perf | test_migrations, test_writer_perf, test_performance_paths, test_e2e_perf, test_retention_integrity, test_bootstrap, test_backup | test_perf, test_loadtime |
| Workers / supervision / shutdown / logging | test_worker_loops, test_worker_supervision, test_shutdown, test_logging_setup, test_silent_excepts | — |
| Security / privacy / updates / Windows | test_secrets_privacy, test_app_update, test_windows_launcher, test_windows_update_signing, test_version, test_docs_current | — |
| Alerts, events, ledger, guides, inventory health, worth, cart | test_pipeline_alerts, test_events, test_companion_ledger, test_guides, test_pipeline_inventory_health, test_worth, test_cart_check, test_feature_gaps | test_features, test_smallfix |
| Addon core (press, bounds, diagnostics, tooltip) | — | test_core, test_press, test_bounds, test_tooltip, test_variant_tooltip, test_intel |
| Addon UI (window, tabs, AH panel, auctions tab) | test_trust_ui | test_shell, test_tabs, test_ahpanel, test_tab_auctions |

## 5. Untested files, routes and Lua files

- **Every API route is named by at least one test**; 33 routes only by the `test_routes_all.py` status smoke table (no
  behavioural assertion beyond status/shape). Every named route handler method ran under the suite (the 8 never-run functions of server.py are worker/startup code, not handlers; lambdas are not separable by line coverage).
- **No automated test at all**: `web/app.js` (4,540 lines, 32 views; the only check is `tools/ui_smoke.js`, not in CI
  and needing Playwright), `web/index.html`, `web/app.css`; `macos/*` (Swift app, install/uninstall scripts),
  `start-mac.command`; `windows/installer.iss`, `windows/release_decide.sh`; `Dockerfile` / `render.yaml` (no build in
  CI → APP-901 went unnoticed); `data-repo/.github/workflows/snapshot.yml`; `tools/bench_api.py`, `make_perf_db.py`.
- Lua files with every named function exercised: Bounds, Deposits (except test-only helper), Mail, Sniper. Lowest
  function coverage: Options.lua (13/27), Shell.lua (72/112), RouteMap.lua (35/51), Style.lua (50/74),
  TabAuctions.lua (52/74), AHButton.lua (6/11).
- `GoldIntelData.lua` placeholder (2 lines) — exercised implicitly (load), the real file's shape is tested through
  `test_addon_datafile.py`/the section tests.

## 6. What the mock client (tools/addon_test/mock_wow.lua) cannot represent

- **Real API availability and payloads on Forever 1.60.1**: `C_AuctionHouse` event order, throttling, commodity vs item
  search results, `OWNED_AUCTIONS_UPDATED` payloads, `AUCTION_HOUSE_POST_WARNING`; the mock implements one plausible
  shape. Which tooltip hook exists (`TooltipDataProcessor` vs `OnTooltipSetItem`) — the mock offers both, tests use the
  former. `issecretvalue` "secret" values are mocked as absent/false.
- **Hardware-event protection**: the mock's `press()` simulates "one request per press"; real `ADDON_ACTION_FORBIDDEN`
  rules (which functions are protected, taint propagation from `UISpecialFrames`/`StaticPopupDialogs`) are only modelled.
- **SavedVariables lifecycle**: when the client actually writes the file (logout/reload/crash), size limits, partial
  writes; `serializeSV` in the mock is a stand-in. The app↔game file race (app rewrites GoldIntelData.lua while WoW
  runs; WoW reads it only at load) is not modelled.
- **Rendering**: fonts, string widths, clipping, scaling, frame strata, anchor resolution — the mock's `GetStringWidth`
  etc. are approximations, so layout defects (KNOWN-IN-FLIGHT column overlap) are invisible to the suite.
- **Performance and memory**: real frame costs, garbage collection, "script ran too long"; the mock's timings (3.45 ms
  Mine refresh) are of the mock.
- **Combat lockdown, mail/merchant server responses, loot sources, map coordinates/zone ids** beyond the fixture data.
- Multiple accounts/characters writing the same WTF tree concurrently (only per-test fresh state).

## 7. Testing gaps that matter

1. **No Docker build in CI** — APP-901 (hosted deploy broken) would have been caught by a one-line `docker build`.
2. **Flaky APP-908** can block merges/releases at random; one-line fix in the test.
3. **Dashboard JS untested in CI** (4.5 k lines; button wiring, request params, client cache) — only the optional
   Playwright smoke exists.
4. **Worker loops and restart paths** (Everloot, ahfyi backfill, guides, maintenance trigger, alerts loop, backup
   quick check, app update/restart, CLI single-instance guard) never run under test — the code most likely to fail
   silently in production.
5. **Advisor tool functions** never executed: an LLM-requested tool call could crash or return wrong shapes unseen.
6. **In-client assumptions** (tooltip hook branch, real AH payloads, protected functions) rest on the mock; they need
   the RELEASE_CHECKLIST C-xx in-client checks — add: "tooltip lines appear via the hook Forever actually provides".
7. Lua 5.1 leg only in CI; locally the 5.4 emulation passes (232/232) — differences between the two can only show in CI.
8. Coverage is not measured in CI, and child-process code is invisible to `stdcov.py`.
9. `lua_lint.py` with no arguments silently checks 0 files (exit 0); harmless today because it isn't wired into CI, but
   misleading if someone adds it without arguments.


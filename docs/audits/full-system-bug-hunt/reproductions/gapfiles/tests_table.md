| Test file | Status | tests | no-assert | skip/xfail | wall-clock/sleep | mocks | Findings / notes |
|---|---|---|---|---|---|---|---|
| `core/tests/test_ack_protocol.py` | skimmed (assertions) | 7 | 0 | 1 | 0/0 | 0 | Lua round trip skipif no liblua 5.4 (CI installs it) |
| `core/tests/test_addon_datafile.py` | skimmed (assertions) | 9 | 0 | 0 | 0/0 | 0 | — |
| `core/tests/test_addon_lua.py` | skimmed (assertions) | 8 | 0 | 0 | 0/0 | 0 | — |
| `core/tests/test_addon_scan_merge.py` | skimmed (assertions) | 3 | 0 | 0 | 0/0 | 0 | — |
| `core/tests/test_api_advisor.py` | skimmed (assertions) | 26 | 0 | 0 | 0/0 | 1 | TEST-Q-006: no negative grounding case (GAP-003) |
| `core/tests/test_app_update.py` | skimmed (assertions) | 20 | 0 | 0 | 1/1 | 6 | — |
| `core/tests/test_auction_mail.py` | skimmed (assertions) | 3 | 0 | 0 | 0/0 | 0 | — |
| `core/tests/test_auctions_section.py` | skimmed (assertions) | 8 | 0 | 0 | 0/0 | 1 | — |
| `core/tests/test_backfill.py` | skimmed (assertions) | 6 | 0 | 0 | 0/0 | 0 | — |
| `core/tests/test_backup.py` | skimmed (assertions) | 13 | 0 | 0 | 2/1 | 5 | — |
| `core/tests/test_bootstrap.py` | skimmed (assertions) | 5 | 0 | 0 | 0/0 | 0 | — |
| `core/tests/test_calibration.py` | skimmed (assertions) | 11 | 0 | 0 | 0/0 | 1 | — |
| `core/tests/test_cart_check.py` | skimmed (assertions) | 4 | 0 | 0 | 0/0 | 0 | TEST-Q-006: only live prices; GAP-001 (non-live) not covered |
| `core/tests/test_companion_ledger.py` | skimmed (assertions) | 16 | 1 | 0 | 0/0 | 0 | fuzz test asserts by not raising (acceptable) |
| `core/tests/test_craft_budget.py` | skimmed (assertions) | 11 | 0 | 0 | 0/0 | 1 | — |
| `core/tests/test_craft_tracker.py` | skimmed (assertions) | 3 | 0 | 0 | 0/0 | 0 | TEST-Q-006: holding snapshot always after the craft (GAP-005 untested) |
| `core/tests/test_crafting_and_fees.py` | skimmed (assertions) | 13 | 0 | 0 | 0/0 | 0 | — |
| `core/tests/test_crafting_catalog.py` | skimmed (assertions) | 5 | 0 | 0 | 0/0 | 2 | — |
| `core/tests/test_crafting_section.py` | skimmed (assertions) | 6 | 0 | 0 | 0/0 | 1 | budget path tested (PER_PROFESSION patched), rebuild count not (GAP-004) |
| `core/tests/test_cross_ah.py` | skimmed (assertions) | 16 | 0 | 0 | 0/0 | 1 | — |
| `core/tests/test_csrf.py` | skimmed (assertions) | 15 | 0 | 0 | 0/0 | 1 | — |
| `core/tests/test_data_repo_parity.py` | skimmed (assertions) | 4 | 0 | 0 | 0/0 | 0 | — |
| `core/tests/test_datafile_ages.py` | skimmed (assertions) | 3 | 0 | 0 | 0/0 | 0 | — |
| `core/tests/test_datafile_shared_lists.py` | skimmed (assertions) | 2 | 0 | 0 | 0/0 | 1 | — |
| `core/tests/test_deals_section.py` | skimmed (assertions) | 14 | 0 | 1 | 0/0 | 1 | TEST-Q-005: realistic-DB parity test needs GI_DEALS_DB (never in CI) |
| `core/tests/test_demand_v2.py` | skimmed (assertions) | 7 | 0 | 0 | 0/0 | 0 | — |
| `core/tests/test_deposits.py` | skimmed (assertions) | 3 | 0 | 0 | 0/0 | 0 | — |
| `core/tests/test_docs_current.py` | skimmed (assertions) | 4 | 0 | 0 | 0/0 | 0 | — |
| `core/tests/test_e2e_perf.py` | skimmed (assertions) | 4 | 0 | 0 | 1/0 | 1 | marked perf |
| `core/tests/test_engine_logic.py` | skimmed (assertions) | 19 | 0 | 0 | 0/0 | 0 | — |
| `core/tests/test_engines.py` | skimmed (assertions) | 17 | 0 | 0 | 0/0 | 0 | — |
| `core/tests/test_events.py` | skimmed (assertions) | 7 | 0 | 0 | 0/0 | 1 | — |
| `core/tests/test_feature_gaps.py` | skimmed (assertions) | 13 | 0 | 0 | 1/0 | 2 | TEST-Q-004 (l.225 BUNDLED_WAIT_S+2) |
| `core/tests/test_fees_durations.py` | skimmed (assertions) | 14 | 0 | 0 | 0/0 | 0 | — |
| `core/tests/test_flip_tracker.py` | skimmed (assertions) | 6 | 0 | 0 | 0/0 | 1 | — |
| `core/tests/test_forecast.py` | skimmed (assertions) | 8 | 0 | 0 | 0/0 | 0 | — |
| `core/tests/test_guides.py` | skimmed (assertions) | 5 | 0 | 0 | 1/0 | 1 | TEST-Q-006: claim regex (GAP-007) untested |
| `core/tests/test_history_match.py` | skimmed (assertions) | 5 | 0 | 0 | 0/0 | 0 | — |
| `core/tests/test_hours.py` | skimmed (assertions) | 16 | 0 | 0 | 0/0 | 1 | — |
| `core/tests/test_house_match.py` | skimmed (assertions) | 3 | 0 | 0 | 0/0 | 0 | — |
| `core/tests/test_hub.py` | skimmed (assertions) | 12 | 0 | 0 | 0/0 | 1 | — |
| `core/tests/test_hub_history.py` | skimmed (assertions) | 5 | 0 | 0 | 0/0 | 0 | — |
| `core/tests/test_hub_validation.py` | skimmed (assertions) | 15 | 1 | 1 | 0/0 | 3 | TEST-Q-005: real data-repo test needs /tmp/gidata (never in CI); no explicit assert (validator raises) |
| `core/tests/test_import_atomicity.py` | skimmed (assertions) | 10 | 0 | 0 | 1/0 | 5 | — |
| `core/tests/test_import_identity.py` | skimmed (assertions) | 12 | 0 | 0 | 0/0 | 0 | — |
| `core/tests/test_ingame_sections.py` | skimmed (assertions) | 14 | 0 | 0 | 0/0 | 3 | — |
| `core/tests/test_ingame_trust_export.py` | skimmed (assertions) | 11 | 0 | 1 | 0/0 | 0 | Lua step skipif no liblua 5.4 |
| `core/tests/test_intel_section.py` | skimmed (assertions) | 8 | 0 | 1 | 0/0 | 3 | TEST-Q-005: parity test needs GOLDINTEL_PARITY_DB (never in CI) |
| `core/tests/test_item_link_stats.py` | skimmed (assertions) | 4 | 0 | 0 | 0/0 | 2 | TEST-Q-006: only primary stats |
| `core/tests/test_level_guide.py` | skimmed (assertions) | 9 | 0 | 0 | 0/0 | 0 | — |
| `core/tests/test_live.py` | skimmed (assertions) | 5 | 0 | 0 | 3/0 | 1 | — |
| `core/tests/test_logging_setup.py` | skimmed (assertions) | 5 | 0 | 1 | 0/0 | 0 | POSIX-only test |
| `core/tests/test_market_data.py` | skimmed (assertions) | 24 | 0 | 0 | 0/0 | 0 | — |
| `core/tests/test_migrations.py` | skimmed (assertions) | 8 | 0 | 1 | 0/0 | 1 | TEST-Q-001: historical-schema test fails on a shallow clone (CI) |
| `core/tests/test_network_guard.py` | skimmed (assertions) | 5 | 0 | 0 | 0/0 | 0 | — |
| `core/tests/test_ollama.py` | skimmed (assertions) | 8 | 0 | 0 | 0/0 | 1 | — |
| `core/tests/test_parity_features.py` | skimmed (assertions) | 12 | 0 | 0 | 3/0 | 1 | — |
| `core/tests/test_performance_paths.py` | skimmed (assertions) | 16 | 0 | 0 | 0/0 | 6 | marked perf (4) |
| `core/tests/test_pipeline_alerts.py` | skimmed (assertions) | 5 | 0 | 0 | 0/0 | 1 | — |
| `core/tests/test_pipeline_farming.py` | skimmed (assertions) | 5 | 0 | 0 | 0/0 | 1 | — |
| `core/tests/test_pipeline_inventory_health.py` | skimmed (assertions) | 2 | 0 | 0 | 0/0 | 1 | — |
| `core/tests/test_pipeline_sync_index.py` | skimmed (assertions) | 8 | 0 | 0 | 0/0 | 0 | — |
| `core/tests/test_planner_made_items.py` | skimmed (assertions) | 18 | 0 | 0 | 0/0 | 2 | — |
| `core/tests/test_posting.py` | skimmed (assertions) | 6 | 0 | 0 | 0/0 | 2 | — |
| `core/tests/test_recipes_pipeline.py` | skimmed (assertions) | 6 | 0 | 0 | 0/0 | 0 | — |
| `core/tests/test_remote_hardening.py` | skimmed (assertions) | 6 | 0 | 0 | 0/0 | 4 | — |
| `core/tests/test_retention_integrity.py` | skimmed (assertions) | 7 | 0 | 0 | 0/0 | 0 | — |
| `core/tests/test_route_map.py` | skimmed (assertions) | 4 | 0 | 0 | 0/0 | 1 | — |
| `core/tests/test_routes_all.py` | skimmed (assertions) | 6 | 0 | 0 | 0/0 | 1 | — |
| `core/tests/test_secrets_privacy.py` | skimmed (assertions) | 8 | 0 | 0 | 0/0 | 2 | — |
| `core/tests/test_shuffles.py` | skimmed (assertions) | 7 | 0 | 0 | 0/0 | 0 | — |
| `core/tests/test_shutdown.py` | skimmed (assertions) | 2 | 0 | 0 | 0/1 | 0 | — |
| `core/tests/test_signals.py` | skimmed (assertions) | 15 | 0 | 1 | 0/0 | 1 | skip if fixture builder not importable |
| `core/tests/test_silent_excepts.py` | skimmed (assertions) | 2 | 0 | 0 | 0/0 | 0 | — |
| `core/tests/test_sources.py` | skimmed (assertions) | 13 | 0 | 0 | 0/0 | 0 | — |
| `core/tests/test_strategies_can_fire.py` | skimmed (assertions) | 4 | 0 | 0 | 0/0 | 0 | — |
| `core/tests/test_strategy_v2.py` | skimmed (assertions) | 13 | 0 | 0 | 1/0 | 1 | TEST-Q-002 (locks in GB-057, l.227); TEST-Q-004 (unmarked 20 s budget, l.185) |
| `core/tests/test_trust_properties.py` | skimmed (assertions) | 6 | 0 | 0 | 0/0 | 0 | — |
| `core/tests/test_trust_scenarios.py` | skimmed (assertions) | 14 | 0 | 0 | 0/0 | 0 | — |
| `core/tests/test_trust_ui.py` | skimmed (assertions) | 8 | 0 | 0 | 1/0 | 0 | — |
| `core/tests/test_unverified_houses.py` | skimmed (assertions) | 3 | 0 | 0 | 2/0 | 0 | — |
| `core/tests/test_upgrades.py` | skimmed (assertions) | 14 | 0 | 1 | 0/0 | 3 | TEST-Q-006: no rating-stat case (GAP-002); Lua round trip skipped without liblua 5.4 |
| `core/tests/test_version.py` | skimmed (assertions) | 4 | 0 | 0 | 0/0 | 2 | — |
| `core/tests/test_windows_launcher.py` | skimmed (assertions) | 6 | 0 | 0 | 0/0 | 1 | — |
| `core/tests/test_windows_update_signing.py` | skimmed (assertions) | 4 | 0 | 0 | 0/0 | 1 | — |
| `core/tests/test_wire_gaps.py` | skimmed (assertions) | 12 | 0 | 0 | 0/0 | 2 | — |
| `core/tests/test_worker_loops.py` | skimmed (assertions) | 13 | 0 | 0 | 2/0 | 10 | — |
| `core/tests/test_worker_supervision.py` | skimmed (assertions) | 21 | 0 | 1 | 4/5 | 9 | TEST-Q-004 (l.206,434); /proc skip |
| `core/tests/test_worth.py` | skimmed (assertions) | 2 | 0 | 0 | 0/0 | 1 | — |
| `core/tests/test_writer_perf.py` | skimmed (assertions) | 34 | 0 | 1 | 7/7 | 9 | TEST-Q-004 (unmarked wall-clock asserts l.173,337,412,434,635,651); GB-052 test skipped on Windows (TEST-Q-005) |

| Lua test file (tools/addon_test) | Status | test functions | expect calls | Findings / notes |
|---|---|---|---|---|
| `compat51.lua` | skimmed | 0 | 0 | helper (no tests) |
| `mock_wow.lua` | skimmed | 0 | 0 | helper: mock client (GetTime/os.time from MOCK clock) |
| `run.lua` | skimmed | 0 | 2 | runner |
| `tabharness.lua` | skimmed | 0 | 0 | helper |
| `tabs/TabDemo.lua` | skimmed | 0 | 0 | demo tab used by tab tests |
| `test_account_key.lua` | skimmed | 2 | 4 | — |
| `test_ahpanel.lua` | skimmed | 11 | 43 | TEST-Q-007: asserts settings.quickScanBlocked is written (GB-125: never read) |
| `test_bounds.lua` | skimmed | 6 | 21 | — |
| `test_cart_sync.lua` | skimmed | 1 | 3 | — |
| `test_confirm.lua` | skimmed | 10 | 50 | — |
| `test_core.lua` | skimmed | 2 | 4 | — |
| `test_events_merge.lua` | skimmed | 5 | 19 | — |
| `test_features.lua` | skimmed | 12 | 50 | — |
| `test_fees_durations.lua` | skimmed | 7 | 32 | — |
| `test_gear.lua` | skimmed | 3 | 17 | — |
| `test_ingame_trust.lua` | skimmed | 12 | 40 | — |
| `test_ingame_trust_legacy.lua` | skimmed | 5 | 12 | — |
| `test_intel.lua` | skimmed | 6 | 44 | — |
| `test_itemstats.lua` | skimmed | 6 | 39 | — |
| `test_loadtime.lua` | skimmed | 6 | 18 | — |
| `test_perf.lua` | skimmed | 3 | 8 | — |
| `test_posting_v2.lua` | skimmed | 7 | 27 | — |
| `test_press.lua` | skimmed | 7 | 30 | TEST-Q-007: same as test_ahpanel (l.162) |
| `test_prune_skip.lua` | skimmed | 11 | 35 | — |
| `test_route.lua` | skimmed | 13 | 47 | — |
| `test_selling.lua` | skimmed | 11 | 70 | — |
| `test_shell.lua` | skimmed | 11 | 59 | — |
| `test_smallfix.lua` | skimmed | 12 | 35 | — |
| `test_sniper.lua` | skimmed | 11 | 49 | — |
| `test_tab_auctions.lua` | skimmed | 8 | 53 | — |
| `test_tabcraft.lua` | skimmed | 7 | 42 | — |
| `test_tabdeals.lua` | skimmed | 9 | 44 | — |
| `test_tabs.lua` | skimmed | 10 | 56 | TEST-Q-003: l.142 locks in GB-156 (first click sorts descending) |
| `test_tooltip.lua` | skimmed | 10 | 42 | — |
| `test_unverified_house.lua` | skimmed | 2 | 6 | — |
| `test_usual_price.lua` | skimmed | 3 | 9 | — |
| `test_variant_tooltip.lua` | skimmed | 2 | 7 | — |
| `test_zz_export.lua` | skimmed | 1 | 0 | fixture producer: asserted by the Python importer test |

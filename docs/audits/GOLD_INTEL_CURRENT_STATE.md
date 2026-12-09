# Gold Intel: current state (capability map)

Audited: 2026-12-09, commit `3870a5f` (version 0.19.0), read-only. Other workstreams were editing the working copy
during the audit (deposit estimate, competition-aware share, flip scan of every item, an opportunity scoring package,
advisor tools, pipeline hardening); where one touches a row it is marked **in flight**. Line numbers are those of
`3870a5f`.

Labels: **verified** = I read the code or ran the command named; **doc** = stated by a project document, not re-checked;
**not verified** = needs the WoW client, a network endpoint, or a platform I do not have.

## 0. Size and shape (measured with `wc -l`, `grep -c`)

| Thing | Measure |
|---|---|
| Python core `core/goldintel` | 21 packages; largest files: `api/server.py` 2,736 lines, `companion/importer.py` 1,895, `companion/datafile.py` 1,304 |
| API | 147 routes in `App.__init__` (`grep -cE '\("(GET\|POST\|DELETE\|PUT)",' api/server.py`); stdlib `http.server` |
| Dashboard | `web/app.js` 7,040 lines, one file, no build step; `web/app.css` 580; `web/index.html` 40 |
| Addon | 34 Lua files in the TOC, 16,093 lines; largest `AHPanel.lua` 1,596, `Shell.lua` 1,500, `Selling.lua` 1,091 |
| Tests | 173 pytest files, 1,447 test functions at `3870a5f`; 83 Lua test files (510 tests ran); 9 dashboard JS files (111 tests ran) |
| Database | SQLite, WAL; baseline schema 6 plus numbered migrations up to 18 (`db/repository.py` `MIGRATIONS`, `ADDITIVE_STEPS`) |
| Export formats | addon SavedVariables schema 3 (`Core.lua:16`), importer reads 1, 2, 3 (`importer.py:63`) |

## 1. Capability map

Each block: what exists, the data flow, the tests, the known limits. Finding IDs (`GF-nn`) refer to
`GOLD_INTEL_FINDINGS.md`.

### 1.1 Auction-house market intelligence
| | |
|---|---|
| Exists | `market/stats.py` (outlier removal, market value = weighted mean of the cheapest 15% of units), `market/analysis.py` `analyse_item` (current vs history, trends, volatility, flags), `market/quote.py` `TrustModel` (one buy/sell price with confidence, age, basis), `market/watch.py` (shortage and house-wide watches), `market/flow.py` (supply posted vs leaving), `market/shrinkage.py` (thin items), `services/items.py`, `services/signals.py`, `services/itemtip.py` |
| Flow | listings (addon scan, Blizzard snapshot via data repo, own Blizzard sync, auctionhouse.fyi) → `ingest/service.py` batches → `auction_observation` → `market/history.py` rollups (`price_daily`, `price_hourly`) → `analyse_item` → `Services` → `/api/items*`, `/api/signals/*`, `/api/item-tip/*` → `web/app.js` Market Scanner and item page; and → `companion/datafile.py` → `GoldIntelData.lua` → addon tooltips and tabs |
| Tests | `test_market_data.py`, `test_trust_scenarios.py`, `test_trust_properties.py`, `test_signals.py`, `test_item_tip.py`, `test_sub_copper.py`, `test_prefetch_parity.py` |
| Limits | Values come from asks, never from cleared prices (RISKS M2). Freshness windows 2 h Blizzard, 6 h addon (doc: ARCHITECTURE §4). 43% of item ids missing from Forever static data (R7, doc). Blizzard house → ruleset mapping is provisional until `sources/house_match.py` matches a house to your own scan (GF-10) |

### 1.2 Price history and demand
| | |
|---|---|
| Exists | `market/history.py` (daily rollups, live price with freshness), `market/hours.py` (hour of day, hourly candles; 0.19.0), `market/forecast.py` (Kalman forecasts for swing trades), `market/demand.py` (Gamma-Poisson filter over `demand2_daily`), `market/lifecycle.py` (classifier of auctions that vanished between snapshots), `market/expiry.py`, `market/calibration.py` (your own auction outcomes calibrate the classifier and your share), `market/history_match.py`, `market/pairing.py`, hub daily history import (`sources/hub.py`) |
| Flow | consecutive Blizzard snapshots of one house → `lifecycle` pairing at import → `demand2_daily` → `demand.estimate` / `rates_market` → sizing, sell-through, days to sell on every strategy page |
| Tests | `test_demand_v2.py`, `test_calibration.py`, `test_hours.py`, `test_forecast.py`, `test_history_match.py`, `test_hub_history.py`, `test_history_retention.py` |
| Limits | Demand is an estimate with an 80% range; cancellations look like sales (R8). Listing durations 2/8/24 h are assumed (`market/durations.py` `ASSUMED_HOURS`); an earlier audit saw a client record `{1: 2, 2: 4, 3: 24}` in a real file (`docs/audits/full-system-bug-hunt/02a_ADDON_CORE.md:110`) (GF-11). Your share of sales defaults to 25% (`market/demand.py:37`), **in flight** (GF-03). One forecast band width for every horizon (M8) |

### 1.3 Arbitrage and flipping
| | |
|---|---|
| Exists | `flipping/engine.py` `evaluate_flip` and strategies, `services/flips.py` `flips`, `vendor_flips`, `flipping/crossah.py` and `services/crossah.py` (Neutral ⇄ Faction), swing trades (`market/forecast.py`), `market/impact.py` (market impact), `flipping/scorecard.py` (which rules made gold on replay), `flipping/tracker.py` (realised flips from auction mail), `services/track_record.py`, `services/opportunities.py` (one board across 8 strategy kinds, ranked by gold per day; last build kept in `opportunity_snapshot`), `alerts.py` |
| Flow | `price_daily` + live listings → `analyse_item` → `evaluate_flip` (resale = 30-day median, market impact, cut) → deposit risk (`market/expiry.DepositRisk`) → `/api/flips`, `/api/cross-ah`, `/api/vendor-flips`, `/api/swing`, `/api/opportunities` → dashboard; → `companion/ingame/deals.py` → in-game Deals tab; → cart (`cartcheck.py`, `cartalloc.py`) |
| Tests | `test_engines.py`, `test_engine_logic.py`, `test_strategy_v2.py`, `test_strategies_can_fire.py`, `test_cross_ah.py`, `test_tab_a_flips.py`, `test_flip_tracker.py`, `test_opportunities.py`, `test_track_record.py`, `test_vendor_check.py`, `test_bughunt_engine*.py` |
| Limits | At `3870a5f` the flip scan evaluates the 400 items with the most units listed (`services/flips.py:348`, `limit_items=400`); **in flight** (GF-01). Deposits are left out unless learned in game (GF-02, in flight). Mean reversion assumed (M1). No undercut dynamics (GF-04). AH → vendor uses client-confirmed vendor sell prices only (`market/vendor_check.py`); vendor buy prices have no age check (GF-12) |

### 1.4 Crafting and profession profitability
| | |
|---|---|
| Exists | `crafting/profit.py` (line-by-line calculator), `crafting/valuation.py` (price providers), `crafting/ranking.py`, `crafting/safeguards.py`, `crafting/budget.py` (spend a budget, cooldown caps), `crafting/shuffle.py`, `crafting/levelguide.py` (cheapest levelling route), `crafting/madecredit.py`, `crafting/plancredit.py`, `crafting/tracker.py` (what your crafts cost and made), disenchanting (`market/disenchant.py`, `disenchanting/*`), `services/crafting.py` |
| Flow | recipes from the addon's `GetRecipeSchematic` capture (`recipe`) and the data repo's catalogue (`recipe_catalog`, 2,510 rows in the real-data sample) → reagent and output prices from `TrustModel` → `rank` → `/api/crafting`, `/api/craft-plan`, `/api/leveling`, `/api/shuffles`, `/api/disenchant` → Crafting pages; → `companion/ingame/crafting.py` → in-game Crafting tab and profession panel |
| Tests | `test_crafting_and_fees.py`, `test_craft_budget.py`, `test_craft_tracker.py`, `test_crafting_catalog.py`, `test_crafting_section.py`, `test_planner_made_items.py`, `test_level_guide.py`, `test_shuffles.py`, `test_de_rates.py`, `test_disenchant_tracker.py`, `test_recipes_pipeline.py` |
| Limits | No time per craft; cooldowns limit only the budget plan and levelling (`crafting/budget.py:93-141`, `services/crafting.py:499`) (GF-05). Overview "Best crafting" ignores skill (M5). Skill-up formula is the classic one, unverified (R15). Limited-stock vendor recipes are stored (`vendor_price.limited`) and filtered out everywhere (`db/app_repo.py:329`) (GF-07) |

### 1.5 Farming and route valuation
| | |
|---|---|
| Exists | `farming/engine.py` (gold per hour from recorded sessions, rankings, route planner), `farming/realized.py` (coin plus AH sales matched to looted items), `farming/route_value.py` (theoretical gold per loop from drop rates, needs your speed and time per kill), Everloot world data (`sources/everloot_sync.py`), QuestieDB quest items (`sources/questdb.py`), addon `Farming.lua`, `RouteMap.lua`, `World.lua` |
| Flow | addon session (bag deltas, coin) → importer `_import_sessions`, `_import_drops` → `farm_session`, `loot_table_entry` → `/api/farming`, `/api/world`, `/api/route/*` → Farming pages; active route → `GoldIntelData.lua` |
| Tests | `test_pipeline_farming.py`, `test_route_map.py`, `test_engines.py`, `tools/addon_test/test_route.lua`, `test_tabd_route.lua` |
| Limits | Rankings use only your own sessions; confidence n/(n+2) capped at 0.85 (`trust_rows.py:21`). No bag-capacity or vendor-trip model (M6). The only place a gold-per-hour figure exists (GF-05). `RELEASE_CHECKLIST.md` "Known limitations" both says realised sales are matched and that they are not (GF-18) |

### 1.6 Inventory, deposits, auctions and mail
| | |
|---|---|
| Exists | importer `_import_character` (bags, bank, mail, own auctions, gear), `_import_mail` with mail fingerprints, `_import_deposits`, `_import_durations`; `market/deposits.py` (deposits learned in game), `market/owned.py`, `services/auctions.py` (My auctions), `posting.py` (posting rules and cost floor for the addon), `inventory_health.py` (days of cover, aged stock), `worth.py` (net worth), addon `Mail.lua`, `Deposits.lua`, `Selling.lua`, `Collectors.lua` |
| Flow | addon collectors → SavedVariables → `svparser` → `importer` (one transaction per file, per-section savepoints, ack written back through `GoldIntelData.ack`) → `inventory_snapshot`, `auction_mail`, deposits tables → `/api/my-items`, `/api/my-auctions`, `/api/inventory-health`, `/api/characters` |
| Tests | `test_import_atomicity.py`, `test_import_identity.py`, `test_import_poison.py`, `test_mail_identity_roundtrip.py`, `test_auction_mail.py`, `test_deposits.py`, `test_ack_protocol.py`, `test_pipeline_inventory_health.py`, `test_posting.py`, `test_owned_unit.py`, `test_worth.py`, Lua `test_mail_identity.lua`, `test_prune_skip.lua`, `test_owned_merge.lua` |
| Limits | The deposit formula is unpublished; refund on sale is assumed (`fees.py` `quote`, checklist C-29). Mail identity relies on `daysLeft` precision (S1, not verified). Inventory snapshots: newest 10 plus one per day for 30 days (`maintenance.py:52-53`) |

### 1.7 Capital allocation
| | |
|---|---|
| Exists | `flipping/capital.py` (profit per gold-day ranking, per-item and per-group caps), `cartalloc.py` ("Fit to my capital", mirrored in `addon/GoldIntel/CartFit.lua`), `/api/capital/plan`, `/api/capital/rank`, `/api/capital/rank-crafts`, `/api/cart/allocation`, the board's `gpd_k` (gold per day per 1,000 gold tied up) |
| Tests | `test_engines.py`, `test_cartalloc.py`, `test_cart_check.py`, `test_cart_game.py`, Lua `test_cart_fit.lua` |
| Limits | Sizing uses the default share where yours is not measured (GF-03). No portfolio-level correlation or opportunity cost of the player's time (GF-05) |

### 1.8 Gold ledger
| | |
|---|---|
| Exists | `ledger/ledger.py` (transactions with provenance, cross-source de-duplication within 60 s, alt transfers, summaries), `services/ledger.py`, manual transactions, positions, `/api/ledger`, `/api/portfolio`; addon money events with UI context (`Collectors.lua`) |
| Tests | `test_companion_ledger.py`, `test_tab_a_ledger.py`, `test_engines.py` |
| Limits | Categories inferred from UI context carry lower confidence (`ledger.py:87-90`). Secret values could block money reads (R5, A7, not verified) |

### 1.9 AI advisor
| | |
|---|---|
| Exists | `advisor/router.py` (tool selection, rule-based answer), `advisor/tools.py` (18 read-only tools at `3870a5f`, schema-checked), `advisor/grounding.py` (every money amount, percentage and quantity must match this turn's tool data), `advisor/providers.py` (Anthropic, OpenAI-compatible, Ollama), `advisor/streaming.py`, `advisor/prefs.py`, `advisor/metrics.py`, `advisor/eval/` (40 scenarios) |
| Flow | question → router picks tools → tools call `Services` (rows carry `observed_at`, `data_age`, `basis`, `confidence`, `stale`) → provider or rule-based text → grounding flags `[unverified]` → `/api/chat`, `/api/advisor/stream` |
| Tests | `test_advisor_router.py`, `test_advisor_tools.py`, `test_advisor_grounding.py`, `test_advisor_streaming.py`, `test_advisor_eval.py`, `test_api_advisor.py`, `test_ollama.py` |
| Limits | No real model runs in CI; offline eval measures router, tools and grounding only (`docs/ADVISOR_EVAL.md`); checklist N5 is open (GF-21). **In flight**: more tools, a strategy knowledge base (`strategy_kb.py`) |

### 1.10 Companion dashboard
| | |
|---|---|
| Exists | `web/app.js`: trust badge on every recommendation row, hand-drawn SVG charts and hourly candles, Trading Desk, Market Scanner, Flipping, Neutral ⇄ Faction, Cart, Crafting, Planner, Farming, Routes, Ledger, Portfolio, Characters, Advisor, Shuffles, Alerts, Vendor flips, Opportunities, My auctions, Disenchanting, Upgrades, Shopping list, Inventory health, Scorecard, Guides, Settings; design tokens in `web/app.css` (0.18.0) |
| Flow | `fetch` with a page token → `App._cached` (response cache keyed by a data fingerprint, serves the kept copy while rebuilding) → `Services` memo → JSON |
| Tests | 9 files under `tools/web_test` run in node with a tiny DOM (111 tests ran, see `RELEASE_READINESS.md`); `tools/ui_smoke.js` (Playwright, CI job `ui-smoke`); `test_dashboard_*_js.py`, `test_trust_ui.py`, `test_layout.py` |
| Limits | One 7,040-line global script; tests reach its internals through `vm` (GF-14). First paint of heavy pages on a large database is seconds when the cache is cold (GF-08) |

### 1.11 In-game addon
| | |
|---|---|
| Exists | Collectors (scan via `ReplicateItems`, searches, mail, professions, inventory, vendor prices, loot, disenchants), one-press AH actions (`Press.lua`: one request per hardware press), AH panel and cart (`AHPanel.lua`), selling and posting helper (`Selling.lua`), sniper, tooltips, tabs fed by `GoldIntelData.lua` (`TabDeals`, `TabCraft`, `TabAuctions`, `TabIntel`), route map, options, diagnostics (`/gi diag`) |
| Flow | game → `GoldIntelDB` (SavedVariables, written at logout or `/reload`) → app; app → `GoldIntelData.lua` (`companion/datafile.py`, `companion/ingame/*`, contract `docs/INGAME_TABS.md`) → addon at login or reload. No network from the addon |
| Tests | `python3 tools/luarun.py`: WoW API mock (`tools/addon_test/mock_wow.lua`), 510 tests; `tools/lua_lint.py`; round-trip tests through pytest (`test_addon_lua.py`, `test_ingame_sections.py`, `test_schema_compat_roundtrip.py`) |
| Limits | The mock is not the client: about 100 in-client checks are open in `docs/RELEASE_CHECKLIST.md` (GF-06). TOC interface `16001` (doc: ARCHITECTURE §2). A built-in copy of the cut table exists for use without an app file (`Data.lua:501`) |

### 1.12 Shared auction database and ingestion
| | |
|---|---|
| Exists | data repo fetcher (`data-repo/fetch.py`, `lifecycle.py`, `recipes.py`; GitHub Action `snapshot.yml`, cron every 3 h with an hourly loop inside), `sources/hub.py` (manifest, sha256 per payload, raw.githubusercontent.com only), `sources/hub_validate.py` (value checks), `sources/own_sync.py` (your own houses straight from Blizzard when the hub falls behind), `sources/blizzard.py`, `sources/community.py` (auctionhouse.fyi, Everloot), `sources/shared_sales.py` and `collector/` (opt-in pooled sales, Cloudflare Worker), `ingest/` (parsers, validation, dedup, variants), retention and archive (`maintenance.py`, `db/archive.py`), health (`db/health.py`, `db/plans.py`) |
| Flow | Blizzard API → data repo `data` branch → hub worker → `IngestService` → `auction_observation`, `price_daily`, `demand2_daily`, `recipe_catalog`, `catalog_item` → rollups and pairing after commit (`writer.py` post-commit jobs) |
| Tests | `test_hub.py`, `test_hub_validation.py`, `test_hub_history.py`, `test_data_repo_parity.py`, `test_sources.py`, `test_backfill.py`, `test_shared_sales.py`, `test_collector_js.py`, `test_db_archive.py`, `test_db_health.py`, `test_db_plans.py`, `test_retention_integrity.py`; CI job `parity` validates the published `data` branch files |
| Limits | Trust is integrity only (sha256 proves arrival, not truth; value checks bound it). The local checkout of the data repo's `main` differs from the app's `data-repo/` copies (GF-09). GitHub pauses schedules after 60 days without activity (doc: data repo README). Blizzard terms: refresh or delete within 30 days (doc). **In flight**: pipeline hardening |

## 2. Cross-cutting

| Area | State |
|---|---|
| Fees | One cut table `fees.CUT_RATES` (5% faction, 15% neutral), guarded by `core/tests/test_fees_durations.py` (GI-061). `fees.py:21` names `tests/test_fees_single_source.py`, which does not exist (GF-18). Cut rounded up |
| Trust on rows | `trust_rows.py`, `market/quote.py`; dashboard badge; `tools/ui_smoke.js` asserts a badge on every recommendation row |
| Concurrency | One writer queue with priorities (`writer.py`), user saves first; post-commit jobs coalesced; workers supervised (`supervisor.py`) |
| Caching | response cache (96 MB) and services memo (64 MB) bounded by estimated bytes (`memsize.py`); reference cache (`db/refcache.py`); analysis cache bounded by 20,000 entries (`market/analysis.py:194`); page warmer (`workers/warmer.py`, `api/warmproc.py`) |
| Security | local sign-in (`api/localauth.py`), CSRF and security headers (`api/httpguard.py`), remote LAN view (`api/remote.py`), secrets in Keychain or `settings.env` (`secrets_store.py`), log masking (`logsetup.py`), backups and recovery mode (`backup.py`, `recovery.py`) |
| Releases | Mac installer and LaunchAgent, Windows PyInstaller + Inno Setup (unsigned, `docs/WINDOWS.md`), Docker image (python:3.13-slim, non-root) |

## 3. Forever-specific systems: present or absent

Checked with `grep -rniE "black ?market|craftsman|waylaid|merchant'?s favor|camping|legacy perk"` over
`core/goldintel`, `addon`, `web`: no match in code at `3870a5f` (one unrelated sentence in `guides/library.json`).

| System | In code | Note |
|---|---|---|
| AH cut 5% / 15% | yes, verified in client 2026-11-13 (doc) | `fees.py` |
| Blackwater neutral houses | yes | `markets.py`, subzone detection unverified (A8) |
| Black Market fixed-price vendor | no | GF-07 |
| Craftsman's Writs | no | GF-07 |
| Waylaid Crates | no | GF-07 |
| Merchant's Favor | no | GF-07 |
| Limited-stock vendor recipes | data column only (`vendor_price.limited`), filtered out | GF-07 |
| Camping, Legacy perks | no | GF-07 |

No mechanic of these systems is asserted here: the app must capture or source verified data before modelling any of
them (CLAUDE.md, economic integrity).

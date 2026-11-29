# 01 — Repository inventory and project map

Agent: inventory. Snapshot: `/home/claude/bughunt/src` (main @ f739b56, read-only). Every number below was
measured on the snapshot (`wc -l`, AST/regex scans and live runs); the scripts are in
`/home/claude/bughunt/work/inventory/` (`files.tsv`, `routes.py`, `pydead.py`, `pyimports.py`, `luadead.py`,
`luacalls.py`, `loadorder.py`, `settings_xref.py`, `tables.py`, `testmap.py`, `luacov.py`, `gen_tables.py`).
Defect candidates found by the wiring analysis are in §12 (IDs in the 9xx range so they never collide with the
other agents' numbering). Bugs outside wiring/coverage are left to their owners.

## 1. Totals

| Measure | Count |
|---|---|
| Files in the snapshot (excluding `.git/`; `__pycache__/` are gitignored run artefacts) | **343** |
| Python files / lines | 223 / 51,654 (production `core/goldintel` 115 files / 30,929 lines; tests 94 / 17,948; tools 9; data-repo 3; windows 1) |
| Lua files / lines | 70 (addon 31 / 11,098; offline tests + mock + harness 38 / 5,219; test fixture 1 / 217) |
| JavaScript | 2 (`web/app.js` 4,540; `tools/ui_smoke.js` 100) |
| SQL | 1 (`core/goldintel/db/schema.sql`, 913 lines) |
| Other source | Swift 1 (227), Bash 5 (485), CSS 1 (205), HTML 1 (67), Inno Setup 1 (76), XML 1, TOC 1 |
| Config / data | YAML 4, TOML 2, JSON 2, gzip-JSON 1, dotfiles 4, text 3, Dockerfile 1, images 2 |
| Docs (Markdown) | 17 (14 in `docs/`, 3 READMEs) |
| HTTP API routes (`App.routes`) | **128** (74 GET, 54 POST) + 3 outside the table (`GET /api/csrf`, `GET /healthz`, static files) |
| Dashboard views (`route(...)` in web/app.js) | **32** (31 in the nav, plus `item`) |
| Addon window pages | 10 core pages + 4 data-file tabs = 14; plus the AH-attached panel, options panel, minimap button, route overlay, profession panel, mail bar, toasts |
| SQLite tables / extra indexes (schema.sql) | **71 / 17**, plus 6 indexes created in code (`ux_addon_diagnostic`, `ux_character_guid`, `ux_quality_issue_day`, `ux_obs_batch_ref`, `ix_obs_batch_ref`, `ix_obs_item_time` rebuild) |
| Migrations | baseline `SCHEMA_VERSION = 6` + numbered steps 7, 8, 9 + 20 `ADDED_COLUMNS` + 3 inline legacy rebuilds (v5 inventory_snapshot, v6 quality issues, "v7" price_alert) |
| Python tests | 94 files, 823 `def test_`, **1,066 collected** (1,064 run + 2 skipped) |
| Lua tests | 33 `test_*.lua` files, **232 tests** |
| CI workflows | 3 (`.github/workflows/ci.yml`, `windows-installer.yml`, `data-repo/.github/workflows/snapshot.yml`) |

## 2. Applications

| # | Application | Entry point(s) | Directories | Runtime |
|---|---|---|---|---|
| 1 | **In-game addon** "GoldIntel" 0.12.0 | `addon/GoldIntel/GoldIntel.toc` (31 Lua files in TOC order), `Bindings.xml` | `addon/GoldIntel/` | WoW: Forever 1.60.1, Interface 16001, Lua 5.1 |
| 2 | **Companion core** (Python package `goldintel`, stdlib only) | `python -m goldintel.cli <cmd>` (`import-sv, watch, import-obs, sync-blizzard, sync-items, sync-ahfyi, sync-everloot, sync-hub, rollup, rekey-variants, serve, selftest, backup`) | `core/goldintel/` | Python ≥ 3.11 |
| 3 | **Local HTTP API + dashboard** | `cli serve` → `api/server.py` `serve()` (ThreadingHTTPServer, 128 routes, background workers) | `core/goldintel/api/`, `web/` | browser / WebKit |
| 4 | **Web dashboard SPA** | `web/index.html` + `web/app.js` (hash router, 32 views) | `web/` | vanilla JS, no build |
| 5 | **Data-repo pipeline** (separate GitHub repo "gold-intel-database") | `data-repo/fetch.py`, `recipes.py`, Action `snapshot.yml` (every 3 h, hourly loop 5.5 h, force-push `data` branch) | `data-repo/` | GitHub Actions, Python 3.12 |
| 6 | **Windows packaging** | `windows/goldintel_win.py` (tray/app window, addon install/update, `--service`, `--selftest`, `--update`), PyInstaller + Inno Setup via `windows-installer.yml` | `windows/` | Windows, frozen Python 3.12 |
| 7 | **Mac packaging** | `start-mac.command`, `macos/install.command` (app bundle + LaunchAgent), `GoldIntelApp.swift` (AppKit+WebKit window), `app-launcher.sh`, `uninstall.command` | `macos/`, root | macOS |
| 8 | **Hosted mode** | `Dockerfile` (python:3.13-slim, `cli serve`), `render.yaml`, Railway (docs/DEPLOYMENT.md); token sign-in, scheduled Blizzard sync, remote push | root | Docker |
| 9 | **Dev tooling** | `tools/luarun.py`, `lua_lint.py`, `stdcov.py`, `mypy_ratchet.py`, `gen_api_docs.py`, `check_version.py`, `lock_build_deps.py`, `make_sample_db.py`, `make_perf_db.py`, `bench_api.py`, `ui_smoke.js` | `tools/` | — |

## 3. Directory map

| Directory | Files | Lines | Contents |
|---|---|---|---|
| `/` (root) | 8 | 375 | README, Dockerfile, render.yaml, ruff.toml, .env.example, .gitignore, .dockerignore, start-mac.command |
| `.github/workflows/` | 2 | 263 | CI and Windows release |
| `addon/GoldIntel/` | 34 | 11,223 | the addon (31 Lua + TOC + Bindings.xml + README) |
| `core/` | 2 | 288 | pyproject.toml, mypy-baseline.txt |
| `core/goldintel/` (top-level modules) | 28 + 1 | 7,784 | services (2,931), events, alerts, writer, backup, recovery, maintenance, appupdate, cli, posting, privacy, secrets_store, supervisor, … |
| `core/goldintel/api/` | 5 | 3,131 | server (2,590), remote, httpguard, warmproc |
| `core/goldintel/advisor/` | 3 | 935 | LLM advisor + providers (Anthropic, OpenAI-compatible, Ollama) |
| `core/goldintel/companion/` (+ `ingame/`) | 11 | 4,044 | importer, svparser, datafile, autowatch, trustexport, 4 in-game section builders |
| `core/goldintel/sources/` | 12 | 2,324 | Blizzard, hub (data repo), hub_validate, Everloot (community, everloot_sync), ahfyi backfill, QuestDB, catalog_fetch, own_sync, house_match, http |
| `core/goldintel/ingest/` | 4 | 473 | parsers (CSV/JSON/Blizzard/ahfyi), variants, IngestService |
| `core/goldintel/db/` | 4 | 1,852 | schema.sql, repository (migrations), app_repo |
| `core/goldintel/market/` | 19 | 5,136 | analysis, calibration, demand, deposits, disenchant, durations, expiry, flow, forecast, history(_match), hours, impact, lifecycle, quote, shrinkage, stats, watch |
| `core/goldintel/crafting/` | 12 | 2,390 | profit, valuation, ranking, budget, shuffle, leveling, levelguide, madecredit, plancredit, safeguards, tracker |
| `core/goldintel/flipping/` | 6 | 1,663 | engine, crossah, capital, scorecard, tracker |
| `core/goldintel/farming/`, `ledger/`, `gear/`, `guides/` | 4+2+4+3 | 608+213+1,013+386 | engines; guides library.json |
| `core/goldintel/data/` | 2 | — | bundled recipes.json.gz + meta |
| `core/tests/` (+ `fixtures/`) | 95 | 18,165 | pytest suite, harnesses (ingame_harness, farming_fixture, ingame_demo_section), SV fixture |
| `tools/` | 11 | 1,203 | dev tooling |
| `tools/addon_test/` (+ `tabs/`) | 38 | 5,219 | Lua offline tests, `mock_wow.lua`, `compat51.lua`, `run.lua`, `tabharness.lua`, `tabs/TabDemo.lua` |
| `web/` | 3 | 4,812 | dashboard |
| `windows/` | 6 | 953 (+icon) | launcher, installer, release script, build requirements |
| `macos/` | 5 | 1,360 (+icon) | Mac app and scripts |
| `data-repo/` (+ `.github/workflows/`) | 6 | 1,243 | fetcher, recipes builder, lifecycle (byte copy), workflow |
| `docs/` | 14 | 1,294 | ADDON_SETUP, API (generated table), ARCHITECTURE, CONTRIBUTING, DATABASE, DEPLOYMENT, INGAME_TABS, INSTALLATION, PRIVACY, RELEASE_CHECKLIST, RISKS, ROADMAP, USER_GUIDE, WINDOWS |

## 4. Every source file

Lines from `wc -l`; role from the file's own docstring / header comment (Python, Lua, JS) or from reading it. Owner = the bug-hunt agent that owns the file (AUDIT_PROGRESS.md).

### Root, CI and hosted mode — 10 files

| File | Lines | Language | Component | Role | Owner |
|---|---|---|---|---|---|
| `.dockerignore` | 11 | config | Hosted mode | Docker build-context exclusions (hosted mode) | security |
| `.env.example` | 12 | config | Repo config | Template of environment variables (secrets, provider, DB path) | security |
| `.github/workflows/ci.yml` | 82 | YAML | CI | CI: pytest (3.11/3.12), luarun on Lua 5.1 + 5.4-emulation, ruff, mypy ratchet, version, API docs | inventory |
| `.github/workflows/windows-installer.yml` | 181 | YAML | CI | Windows release: CI gate, release_decide, PyInstaller, self-test, Inno Setup, signing, checksum | security |
| `.gitignore` | 13 | config | Repo config | Git ignore list | inventory |
| `Dockerfile` | 22 | Dockerfile | Hosted mode | Hosted-mode container image (Railway/Render) | security |
| `README.md` | 41 | Markdown | Repo config | Project overview | inventory |
| `render.yaml` | 31 | YAML | Hosted mode | Render Blueprint for hosted mode | security |
| `ruff.toml` | 8 | TOML | Repo config | ruff lint config (rule set F) | inventory |
| `start-mac.command` | 168 | Bash | Mac packaging | Mac source-checkout launcher (venv-free, starts server) | security |

### Addon (`addon/GoldIntel/`) — 34 files

| File | Lines | Language | Component | Role | Owner |
|---|---|---|---|---|---|
| `addon/GoldIntel/AHButton.lua` | 147 | Lua | Addon | A "Gold Intel" scan button on the Auction House window, and a record of your own auctions. | addoncore |
| `addon/GoldIntel/AHPanel.lua` | 718 | Lua | Addon | The Gold Intel panel at the Auction House: | addonui |
| `addon/GoldIntel/Bindings.xml` | 9 | XML | Addon | Key bindings: Next/Post/Cancel/Buy/Search/Sniper (one press = one request) | addonui |
| `addon/GoldIntel/Bounds.lua` | 130 | Lua | Addon | Keeps SavedVariables bounded (GI-039), so /reload and logout stay fast even when the app hasn't | addoncore |
| `addon/GoldIntel/Collectors.lua` | 514 | Lua | Addon | Collectors: money, professions, recipes (with exact reagent quantities), inventory, vendors. | addoncore |
| `addon/GoldIntel/Core.lua` | 312 | Lua | Addon | Gold Intel: core namespace, saved data, events, safe-call helpers. | addoncore |
| `addon/GoldIntel/Data.lua` | 681 | Lua | Addon | Price data from the Gold Intel app (GoldIntelData.lua, rewritten by the app and read by WoW at | addoncore |
| `addon/GoldIntel/Deposits.lua` | 234 | Lua | Addon | Learn the AH deposit in game. Read-only: asks the client what a posting would cost, and notes what | addoncore |
| `addon/GoldIntel/Diagnostics.lua` | 101 | Lua | Addon | Diagnostics: checks which APIs exist on this client and disables unsupported features. | addoncore |
| `addon/GoldIntel/Extras.lua` | 451 | Lua | Addon | Small helpers around the edges: | addonui |
| `addon/GoldIntel/Farming.lua` | 118 | Lua | Addon | Farming sessions. Item gains are measured as bag-count increases (not by parsing loot chat, | addoncore |
| `addon/GoldIntel/Gear.lua` | 337 | Lua | Addon | Gear: what each character wears and how its talent points are spent, for the app's "Upgrades for | addoncore |
| `addon/GoldIntel/GoldIntel.toc` | 40 | WoW TOC | Addon | Addon manifest: Interface 16001, SavedVariables, load order of 31 Lua files | addonui |
| `addon/GoldIntel/GoldIntelData.lua` | 2 | Lua | Addon | Replaced by the Gold Intel app with current prices (Settings -> In-game data). Until then the | integration |
| `addon/GoldIntel/Helpers.lua` | 117 | Lua | Addon | Small helpers around town: | addoncore |
| `addon/GoldIntel/Mail.lua` | 141 | Lua | Addon | Auction mail: sales ("Auction successful"), purchases (won/bought), expired and cancelled auctions. | addoncore |
| `addon/GoldIntel/Options.lua` | 251 | Lua | Addon | Minimap button (drag it around the minimap) and the options panel (Game Menu > Options > AddOns > | addonui |
| `addon/GoldIntel/Press.lua` | 101 | Lua | Addon | One key or mouse press, one Auction House request. | addoncore |
| `addon/GoldIntel/Professions.lua` | 132 | Lua | Addon | Profit in the profession window: a panel beside it listing your recipes by profit (cost and | addoncore |
| `addon/GoldIntel/README.md` | 76 | Markdown | Addon | Addon readme | addonui |
| `addon/GoldIntel/RouteMap.lua` | 496 | Lua | Addon | Farming route on the game's own world map, with turn-by-turn stops. | addonui |
| `addon/GoldIntel/Scanner.lua` | 314 | Lua | Addon | Auction House scanner. Starts only on your press (the Gold Intel scan button or the Scan page's | addoncore |
| `addon/GoldIntel/Selling.lua` | 873 | Lua | Addon | Working the Auction House: Post next, Cancel next, Buy, Search next. | addoncore |
| `addon/GoldIntel/Shell.lua` | 989 | Lua | Addon | The Gold Intel window: one place for everything. | addonui |
| `addon/GoldIntel/Sniper.lua` | 402 | Lua | Addon | Sniper: reads the Auction House's browse list (the cheapest listing of every item) while you | addoncore |
| `addon/GoldIntel/Style.lua` | 636 | Lua | Addon | Gold Intel's look: one small widget kit so every window feels the same. | addonui |
| `addon/GoldIntel/TabAuctions.lua` | 535 | Lua | Addon | My auctions & trackers (P5-05; contract: docs/INGAME_TABS.md; app side: companion/ingame/auctions.py). | addonui |
| `addon/GoldIntel/TabCraft.lua` | 447 | Lua | Addon | Crafting & planner (P5-04; contract: docs/INGAME_TABS.md). The app writes GoldIntelData.ext.crafting | addonui |
| `addon/GoldIntel/TabDeals.lua` | 276 | Lua | Addon | Deals & flips (audit P5-03; contract: docs/INGAME_TABS.md). The dashboard's Flip & trade lists, per | addonui |
| `addon/GoldIntel/TabIntel.lua` | 297 | Lua | Addon | Item intel (P5-02; contract docs/INGAME_TABS.md): the app's item page, in game, for the items that | addonui |
| `addon/GoldIntel/Tabs.lua` | 572 | Lua | Addon | In-game tabs fed by the app's data file (P5-01; contract: docs/INGAME_TABS.md). | addonui |
| `addon/GoldIntel/Tooltip.lua` | 227 | Lua | Addon | Item tooltips: market value, cheapest listing, demand, signal, the Neutral house, crafting and | addoncore (data) + addonui (render) |
| `addon/GoldIntel/UI.lua` | 299 | Lua | Addon | Pages of the Gold Intel window (Shell.lua): Home, Scan, Farm, Route and Settings. | addonui |
| `addon/GoldIntel/World.lua` | 248 | Lua | Addon | World positions for farming routes, recorded from your own play. | addoncore |

### Companion core (`core/goldintel/`) — 119 files

| File | Lines | Language | Component | Role | Owner |
|---|---|---|---|---|---|
| `core/goldintel/__init__.py` | 0 | Python | Companion core | package marker (empty) | companion |
| `core/goldintel/advisor/__init__.py` | 0 | Python | Advisor (LLM) | package marker (empty) | companion |
| `core/goldintel/advisor/advisor.py` | 643 | Python | Advisor (LLM) | AI gold-making advisor. | companion |
| `core/goldintel/advisor/providers.py` | 292 | Python | Advisor (LLM) | Model providers. | companion |
| `core/goldintel/alerts.py` | 297 | Python | Companion core | Deal alerts: after new data arrives, find deals worth telling you about, announce each one once (dashboard badge, a macOS notification, and optionally a Discord… | companion |
| `core/goldintel/api/__init__.py` | 0 | Python | Companion API | package marker (empty) | companion |
| `core/goldintel/api/httpguard.py` | 109 | Python | Companion API | Request checks for the local HTTP API (CSRF, framing, header robustness). | security |
| `core/goldintel/api/remote.py` | 261 | Python | Companion API | Read-only remote view: open the dashboard on a phone or tablet on your home network. | security |
| `core/goldintel/api/server.py` | 2590 | Python | Companion API | Local HTTP API + static dashboard, standard library only. | companion |
| `core/goldintel/api/warmproc.py` | 171 | Python | Companion API | Pre-building pages in a separate, low-priority Python process (GI-052, roadmap P4-04). | companion |
| `core/goldintel/appupdate.py` | 563 | Python | Companion core | Windows app updates: new installers are published as releases of the public data repo (tag app-vX.Y.Z, asset GoldIntel-Setup-X.Y.Z.exe plus its .sha256) by the … | security |
| `core/goldintel/backup.py` | 478 | Python | Companion core | Database backups, restore and a safe start (GI-020). | dbperf |
| `core/goldintel/cartcheck.py` | 187 | Python | Companion core | Cart lines: the price each line was planned on, how old that price is, the expected profit, and a re-check against the latest data. | engine |
| `core/goldintel/cli.py` | 290 | Python | Companion core | Command line: python -m goldintel.cli <command> [options] | companion |
| `core/goldintel/companion/__init__.py` | 0 | Python | Companion integration | package marker (empty) | integration |
| `core/goldintel/companion/autowatch.py` | 203 | Python | Companion integration | In-process SavedVariables watcher used by the server (no separate terminal/process). | integration |
| `core/goldintel/companion/datafile.py` | 952 | Python | Companion integration | GoldIntelData.lua: what the in-game addon knows about prices. | integration |
| `core/goldintel/companion/importer.py` | 1219 | Python | Companion integration | Import a GoldIntel SavedVariables export (schema v1/v2) into the platform database. | integration |
| `core/goldintel/companion/ingame/__init__.py` | 213 | Python | Companion integration | In-game sections of GoldIntelData.lua: one module per in-game tab, written under GoldIntelData.ext. | integration |
| `core/goldintel/companion/ingame/auctions.py` | 296 | Python | Companion integration | In-game "My auctions & trackers" tab (P5-05; | integration |
| `core/goldintel/companion/ingame/crafting.py` | 292 | Python | Companion integration | In-game Crafting & planner tab (P5-04; | integration |
| `core/goldintel/companion/ingame/deals.py` | 169 | Python | Companion integration | In-game "Deals & flips" tab (audit P5-03; | integration |
| `core/goldintel/companion/ingame/intel.py` | 246 | Python | Companion integration | Item intel in game (P5-02): the dashboard's item page, compact, for the items that matter. | integration |
| `core/goldintel/companion/svparser.py` | 220 | Python | Companion integration | Safe parser for WoW SavedVariables files. | integration |
| `core/goldintel/companion/trustexport.py` | 234 | Python | Companion integration | In-game trust fields for GoldIntelData.lua (GI-004, GI-040; | integration |
| `core/goldintel/crafting/__init__.py` | 0 | Python | Engine: crafting | package marker (empty) | engine |
| `core/goldintel/crafting/budget.py` | 343 | Python | Engine: crafting | Spend a materials budget on crafting: how many of which crafts, and what to buy. | engine |
| `core/goldintel/crafting/levelguide.py` | 246 | Python | Engine: crafting | Profession levelling guide: the cheapest expected route from one skill to another, over every recipe of the profession (not only the ones a character knows), so… | engine |
| `core/goldintel/crafting/leveling.py` | 117 | Python | Engine: crafting | Profession leveling planner: cheapest expected route from current to target skill. | engine |
| `core/goldintel/crafting/madecredit.py` | 117 | Python | Engine: crafting | What the items you make while levelling are worth to you, per craft: kept (nothing), sold to a vendor, sold on the AH (after the cut) or disenchanted (the expec… | engine |
| `core/goldintel/crafting/plancredit.py` | 89 | Python | Engine: crafting | Profession Planner: the AH credit for what you make, capped by what the AH will actually buy (ENG-011). | engine |
| `core/goldintel/crafting/profit.py` | 204 | Python | Engine: crafting | Crafting profitability calculator: transparent, line-by-line, with assumptions. | engine |
| `core/goldintel/crafting/ranking.py` | 246 | Python | Engine: crafting | Crafting opportunity ranking (Prompt 3): scores computed CraftResults with market context and produces the named lists. | engine |
| `core/goldintel/crafting/safeguards.py` | 159 | Python | Engine: crafting | Price safeguards for crafting: each recipe gets checks saying when its numbers can't be trusted. | engine |
| `core/goldintel/crafting/shuffle.py` | 363 | Python | Engine: crafting | Profession shuffles: multi-step conversions that turn something you can buy into something worth more. | engine |
| `core/goldintel/crafting/tracker.py` | 243 | Python | Engine: crafting | Craft tracker: what your crafts cost and what they made. | engine |
| `core/goldintel/crafting/valuation.py` | 263 | Python | Engine: crafting | Price providers used to value reagents and crafted outputs. | engine |
| `core/goldintel/data/recipes.json.gz` | binary | gzip (JSON) | Bundled data | Bundled recipe/item catalogue snapshot (offline first run) | integration |
| `core/goldintel/data/recipes.meta.json` | 11 | JSON | Bundled data | Provenance of the bundled catalogue | integration |
| `core/goldintel/db/__init__.py` | 0 | Python | Database | package marker (empty) | dbperf |
| `core/goldintel/db/app_repo.py` | 237 | Python | Database | Repository methods for reference and user data (mixed into SQLiteRepository). | dbperf |
| `core/goldintel/db/repository.py` | 702 | Python | Database | Repository: SQLiteRepository and the `Repository` protocol. | dbperf |
| `core/goldintel/db/schema.sql` | 913 | SQL | Database | SQLite schema: 71 tables, 17 extra indexes (baseline v6) | dbperf |
| `core/goldintel/events.py` | 331 | Python | Companion core | Content events: stockpile ahead of raid unlocks and patches, then measure what really happened; | companion |
| `core/goldintel/farming/__init__.py` | 0 | Python | Engine: farming | package marker (empty) | engine |
| `core/goldintel/farming/engine.py` | 259 | Python | Engine: farming | Farming engine: gold per hour from recorded sessions (observed coin + loot at market value), rankings, and a route planner. | engine |
| `core/goldintel/farming/realized.py` | 133 | Python | Engine: farming | Realised farming income: what your recorded farming sessions actually brought in (GI-096). | engine |
| `core/goldintel/farming/route_value.py` | 216 | Python | Engine: farming | What a farming route is worth: the materials each mob/node drops, their value, and an estimate of gold per loop and per hour. | engine |
| `core/goldintel/fees.py` | 128 | Python | Companion core | Auction House fee model for WoW: Forever. | engine |
| `core/goldintel/flipping/__init__.py` | 0 | Python | Engine: flipping | package marker (empty) | engine |
| `core/goldintel/flipping/capital.py` | 265 | Python | Engine: flipping | Capital-time ranking and position sizing for a limited bankroll. | engine |
| `core/goldintel/flipping/crossah.py` | 350 | Python | Engine: flipping | Flips between the neutral auction house and a faction auction house. | engine |
| `core/goldintel/flipping/engine.py` | 364 | Python | Engine: flipping | Flipping, investment signals, capital allocation, watchlists and price alerts. | engine |
| `core/goldintel/flipping/scorecard.py` | 502 | Python | Engine: flipping | Scorecard v2: which recommendation rules make gold after fees, compared with a random pick. | engine |
| `core/goldintel/flipping/tracker.py` | 182 | Python | Engine: flipping | Flip tracker: your flips between houses, from the auction mail the addon reads. | engine |
| `core/goldintel/gear/__init__.py` | 1 | Python | Engine: gear | Gear for your characters: "Upgrades for you" (AH items that beat what a character wears). | engine |
| `core/goldintel/gear/itemstats.py` | 279 | Python | Engine: gear | Item stats the game reported (addon Gear.lua -> GoldIntelDB.itemStats -> item_link_stats). | engine |
| `core/goldintel/gear/rules.py` | 239 | Python | Engine: gear | Classic-era gear rules for "Upgrades for you": who can use what, which slot an item goes in, which talent tree makes the build, and the default stat weights per… | engine |
| `core/goldintel/gear/upgrades.py` | 494 | Python | Engine: gear | Upgrades for you: items on the AH right now that beat what a character wears, for its class and build, ranked by upgrade per gold, with the discount against the… | engine |
| `core/goldintel/guides/__init__.py` | 0 | Python | Guides | package marker (empty) | companion |
| `core/goldintel/guides/library.json` | 110 | JSON | Guides | Gold-guide library content | engine |
| `core/goldintel/guides/service.py` | 276 | Python | Guides | Gold guides: a curated library, a feed of new videos from followed YouTube channels, and a 'check it against your market' view for each guide. | companion |
| `core/goldintel/ingest/__init__.py` | 0 | Python | Ingest | package marker (empty) | integration |
| `core/goldintel/ingest/parsers.py` | 207 | Python | Ingest | Source parsers. Each turns raw bytes into a ParsedBatch and never touches the database. | integration |
| `core/goldintel/ingest/service.py` | 118 | Python | Ingest | Ingestion service: parse -> validate -> dedup -> persist, with full accounting of what was accepted, rejected or ignored as duplicate. | integration |
| `core/goldintel/ingest/variants.py` | 148 | Python | Ingest | One item-variant key for every source (GI-033). | integration |
| `core/goldintel/inventory_health.py` | 164 | Python | Companion core | Inventory health: where your gold is stuck. | engine |
| `core/goldintel/ledger/__init__.py` | 0 | Python | Engine: ledger | package marker (empty) | engine |
| `core/goldintel/ledger/ledger.py` | 213 | Python | Engine: ledger | Gold ledger: transactions with provenance, cross-source de-duplication and analytics. | engine |
| `core/goldintel/logsetup.py` | 157 | Python | Companion core | Logging for every entry point (GI-079): timestamps, rotation, and redaction of secrets and personal paths. | companion |
| `core/goldintel/maintenance.py` | 252 | Python | Companion core | Keeps the database small so every page stays fast. | dbperf |
| `core/goldintel/market/__init__.py` | 0 | Python | Engine: market | package marker (empty) | engine |
| `core/goldintel/market/analysis.py` | 278 | Python | Engine: market | Per-item market intelligence: current vs historical prices, trends, volatility, supply and *estimated* demand, deviation, and manipulation / data-quality flags. | engine |
| `core/goldintel/market/calibration.py` | 506 | Python | Engine: market | Demand calibration: what really happened to your own auctions, used to measure the demand classifier and your share of sales. | engine |
| `core/goldintel/market/demand.py` | 413 | Python | Engine: market | Demand: how many of an item really sell per day on a house, with how sure we are. | engine |
| `core/goldintel/market/deposits.py` | 180 | Python | Engine: market | AH deposits learned in game (addon 0.10.8+). | engine |
| `core/goldintel/market/disenchant.py` | 145 | Python | Engine: market | Disenchant value: what disenchanting one item yields, priced at your auction house. | engine |
| `core/goldintel/market/durations.py` | 194 | Python | Engine: market | Auction durations: the ONE table of duration codes <-> listing hours (GI-015). | engine |
| `core/goldintel/market/expiry.py` | 410 | Python | Engine: market | Expected deposit cost: what the AH deposit really costs you, given that unsold auctions expire. | engine |
| `core/goldintel/market/flow.py` | 225 | Python | Engine: market | Supply flow: what is being posted vs what is leaving, per item and house (an estimate). | engine |
| `core/goldintel/market/forecast.py` | 229 | Python | Engine: market | Kalman-filter price forecasts, days ahead, for swing trades. | engine |
| `core/goldintel/market/history.py` | 249 | Python | Engine: market | Historical market data service: daily rollups (rebuildable from raw observations), live prices with explicit freshness, trends, volatility and source reconcilia… | engine |
| `core/goldintel/market/history_match.py` | 226 | Python | Engine: market | Calibration samples from past play: your sale / expiry / cancellation mail from before your auctions carried ids (addon < 0.10.7, or auctions the addon never li… | engine |
| `core/goldintel/market/hours.py` | 509 | Python | Engine: market | Hour of day: when in the day an item is cheapest to buy and dearest to sell, in your local time. | engine |
| `core/goldintel/market/impact.py` | 123 | Python | Engine: market | Market impact: what selling a lot of something does to the price you get (an estimate). | engine |
| `core/goldintel/market/lifecycle.py` | 203 | Python | Engine: market | What happened to each auction between two snapshots of a house: the demand classifier. | engine |
| `core/goldintel/market/quote.py` | 404 | Python | Engine: market | One trust model for every price a recommendation rests on (GI-014, GI-002, GI-003, GI-042, GI-043). | engine |
| `core/goldintel/market/shrinkage.py` | 396 | Python | Engine: market | Borrowing strength: honest price and demand estimates for thin items (empirical-Bayes shrinkage). | engine |
| `core/goldintel/market/stats.py` | 161 | Python | Engine: market | Pure statistics over auction observations. | engine |
| `core/goldintel/market/watch.py` | 285 | Python | Engine: market | Two house-wide watches, both estimates with their basis shown. | engine |
| `core/goldintel/markets.py` | 90 | Python | Companion core | Market identity. | engine |
| `core/goldintel/memsize.py` | 18 | Python | Companion core | Rough in-memory / JSON size of a result, for byte-bounded caches (GI-051). | dbperf |
| `core/goldintel/models.py` | 77 | Python | Companion core | Plain data classes shared across modules (no ORM, no third-party deps). | companion |
| `core/goldintel/money.py` | 47 | Python | Companion core | Money helpers. All money in the platform is integer copper (1g = 100s = 10,000c). | engine |
| `core/goldintel/posting.py` | 265 | Python | Companion core | Posting rules: how the addon prices what you sell (Sell tab, Post next, Cancel next). | engine |
| `core/goldintel/privacy.py` | 85 | Python | Companion core | What leaves this computer, and the switches for it (GI-086). | security |
| `core/goldintel/recovery.py` | 148 | Python | Companion core | Recovery mode (GI-020): the database can't be opened, so instead of crashing (and being restarted every 10 s by launchd) the app serves one page on its usual ad… | dbperf |
| `core/goldintel/secrets_store.py` | 174 | Python | Companion core | API keys and credentials, entered once in the dashboard and kept out of the repo and the database. | security |
| `core/goldintel/services.py` | 2931 | Python | Companion core | Service facade used by the HTTP API and the AI advisor. | companion |
| `core/goldintel/shutdown.py` | 50 | Python | Companion core | Graceful stop on SIGTERM (GI-106): launchd's `kickstart -k`, `kill`, a service manager. | companion |
| `core/goldintel/sources/__init__.py` | 0 | Python | External sources | package marker (empty) | integration |
| `core/goldintel/sources/backfill.py` | 144 | Python | External sources | Background history backfill from auctionhouse.fyi. | integration |
| `core/goldintel/sources/blizzard.py` | 168 | Python | External sources | Blizzard Battle.net Game Data API client for WoW: Forever. | integration |
| `core/goldintel/sources/catalog_fetch.py` | 137 | Python | External sources | Recipe-database download off the request path (GI-053 / APP-006). | integration |
| `core/goldintel/sources/community.py` | 240 | Python | External sources | Community data sources. | integration |
| `core/goldintel/sources/everloot_sync.py` | 160 | Python | External sources | Background sync of Everloot's public world data: mob and node positions, vendor prices, map extents. | integration |
| `core/goldintel/sources/house_match.py` | 133 | Python | External sources | Match Blizzard's numbered auction houses to your markets using your own scans. | integration |
| `core/goldintel/sources/http.py` | 149 | Python | External sources | Minimal HTTP layer (stdlib urllib) with timeouts, size caps, gzip, retry/backoff and Retry-After handling. | integration |
| `core/goldintel/sources/hub.py` | 542 | Python | External sources | Shared data repo: hourly Blizzard auction snapshots published by a GitHub Action (see data-repo/ in this repo). | integration |
| `core/goldintel/sources/hub_validate.py` | 259 | Python | External sources | Value checks for everything imported from the shared data repo (GI-006). | integration |
| `core/goldintel/sources/own_sync.py` | 134 | Python | External sources | Your own houses, fetched straight from Blizzard when the shared data repo falls behind. | integration |
| `core/goldintel/sources/questdb.py` | 258 | Python | External sources | Items that quests ask for, from QuestieDB's Forever quest data. | integration |
| `core/goldintel/supervisor.py` | 238 | Python | Companion core | Background worker supervision: heartbeats, a loop guard with exponential backoff, and a thread wrapper that restarts a worker loop that crashed (GI-012). | companion |
| `core/goldintel/trust_rows.py` | 47 | Python | Companion core | Trust fields for recommendation rows that aren't priced by one `PriceQuote` (P3-03, GI-041). | companion |
| `core/goldintel/userwrite.py` | 127 | Python | Companion core | User writes (cart, settings, plans) that survive a busy database (part of GI-017). | dbperf |
| `core/goldintel/version.py` | 70 | Python | Companion core | The one version number (GI-083). | companion |
| `core/goldintel/world_maps.py` | 27 | Python | Companion core | Names of the Classic/Era world maps (uiMapID -> zone), so maps read as zones, not numbers. | companion |
| `core/goldintel/worth.py` | 112 | Python | Companion core | What your characters hold is worth: item names, a value per stack and a net worth per character and account-wide (gold + stock). | engine |
| `core/goldintel/writer.py` | 431 | Python | Companion core | One writer at a time, your own actions first (GI-017, roadmap P4-01). | dbperf |

### Core config (`core/`) — 2 files

| File | Lines | Language | Component | Role | Owner |
|---|---|---|---|---|---|
| `core/mypy-baseline.txt` | 260 | text | Repo config | mypy ratchet baseline (358 errors) | inventory |
| `core/pyproject.toml` | 28 | TOML | Repo config | Package metadata (stdlib-only), pytest + mypy config | inventory |

### Python tests (`core/tests/`) — 95 files

| File | Lines | Language | Component | Role | Owner |
|---|---|---|---|---|---|
| `core/tests/conftest.py` | 126 | Python | Python tests | Shared test guards. (0 test functions) | companion (tests) |
| `core/tests/farming_fixture.py` | 189 | Python | Python tests | Realistic farming data, shaped exactly like what the addon writes to SavedVariables (World.lua positions/drops, Farming.lua sessions) and what Everloot's public… (0 test functions) | integration (tests) |
| `core/tests/fixtures/GoldIntel_sample.lua` | 217 | Lua | Python tests | Sample SavedVariables fixture for importer tests | inventory (tests) |
| `core/tests/ingame_demo_section.py` | 17 | Python | Python tests | The example in-game section of docs/INGAME_TABS.md (test-only; (0 test functions) | inventory (tests) |
| `core/tests/ingame_harness.py` | 95 | Python | Python tests | Extension test harness for in-game tabs (docs/INGAME_TABS.md): test one section + one tab in isolation. (0 test functions) | companion (tests) |
| `core/tests/test_ack_protocol.py` | 124 | Python | Python tests | Honest ack (GI-001, P2-01): the app acknowledges only what it stored, and the addon deletes only that. (7 test functions) | companion (tests) |
| `core/tests/test_addon_datafile.py` | 194 | Python | Python tests | GoldIntelData.lua: built from the database, valid Lua, written next to the addon, kept on updates. (9 test functions) | companion (tests) |
| `core/tests/test_addon_lua.py` | 125 | Python | Python tests | The in-game addon, checked offline: every file parses, uses only Lua 5.1 syntax (WoW's version), and the behaviour tests in tools/addon_test pass against a mock… (8 test functions) | integration (tests) |
| `core/tests/test_addon_scan_merge.py` | 48 | Python | Python tests | Addon scans with identical listings merged into one row with a count (addon 0.10.8+), and the older one-row-per-listing format: both import to the same observat… (3 test functions) | integration (tests) |
| `core/tests/test_api_advisor.py` | 498 | Python | Python tests | M11/M13 tests: HTTP API (routing, validation, auth, static safety) and the AI advisor (tools, grounding check, provider adapters, history). (26 test functions) | companion (tests) |
| `core/tests/test_app_update.py` | 425 | Python | Python tests | Windows app updates: release check, checksum-verified download, start-up offer, API. (20 test functions) | companion (tests) |
| `core/tests/test_auction_mail.py` | 55 | Python | Python tests | Auction mail from the addon (0.7.0+): imported once, mapped to the right house, summarised. (3 test functions) | integration (tests) |
| `core/tests/test_auctions_section.py` | 299 | Python | Python tests | In-game "My auctions & trackers" tab (P5-05): the section (companion/ingame/auctions.py), its parity with the dashboard's API, the in-game requests, and the tab… (8 test functions) | companion (tests) |
| `core/tests/test_backfill.py` | 128 | Python | Python tests | auctionhouse.fyi history backfill: pacing, merge rules, rate limits, and its effect on tools. (6 test functions) | dbperf (tests) |
| `core/tests/test_backup.py` | 273 | Python | Python tests | Backups, restore and the safe start (GI-020, roadmap P1-04). (13 test functions) | companion (tests) |
| `core/tests/test_bootstrap.py` | 109 | Python | Python tests | Making the data-hungry features useful sooner, honestly: the whole published history window is imported (and its depth recorded), dips give a labelled rough loo… (5 test functions) | dbperf (tests) |
| `core/tests/test_calibration.py` | 264 | Python | Python tests | Demand calibration (market/calibration.py): own auctions -> mail outcomes + snapshot evidence -> measured weights and share, with the defaults kept until there … (11 test functions) | companion (tests) |
| `core/tests/test_cart_check.py` | 104 | Python | Python tests | Cart: price age, expected profit and Re-check prices. (4 test functions) | companion (tests) |
| `core/tests/test_companion_ledger.py` | 171 | Python | Python tests | M7/M8 tests: SavedVariables parsing (incl. (16 test functions) | integration (tests) |
| `core/tests/test_craft_budget.py` | 248 | Python | Python tests | Crafting budget plan: which crafts and how much of each material a budget buys, from the real listings (cheapest first), within demand, share and profit limits. (11 test functions) | companion (tests) |
| `core/tests/test_craft_tracker.py` | 78 | Python | Python tests | Craft tracker: material cost per craft (what you paid first, then vendor/market), crafted units matched to sales, unsold stock, per-recipe totals; (3 test functions) | integration (tests) |
| `core/tests/test_crafting_and_fees.py` | 208 | Python | Python tests | M2 tests: fee model and crafting profitability. (13 test functions) | engine (tests) |
| `core/tests/test_crafting_catalog.py` | 104 | Python | Python tests | Crafting from the shared recipe database (follow-up item 5). (5 test functions) | companion (tests) |
| `core/tests/test_crafting_section.py` | 262 | Python | Python tests | In-game Crafting & planner tab (P5-04): the `crafting` section (companion/ingame/crafting.py) and TabCraft.lua. (6 test functions) | companion (tests) |
| `core/tests/test_cross_ah.py` | 305 | Python | Python tests | Flips between the neutral and a faction auction house. (16 test functions) | dbperf (tests) |
| `core/tests/test_csrf.py` | 311 | Python | Python tests | GI-005 / GI-084 / GI-027: CSRF, framing and HTTP robustness of the local API (api/httpguard.py). (15 test functions) | companion (tests) |
| `core/tests/test_data_repo_parity.py` | 121 | Python | Python tests | Code duplicated between the data repo's fetcher (data-repo/, run by a GitHub Action with only the standard library and no Gold Intel import) and the app (P6-03,… (4 test functions) | dbperf (tests) |
| `core/tests/test_datafile_ages.py` | 105 | Python | Python tests | Item-level ages in GoldIntelData.lua after a quick write (follow-up to the `ob` fix of the core lists). (3 test functions) | companion (tests) |
| `core/tests/test_datafile_shared_lists.py` | 78 | Python | Python tests | One data-file build computes each heavy per-house list once (datafile.BuildMemo). (2 test functions) | companion (tests) |
| `core/tests/test_deals_section.py` | 421 | Python | Python tests | In-game "Deals & flips" tab (audit P5-03): companion/ingame/deals.py + addon/GoldIntel/TabDeals.lua. (14 test functions) | companion (tests) |
| `core/tests/test_demand_v2.py` | 158 | Python | Python tests | Demand v2 (market/lifecycle.py + market/demand.py) against a simulated market whose true sales are known: auctions last 2/8/24 h, buyers take the cheapest units… (7 test functions) | dbperf (tests) |
| `core/tests/test_deposits.py` | 46 | Python | Python tests | AH deposits learned by the addon: import, best observation, scaling, and the caveat they replace in flips. (3 test functions) | integration (tests) |
| `core/tests/test_docs_current.py` | 53 | Python | Python tests | Docs match the software (GI-058): docs/API.md lists every route; (4 test functions) | inventory (tests) |
| `core/tests/test_e2e_perf.py` | 82 | Python | Python tests | M14: end-to-end pipeline and performance budgets. (4 test functions) | companion (tests) |
| `core/tests/test_engine_logic.py` | 313 | Python | Python tests | Business-logic corrections (audit Prompt 14): mathematical verification of every changed formula, with the engine reproductions (scratch/engine t01/t02/t03/t05)… (19 test functions) | engine (tests) |
| `core/tests/test_engines.py` | 362 | Python | Python tests | M5/M8/M9/M10 tests: market analysis, flipping, signals, allocation, alerts, crafting ranking, leveling planner, farming GPH, rankings and routes. (17 test functions) | engine (tests) |
| `core/tests/test_events.py` | 141 | Python | Python tests | Content events: the Dec 9 raid unlock is built in; (7 test functions) | companion (tests) |
| `core/tests/test_feature_gaps.py` | 260 | Python | Python tests | P3-08 feature gaps (GI-096, GI-053 remainder, GI-091) and P5-06 pieces with a server side (GI-082): watchlist remove, portfolio close/sell/delete with the reali… (13 test functions) | companion (tests) |
| `core/tests/test_fees_durations.py` | 228 | Python | Python tests | GI-061: one AH-cut table (fees.py) on each side; (14 test functions) | companion (tests) |
| `core/tests/test_flip_tracker.py` | 107 | Python | Python tests | Flip tracker: purchases matched to sales across houses (FIFO, other house first), open positions. (6 test functions) | companion (tests) |
| `core/tests/test_forecast.py` | 106 | Python | Python tests | Kalman-filter forecasts (market/forecast.py) and swing trades built on them. (8 test functions) | companion (tests) |
| `core/tests/test_guides.py` | 151 | Python | Python tests | Gold guides: curated library, YouTube feeds (RSS + optional API search), checks against your data. (5 test functions) | companion (tests) |
| `core/tests/test_history_match.py` | 155 | Python | Python tests | Calibration samples from past play (market/history_match.py): mail from before auctions carried ids matched to Blizzard snapshot listings, unambiguous matches o… (5 test functions) | dbperf (tests) |
| `core/tests/test_hours.py` | 261 | Python | Python tests | Hour-of-day profile (market/hours.py): import-time hourly rollup, local-time bucketing (with daylight saving), noise giving "no reliable hour pattern", real pat… (16 test functions) | companion (tests) |
| `core/tests/test_house_match.py` | 73 | Python | Python tests | Matching Blizzard's numbered houses to your markets from your own scans. (3 test functions) | dbperf (tests) |
| `core/tests/test_hub.py` | 220 | Python | Python tests | Shared data repo: the GitHub Action fetcher (data-repo/fetch.py) and Gold Intel's importer. (12 test functions) | companion (tests) |
| `core/tests/test_hub_history.py` | 176 | Python | Python tests | Daily history in the shared data repo: the fetcher folds hourly snapshots into one row per item per day by the same rules as Gold Intel's own rollups, and the a… (5 test functions) | dbperf (tests) |
| `core/tests/test_hub_validation.py` | 270 | Python | Python tests | GI-006 / GI-024 / GI-025: the shared data repo is restricted to GitHub, every imported value is validated (a bad file is rejected whole), gzip output is capped,… (15 test functions) | companion (tests) |
| `core/tests/test_import_atomicity.py` | 181 | Python | Python tests | Atomic SavedVariables import (GI-011, GI-023, GI-010; (10 test functions) | companion (tests) |
| `core/tests/test_import_identity.py` | 203 | Python | Python tests | Import correctness and identity (GI-009, GI-029, GI-030, GI-031, GI-032, GI-055, GI-066; (12 test functions) | integration (tests) |
| `core/tests/test_ingame_sections.py` | 252 | Python | Python tests | In-game sections (companion/ingame; (14 test functions) | companion (tests) |
| `core/tests/test_ingame_trust_export.py` | 189 | Python | Python tests | In-game trust export (GI-004, GI-040; (11 test functions) | companion (tests) |
| `core/tests/test_intel_section.py` | 354 | Python | Python tests | Item intel in game (P5-02; (8 test functions) | companion (tests) |
| `core/tests/test_item_link_stats.py` | 151 | Python | Python tests | In-game item stats per variant (addon GoldIntelDB.itemStats -> item_link_stats) and how Upgrades for you uses them: variant matching, source preference, items t… (4 test functions) | companion (tests) |
| `core/tests/test_level_guide.py` | 155 | Python | Python tests | Profession planner over the recipe database: any profession, learn costs, trainer data, made-item credit. (9 test functions) | engine (tests) |
| `core/tests/test_live.py` | 97 | Python | Python tests | Live updates: in-process watcher, auto-detection of GoldIntel.lua, and /api/version. (5 test functions) | companion (tests) |
| `core/tests/test_logging_setup.py` | 101 | Python | Python tests | Logging (GI-079, GI-085, GI-086): timestamps, rotation, keep N, private files, secrets and paths masked. (5 test functions) | companion (tests) |
| `core/tests/test_market_data.py` | 244 | Python | Python tests | M1 tests: ingestion, dedup, validation, outliers, freshness, rollups, reconciliation. (24 test functions) | dbperf (tests) |
| `core/tests/test_migrations.py` | 212 | Python | Python tests | Numbered migrations, backup hook, atomic rebuilds with *_old recovery (GI-022, GI-089, GI-055, GI-030; (8 test functions) | dbperf (tests) |
| `core/tests/test_network_guard.py` | 80 | Python | Python tests | The network guard of conftest.py (P6-04): no test reaches the network. (5 test functions) | companion (tests) |
| `core/tests/test_ollama.py` | 134 | Python | Python tests | Free local AI via Ollama: tool calling, fallback for models without tools, status, settings. (8 test functions) | companion (tests) |
| `core/tests/test_parity_features.py` | 245 | Python | Python tests | Features added for parity with Windows AH tools: depth costs, best days, vendor flips both ways, shopping list, deal alerts (once, Mac/Discord), scorecard, my i… (12 test functions) | companion (tests) |
| `core/tests/test_performance_paths.py` | 338 | Python | Python tests | Keeping it fast: scoped rollups, provisional houses skipped, raw-data retention, response cache. (16 test functions) | companion (tests) |
| `core/tests/test_pipeline_alerts.py` | 101 | Python | Python tests | Undercut alerts for your own auctions (once per auction per undercut event) and alerts evaluated as soon as data lands. (5 test functions) | dbperf (tests) |
| `core/tests/test_pipeline_farming.py` | 98 | Python | Python tests | Farming Rankings and Farming Routes end to end on realistic data (farming_fixture.py): the addon's positions, drop records and sessions through the SavedVariabl… (5 test functions) | companion (tests) |
| `core/tests/test_pipeline_inventory_health.py` | 90 | Python | Python tests | Inventory health: days of cover, aged stock and return per strategy, from real-shaped records (inventory snapshots, auction mail, tracker removals, demand rows)… (2 test functions) | companion (tests) |
| `core/tests/test_pipeline_sync_index.py` | 194 | Python | Python tests | Hub sync skips houses you don't trade on; (8 test functions) | companion (tests) |
| `core/tests/test_planner_made_items.py` | 332 | Python | Python tests | Profession Planner: what to do with what you make (keep / vendor / AH / disenchant / best), the disenchant credit math and eligibility, and the route using net … (18 test functions) | companion (tests) |
| `core/tests/test_posting.py` | 79 | Python | Python tests | Posting rules: validation, layering, the price decision (mirrors the addon) and the data file. (6 test functions) | companion (tests) |
| `core/tests/test_recipes_pipeline.py` | 235 | Python | Python tests | The recipe database pipeline (P6-03, GI-060, TST-003): data-repo/recipes.py builds recipes.json.gz from the client's DB2 tables (CSV exports), and Gold Intel im… (6 test functions) | dbperf (tests) |
| `core/tests/test_remote_hardening.py` | 110 | Python | Python tests | Remote (LAN) view hardening (GI-027): LAN-only bind, expiring 8-digit PIN, public clients refused. (6 test functions) | security (tests) |
| `core/tests/test_retention_integrity.py` | 148 | Python | Python tests | Retention vs integrity (GI-056, GI-090; (7 test functions) | dbperf (tests) |
| `core/tests/test_route_map.py` | 76 | Python | Python tests | Farming route -> stops for the in-game map, the active route, and its place in GoldIntelData.lua. (4 test functions) | companion (tests) |
| `core/tests/test_routes_all.py` | 464 | Python | Python tests | Every API route, table-driven, on the sample database (P6-02, GI-059, TST-002). (6 test functions) | companion (tests) |
| `core/tests/test_secrets_privacy.py` | 145 | Python | Python tests | Secrets handling (GI-085) and file privacy (GI-086). (8 test functions) | companion (tests) |
| `core/tests/test_shuffles.py` | 129 | Python | Python tests | Profession shuffles: multi-step craft / disenchant chains. (7 test functions) | engine (tests) |
| `core/tests/test_shutdown.py` | 72 | Python | Python tests | GI-106: SIGTERM stops accepting, lets requests and the current write finish (bounded), then exits. (2 test functions) | companion (tests) |
| `core/tests/test_signals.py` | 323 | Python | Python tests | Market signals: borrowed-strength (shrinkage) estimates, market impact, supply flow, shortage watch and dips with a structural-decline filter. (15 test functions) | companion (tests) |
| `core/tests/test_silent_excepts.py` | 33 | Python | Python tests | GI-099: no broad `except Exception: pass` left in the app code: each one logs a warning (or the handler is narrowed). (2 test functions) | companion (tests) |
| `core/tests/test_sources.py` | 205 | Python | Python tests | M3 tests: source clients against recorded/fake responses (no network). (13 test functions) | dbperf (tests) |
| `core/tests/test_strategies_can_fire.py` | 122 | Python | Python tests | GI-014 / ENG-001: every flip strategy offered in the UI can produce an opportunity on a realistic, good market, and the confidence behaves (market/quote.py). (4 test functions) | dbperf (tests) |
| `core/tests/test_strategy_v2.py` | 248 | Python | Python tests | Roadmap 10-12: Scorecard v2 (after fees, vs random, per rule, demotion), Posting v2 (expiries in a row, competitors about to expire, cost-basis floor) and capit… (13 test functions) | companion (tests) |
| `core/tests/test_trust_properties.py` | 80 | Python | Python tests | Property tests of the shared trust model's confidence (market/quote.py), on a seeded random sweep (stdlib only): bounded, monotone non-increasing in age, a medi… (6 test functions) | engine (tests) |
| `core/tests/test_trust_scenarios.py` | 284 | Python | Python tests | The user's trust scenarios (audit trust.md §3) as permanent regression tests across every surface: (14 test functions) | companion (tests) |
| `core/tests/test_trust_ui.py` | 161 | Python | Python tests | Confidence and freshness on every recommendation (P3-03; (8 test functions) | companion (tests) |
| `core/tests/test_unverified_houses.py` | 92 | Python | Python tests | A database whose markets are only Blizzard houses (forever.us.house-NNN: data repo / Blizzard API, no addon scan matched yet, like the realistic dv2 database) w… (3 test functions) | companion (tests) |
| `core/tests/test_upgrades.py` | 358 | Python | Python tests | Upgrades for you: proficiency rules, slot comparisons, scoring, discount, gear/talent import and the data repo's gear export. (14 test functions) | companion (tests) |
| `core/tests/test_version.py` | 55 | Python | Python tests | One version source (GI-083): the addon TOC; (4 test functions) | companion (tests) |
| `core/tests/test_windows_launcher.py` | 97 | Python | Python tests | Windows launcher (windows/goldintel_win.py): addon install/update and WoW folder logic. (6 test functions) | inventory (tests) |
| `core/tests/test_windows_update_signing.py` | 78 | Python | Python tests | Windows update verification (GI-026): checksum always; (4 test functions) | inventory (tests) |
| `core/tests/test_wire_gaps.py` | 306 | Python | Python tests | Roadmap gaps closed: market impact in Neutral/Faction flips (#7), expected deposit cost in profit (#4), shrunk prices on the Crafting page (#6). (12 test functions) | integration (tests) |
| `core/tests/test_worker_loops.py` | 339 | Python | Python tests | The background workers' own loops, run for real cycles while another connection holds the database's write lock (P6-02, GI-059, TST-002): the data repo (HubWork… (13 test functions) | companion (tests) |
| `core/tests/test_worker_supervision.py` | 452 | Python | Python tests | Worker supervision and lock hygiene (audit Prompt 6: GI-012, GI-018, GI-077 settings part, GI-054; (21 test functions) | companion (tests) |
| `core/tests/test_worth.py` | 61 | Python | Python tests | Characters: named inventory, stack values and net worth. (2 test functions) | companion (tests) |
| `core/tests/test_writer_perf.py` | 798 | Python | Python tests | Writer model and performance (audit Prompt 15: GI-017, GI-019, GI-021, GI-051, GI-052; (34 test functions) | companion (tests) |

### Web dashboard (`web/`) — 3 files

| File | Lines | Language | Component | Role | Owner |
|---|---|---|---|---|---|
| `web/app.css` | 205 | CSS | Web dashboard | Dashboard styles | companion |
| `web/app.js` | 4540 | JavaScript | Web dashboard | Dashboard SPA: 32 views, 148 /api/ call sites | companion |
| `web/index.html` | 67 | HTML | Web dashboard | Dashboard shell: nav (31 links), top bar, view section | companion |

### Tools (`tools/`, incl. Lua tests) — 49 files

| File | Lines | Language | Component | Role | Owner |
|---|---|---|---|---|---|
| `tools/addon_test/compat51.lua` | 69 | Lua | Lua tests | Lua 5.1 emulation on 5.4 | inventory (test tooling) |
| `tools/addon_test/mock_wow.lua` | 487 | Lua | Lua tests | WoW API mock (frames, events, C_AuctionHouse, mail, tooltips, map) | inventory (test tooling) |
| `tools/addon_test/run.lua` | 68 | Lua | Lua tests | Lua test driver: mock + TOC-order boot per test | inventory (test tooling) |
| `tools/addon_test/tabharness.lua` | 75 | Lua | Lua tests | Harness that runs the in-game tabs against app-built sections (pytest) | inventory (test tooling) |
| `tools/addon_test/tabs/TabDemo.lua` | 30 | Lua | Lua tests | Demo in-game tab (test-only) | inventory (test tooling) |
| `tools/addon_test/test_account_key.lua` | 25 | Lua | Lua tests | GI-067 / C-15: the account key's random part is never 0 (math.random returned 0 on the client). | addoncore (tests) |
| `tools/addon_test/test_ahpanel.lua` | 166 | Lua | Lua tests | Lua tests: ahpanel | addonui (tests) |
| `tools/addon_test/test_bounds.lua` | 96 | Lua | Lua tests | SavedVariables bounds (GI-039; P2-12) and the size report. | addoncore (tests) |
| `tools/addon_test/test_cart_sync.lua` | 21 | Lua | Lua tests | GI-068: in-game cart additions the app deleted or refused (cart full) are dropped in game, not | addoncore (tests) |
| `tools/addon_test/test_confirm.lua` | 210 | Lua | Lua tests | Server-confirmed outcomes (GI-035, GI-036, GI-076; P2-11) and the owned-auction unit price with | addonui (tests) |
| `tools/addon_test/test_core.lua` | 26 | Lua | Lua tests | Existing behaviour the new features build on. | addoncore (tests) |
| `tools/addon_test/test_events_merge.lua` | 94 | Lua | Lua tests | Merged scan rows, event-driven window refresh, learned AH deposits. | addoncore (tests) |
| `tools/addon_test/test_features.lua` | 185 | Lua | Lua tests | Lua tests: features | addoncore (tests) |
| `tools/addon_test/test_fees_durations.lua` | 95 | Lua | Lua tests | The AH cut table from the app's file (one source, GI-061) and auction-duration detection (GI-015). | addoncore (tests) |
| `tools/addon_test/test_gear.lua` | 55 | Lua | Lua tests | Gear.lua: equipped items per slot (full link, random suffix kept) and talent points per tree. | addoncore (tests) |
| `tools/addon_test/test_ingame_trust.lua` | 175 | Lua | Lua tests | In-game trust (GI-004, GI-040; audit trust.md TRU-006..009, 014, 016): the addon uses the app's | addoncore (tests) |
| `tools/addon_test/test_ingame_trust_legacy.lua` | 65 | Lua | Lua tests | An older GoldIntelData.lua (no trust fields, market t = 0 when no scan was current): the addon stays | addoncore (tests) |
| `tools/addon_test/test_intel.lua` | 172 | Lua | Lua tests | Item intel tab (TabIntel.lua, P5-02): the detail lines from a section the app wrote, the states, the | addonui (tests) |
| `tools/addon_test/test_itemstats.lua` | 151 | Lua | Lua tests | Gear.lua item stats cache: weapon/armour links from AH scans, bags and gear -> GetItemStats, a few per | addoncore (tests) |
| `tools/addon_test/test_loadtime.lua` | 81 | Lua | Lua tests | Clean-up of data the app already imported, and the new windows. | addonui (tests) |
| `tools/addon_test/test_perf.lua` | 103 | Lua | Lua tests | AH page performance (GI-037; P4-06) and its correctness: the memoised expire streak must give | addoncore (tests) |
| `tools/addon_test/test_posting_v2.lua` | 133 | Lua | Lua tests | Posting v2: ignore competitors about to expire, stop after N expiries in a row, floor at cost basis. | addoncore (tests) |
| `tools/addon_test/test_press.lua` | 175 | Lua | Lua tests | One hardware press, one Auction House request (GI-016, GI-034, GI-071, GI-072; P1-06). | addoncore (tests) |
| `tools/addon_test/test_prune_skip.lua` | 164 | Lua | Lua tests | Honest ack, scans kept until imported, identical mails, own-auction unit price, format versions | addoncore (tests) |
| `tools/addon_test/test_route.lua` | 176 | Lua | Lua tests | Lua tests: route | addonui (tests) |
| `tools/addon_test/test_selling.lua` | 276 | Lua | Lua tests | Working the AH: Post next, Cancel next, Buy, Search next. One call per press, never on a timer. | addoncore (tests) |
| `tools/addon_test/test_shell.lua` | 241 | Lua | Lua tests | The Gold Intel window: pages, docking, filters, action bar, badges, guide, menus, extras. | addonui (tests) |
| `tools/addon_test/test_smallfix.lua` | 180 | Lua | Lua tests | Small addon fixes: GI-070 (bags/bank), GI-073 (farming loot), GI-074 (event cost), GI-075 (names | addonui (tests) |
| `tools/addon_test/test_sniper.lua` | 214 | Lua | Lua tests | Sniper: browse rounds, the three ways to profit, buying a hit with the normal one-press flow. | addoncore (tests) |
| `tools/addon_test/test_tab_auctions.lua` | 238 | Lua | Lua tests | My auctions & trackers tab (TabAuctions.lua, P5-05): the app's rows merged with the live AH state, | addonui (tests) |
| `tools/addon_test/test_tabcraft.lua` | 209 | Lua | Lua tests | Crafting & planner tab (TabCraft.lua, P5-04) on a hand-written ext.crafting section: my recipes vs | addonui (tests) |
| `tools/addon_test/test_tabdeals.lua` | 190 | Lua | Lua tests | Deals & flips tab (TabDeals.lua, P5-03) and the core-list row ages after a quick write. | addonui (tests) |
| `tools/addon_test/test_tabs.lua` | 251 | Lua | Lua tests | In-game tab framework (Tabs.lua, P5-01) and the hardened ns.addNav (GI-098, P4-08). | addonui (tests) |
| `tools/addon_test/test_tooltip.lua` | 146 | Lua | Lua tests | Lua tests: tooltip | addoncore (tests) |
| `tools/addon_test/test_unverified_house.lua` | 37 | Lua | Lua tests | A house kind the app has no verified market for gets a provisional Blizzard house, labelled | addoncore (tests) |
| `tools/addon_test/test_usual_price.lua` | 49 | Lua | Lua tests | Posting rules: "usual price" is the median (default) or, behind the rule's `usual = "resale"`, the | addoncore (tests) |
| `tools/addon_test/test_variant_tooltip.lua` | 33 | Lua | Lua tests | GI-033: a random-suffix item's own price in its tooltip (the suffix from the item link, field 7). | addoncore (tests) |
| `tools/addon_test/test_zz_export.lua` | 58 | Lua | Lua tests | Plays through every feature, then writes GoldIntelDB the way WoW does (EXPORT_PATH) so the | addoncore (tests) |
| `tools/bench_api.py` | 79 | Python | Dev tooling | Time every dashboard GET request against a database, cold (no response cache). | dbperf |
| `tools/check_version.py` | 60 | Python | Dev tooling | Checks one version (TOC) everywhere | inventory (tooling) |
| `tools/gen_api_docs.py` | 132 | Python | Dev tooling | Generates/checks docs/API.md route table | inventory (tooling) |
| `tools/lock_build_deps.py` | 48 | Python | Dev tooling | Generates hash-locked Windows build deps | inventory (tooling) |
| `tools/lua_lint.py` | 151 | Python | Dev tooling | Structural Lua 5.1 lint (no interpreter available in CI): tokenizes strings/comments/long brackets correctly, then checks block keywords (function/if/for/while/… | inventory (tooling) |
| `tools/luarun.py` | 203 | Python | Dev tooling | ctypes Lua runner: syntax + 5.1 lint + offline addon tests | inventory (tooling) |
| `tools/make_perf_db.py` | 129 | Python | Dev tooling | Realistic-SCALE synthetic database for performance work (never for real use). | dbperf |
| `tools/make_sample_db.py` | 126 | Python | Dev tooling | Create a SAMPLE database for dashboard development and tests. | dbperf |
| `tools/mypy_ratchet.py` | 85 | Python | Dev tooling | mypy ratchet against baseline | inventory (tooling) |
| `tools/stdcov.py` | 90 | Python | Dev tooling | Line coverage of core/goldintel with the standard library only (no coverage/pytest-cov install). | inventory (tooling) |
| `tools/ui_smoke.js` | 100 | JavaScript | Dev tooling | UI smoke test: loads every dashboard section, fails on load errors or console errors, and checks the | inventory (tooling) |

### Data-repo pipeline (`data-repo/`) — 6 files

| File | Lines | Language | Component | Role | Owner |
|---|---|---|---|---|---|
| `data-repo/.github/workflows/snapshot.yml` | 67 | YAML | Data-repo pipeline | Data repo Action: hourly Blizzard snapshots + recipes, force-pushed to `data` branch | security |
| `data-repo/.gitignore` | 3 | config | Data-repo pipeline | Data repo ignore list | integration |
| `data-repo/README.md` | 26 | Markdown | Data-repo pipeline | Data repo readme | integration |
| `data-repo/fetch.py` | 476 | Python | Data-repo pipeline | Hourly snapshot of the WoW: Forever auction houses from the Blizzard Game Data API. | integration |
| `data-repo/lifecycle.py` | 203 | Python | Data-repo pipeline | What happened to each auction between two snapshots of a house: the demand classifier. | integration |
| `data-repo/recipes.py` | 468 | Python | Data-repo pipeline | Build recipes.json.gz: every WoW: Forever profession recipe with its skill-up thresholds. | integration |

### Windows packaging (`windows/`) — 6 files

| File | Lines | Language | Component | Role | Owner |
|---|---|---|---|---|---|
| `windows/goldintel_win.py` | 527 | Python | Windows packaging | Windows launcher: tray/app window, addon install/update, service, self-test, updater | security |
| `windows/icon.ico` | binary | ICO | Windows packaging | Windows icon | security |
| `windows/installer.iss` | 76 | Inno Setup | Windows packaging | Inno Setup installer script | security |
| `windows/release_decide.sh` | 69 | Bash | Windows packaging | Decides Windows release number/tag (TOC + patch) | security |
| `windows/requirements-build.in` | 6 | text | Windows packaging | Pinned build tools: pyinstaller 6.16.0, pytest 8.4.2 | security |
| `windows/requirements-build.txt` | 3 | text | Windows packaging | Hash-lock placeholder: NOT GENERATED (no hashes) | security |

### Mac packaging (`macos/`) — 5 files

| File | Lines | Language | Component | Role | Owner |
|---|---|---|---|---|---|
| `macos/GoldIntelApp.swift` | 227 | Swift | Mac packaging | Native macOS window (AppKit+WebKit) around the dashboard | security |
| `macos/app-launcher.sh` | 65 | Bash | Mac packaging | Mac .app launcher script | security |
| `macos/icon.png` | binary | PNG | Mac packaging | Mac app icon | security |
| `macos/install.command` | 173 | Bash | Mac packaging | Mac installer (app bundle, LaunchAgent, addon copy) | security |
| `macos/uninstall.command` | 10 | Bash | Mac packaging | Mac uninstaller | security |

### Docs (`docs/`) — 14 files

| File | Lines | Language | Component | Role | Owner |
|---|---|---|---|---|---|
| `docs/ADDON_SETUP.md` | 116 | Markdown | Docs | Doc: Gold Intel addon — setup and reference | inventory |
| `docs/API.md` | 188 | Markdown | Docs | Doc: HTTP API | inventory |
| `docs/ARCHITECTURE.md` | 154 | Markdown | Docs | Doc: Forever Gold Intelligence — Architecture | inventory |
| `docs/CONTRIBUTING.md` | 38 | Markdown | Docs | Doc: Contributing | inventory |
| `docs/DATABASE.md` | 69 | Markdown | Docs | Doc: Database | inventory |
| `docs/DEPLOYMENT.md` | 47 | Markdown | Docs | Doc: Deploying (Railway or Render) | inventory |
| `docs/INGAME_TABS.md` | 248 | Markdown | Docs | Doc: In-game tabs: the contract | inventory |
| `docs/INSTALLATION.md` | 108 | Markdown | Docs | Doc: Installation | inventory |
| `docs/PRIVACY.md` | 38 | Markdown | Docs | Doc: Privacy: what leaves your computer | inventory |
| `docs/RELEASE_CHECKLIST.md` | 82 | Markdown | Docs | Doc: Release checklist | inventory |
| `docs/RISKS.md` | 26 | Markdown | Docs | Doc: Risks and open questions (updated 2026-11-28) | inventory |
| `docs/ROADMAP.md` | 31 | Markdown | Docs | Doc: Roadmap | inventory |
| `docs/USER_GUIDE.md` | 67 | Markdown | Docs | Doc: User guide | inventory |
| `docs/WINDOWS.md` | 82 | Markdown | Docs | Doc: Gold Intel on Windows | inventory |

## 5. Modules, services and background workers

**Python package `goldintel`** — import graph (`work/inventory/pyimports.py`): every module is imported by production
code except the four in-game section builders `companion/ingame/{auctions,crafting,deals,intel}.py`, which
`companion/ingame/__init__.py` loads **dynamically** (`KNOWN` tuple + `pkgutil`/`importlib`, lines 34/122/128) — wired,
not orphaned. No circular-import failures (the suite imports every module).

**Central service objects**
- `services.Services` (2,931 lines): the read model behind every page (overview, flips, crafting, farming, ledger,
  shopping list, briefing, my auctions, scorecard, …). One instance per request connection.
- `api.server.App`: route table, response cache (LRU by bytes), warmer, write lock (`UserLock("api")`), dispatch.
- `writer.py` (writer queue, user turns vs background slices), `userwrite.py` (retried user saves, 503 "NOT saved").
- `db.repository.SQLiteRepository` + `db.app_repo.AppRepoMixin` (schema, migrations, settings, reference data).

**Background workers started by `serve()`** (each behind `worker_enabled("GOLDINTEL_…")`, supervised by
`supervisor.py`): post-commit JOBS (rollups/calibration/house matching), index build, app-update checker, scheduled
Blizzard sync (`start_background_sync`, hosted), SavedVariables auto-watcher (`companion/autowatch.py`), data-file
writer (`companion/datafile.DataFileWorker`, child process `_child_main`), hub/data-repo worker (`sources/hub.py`),
Everloot worker (`sources/everloot_sync.EverlootWorker`), ahfyi backfill worker (`sources/backfill.py`), QuestDB sync,
guide refresh worker (`guides/service.py`), maintenance worker (`maintenance.py`: prune, compact), deal alerts
(`alerts.py`), backup quick check (`backup.py`), warm process (`api/warmproc.py`, POSIX child), lock watchdog.

**Addon modules** (namespace `ns`, TOC order): Core (events, SV init, slash) → Press (one press = one request) →
Diagnostics → GoldIntelData.lua (app-written data) → Data (price lookups, `ns.data`) → Bounds (SV caps) → Style
(widget kit) → Collectors (money, professions, recipes, inventory, vendors, trainers) → Gear → Scanner → AHButton →
AHPanel (`ns.ah`) → Selling (post/cancel/buy/search next) → Deposits → Sniper → Farming → World → UI (pages) → Shell
(`ns.shell`, the window) → Extras → Tooltip → Mail (`ns.mail`) → Professions → Helpers → Options (+ minimap, slash
extensions) → RouteMap → Tabs (`ns.tabs`) → TabDeals → TabCraft → TabAuctions → TabIntel.
Load-order check (`loadorder.py`): no top-level use of an `ns.*` field before the file that defines it (the 8 hits
were inside one-line function bodies: false positives).

**Internal message bus** (`ns.emit`/`ns.listen`, Core.lua:79-85): 13 messages emitted (ACTION_BLOCKED, AHPANEL,
DIAGNOSTICS, DIRTY, LOGIN, MONEY, NAMES, PROFESSIONS, RECIPES, ROUTE, SCAN, SESSION, SOLD); every one has a listener
(Shell.lua:859 subscribes 11 of them to `Sh.refreshSoon`); no listener waits for a message nobody emits.
**Game events**: 55 distinct game events registered through `ns.on` (pcall-wrapped `RegisterEvent`, GI-104).
**Slash commands** `/gi`, `/goldintel`, chained wrappers in Core.lua:187, Options.lua:204, RouteMap.lua:487,
TabIntel.lua:287, wrapped as a press in Press.lua:100: `recipe, diag, start, stop, save, options|config, panel, quick,
reset, errors, snipe pct|roi|min|sound|clear, perf, selljunk, size, tooltip, junk, minimap, reminder, route
[stop|next|skip|map|diag], item [name|link|id]`, anything else toggles the window.
**Key bindings** (Bindings.xml → Selling.lua / Sniper.lua globals): `GoldIntel_NextAction, _PostNext, _CancelNext,
_BuyNext, _SearchNext, _SniperToggle` — all six defined.

## 6. UI views

### 6.1 Dashboard (`web/app.js`, hash router at app.js:496/705)

| View | Title | app.js line | In nav |
|---|---|---|---|

| `#/overview` | Overview | 737 | yes |
| `#/auction` | Auction House | 801 | yes |
| `#/item` | Item market analysis | 832 | no (opened from item links) |
| `#/swing` | Swing Trades | 949 | yes |
| `#/tracker` | Flip Tracker | 1035 | yes |
| `#/crafttracker` | Craft Tracker | 1098 | yes |
| `#/events` | Content Events | 1171 | yes |
| `#/posting` | Posting & Sniper Rules | 1297 | yes |
| `#/intel` | Market Intelligence | 1446 | yes |
| `#/flips` | Flipping Opportunities | 1602 | yes |
| `#/cross` | Neutral ⇄ Faction Flips | 1724 | yes |
| `#/cart` | Cart | 2130 | yes |
| `#/crafting` | Crafting Profits | 2218 | yes |
| `#/planner` | Profession Planner | 2454 | yes |
| `#/farming` | Farming Rankings | 2596 | yes |
| `#/routes` | Farming Routes | 2673 | yes |
| `#/ledger` | Gold Ledger | 2856 | yes |
| `#/portfolio` | Investment Portfolio | 2931 | yes |
| `#/characters` | Characters | 2998 | yes |
| `#/advisor` | AI Gold Advisor | 3078 | yes |
| `#/shuffles` | Profession Shuffles | 3114 | yes |
| `#/alerts` | Alerts | 3322 | yes |
| `#/vendorflips` | Vendor Flips | 3337 | yes |
| `#/myauctions` | My Auctions | 3438 | yes |
| `#/disenchant` | Disenchanting | 3480 | yes |
| `#/upgrades` | Upgrades for you | 3529 | yes |
| `#/shopping` | Shopping List | 3656 | yes |
| `#/myitems` | My Items | 3723 | yes |
| `#/stockhealth` | Inventory Health | 3752 | yes |
| `#/scorecard` | Signal Scorecard | 3809 | yes |
| `#/guides` | Gold Guides | 3988 | yes |
| `#/settings` | Settings & Data | 4491 | yes |

Every nav link has a view and every in-app `#/x` link targets an existing view (script check). All 5 element ids the
script looks up but `index.html` lacks (`toast`, `worker-banner`, `update-pill`, `app-update-pill`, `backfill-pill`)
are created at run time.

### 6.2 Addon frames and tabs

| Page / frame | Defined in | Notes |
|---|---|---|
| Window "Gold Intel" (`ns.shell`) | Shell.lua (NAV at :23) | 700×500, nav rail, badges, action bar |
| Home, Scan, Farm, Route, Settings ("More") | UI.lua (`P[1..5]`), RouteMap.lua (Route page body) | `ns.toggleUI(1..5)` legacy indices (Shell.lua:66) |
| Buy (lists Deals / Flips / Vendor), Cart (Shopping), Sell, My auctions (Mine), Snipe | Shell.lua + AHPanel.lua (`ns.ahRows`) | AH pages (`ah = true`), live AH data |
| Tab "Deals & flips" (`TabDeals`, ext `deals`, order 10) | TabDeals.lua → Tabs.lua `T.register` | app data-file section |
| Tab "Crafting & planner" (`TabCraft`, ext `crafting`, 20) | TabCraft.lua | views Top crafts / Level plan / Shopping list |
| Tab "My auctions & trackers" (`TabAuctions`, ext `auctions`, 30) | TabAuctions.lua | app data-file section |
| Tab "Item intel" (`TabIntel`, ext `intel`, 40) | TabIntel.lua | also `/gi item` |
| AH scan button + own-auction record | AHButton.lua | on Blizzard's AH frame |
| Options panel `GoldIntelOptionsPanel`, minimap button `GoldIntelMinimapButton` | Options.lua | 19 options |
| Profession profit panel | Professions.lua | beside the trade-skill window |
| Route overlay `GoldIntelRouteOverlay`, tracker | RouteMap.lua | world map |
| Mail bar `GoldIntelMailBar`, toasts `GoldIntelToast`, menus `GoldIntelMenu` | Extras.lua, Style.lua | |
| Tooltip lines | Tooltip.lua | `TooltipDataProcessor` post-call, fallback `OnTooltipSetItem` |

Duplicated surfaces worth knowing (not defects by themselves): the core page **My auctions** (live AH, AHPanel.lua) and
the data-file tab **My auctions & trackers** (app data) show overlapping data; likewise **Buy → Deals/Flips** (live)
and the **Deals & flips** tab (app). The doubled-rows problem in My auctions is KNOWN-IN-FLIGHT.

## 7. HTTP API endpoints

`App.__init__` (`core/goldintel/api/server.py:108-260`) registers 128 routes; extracted by instantiating `App` on a
temp DB (`work/inventory/routes.py`). Outside the table: `GET /api/csrf` (server.py:2005, per-boot write token),
`GET /healthz` (server.py:1995), static files from `WEB_DIR`. "app.js" = line numbers of the dashboard's call sites;
"tests" = test files that name the path (every route is named by at least one test; 33 only by the
`test_routes_all.py` smoke table).

| # | Method | Path | Handler | app.js call sites | Tests |
|---|---|---|---|---|---|
| 1 | GET | `/api/status` | status | 546, 614, 4492 | test_api_advisor, test_csrf, test_e2e_perf … |
| 2 | GET | `/api/version` | version | 674, 3271, 3279 | test_live, test_routes_all, test_version … |
| 3 | GET | `/api/markets` | lambda | **none** | test_routes_all |
| 4 | GET | `/api/overview` | lambda | 738, 1742 | test_api_advisor, test_performance_paths, test_routes_all … |
| 5 | GET | `/api/items` | lambda | 810 | test_api_advisor, test_performance_paths, test_routes_all … |
| 6 | GET | `/api/items/{key}` | lambda | 833 | test_e2e_perf, test_intel_section, test_routes_all … |
| 7 | GET | `/api/items/{key}/signals` | lambda | 1566 | test_docs_current, test_routes_all, test_signals |
| 8 | GET | `/api/items/{key}/hours` | item_hours | 906 | test_hours, test_intel_section, test_routes_all |
| 9 | GET | `/api/hours` | house_hours | 1475 | test_hours, test_routes_all, test_trust_ui |
| 10 | GET | `/api/signals/shortage` | lambda | 1543 | test_routes_all, test_signals |
| 11 | GET | `/api/signals/flow` | signals_flow | 1497 | test_routes_all, test_signals, test_trust_ui |
| 12 | GET | `/api/signals/dips` | lambda | 1519 | test_routes_all, test_signals, test_trust_ui |
| 13 | GET | `/api/flips` | flips | 1448, 1622 | test_api_advisor, test_deals_section, test_performance_paths … |
| 14 | GET | `/api/craft-plan` | craft_plan | 2333, 2396 | test_craft_budget, test_routes_all |
| 15 | POST | `/api/craft-plan` | craft_plan_save | 2333, 2396 | test_craft_budget, test_routes_all |
| 16 | POST | `/api/craft-plan/clear` | craft_plan_clear | 2322 | test_craft_budget, test_routes_all |
| 17 | GET | `/api/craft-tracker` | lambda | 175, 1106 | test_auctions_section, test_routes_all |
| 18 | GET | `/api/flip-tracker` | lambda | 175, 1042 | test_auctions_section, test_routes_all |
| 19 | GET | `/api/item-names` | lambda | 479, 517 | test_routes_all |
| 20 | GET | `/api/sniper-settings` | lambda | 1275, 1288 | test_posting, test_routes_all |
| 21 | POST | `/api/sniper-settings` | set_sniper | 1275, 1288 | test_posting, test_routes_all |
| 22 | GET | `/api/posting-rules` | get_post_rules | 1298, 1362 | test_posting, test_routes_all |
| 23 | POST | `/api/posting-rules` | set_post_rules | 1298, 1362 | test_posting, test_routes_all |
| 24 | GET | `/api/events` | lambda | 1173, 1259 | test_events, test_routes_all |
| 25 | POST | `/api/events` | add_event | 1173, 1259 | test_events, test_routes_all |
| 26 | POST | `/api/events/{eid}/delete` | del_event | 1266 | test_docs_current, test_routes_all |
| 27 | GET | `/api/events/{eid}/plan` | event_plan | 1186 | test_routes_all |
| 28 | GET | `/api/swing` | lambda | 957 | test_routes_all |
| 29 | GET | `/api/cross-ah` | lambda | 1763 | test_deals_section, test_feature_gaps, test_routes_all … |
| 30 | POST | `/api/capital-plan` | capital_plan | 1676 | test_api_advisor, test_routes_all |
| 31 | POST | `/api/tracker/remove` | tracker_remove | 1008 | test_flip_tracker, test_routes_all |
| 32 | POST | `/api/tracker/remove/{rid}/undo` | tracker_undo | 1031 | test_routes_all |
| 33 | GET | `/api/disenchant` | disenchant | 3491 | test_routes_all |
| 34 | GET | `/api/upgrades` | upgrades | 3587 | test_item_link_stats, test_routes_all, test_upgrades … |
| 35 | POST | `/api/upgrades/weights` | upgrade_weights | 3559 | test_routes_all, test_upgrades |
| 36 | GET | `/api/my-auctions` | lambda | 3439 | test_auctions_section, test_routes_all |
| 37 | GET | `/api/recipe-names` | recipe_names | 3658 | test_routes_all |
| 38 | GET | `/api/crafting` | crafting | 2347 | test_api_advisor, test_crafting_catalog, test_crafting_section … |
| 39 | GET | `/api/leveling` | leveling | 2482 | test_crafting_section, test_routes_all |
| 40 | GET | `/api/deposits` | lambda | **none** | test_routes_all |
| 41 | POST | `/api/recipes/{rid}/bands` | set_bands | 2584 | test_api_advisor, test_routes_all |
| 42 | GET | `/api/farming` | lambda | 2598 | test_api_advisor, test_feature_gaps, test_pipeline_farming … |
| 43 | GET | `/api/farming/route` | route_plan | 2779 | test_api_advisor, test_pipeline_farming, test_routes_all |
| 44 | GET | `/api/farming/route/active` | lambda | 2786, 2808, 2814 | test_pipeline_farming, test_route_map, test_routes_all |
| 45 | POST | `/api/farming/route/active` | route_active | 2786, 2808, 2814 | test_pipeline_farming, test_route_map, test_routes_all |
| 46 | GET | `/api/world` | world | 2687, 2755, 2760 | test_api_advisor, test_pipeline_farming, test_routes_all |
| 47 | GET | `/api/everloot` | lambda | 2687 | test_routes_all |
| 48 | POST | `/api/everloot/sync` | trigger_everloot | 2697 | test_routes_all |
| 49 | GET | `/api/hub` | hub_status | 4258, 4272 | test_csrf, test_hub_validation, test_routes_all |
| 50 | GET | `/api/calibration` | lambda | 4347 | test_calibration, test_routes_all |
| 51 | POST | `/api/calibration/refresh` | lambda | 4368 | test_calibration, test_routes_all |
| 52 | GET | `/api/item-sales` | lambda | 4322 | test_calibration, test_routes_all |
| 53 | GET | `/api/own-sync` | own_sync_status | 4381, 4385 | test_calibration, test_routes_all |
| 54 | POST | `/api/own-sync` | own_sync_update | 4381, 4385 | test_calibration, test_routes_all |
| 55 | POST | `/api/autowatch/retry` | autowatch_retry | 582 | test_routes_all |
| 56 | GET | `/api/sales` | lambda | 2864 | test_auctions_section, test_routes_all |
| 57 | GET | `/api/addon-data` | lambda | 1958, 4181, 4189 | test_routes_all |
| 58 | POST | `/api/addon-data` | addon_data_now | 1958, 4181, 4189 | test_routes_all |
| 59 | POST | `/api/shopping-list/save` | save_shopping_list | 3668 | test_routes_all |
| 60 | GET | `/api/app-update` | app_update | 3282, 3300, 4218 | test_app_update, test_csrf, test_routes_all |
| 61 | POST | `/api/app-update/check` | app_update_check | 4230 | test_app_update, test_routes_all |
| 62 | POST | `/api/app-update/install` | app_update_install | 3265, 3272 | test_routes_all, test_worker_loops |
| 63 | POST | `/api/app-update/seen` | app_update_seen | 3296 | test_routes_all |
| 64 | POST | `/api/app-update/auto` | app_update_auto | 4239 | test_app_update, test_routes_all |
| 65 | POST | `/api/app-update/channel` | app_update_channel | 4242 | test_app_update, test_routes_all |
| 66 | GET | `/api/backups` | backups | 3407, 3432 | test_backup, test_routes_all |
| 67 | POST | `/api/backups/create` | backups_create | 3428 | test_backup, test_routes_all |
| 68 | POST | `/api/backups/restore` | backups_restore | 3423 | test_routes_all |
| 69 | POST | `/api/backups/keep` | backups_keep | 3429 | test_backup, test_routes_all |
| 70 | GET | `/api/perf` | perf | 4203 | test_performance_paths, test_routes_all |
| 71 | GET | `/api/profile` | profile | **none** | test_csrf, test_routes_all |
| 72 | POST | `/api/hub` | hub_update | 4258, 4272 | test_csrf, test_hub_validation, test_routes_all |
| 73 | GET | `/api/shuffles` | lambda | 3210 | test_routes_all, test_trust_ui |
| 74 | GET | `/api/deals` | deals | 3314, 3323 | test_routes_all |
| 75 | POST | `/api/deals/seen` | deals_seen | 3324 | test_routes_all |
| 76 | GET | `/api/alert-settings` | lambda | 3944, 3946, 3947 | test_routes_all |
| 77 | POST | `/api/alert-settings` | save_alert_settings | 3944, 3946, 3947 | test_routes_all |
| 78 | POST | `/api/deals/test` | test_notify | 3953 | test_routes_all |
| 79 | GET | `/api/briefing` | briefing | 750 | test_csrf, test_routes_all, test_trust_ui |
| 80 | GET | `/api/remote` | lambda | 3969, 3970, 3972 | test_csrf, test_routes_all |
| 81 | POST | `/api/remote` | remote_toggle | 3969, 3970, 3972 | test_csrf, test_routes_all |
| 82 | GET | `/api/privacy` | privacy_status | 4160 | test_routes_all, test_secrets_privacy |
| 83 | POST | `/api/privacy/purge-names` | privacy_purge_names | 4168 | test_routes_all |
| 84 | GET | `/api/inventory-health` | inventory_health | 3753 | test_pipeline_inventory_health, test_routes_all |
| 85 | GET | `/api/my-items` | lambda | 3724 | test_routes_all, test_trust_ui |
| 86 | GET | `/api/scorecard` | lambda | 3811 | test_routes_all |
| 87 | GET | `/api/scorecard/rules` | lambda | 3836 | test_routes_all |
| 88 | GET | `/api/capital-rank` | capital_rank | 3918 | test_routes_all, test_strategy_v2, test_trust_ui |
| 89 | POST | `/api/capital-rank/crafts` | capital_rank_crafts | 3933 | test_routes_all |
| 90 | GET | `/api/vendor-flips` | lambda | 3339 | test_deals_section, test_routes_all |
| 91 | GET | `/api/shopping-list` | shopping | 3684 | test_routes_all |
| 92 | GET | `/api/cart` | lambda | 1922, 1933 | test_api_advisor, test_cart_check, test_routes_all … |
| 93 | POST | `/api/cart` | save_cart | 1922, 1933 | test_api_advisor, test_cart_check, test_routes_all … |
| 94 | POST | `/api/cart/recheck` | recheck_cart | 2044 | test_cart_check, test_routes_all |
| 95 | GET | `/api/best-days` | lambda | **none** | test_routes_all |
| 96 | GET | `/api/guides` | lambda | 4004 | test_guides, test_routes_all |
| 97 | GET | `/api/guides/check` | guide_check | 4052 | test_guides, test_routes_all |
| 98 | POST | `/api/guides/state` | guide_state | 4010 | test_guides, test_routes_all |
| 99 | POST | `/api/guides/link` | guide_link | 4114 | test_guides, test_routes_all |
| 100 | POST | `/api/guides/follow` | guide_follow | 4089, 4092 | test_routes_all, test_worker_supervision |
| 101 | POST | `/api/guides/refresh` | guide_refresh | 4099 | test_routes_all |
| 102 | GET | `/api/secrets` | lambda | 4421, 4429 | test_api_advisor, test_csrf, test_parity_features … |
| 103 | POST | `/api/secrets` | save_secret | 4421, 4429 | test_api_advisor, test_csrf, test_parity_features … |
| 104 | GET | `/api/ledger` | lambda | 2864 | test_api_advisor, test_e2e_perf, test_routes_all |
| 105 | POST | `/api/ledger/manual` | manual_tx | 2899 | test_routes_all |
| 106 | GET | `/api/characters` | lambda | 2167, 2456, 3001 | test_api_advisor, test_e2e_perf, test_routes_all |
| 107 | GET | `/api/characters/worth` | characters_worth | 3000 | test_routes_all, test_trust_ui, test_worth |
| 108 | GET | `/api/portfolio` | lambda | 2932, 2976 | test_api_advisor, test_feature_gaps, test_routes_all … |
| 109 | POST | `/api/portfolio` | add_position | 2932, 2976 | test_api_advisor, test_feature_gaps, test_routes_all … |
| 110 | POST | `/api/portfolio/{pid}/close` | close_position | 2946 | test_feature_gaps, test_routes_all |
| 111 | POST | `/api/portfolio/{pid}/delete` | delete_position | 2954 | test_feature_gaps, test_routes_all |
| 112 | GET | `/api/watchlist` | watchlist | 839, 1448 | test_auctions_section, test_feature_gaps, test_routes_all |
| 113 | POST | `/api/watchlist` | add_watch | 839, 1448 | test_auctions_section, test_feature_gaps, test_routes_all |
| 114 | POST | `/api/watchlist/delete` | del_watch | 1467 | test_feature_gaps, test_routes_all |
| 115 | GET | `/api/alerts` | lambda | 850, 1448 | test_api_advisor, test_routes_all |
| 116 | POST | `/api/alerts` | add_alert | 850, 1448 | test_api_advisor, test_routes_all |
| 117 | POST | `/api/alerts/{aid}/delete` | del_alert | 1473 | test_routes_all |
| 118 | GET | `/api/settings` | get_settings | 1608, 4152, 4162, 4492, 4513 | test_api_advisor, test_csrf, test_ollama … |
| 119 | GET | `/api/db-compact` | db_compact_status | 3378, 3393, 3396 | test_csrf, test_routes_all |
| 120 | POST | `/api/db-compact` | db_compact_start | 3378, 3393, 3396 | test_csrf, test_routes_all |
| 121 | POST | `/api/settings` | set_settings | 1608, 4152, 4162, 4492, 4513 | test_api_advisor, test_csrf, test_ollama … |
| 122 | POST | `/api/import/savedvariables` | import_sv | 4504 | test_api_advisor, test_csrf, test_live … |
| 123 | POST | `/api/import/observations` | import_obs | 4504 | test_api_advisor, test_routes_all, test_writer_perf |
| 124 | POST | `/api/advisor/chat` | chat | 3101 | test_api_advisor, test_routes_all, test_trust_ui … |
| 125 | POST | `/api/backfill/ahfyi` | trigger_backfill | 4487 | test_routes_all |
| 126 | GET | `/api/advisor/status` | lambda | 4138 | test_routes_all |
| 127 | GET | `/api/advisor/history` | lambda | 3092 | test_routes_all, test_worker_supervision |
| 128 | GET | `/api/meta` | lambda | 1604, 3080 | test_routes_all |

Route ↔ UI cross-reference (`routes.py`):
- Every `/api/` path web/app.js calls exists with the right method (the only unmatched path, `/api/csrf`, is the
  special route above; `/api/shopping-list/save` is a `POST` sent through `apiFetch`, correct).
- Routes the dashboard never calls: `GET /api/best-days`, `GET /api/deposits` (no other caller in the product);
  `GET /api/markets` (used by `windows/goldintel_win.py:486` self-test and `tools/bench_api.py`);
  `GET /api/profile` (diagnostics, HTML profiler). See APP-906.

## 8. Database

`core/goldintel/db/schema.sql` (913 lines) — 71 tables, 17 `CREATE INDEX`; migrations in `db/repository.py`
(`migrate()`, :239). Usage per table from `work/inventory/tables.py` (writers = INSERT/UPDATE/REPLACE sites, readers =
FROM/JOIN sites in production code; verified by grep for the flagged ones).

| Table | schema.sql line | Writer files | Reader files | Flag |
|---|---|---|---|---|
| `schema_migrations` | 7 | 1 | 2 |  |
| `market` | 13 | 1 | 14 |  |
| `market_alias` | 24 | 2 | 4 |  |
| `item` | 33 | 3 | 10 |  |
| `ingest_batch` | 50 | 3 | 21 |  |
| `ingest_rejection` | 66 | 1 | 0 | write-only (repository.py:613), never pruned |
| `auction_observation` | 72 | 3 | 19 |  |
| `price_daily` | 98 | 3 | 17 |  |
| `data_quality_issue` | 114 | 1 | 3 |  |
| `profession` | 123 | 1 | 4 |  |
| `recipe` | 130 | 4 | 3 |  |
| `recipe_reagent` | 145 | 1 | 1 |  |
| `recipe_output` | 152 | 1 | 1 |  |
| `vendor` | 162 | 1 | 0 | write-only (app_repo.py:214) |
| `vendor_price` | 171 | 1 | 2 |  |
| `farm_location` | 182 | 0 | 0 | never touched |
| `loot_table_entry` | 195 | 2 | 6 |  |
| `character` | 208 | 3 | 11 |  |
| `character_profession` | 219 | 1 | 2 |  |
| `character_recipe` | 227 | 1 | 3 |  |
| `farming_session` | 234 | 2 | 4 |  |
| `farming_session_item` | 247 | 2 | 2 |  |
| `crafting_session` | 254 | 0 | 0 | never touched |
| `gold_transaction` | 264 | 1 | 3 |  |
| `market_recommendation` | 280 | 0 | 0 | never touched |
| `watchlist` | 291 | 3 | 4 |  |
| `inventory_snapshot` | 299 | 1 | 8 |  |
| `loot_event` | 308 | 0 | 0 | never touched |
| `addon_diagnostic` | 320 | 1 | 2 |  |
| `price_alert` | 330 | 3 | 2 |  |
| `portfolio_position` | 343 | 2 | 2 |  |
| `user_setting` | 357 | 4 | 5 |  |
| `advisor_message` | 362 | 1 | 1 |  |
| `world_position` | 372 | 2 | 2 |  |
| `gold_snapshot` | 386 | 1 | 3 |  |
| `recipe_difficulty_obs` | 394 | 1 | 0 | write-only (importer.py:886) |
| `external_daily` | 404 | 1 | 2 |  |
| `external_fetch` | 416 | 2 | 1 |  |
| `map_bounds` | 427 | 1 | 1 |  |
| `map_name` | 436 | 2 | 2 |  |
| `guide_source` | 444 | 2 | 2 |  |
| `guide` | 457 | 2 | 2 |  |
| `disenchant_band` | 483 | 1 | 2 |  |
| `disenchant_material` | 491 | 1 | 3 |  |
| `deal_alert` | 500 | 2 | 4 |  |
| `demand_daily` | 515 | 0 | 1 | v1, only DELETEd (maintenance.py:115) |
| `demand_repo_daily` | 526 | 0 | 1 | v1, only DELETEd (maintenance.py:116); hub.py:221 mentions it in a docstring only |
| `auction_mail` | 538 | 2 | 13 |  |
| `content_event` | 557 | 2 | 4 |  |
| `craft_log` | 569 | 1 | 3 |  |
| `quest_item` | 579 | 1 | 2 |  |
| `npc_coin` | 593 | 1 | 3 |  |
| `addon_drop_total` | 604 | 1 | 1 |  |
| `npc_level` | 617 | 1 | 1 |  |
| `recipe_catalog` | 628 | 1 | 4 |  |
| `catalog_item` | 647 | 1 | 7 |  |
| `trainer_service` | 655 | 1 | 2 |  |
| `demand2_daily` | 668 | 1 | 6 |  |
| `tracker_removal` | 700 | 2 | 4 |  |
| `own_auction` | 713 | 1 | 5 |  |
| `own_auction_track` | 731 | 1 | 3 |  |
| `demand_calibration` | 765 | 1 | 1 |  |
| `demand_share` | 782 | 1 | 1 |  |
| `supply_flow_daily` | 799 | 1 | 2 |  |
| `supply_flow_batch` | 816 | 1 | 1 |  |
| `own_auction_hist_match` | 824 | 1 | 1 |  |
| `price_hourly` | 851 | 1 | 2 |  |
| `price_hourly_batch` | 862 | 1 | 1 |  |
| `character_gear` | 869 | 1 | 2 |  |
| `item_link_stats` | 885 | 1 | 2 |  |
| `character_talents` | 905 | 1 | 2 |  |

Indexes in schema.sql: `ix_obs_item_time` (auction_observation), `ix_tx_fp` (gold_transaction), `ix_advisor_conv` (advisor_message), `ix_world_map` (world_position), `ix_guide_pub` (guide), `ix_deal_alert_time` (deal_alert), `ix_batch_market_src_time` (ingest_batch), `ix_mail_item` (auction_mail), `ix_craft_log_time` (craft_log), `ix_recipe_catalog_prof` (recipe_catalog), `ix_price_daily_market_day` (price_daily), `ix_tx_amount_time` (gold_transaction), `ix_tx_time` (gold_transaction), `ix_gold_snapshot_time` (gold_snapshot), `ix_own_auction_char` (own_auction), `ix_own_track_item` (own_auction_track), `idx_item_link_stats_item` (item_link_stats).
Indexes created by code: `ux_addon_diagnostic` (m7), `ux_character_guid` (m8), `ux_quality_issue_day` (inline v6),
`ux_obs_batch_ref` / `ix_obs_batch_ref` (observation dedup; `INLINE_REBUILD_ROWS = 300_000`, else Settings →
Compact), `ix_obs_item_time` (rebuild path, repository.py:522).

**Migrations.** `SCHEMA_VERSION = 6` baseline (`schema_migrations` row); `MIGRATIONS` = (7) addon_diagnostic one row
per check (GI-055), (8) character guid + realm identity (GI-030), (9) own_auction.unit_price (GI-031);
`ADDED_COLUMNS` = 20 `ALTER TABLE … ADD COLUMN` (loot_table_entry, ingest_batch ×2, recipe_catalog, catalog_item ×14,
content_event, market); inline legacy rebuilds for inventory_snapshot ("v5"), data_quality_issue ("v6") and
price_alert (commented "v7", which is **not** numbered step 7 — naming only); `PRAGMA user_version` stamp = hash of
schema + steps + `MIGRATE_REV = "2026-11-28.1"`; backup before migrating (`backup.before_migrate`). Tested by
`test_migrations.py` (every historical schema from git history migrates to the current shape).

## 9. Shared libraries, contracts and duplicates

- **Byte-identical copy**: `data-repo/lifecycle.py` == `core/goldintel/market/lifecycle.py` (`cmp`: identical; guarded
  by `test_data_repo_parity.py`). Re-implementations kept in step by tests: `fetch.snapshot_stats ~ market/stats`,
  `fetch.fold_day ~ market/history.rollup_day`, `fetch._variant ~ ingest/variants.blizzard`, `fetch.parse_house ~
  ingest/parsers.parse_blizzard_house`.
- **Python ↔ Lua twins** (logic implemented twice, parity by tests): usual price (`posting.usual_price` ↔
  Selling.lua:170), fees/durations (`fees.py`, `market/durations.py` ↔ Deposits.lua, `test_fees_durations.*`),
  trust fields (`companion/trustexport.py` ↔ Data.lua, `test_ingame_trust*.lua`), item-link stats (`gear/itemstats.py` ↔
  Gear.lua, `test_itemstats.lua`).
- **Contracts**: SavedVariables `GoldIntelDB` (account) / `GoldIntelCharDB` (character), export schema 2
  (Core.lua:9) read by `companion/svparser.py` + `importer.py` (schema 1 and 2); `GoldIntelData.lua` written by
  `companion/datafile.py` (FORMAT/FORMAT_MINOR, `EXT_VERSION = 1`, `USER_KEYS` datafile.py:483) and read by Data.lua,
  Tabs.lua and Tab*.lua; in-game tab contract `docs/INGAME_TABS.md`; ack protocol (`ack`, `receipt`, scans kept until
  acknowledged; `test_ack_protocol.py`).
- **Top-level keys the addon writes but the importer ignores** (by design, UI-local state): `settings`, `account`,
  `sold` (Extras.lua sold toasts), `mailSent` (mail plan progress).

## 10. Configuration, build scripts, CI

| File | Purpose / notable content |
|---|---|
| `core/pyproject.toml` | version 0.12.0 (= TOC), `dependencies = []`, dev `pytest>=8`, pytest `testpaths`, marker `perf`, mypy settings |
| `ruff.toml` | py311, line 120, rule set F; excludes addon, web, tools/addon_test |
| `core/mypy-baseline.txt` | 260 lines; ratchet currently 358 errors = baseline 358 |
| `.env.example` | GOLDINTEL_DB, BLIZZARD_CLIENT_ID/SECRET, EVERLOOT_API_KEY, GOLDINTEL_LLM_PROVIDER, ANTHROPIC_API_KEY, GOLDINTEL_ANTHROPIC_MODEL, OPENAI_*, GOLDINTEL_API_TOKEN |
| `Dockerfile` / `.dockerignore` / `render.yaml` | hosted mode (see APP-901) |
| `.github/workflows/ci.yml` | jobs `tests` (Py 3.11 + 3.12, liblua5.1 + 5.4, `pytest -q core/tests`, `luarun.py` twice) and `lint` (ruff 0.16.9, mypy 2.3.1 ratchet, check_version, gen_api_docs --check) |
| `.github/workflows/windows-installer.yml` | reuses ci.yml, `release_decide.sh`, Windows pytest, PyInstaller (`--collect-data goldintel`, `--add-data web`, `--add-data addon/GoldIntel`), `--selftest`, Inno Setup (choco), optional Authenticode signing, SHA-256, upload-artifact |
| `data-repo/.github/workflows/snapshot.yml` | cron `23 */3 * * *`, 350-min job, hourly `fetch.py` + `recipes.py`, force-push `data` branch |
| `windows/release_decide.sh`, `installer.iss`, `macos/install.command`, `start-mac.command` | release numbering, installers, Mac LaunchAgent |
| `tools/*.py` | see §2 row 9 |

Not run by CI: `tools/lua_lint.py` (documented as T7 in RELEASE_CHECKLIST; `luarun.py` compiles every file anyway),
`tools/ui_smoke.js` (needs Playwright + a running server), coverage (`stdcov.py`), a Docker build. Note:
`python3 tools/lua_lint.py` with no arguments checks **0 files** and exits 0 (usage requires the file list).

## 11. Integrations and external dependencies

| Integration | Code | Direction / transport | Credentials |
|---|---|---|---|
| Blizzard Game Data API (auctions, items) | `sources/blizzard.py`, `sources/http.py`, `sync_once` (server.py:2443), `data-repo/fetch.py` | HTTPS OAuth client-credentials | BLIZZARD_CLIENT_ID/SECRET |
| Data repo (GitHub, `data` branch: manifest, snapshots, history, items, recipes) | `sources/hub.py`, `hub_validate.py`, `catalog_fetch.py`, `own_sync.py`, `house_match.py`; producer `data-repo/` | HTTPS raw files | none (public) |
| Everloot (world corpus, drops, disenchant rollups) | `sources/community.py`, `sources/everloot_sync.py`, `GET/POST /api/everloot*` | HTTPS API | EVERLOOT_API_KEY |
| auctionhouse.fyi (history backfill, book import) | `sources/backfill.py`, `ingest/parsers.py`, `POST /api/backfill/ahfyi` | HTTPS | none |
| QuestDB | `sources/questdb.py` | HTTP | optional |
| LLM providers: Anthropic, OpenAI-compatible, Ollama (local) | `advisor/providers.py`, `advisor/advisor.py`, `privacy.py` (cloud opt-in) | HTTPS / localhost | ANTHROPIC_API_KEY, OPENAI_API_KEY (settings.env / keychain, `secrets_store.py`) |
| Discord / macOS notifications for deals | `alerts.py` | webhook | DISCORD_WEBHOOK_URL |
| SavedVariables (WTF/…/GoldIntel.lua) | addon Core.lua etc. → `companion/svparser.py`, `importer.py`, `autowatch.py`, `POST /api/import/savedvariables` | file | — |
| GoldIntelData.lua (app → game) | `companion/datafile.py` (+ `ingame/`, `trustexport.py`) → `addon/GoldIntel/GoldIntelData.lua` (repo placeholder, 2 lines) → Data.lua/Tabs.lua | file | — |
| App updates | `appupdate.py` (Windows: releases of the data repo; Mac: git), `/api/app-update*` | HTTPS / git | signing thumbprint |
| Remote view / push | `api/remote.py`, `/api/remote` | LAN HTTP | API token |

**External dependencies (pinned versions).** Runtime: none — the core is standard-library only
(`pyproject.toml dependencies = []`), the addon uses only the WoW API, the dashboard is vanilla JS. Dev/CI:
`pytest>=8,<9` (CI; local run used pytest 9.1.1 without problems), `ruff==0.16.9`, `mypy==2.3.1`,
apt `liblua5.1-0`, `liblua5.4-0`; Windows build `pyinstaller==6.16.0`, `pytest==8.4.2` (requirements-build.in —
**the hash-locked requirements-build.txt is still a placeholder**, so the build installs without `--require-hashes`:
windows-installer.yml:78-81; GI-101 context), Inno Setup 6 via choco (unpinned); Actions `actions/checkout@v5`,
`actions/setup-python@v6`, `actions/upload-artifact@v4` (tags, not SHAs); Docker `python:3.13-slim` (tag, no digest);
`ui_smoke.js` needs `playwright` (unpinned, not installed here).

## 12. Unused, duplicated, orphaned and disconnected code — defect candidates

Method: AST reference scan of every def/class (`pydead.py`), import graph (`pyimports.py`), route ↔ app.js
(`routes.py`), settings key writes ↔ reads in Python and Lua (`settings_xref.py`, inline greps), Lua defined-never-
referenced and called-never-defined (`luadead.py`, `luacalls.py`), TOC ↔ files, message bus emit ↔ listen, schema
table writers/readers (`tables.py`). TOC vs directory: **31 TOC entries = 31 Lua files, none missing, none extra**;
`Bindings.xml` is auto-loaded by the client.

### APP-901 — Hosted Docker image cannot build: `.dockerignore` excludes the TOC the Dockerfile copies
- **Severity:** High (hosted mode only: every Railway/Render deploy of the current main fails at build). **Classification:** HIGH CONFIDENCE (conclusive code analysis; not reproduced — no Docker daemon in this sandbox and pulling the base image would need the network).
- **Location:** `.dockerignore:9` (`addon`), `Dockerfile:14` (`COPY addon/GoldIntel/GoldIntel.toc ./addon/GoldIntel/GoldIntel.toc`).
- **Evidence:** `.dockerignore` (added b882852, 2026-11-24) removes the whole `addon/` tree from the build context; the TOC COPY was added later in 57fe0b5 (2026-11-28, GI-083 one version source). Docker resolves COPY sources from the filtered context, so the step fails with "not found". No CI job builds the image.
- **Expected:** image builds and `/api/version` reports 0.12.0. **Actual:** build aborts at step `COPY addon/GoldIntel/GoldIntel.toc`.
- **Impact:** hosted mode cannot be (re)deployed; an existing deployment can't take any fix.
- **Suggested fix:** add `!addon/GoldIntel/GoldIntel.toc` after `addon` in `.dockerignore`, and add a `docker build` job to CI. (Owner: security/packaging.)

### APP-902 — `flip_strategy` setting is read but can never be written: alerts and the briefing always use "balanced"
- **Severity:** Low. **Classification:** CONFIRMED (code analysis: no writer exists).
- **Location:** readers `core/goldintel/alerts.py:61`, `core/goldintel/services.py:2596`; `App.SETTINGS` (server.py:1108-1111) does not list it, so `POST /api/settings` rejects it; web/app.js keeps the Flipping strategy only in localStorage (`flip.filters`, app.js:1605-1622).
- **Expected:** buy-signal alerts and the Overview briefing follow the strategy you chose. **Actual:** always "balanced", whatever the Flipping page shows.
- **Suggested fix:** persist the chosen strategy (add `flip_strategy` to `App.SETTINGS` and post it from the Flipping page), or drop the read.

### APP-903 — Crafting "My acquisition costs" has no way to enter costs; it silently prices like "Current AH cost"
- **Severity:** Low. **Classification:** CONFIRMED (code analysis).
- **Location:** option at `web/app.js:2221` (`method=user`); server reads setting `user_costs` (server.py:709) and passes it to `UserCostProvider` (services.py:1842, falls back to `Cheapest([vendor, buyq])`); `user_costs` is accepted by `POST /api/settings` (server.py:1129-1137) but **nothing in web/app.js ever sends it** (no occurrence of `user_costs`).
- **Expected:** a place to enter your own reagent costs, or no such option. **Actual:** choosing it yields the current-AH numbers under a "My acquisition costs" label.
- **Suggested fix:** add a cost editor (Settings or the crafting page) posting `user_costs`, or hide the option while the map is empty.

### APP-904 — Scheduled Blizzard sync result/error is recorded but never surfaced
- **Severity:** Low. **Classification:** CONFIRMED (code analysis).
- **Location:** `core/goldintel/api/server.py:2454, 2476, 2482` write `last_scheduled_sync` (incl. `{"error": …}`); no route, status field or UI reads it (only `test_api_advisor.py:287`).
- **Impact:** in hosted mode (GOLDINTEL_SYNC_MINUTES) a failing hourly sync is visible only in the server log; the dashboard keeps showing older data with no reason.
- **Suggested fix:** include it in `/api/status` and show it on Settings next to the other job states.

### APP-905 — Settings accepted and stored that nothing reads or no UI sets (Info)
- `capital`, `reserve`: validated and stored (server.py:1138-1147), **never read** (the code itself says "not read by any page yet (GI-077)") — KNOWN/accepted.
- `default_market`, `markets.per_realm`: read (services.py, markets.py:40) but no dashboard control (per-realm is deliberately off until C-22); `default_market` only via the API.
- **Classification:** CONFIRMED. **Severity:** Info.

### APP-906 — Routes no client calls (Info)
- `GET /api/best-days` (server.py:218) and `GET /api/deposits` (server.py:153) have no caller in web/app.js, the addon, launchers or the CLI (tests and bench only). `weekday_profile` reaches the UI only through `item_detail` (services.py:748). `GET /api/markets` (self-test, bench) and `GET /api/profile` (diagnostic) are intentional.
- **Classification:** CONFIRMED. **Severity:** Info (dead surface to maintain; no broken wiring).

### APP-907 — Dead Python functions (never referenced by production code; Info)
Unreferenced anywhere: `advisor/providers.py:284 provider_from_env`, `crafting/safeguards.py:21 other_houses_price`,
`crafting/valuation.py:102 LastSeenProvider`, `db/app_repo.py:208 recipe_rows`, `db/repository.py:110/565
resolve_market_alias` (protocol + impl), `gear/rules.py:170 _w`, `market/durations.py:152 posting_code`,
`market/impact.py:36 net_after_impact`, `market/lifecycle.py:44 _exposure_before_expiry` (also in the byte copy
`data-repo/lifecycle.py:44`), `market/quote.py:138 fixed_quote`, `services.py:540 Services.buy_quote` (only dict keys of
that name are used). Test-only: `advisor.ground`, `IngestService.import_manual`, `demand._gamma_quantile_bisect`,
`durations.code_for_hours`, `posting.lowest_competitor`, `posting.usual_price` (Lua twin's reference),
`everloot_sync.run_world_sync`, `WriterQueue.user_waiting`. Coverage confirms none of the unreferenced ones runs.
**Severity:** Info. Note `other_houses_price` and `LastSeenProvider` look like safeguards/fallbacks that were meant to
be wired (cross-house sanity check; last-seen price fallback) — engine agent may want to confirm intent.

### INT-901 — GoldIntelData top-level `recipes` is always an empty table (Info)
- `core/goldintel/companion/datafile.py:357` initialises `"recipes": {}` at the top level; nothing fills it (recipes are written per market, `mk["recipes"]`, datafile.py:443) and the addon reads only `m.recipes` (Data.lua:476-498). Harmless bytes; a leftover of an older format. **Classification:** CONFIRMED. **Severity:** Info.

### ADD-901 — `settings.quickScanBlocked` is remembered but never consulted
- **Severity:** Low. **Classification:** CONFIRMED (code analysis; the two tests only assert the flag is stored: `test_ahpanel.lua:98`, `test_press.lua:162`).
- **Location:** `addon/GoldIntel/AHPanel.lua:380` writes it; no reader in the addon (grep), the importer or the app.
- **Expected:** once the client has refused addon searches, the Quick scan isn't offered again (or says up front it is blocked). **Actual:** next session the button works as before and fails again on the first press.
- **Suggested fix:** check the flag in `A.quickStart()` / the button's enabled state, and clear it when a search later succeeds.

### ADD-902 — Settings defaults never read (Info)
`autoRescan` (Data.lua:18, default false) and `sessionAutoStop` (Core.lua:144) have no reader; `keepScans` is cleared
on purpose (Core.lua:147). **CONFIRMED**, Info.

### ADD-903 — Dead Lua functions and a dead cache branch (Info)
- Never referenced: `D.value` (Data.lua:271), `D.resetSeen` (Data.lua:520), `ns.sessionVendorValue` (Farming.lua:101), `ns.inPress` (Press.lua:31); legacy shims `A.refresh/A.build/A.toggle` (AHPanel.lua:711-713, "kept for older code paths"; `A.toggle` is reached by `/gi panel`, Options.lua:210, but never in tests).
- Called but never defined: `A.ahRowsCached` (Shell.lua:349, guarded `A.ahRowsCached and …`): the cached branch can never run, every list refresh recomputes `ns.ahRows(name)` — relevant to the addonui/perf owners.
- Test-only: `ns.durationHours` (Deposits.lua:223), `ns.itemStatsPending` (Gear.lua:325), `Sh.navKeys` (Shell.lua:65), `T.snapshot` (Tabs.lua:562).
- **CONFIRMED**, Info.

### DB-901 — Orphan and write-only tables (Low/Info)
- Never written or read: `farm_location` (schema.sql:182), `crafting_session` (:254), `market_recommendation` (:280), `loot_event` (:308).
- Demand v1 tables `demand_daily` (:515), `demand_repo_daily` (:526): only `DELETE`d on every maintenance pass (maintenance.py:115-116).
- Write-only: `vendor` (:162; written app_repo.py:214, never read — vendor prices come from `vendor_price`), `recipe_difficulty_obs` (:394; importer.py:886), `ingest_rejection` (:66; repository.py:613). **No code ever deletes from `ingest_rejection` or `ingest_batch`** (grep `DELETE FROM ingest` = 0 hits): both grow with every import forever (rows are small; rate depends on rejects). Hand-off to dbperf for growth measurement.
- **CONFIRMED** (code analysis). Severity Info (orphans), Low (unbounded write-only growth).

### APP-908 — Flaky test makes CI (and the Windows release gate) fail at random
- **Severity:** Medium (CI blocks merges and the Windows build runs the same suite). **Classification:** CONFIRMED (reproduced).
- **Location:** `core/tests/test_writer_perf.py:735` (`test_warm_process_returns_exactly_what_the_api_computes`).
- **Reproduction:** `cd src/core && python3 -m pytest -q -p no:cacheprovider tests/test_writer_perf.py::test_warm_process_returns_exactly_what_the_api_computes` run 3×: passed, **failed**, passed (logs: `work/inventory/pytest.log` has the full-suite failure: "At index 6 diff: {'item_key': '9000003', … 'confidence': 0.777 …}").
- **Cause:** the earlier assertion compares through `_clockless()` (ages dropped, confidences type-checked) because the child computes on a later clock (TST-004), but the final assertion compares the cached child build with the parent's raw `want` (`== want`), so a confidence that decays across a rounding boundary fails it.
- **Suggested fix:** compare `_clockless(app.dispatch(...)) == _clockless(want)` on line 735.

### Further disconnection notes (no defect)
- Message bus, key bindings, slash-command chain, TOC, nav ↔ views, app.js ↔ routes: fully connected (see §5-7).
- `companion/ingame/*` are loaded dynamically (not orphans). `farming/__init__.py`-style empty package markers: 13.
- Docs reference `AUDIT_MASTER_REPORT.md` (RELEASE_CHECKLIST.md, ROADMAP.md), which is not in the repo (it lives in the audit folder).
- KNOWN-IN-FLIGHT, not re-reported: Tabs.lua `place()` column overlap / window scaling; My auctions doubled rows and the owned-auction unit price divided twice.


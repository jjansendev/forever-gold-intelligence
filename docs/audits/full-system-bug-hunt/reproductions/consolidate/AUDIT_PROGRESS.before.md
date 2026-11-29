# AUDIT_PROGRESS — per-file inspection register

Seeded by the **inventory** agent (structure owner). One row per file in the snapshot (343). Owners fill in their own
rows: set **Status** to `inspected`, `partially` or `excluded (<reason>)`, and fill *Tests performed*, *Findings*
(IDs) and *Remaining investigation*. Do not add or remove rows without telling inventory; keep the columns.

Owner scopes: **addoncore** = addon non-UI Lua (Core, Press, Diagnostics, Data, Collectors, Scanner, Selling, Sniper,
Mail, Deposits, Farming, World, Gear, Professions, Helpers, Bounds, AHButton, Tooltip data path); **addonui** = Shell,
Style, UI, Tabs, Tab*.lua, AHPanel, Options, Extras, RouteMap, Tooltip rendering, Bindings.xml, TOC; **companion** =
api/server, warmproc, services, cli, advisor, alerts, events, supervisor, guides, other core glue + web/;
**integration** = companion/ (importer, svparser, datafile, autowatch, ingame/, trustexport), sources/, ingest/,
data-repo pipeline, GoldIntelData.lua and the SV/data-file contracts; **engine** = market/, crafting/, flipping/,
farming/, ledger/, gear/, fees, posting, money, worth, cartcheck, inventory_health, markets, levelguide, scorecard;
**dbperf** = db/, writer, userwrite, backup, recovery, maintenance, memsize + perf tooling; **security** =
api/httpguard, api/remote, secrets_store, privacy, appupdate, windows/, macos/, hosted packaging, data-repo workflow;
**inventory** = repo config, CI, docs, dev tooling. Tests are assigned to the owner of the main module they exercise.

Inventory's own rows are filled in (wiring/coverage pass). For every other row inventory has already run the
repository-wide wiring scans (AST/route/settings/TOC/bus/schema) — noted as "wiring scan (inventory)" — but the owner's
full inspection is still pending.

| Directory | File | Component | Owner agent | Status | Tests performed | Findings | Remaining investigation |
|---|---|---|---|---|---|---|---|
| `/` | `.dockerignore` | Hosted mode | security | pending | wiring scan (inventory) | APP-901 | full inspection by owner |
| `/` | `.env.example` | Repo config | security | pending | wiring scan (inventory) | — | full inspection by owner |
| `.github/workflows` | `ci.yml` | CI | inventory | inspected | luarun/pytest/ruff/mypy/api-docs runs; wiring scans | APP-908 (gate), no docker build | — |
| `.github/workflows` | `windows-installer.yml` | CI | security | pending | wiring scan (inventory) | — | full inspection by owner |
| `/` | `.gitignore` | Repo config | inventory | inspected | luarun/pytest/ruff/mypy/api-docs runs; wiring scans | — | — |
| `/` | `Dockerfile` | Hosted mode | security | pending | wiring scan (inventory) | APP-901 | full inspection by owner |
| `/` | `README.md` | Repo config | inventory | inspected | luarun/pytest/ruff/mypy/api-docs runs; wiring scans | — | — |
| `addon/GoldIntel` | `AHButton.lua` | Addon | addoncore | pending | wiring scan (inventory); Lua function coverage measured (11 §3) | — | full inspection by owner |
| `addon/GoldIntel` | `AHPanel.lua` | Addon | addonui | pending | wiring scan (inventory); Lua function coverage measured (11 §3) | ADD-901, ADD-903 (wiring) | full inspection by owner |
| `addon/GoldIntel` | `Bindings.xml` | Addon | addonui | pending | wiring scan (inventory) | — | full inspection by owner |
| `addon/GoldIntel` | `Bounds.lua` | Addon | addoncore | pending | wiring scan (inventory); Lua function coverage measured (11 §3) | — | full inspection by owner |
| `addon/GoldIntel` | `Collectors.lua` | Addon | addoncore | pending | wiring scan (inventory); Lua function coverage measured (11 §3) | — | full inspection by owner |
| `addon/GoldIntel` | `Core.lua` | Addon | addoncore | pending | wiring scan (inventory); Lua function coverage measured (11 §3) | ADD-902 (wiring) | full inspection by owner |
| `addon/GoldIntel` | `Data.lua` | Addon | addoncore | pending | wiring scan (inventory); Lua function coverage measured (11 §3) | ADD-902, ADD-903 (wiring) | full inspection by owner |
| `addon/GoldIntel` | `Deposits.lua` | Addon | addoncore | pending | wiring scan (inventory); Lua function coverage measured (11 §3) | — | full inspection by owner |
| `addon/GoldIntel` | `Diagnostics.lua` | Addon | addoncore | pending | wiring scan (inventory); Lua function coverage measured (11 §3) | — | full inspection by owner |
| `addon/GoldIntel` | `Extras.lua` | Addon | addonui | pending | wiring scan (inventory); Lua function coverage measured (11 §3) | — | full inspection by owner |
| `addon/GoldIntel` | `Farming.lua` | Addon | addoncore | pending | wiring scan (inventory); Lua function coverage measured (11 §3) | ADD-903 (wiring) | full inspection by owner |
| `addon/GoldIntel` | `Gear.lua` | Addon | addoncore | pending | wiring scan (inventory); Lua function coverage measured (11 §3) | — | full inspection by owner |
| `addon/GoldIntel` | `GoldIntel.toc` | Addon | addonui | pending | wiring scan (inventory) | — | full inspection by owner |
| `addon/GoldIntel` | `GoldIntelData.lua` | Addon | integration | pending | wiring scan (inventory); Lua function coverage measured (11 §3) | — | full inspection by owner |
| `addon/GoldIntel` | `Helpers.lua` | Addon | addoncore | pending | wiring scan (inventory); Lua function coverage measured (11 §3) | — | full inspection by owner |
| `addon/GoldIntel` | `Mail.lua` | Addon | addoncore | pending | wiring scan (inventory); Lua function coverage measured (11 §3) | — | full inspection by owner |
| `addon/GoldIntel` | `Options.lua` | Addon | addonui | pending | wiring scan (inventory); Lua function coverage measured (11 §3) | — | full inspection by owner |
| `addon/GoldIntel` | `Press.lua` | Addon | addoncore | pending | wiring scan (inventory); Lua function coverage measured (11 §3) | ADD-903 (wiring) | full inspection by owner |
| `addon/GoldIntel` | `Professions.lua` | Addon | addoncore | pending | wiring scan (inventory); Lua function coverage measured (11 §3) | — | full inspection by owner |
| `addon/GoldIntel` | `README.md` | Addon | addonui | pending | wiring scan (inventory) | — | full inspection by owner |
| `addon/GoldIntel` | `RouteMap.lua` | Addon | addonui | pending | wiring scan (inventory); Lua function coverage measured (11 §3) | — | full inspection by owner |
| `addon/GoldIntel` | `Scanner.lua` | Addon | addoncore | pending | wiring scan (inventory); Lua function coverage measured (11 §3) | — | full inspection by owner |
| `addon/GoldIntel` | `Selling.lua` | Addon | addoncore | pending | wiring scan (inventory); Lua function coverage measured (11 §3) | — | full inspection by owner |
| `addon/GoldIntel` | `Shell.lua` | Addon | addonui | pending | wiring scan (inventory); Lua function coverage measured (11 §3) | ADD-903 (wiring) | full inspection by owner |
| `addon/GoldIntel` | `Sniper.lua` | Addon | addoncore | pending | wiring scan (inventory); Lua function coverage measured (11 §3) | — | full inspection by owner |
| `addon/GoldIntel` | `Style.lua` | Addon | addonui | pending | wiring scan (inventory); Lua function coverage measured (11 §3) | — | full inspection by owner |
| `addon/GoldIntel` | `TabAuctions.lua` | Addon | addonui | pending | wiring scan (inventory); Lua function coverage measured (11 §3) | — | full inspection by owner |
| `addon/GoldIntel` | `TabCraft.lua` | Addon | addonui | pending | wiring scan (inventory); Lua function coverage measured (11 §3) | — | full inspection by owner |
| `addon/GoldIntel` | `TabDeals.lua` | Addon | addonui | pending | wiring scan (inventory); Lua function coverage measured (11 §3) | — | full inspection by owner |
| `addon/GoldIntel` | `TabIntel.lua` | Addon | addonui | pending | wiring scan (inventory); Lua function coverage measured (11 §3) | — | full inspection by owner |
| `addon/GoldIntel` | `Tabs.lua` | Addon | addonui | pending | wiring scan (inventory); Lua function coverage measured (11 §3) | — | full inspection by owner |
| `addon/GoldIntel` | `Tooltip.lua` | Addon | addoncore (data) + addonui (render) | pending | wiring scan (inventory); Lua function coverage measured (11 §3) | — | full inspection by owner |
| `addon/GoldIntel` | `UI.lua` | Addon | addonui | pending | wiring scan (inventory); Lua function coverage measured (11 §3) | — | full inspection by owner |
| `addon/GoldIntel` | `World.lua` | Addon | addoncore | pending | wiring scan (inventory); Lua function coverage measured (11 §3) | — | full inspection by owner |
| `core/goldintel` | `__init__.py` | Companion core | companion | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/advisor` | `__init__.py` | Advisor (LLM) | companion | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/advisor` | `advisor.py` | Advisor (LLM) | companion | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/advisor` | `providers.py` | Advisor (LLM) | companion | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel` | `alerts.py` | Companion core | companion | pending | wiring scan (inventory); line coverage measured (11 §2) | APP-902 (wiring) | full inspection by owner |
| `core/goldintel/api` | `__init__.py` | Companion API | companion | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/api` | `httpguard.py` | Companion API | security | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/api` | `remote.py` | Companion API | security | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/api` | `server.py` | Companion API | companion | pending | wiring scan (inventory); line coverage measured (11 §2) | APP-903/904/905/906 (wiring) | full inspection by owner |
| `core/goldintel/api` | `warmproc.py` | Companion API | companion | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel` | `appupdate.py` | Companion core | security | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel` | `backup.py` | Companion core | dbperf | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel` | `cartcheck.py` | Companion core | engine | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel` | `cli.py` | Companion core | companion | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/companion` | `__init__.py` | Companion integration | integration | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/companion` | `autowatch.py` | Companion integration | integration | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/companion` | `datafile.py` | Companion integration | integration | pending | wiring scan (inventory); line coverage measured (11 §2) | INT-901 (wiring) | full inspection by owner |
| `core/goldintel/companion` | `importer.py` | Companion integration | integration | pending | wiring scan (inventory); line coverage measured (11 §2) | DB-901 (wiring) | full inspection by owner |
| `core/goldintel/companion/ingame` | `__init__.py` | Companion integration | integration | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/companion/ingame` | `auctions.py` | Companion integration | integration | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/companion/ingame` | `crafting.py` | Companion integration | integration | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/companion/ingame` | `deals.py` | Companion integration | integration | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/companion/ingame` | `intel.py` | Companion integration | integration | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/companion` | `svparser.py` | Companion integration | integration | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/companion` | `trustexport.py` | Companion integration | integration | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/crafting` | `__init__.py` | Engine: crafting | engine | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/crafting` | `budget.py` | Engine: crafting | engine | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/crafting` | `levelguide.py` | Engine: crafting | engine | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/crafting` | `leveling.py` | Engine: crafting | engine | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/crafting` | `madecredit.py` | Engine: crafting | engine | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/crafting` | `plancredit.py` | Engine: crafting | engine | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/crafting` | `profit.py` | Engine: crafting | engine | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/crafting` | `ranking.py` | Engine: crafting | engine | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/crafting` | `safeguards.py` | Engine: crafting | engine | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/crafting` | `shuffle.py` | Engine: crafting | engine | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/crafting` | `tracker.py` | Engine: crafting | engine | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/crafting` | `valuation.py` | Engine: crafting | engine | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/data` | `recipes.json.gz` | Bundled data | integration | pending | wiring scan (inventory) | — | full inspection by owner |
| `core/goldintel/data` | `recipes.meta.json` | Bundled data | integration | pending | wiring scan (inventory) | — | full inspection by owner |
| `core/goldintel/db` | `__init__.py` | Database | dbperf | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/db` | `app_repo.py` | Database | dbperf | pending | wiring scan (inventory); line coverage measured (11 §2) | DB-901, APP-907 (wiring) | full inspection by owner |
| `core/goldintel/db` | `repository.py` | Database | dbperf | pending | wiring scan (inventory); line coverage measured (11 §2) | DB-901, APP-907 (wiring) | full inspection by owner |
| `core/goldintel/db` | `schema.sql` | Database | dbperf | pending | wiring scan (inventory) | DB-901 (wiring) | full inspection by owner |
| `core/goldintel` | `events.py` | Companion core | companion | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/farming` | `__init__.py` | Engine: farming | engine | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/farming` | `engine.py` | Engine: farming | engine | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/farming` | `realized.py` | Engine: farming | engine | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/farming` | `route_value.py` | Engine: farming | engine | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel` | `fees.py` | Companion core | engine | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/flipping` | `__init__.py` | Engine: flipping | engine | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/flipping` | `capital.py` | Engine: flipping | engine | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/flipping` | `crossah.py` | Engine: flipping | engine | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/flipping` | `engine.py` | Engine: flipping | engine | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/flipping` | `scorecard.py` | Engine: flipping | engine | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/flipping` | `tracker.py` | Engine: flipping | engine | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/gear` | `__init__.py` | Engine: gear | engine | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/gear` | `itemstats.py` | Engine: gear | engine | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/gear` | `rules.py` | Engine: gear | engine | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/gear` | `upgrades.py` | Engine: gear | engine | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/guides` | `__init__.py` | Guides | companion | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/guides` | `library.json` | Guides | engine | pending | wiring scan (inventory) | — | full inspection by owner |
| `core/goldintel/guides` | `service.py` | Guides | companion | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/ingest` | `__init__.py` | Ingest | integration | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/ingest` | `parsers.py` | Ingest | integration | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/ingest` | `service.py` | Ingest | integration | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/ingest` | `variants.py` | Ingest | integration | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel` | `inventory_health.py` | Companion core | engine | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/ledger` | `__init__.py` | Engine: ledger | engine | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/ledger` | `ledger.py` | Engine: ledger | engine | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel` | `logsetup.py` | Companion core | companion | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel` | `maintenance.py` | Companion core | dbperf | pending | wiring scan (inventory); line coverage measured (11 §2) | DB-901 (wiring) | full inspection by owner |
| `core/goldintel/market` | `__init__.py` | Engine: market | engine | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/market` | `analysis.py` | Engine: market | engine | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/market` | `calibration.py` | Engine: market | engine | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/market` | `demand.py` | Engine: market | engine | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/market` | `deposits.py` | Engine: market | engine | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/market` | `disenchant.py` | Engine: market | engine | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/market` | `durations.py` | Engine: market | engine | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/market` | `expiry.py` | Engine: market | engine | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/market` | `flow.py` | Engine: market | engine | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/market` | `forecast.py` | Engine: market | engine | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/market` | `history.py` | Engine: market | engine | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/market` | `history_match.py` | Engine: market | engine | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/market` | `hours.py` | Engine: market | engine | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/market` | `impact.py` | Engine: market | engine | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/market` | `lifecycle.py` | Engine: market | engine | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/market` | `quote.py` | Engine: market | engine | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/market` | `shrinkage.py` | Engine: market | engine | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/market` | `stats.py` | Engine: market | engine | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/market` | `watch.py` | Engine: market | engine | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel` | `markets.py` | Companion core | engine | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel` | `memsize.py` | Companion core | dbperf | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel` | `models.py` | Companion core | companion | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel` | `money.py` | Companion core | engine | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel` | `posting.py` | Companion core | engine | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel` | `privacy.py` | Companion core | security | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel` | `recovery.py` | Companion core | dbperf | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel` | `secrets_store.py` | Companion core | security | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel` | `services.py` | Companion core | companion | pending | wiring scan (inventory); line coverage measured (11 §2) | APP-902, APP-907 (wiring) | full inspection by owner |
| `core/goldintel` | `shutdown.py` | Companion core | companion | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/sources` | `__init__.py` | External sources | integration | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/sources` | `backfill.py` | External sources | integration | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/sources` | `blizzard.py` | External sources | integration | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/sources` | `catalog_fetch.py` | External sources | integration | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/sources` | `community.py` | External sources | integration | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/sources` | `everloot_sync.py` | External sources | integration | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/sources` | `house_match.py` | External sources | integration | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/sources` | `http.py` | External sources | integration | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/sources` | `hub.py` | External sources | integration | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/sources` | `hub_validate.py` | External sources | integration | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/sources` | `own_sync.py` | External sources | integration | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel/sources` | `questdb.py` | External sources | integration | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel` | `supervisor.py` | Companion core | companion | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel` | `trust_rows.py` | Companion core | companion | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel` | `userwrite.py` | Companion core | dbperf | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel` | `version.py` | Companion core | companion | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel` | `world_maps.py` | Companion core | companion | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel` | `worth.py` | Companion core | engine | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core/goldintel` | `writer.py` | Companion core | dbperf | pending | wiring scan (inventory); line coverage measured (11 §2) | — | full inspection by owner |
| `core` | `mypy-baseline.txt` | Repo config | inventory | inspected | luarun/pytest/ruff/mypy/api-docs runs; wiring scans | — | — |
| `core` | `pyproject.toml` | Repo config | inventory | inspected | luarun/pytest/ruff/mypy/api-docs runs; wiring scans | — | — |
| `core/tests` | `conftest.py` | Python tests | companion (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `farming_fixture.py` | Python tests | integration (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests/fixtures` | `GoldIntel_sample.lua` | Python tests | inventory (tests) | inspected | luarun/pytest/ruff/mypy/api-docs runs; wiring scans | — | — |
| `core/tests` | `ingame_demo_section.py` | Python tests | inventory (tests) | inspected | luarun/pytest/ruff/mypy/api-docs runs; wiring scans | — | — |
| `core/tests` | `ingame_harness.py` | Python tests | companion (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_ack_protocol.py` | Python tests | companion (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_addon_datafile.py` | Python tests | companion (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_addon_lua.py` | Python tests | integration (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_addon_scan_merge.py` | Python tests | integration (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_api_advisor.py` | Python tests | companion (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_app_update.py` | Python tests | companion (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_auction_mail.py` | Python tests | integration (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_auctions_section.py` | Python tests | companion (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_backfill.py` | Python tests | dbperf (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_backup.py` | Python tests | companion (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_bootstrap.py` | Python tests | dbperf (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_calibration.py` | Python tests | companion (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_cart_check.py` | Python tests | companion (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_companion_ledger.py` | Python tests | integration (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_craft_budget.py` | Python tests | companion (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_craft_tracker.py` | Python tests | integration (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_crafting_and_fees.py` | Python tests | engine (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_crafting_catalog.py` | Python tests | companion (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_crafting_section.py` | Python tests | companion (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_cross_ah.py` | Python tests | dbperf (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_csrf.py` | Python tests | companion (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_data_repo_parity.py` | Python tests | dbperf (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_datafile_ages.py` | Python tests | companion (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_datafile_shared_lists.py` | Python tests | companion (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_deals_section.py` | Python tests | companion (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_demand_v2.py` | Python tests | dbperf (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_deposits.py` | Python tests | integration (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_docs_current.py` | Python tests | inventory (tests) | inspected | luarun/pytest/ruff/mypy/api-docs runs; wiring scans | — | — |
| `core/tests` | `test_e2e_perf.py` | Python tests | companion (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_engine_logic.py` | Python tests | engine (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_engines.py` | Python tests | engine (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_events.py` | Python tests | companion (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_feature_gaps.py` | Python tests | companion (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_fees_durations.py` | Python tests | companion (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_flip_tracker.py` | Python tests | companion (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_forecast.py` | Python tests | companion (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_guides.py` | Python tests | companion (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_history_match.py` | Python tests | dbperf (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_hours.py` | Python tests | companion (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_house_match.py` | Python tests | dbperf (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_hub.py` | Python tests | companion (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_hub_history.py` | Python tests | dbperf (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_hub_validation.py` | Python tests | companion (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_import_atomicity.py` | Python tests | companion (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_import_identity.py` | Python tests | integration (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_ingame_sections.py` | Python tests | companion (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_ingame_trust_export.py` | Python tests | companion (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_intel_section.py` | Python tests | companion (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_item_link_stats.py` | Python tests | companion (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_level_guide.py` | Python tests | engine (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_live.py` | Python tests | companion (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_logging_setup.py` | Python tests | companion (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_market_data.py` | Python tests | dbperf (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_migrations.py` | Python tests | dbperf (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_network_guard.py` | Python tests | companion (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_ollama.py` | Python tests | companion (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_parity_features.py` | Python tests | companion (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_performance_paths.py` | Python tests | companion (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_pipeline_alerts.py` | Python tests | dbperf (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_pipeline_farming.py` | Python tests | companion (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_pipeline_inventory_health.py` | Python tests | companion (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_pipeline_sync_index.py` | Python tests | companion (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_planner_made_items.py` | Python tests | companion (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_posting.py` | Python tests | companion (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_recipes_pipeline.py` | Python tests | dbperf (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_remote_hardening.py` | Python tests | security (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_retention_integrity.py` | Python tests | dbperf (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_route_map.py` | Python tests | companion (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_routes_all.py` | Python tests | companion (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_secrets_privacy.py` | Python tests | companion (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_shuffles.py` | Python tests | engine (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_shutdown.py` | Python tests | companion (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_signals.py` | Python tests | companion (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_silent_excepts.py` | Python tests | companion (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_sources.py` | Python tests | dbperf (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_strategies_can_fire.py` | Python tests | dbperf (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_strategy_v2.py` | Python tests | companion (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_trust_properties.py` | Python tests | engine (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_trust_scenarios.py` | Python tests | companion (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_trust_ui.py` | Python tests | companion (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_unverified_houses.py` | Python tests | companion (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_upgrades.py` | Python tests | companion (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_version.py` | Python tests | companion (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_windows_launcher.py` | Python tests | inventory (tests) | inspected | luarun/pytest/ruff/mypy/api-docs runs; wiring scans | — | — |
| `core/tests` | `test_windows_update_signing.py` | Python tests | inventory (tests) | inspected | luarun/pytest/ruff/mypy/api-docs runs; wiring scans | — | — |
| `core/tests` | `test_wire_gaps.py` | Python tests | integration (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_worker_loops.py` | Python tests | companion (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_worker_supervision.py` | Python tests | companion (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_worth.py` | Python tests | companion (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `core/tests` | `test_writer_perf.py` | Python tests | companion (tests) | pending | executed in full suite (inventory) | APP-908 | full inspection by owner |
| `data-repo/.github/workflows` | `snapshot.yml` | Data-repo pipeline | security | pending | wiring scan (inventory) | — | full inspection by owner |
| `data-repo` | `.gitignore` | Data-repo pipeline | integration | pending | wiring scan (inventory) | — | full inspection by owner |
| `data-repo` | `README.md` | Data-repo pipeline | integration | pending | wiring scan (inventory) | — | full inspection by owner |
| `data-repo` | `fetch.py` | Data-repo pipeline | integration | pending | wiring scan (inventory) | — | full inspection by owner |
| `data-repo` | `lifecycle.py` | Data-repo pipeline | integration | pending | wiring scan (inventory) | — | full inspection by owner |
| `data-repo` | `recipes.py` | Data-repo pipeline | integration | pending | wiring scan (inventory) | — | full inspection by owner |
| `docs` | `ADDON_SETUP.md` | Docs | inventory | inspected (reference; contracts read, paths checked) | luarun/pytest/ruff/mypy/api-docs runs; wiring scans | — | — |
| `docs` | `API.md` | Docs | inventory | inspected (reference; contracts read, paths checked) | luarun/pytest/ruff/mypy/api-docs runs; wiring scans | — | — |
| `docs` | `ARCHITECTURE.md` | Docs | inventory | inspected (reference; contracts read, paths checked) | luarun/pytest/ruff/mypy/api-docs runs; wiring scans | — | — |
| `docs` | `CONTRIBUTING.md` | Docs | inventory | inspected (reference; contracts read, paths checked) | luarun/pytest/ruff/mypy/api-docs runs; wiring scans | — | — |
| `docs` | `DATABASE.md` | Docs | inventory | inspected (reference; contracts read, paths checked) | luarun/pytest/ruff/mypy/api-docs runs; wiring scans | — | — |
| `docs` | `DEPLOYMENT.md` | Docs | inventory | inspected (reference; contracts read, paths checked) | luarun/pytest/ruff/mypy/api-docs runs; wiring scans | — | — |
| `docs` | `INGAME_TABS.md` | Docs | inventory | inspected (reference; contracts read, paths checked) | luarun/pytest/ruff/mypy/api-docs runs; wiring scans | — | — |
| `docs` | `INSTALLATION.md` | Docs | inventory | inspected (reference; contracts read, paths checked) | luarun/pytest/ruff/mypy/api-docs runs; wiring scans | — | — |
| `docs` | `PRIVACY.md` | Docs | inventory | inspected (reference; contracts read, paths checked) | luarun/pytest/ruff/mypy/api-docs runs; wiring scans | — | — |
| `docs` | `RELEASE_CHECKLIST.md` | Docs | inventory | inspected (reference; contracts read, paths checked) | luarun/pytest/ruff/mypy/api-docs runs; wiring scans | — | — |
| `docs` | `RISKS.md` | Docs | inventory | inspected (reference; contracts read, paths checked) | luarun/pytest/ruff/mypy/api-docs runs; wiring scans | — | — |
| `docs` | `ROADMAP.md` | Docs | inventory | inspected (reference; contracts read, paths checked) | luarun/pytest/ruff/mypy/api-docs runs; wiring scans | — | — |
| `docs` | `USER_GUIDE.md` | Docs | inventory | inspected (reference; contracts read, paths checked) | luarun/pytest/ruff/mypy/api-docs runs; wiring scans | — | — |
| `docs` | `WINDOWS.md` | Docs | inventory | inspected (reference; contracts read, paths checked) | luarun/pytest/ruff/mypy/api-docs runs; wiring scans | — | — |
| `macos` | `GoldIntelApp.swift` | Mac packaging | security | pending | wiring scan (inventory) | — | full inspection by owner |
| `macos` | `app-launcher.sh` | Mac packaging | security | pending | wiring scan (inventory) | — | full inspection by owner |
| `macos` | `icon.png` | Mac packaging | security | pending | wiring scan (inventory) | — | full inspection by owner |
| `macos` | `install.command` | Mac packaging | security | pending | wiring scan (inventory) | — | full inspection by owner |
| `macos` | `uninstall.command` | Mac packaging | security | pending | wiring scan (inventory) | — | full inspection by owner |
| `/` | `render.yaml` | Hosted mode | security | pending | wiring scan (inventory) | — | full inspection by owner |
| `/` | `ruff.toml` | Repo config | inventory | inspected | luarun/pytest/ruff/mypy/api-docs runs; wiring scans | — | — |
| `/` | `start-mac.command` | Mac packaging | security | pending | wiring scan (inventory) | — | full inspection by owner |
| `tools/addon_test` | `compat51.lua` | Lua tests | inventory (test tooling) | inspected | luarun/pytest/ruff/mypy/api-docs runs; wiring scans | — | — |
| `tools/addon_test` | `mock_wow.lua` | Lua tests | inventory (test tooling) | inspected | luarun/pytest/ruff/mypy/api-docs runs; wiring scans | — | — |
| `tools/addon_test` | `run.lua` | Lua tests | inventory (test tooling) | inspected | luarun/pytest/ruff/mypy/api-docs runs; wiring scans | — | — |
| `tools/addon_test` | `tabharness.lua` | Lua tests | inventory (test tooling) | inspected | luarun/pytest/ruff/mypy/api-docs runs; wiring scans | — | — |
| `tools/addon_test/tabs` | `TabDemo.lua` | Lua tests | inventory (test tooling) | inspected | luarun/pytest/ruff/mypy/api-docs runs; wiring scans | — | — |
| `tools/addon_test` | `test_account_key.lua` | Lua tests | addoncore (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `tools/addon_test` | `test_ahpanel.lua` | Lua tests | addonui (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `tools/addon_test` | `test_bounds.lua` | Lua tests | addoncore (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `tools/addon_test` | `test_cart_sync.lua` | Lua tests | addoncore (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `tools/addon_test` | `test_confirm.lua` | Lua tests | addonui (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `tools/addon_test` | `test_core.lua` | Lua tests | addoncore (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `tools/addon_test` | `test_events_merge.lua` | Lua tests | addoncore (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `tools/addon_test` | `test_features.lua` | Lua tests | addoncore (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `tools/addon_test` | `test_fees_durations.lua` | Lua tests | addoncore (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `tools/addon_test` | `test_gear.lua` | Lua tests | addoncore (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `tools/addon_test` | `test_ingame_trust.lua` | Lua tests | addoncore (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `tools/addon_test` | `test_ingame_trust_legacy.lua` | Lua tests | addoncore (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `tools/addon_test` | `test_intel.lua` | Lua tests | addonui (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `tools/addon_test` | `test_itemstats.lua` | Lua tests | addoncore (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `tools/addon_test` | `test_loadtime.lua` | Lua tests | addonui (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `tools/addon_test` | `test_perf.lua` | Lua tests | addoncore (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `tools/addon_test` | `test_posting_v2.lua` | Lua tests | addoncore (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `tools/addon_test` | `test_press.lua` | Lua tests | addoncore (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `tools/addon_test` | `test_prune_skip.lua` | Lua tests | addoncore (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `tools/addon_test` | `test_route.lua` | Lua tests | addonui (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `tools/addon_test` | `test_selling.lua` | Lua tests | addoncore (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `tools/addon_test` | `test_shell.lua` | Lua tests | addonui (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `tools/addon_test` | `test_smallfix.lua` | Lua tests | addonui (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `tools/addon_test` | `test_sniper.lua` | Lua tests | addoncore (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `tools/addon_test` | `test_tab_auctions.lua` | Lua tests | addonui (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `tools/addon_test` | `test_tabcraft.lua` | Lua tests | addonui (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `tools/addon_test` | `test_tabdeals.lua` | Lua tests | addonui (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `tools/addon_test` | `test_tabs.lua` | Lua tests | addonui (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `tools/addon_test` | `test_tooltip.lua` | Lua tests | addoncore (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `tools/addon_test` | `test_unverified_house.lua` | Lua tests | addoncore (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `tools/addon_test` | `test_usual_price.lua` | Lua tests | addoncore (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `tools/addon_test` | `test_variant_tooltip.lua` | Lua tests | addoncore (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `tools/addon_test` | `test_zz_export.lua` | Lua tests | addoncore (tests) | pending | executed in full suite (inventory) | — | full inspection by owner |
| `tools` | `bench_api.py` | Dev tooling | dbperf | pending | wiring scan (inventory) | — | full inspection by owner |
| `tools` | `check_version.py` | Dev tooling | inventory (tooling) | inspected | luarun/pytest/ruff/mypy/api-docs runs; wiring scans | — | — |
| `tools` | `gen_api_docs.py` | Dev tooling | inventory (tooling) | inspected | luarun/pytest/ruff/mypy/api-docs runs; wiring scans | — | — |
| `tools` | `lock_build_deps.py` | Dev tooling | inventory (tooling) | inspected | luarun/pytest/ruff/mypy/api-docs runs; wiring scans | — | — |
| `tools` | `lua_lint.py` | Dev tooling | inventory (tooling) | inspected | luarun/pytest/ruff/mypy/api-docs runs; wiring scans | 0-files-without-args note (11 §7) | — |
| `tools` | `luarun.py` | Dev tooling | inventory (tooling) | inspected | luarun/pytest/ruff/mypy/api-docs runs; wiring scans | — | — |
| `tools` | `make_perf_db.py` | Dev tooling | dbperf | pending | wiring scan (inventory) | — | full inspection by owner |
| `tools` | `make_sample_db.py` | Dev tooling | dbperf | pending | wiring scan (inventory) | — | full inspection by owner |
| `tools` | `mypy_ratchet.py` | Dev tooling | inventory (tooling) | inspected | luarun/pytest/ruff/mypy/api-docs runs; wiring scans | — | — |
| `tools` | `stdcov.py` | Dev tooling | inventory (tooling) | inspected | luarun/pytest/ruff/mypy/api-docs runs; wiring scans | — | — |
| `tools` | `ui_smoke.js` | Dev tooling | inventory (tooling) | inspected | luarun/pytest/ruff/mypy/api-docs runs; wiring scans | — | — |
| `web` | `app.css` | Web dashboard | companion | pending | wiring scan (inventory) | — | full inspection by owner |
| `web` | `app.js` | Web dashboard | companion | pending | wiring scan (inventory) | APP-902/903 (wiring) | full inspection by owner |
| `web` | `index.html` | Web dashboard | companion | pending | wiring scan (inventory) | — | full inspection by owner |
| `windows` | `goldintel_win.py` | Windows packaging | security | pending | wiring scan (inventory) | — | full inspection by owner |
| `windows` | `icon.ico` | Windows packaging | security | pending | wiring scan (inventory) | — | full inspection by owner |
| `windows` | `installer.iss` | Windows packaging | security | pending | wiring scan (inventory) | — | full inspection by owner |
| `windows` | `release_decide.sh` | Windows packaging | security | pending | wiring scan (inventory) | — | full inspection by owner |
| `windows` | `requirements-build.in` | Windows packaging | security | pending | wiring scan (inventory) | — | full inspection by owner |
| `windows` | `requirements-build.txt` | Windows packaging | security | pending | wiring scan (inventory) | placeholder lock (KNOWN GI-101) | full inspection by owner |

## Totals by owner (seed)

| Owner | Files |
|---|---|
| addoncore | 40 |
| addonui | 26 |
| companion | 82 |
| dbperf | 28 |
| engine | 61 |
| integration | 44 |
| inventory | 38 |
| security | 24 |

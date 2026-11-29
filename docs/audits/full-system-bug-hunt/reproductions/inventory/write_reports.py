"""Write reports/01_REPOSITORY_INVENTORY.md, reports/11_TEST_COVERAGE.md and reports/AUDIT_PROGRESS.md from
the artefacts in work/inventory/ (files.tsv, filerows.json, routes_full.json, tables.json, cov_report.txt,
cov_funcs_all.txt, luacov.json, testmap.json, pydead.json, luadead.json). Narrative text is inline."""
import json
import re
from pathlib import Path

W = Path("/home/claude/bughunt/work/inventory")
REP = Path("/home/claude/bughunt/reports")
rows = json.loads((W / "filerows.json").read_text())
routes = json.loads((W / "routes_full.json").read_text())
tables = json.loads((W / "tables.json").read_text())
luacov = json.loads((W / "luacov.json").read_text())
testmap = json.loads((W / "testmap.json").read_text())
BINARY = {".gz", ".png", ".ico"}


def disp(pat: str) -> str:
    p = pat.removeprefix("^").removesuffix("$")
    p = re.sub(r"\(\?P<(\w+)>(?:[^()]|\([^()]*\))*\)", r"{\1}", p)
    p = re.sub(r"\(\\d\+\)|\\d\+", "{id}", p)
    return p.replace("\\", "")


def lines(x):
    return "binary" if Path(x["path"]).suffix in BINARY else str(x["lines"])


# ───────────────────────────── 01 inventory ─────────────────────────────
inv = []
A = inv.append
A("""# 01 — Repository inventory and project map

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
""")

A("## 4. Every source file\n\nLines from `wc -l`; role from the file's own docstring / header comment (Python, Lua, JS) or from reading it. "
  "Owner = the bug-hunt agent that owns the file (AUDIT_PROGRESS.md).\n")
groups = [("Root, CI and hosted mode", lambda p: "/" not in p or p.startswith(".github")),
          ("Addon (`addon/GoldIntel/`)", lambda p: p.startswith("addon/")),
          ("Companion core (`core/goldintel/`)", lambda p: p.startswith("core/goldintel/")),
          ("Core config (`core/`)", lambda p: p.startswith("core/") and p.count("/") == 1),
          ("Python tests (`core/tests/`)", lambda p: p.startswith("core/tests/")),
          ("Web dashboard (`web/`)", lambda p: p.startswith("web/")),
          ("Tools (`tools/`, incl. Lua tests)", lambda p: p.startswith("tools/")),
          ("Data-repo pipeline (`data-repo/`)", lambda p: p.startswith("data-repo/")),
          ("Windows packaging (`windows/`)", lambda p: p.startswith("windows/")),
          ("Mac packaging (`macos/`)", lambda p: p.startswith("macos/")),
          ("Docs (`docs/`)", lambda p: p.startswith("docs/"))]
seen = set()
for title, pred in groups:
    sel = [x for x in rows if pred(x["path"]) and x["path"] not in seen]
    if not sel:
        continue
    A(f"### {title} — {len(sel)} files\n")
    A("| File | Lines | Language | Component | Role | Owner |\n|---|---|---|---|---|---|")
    for x in sel:
        seen.add(x["path"])
        extra = ""
        if x["path"].startswith("core/tests/") and x["path"].endswith(".py"):
            t = testmap["py"].get(Path(x["path"]).name)
            if t:
                extra = f" ({t['tests']} test functions)"
        A(f"| `{x['path']}` | {lines(x)} | {x['lang']} | {x['component']} | {x['role'] or '—'}{extra} | {x['owner']} |")
    A("")
assert len(seen) == len(rows), (len(seen), len(rows))

A("""## 5. Modules, services and background workers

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
""")
js = Path("/home/claude/bughunt/src/web/app.js").read_text()
html = Path("/home/claude/bughunt/src/web/index.html").read_text()
nav = re.findall(r'href="#/(\w+)"', html)
for m in re.finditer(r'^route\("(\w+)",\s*"([^"]*)"', js, re.M):
    A(f"| `#/{m.group(1)}` | {m.group(2)} | {js[:m.start()].count(chr(10)) + 1} | {'yes' if m.group(1) in nav else 'no (opened from item links)'} |")
A("""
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
|---|---|---|---|---|---|""")
for i, (m, pat, h, ui, tf) in enumerate(routes, 1):
    uis = ", ".join(str(u) for u in sorted(set(ui))[:6]) + (" …" if len(set(ui)) > 6 else "") if ui else "**none**"
    A(f"| {i} | {m} | `{disp(pat)}` | {h if h != '<lambda>' else 'lambda'} | {uis} | {', '.join(t.replace('.py', '') for t in tf[:3])}{' …' if len(tf) > 3 else ''} |")
A("""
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
|---|---|---|---|---|""")
FLAG = {"farm_location": "never touched", "crafting_session": "never touched", "market_recommendation": "never touched",
        "loot_event": "never touched", "demand_daily": "v1, only DELETEd (maintenance.py:115)",
        "demand_repo_daily": "v1, only DELETEd (maintenance.py:116); hub.py:221 mentions it in a docstring only",
        "vendor": "write-only (app_repo.py:214)", "ingest_rejection": "write-only (repository.py:613), never pruned",
        "recipe_difficulty_obs": "write-only (importer.py:886)"}
for t in tables["tables"]:
    A(f"| `{t['table']}` | {t['line']} | {len(t['writers'])} | {len(t['readers'])} | {FLAG.get(t['table'], '')} |")
A("""
Indexes in schema.sql: """ + ", ".join(f"`{i[1]}` ({i[2]})" for i in tables["indexes"]) + """.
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
""")
(REP / "01_REPOSITORY_INVENTORY.md").write_text("\n".join(inv) + "\n", encoding="utf-8")

# ───────────────────────────── 11 coverage ─────────────────────────────
cov_lines = (W / "cov_report.txt").read_text().splitlines()
cov_rows = [l for l in cov_lines if re.match(r"\s*\d+\.\d%", l) and not l.strip().endswith("__init__.py")]
funcs_all = (W / "cov_funcs_all.txt").read_text().strip().splitlines()
C = []
B = C.append
B("""# 11 — Test coverage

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
|---|---|---|""")
for l in cov_rows:
    m = re.match(r"\s*([\d.]+%)\s+(\d+)/\s*(\d+)\s+(\S+)", l)
    if m:
        B(f"| {m.group(1)} | {m.group(2)} / {m.group(3)} | `core/goldintel/{m.group(4)}` |")
B("""
### Functions never executed by any test (all modules)

```
""" + "\n".join(funcs_all) + """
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
|---|---|---|---|""")
for k, v in sorted(luacov.items(), key=lambda kv: kv[1]["covered"] / max(1, kv[1]["exec"])):
    if not v["exec"]:
        continue
    named = [n for n in v["never"] if not n.endswith("<anon>")]
    anon = len(v["never"]) - len(named)
    B(f"| {100 * v['covered'] / v['exec']:.1f}% | {v['funcs_run']}/{v['funcs']} | `addon/GoldIntel/{k}` | {', '.join(named) or '—'}{f' (+{anon} anon)' if anon else ''} |")
B("""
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
""")
(REP / "11_TEST_COVERAGE.md").write_text("\n".join(C) + "\n", encoding="utf-8")

# ───────────────────────────── AUDIT_PROGRESS ─────────────────────────────
P = []
D = P.append
D("""# AUDIT_PROGRESS — per-file inspection register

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
|---|---|---|---|---|---|---|---|""")
INV_FIND = {".dockerignore": "APP-901", "Dockerfile": "APP-901", ".github/workflows/ci.yml": "APP-908 (gate), no docker build",
            "core/tests/test_writer_perf.py": "APP-908", "core/goldintel/alerts.py": "APP-902 (wiring)",
            "core/goldintel/services.py": "APP-902, APP-907 (wiring)", "core/goldintel/api/server.py": "APP-903/904/905/906 (wiring)",
            "web/app.js": "APP-902/903 (wiring)", "addon/GoldIntel/AHPanel.lua": "ADD-901, ADD-903 (wiring)",
            "addon/GoldIntel/Data.lua": "ADD-902, ADD-903 (wiring)", "addon/GoldIntel/Core.lua": "ADD-902 (wiring)",
            "addon/GoldIntel/Shell.lua": "ADD-903 (wiring)", "addon/GoldIntel/Farming.lua": "ADD-903 (wiring)",
            "addon/GoldIntel/Press.lua": "ADD-903 (wiring)", "core/goldintel/db/schema.sql": "DB-901 (wiring)",
            "core/goldintel/db/repository.py": "DB-901, APP-907 (wiring)", "core/goldintel/companion/datafile.py": "INT-901 (wiring)",
            "tools/lua_lint.py": "0-files-without-args note (11 §7)", "windows/requirements-build.txt": "placeholder lock (KNOWN GI-101)",
            "core/goldintel/maintenance.py": "DB-901 (wiring)", "core/goldintel/db/app_repo.py": "DB-901, APP-907 (wiring)",
            "core/goldintel/companion/importer.py": "DB-901 (wiring)"}
for x in rows:
    p = x["path"]
    d, f = (str(Path(p).parent) if "/" in p else "/"), Path(p).name
    own = x["owner"]
    mine = own.startswith("inventory")
    status = "inspected" if mine else "pending"
    if mine and p.startswith("docs/"):
        status = "inspected (reference; contracts read, paths checked)"
    tests = "luarun/pytest/ruff/mypy/api-docs runs; wiring scans" if mine else "wiring scan (inventory)"
    if p.startswith("core/tests/") or p.startswith("tools/addon_test/"):
        tests = "executed in full suite (inventory)" if not mine else tests
    if p.startswith("core/goldintel/") and p.endswith(".py"):
        tests += "; line coverage measured (11 §2)"
    if p.startswith("addon/GoldIntel/") and p.endswith(".lua"):
        tests += "; Lua function coverage measured (11 §3)"
    find = INV_FIND.get(p, "—")
    rem = "—" if mine else "full inspection by owner"
    D(f"| `{d}` | `{f}` | {x['component']} | {own} | {status} | {tests} | {find} | {rem} |")
D("""
## Totals by owner (seed)

| Owner | Files |
|---|---|""")
from collections import Counter
for k, v in sorted(Counter(r["owner"].split(" (")[0] for r in rows).items()):
    D(f"| {k} | {v} |")
(REP / "AUDIT_PROGRESS.md").write_text("\n".join(P) + "\n", encoding="utf-8")
print("written")

# Forever Gold Intelligence — Architecture

Status: **as built (revised 2026-11-28 against the code).** The version is the addon TOC's (the one version source, §6). Facts about the game and data sources were checked on 2026-11-24 and are listed with their sources in §2. Anything not verified is marked **UNVERIFIED** and tracked in `RISKS.md`.

---

## 1. Goals and principles

**Goal.** Find, rank and explain gold-making opportunities in World of Warcraft: Forever (client 1.60.1, TOC `16001`) for one player's own use. The target is the US PvP markets.

**Principles (enforced in code and tests):**
1. **No fabricated data.** Missing prices, recipes, drop rates and coordinates stay missing. Estimates are labelled as estimates, with their assumptions listed.
2. **Provenance on every number:** `source`, `observed_at`, `market_id` and `confidence`.
3. **Raw observations are kept for a limited time; daily aggregates are kept.** Raw listings are deleted after `GOLDINTEL_RAW_RETENTION_DAYS` (default 10) and Blizzard snapshots after `GOLDINTEL_BLIZZARD_RETENTION_DAYS` (default 4; they are paired for demand when imported), see `maintenance.py`. Daily aggregates (`price_daily`) are kept and are never replaced by one built from fewer snapshots, so a day can be rebuilt from raw rows only within the retention window.
4. **Stale data is never shown as current.** A stale price comes back as `value=None` with `last_value` filled in.
5. **Integer copper** for all money.
6. **Respect the client and the ToS.** The addon records and displays. It buys, posts and cancels only on your press, one action per press, never on a timer; the one thing it does for you is sell grey junk at a vendor, which you can turn off. No memory reading, no network from the addon: the app passes prices in through `GoldIntelData.lua`, which WoW loads at login and reload.

## 2. Verified environment facts

| Fact | Source |
|---|---|
| Forever launched 2026-11-04. It uses the modern (Mainline) client architecture; TOC interface is **16001**; `_Forever` is a TOC suffix alias for `_Camelot`. | warcraft.wiki.gg (WoW Forever; Patch 1.60.1 API notes) |
| Midnight "secrets" (addon disarmament) are active in Forever. | wiki.gg API notes (2026-09-15) |
| These APIs list the `forever 1.60.1` game type: `C_AuctionHouse.ReplicateItems`, `C_TradeSkillUI.GetAllRecipeIDs` / `GetRecipeSchematic` / `GetRecipeItemLink` / `IsRecipeInSkillLine`, `GetProfessions`. | wiki.gg API pages (checked 2026-11-24) |
| `ReplicateItems` has a 15-minute account-wide throttle on Mainline, and roughly 2,000 events per frame. **Forever value UNVERIFIED.** | wiki.gg |
| Mainline `GetProfessions` no longer returns First Aid (removed in 8.0.1), but Forever has First Aid. The addon falls back to `GetSkillLineInfo`. | wiki.gg GetProfessions |
| `GetRecipeSchematic` gives reagents through `reagentSlotSchematics[i].quantityRequired` and `reagents[1].itemID`. | wiki.gg GetRecipeSchematic |
| 12 professions: 9 primary and 3 secondary (Cooking, First Aid, Fishing). No Jewelcrafting or Inscription. | Icy Veins, games.gg, seemeta |
| AH cut is **5% at faction houses and 15% at neutral (Blackwater) houses**, checked in-client on 2026-11-13. **The deposit formula is unpublished.** | ConquestCapped; kami-labs; iggm |
| **Blizzard Game Data API serves Forever auctions (undocumented).** Namespace `dynamic-forever-{region}`. Rulesets: 1 PvP, 2 Normal, 3 RP, 15 RP-PvP. `/data/wow/ruleset/{id}/auctions/` (trailing slash required) lists 15 houses; `/auctions/{house}` and `/auctions/{house}/commodities` use the Retail entry shape. All rulesets return the same houses. About 43% of item IDs are missing from Forever static data. | blizzard.pinta.land/forever/auctions; Blizzard forum thread 60334; Everloot PR #867 |
| auctionhouse.fyi: player scans, public reads. Markets `forever.{normal,pvp,rp}.{alliance,horde}.us`; ItemKey = `itemId + 2^31·variant`. | auctionhouse.fyi/openapi.json |
| Everloot: crowd-sourced drops (rate = drops ÷ loot windows, with reported/verified/confirmed tiers), vendors and positions (x, y 0–100). CC BY-SA 4.0. 30 requests/hour without a key. | everloot.app/api/openapi.json |

## 3. System overview (as built)

```
WoW: Forever client
  addon/GoldIntel (Lua, TOC 16001): Diagnostics · Collectors · Scanner · Farming · UI
      └─ SavedVariables GoldIntel.lua (export schema 2; the importer reads 1 and 2), written on logout or /reload
      ◄─ GoldIntelData.lua (prices, flips, cart, plans for the addon; v = 2), written by the app, read at login/reload
                 │
core/goldintel (Python 3.11+, stdlib only)
  companion/   svparser (safe Lua-data parser) · importer (idempotent, one transaction per file) · autowatch
               · datafile (GoldIntelData.lua) · ingame/ (one section per in-game tab: docs/INGAME_TABS.md)
  sources/     http (retry, Retry-After) · blizzard (OAuth, ruleset houses) · hub (shared data repo: hourly
               snapshots from data-repo/fetch.py via GitHub Actions, sha256-checked) · community (ahfyi, Everloot)
  ingest/      parsers → validate → dedup → batches        db/  schema.sql (baseline 6 + numbered steps) · SQLiteRepository
               · seeds (built-in map names, professions, events) · health (WAL checkpoints, slow-query log,
               integrity check, the /api/db/health report) · plans (busy read shapes, plan checks) · refcache
               (reference data per process) · archive (your raw scans, before retention deletes them)
  market/      stats (outliers, floor value) · history (freshness, rollups, trends) · analysis (flags, demand est.)
               · pairing (snapshot pairing after an import's commit)
  fees         5%/15% cut (verified) · deposit unknown unless observed or configured
  config       FEES (the fee model) · every GOLDINTEL_* variable with its default (ENV) · worker switches
  crafting/    profit (multi-output, break-even) · valuation (current/historical/user/vendor) · ranking · leveling
  flipping/    strategies · flip evaluation · signals · capital allocation · alerts
  farming/     session GPH (observed vs estimated) · realised GPH (realized.py: coin + matched AH sales) · rankings · routes (route_value.py: theoretical, user times required)
  ledger/      transactions · cross-source dedup · alt-transfer detection · analytics
  advisor/     read-only tools · grounding check · Anthropic/OpenAI-compatible providers · rule-based fallback
  services/    the facade used by the API and the advisor: one class (Services) assembled from one part per
               domain (items, auctions, flips, crossah, crafting, signals, guides, farming, overview, ledger,
               settings; _common for shared helpers); the page-builder memo is in services/__init__.py
  api/server   stdlib HTTP JSON API (about 130 routes, docs/API.md) + static dashboard (localhost only; token required
               otherwise) · remote (read-only LAN view) · warmproc (page pre-builder process). Handlers validate,
               take the write lock and call Services; they run no table SQL themselves
  workers/     what serve() starts besides HTTP (start.py, in a fixed order): scheduled sync (sync.py), one-off
               start-up jobs (oneoff.py), the cache warmer (warmer.py); the domain workers (hub, deal watcher,
               data file, Everloot, backfill, maintenance, guides, QuestieDB, autowatch) stay with their modules
  update/      appupdate (checks, safe install, start guard, restart helpers; `goldintel.appupdate` is an alias)
               · runner (install now, the install thread, the update checker)
  writer       writer queue · post-commit jobs     supervisor · backup
  cli          import-sv · watch · import-obs · sync-blizzard/items/ahfyi/everloot/hub · rollup · rekey-variants ·
               serve · selftest · backup · archive-restore
                 │
web/ (plain JS, no build step): 32 views, including the AI Advisor and Settings
```

**Layering:** `api/advisor → services → {crafting, flipping, farming, ledger} → market → db`, with `workers/` and `update/` started by `api/server.serve()` and `config.py` read by all. Enforced in part by `core/tests/test_import_graph.py` (an ast-built import graph, lazy imports included):
- no import cycle at import time;
- the DB layer (`db/`) imports only infrastructure (`writer`, `backup`, `filemodes`, `models`, `markets`); two upward edges are still listed there (`market.deposits` for the legacy deposit conversion inside `migrate()`, `market.prefetch`, a leaf);
- the lazy-import cycles may not grow (6 components, 43 modules, the largest 25; before P4-07: 6 / 47 / 27): most remaining cycles are engines and sources that build a `Services` lazily (`alerts`, `sources/hub`, `house_match`, `companion/*`), and `api/server` ⇄ `cli` / `warmproc` / `workers/start`;
- `api/server.py` runs no table SQL (the handlers call Services methods; the write lock, `_user_write` retries and commits stay in the handler).

Engines and sources still run SQL through `repo.query`/`repo.conn` (about half of the modules); there is no repository boundary beyond `SQLiteRepository`. The engines are pure functions over dataclasses wherever practical.

**Deviations from the draft plan, and why:** FastAPI and React were planned, but this environment has no package network. So the API uses `http.server` and the dashboard is plain JS. Both are dependency-free and fully tested. The FastAPI/React upgrade path is unchanged, because routes and payloads are framework-neutral.

## 4. Key design decisions

### Market identity
The canonical ID is `forever.{region}.{ruleset}.{faction}`. Blizzard houses are stored as **provisional** markets (`forever.us.house-110`) until someone verifies the house → ruleset/faction mapping, and they are never merged silently. Addon scans go to the ruleset you configure (default `pvp`). Neutral houses are detected from the subzone name (Gadgetzan, Booty Bay, Everlook), and that detection is flagged as unverified. In the in-game data file, a house kind with no verified market (e.g. a data-repo-only database) gets one provisional Blizzard house of that faction (a character's home house, else the busiest), written as `markets[kind].uv = <house id>`; the addon labels it "unverified house" (tooltip, price status, tab headers). It is shown, never merged (`companion/datafile.py` `unverified_houses`).

### Prices
- **Market value** is the quantity-weighted mean of the cheapest 15% of units, after removing outliers. Outliers are found with a unit-weighted modified z-score on log price; a near-zero MAD triggers a 10× fallback rule. One listing can never set the market value.
- **Freshness windows:** Blizzard 2 h, addon/ahfyi 6 h, files and manual entries 24 h. An item missing from a *newer complete scan of the same source and scope* is reported as possibly sold out.
- **Confidence** = source reliability × sample factor × depth × age, and is shown with its components.
- **Demand** is estimated from consecutive Blizzard snapshots of the same house (`market/demand.py`, `market/expiry.py`, `market/calibration.py`): listings that vanished sooner than they could have expired count as bought or cancelled with weights calibrated against your own auction mail, days are combined by a Gamma-Poisson filter into a middle estimate, an 80% range and a trust label (details in `USER_GUIDE.md`). Without Blizzard data it compares your own full scans and is an upper bound.

### Recipes (risk R3, resolved)
Recipes come from the addon's `GetRecipeSchematic` capture for the user's own characters. They are stored as `source=addon:GetRecipeSchematic`, `verification=confirmed`. The Crafting page and the in-game Crafting tab also rank the shared data repo's recipe database (`recipe_catalog`): those rows are flagged `known=false` / `recipe_source=catalog` ("not known"), crafted materials are costed only through your own recipes, and the budget plan plans only recipes you know (`Services.crafting(catalog=True)`; `/api/crafting?catalog=0` turns it off). Skill-colour thresholds are never guessed: the planner excludes recipes without them and tells you why.

### Fees
The cut is verified. The deposit is **unknown by default**: it is left out of the cost and an assumption is added to every result. It is included only when a deposit has been observed (learned in game, or on your sale mail); there is no configured formula (removed: it was unreachable, GB-144). Recommendations count the *expected* unrefunded deposit (deposit × P(expire)); a deposit refunded with a sale is never a cost or income. The cut is rounded up (conservative), and that rounding is stated.

### Ledger
The addon records every money change with its UI context (vendor, AH, mail, loot, quest, trainer, repair, trade). Categories inferred from context carry lower confidence. Cross-source duplicates (same character and amount within 60 s) are linked; the higher-priority source wins and the original is kept. Mail between your own characters becomes `transfer` and is excluded from income.

### Advisor
`core/goldintel/advisor/`: `router.py` picks the tools a question needs (item, recipe, strategy, follow-up) and writes the rule-based answer; `tools.py` holds 29 read-only tools (plus the strategy knowledge base, `strategy_kb.py`, evidence labels on answers, and sanitising of retrieved text) over the services (schemas enforced: types, enums, `limit` 1–20, unknown arguments refused as data), each market row tagged with `observed_at`, `data_age`, `basis`, `confidence` and `stale`, and the selected character's level, gold and known recipes applied (`over_your_gold`, `above_your_level`, recipes it can't craft left out, missing attributes named); `grounding.py` checks every money amount, percentage and quantity in an answer against that turn's tool results (and the question), marks the rest `[unverified]` and removes suggestions that rely on them; `providers.py` talks to Ollama, Anthropic and OpenAI-compatible APIs, streaming where they support it (the streamed text is only a draft: the grounded answer replaces it, `streaming.py`). Each answer stores its recommendations (for follow-ups) and its metrics with the message (`metrics.py` aggregates them without question text). Preferences (`advisor.preferences`) are set only on the advisor page. Without a configured provider, the rule-based mode answers from the same tools. Quality is measured by a scenario library (`advisor/eval/`, `docs/ADVISOR_EVAL.md`).

## 4b. Performance
Measured with `tools/make_perf_db.py` (2,500 items, two faction houses hourly with ~8k listings for 7 days, Neutral scans every 4 h: 2.8M observations, 680 MB) and `tools/bench_api.py` (every page's request, cold).

- **Demand is pre-computed at import** (`market/demand.py`): each Blizzard snapshot is compared once with the previous one of the same house and scope, and per-item demand evidence (bought / gone early / maybe expired) goes into `demand2_daily`. Pages sum a few rows instead of re-reading a week of snapshots per item. Older snapshots are paired once in the background after updating (about 10 s per 500 snapshots); until then the exact slow path is used.
- **Tab switches never wait for a rebuild.** When new data makes a cached page out of date, the server still answers with the kept copy (as long as it's at least as new as what the dashboard is showing, sent in the `X-GI-Seen` header) and rebuilds it on a background thread; "New prices — refresh" moves that line forward so you always get the new numbers when you ask. The browser keeps its own copies the same way, and saving the cart or other settings that change no page leaves both caches alone.
- **Item analyses are shared** between pages (`analyse_item`, C2), so Overview, Flipping, Neutral/Faction, the briefing and crafting reuse each other's work, and changing a filter or capital doesn't recompute anything. What an analysis reads (the price history summary per day, the newest snapshot's statistics, when the item was last seen) is cached until the data changes (data token; the house's batch list, which also sees auctionhouse.fyi top-ups, late imports and pruned raw rows); whether it is current, how old, sold out since and its confidence are worked out from that and the house's batches (bisect, no query), so the answer is what a fresh analysis at that moment gives (`tests/test_db_perf.py` compares both). As before, calls within one minute share the minute's first answer, and demand estimates are kept a minute; a new minute no longer re-reads the database. Eviction is least-recently-used (it used to empty the whole cache at 20,000 entries).
- **Reference data is read once per change** (`db/refcache.py`, C1): market rows, item rows, recipes, professions and vendor prices are shared by every connection of the process; `PRAGMA data_version` plus the connection's own `total_changes`, checked before each use, empty the cache after any commit by anyone (another process too), and an open write bypasses it.
- **Volatility in plain floats** (`market/stats.pstdev`, D4): `statistics.pstdev` computes exactly with fractions. On the 7,516 30-day series of the 14-day perf database: 659 ms → 25 ms, largest difference 2.2e-16 relative (the audit measured 551 → 34 ms for one Overview's 6,221 calls).
- **Pages are pre-built**: the server remembers the dashboard's 30 most recent heavy requests and recomputes them in the background whenever data changes; simultaneous requests for the same page compute it once.
- **The dashboard keeps pages it has shown** until you click "New prices — refresh", save something or 3 minutes pass, so going back is instant. Pages never change by themselves.
- SQLite: WAL with `synchronous=NORMAL`, 64 MB page cache, 256 MB memory-mapped reads.

| | before | after |
|---|---|---|
| All pages, cold, total | 8.0 s | 0.6 s |
| Neutral ⇄ Faction | 1.9 s | 0.33 s cold, 25 ms after a filter or capital change |
| Overview / briefing / Flipping | 1.4 / 1.5 / 0.9 s | 0.16 s / 56 ms / 9 ms |
| Page switch in the dashboard (pre-built) | | 35–140 ms |
| Import one 7.5k-listing snapshot + rollup | | 0.4 s + 0.5 s |

### Writers, post-commit jobs and the warm process (audit Prompt 15)
- **One writer at a time, your saves first** (`goldintel/writer.py`). Every in-process writer takes a *turn*: your saves
  (`userwrite.user_write`, and every POST handler through `App.write_lock`) as USER, the addon import as JOB, rollups,
  calibration, pruning and Compact as BACKGROUND. Waiting turns are served by priority, then in order. Long jobs write in
  slices (rollups commit every 0.25 s) and hand their turn to a waiting save after each slice, so a save waits for one slice,
  not the whole job. Writers in other processes are outside the queue: user saves still retry with backoff for 3 minutes
  and then answer 503 "NOT saved" (the dashboard keeps the edit).
- **Calibration reads everything first**, then writes each step in one `executemany` transaction: no write transaction is
  open while its probes run (it used to hold the lock across them: 70 s on the audit database).
- **Post-commit jobs.** After an import commits, rollups, calibration, house matching and alerts run on one `postcommit`
  thread (coalesced: several saves in a row roll up once; the page caches are invalidated when a job finishes). Without
  the thread (tests, the CLI) they run inline as before. Demand, supply-flow and hour-of-day pairing stay inside the import
  transaction: they are per snapshot, idempotent and part of what the import stores.
- **Compact pauses background work**: worker cycles and background turns wait until it is done (workers show "paused");
  your saves queue and are retried.
- **Idle status only on change**: the SavedVariables watcher ("waiting", every 3 s) and the data-file worker ("no addon",
  every 2 min) write their status only when it changes (its `checked_at` at most every 10 minutes).
- **Pages are pre-built in a separate, low-priority process** (`api/warmproc.py`, nice 10) when the app runs from Python
  (Mac); in the Windows build the warmer builds in-process. Why: Python threads share one interpreter lock, so a page build
  on a server thread slowed every request after each database call. Measured on the audit database (2 CPUs), `/api/version`
  p99 while the warmer built 4 pages: 152 ms in-process, 4–6 ms with the child process. The child answers with the exact JSON
  the API returns (tested), gets the settings epoch with every request (its memo never serves results from before a save),
  and exits after 10 idle minutes. Pokes are debounced (3 s after the last one, 30 s at most); in-process builds wait for a
  quiet dashboard and pause their queries while a request runs.
- **Bounded memory**: request connections are closed after each request (16 MB page cache each); the response cache and the
  services memo are bounded by estimated bytes (96 MB / 64 MB).
- **Switches**: every background worker can be turned off with its `GOLDINTEL_*` variable set to 0 (list in
  `workers/__init__.py` `WORKER_SWITCHES`); `GOLDINTEL_WARM_PROCESS=0` keeps the warmer in-process.

## 5. Security
- The server binds to localhost. Any other bind requires `GOLDINTEL_API_TOKEN`, checked with a constant-time comparison. Requests are checked for the Host header and, for writes, the Origin/`Sec-Fetch-Site` (CSRF tests in `test_csrf.py`).
- Request bodies are capped, JSON is validated, SQL is always parameterised, and static files are served from `web/` only (path-traversal tests included).
- SavedVariables are parsed by a whitelist data parser that never executes code, with size, depth and node limits and fuzz tests.
- Secrets: API keys are entered in Settings and kept in the macOS login Keychain (saved through `security -i` on stdin, so the value is never on a command line) or in the private `settings.env` (written atomically, permissions 600). They are never stored in the database or returned by the API.
- Logs mask key values, Discord webhook tokens, `Bearer`/`token=` credentials, the home folder and WoW account folder names (`logsetup.py`). New databases, log files and the in-game data file are created owner-only (600).
- The remote (LAN) view is off by default, read-only, binds the private LAN address only, pairs with an 8-digit PIN that expires after 10 minutes, and limits pairing attempts per device. It is plain HTTP: use it only on a home network you trust (`api/remote.py`).
- The dashboard inserts data with `textContent` only, and the CSP is `default-src 'self'`.
- Windows updates are checked against the published sha256 and, once a signing certificate is configured, against its Authenticode signature (fails closed; `docs/WINDOWS.md`). Mac updates can require signed tags (`GOLDINTEL_UPDATE_REQUIRE_SIGNED=1`).
- What leaves the computer: `PRIVACY.md`.

## 6. Operations
- **Database upkeep** (`maintenance.py` every 5 minutes, `db/health.py`): the slow-query counts go to `db_slow_query`, the WAL is checkpointed (and after each import's post-commit jobs; `journal_size_limit` 64 MiB on every connection), and weekly, while the dashboard is unused for 10 minutes, `PRAGMA integrity_check` runs (stopped after 10 minutes or when you use the dashboard). Before retention deletes the raw rows of your own scans, they are appended to `<db>-archive/raw-YYYY-MM.csv.gz` (`db/archive.py`; `cli archive-restore` puts them back). Settings → Database reads it all from `GET /api/db/health` (docs/API.md).
- **Logging** (`logsetup.py`): every line is timestamped. The Mac service writes `~/Library/Logs/GoldIntel/server.log` itself (`GOLDINTEL_LOG_FILE`), rotated at 2 MB with 5 old files kept (`GOLDINTEL_LOG_MAX_MB`, `GOLDINTEL_LOG_KEEP`); output from before logging starts goes to `console.log`. Windows: `%LOCALAPPDATA%\GoldIntel\logs\server.log`, 2 MB × 3.
- **One version**: the addon TOC's `## Version:` line. Core.lua's `ns.VERSION` and `core/pyproject.toml` are checked against it (`tools/check_version.py`, `--write` syncs them); the server header, `/api/version` (`app_version`, `addon_version`), the HTTP User-Agent and the Mac app bundle read it at run or install time. Windows releases start from it (`windows/release_decide.sh`); a Windows-only fix without an addon change is the next patch number.
- **CI** (`.github/workflows/ci.yml`): pytest on 3.11 and 3.12, the addon's Lua tests with liblua 5.4 required, `ruff check .` (rule set F), the mypy ratchet (`tools/mypy_ratchet.py`: only errors missing from `core/mypy-baseline.txt` fail), the version check and the API reference check (`tools/gen_api_docs.py --check`).

# Forever Gold Intelligence — Architecture

Status: **v0.2 (2026-11-24), as built.** Facts about the game and data sources were checked on 2026-11-24 and are listed with their sources in §2. Anything not verified is marked **UNVERIFIED** and tracked in `RISKS.md`.

---

## 1. Goals and principles

**Goal.** Find, rank and explain gold-making opportunities in World of Warcraft: Forever (client 1.60.1, TOC `16001`) for one player's own use. The target is the US PvP markets.

**Principles (enforced in code and tests):**
1. **No fabricated data.** Missing prices, recipes, drop rates and coordinates stay missing. Estimates are labelled as estimates, with their assumptions listed.
2. **Provenance on every number:** `source`, `observed_at`, `market_id` and `confidence`.
3. **Raw observations are append-only.** Daily aggregates can be rebuilt from them.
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
      └─ SavedVariables GoldIntel.lua (export schema v1), written on logout or /reload
                 │
core/goldintel (Python 3.11+, stdlib only)
  companion/   svparser (safe Lua-data parser) · importer (idempotent) · watch
               · datafile (GoldIntelData.lua) · ingame/ (one section per in-game tab: docs/INGAME_TABS.md)
  sources/     http (retry, Retry-After) · blizzard (OAuth, ruleset houses) · hub (shared data repo: hourly
               snapshots from data-repo/fetch.py via GitHub Actions, sha256-checked) · community (ahfyi, Everloot)
  ingest/      parsers → validate → dedup → batches        db/  schema.sql v2 · SQLiteRepository
  market/      stats (outliers, floor value) · history (freshness, rollups, trends) · analysis (flags, demand est.)
  fees         5%/15% cut (verified) · deposit unknown unless observed or configured
  crafting/    profit (multi-output, break-even) · valuation (current/historical/user/vendor) · ranking · leveling
  flipping/    strategies · flip evaluation · signals · capital allocation · alerts
  farming/     session GPH (observed vs estimated) · realised GPH (realized.py: coin + matched AH sales) · rankings · routes (route_value.py: theoretical, user times required)
  ledger/      transactions · cross-source dedup · alt-transfer detection · analytics
  advisor/     read-only tools · grounding check · Anthropic/OpenAI-compatible providers · rule-based fallback
  services     facade used by the API and the advisor
  api/server   stdlib HTTP JSON API + static dashboard (localhost only; token required otherwise)
  cli          import-sv · watch · import-obs · sync-* · rollup · serve
                 │
web/ (plain JS, no build step): 12 sections + AI Advisor
```

**Dependency rule:** `api/advisor → services → {crafting, flipping, farming, ledger} → market → db`. The engines are pure functions over dataclasses wherever practical.

**Deviations from the draft plan, and why:** FastAPI and React were planned, but this environment has no package network. So the API uses `http.server` and the dashboard is plain JS. Both are dependency-free and fully tested. The FastAPI/React upgrade path is unchanged, because routes and payloads are framework-neutral.

## 4. Key design decisions

### Market identity
The canonical ID is `forever.{region}.{ruleset}.{faction}`. Blizzard houses are stored as **provisional** markets (`forever.us.house-110`) until someone verifies the house → ruleset/faction mapping, and they are never merged silently. Addon scans go to the ruleset you configure (default `pvp`). Neutral houses are detected from the subzone name (Gadgetzan, Booty Bay, Everlook), and that detection is flagged as unverified.

### Prices
- **Market value** is the quantity-weighted mean of the cheapest 15% of units, after removing outliers. Outliers are found with a unit-weighted modified z-score on log price; a near-zero MAD triggers a 10× fallback rule. One listing can never set the market value.
- **Freshness windows:** Blizzard 2 h, addon/ahfyi 6 h, files and manual entries 24 h. An item missing from a *newer complete scan of the same source and scope* is reported as possibly sold out.
- **Confidence** = source reliability × sample factor × depth × age, and is shown with its components.
- **Demand** is estimated: units disappearing with ≥12 h left between Blizzard snapshots, which counts sales *or* cancellations. It is an upper bound.

### Recipes (risk R3, resolved)
Recipes come from the addon's `GetRecipeSchematic` capture for the user's own characters. They are stored as `source=addon:GetRecipeSchematic`, `verification=confirmed`. Skill-colour thresholds are never guessed: the planner excludes recipes without them and tells you why.

### Fees
The cut is verified. The deposit is **unknown by default**: it is left out of the cost and an assumption is added to every result. It is included only if an observed deposit or a user-configured formula is supplied. The cut is rounded up (conservative), and that rounding is stated.

### Ledger
The addon records every money change with its UI context (vendor, AH, mail, loot, quest, trainer, repair, trade). Categories inferred from context carry lower confidence. Cross-source duplicates (same character and amount within 60 s) are linked; the higher-priority source wins and the original is kept. Mail between your own characters becomes `transfer` and is excluded from income.

### Advisor
The model sees data only through read-only tools. A grounding check extracts every gold/silver/copper amount from the answer and compares it against all numbers in that turn's tool results. Anything that doesn't match is marked `[unverified]`. Without a configured provider, a rule-based mode answers from the same tools.

## 4b. Performance
Measured with `tools/make_perf_db.py` (2,500 items, two faction houses hourly with ~8k listings for 7 days, Neutral scans every 4 h: 2.8M observations, 680 MB) and `tools/bench_api.py` (every page's request, cold).

- **Demand is pre-computed at import** (`market/demand.py`): each Blizzard snapshot is compared once with the previous one of the same house and scope, and per-item removed units and covered time go into `demand_daily`. Pages sum a few rows instead of re-reading a week of snapshots per item. Older snapshots are paired once in the background after updating (about 10 s per 500 snapshots); until then the exact slow path is used.
- **Tab switches never wait for a rebuild.** When new data makes a cached page out of date, the server still answers with the kept copy (as long as it's at least as new as what the dashboard is showing, sent in the `X-GI-Seen` header) and rebuilds it on a background thread; "New prices — refresh" moves that line forward so you always get the new numbers when you ask. The browser keeps its own copies the same way, and saving the cart or other settings that change no page leaves both caches alone.
- **Item analyses are shared** between pages (`analyse_item` cache, keyed by data version and minute), so Overview, Flipping, Neutral/Faction, the briefing and crafting reuse each other's work, and changing a filter or capital doesn't recompute anything.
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
  `api/server.py` `WORKER_SWITCHES`); `GOLDINTEL_WARM_PROCESS=0` keeps the warmer in-process.

## 5. Security
- The server binds to localhost. Any other bind requires `GOLDINTEL_API_TOKEN`, checked with a constant-time comparison.
- Request bodies are capped, JSON is validated, SQL is always parameterised, and static files are served from `web/` only (path-traversal tests included).
- SavedVariables are parsed by a whitelist data parser that never executes code, with size, depth and node limits and fuzz tests.
- Secrets come from environment variables only. URLs are redacted in logs, and the Blizzard token is sent in a header, never in a URL.
- The dashboard inserts data with `textContent` only, and the CSP is `default-src 'self'`.

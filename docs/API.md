# HTTP API

Base URL `http://127.0.0.1:8765`. JSON in and out, money in **integer copper**. Inputs labelled "money" also accept `"12g 5s 3c"`.
If the server is bound to a non-local address, every request needs `Authorization: Bearer $GOLDINTEL_API_TOKEN`.
Locally, every API request needs the install's secret (`Authorization: Bearer <contents of local-auth.key>`, beside
the database) or the session cookie a one-time sign-in link sets (`/auth/login?t=…`, made by the apps and by
`python -m goldintel.cli open-dashboard`); see `docs/SECURITY.md`. `/healthz` and the dashboard's static files stay open.
Writes from a browser must come from the dashboard itself (Origin / `Sec-Fetch-Site` checks; `api/httpguard.py`).
Errors look like `{"error": "..."}` with status 400 (bad input), 401 (no or wrong token), 403 (cross-site write, or
read-only remote view), 404, 409 (no market data yet, or a state conflict), 413 (body too large), 500 (generic outside
localhost) or 503 (the database stayed busy: the change was **not** saved).

The table below describes the main endpoints by hand; **All routes** at the end is generated from the server's route
table by `tools/gen_api_docs.py` (CI checks it is current), so it is the complete list.

`market` defaults to the `default_market` setting, otherwise to the market with the most observations.

| Method | Path | Query / body | Returns |
|---|---|---|---|
| GET | `/api/status` | — | counts, markets, latest batch per source, addon diagnostics, data-quality issues, attribution, `sample_data` flag |
| GET | `/api/markets` | — | market rows (`provisional` flag) |
| GET | `/api/overview` | `market` | total gold, daily/weekly/monthly net, best farm/craft/flip, alerts fired, 7-day movers, profession performance |
| GET | `/api/items` | `market, q, limit` (max 500), `offset` (pages through the house, most listed first) | items with current value, 30d avg, 7d trend, supply, demand estimate, confidence, flags, `observed_at` |
| GET | `/api/items/{item_key}` | `market, days` | full analysis, daily history, current listings, snapshots, held units, signal |
| GET | `/api/flips` | `market, strategy` (`conservative`, `balanced`, `aggressive`, `commodity`, `rare`, `long_term`) | opportunities (with explanation and assumptions), signals, fees used |
| POST | `/api/capital-plan` | `{bankroll, reserve, max_total?, max_per_item?, max_per_item_pct?, min_profit?, min_roi?, risk_tolerance, strategy, include_demoted?}` | allocations and summary (rows from rules the Scorecard demoted only with `include_demoted: true`; `summary.demoted_skipped` counts them) |
| GET | `/api/crafting` | `market, method=current\|historical\|user, character?, capital?` | ranked lists (`best_immediate`, `best_bulk`, `best_low_capital`, `best_high_capital`, `unprofitable`, `incomplete`, `undervalued_materials`, `all`), each row with line items and `explain` |
| GET | `/api/leveling` | `market, character, profession, target` | plan steps, expected cost, shopping list, excluded recipes with reasons; `recipe_source` when the bundled recipe snapshot is in use; `downloading: true` while it's fetched |
| POST | `/api/recipes/{id}/bands` | `{orange, yellow, green, grey}` | sets verified skill thresholds |
| GET | `/api/farming` | `market` | rankings (observed sessions only) and per-session GPH (observed vs estimated) |
| GET | `/api/world` | — | maps and node/NPC ids that have verified positions |
| GET | `/api/farming/route` | `map_id, ref_ids, kind, w?, h?, speed?` | points and route (distance/time only if map size and speed are given) |
| GET | `/api/ledger` | `days, character?` | day/week/month/range/lifetime summaries, balances, balance history, recent transactions |
| POST | `/api/ledger/manual` | `{amount (money, may be negative), category, character_id?, occurred_at?}`: the sign follows the category (income +, costs −; only `adjustment` keeps the sign typed) | `{result: inserted \| duplicate \| linked, amount}` |
| POST | `/api/ledger/manual/{tx_id}/delete` | none | removes a manual entry (404 for imported rows); rows linked to it as duplicates count again |
| GET/POST | `/api/portfolio` | POST `{market_id, item_key, quantity, unit_cost (money)}` | positions with live value (stale gives `null`, not 0) |
| POST | `/api/portfolio/{id}/close` | `{quantity? (default all), status: sold\|written_off, unit_sale (money), sold_via: ah\|net}` | closes (part of) a position; `ah` takes the house's AH cut off the price; returns `realized` (copper) |
| POST | `/api/portfolio/{id}/delete` | — | removes a position entered by mistake |
| GET/POST | `/api/watchlist` | POST `{market_id, item_key}` | watchlist with live prices |
| POST | `/api/watchlist/delete` | `{market_id, item_key}` | stops watching (404 if it wasn't watched) |
| GET/POST | `/api/alerts` | POST `{market_id, item_key, direction: below\|above, threshold (money)}` | alerts |
| POST | `/api/alerts/{id}/delete` | — | ok |
| GET/POST | `/api/settings` | `ruleset`, `default_market`, `user_costs {itemId: money}`, `capital`, `reserve` | settings |
| POST | `/api/import/savedvariables` | raw `GoldIntel.lua` bytes | import report |
| POST | `/api/import/observations` | raw file; query `format=csv\|json\|blizzard_api\|ahfyi, market, observed_at?, complete?` (CSV/JSON: a partial batch of the listed items unless `complete=1`) | batch result and rejections |
| POST | `/api/advisor/chat` | `{message, conversation_id?, character_id?, market_id?, profile?, stream?}` (profiles: `low_risk`, `balanced`, `high_risk`, `max_profit`, `minimal_time`, `no_capital`; no profile: from your saved risk preference) | `{answer, mode: llm\|llm_context\|rule_based\|rule_based_fallback, tool_calls, grounding:{unverified, removed_suggestions}, recommendations, metrics}`; with `stream: true`: `{job_id, conversation_id}` at once |
| GET | `/api/advisor/stream` | `job` | `{stage, tools, draft (figures marked until checked), done, result (the grounded answer), error}` |
| GET/POST | `/api/advisor/preferences` | POST `{risk: low\|medium\|high\|null, capital_limit (money)\|null, solo, focus: any\|flips\|cross_ah\|crafting\|farming\|vendor}` | `{preferences}`; set only here, never inferred from the chat |
| GET | `/api/advisor/metrics` | `last` (answers, default 200) | latency p50/p95, tool calls per answer, tool failures, tokens (when reported), grounding removals, modes; no question text |
| POST | `/api/backfill/ahfyi` | — | start an auctionhouse.fyi history backfill now (status in `/api/status` → `ahfyi_backfill`) |
| GET | `/api/version` | — | data fingerprint; the dashboard polls it for live updates |
| GET | `/api/advisor/history` | `conversation_id` | stored messages |
| GET | `/api/meta` | — | strategies and advisor profiles |
| GET/POST | `/api/remote` | POST `{enabled, new_pin?}` | remote view status: `running`, `url`, `paired_devices`, `pin` (only right after it was made), `pin_expires_at`, `pin_active`, `warning`, `bind_note` |
| GET | `/api/privacy` | — | `cloud_llm_allowed`, `cloud_llm_forced_off`, `disclosure` (what a cloud AI provider receives), `stored_player_names` |
| POST | `/api/privacy/purge-names` | `{purge_backups?, confirm?}` | replaces player names older versions stored in auction mail by keyed hashes; with `purge_backups` and `confirm: true` also deletes the backups made before now; returns `purged` |

## Database health (`/api/db/health`)

For Settings → Database (D6; `core/goldintel/db/health.py`). Not cached: every GET reads the database's header and
runs the plan check (a few milliseconds). `?full=1` adds `tables` and `indexes` (from `dbstat`, which reads every
page: seconds on a big database) and `plans.all`.

```jsonc
{
  "at": 1796740100000,                    // when the report was made (ms)
  "sqlite": "3.53.1",                     // SQLite library version
  "size_mb": 382.6, "free_mb": 0.0, "free_pct": 0.0,   // file size and empty pages (Compact returns them)
  "page_size": 4096,
  "auto_vacuum": "incremental",           // none | full | incremental
  "journal_mode": "wal",
  "wal_mb": 0.0, "wal_limit_mb": 64,      // the -wal file now; what SQLite cuts it back to after a checkpoint
  "analyzed_at": 1796700000000,           // last ANALYZE (ms) or null
  "integrity": {"at": 1796600000000, "ok": true, "problems": [], "seconds": 41.2},   // last finished check, or null
  "integrity_attempt": {"at": …, "ok": null, "stopped": "the dashboard was used", "seconds": 3.1},  // or null
  "integrity_running": false,             // a check started from POST is running
  "upkeep": {"at": …, "slow_flushed": 2, "checkpoint": {"mode": "PASSIVE", "busy": false, "frames": 0,
             "copied": 0, "before_mb": 0.0, "after_mb": 0.0, "seconds": 0.0}},     // maintenance's last upkeep, or null
  "slow_ms": 200,                         // GOLDINTEL_SLOW_QUERY_MS
  "slow": [                               // the 15 statement shapes with the most total time (stored + since the last flush)
    {"sql": "SELECT … WHERE market_id=? AND item_key IN (?...)", "count": 12, "total_ms": 4810.3, "max_ms": 901.0,
     "avg_ms": 400.9, "last_at": 1796740000000, "where": {"GET /api/overview": 9, "maintenance": 3}}
  ],
  "plans": {"checked": 36,                // busy read shapes checked (db/plans.py HOT_QUERIES)
            "findings": [{"name": "…", "source": "market/selling.py", "plan": ["SCAN auction_mail"],
                          "full_scans": ["auction_mail"]}],               // empty when every one uses an index
            "all": [ … ]},                // ?full=1: every checked shape with its plan
  "strict_tables": ["db_slow_query"],     // tables SQLite type-checks (STRICT)
  "archive": {"path": "/…/goldintel-archive", "files": 3, "bytes": 1840022, "batches": 120, "rows": 160000,
              "last_archived_day": "2026-11-28", "sources": ["addon"]},     // raw listings of your own scans
  "advice": [{"id": "checkpoint" | "compact" | "analyze" | "integrity" | "plans", "text": "…"}],
  "tables": [{"name": "auction_observation", "mb": 210.4}],               // ?full=1, biggest first
  "indexes": [{"name": "ix_obs_item_time", "table": "auction_observation", "mb": 61.2}]   // ?full=1
}
```

Advice ids: `checkpoint` (WAL over 128 MB: POST `checkpoint`), `compact` (20 %+ and 50 MB+ empty: Settings → Compact,
`POST /api/db-compact`), `analyze` (statistics missing or over 8 days old: POST `analyze`), `integrity` (no check in
8 days, or the last one found problems: POST `integrity`, or restore a backup), `plans` (a busy query reads a whole
big table: POST `analyze`, then GET again).

`POST /api/db/health` with `{"do": "checkpoint"}` (TRUNCATE: waits up to 2 s for readers), `{"do": "analyze"}`
(sampled ANALYZE, seconds; sets `analyzed_at`) or `{"do": "integrity"}` (starts the full check in the background,
interrupted after 10 minutes; `result.started` is false when one is already running; its result appears as
`integrity`). Answers `{"do", "result", "health": <the report above>}`; 400 for any other `do`.

## All routes

<!-- routes:begin (generated by tools/gen_api_docs.py; do not edit) -->

181 routes (method, path, handler in `core/goldintel/api/server.py`, summary).

| Method | Path | Handler | Summary |
|---|---|---|---|
| GET | `/api/status` | status |  |
| GET | `/api/version` | version | Cheap fingerprints the dashboard polls. |
| GET | `/api/markets` | lambda | `s.markets()` |
| GET | `/api/overview` | lambda | `self.overview_budgeted(s, self.market(s, q))` |
| GET | `/api/items` | lambda | `s.search_items(self.market(s, q, True), q.get("q", ""), self._limit(q), max(0, _int(q, "offset", 0) or 0))` |
| GET | `/api/items/{key}` | item_detail | The item page. |
| GET | `/api/items/{key}/signals` | item_signals | The item's signals; with demand.fusion_shadow on, `demand` carries the shadow `fused` (a copy). |
| GET | `/api/items/{key}/hours` | item_hours |  |
| GET | `/api/items/{key}/hourly` | item_hourly | Hourly market values of one item for the candle chart (market/hours.item_hourly): read-only. |
| GET | `/api/item-tip/{key}` | item_tip | The dashboard's hover card for one item (services/itemtip.py): light, kept for a minute or two. |
| GET | `/api/hours` | house_hours |  |
| GET | `/api/signals/shortage` | lambda | `s.signals_shortage(self.market(s, q, True))` |
| GET | `/api/signals/flow` | signals_flow |  |
| GET | `/api/signals/dips` | lambda | `s.signals_dips(self.market(s, q, True), q.get("declining") == "1")` |
| GET | `/api/signals/demand-jumps` | lambda | `s.signals_demand_jumps(self.market(s, q, True))` |
| GET | `/api/signals/gaps` | lambda | `s.signals_gaps(self.market(s, q, True), max(0, _int(q, "min_profit", 0) or 0))` |
| GET | `/api/flips` | flips |  |
| GET | `/api/opportunities` | opportunities | The Opportunities board (services/opportunities.py). |
| GET | `/api/opportunities/best` | opportunities_best | The best actions now (services/opportunities.best_actions): the top eligible rows by the risk-adjusted score, each with its score breakdown, stop conditions and |
| GET | `/api/pipeline/health` | pipeline_health | Shared data pipeline health (sources/pipeline_health.py): last successful fetch, snapshot coverage, missing houses or scopes, manifest and import state, history |
| GET | `/api/data/health` | data_health | Per-house data health (services/data_health.py; docs/DATA_HEALTH.md): scan age and cadence over 7 days, gaps, source disagreements, price jumps, import failures |
| GET | `/api/undercut/validation` | undercut_validation | The undercut model checked against your realised postings (market/undercut_validation.py; docs/UNDERCUT_VALIDATION.md). |
| GET | `/api/farming/realised` | farming_realised | The audit of one farming session's realised income (farming/attribution.py): every attributed sale with its source mail, the rule that matched it, and the theor |
| GET | `/api/houses` | houses_list | Blizzard houses and the evidence for mapping each to one of your markets (sources/house_match.py): best and runner-up candidate, status, what evidence is still  |
| POST | `/api/houses/confirm` | houses_confirm | Confirm a house -> market mapping by hand. |
| POST | `/api/houses/undo` | houses_undo | Undo a house mapping (restores the rows backed up at the merge). |
| GET | `/api/track-record` | track_record | Predicted against actual per strategy (services/track_record.py). |
| GET | `/api/confidence-calibration` | lambda | `__import__("goldintel.services.calibration", fromlist=["summary"]).summary( s, self.market(s, q, True), s.cloc…` |
| GET | `/api/patterns` | weekly_patterns | Recurring day-of-week / hour-of-week price patterns at a house, after the AH cut (docs/WEEKLY_PATTERNS.md). |
| GET | `/api/items/{key}/weekly` | item_weekly | One item's weekly price profile (docs/WEEKLY_PATTERNS.md). |
| GET | `/api/missed-deals` | missed_deals | Deals that came and went while you weren't looking (docs/MISSED_DEALS.md). |
| GET | `/api/alts` | alt_opportunities | Gold you hold but aren't using: mats an alt can craft, stock on the wrong house, idle stock (services/alts.py; docs/ALT_OPPORTUNITIES.md). |
| GET | `/api/session-plan` | session_plan | An ordered checklist for one play session within your minutes and gold (services/session_plan.py; docs/SESSION_PLANNER.md). |
| GET | `/api/craft-plan` | craft_plan | The crafting plan you saved, with progress: crafts made since (addon craft log) and materials bought for it (cart). |
| POST | `/api/craft-plan` | craft_plan_save |  |
| POST | `/api/craft-plan/clear` | craft_plan_clear |  |
| GET | `/api/craft-tracker` | lambda | `__import__("goldintel.crafting.tracker", fromlist=["track"]).track(s, _int(q, "days", 60))` |
| GET | `/api/flip-tracker` | lambda | `__import__("goldintel.flipping.tracker", fromlist=["track"]).track(s, _int(q, "days", 60))` |
| GET | `/api/disenchant-tracker` | lambda | `__import__("goldintel.disenchanting.tracker", fromlist=["track"]).track( s, _int(q, "days", 60), character=(st…` |
| GET | `/api/item-names` | lambda | `s.item_names(q.get("q", ""), q.get("market") or None)` |
| GET | `/api/sniper-settings` | lambda | `__import__("goldintel.posting", fromlist=["x"]).sniper_load(s.repo)` |
| POST | `/api/sniper-settings` | set_sniper |  |
| GET | `/api/posting-rules` | get_post_rules |  |
| POST | `/api/posting-rules` | set_post_rules |  |
| GET | `/api/events` | lambda | `s.content_events()` |
| POST | `/api/events` | add_event |  |
| POST | `/api/events/{eid}/delete` | del_event |  |
| GET | `/api/events/{eid}/plan` | event_plan |  |
| GET | `/api/events/{eid}/playbook` | event_playbook | One event's raid playbook at this house, with prices, holdings and suggested actions (estimates). |
| GET | `/api/event-schedule` | event_schedule | What is announced beyond the built-in events (windows, never invented dates), with sources. |
| GET | `/api/swing` | lambda | `s.swing(self.market(s, q, True), _int(q, "horizon", 3))` |
| GET | `/api/cross-ah` | lambda | `s.cross_ah(self.market(s, q, True), _float(q, "min_roi"), capital=_int(q, "capital"), max_share=_float(q, "max…` |
| POST | `/api/capital-plan` | capital_plan |  |
| POST | `/api/tracker/remove` | tracker_remove | Take bought/crafted units off the Flip or Craft Tracker: used, disenchanted, given away... |
| POST | `/api/tracker/remove/{rid}/undo` | tracker_undo |  |
| GET | `/api/disenchant` | disenchant |  |
| GET | `/api/upgrades` | upgrades | Upgrades for you: AH items that beat what a character wears (gear/upgrades.py). |
| POST | `/api/upgrades/weights` | upgrade_weights | Save your stat weights for a class and spec ({class, spec, weights}); weights null = back to the defaults. |
| GET | `/api/my-auctions` | lambda | `s.my_auctions()` |
| GET | `/api/recipe-names` | recipe_names | Recipe picker (Shopping List): id, name, profession of your characters' recipes. |
| GET | `/api/crafting/trainer-payback` | trainer_payback | Trainer recipes you don't know yet: profit here and crafts to pay back the training fee (read-only). |
| GET | `/api/crafting` | crafting |  |
| GET | `/api/crafting/cooldowns` | lambda | `s.cooldown_crafts(self.market(s, q, True))` |
| GET | `/api/crafting/catalog` | crafting_catalog | Whole-catalogue craft scan (crafting/catalog_scan.py), paged: limit 1..500 (default 50), offset. |
| GET | `/api/leveling` | leveling |  |
| POST | `/api/recipes/{rid}/bands` | set_bands | Your own skill colours for a recipe (when the game shows different ones): used by the planner instead of the database's, and filled into your recipe if a charac |
| GET | `/api/farming` | lambda | `s.farming(self.market(s, q, True))` |
| GET | `/api/farming/route` | route_plan |  |
| GET | `/api/farming/route/active` | lambda | `{"active": s.active_route()}` |
| POST | `/api/farming/route/active` | route_active |  |
| GET | `/api/world` | world | Maps that have positions, and what can be farmed on each with its materials. |
| GET | `/api/everloot` | lambda | `{"sync": s.repo.get_setting("everloot_sync"), "drops": s.repo.get_setting("everloot_drops"), "enabled": App.ev…` |
| POST | `/api/everloot/sync` | trigger_everloot |  |
| GET | `/api/hub` | hub_status |  |
| GET | `/api/shared-sales` | shared_sales_status |  |
| GET | `/api/shared-sales/preview` | shared_sales_preview | Exactly what "Share my sales" sends (the rows, plus item names for reading them here only). |
| GET | `/api/shared-sales/items` | shared_sales_items | The Shared Sales page: other players' pooled sales at one house (sources/shared_sales.items_view). |
| GET | `/api/external-sales/status` | external_sales_status | Third-party sales (sources/external_sales.status): per source enabled, last fetch, rows, failures, the terms and the credits to show. |
| GET | `/api/umbral/market` | umbral_market_list | The Umbral Market page (sources/umbral_market.list_items): one house's latest whole-house list from Umbral Market with every published field, filtered and sorte |
| GET | `/api/umbral/item` | umbral_item | One item on Umbral Market's lists (sources/umbral_market.item_view): its latest numbers at every house you follow and each house's stored daily history. |
| GET | `/api/foreverah/status` | foreverah_status | Forever AH: on/off, and per house when it was last read, what came back and any error. |
| POST | `/api/foreverah/settings` | foreverah_settings | Turn Forever AH on or off ({"on": true|false}). |
| GET | `/api/foreverah/item` | foreverah_item | One item from Forever AH as stored: its row at each house, its daily history at this market, and a cross-check against Umbral Market's numbers at the same house |
| POST | `/api/foreverah/item/fetch` | foreverah_item_fetch | Load one item's daily history at this market from Forever AH (one request; at most once an hour). |
| GET | `/api/foreverah/movers` | foreverah_movers |  |
| GET | `/api/foreverah/deals` | foreverah_deals |  |
| GET | `/api/external-sales/item/{key}` | external_sales_item | One item at a house: Umbral (house) and TSM (region) figures with their stored days, and Gold Intel's own estimate side by side (sources/external_sales_view.ite |
| GET | `/api/external-sales/check` | external_sales_check | Is the listing-removal inference biased? |
| GET | `/api/demand/fused` | demand_fused | The sales-rate fusion in SHADOW mode for a market (services/fusion_shadow.view; docs/SALES_FUSION.md): current vs fused per item, the house biases in words and  |
| GET | `/api/calibration` | lambda | `s.calibration()` |
| POST | `/api/calibration/refresh` | lambda | `s.refresh_calibration()` |
| GET | `/api/item-sales` | lambda | `s.item_sales(self.market(s, q, True), _item_key(q), _int(q, "days", 30) or 30)` |
| GET | `/api/own-sync` | own_sync_status |  |
| POST | `/api/own-sync` | own_sync_update |  |
| POST | `/api/autowatch/retry` | autowatch_retry |  |
| GET | `/api/sales` | lambda | `s.sales(_int(q, "days") or 30)` |
| GET | `/api/addon-data` | lambda | `s.repo.get_setting("addon_data") or {"state": "not_written"}` |
| POST | `/api/addon-data` | addon_data_now |  |
| POST | `/api/shopping-list/save` | save_shopping_list | The Shopping List page's recipes, kept here too so the in-game AH panel can show them. |
| GET | `/api/shopping-saved` | saved_shopping_list | The Shopping List page's saved recipes (what the in-game AH panel shows): the page loads these instead of overwriting them with one browser's localStorage (GB-0 |
| GET | `/api/app-update` | app_update |  |
| POST | `/api/app-update/check` | app_update_check |  |
| POST | `/api/app-update/install` | app_update_install |  |
| POST | `/api/app-update/seen` | app_update_seen |  |
| POST | `/api/app-update/auto` | app_update_auto |  |
| POST | `/api/app-update/channel` | app_update_channel |  |
| GET | `/api/backups` | backups |  |
| POST | `/api/backups/create` | backups_create |  |
| POST | `/api/backups/restore` | backups_restore | Restore needs every connection closed: note the request and restart; the next start restores before opening the database (the current file is kept, renamed). |
| POST | `/api/backups/keep` | backups_keep |  |
| GET | `/api/perf` | perf |  |
| GET | `/api/profile` | profile | Diagnostics: build one page fresh (no cache) under the profiler and say where the time went, including time spent waiting for the database. |
| POST | `/api/hub` | hub_update |  |
| POST | `/api/shared-sales` | shared_sales_update |  |
| GET | `/api/shuffles` | lambda | `s.shuffles( self.market(s, q, True), character_id=_int(q, "character"), depth=_int(q, "depth", 3) or 3, min_ro…` |
| GET | `/api/deals` | deals |  |
| POST | `/api/deals/seen` | deals_seen | Mark seen the deals the Alerts page showed (`keys`), never older ones it didn't (GB-116 / APP-016). |
| GET | `/api/alert-settings` | lambda | `{**__import__("goldintel.alerts", fromlist=["settings"]).settings(s.repo), "discord_configured": bool(os.envir…` |
| POST | `/api/alert-settings` | save_alert_settings |  |
| POST | `/api/deals/test` | test_notify |  |
| GET | `/api/briefing` | briefing |  |
| GET | `/api/remote` | lambda | `App.remote.status(s.repo) if App.remote else {"enabled": False}` |
| POST | `/api/remote` | remote_toggle |  |
| GET | `/api/privacy` | privacy_status | What leaves this computer and the switches for it (GI-086; docs/PRIVACY.md). |
| POST | `/api/privacy/purge-names` | privacy_purge_names | Replace other players' names kept by older versions (auction mail) with keyed hashes (GB-109). |
| GET | `/api/inventory-health` | inventory_health |  |
| GET | `/api/my-items` | lambda | `s.my_items(self.market(s, q, False) if q.get("market") else s.default_market())` |
| GET | `/api/scorecard` | lambda | `s.scorecard(self.market(s, q, True), _int(q, "days", 7) or 7)` |
| GET | `/api/scorecard/rules` | lambda | `s.scorecard_rules(self.market(s, q, True), max(1, min(30, _int(q, "days", 7) or 7)))` |
| GET | `/api/capital-rank` | capital_rank |  |
| POST | `/api/capital-rank/crafts` | capital_rank_crafts | Profit per gold per day and quarter-Kelly sizes for the crafts of a budget plan you have on screen (body: {crafts: [...], bankroll?}); nothing is re-priced. |
| GET | `/api/vendor-flips` | lambda | `s.vendor_flips_both(self.market(s, q, True))` |
| GET | `/api/shopping-list` | shopping |  |
| GET | `/api/cart` | lambda | `cart_view(s.repo)` |
| POST | `/api/cart` | save_cart | The Neutral/Faction buying cart. |
| POST | `/api/cart/recheck` | recheck_cart | Re-price the cart from the latest data; flags lines that moved, went over the limit or are stale. |
| GET | `/api/cart/allocation` | cart_allocation | The cart divided by your available capital (a view: the cart doesn't change). |
| GET | `/api/guides` | lambda | `s.guides( self.market(s, q, False) if q.get("market") else s.default_market(), category=q.get("category") or N…` |
| GET | `/api/guides/check` | guide_check |  |
| POST | `/api/guides/state` | guide_state |  |
| POST | `/api/guides/link` | guide_link |  |
| POST | `/api/guides/follow` | guide_follow |  |
| POST | `/api/guides/refresh` | guide_refresh |  |
| GET | `/api/secrets` | lambda | `__import__("goldintel.secrets_store", fromlist=["status"]).status()` |
| POST | `/api/secrets` | save_secret |  |
| GET | `/api/ledger` | lambda | `s.ledger(_int(q, "days", 30), _int(q, "character"))` |
| POST | `/api/ledger/manual` | manual_tx |  |
| POST | `/api/ledger/manual/{tid}/delete` | delete_manual_tx | Remove a manual ledger entry made by mistake (TAB-APPC-006). |
| GET | `/api/characters` | lambda | `s.characters()` |
| GET | `/api/characters/worth` | characters_worth | Characters with named, valued inventory and net worth (gold + stock), per character and account. |
| GET | `/api/portfolio` | lambda | `s.portfolio()` |
| POST | `/api/portfolio` | add_position |  |
| POST | `/api/portfolio/{pid}/close` | close_position | Close (part of) an open position: sold at a unit price, or written off (realised result recorded on the closed row). |
| POST | `/api/portfolio/{pid}/delete` | delete_position | Remove a position entered by mistake (open or closed). |
| GET | `/api/watchlist` | watchlist |  |
| POST | `/api/watchlist` | add_watch |  |
| POST | `/api/watchlist/delete` | del_watch | Stop watching an item at one market (GI-096: there was no way to remove one). |
| GET | `/api/alerts` | lambda | `s.price_alerts()` |
| POST | `/api/alerts` | add_alert |  |
| GET | `/api/margin-alerts` | margin_alerts | Every margin alert with its last check: state (fired / under / stale / missing), value and price age. |
| GET | `/api/embed/item` | embed_item | A shareable price card for one item at one house (embeds.py): text, Markdown and a JSON payload, each with the source's credit and the price's age. |
| POST | `/api/margin-alerts` | add_margin_alert |  |
| POST | `/api/margin-alerts/delete` | del_margin_alert |  |
| POST | `/api/alerts/{aid}/delete` | del_alert |  |
| GET | `/api/settings` | get_settings |  |
| GET | `/api/db-compact` | db_compact_status | Database size, empty space, statistics and the last compact (Settings → Compact database). |
| POST | `/api/db-compact` | db_compact_start |  |
| POST | `/api/settings` | set_settings | Validate every key first, then write them all in one transaction: an invalid key or value changes nothing (GI-077). |
| POST | `/api/import/savedvariables` | import_sv | `refresh_after_import(r, rep, s if r is s.repo else None)` |
| POST | `/api/import/observations` | import_obs | `(s if r is s.repo else Services(r, self.clock)).refresh_rollups( batch_ids=ids)` |
| POST | `/api/advisor/chat` | chat | Ask the advisor one question; with "stream": true it is answered in the background (poll /api/advisor/stream). |
| POST | `/api/backfill/ahfyi` | trigger_backfill |  |
| GET | `/api/advisor/status` | lambda | `provider_status(s.repo)` |
| GET | `/api/advisor/history` | lambda | `Advisor(s).history(q.get("conversation_id", ""))` |
| GET | `/api/advisor/stream` | advisor_stream | Where a streamed answer is (POST /api/advisor/chat with "stream": true). |
| GET | `/api/advisor/preferences` | advisor_prefs | Your advisor preferences (set here only, never inferred from the chat). |
| POST | `/api/advisor/preferences` | set_advisor_prefs | Save advisor preferences: risk, capital_limit, solo, focus (advisor/prefs.py). |
| GET | `/api/advisor/metrics` | advisor_metrics | Per-answer advisor metrics, aggregated (no question text). |
| GET | `/api/meta` | lambda | `{"strategies": {k: v.__dict__ for k, v in STRATEGIES.items()}, "profiles": list(PROFILES)}` |
| GET | `/api/db/health` | db_health | Settings → Database: size, free space, WAL, statistics, integrity, slow queries, plan check, archive and advice (db/health.report). |
| POST | `/api/db/health` | db_health_do | Body {"do": "checkpoint", "analyze" or "integrity"}: fold the WAL into the database (TRUNCATE), refresh the query statistics, or start a full integrity check in |

<!-- routes:end -->

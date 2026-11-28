# HTTP API

Base URL `http://127.0.0.1:8765`. JSON in and out, money in **integer copper**. Inputs labelled "money" also accept `"12g 5s 3c"`.
If the server is bound to a non-local address, every request needs `Authorization: Bearer $GOLDINTEL_API_TOKEN`.
Errors look like `{"error": "..."}` with status 400 (bad input), 401, 404, 409 (no market data yet), 413 or 500.

`market` defaults to the `default_market` setting, otherwise to the market with the most observations.

| Method | Path | Query / body | Returns |
|---|---|---|---|
| GET | `/api/status` | — | counts, markets, latest batch per source, addon diagnostics, data-quality issues, attribution, `sample_data` flag |
| GET | `/api/markets` | — | market rows (`provisional` flag) |
| GET | `/api/overview` | `market` | total gold, daily/weekly/monthly net, best farm/craft/flip, alerts fired, 7-day movers, profession performance |
| GET | `/api/items` | `market, q, limit` | items with current value, 30d avg, 7d trend, supply, demand estimate, confidence, flags, `observed_at` |
| GET | `/api/items/{item_key}` | `market, days` | full analysis, daily history, current listings, snapshots, held units, signal |
| GET | `/api/flips` | `market, strategy` (`conservative`, `balanced`, `aggressive`, `commodity`, `rare`, `long_term`) | opportunities (with explanation and assumptions), signals, fees used |
| POST | `/api/capital-plan` | `{bankroll, reserve, max_total?, max_per_item?, max_per_item_pct?, min_profit?, min_roi?, risk_tolerance, strategy}` | allocations and summary |
| GET | `/api/crafting` | `market, method=current\|historical\|user, character?, capital?` | ranked lists (`best_immediate`, `best_bulk`, `best_low_capital`, `best_high_capital`, `unprofitable`, `incomplete`, `undervalued_materials`, `all`), each row with line items and `explain` |
| GET | `/api/leveling` | `market, character, profession, target` | plan steps, expected cost, shopping list, excluded recipes with reasons; `recipe_source` when the bundled recipe snapshot is in use; `downloading: true` while it's fetched |
| POST | `/api/recipes/{id}/bands` | `{orange, yellow, green, grey}` | sets verified skill thresholds |
| GET | `/api/farming` | `market` | rankings (observed sessions only) and per-session GPH (observed vs estimated) |
| GET | `/api/world` | — | maps and node/NPC ids that have verified positions |
| GET | `/api/farming/route` | `map_id, ref_ids, kind, w?, h?, speed?` | points and route (distance/time only if map size and speed are given) |
| GET | `/api/ledger` | `days, character?` | day/week/month/range/lifetime summaries, balances, balance history, recent transactions |
| POST | `/api/ledger/manual` | `{amount (money, may be negative), category, character_id?, occurred_at?}` | `inserted \| duplicate \| linked` |
| GET/POST | `/api/portfolio` | POST `{market_id, item_key, quantity, unit_cost (money)}` | positions with live value (stale gives `null`, not 0) |
| POST | `/api/portfolio/{id}/close` | `{quantity? (default all), status: sold\|written_off, unit_sale (money), sold_via: ah\|net}` | closes (part of) a position; `ah` takes the house's AH cut off the price; returns `realized` (copper) |
| POST | `/api/portfolio/{id}/delete` | — | removes a position entered by mistake |
| GET/POST | `/api/watchlist` | POST `{market_id, item_key}` | watchlist with live prices |
| POST | `/api/watchlist/delete` | `{market_id, item_key}` | stops watching (404 if it wasn't watched) |
| GET/POST | `/api/alerts` | POST `{market_id, item_key, direction: below\|above, threshold (money)}` | alerts |
| POST | `/api/alerts/{id}/delete` | — | ok |
| GET/POST | `/api/settings` | `ruleset`, `default_market`, `user_costs {itemId: money}`, `capital`, `reserve` | settings |
| POST | `/api/import/savedvariables` | raw `GoldIntel.lua` bytes | import report |
| POST | `/api/import/observations` | raw file; query `format=csv\|json\|blizzard_api\|ahfyi, market, observed_at?` | batch result and rejections |
| POST | `/api/advisor/chat` | `{message, conversation_id?, character_id?, market_id?, profile}` (profiles: `low_risk`, `balanced`, `high_risk`, `max_profit`, `minimal_time`, `no_capital`) | `{answer, mode: llm\|rule_based, tool_calls, grounding:{unverified}}` |
| POST | `/api/backfill/ahfyi` | — | start an auctionhouse.fyi history backfill now (status in `/api/status` → `ahfyi_backfill`) |
| GET | `/api/version` | — | data fingerprint; the dashboard polls it for live updates |
| GET | `/api/advisor/history` | `conversation_id` | stored messages |
| GET | `/api/meta` | — | strategies and advisor profiles |

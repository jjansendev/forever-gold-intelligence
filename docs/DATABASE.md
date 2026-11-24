# Database

The schema lives in `core/goldintel/db/schema.sql` (v2). It targets SQLite 3.35+ and keeps to portable SQL so a PostgreSQL implementation of `Repository` can follow.

## Conventions
- **Money:** integer copper. **Time:** integer Unix ms, UTC. **Days:** UTC epoch day (`ms // 86_400_000`).
- **`item_key`** is the text `"itemId"` or `"itemId|variant"`. Variants are never flattened into the base item. Blizzard variants are encoded as `bz:<bonus_lists>;<modifiers>`, auctionhouse.fyi variants as `fyi:<n>`. These two encodings are not yet mapped to each other (RISKS R2/R7).
- Every fact row carries `source` and a `verification` (`confirmed`/`reported`/`unverified`) or `confidence` (0–1).

## Layers
| Layer | Tables | Rules |
|---|---|---|
| Markets | `market`, `market_alias` | Provisional markets (`forever.us.house-110`) until the house → ruleset/faction mapping is verified |
| Raw | `ingest_batch`, `ingest_rejection`, `auction_observation` | Append-only. Batch dedup by SHA-256 of source + market + payload; row dedup by `(source, market_id, auction_ref, observed_at)` |
| Derived | `price_daily`, `data_quality_issue` | Rebuildable from raw at any time (`HistoryService.rollup_day`) |
| Reference | `item`, `profession`, `recipe`, `recipe_reagent`, `recipe_output`, `vendor`, `vendor_price`, `farm_location`, `loot_table_entry` | No row without a `source`; `drop_rate`, `x`/`y` stay NULL unless verified |
| User | `character*`, `farming_session*` (`external_ref` makes re-import idempotent), `crafting_session`, `gold_transaction`, `gold_snapshot`, `inventory_snapshot`, `market_recommendation`, `watchlist`, `price_alert`, `portfolio_position` | `gold_transaction.duplicate_of` links cross-source duplicates; category `transfer` marks gold moved between your own characters |
| Addon/app | `addon_diagnostic`, `recipe_difficulty_obs`, `world_position`, `user_setting`, `advisor_message` | Diagnostics record which client APIs exist; positions are only stored with real coordinates (0–100) |

`ingest_batch.scope` (`all`/`items`/`commodities`/`item-list`) records what a scan claims to cover. An item missing from a newer **complete** batch **of the same source and scope** is treated as possibly sold out. Targeted searches (`item-list`) never imply that.

## Source base reliability (confidence component)
blizzard_api 0.95 · addon 0.90 · ahfyi 0.80 · everloot 0.75 · csv/json 0.60 · manual 0.40.
Confidence = reliability × sample factor × depth (thin market 0.5) × age factor. `Confidence.explain()` shows each factor.

## Freshness thresholds (current vs stale)
blizzard_api 2h · addon/ahfyi 6h · csv/json/manual 24h. A stale price is returned as `value=None` with `last_value` filled in and a note. It is never presented as live.

## Import formats
**CSV** (UTF-8, header row). Required: `item_id, quantity, unit_buyout`. Optional: `variant, item_level, bid, time_left, auction_ref, listing_count`. Money accepts copper or `1g 2s 3c`.

**JSON**
```json
{"observed_at": 1795000000000, "complete": true,
 "observations": [{"item_id": 2589, "quantity": 20, "unit_buyout": 150, "time_left": "LONG"}]}
```

**Blizzard** — the raw `/data/wow/ruleset/{id}/auctions/{houseId}[/commodities]` response body.
**auctionhouse.fyi** — a `BookUpload` document (`at`, `complete`, `entries[[itemKey, unit, stack, band, count]]`).

Limits: JSON 64 MB, CSV 2M rows, unit price ≤ 2,147,483,647 copper (classic gold cap; configurable because the Forever cap is unverified). Timestamps more than 5 min in the future are refused. A missing timestamp is refused rather than guessed.

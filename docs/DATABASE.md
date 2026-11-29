# Database

The schema lives in `core/goldintel/db/schema.sql`; `SCHEMA_VERSION = 6` in `db/repository.py` is the baseline, and the numbered steps below continue from it. It targets SQLite 3.35+. Engines and handlers also use SQLite-specific SQL through `repo.query`/`repo.conn`, so another database engine would need more than a new `Repository`. New database files are created with permissions 600 (your sales, gold and characters).

## Versions and migrations
`schema_migrations` records every numbered step (`db/repository.py` `MIGRATIONS`): 6 is the baseline every older layout is
brought to; 7 `addon_diagnostic` one row per check; 8 `character.guid` + `realm` (unique by name, region, realm and by GUID; ids kept);
9 `own_auction.unit_price`; 10 drops unused tables; 11 cleans WoW markup out of stored display names (GI-112: `item`,
`catalog_item`, `recipe`, `recipe_catalog`, `vendor`, `npc_level`, `world_position`; names are cleaned at every import since). A database older than the newest step gets a backup first (`goldintel/backup.py`, when present). Table
rebuilds run in one transaction and copy columns by name; a `*_old` table left by an older version's interrupted rebuild is
recovered at start-up.

Opening a database that is already up to date needs no write (GI-021): `migrate()` ends by stamping `PRAGMA user_version`
with a hash of this code's schema (schema.sql, added columns, numbered steps, `MIGRATE_REV`) and of the database's schema
cookie (`PRAGMA schema_version`, changed by SQLite on every CREATE/ALTER/DROP). A new process (the in-game data file's build,
the CLI) whose stamp matches only reads; the built-in seeds (map names, professions, events; `db/seeds.py`, called by
`migrate()` after `schema.sql` and after the numbered steps) are checked first and written only when a row is missing. Any schema change since the stamp means the next open migrates.

Old-layout raw listings (the wide `UNIQUE(source, market_id, auction_ref, observed_at)`, databases from before the narrow
dedup index with more than 300k rows) get a plain `ix_obs_batch_ref(batch_id, auction_ref)` in the background at start
(`ensure_batch_ref_index`, 3 s on 5.4 M rows), replacing `ix_obs_batch`, so calibration and history matching probe instead
of scanning a whole snapshot per row (GI-019). Settings → Compact still rebuilds the table to the narrow layout (about 25%
less disk) and says so while the old index is there. `tests/test_writer_perf.py` checks the query plans of the hot raw-listing
queries on both layouts.

## SavedVariables import
One transaction per file (`companion/importer.py`): parsed completely first, then written; every scan in its own savepoint. A scan
that can't be stored (no faction, a time after the file's own save time, no time) is skipped and named in the ack's skip list; any
other failure rolls the whole file back before the status is written, and no ack is sent. Daily aggregates for batches whose rollup
never ran are rebuilt on the next import (`refresh_after_import`). A daily aggregate is never replaced by one built from fewer
snapshots (raw rows pruned by retention, or the data repo's fuller day). Replace-style data (your auctions, item details,
trainers, bags) is only replaced by a newer observation; drop totals are kept per WoW account and summed.

## Conventions
- **Money:** integer copper. **Time:** integer Unix ms, UTC. **Days:** UTC epoch day (`ms // 86_400_000`).
- **`item_key`** is the text `"itemId"` or `"itemId|variant"`. Variants are never flattened into the base item. Blizzard variants are encoded as `bz:<bonus_lists>;<modifiers>` without the per-auction modifier type 28 (`ingest/variants.py`; older rows are moved once, in the background, after a backup, the first time the updated app starts (`GOLDINTEL_REKEY_VARIANTS=0` turns that off); `python -m goldintel.cli rekey-variants` does it by hand), addon random suffixes as `sfx:<suffixID>`, auctionhouse.fyi variants as `fyi:<n>`. These encodings are not yet mapped to each other (RISKS R2/R7; whether Forever's suffix is a bonus id is client check C-14).
- Every fact row carries `source` and a `verification` (`confirmed`/`reported`/`unverified`) or `confidence` (0–1).

## Layers
| Layer | Tables | Rules |
|---|---|---|
| Markets | `market`, `market_alias` | Provisional markets (`forever.us.house-110`) until the house → ruleset/faction mapping is verified |
| Raw | `ingest_batch`, `ingest_rejection`, `auction_observation` | Inserted, never edited; deleted by retention (`maintenance.py`: raw listings after `GOLDINTEL_RAW_RETENTION_DAYS`, default 21; Blizzard snapshots after `GOLDINTEL_BLIZZARD_RETENTION_DAYS`, default 4). Batch dedup by SHA-256 of source + market + payload; row dedup by batch and auction id (the narrow index; older databases keep the wide `(source, market_id, auction_ref, observed_at)` key until Compact) |
| Derived | `price_daily`, `demand_*`, `data_quality_issue` | Kept. Rebuilt from raw rows (`HistoryService.rollup_day`) only while those are retained; a day is never replaced by one built from fewer snapshots |
| Reference | `item`, `profession`, `recipe`, `recipe_reagent`, `recipe_output`, `vendor`, `vendor_price`, `farm_location`, `loot_table_entry` | No row without a `source`; `drop_rate`, `x`/`y` stay NULL unless verified |
| User | `character*`, `farming_session*` (`external_ref` makes re-import idempotent), `gold_transaction`, `gold_snapshot`, `inventory_snapshot`, `auction_mail`, `own_auction`, `watchlist`, `price_alert`, `portfolio_position` | `gold_transaction.duplicate_of` links cross-source duplicates; category `transfer` marks gold moved between your own characters. `auction_mail.counterparty` holds a keyed hash of the buyer/seller (`k:` + 16 hex, HMAC with the install's secret; `h:` from older versions; `privacy.py`), never the name; names stored by older versions can be replaced from Settings → AI model → Privacy |
| Addon/app | `addon_diagnostic`, `recipe_difficulty_obs`, `world_position`, `user_setting`, `advisor_message` | Diagnostics record which client APIs exist; positions are only stored with real coordinates (0–100) |

`auction_observation.stack_buyout` is the stack's buyout total. Rows imported since GI-065 store the exact total a source gave
(200 units for 37c: `unit_buyout` 1, the floored whole-copper unit, at least 1c; `stack_buyout` 37); every older row has
`stack_buyout = unit_buyout × quantity`. Prices are read as `stack_buyout / quantity` where that differs from `unit_buyout`
(`models.exact_unit`), so a price under 1c a unit stays fractional in `price_daily`, quotes, flips and crafting costs; it is
rounded to whole copper only for display and the in-game data file (at least 1c).

History retention (GB-099, `maintenance.prune`): `supply_flow_batch` marks go once their batch has no raw rows and is older
than 35 days; `deal_alert` and its `signal_tag` rows after `GOLDINTEL_ALERT_HISTORY_DAYS` (365) unless the deal is still
active; `alerts.active.<key>` settings older than a day (they mean nothing after that); whole Advisor conversations that are
neither among the newest `GOLDINTEL_ADVISOR_KEEP_CONVERSATIONS` (50) nor have a message in the last
`GOLDINTEL_ADVISOR_KEEP_DAYS` (90).

Tables written but not read by any page, on purpose (GB-099): `vendor` (the parent row `vendor_price`'s foreign key needs; prices come from `vendor_price`), `ingest_rejection` (one row per rejected import row with its reason: the record that nothing was dropped silently; the last 7 days are summarised on Settings → Data quality) and `recipe_difficulty_obs` (the skill colour the game showed for a recipe at a skill: evidence for checking recipe bands). Migration 10 dropped demand v1 (`demand_daily`, `demand_repo_daily`, emptied on every maintenance pass) and the never-written `crafting_session`, `market_recommendation` and `loot_event` (each only when empty). `farm_location` is kept: `loot_table_entry` and `farming_session` reference it.

`ingest_batch.scope` (`all`/`items`/`commodities`/`item-list`) records what a scan claims to cover. An item missing from a newer **complete** batch **of the same source and scope** is treated as possibly sold out. Targeted searches (`item-list`) never imply that.

## Source base reliability (confidence component)
blizzard_api 0.95 · addon 0.90 · ahfyi 0.80 · everloot 0.75 · csv/json 0.60 · manual 0.40.
Confidence = reliability × sample factor × depth (thin market 0.5) × age factor. `Confidence.explain()` shows each factor.

## Freshness thresholds (current vs stale)
blizzard_api 2h · addon/ahfyi 6h · csv/json/manual 24h. A stale price is returned as `value=None` with `last_value` filled in and a note. It is never presented as live.

## Import formats
**CSV** (UTF-8, header row). Required: `item_id, quantity, unit_buyout`. Optional: `variant, item_level, bid, time_left, auction_ref, listing_count`; JSON also `stack_buyout` (the exact stack total, GI-065). Money accepts copper or `1g 2s 3c`.

**JSON**
```json
{"observed_at": 1795000000000, "complete": true,
 "observations": [{"item_id": 2589, "quantity": 20, "unit_buyout": 150, "time_left": "LONG"}]}
```

**Blizzard** — the raw `/data/wow/ruleset/{id}/auctions/{houseId}[/commodities]` response body.
**auctionhouse.fyi** — a `BookUpload` document (`at`, `complete`, `entries[[itemKey, unit, stack, band, count]]`).

Limits: JSON 64 MB, CSV 2M rows, unit price ≤ 2,147,483,647 copper (classic gold cap; configurable because the Forever cap is unverified). Timestamps more than 5 min in the future are refused. A missing timestamp is refused rather than guessed.

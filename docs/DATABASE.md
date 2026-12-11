# Database

The schema lives in `core/goldintel/db/schema.sql`; `SCHEMA_VERSION = 6` in `db/repository.py` is the baseline, and the numbered steps below continue from it. It targets SQLite 3.35+. Engines and handlers also use SQLite-specific SQL through `repo.query`/`repo.conn`, so another database engine would need more than a new `Repository`. New database files are created with permissions 600 (your sales, gold and characters).

## Versions and migrations
`schema_migrations` records every numbered step (`db/repository.py` `MIGRATIONS`): 6 is the baseline every older layout is
brought to; 7 `addon_diagnostic` one row per check; 8 `character.guid` + `realm` (unique by name, region, realm and by GUID; ids kept);
9 `own_auction.unit_price`; 10 drops unused tables; 11 cleans WoW markup out of stored display names (GI-112: `item`,
`catalog_item`, `recipe`, `recipe_catalog`, `vendor`, `npc_level`, `world_position`; names are cleaned at every import since);
12 `de_event` + `de_mat`; 13 `community_sales`; 14 `opportunity_snapshot`; 15 `trade_prediction`; 16 `community_scan`;
17 `db_slow_query` (the slow-query log, STRICT) and `ix_mail_market_time ON auction_mail (market_id, kind, occurred_at)`
(one house's mail over a time window: 2.34 → 0.36 ms on 60k mails; the sale-deposit and recent-sale reads no longer scan
the table); 18 one `loot_table_entry` row per key: repeated rows of the same `(COALESCE(npc_id,-1), COALESCE(object_id,-1),
item_id, source)` are removed (the newest rowid kept, each removed row logged) and `ux_loot_entry` makes a repeat
impossible (its two writers, `sources/community.py` and `companion/importer.py`, delete before they insert);
19 `house_audit` + `house_merge_backup` (the Blizzard house mapping's audit trail and undo rows, both STRICT; `docs/HOUSE_MAPPING.md`);
20 `action_time` (STRICT: the times of your own posts, buys, mail takes, AH visits and craft batches, for the time model;
`docs/TIME_MODEL.md`); 21 `trade_prediction.conf` (REAL) + `conf_basis` (TEXT), both nullable: the confidence a cart
line carried when its prediction was recorded and where it came from, NULL when the line carried none (never 0), for the
confidence calibration (`services/calibration.py`, `docs/CONFIDENCE_CALIBRATION.md`); 22 `external_sales` (STRICT, with
`ix_external_sales_item (item_key, day)`): third-party auction sales figures (TradeSkillMaster's, via Umbral Market per
house and TSM's region file), opt-in and empty until a source is turned on, one row per source, scope, area, item and UTC
day, integer copper, NULL for a missing figure, kept 35 days, never published (`docs/EXTERNAL_SALES.md`). Steps 12–17, 19,
20, 21 and 22
only add tables, columns and indexes (`ADDITIVE_STEPS`: they go ahead without a backup); every other step, 18 included, waits for
the pre-migration backup (or your explicit choice to go on without one, GB-093). Rolling 22 back: `DROP INDEX ix_external_sales_item; DROP TABLE external_sales;`
(older versions never read it; their settings `external_sales.*`, `tsm.realm_slug`, `demand.external`, `xsales.*` are ignored). Rolling 21 back: `ALTER TABLE trade_prediction DROP COLUMN conf; ALTER TABLE trade_prediction DROP COLUMN conf_basis;`
(SQLite 3.35+; older versions name their columns on insert and never read these). Rolling 20 back: `DROP TABLE action_time;` (older versions never read it). Rolling 17 back: `DROP INDEX
ix_mail_market_time; DROP TABLE db_slow_query;` (nothing reads them in older versions). Rolling 18 back: `DROP INDEX
ux_loot_entry;` (the removed repeats are in the pre-migration backup; they were copies of the kept row's key with older
rates). A database older than the newest step gets a backup first (`goldintel/backup.py`, when present). Table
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

### STRICT tables
Tables added from 2026-12 on end with `) STRICT;` in `schema.sql`: SQLite then refuses a value of the wrong type (text in
an INTEGER column) instead of storing it. `schema_text()` (`db/repository.py`) removes the keyword on SQLite before 3.37,
where those tables are ordinary ones. The tables that existed before stay as they are (rebuilding them would rewrite every
row); `tests/test_db_strict.py` lists them by name and fails for a new table that isn't STRICT, in `schema.sql` or
created by a module itself.

### Upkeep and health (`db/health.py`, `GET /api/db/health`)
- **Write-ahead log.** Every connection sets `PRAGMA journal_size_limit = 64 MiB`: after a checkpoint SQLite cuts the
  `-wal` file back to that. After an import's post-commit jobs (`workers/start.py`) and every 5 minutes in maintenance, a
  checkpoint folds it into the database: PASSIVE (never waits for a reader), TRUNCATE (to 0 bytes) when it is over 128 MB
  and no transaction is open.
- **Slow-query log.** Every connection times its statements (`TimedConnection`; the `query()` helper times the whole read,
  rows included). A statement of `GOLDINTEL_SLOW_QUERY_MS` (200) or more is counted per shape (values replaced by `?`,
  IN lists and VALUES rows folded) with where it ran (`GET /api/overview`, `maintenance`, a worker's name). The counts are
  kept in memory and written to `db_slow_query` every 5 minutes by maintenance in a write of their own (never inside
  another transaction); the table keeps the 200 shapes with the most total time seen in the last 14 days.
- **Query plans.** `db/plans.py` lists the busiest read shapes (copied from the code, with the module each comes from);
  `tests/test_db_plans.py` fails when one of them reads a whole big table (raw listings, daily/hourly prices, demand,
  batches, mail, shared sales, rejections, ledger, inventory), and the health report runs the same check on your database
  (with its statistics; a big table that is still under 10,000 rows isn't reported).
- **Integrity.** Once a week, while the app serves and the dashboard has been unused for 10 minutes, maintenance runs
  `PRAGMA integrity_check`; it stops after 10 minutes or as soon as the dashboard is used, and tries again next time.
  The result is the setting `db.integrity` `{at, ok, problems, seconds}`; Settings can start one (`POST /api/db/health`).
- **Reference data cache.** Market rows, item rows, recipes, professions and vendor prices are kept in memory per process
  (`db/refcache.py`). Before each use the connection asks `PRAGMA data_version` (changed by any other connection's commit,
  also another program's) and its own `total_changes`: any change empties the cache, so a value is never older than the
  database; inside an open write the cache isn't used.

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
| Markets | `market`, `market_alias`, `house_audit`, `house_merge_backup` | Provisional markets (`forever.us.house-110`) until the house → ruleset/faction mapping is verified by the evidence rules or by you; every evidence observation and decision is a `house_audit` row, and the rows a merge replaced wait in `house_merge_backup` for an undo (`docs/HOUSE_MAPPING.md`) |
| Raw | `ingest_batch`, `ingest_rejection`, `auction_observation` | Inserted, never edited; deleted by retention (`maintenance.py`: raw listings after `GOLDINTEL_RAW_RETENTION_DAYS`, default 10; Blizzard snapshots after `GOLDINTEL_BLIZZARD_RETENTION_DAYS`, default 4). Your own addon scans (`source='addon'`) are archived first (below). Batch dedup by SHA-256 of source + market + payload; row dedup by batch and auction id (the narrow index; older databases keep the wide `(source, market_id, auction_ref, observed_at)` key until Compact) |
| Derived | `price_daily`, `demand_*`, `data_quality_issue` | Kept. Rebuilt from raw rows (`HistoryService.rollup_day`) only while those are retained; a day is never replaced by one built from fewer snapshots |
| Reference | `item`, `profession`, `recipe`, `recipe_reagent`, `recipe_output`, `vendor`, `vendor_price`, `farm_location`, `loot_table_entry` | No row without a `source`; `drop_rate`, `x`/`y` stay NULL unless verified |
| User | `character*`, `farming_session*` (`external_ref` makes re-import idempotent), `gold_transaction`, `gold_snapshot`, `inventory_snapshot`, `auction_mail`, `own_auction`, `watchlist`, `price_alert`, `portfolio_position` | `gold_transaction.duplicate_of` links cross-source duplicates; category `transfer` marks gold moved between your own characters. `auction_mail.counterparty` holds a keyed hash of the buyer/seller (`k:` + 16 hex, HMAC with the install's secret; `h:` from older versions; `privacy.py`), never the name; names stored by older versions can be replaced from Settings → AI model → Privacy |
| Addon/app | `addon_diagnostic`, `recipe_difficulty_obs`, `world_position`, `user_setting`, `advisor_message` | Diagnostics record which client APIs exist; positions are only stored with real coordinates (0–100) |

`auction_observation.stack_buyout` is the stack's buyout total. Rows imported since GI-065 store the exact total a source gave
(200 units for 37c: `unit_buyout` 1, the floored whole-copper unit, at least 1c; `stack_buyout` 37); every older row has
`stack_buyout = unit_buyout × quantity`. Prices are read as `stack_buyout / quantity` where that differs from `unit_buyout`
(`models.exact_unit`), so a price under 1c a unit stays fractional in `price_daily`, quotes, flips and crafting costs; it is
rounded to whole copper only for display and the in-game data file (at least 1c).

Raw-listing archive (H3, `db/archive.py`): before retention deletes the raw rows of your own addon scans, they are
appended to `<db folder>/<db name>-archive/raw-YYYY-MM.csv.gz` (month of the scan, UTC; folder 0700, files 0600). Each
prune appends one gzip member (compressed in memory, one write, fsynced; a failed write is cut back); the first member
starts with a header naming every column: the raw listing's (`obs_id` … `confidence`) and its batch's (`batch_content_sha256`,
`batch_scope`, `batch_complete`, `batch_status`, `batch_ingested_at`, `batch_note`). Rows are deleted only after their
archive write succeeded; when it fails the batch keeps its rows and the next run tries again (logged). `manifest.json`
lists the batches archived, so none is written twice. Blizzard snapshots are not archived (public, shared data). To put
a month back: `python -m goldintel.cli archive-restore <db>-archive/raw-2026-11.csv.gz --db <db>`. It is idempotent: a
listing already present under its `(batch_id, auction_ref)` is skipped, an existing batch (by id, or by source + house +
scan time) gets its rows back, a batch whose record is gone is recreated under its old id with `note` "restored from
archive …". Restored rows older than the retention window are deleted again by the next maintenance (not archived
twice): raise `GOLDINTEL_RAW_RETENTION_DAYS` first to keep them. Size, measured on the 14-day perf database: 15 B per listing
(108,172 addon listings in 1.66 MB, against 106 B per row in the table), written at ~47k listings a second.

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

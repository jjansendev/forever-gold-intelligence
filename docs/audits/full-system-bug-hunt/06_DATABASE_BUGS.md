# 06 — Database defects (Gold Intel, snapshot f739b56)

Agent: dbperf. Scope: `core/goldintel/db/` (schema.sql, migrations, SQLiteRepository, AppRepoMixin), writer.py, backup.py,
recovery.py, maintenance.py, userwrite.py, shutdown.py, the lock watchdog, and the SQL statements of every module that
talks to the database: the API handlers, the engines, companion/* and companion/ingame/*.
Read-only. All reproductions ran on copies or on throw-away databases in `/home/claude/bughunt/work/dbperf/`.
No source file was changed.

## Method and environment

- **Database copies.** `/tmp/dv2.db` was copied to `work/dbperf/dv2.db`. It holds 5.39 M raw rows in the old layout
  (wide UNIQUE index plus `ix_obs_batch`), `user_version` 0, and schema version 6.
  - It was migrated with the current code, with the pre-migrate backup stubbed out (`work/dbperf/migrate_dv2.py`).
  - Later I used a 14-day synthetic database from `tools/make_perf_db.py`, and small throw-away databases for the
    repros.
  - Every copy was deleted at the end.
- **Tests run.** `pytest` ran test_migrations, test_backup, test_retention_integrity, test_writer_perf,
  test_import_atomicity, test_pipeline_sync_index and test_performance_paths: **97 passed**.
  - That set includes `test_every_historical_schema_migrates_to_the_current_shape`, which replays the git history of
    schema.sql.
- **Evidence.** The user's real `evidence/server.log`. The timestamped part (2026-11-28 16:28–16:50) is the build that
  is now installed.
- **Machine.** Linux container, 2 vCPU (Xeon 2.1 GHz), 7 GB RAM, Python 3.13.18, SQLite 3.53.1. Other audit agents
  shared the machine at the same time, so timings are noisy. Real-world numbers come from the user's log.

## Answers to the brief's specific questions

| Question | Answer |
|---|---|
| Is `PRAGMA foreign_keys` on? | Yes, on every `SQLiteRepository` connection (repository.py:215). The raw `sqlite3.connect` calls in backup.py (148, 183, 317, 353, 399) don't set it, but they only read or run `VACUUM INTO`. dv2 copy: `PRAGMA foreign_key_check` is clean. |
| WAL, busy_timeout, check_same_thread? | WAL with `synchronous=NORMAL` and `busy_timeout=60000` (repository.py:214-223). `check_same_thread` keeps its default (True): connections are per thread (`App.local`, and one repo per worker loop). Verified: using a repo from another thread raises `ProgrammingError`, so there is no cross-thread sharing. |
| Do migrations run from the oldest layout and from dv2? | Yes. The historical-schema replay test passed. dv2: `open+migrate` took 2.6 s (backup stubbed) and versions 6→9 applied. A second open in the same process took 0.001 s; a fresh process took 0.011 s (stamp current). Re-running is idempotent. |
| What if a migration fails midway? | Each numbered step is one transaction. `ADDED_COLUMNS` are individual autocommitted `ALTER`s guarded by `table_info`, and the stamp is written only at the end, so the next start re-runs safely. One defect: **DB-007** (a whole-database FK check can make a rebuild fail permanently). |
| Is the skipped pre-migration backup at ~2 GB free silent? | Not in the log: there is a `WARNING backup (pre-migrate) skipped: …`. In the UI it is close to silent, and the migration goes ahead regardless. See **DB-010**. |
| Prune: what is deleted, and can history be lost? | Raw listings older than 21 days; Blizzard raw after 4 days; provisional houses after 6 h. Also `demand_daily` and `demand_repo_daily` (all rows, v1 tables), provisional `price_daily` older than 35 days, and `demand2_daily`, `supply_flow_daily` and `price_hourly` older than 30 days. `price_daily` of your own markets is kept forever. The risks I found are an interrupted re-key (**DB-003**) and the prune window (**DB-009**). |
| Locking evidence ("waited 102.0s", pre-build 39 s)? | Explained by **DB-006**: a rollup holds one background turn for its whole run. Also **DB-004** (VACUUM against direct writers) and **DB-005** (the watchdog blames the wrong thread). |

---

## Findings, by real-world impact

### DB-001 · High · CONFIRMED (reproduction) — The pre-migration backup's "nothing changed" fingerprint is different in every process, so every migrate() in a new process copies the whole database

- **Location:**
  - `core/goldintel/backup.py:232-248` (`_schema_fingerprint`, line 242-243 `repr(getattr(r, attr))` for `MIGRATIONS`)
  - `backup.py:251-285` (`before_migrate`)
  - `core/goldintel/db/repository.py:76-80` (`MIGRATIONS` holds function objects)
- **Reproduction:**
  - `work/dbperf/repro_fingerprint.py`, run three times (`repro_fingerprint.out`):
    ```
    repr(MIGRATIONS)[0]: (7, 'addon_diagnostic: one row per check', <function _m7_addon_diagnostic_unique at 0x7f82…
    fingerprint: 107af77aa0fc144f83e2
    … at 0x7fc3…   fingerprint: 1191b7c6ce29120d260d
    … at 0x7fd8…   fingerprint: 6b9c511d98357ee0c56f
    ```
  - `work/dbperf/repro_stamp.py` (`repro_stamp.out`): after a schema-cookie change, the next process runs `migrate()`
    and `create_backup:pre-migrate`.
  - Observed on my dv2 copy: two unplanned 1.4 GB `pre-migrate` backups were written into `work/dbperf/dv2-backups/`
    (21:58:07 and 22:20:32) by benchmark processes that only opened the database. Both were deleted.
- **Expected:**
  - `before_migrate` skips the copy when schema.sql, the migration list and the migrate code are unchanged. Its
    docstring says: "Cheap when nothing changed (a hash of the schema and migration code, kept in the backup folder)".
- **Actual:**
  - `repr()` of a function includes its memory address, so the fingerprint never matches the stored one in another
    process.
  - Any `migrate()` in a new process writes a full `VACUUM INTO` copy. That covers:
    - the first open after a schema-cookie change (the first ANALYZE creating `sqlite_stat1`, the lazy tables of
      DB-011, Compact's index rebuild, a hand edit);
    - every start after an update;
    - a datafile or warm child process when the stamp is stale.
  - Each copy evicts the oldest backup in the rotation (keep = 5).
- **Evidence:**
  - User's log, 16:28:25–16:28:56: `backup (pre-migrate): … 4548 MB in 30.7s`. That one is legitimate after an update,
    but there is no protection against repeats.
- **Impact:**
  - The user's DB is 4.5 GB. Each extra copy is 4.5 GB of disk writes and 30–70 s of full-file reads, competing with
    imports.
  - It also pushes an older good restore point out of the rotation. On a Mac with little free disk, the copies also
    trigger the low-disk skips (DB-010).
- **Suggested fix:** Hash only the version numbers and step names (`[(v, n) for v, n, _ in MIGRATIONS]`, as
  `_code_hash` already does at repository.py:313-314) plus the source of each step.

### DB-002 · Medium · CONFIRMED (log + code) — Back-to-back full backups: the re-key takes its own 4.6 GB backup on every start until it finishes, and never reuses one made minutes earlier

- **Location:**
  - `core/goldintel/ingest/variants.py:123-149` (`auto_rekey`, backup at 141, stamp only at 147)
  - `core/goldintel/api/server.py:2375-2396`
  - `backup.py:153-169` (rotation drops the oldest before writing)
- **Evidence (server.log, timestamped section):**
  ```
  16:28:25 backup (pre-migrate): writing …162825-pre-migrate.db      (4548 MB in 30.7s)
  16:29:25 backup (rekey-variants): writing …162925-rekey-variants.db (4591 MB in 60.5s)
  16:30:25 signal 15 …
  16:31:18 backup (rekey-variants): writing …163118-rekey-variants.db (4730 MB in 70.0s)
  ```
  - That is three full copies (13.9 GB written) in 3 min 3 s.
  - The re-key was still running at 16:46:51 (`rekey variants: daily prices waited 102.0s`), so a restart during that
    window would make a fourth copy.
- **Expected:** One backup covers the one-off re-key. A backup that is minutes old (the pre-migrate one) is reused, as
  `before_migrate` does with `PRE_MIGRATE_SKIP_S = 600`.
- **Actual:**
  - `auto_rekey` calls `create_backup` unconditionally whenever the stamp is unset. The stamp is written only after
    both phases complete, so each restart before then takes a new full copy.
  - `create_backup` also deletes the oldest backup *before* `VACUUM INTO` starts (backup.py:164-169). If the copy then
    fails, for example because the disk fills while the WAL grows, the rotation has lost a restore point and gained
    nothing.
- **Impact:**
  - With keep = 5, three of the user's five restore points were replaced within three minutes by near-identical
    copies. The older daily backups were silently discarded.
  - There was also 2.5 minutes of full-disk I/O during start-up. The writer waits started at 16:29:42
    (`blizzard_api snapshot waited 17.7s…`).
- **Suggested fix:** Reuse a backup younger than about 10 minutes, or record "backup taken for the re-key" before
  starting. Delete the rotated-out backup only after the new one has been renamed into place.

### DB-003 · Medium · CONFIRMED (reproduction) — An interrupted variant re-key never rebuilds the daily prices of the keys it already moved

- **Location:** `core/goldintel/ingest/variants.py:85-117` (`rekey_history`: phase 1 relabels, lines 96-107; phase 2
  re-rolls `cells`, lines 108-116) and `:123-138` (`auto_rekey`'s probe and its "nothing" stamp).
- **Reproduction:**
  - `work/dbperf/repro_rekey_interrupt.py` (`repro_rekey_interrupt.out`). 40 old-style keys; the "app stops" at the
    first daily-price turn:
    ```
    keys after phase 1: ['2589']
    next start auto_rekey -> {'state': 'nothing', 'at': …, 'rows': 0}
    price_daily rows for canonical key '2589': 0
    ```
- **Expected:** The re-key either completes on the next start, or remembers which (market, key, day) cells still need
  a rollup.
- **Actual:**
  - The cells to re-roll are kept only in memory. On the next start `_old_pairs` finds nothing left under an old key,
    so `auto_rekey` stamps `{"state": "nothing"}` and stops for good.
  - The canonical key keeps no daily aggregate for the moved days. The old keys' `price_daily` rows are left behind by
    design.
  - The same happens when the app stops between two phase-1 chunks: the cells of the chunks already moved are lost.
- **Evidence:**
  - Phase 2 is long. On the dv2 copy it took 870 turns and 47.5 s (`work/dbperf/rekey.log`). On the user's Mac it was
    still running at 16:46 under contention, 15 minutes after it started.
  - In the real log the app received SIGTERM at 16:30:25, mid-backup.
- **Impact:**
  - Medians, charts and trends of variant items, which use the per-auction `bz:` keys (88,691 such keys on dv2), lose
    up to 21 days of history.
  - Engines see "thin history" for items that had plenty of it.
- **Suggested fix:** Persist the progress (a setting holding "phase 2 pending" and the cell list or the day range),
  or derive the phase-2 cells from the canonical keys' raw rows when the stamp is missing.

### DB-004 · Medium · CONFIRMED (log + code) — Compact's VACUUM outlasts the 60 s busy timeout, and writers outside the writer queue fail with "database is locked"

- **Location:**
  - `core/goldintel/maintenance.py:92-98, 184-188` (`pause_background` plus `VACUUM`)
  - `writer.py:202-214` (`background()` is bypassed when the connection already has a transaction open, the
    "ungated" path)
- **Writes that never take a turn** (examples):
  - `AppRepoMixin.set_setting` (app_repo.py:45-48), called by every worker's status write
  - `sources/house_match.py:41-80` (`merge_house`: one big transaction) and its rollups at 121-130
  - `sources/community.py:37-80` (auctionhouse.fyi: `upsert_market`, `add_market_alias`, `external_daily`, each with
    its own commit)
  - the hub catalog swap (`sources/hub.py:339-405`, which includes a full `price_daily` scan inside the write)
  - `add_quality_issue` (repository.py:691-698)
  - the datafile and autowatch status writes
  - `flipping/scorecard.py:53-60` DDL (DB-011)
- **Evidence (server.log lines 18052-18062):**
  ```
  WARNING database write held open 59s by thread goldintel-sync, started by: INSERT INTO price_daily …
  ERROR goldintel.api: scheduled sync failed: database is locked
  INFO goldintel.maintenance: compact database: {… 'steps': ['statistics', 'vacuum'], 'analyze_s': 13.1, 'vacuum_s': 118.5, …}
  ```
  - `steps` has no `"backup"` entry, so the pre-compact backup did not succeed: Compact ran without a backup.
- **Expected:** While Compact runs, other writers wait in the queue or are paused, as its comment says ("Background
  workers pause meanwhile (they'd only queue up behind it and fail)").
- **Actual:**
  - `pause_background` only stops *new background turns* in this process.
  - The writes listed above go straight to SQLite, wait the 60 s busy timeout behind a 118.5 s VACUUM, and fail. The
    scheduled sync cycle was lost.
  - The watchdog line blames the failed sync thread, not the VACUUM (DB-005).
- **Impact:**
  - Syncs, imports and status writes fail during Compact and other long single statements.
  - Each failure costs a whole cycle: the sync backs off and the data is fetched an hour later.
- **Suggested fix:** Route every write through `background()`/`user_write`, including `set_setting` and
  `merge_house`. While Compact holds `pause_background`, make the bypass path wait too, or raise the busy timeout for
  the duration.

### DB-005 · Medium · CONFIRMED (reproduction) — The lock watchdog reports the thread that is *waiting* for the write lock as the one holding it, and it never sees VACUUM/ANALYZE holders

- **Location:** `core/goldintel/db/repository.py:141-181` (`_WRITE_WORDS`, `_watch`, `lock_holders`), `:184-197`.
- **Reproduction:**
  - `work/dbperf/repro_watchdog.py` (`repro_watchdog.out`). A plain connection holds `BEGIN IMMEDIATE`; a repo thread
    calls `set_setting` and blocks:
    ```
    lock_holders(min_s=2) while the victim only WAITS: [{'seconds': 3, 'thread': 'victim-thread', 'statement': "INSERT INTO user_setting …"}]
    victim failed: database is locked
    ```
- **Expected:** "The watchdog logs who has held a write open for long … so the log names the culprit"
  (repository.py:123-126).
- **Actual:**
  - The trace callback fires when a statement *starts*. The implicit `BEGIN` makes `in_transaction` True before the
    lock is granted, so a connection that is busy-waiting is reported as holding the lock.
  - `VACUUM`, `ANALYZE` and `PRAGMA` aren't in `_WRITE_WORDS`, so the real holders are invisible. Neither are the
    backup and warm connections, which are plain `sqlite3` connections and not in `_OPEN`.
- **Evidence:**
  - The real log has 15+ "held open" warnings. Two of them name a single-statement write (`INSERT INTO user_setting`,
    server.log:15814; `INSERT INTO price_daily`, :18052) as "held open" for 46–59 s. Those are the victims of a
    holder the watchdog didn't see.
- **Impact:** It sends diagnosis the wrong way. The prior audit's fixes (GI-017) relied on this log line to name the
  culprit.
- **Suggested fix:** Start the clock after the first write statement returns (wrap `execute`, or compare
  `total_changes`). Add `VACUUM`/`ANALYZE` to the tracked words, and log the holder of the writer turn
  (`WRITER.status()`) alongside.

### DB-006 · Medium · CONFIRMED (log + reproduction + measurement) — A background job "yields" only to higher priorities: one rollup run blocks every other background writer for its whole duration

- **Location:**
  - `core/goldintel/services.py:193-205` (`refresh_rollups`: one `background("rollups")` around the whole loop)
  - `core/goldintel/writer.py:135-155` (`handoff` returns False unless the first waiter has a *higher* priority,
    line 144)
- **Reproduction:**
  - `work/dbperf/repro_writer_starve.py` (`repro_writer_starve.out`). A 10 s job in 0.25 s slices calls `handoff()`
    after each slice; a BACKGROUND writer arriving 0.3 s later waits `9.7` s.
  - Measured on the dv2 copy (`work/dbperf/bench_rollups.py`): `refresh_rollups` over the 4 newest batches covered
    82,890 cells in 14.8 s, all in one turn (`turns_background: 1`) with 462 commits.
- **Evidence (server.log):**
  ```
  16:37:59 write turn of rollups held 144.9s
  16:37:59 snapshot pairing waited 151.1s for its write turn
  16:38:08 rekey variants waited 157.6s … blizzard_api snapshot waited 150.6s
  16:40:59 write turn of rollups held 115.0s → rekey variants waited 115.0s, calibration: evidence waited 115.3s
  16:46:51 write turn of rollups held 102.0s → rekey variants: daily prices waited 102.0s
  ```
  - Between 16:29 and 16:50 there were 42 "waited" lines totalling 1,499.5 s.
- **Expected:** Background jobs write "in slices" so that others get a turn between them (writer.py:14-16).
- **Actual:**
  - Slices yield only to USER/JOB waiters. Equal-priority writers queue behind the whole run.
  - That includes new Blizzard snapshots: the turn is held for 2.5 minutes, so the dashboard's data is that much
    older and the post-commit pairing piles up.
- **Impact:** This is the root of the "waited 102 s / 151 s" lines. Data freshness suffers, and imports are delayed
  minutes behind rollups that could have been interleaved.
- **Suggested fix:** In `handoff`, also yield to equal-priority waiters after N seconds of holding (round-robin), or
  take one turn per slice in `refresh_rollups`.

### DB-007 · Medium · CONFIRMED mechanism / POTENTIAL trigger — A table rebuild checks foreign keys across the whole database: one unrelated orphan row makes the migration fail on every start

- **Location:** `core/goldintel/db/repository.py:445-447` (`PRAGMA foreign_key_check` with no table argument, inside
  `_rebuild_table`). It is used by migration 8 (`:55-65`) and by the v5/v7 rebuilds (`:260-265`).
- **Reproduction:**
  - `work/dbperf/repro_fkcheck_migration.py` (`repro_fkcheck_migration.out`). A pre-migration-8 database plus one
    orphan `ingest_rejection` row (its batch no longer exists):
    ```
    start 1: IntegrityError: rebuild of character would break 1 reference(s)
    start 2: IntegrityError: rebuild of character would break 1 reference(s)
    ```
- **Expected:** The rebuild verifies only the references *to and from the rebuilt table*.
- **Actual:**
  - Any orphan anywhere aborts it. `SQLiteRepository()` raises on every open, so the app can't use its database at all.
  - The message names the wrong table. The recovery page (recovery.py) is not offered, because `startup_check` passes.
- **Trigger:** Orphans can't be created through normal app connections (FKs are on). They can come from rows written
  with FKs off: older versions, the CLI, manual edits, `_rebuild_table`'s own FK-off window, or tools such as
  `make_perf_db`. dv2 has none. → POTENTIAL.
- **Impact:** A total outage at an upgrade, with no way out in the UI.
- **Suggested fix:** Use `PRAGMA foreign_key_check(<table>)` for the rebuilt table and for each table that references
  it, or only log orphans that already existed.

### DB-008 · Info · CONFIRMED (code + log) — A Blizzard snapshot's write turn includes the whole 176k-row insert, and the start-up and post-commit queue add their own long turns

This is listed as the context for DB-006 and is measured in PERF-012. The single `write_batch` transaction
(repository.py:576-621) is one turn:

- Measured: 176,363 listings in 2.7 s on the dv2 copy.
- Real log: `write turn of blizzard_api snapshot held 40.3s` (16:31:47) and 34.4 s (16:33:11).
- User saves wait at most one slice, but a single statement is one slice.
- Classification note: this is a design trade-off (one transaction per snapshot keeps imports atomic, GI-011), so it is
  recorded rather than counted as a defect.
- Suggested fix: keep it atomic, but make the post-import pairing and rollups (DB-006) yield, so the 40 s insert is the
  only long turn. Alternatively, accept the trade-off and document it.

### DB-009 · Low · HIGH CONFIDENCE (code) — The prune window's lower bound can leave old raw batches behind for good

- **Location:** `core/goldintel/maintenance.py:59-70`.
- **Actual:**
  - Old raw rows are deleted only in `[pruned_until − 1 day − 21 days, cutoff)`.
  - A batch imported later with an older `observed_at` is never deleted: an old SavedVariables scan, a data-repo
    snapshot published late, or a restore of an older backup followed by a re-import.
  - The same applies to rows that fall out of the window when `GOLDINTEL_RAW_RETENTION_DAYS` is lowered: the lower
    bound uses the new value.
  - The Blizzard pass uses the 21-day `keep_days` for its lower bound as well.
- **Expected:** "Raw listings older than RETENTION_DAYS (default 21) are deleted" (module docstring).
- **Impact:** Slow unbounded growth of raw rows. It only shrinks with a forced prune that has no lower bound, and
  there is none.
- **Suggested fix:** Run a weekly unbounded pass (`observed_at < cutoff`) through the batch index. It is cheap,
  because it touches `ingest_batch` only.

### DB-010 · Low · CONFIRMED (code + UI code) — A pre-migration backup skipped for low disk: the migration goes ahead, and the only UI trace is overwritten by the next backup

- **Location:** `backup.py:156-163, 251-285`; `repository.py:240-245`; `web/app.js:3415`.
- **Actual:**
  - `create_backup` logs `WARNING backup (pre-migrate) skipped: not enough free disk…` and writes
    `status.last = {state: skipped, reason: low_disk}`. `before_migrate` returns, and `migrate()` continues
    (rebuilds included).
  - The only UI signal is the "Last backup skipped" flag on Settings → Backups. It shows `last`, which the next
    successful daily or manual backup replaces. There is no dashboard banner and no `/api/status` flag.
  - The rekey reason `rekey-variants` has no label in the card's `REASON` map, so it appears as the raw text.
- **Answer to the brief:** It is logged, but not surfaced in a way the user would notice, and nothing asks before
  migrating unprotected.
- **Impact:** A schema change runs without a restore point, unnoticed. With DB-001 and DB-002 filling the disk, this
  becomes more likely.
- **Suggested fix:** Keep a sticky `status.last_skipped_pre_migrate` until a later successful backup, surface it in
  `/api/status`, and defer the non-additive rebuild steps while it is set.

### DB-011 · Low · CONFIRMED (reproduction) — DDL outside schema.sql, run from read and import paths, invalidates the "already migrated" stamp

- **Location:**
  - `core/goldintel/flipping/scorecard.py:53-60` (`CREATE TABLE signal_tag`, called from `evaluate`, line 373, during
    a GET)
  - `core/goldintel/market/deposits.py:43-60` (`auction_deposit`)
  - `maintenance.py:137-145` (the first `ANALYZE` creates `sqlite_stat1`)
- **Reproduction:**
  - `work/dbperf/repro_stamp.py` (`repro_stamp.out`). After `analyze` the schema version goes 109→110 and the stamp is
    no longer current; the next process logs `['migrate()', 'create_backup:pre-migrate']`.
  - After an index change, the next process runs `migrate()` again.
  - A second `ANALYZE` doesn't bump the cookie (`repro_optimize.out`), so the effect is once per new table or index.
- **Actual:**
  - These create tables or indexes the migration doesn't know about. They take the write lock outside the writer queue
    (from a GET request, in the scorecard's case) and change `PRAGMA schema_version`.
  - The next new process (the datafile child, the warm child, a restart) therefore runs the full `migrate()` under the
    write lock, and with DB-001 also takes a full backup.
- **Impact:** One-off write-lock waits in child processes and an unplanned multi-GB backup.
- **Suggested fix:** Move `signal_tag` and `auction_deposit` into schema.sql. Re-stamp after `analyze()`, as
  `ensure_batch_ref_index` already does (repository.py:395-396).

### DB-012 · Low · HIGH CONFIDENCE (code) — Leveling's "have" counts every character's bags and bank even when one character is selected

- **Location:** `core/goldintel/services.py:2300-2309`.
- **Actual:**
  - The `if character_id:` guard runs a query with no `character_id` filter, so `have` includes alts' holdings.
  - The crafting budget's equivalent filters (`(? IS NULL OR s.character_id=?)`, services.py:1897-1902).
- **Expected:** What the selected leveller holds, or else labelled "across characters".
- **Impact:** The leveling shopping list under-buys materials that sit on another character, and that need mailing
  first.
- **Suggested fix:** Add `WHERE s.character_id=?`, or show per-character "have" like the crafting budget's `held_by`.

### DB-013 · Low · HIGH CONFIDENCE (code) — Holdings grouped by character *name*: same-named characters on two realms merge

- **Location:**
  - `core/goldintel/companion/datafile.py:766-772` (`mail_plan`: `GROUP BY c.name, s.item_id`; the plan's crafter is
    a name)
  - `services.py:1896-1903` (`held_by` keyed by name)
- **Actual:**
  - Since GI-030, characters are unique by (name, region, realm), and two "Grukk"s can exist. The mail plan and
    `held_by` add their bags together.
  - The in-game "mail materials" plan then subtracts the wrong character's stock.
- **Suggested fix:** Group by `character_id` and carry the realm in the plan.

### DB-014 · Low · POTENTIAL (code) — The duplicate-batch check runs outside the write turn

- **Location:** `core/goldintel/ingest/service.py:62-66` (`batch_exists`) versus `:98-103` (the write in the turn).
- **Actual:**
  - Two importers of the same payload can both pass `batch_exists`: autowatch plus a manual upload, or two hub cycles.
  - The second then fails on `UNIQUE(content_sha256)` with `IntegrityError` instead of returning "duplicate".
  - Callers treat that as an import error.
- **Suggested fix:** Re-check inside the turn, or catch the IntegrityError on `content_sha256` as a duplicate.

### DB-015 · Low · CONFIRMED (code) — Multi-statement user writes committed piecemeal, and one handler writes without the write lock

- **Location:**
  - `api/server.py:880-886`: `set_setting` commits the override, then `UPDATE recipe` commits separately.
  - `api/server.py:1802-1806`: `hub.repo`, `hub.imported` and `hub.items_sha` are three commits.
  - `api/server.py:1318-1325`: `test_notify` inserts into `deal_alert` with no `write_lock` / `user_write`.
- **Impact:** A failure between the commits leaves a half-applied change: for example a new repo with the old
  `hub.imported` list, so files with the same sha aren't re-imported. A test notification can also hit "database is
  locked" behind a background turn.
- **Suggested fix:** Use `set_settings_atomic` (userwrite.py) or one `user_write` per handler.

### DB-016 · Info · CONFIRMED (code) — Tables that grow without bound

| Table | Growth | Where |
|---|---|---|
| `inventory_snapshot` | One full snapshot per login/logout/reload/bank visit per character; never pruned (only an *emptied* location is cleared) | importer.py:918-926 → **PERF-001** (quadratic queries) |
| `ingest_batch`, `ingest_rejection` | Never pruned. auctionhouse.fyi creates one batch per item (up to 300 per run, hourly or daily) | community.py:73-77; maintenance.py prunes raw rows only |
| `supply_flow_batch` | One row per Blizzard batch, never pruned | market/flow.py:110-113 |
| `deal_alert`, `data_quality_issue` (rows with `day IS NULL`), `signal_tag`, `advisor_message` | Append-only | alerts.py, repository.py:691, scorecard.py |
| `user_setting` JSON lists | Bounded: `hub.imported` and `hub.history_done` are intersected with the manifest (hub.py:131, 288) | no defect |

### DB-017 · Info — Query plans of the hot statements (dv2 copy, old layout)

Run with `work/dbperf/eqp.py --run`:

- **Index searches (good).** These use `ix_obs_item_time` and run in under 1 ms:
  - `latest_snapshot_time`, `observations()`, `snapshots_24h`, `newer_complete_scan_without_item`
  - `cheapest_listing_age`, the item-detail groups, and the rekey's per-key `DISTINCT day`
- **Full scans on big tables:**
  - `refresh_rollups(since=…)`: `SCAN … COVERING INDEX ix_obs_item_time` over 5.4 M rows, 3.49 s. Only used by the
    CLI `rollup`/`refresh` commands (cli.py:128, 146).
  - rekey `_old_pairs` LIKE `'%|bz:%;%28=%'`: full covering scan, 0.75 s. One-off.
  - Prune `DELETE FROM demand2_daily WHERE day<?` and `supply_flow_daily`: SCAN, because no index leads with `day`.
    Hourly. 621k rows on dv2.
  - The hub catalog swap's `IN (SELECT DISTINCT CAST(item_key AS INTEGER) FROM price_daily)`: a full scan of
    `price_daily` *inside* the catalog write transaction, 0.13 s.
- **Range scans:**
  - `backfill.candidates`: `SEARCH o USING INDEX ix_obs_item_time (market_id=?)`, which reads every raw row of the
    market, then a temp B-tree for GROUP BY and ORDER BY. **1.74 s per market per backfill run.**
  - `item_detail held` and `intel._held` on `inventory_snapshot`: SCAN plus a correlated subquery → PERF-001.
- **Batch probes on the old layout:**
  - `calibration` (`batch_id=? AND auction_ref IN (…)`) uses `ix_obs_batch` (the whole batch), 0.026 s per probe.
    KNOWN GI-019; fixed once `ensure_batch_ref_index` has run at start.
- **No join duplicates rows.** The `latest snapshot` joins
  (`JOIN (SELECT character_id, location, MAX(observed_at)) … ON … AND m.t=s.observed_at`) are correct. The ledger
  balance joins use the PK. The `merge_house` duplicate-delete join is keyed by (source, observed_at, auction_ref),
  which matches the old UNIQUE constraint.

---

## KNOWN / already reported (not re-reported)

- **Old-layout `(batch_id, auction_ref)` probes.** GI-019. Fixed on main by `ensure_batch_ref_index` at start and the
  Compact rebuild.
- **Rebuilds in autocommit.** GI-089. Fixed by the one-transaction `_rebuild_table` and `_recover_rebuilds`.
  Test `test_interrupted_rebuild_is_recovered` passes.
- **Every request re-running migrate.** GI-021 / DB-002 of the prior audit. Fixed by the `user_version` stamp. New
  side effects are in DB-001 and DB-011.
- **Numbered migrations and a backup before them.** GI-022 / GI-020. Present, with the defects DB-001, DB-002 and
  DB-010.
- **Writer queue introduced.** GI-017 / P4-01. Remaining gaps are DB-004 and DB-006.
- **Owned-auction unit price divided twice; My auctions doubled rows.** KNOWN-IN-FLIGHT (not examined).

## Appendix — per-file inspection register

| File | Status | Findings |
|---|---|---|
| core/goldintel/db/repository.py | inspected (all 702 lines) | DB-001 (MIGRATIONS repr), DB-005, DB-007, DB-008, DB-011 |
| core/goldintel/db/app_repo.py | inspected | DB-004 (set_setting outside the queue), DB-016 |
| core/goldintel/db/schema.sql | inspected (tables, keys, indexes, FKs) | DB-011 (tables missing from it), DB-016, DB-017 |
| core/goldintel/writer.py | inspected | DB-006, DB-004 (ungated path) |
| core/goldintel/backup.py | inspected | DB-001, DB-002, DB-010 |
| core/goldintel/recovery.py | inspected (flow; HTML not reviewed for security) | DB-007 (no recovery offered for a migration error) |
| core/goldintel/maintenance.py | inspected | DB-004, DB-009, DB-011, PERF-006 |
| core/goldintel/userwrite.py | inspected | no defect (retry and turn logic correct) |
| core/goldintel/shutdown.py | inspected | no defect |
| core/goldintel/supervisor.py | partially (backoff/wait paths) | none |
| core/goldintel/ingest/service.py | inspected (persist path) | DB-014, DB-008 |
| core/goldintel/ingest/variants.py | inspected | DB-002, DB-003 |
| core/goldintel/services.py | partially: every SQL statement, the memo, rollups, crafting/leveling holdings | DB-006, DB-012, DB-013, PERF-002/005/007/009 |
| core/goldintel/api/server.py | partially: App cache/dispatch/transactions, workers, every handler that writes, sync loops | DB-002, DB-004, DB-015, PERF-008 |
| core/goldintel/api/warmproc.py | inspected | PERF-004 |
| core/goldintel/companion/datafile.py | inspected (build, worker, cache, mail_plan) | DB-013, PERF-003 |
| core/goldintel/companion/autowatch.py | inspected | PERF-011 |
| core/goldintel/companion/importer.py | partially (inventory, owned auctions, transaction boundaries) | DB-016, PERF-001 |
| core/goldintel/companion/ingame/{intel,auctions,deals,crafting}.py | SQL statements inspected; intel.py fully | PERF-001 |
| core/goldintel/sources/house_match.py | inspected | DB-004 (merge outside the queue) |
| core/goldintel/sources/hub.py | partially (sync, catalog swap, settings bounding) | DB-004, DB-017 |
| core/goldintel/sources/backfill.py, sources/community.py | inspected (ahfyi paths) | DB-004, DB-016, PERF-009, DB-017 |
| core/goldintel/market/{history,hours,flow,demand,calibration,history_match,analysis,deposits}.py | SQL statements inspected | DB-011, DB-017 |
| core/goldintel/flipping/scorecard.py | SQL and DDL inspected | DB-011 |
| core/goldintel/{inventory_health,ledger/ledger,crafting/tracker,flipping/tracker,gear/upgrades}.py | SQL statements inspected | none beyond PERF-001 |
| core/goldintel/cli.py | SQL statements inspected | DB-017 (full-scan rollup, CLI only) |
| core/tests/test_migrations.py, test_backup.py, test_retention_integrity.py | read and run | — |
| core/goldintel/{advisor,guides,gear(other),farming,events,alerts}.py | excluded beyond grepping their SQL for writes: belongs to other agents; no DDL or bulk write found | — |
| web/app.js | only the Backups card (3401-3435) | DB-010 |

Scratch and repro files: `work/dbperf/*.py`, with outputs in `*.out` and `rekey.log`. Every database copy was
deleted. Note: `__pycache__` folders (git-ignored) exist under `src/`, written by the test runs of several agents. My
runs used `PYTHONDONTWRITEBYTECODE=1`, except one `python3 -I tools/make_perf_db.py` run.

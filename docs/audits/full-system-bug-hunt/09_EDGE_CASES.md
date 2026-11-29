# 09 — Advanced edge cases, hidden failures and regression risk (second-level pass)

Agent: edge. Snapshot: `/home/claude/bughunt/src` (main @ f739b56), read-only. Port: 8879 only.
Scratch, scripts and outputs are in `/home/claude/bughunt/work/edge/` (`py/`, `lua/`). Every result quoted below comes from
a script in that folder that I ran. Where I did not run something, the entry says "code analysis" or "not run".
All synthetic databases, the 6 MB tmpfs and the single `/tmp/dv2.db` copy were deleted at the end. No file under `src/`
was written: I checked by mtime after the runs, and Python ran with `PYTHONDONTWRITEBYTECODE` / `sys.dont_write_bytecode`.

Inputs. I read the first-level reports 01, 02a, 02b, 03, 04, 05, 07 and 11. 06 (DB) and 08 (performance) were not
written when I finished, so I left DB locking and query performance alone. I avoided repeating first-level findings.
Where an edge case is the trigger or the amplifier of a first-level defect, the entry cites that ID.

## 0. Summary

| Severity | Count | IDs |
|---|---|---|
| High | 1 | EDGE-001 |
| Medium | 6 | EDGE-002 … EDGE-007 |
| Low | 7 | EDGE-008 … EDGE-014 |
| Info | 3 | EDGE-015 … EDGE-017 |

That is **17 findings**: 16 CONFIRMED (14 by a reproduction I ran, two of them in the mock client; 2 by code
analysis). EDGE-004 has a CONFIRMED mechanism (reproduced) but only POTENTIAL reachability from the shipped addon.

**What makes these hard to notice.** Each one leaves the app looking normal:
- the dashboard still renders;
- the status says "ok" or nothing;
- the game prints its usual "Added…" or "Done. Took …".

The damage builds up quietly. Backups stop or vanish, raw listings are deleted, imports never succeed, or a second
process works on a database that was swapped out under it.

**Top five:**
1. **EDGE-001 (High).** One hourly maintenance run with the computer clock ahead deletes every raw listing. After the
   clock is corrected, maintenance, daily backups and backup rotation stop until the real clock reaches the bad date.
   The pre-migrate backup is then reported "ok (reused)" while pointing at that stale file.
2. **EDGE-002 (Medium).** An interrupted backup (SIGTERM drain, the `execv` restart after every update, kill or power
   loss) leaves a `.partial` file as big as the database. Nothing ever lists or deletes it. The user's log shows a
   near miss (a 4.5 GB backup finished 0.6 s after SIGTERM) and 18 update restarts in one day.
3. **EDGE-004 (Medium).** In a fuzz of 73 malformed-field shapes, **30 abort the whole import every cycle**. No ack is
   written, so the addon keeps everything. Together with the dead Bounds trimming (INT-009), the SavedVariables then grow
   without limit. SEC-003 covers only the numeric subset.
4. **EDGE-005 (Medium).** A second `cli serve` applies a pending restore **before** it checks for a running server. The
   database is swapped under the live process. In the repro, per-request connections write to the restored file while
   long-lived ones keep the renamed file.
5. **EDGE-007 (Medium).** The documented "run without installing" path (`start-mac.command`) imports through the legacy
   `cli watch` loop. That loop exits on the first half-written save, and from then on nothing is imported. It also
   watches only the newest account.

## 1. Defect chains (first-level IDs that combine)

| Chain | Participating IDs | What happens end to end |
|---|---|---|
| C1 Disk is consumed by backups | APP-002, APP-007, EDGE-002, EDGE-003 | APP-002 and APP-007 trigger full multi-GB backups at starts and update restarts. Any interruption leaves a `.partial` of the same size that nothing deletes (EDGE-002). The free-space check then starts skipping backups (`low_disk`). If the disk does run out mid-copy, rotation has already deleted the oldest backup (EDGE-003). The visible symptom is only "backup skipped: not enough free disk" in Settings. |
| C2 Poison record | EDGE-004, SEC-003, INT-009, GI-008 | One malformed field in a non-scan section rolls back the whole import, so no ack is written. The addon prunes nothing and keeps re-exporting the same record, and Bounds trimming is dead (INT-009). The SavedVariables grow and /reload slows down, while no sales, mail or scans reach the app. The in-game receipt does say "import failed, nothing stored". There is no app-side UI to drop the bad record. |
| C3 Wrong clock | EDGE-001, EDGE-008, APP-002 | A future "now" deletes raw listings and stalls maintenance and backups (EDGE-001). A future record time freezes inventory, own auctions and gear (EDGE-008). A future backup is treated as a fresh pre-migrate backup, so a migration runs without a real backup (EDGE-001 part 4). |
| C4 Silent cart loss in game | INT-001, INT-003, EDGE-009 | The game says "Added … to your cart". The line can then vanish without any in-game message: the dashboard saves its stale list (INT-001), the app refuses a full cart (EDGE-009), or bought counters are wiped while the data file is unusable (INT-003). |
| C5 Two processes, one database | APP-018, APP-019, EDGE-005, EDGE-006, EDGE-007 | A second start path (start-mac.command, a manual `cli serve`, `python -m …server`, the Mac launcher racing the LaunchAgent) gets past a racy pidfile check (EDGE-006). Before that check it may apply a pending restore (EDGE-005). |
| C6 Hour-of-day disagreement | INT-017, EDGE-011 | The in-game Intel tab and the dashboard compute "best hour" with different zone rules (EDGE-011). Build-side warnings never reach the server log (INT-017), so nobody sees it. |

## 2. Findings

### EDGE-001 · High · CONFIRMED (reproduction) — A computer clock that runs ahead deletes all raw listings, then stops maintenance, daily backups and rotation until the real clock reaches that date
- **Location:**
  - `core/goldintel/maintenance.py:55-75`: `now = now_ms()`; `cutoff = now - 21 d`; the skip test `now - last.at < EVERY_MS` (line 57); `pruned_until = now`.
  - `core/goldintel/backup.py:219-229` (`maybe_daily`).
  - `backup.py:98` (newest-first sort by the name's time).
  - `backup.py:154` (rotation).
  - `backup.py:275-276` (`before_migrate` "reused").
- **Reproduction:** `python3 work/edge/py/e05_clock_jump.py` → `e05.out`:
  ```
  raw listings before: 6
  1) normal run: removed_old 0 … left: 6
  2) clock +1 year: {'removed_old': 6} left: 0
  3) clock corrected, 2 h later: maintenance state 'at' = 1827439940696 (future) -> SKIPPED (thinks it ran less than an hour ago)
  4) 40 days later (raw rows older than 21 days should go): SKIPPED left: 3
  5) maybe_daily after correction: None (None = no backup made)
     before_migrate would treat it as fresh (< 600 s): True
  6) after 6 manual backups with keep=3, kept: ['20271128-221220-daily.db', '20261128-222220-manual.db', '20261128-222220-manual-2.db']
  ```
- **Expected:** a "now" far ahead of the newest data, or behind the last recorded run, is treated as suspect. Retention
  never deletes newer data than the last run kept.
- **Actual:**
  1. Every raw observation inside the look-back window is deleted in one run.
  2. Once the clock is corrected, `now - at` is negative, so the hourly maintenance returns early until the wall clock
     passes the bad date. That stops retention (unbounded growth), ANALYZE and the daily backup, which `maybe_daily`
     also skips because the "newest" backup is in the future.
  3. The future-dated backup sorts first forever, so rotation deletes the real backups around it.
  4. `before_migrate` reports `{"state": "ok", "reused": True}` for that stale file. This is a false success: a schema
     migration then runs without a fresh backup.
- **Impact:** irreversible loss of raw listings. `price_daily` survives, but demand pairing, re-rollups and history
  matching need the raw rows. The backup safety net silently disappears for as long as the clock was wrong, which could
  be months. Nothing in the UI says so.
- **Trigger:** a wrong system date for one hourly run: a dead clock battery, manual date changes for game reasons, or a
  VM or container with a bad clock. NTP normally prevents it, so it is rare, but the effects are silent and lasting.
- **Suggested fix:** clamp `now` to at most `max(last.at, newest observed_at) + a few days`, and treat `last.at > now`
  as "run now". Ignore backups dated in the future for rotation, `maybe_daily` and `before_migrate`.

### EDGE-002 · Medium · CONFIRMED (reproduction + evidence) — An interrupted backup leaves a database-sized `.partial` file that is never listed or removed; shutdown and update restarts do not wait for a running backup
- **Location:**
  - `backup.py:177-180`: the copy is written to `<name>.partial`, and only that same name is unlinked before the next try.
  - `backup.py:60-79` (`list_backups` matches `.db$` only).
  - `shutdown.py:19-30`: `drain` waits for requests and the writer holder, not for `backup.busy()`.
  - `appupdate.py:524-529`: `restart_in_place` calls `os.execv` after 1 s with no drain at all. It is used after every
    update (`server.py:1898`) and every restore request (`server.py:1590`).
- **Reproduction:** `python3 work/edge/py/e07_backup_interrupt.py` → `e07.out`. It uses a 246 MB DB, sends SIGKILL during
  `VACUUM INTO`, waits 1 s and runs the next backup:
  ```
  after kill -9: [('bk-…-222451-daily.db.partial', 55), ('bk-…-222451-daily.db.partial-journal', 0)]
  next backup: ok | files now: ['bk-…-222451-daily.db.partial', 'bk-…-222451-daily.db.partial-journal', 'bk-…-222452-daily.db', 'status.json']
  listed backups: ['bk-…-222452-daily.db'] | status() shows partials? False
  ```
- **Evidence (user log):**
  - `server.log` 18122-18133: `backup (rekey-variants): writing …` at 16:29:25, then `signal 15: finishing work in
    progress (up to 20 s)` at 16:30:25.772, then the 4,591 MB backup finished at 16:30:26.340. That is a 0.6 s margin.
    Had it run 21 s longer, a 4.5 GB `.partial` would have been left behind.
  - The same log has 18 `updated … ; restarting` lines (execv restarts) on 2026-11-28.
- **Expected:** shutdown and restart wait for, or cancel, a running backup and delete its partial. Leftover `*.partial`
  files are removed at the next start or backup.
- **Actual:** a partial as large as the DB stays in `<db>-backups/` for good. It is invisible in Settings → Backups.
- **Impact:** disk use grows by up to one DB size per interruption (4.5 GB on the user's DB). This feeds C1: later
  backups are skipped as `low_disk`.
- **Suggested fix:** delete `*.partial` and `*.partial-journal` in `create_backup` and at start-up. Make `drain` wait
  for, or interrupt, `backup._LOCK`, and route `restart_in_place` through the same drain.

### EDGE-003 · Medium · CONFIRMED (reproduction with fault injection) — Rotation deletes the oldest backup before the new copy exists; a failed copy leaves fewer backups (none with keep = 1)
- **Location:** `backup.py:154-169` deletes `drop` first and then runs `VACUUM INTO` at line 180. The error path at
  lines 196-205 only removes the partial.
- **Reproduction:** `e07_backup_interrupt.py`, part 2, on a 6 MB tmpfs. A DB of 3 MB has one backup, keep = 1. The
  free-space estimate is forced to pass, simulating another program filling the disk after the check:
  ```
  ENOSPC test: first backup: ok gi-…-222452-daily.db
    another program fills the disk; free kB: 598
  backup (daily) failed: database or disk is full
    second backup: error None database or disk is full
    backups left: []
  ```
- **Expected:** the old backup is removed only after the new one is complete. On failure the set is unchanged.
- **Actual:** the oldest backup is lost every time a backup fails after the space check: ENOSPC from concurrent growth,
  kill, I/O error, or an unreadable copy. With the default keep = 5 you lose one of the five. With keep = 1 you lose all.
- **Impact:** the backup set shrinks exactly when the disk is under pressure (C1).
- **Suggested fix:** write and verify the new copy first, then rotate. If space is short, refuse instead of deleting
  in advance.

### EDGE-004 · Medium · CONFIRMED mechanism, POTENTIAL reachability — One malformed field in any of 12 SavedVariables sections aborts the whole import every cycle (poison record); type guards are inconsistent field by field
- **Location:**
  - `companion/importer.py:168-192`: `_Atomic.section`. Any exception in a non-scan section raises `ImportSectionError`
    and rolls back the whole import.
  - Unguarded fields:
    - `importer.py:338, 505`: `.lower()` on `info.region` and `info.faction`.
    - `importer.py:1063` (`house.lower()`).
    - Names, zones and classes are bound to SQLite without a type check: `upsert_item` at 494, `upsert_character` at
      514, `add_vendor_price` at 570, positions at 593, npc_level at 692, sessions at 785, diagnostics at 806,
      `auction_mail` at 1101.
    - `int()` of values above 2^63 (`OverflowError` is not caught by `_int`).
    - `as_list(db["errors"])` at line 377 runs outside any section.
- **Reproduction:** `python3 work/edge/py/e03_sv_fuzz.py` → `e03.out`. It runs 73 mutations of the test fixture, each on
  its own fresh DB:
  - **30 abort the whole import** with no ack. Examples:
    - `items: name is a table`
    - `char info.region is a number`
    - `char info.faction is true`
    - `recipe reagents 'x'` (TypeError: not a list)
    - `sales house is a number`
    - `vendors name is a table`
    - `positions name is a table`
    - `npcLevels name table`
    - `sessions zone table`
    - `diagnostics results odd`
    - `errors is a string`
    - every `2^70` integer in items, inventory, recipes, crafts, owned, vendors, positions, trainers, drops and sessions
  - **43 are tolerated:** skipped, defaulted or warned. Examples: `items: q is 'x'`, `char info.name is a number`,
    `moneyLog delta 'abc'`, `cartAdd id 'abc'`, `tabReq garbage`, `deposits garbage`.
  - Scan-level problems are isolated (scan skipped and kept in game), as designed. That includes rows with ids `0`,
    `-5` or `2^70`, `t` in ms, `n = 10^6` (64 MB payload cap) and entries given as a string.
- **Expected:** a bad record is skipped and counted (as `_int` already does for many fields), never the whole file.
- **Actual:** the same file is re-exported at every save and fails at every import. In-game the receipt says
  `import failed, nothing stored`. In the app there is no way to drop the record.
- **Reachability:** the shipped addon writes the expected types today. The triggers are:
  - another addon writing the `GoldIntelDB` global;
  - older or newer addon versions with different shapes (version skew: INT-019);
  - "secret" values (Midnight-style) being serialised. How WoW serialises them is UNVERIFIED (in-client check IC-1);
  - hand edits or a corrupt file.
- **Impact:** chain C2. Sync stops completely and the SavedVariables grow until the record is removed by hand.
- **Suggested fix:** validate each record's scalar types in one helper (`_str`, `_int` with the 64-bit range) and skip
  and count bad records. Keep a whole-import rollback only for database errors. Supersedes the numeric fix of SEC-003.

### EDGE-005 · Medium · CONFIRMED (reproduction) — A second `cli serve` applies a pending restore under a running server, before it checks for that server
- **Location:** `core/goldintel/cli.py:152-171`. The order is `guard_on_start` (158), then `apply_pending_restore` (159),
  and only then `other_server` (162). `backup.restore_backup` (`backup.py:398-425`) moves the live DB and its
  `-wal`/`-shm` aside although its docstring says "only when no connection is open".
- **Reproduction:** `work/edge/py/e13_restore_second_instance.sh` → `e13.out`. Server A runs on port 8879. A restore is
  requested, as the Windows build does: "restart: manual, quit and open it again". Then a second `serve` starts:
  ```
  restore: {'state': 'ok', 'restored': 'rs-…-manual.db', 'kept_old_as': 'rs.db.before-restore-…'}
  Gold Intel is already running for this database (process 11478); not starting a second copy.
  files now: rs.db  rs.db.before-restore-…  …-shm  …-wal  rs.db.pid
  ```
  Server A keeps running. Its per-request connections open the path, so they now read and write the restored file
  (`rs.db -> cart keys: ['after1']`). Its long-lived connections (workers, writer) still hold the renamed inode and
  its WAL.
- **Expected:** a restore or update guard runs only in the process that will own the database: after the
  single-instance check, or under a lock file.
- **Actual:** the database is swapped under a live server, and the second process then exits with code 0.
- **Impact:** split brain. Writes from long-lived connections go to the file kept "before restore". The restore also
  happens at an unexpected time (when some other start path runs, not when the user restarts the app).
  `guard_on_start` has the same order problem: a second start counts a "boot" of a pending update and can roll back
  files under the running server once `MAX_BOOTS` is exceeded (code analysis, not run).
- **Suggested fix:** run `other_server()` first, take an exclusive lock (`fcntl.flock` on the pidfile) before any guard,
  and keep it for the life of the process.

### EDGE-006 · Medium · CONFIRMED (reproduction) — The one-server-per-database check is a check-then-act race; the loser overwrites the pidfile and crashes, so later starts are no longer detected
- **Location:**
  - `cli.py:162-171`: `other_server`, then `startup_check` (a `PRAGMA quick_check` of up to 10 s), then `claim_pidfile`.
  - `cli.py:222-229`: an unconditional write, no `O_EXCL` or lock.
  - `api/server.py:2079-2080`: `App(db_path)`, which migrates and may back up, is built before the socket is bound.
- **Reproduction:** `work/edge/py/e10b_two_instances_bigdb.sh` → `e10b.out`, `e10b_A.out`, `e10b_B.out`. Two starts on
  one 619 MB DB at the same moment:
  ```
  A pid 11290 alive: no   B pid 11291 alive: yes
  pidfile says: 11290                      <- the dead one
  A: OSError: [Errno 98] Address already in use
  third start while the server runs: … OSError: [Errno 98] Address already in use   (not "already running")
  ```
  With a small DB (`e10_two_instances.sh`) the window is too short and the check works.
- **Expected:** exactly one process passes the check, atomically. The loser never touches the pidfile or the database.
- **Actual:** both pass. The loser records its own pid, builds `App` (migrations and pre-migrate backup, APP-002) and
  crashes on `bind`. Every later start, for example launchd's `KeepAlive` every 10 s, repeats this with a traceback,
  because the pidfile names a dead process. On another port (`PORT`, hosted mode) both servers run on one DB.
- **Impact:** chain C5. Duplicate workers, a restart loop with tracebacks, and full backups per attempt (APP-002).
  `_alive_goldintel` always returns False on Windows (`cli.py:194`), where the check is the launcher's job.
- **Suggested fix:** `flock` the pidfile for the process lifetime (or `O_CREAT|O_EXCL` with a stale-lock check), and
  bind the socket before building `App`.

### EDGE-007 · Medium · CONFIRMED (reproduction) — `start-mac.command`'s importer (legacy `cli watch`) dies on the first half-written or bad save; nothing is imported afterwards
- **Location:**
  - `start-mac.command:144-153`: `serve` without `--watch`, plus a separate `cli watch "$SV"`.
  - `companion/importer.py:1189-1219` (`watch`): only `FileNotFoundError` is caught. There is no stable-size check (only
    `sleep(1.0)`), and only the newest account file is watched (`start-mac.command:99-101`).
  - Documented in `docs/INSTALLATION.md:53` ("Without installing").
- **Reproduction:** `python3 work/edge/py/e06_legacy_watch.py` → `e06.out`. The SV is half-written, then completed
  2.5 s later:
  ```
  watch process alive after WoW finished writing: False exit code: 1
  goldintel.companion.svparser.SVParseError: line 146: unterminated table
  imports stored: 0 characters
  ```
- **Expected:** the same behaviour as `AutoWatcher`: retry on a partial file, record errors, watch every account.
- **Actual:** the watcher process ends. The dashboard keeps running, so the only sign is a traceback in the Terminal
  window. Every later logout or reload is ignored. A second WoW account is never imported (GI-067 regression on this path).
- **Impact:** a silent, total stop of addon → app sync for users of this path. It is a duplicate, older implementation of
  the same feature (regression risk §4).
- **Suggested fix:** start `serve --watch` (AutoWatcher) from `start-mac.command` and remove or retire `cli watch`. At
  minimum, catch everything in the loop and log it.

### EDGE-008 · Low · CONFIRMED (reproduction) — A single future-dated state record (inventory, own auctions, gear) freezes that state permanently: every later correct save is "older" and ignored
- **Location:** `importer.py:912-920` (inventory, `inventory.seen`), `937-945` (own auctions), `1026-1029` and
  `1050-1053` (gear and talents). There is no upper bound, while scans are rejected beyond the file's `savedAt + 5 min`
  (`ingest/service.py:87-88`), and `apply_requests` clamps to now + 1 day (`ingame/auctions.py:265`).
- **Reproduction:** `python3 work/edge/py/e04_future_state.py` → `e04.out`:
  ```
  save 2 (correct, newer): older_ignored= {'inventory': 1, 'own auctions': 1}
  bags now: [{'item_id': 9000001, 'quantity': 5, 'observed_at': 14409410000000}, …]
  own auctions now: [{'item_id': 9000001, 'quantity': 5, 'seen_at': 14409410000000}]
  gear slot 1 now: [{'item_id': 9000009, 'observed_at': 14409410000000}]
  ```
- **Expected:** a record time later than the file's own `savedAt` (plus skew) is clamped or rejected, as scans are.
- **Actual:** the bad snapshot stays "latest" forever. Bags, worth, trackers, My auctions and Upgrades show it. Each
  import then reports "older than what is stored", a misleading warning.
- **Impact:** stale state with no recovery path short of editing the DB. It needs a bad stamp (seconds/ms slip, corrupt
  file, a restored WTF from another machine), so it is Low.
- **Suggested fix:** clamp state times to `min(t, savedAt + skew)`, and ignore stored seen-stamps beyond now + 1 day.

### EDGE-009 · Low · CONFIRMED (reproduction + code) — In game "Added … to your cart" while the app refuses the line (cart full); the game later drops it silently
- **Location:**
  - `addon/GoldIntel/AHPanel.lua:249` (the success message), `278-283` (silent removal at PLAYER_LOGIN once the key is in
    `cartDone`).
  - `companion/importer.py:650-653` (refused into `cart.done`), `_write_ack` at `392-401`: the receipt carries a `msg`
    only for failed sections or skipped scans, so warnings are counted (`w`) but never worded.
  - `Data.lua:635-645`: the receipt is printed only when `skipped > 0` or `ok == 0`.
- **Reproduction:** `python3 work/edge/py/e12_cart_full_and_dst.py` → `e12.out`:
  ```
  import ok, warnings: ['cart full (100 lines): 1 item(s) added in game were not added']
  app cart lines: 100 | in-game key in cart.done: True
  data file cartDone: ['g17950100009000002']
  receipt for the game: {… 'ok': 1, … 'w': 1}           <- no msg: the game shows nothing
  ```
- **Expected:** the game tells you the line was refused (or the addon refuses up front at 100 lines).
- **Actual:** it is a false success. The planned buy disappears from both sides with no notice in game (chain C4).
- **Suggested fix:** put the cart warning into `receipt.msg` (or a `cartRefused` list) and print it at login. Mirror
  `MAX_CART` in `ns.cartAddLocal`.

### EDGE-010 · Low · CONFIRMED (reproduction) — In-game request answers (`tabReq` → `done`) are one list for all WoW accounts and only the newest 100 are exported; another account's requests stay queued and are re-applied later
- **Location:** `companion/ingame/auctions.py:39-42`: `DONE_KEY` is global, `DONE_EXPORT = 100`, `DONE_KEEP = 300`.
  Line 228 exports the last 100, and line 255 checks `seen` against only 300. `TabAuctions.lua:28, 43, 60-69`: the
  queue is capped at 100 and pruned only by `done`.
- **Reproduction:** `python3 work/edge/py/e14_tabreq_accounts_and_inode.py` → `e14.out`:
  ```
  done keys exported to the game: 100 | of account A's 60: 40 | A's requests that stay queued in game: 20
  A's game re-sends its stale queue after 300 other requests: {'applied': 20, 'skipped': 0} | item 1000 back on the watchlist: True
  ```
- **Impact:**
  - With two WoW accounts, or one account whose answers are outrun by INT-020 (answers arrive only after a full build),
    requests stay "pending" in game.
  - The queue can fill up ("100 changes are waiting … Save now first", forever).
  - An old watch or unwatch is replayed over later dashboard changes.
- **Suggested fix:** key the done list per account (`accountKey`), and export every key the account's current queue holds.

### EDGE-011 · Low · CONFIRMED (reproduction) — Hour-of-day: the in-game Intel profile uses one fixed UTC offset (today's) for the whole 30-day window; the dashboard uses the browser's IANA zone (DST-aware)
- **Location:** `companion/ingame/intel.py:51-56` (`_tz`: `TZ` env, which is unset on macOS, plus
  `time.localtime().tm_gmtoff`) and line 197. Compare `market/hours.py:223-245` (`tz_from` with `ZoneInfo`) and the
  dashboard's `tz` parameter.
- **Reproduction:** `e12_cart_full_and_dst.py` → `18:00 UTC on 2026-10-20 -> dashboard (IANA) local hour: 14 |
  in-game (fixed offset now): 13`.
- **Impact:** after a DST change, the days before it are shifted by 1 h in game only. "Best hour to post" differs
  between game and app (chain C6, regression risk §4).
- **Suggested fix:** pass the IANA zone (`/etc/localtime` link target or `tzlocal`) to the in-game build. Better, let
  the addon map UTC hours itself with `date()`.

### EDGE-012 · Low · CONFIRMED (mock reproduction) — Mail "Collect all" status over-counts gold (and items) when the server answers slower than 0.35 s
- **Location:** `addon/GoldIntel/Extras.lua:123` (`GAP = 0.35`), `153-161`: `M.gold = M.gold + money` before the
  ignored `pcall(TakeInboxMoney, i)`, up to 3 tries per mail. Items are handled the same way at `166-172`.
- **Reproduction:** `python3 work/edge/lua/run.py work/edge/lua/e11_mail_collect_lag.lua`. It uses one 10 g mail, and
  `TakeInboxMoney` takes effect 1 s later:
  `TakeInboxMoney calls: 3 … status text: Done. Took 30g and 0 items.`
- **Impact:** a false success figure (3× the gold). The server-side latency on Forever is UNVERIFIED (IC-3).
- **Suggested fix:** count from `MAIL_INBOX_UPDATE` or the money delta (`GetMoney()` before and after), not per attempt.

### EDGE-013 · Low · CONFIRMED (reproduction) — A failed Windows toast (PowerShell exit ≠ 0) is recorded as sent
- **Location:** `core/goldintel/alerts.py:235-242`. The return code of `runner(...)` is not checked. The macOS
  counterpart is SEC-008.
- **Reproduction:** `python3 work/edge/py/e09_alert_growth.py` → `windows toast exited 1 -> notify() says sent:
  ['windows'] | stored notified = windows`.
- **Note:** an alert that no channel delivered is stored as `notified = ''` and is never retried. The per-alert
  `alerts.active.<key>` settings rows are never deleted (5 after 10 daily evaluations on the sample DB). Both are minor.
- **Suggested fix:** require `returncode == 0` (and `check=True`) before appending a channel.

### EDGE-014 · Low · CONFIRMED (reproduction) — The per-process "already migrated" cache is keyed by inode; a database deleted and re-created at the same path is used without its schema
- **Location:** `core/goldintel/db/repository.py:226-236`. The key is `path:st_ino:st_dev`, and the comment says
  "a re-created file is a new database".
- **Reproduction:** `e14_tabreq_accounts_and_inode.py` → `inode before/after: 966851 966851` /
  `re-created DB in the same process: OperationalError no such table: user_setting`. This first showed up by accident
  in my fuzz harness.
- **Impact:** ext4 and other Linux filesystems reuse freed inodes at once, so this applies to hosted mode (Docker), and
  NTFS file ids can be reused too. Deleting the DB, or a volume reset, while the server runs makes every request fail
  until restart. `start_fresh` and restore keep the old inode alive by renaming, and restore clears the cache, so the
  Mac flows are not affected.
- **Suggested fix:** also key on `st_ctime_ns` or a `PRAGMA application_id`/`user_version` probe, or check that
  `sqlite_master` has tables before trusting the cache.

### EDGE-015 · Info · CONFIRMED (mock) — The addon validates only `v` and `markets` of the data file; one wrong-typed field breaks pages and tooltips
- **Location:**
  - `Data.lua:37-39` (`D.ok`), `Data.lua:74` (`ns.now() - m.t`).
  - `AHPanel.lua:257, 297, 511`.
  - `UI.lua:278`.
  - `Collectors.lua:318` (a C_Timer callback outside pcall, if an older SV holds `recipes` as a non-table).
- **Reproduction:** `python3 work/edge/lua/run.py work/edge/lua/e01_empty_sweep.lua` → `e01.out`:
  - Scenario S4 (odd data-file types) gives 14 failing page or tooltip calls and 51 logged errors.
  - Scenario S5 (odd SV shapes) breaks the window (`Shell.lua:76`) and AH open (`Scanner.lua:23`).
- **Impact:** none today, because the app's writer is the only producer and the real file renders cleanly (INT checks).
  Relevant with INT-014 (non-finite values) and future format changes. Fresh installs (S0-S3) are clean apart from the
  known ADD-501.

### EDGE-016 · Info · CONFIRMED (code analysis) — Ages shown in game mix the game's clock with the computer's
- **Location:** `Data.lua:147-150` (`D.fileAge`: `ns.now()` = `GetServerTime()` minus `GoldIntelData.t` = Mac
  `now_ms()`), `Data.lua:625` (receipt "ago"). Both are clamped at 0.
- **Impact:** if the computer is ahead of the realm's clock by X, prices look X fresher in game (down to "just now").
  If it is behind, the ages are too old. Row ages (`ob`/`ag`) inherit the same offset. Add in-client check IC-4.

### EDGE-017 · Info · CONFIRMED (code analysis) — Interrupted writers leave other orphan files
- **Location:**
  - `companion/datafile.py:547-561`: `mkstemp` `GoldIntelData.lua.*.tmp` in the AddOns folder, and
    `<db>.addondata.json.*.tmp`. The `except` removes them only if Python runs the handler; `kill -9`, power loss and
    `execv` leave them behind.
  - `backup.py:418` (`<db>.restoring`).
  - The data-file child process (`datafile.py:803-821`) survives the parent's `execv` restart and can still swap in
    its file afterwards, racing the new process's own build (extends INT-016).
- **Impact:** clutter, about 0.6 MB per orphan in the AddOns folder; WoW ignores files not in the TOC. There is no fsync
  before `os.replace`, so after a power cut the data file may be empty on some filesystems, and the addon then behaves as
  if no file existed (INT-003 trigger). UNVERIFIED on APFS.

## 3. Scenario matrix (brief bullets → what I did → result)

| # | Scenario | Tested how | Result |
|---|---|---|---|
| 1 | Fresh install: empty DB, no SV, placeholder data file (app) | `e02_fresh_routes.py`: all 74 GET routes in-process | 45 OK, 29 clean 4xx ("no market data yet", missing params), **0** 500s |
| 2 | Fresh install (addon): placeholder, no SV; v=3; empty v=2; empty houses | `e01_empty_sweep.lua` S0-S3: every nav page, the 3 Buy sub-lists, AH, mail and merchant open, tooltips (ids 0, -1, 2^53), logout | No errors except the known ADD-501 (Shell.lua:541 on first open) |
| 3 | Invalid item ids in URLs (0, 2^64, odd variant suffixes, `--5`) and odd query values (negative, huge, nan/inf, `%`, 5,000-char q, bad tz) | `e02b_sample_odd.py`: 2,321 requests on a sample DB | Only `/api/items/99999999999999999999` → 500 OverflowError (APP-009 family, not re-reported) |
| 4 | Unexpected types or values in SV | `e03_sv_fuzz.py`: 73 mutations | 30 abort the whole import (EDGE-004); scan-level problems are isolated |
| 5 | Invalid timestamps: 0, ms vs s, future | `e03` (moneyLog t 0 → skipped with a warning; t in ms → stored in year ~58,000, unguarded; scan t in ms → scan skipped and kept); `e04` | EDGE-008. Ledger rows with ms times are accepted (part of EDGE-008's missing upper bound) |
| 6 | Wrong system time: clock jumps forward, then back | `e05_clock_jump.py` | EDGE-001 |
| 7 | Game clock vs computer clock | code analysis | EDGE-016. The scan import uses the file's clock (GI-023), correctly |
| 8 | Time zone and DST for hour-of-day | `e12` | EDGE-011 |
| 9 | Year 2038 / 2^31 | code analysis: times are ms int64 in SQLite and Lua doubles; `string.format("%x", now)` for `accountKey` on a 32-bit `long` (Windows WoW Lua 5.1) is UNVERIFIED (IC-5) | no defect before 2038 |
| 10 | kill -9 during import | not re-run; covered by the passing `test_import_atomicity` and GI-011 (single transaction) | OK |
| 11 | kill -9 during the data-file write | code analysis (mkstemp + `os.replace`) | EDGE-017 (orphans; no fsync) |
| 12 | kill -9 during migration | not run (dbperf scope; `_recover_rebuilds` GI-089 exists) | — |
| 13 | kill -9 / SIGTERM during backup | `e07` part 1 + `server.log` evidence | EDGE-002 |
| 14 | Disk full during backup | `e07` part 2 (tmpfs, fault-injected estimate) | EDGE-003. The low-disk skip works when the estimate is right (first ENOSPC run: "skipped low_disk") |
| 15 | Disk full during import | code analysis: `sqlite3.OperationalError` → whole import retried, receipt not overwritten (`importer.py:180-181, 312`) | OK |
| 16 | Partially written SV | AutoWatcher: INT-011 (known). Legacy watcher: `e06` | EDGE-007 |
| 17 | Game reload mid-sync / game crash mid-collection | code analysis of ack/prune (`Data.lua:583-614`): prune by `rt` and `tEnd`; a crash writes no SV, so nothing is pruned without being exported | no new defect (a crash loses only unsaved data, by WoW design) |
| 18 | App starts before the addon exports / addon loads before its data exists | code (`autowatch.py:106-109` "waiting"; `find_saved_variables` gives the expected path); S0 | OK |
| 19 | DB temporarily unavailable | code: `autowatch.py:132-141` retries OperationalError. A `DatabaseError` (malformed) is treated as a bad *file* and not retried until WoW writes again (`autowatch.py:142-156`) | noted in §4 |
| 20 | Background job fails | supervisor backoff (read); data-file child failure → in-process rebuild doubles the work (`datafile.py:900-907`) | Info only |
| 21 | Restore while running / second instance | `e13` | EDGE-005 |
| 22 | Two app instances on one DB (PID file) | `e10`, `e10b` | small DB: guard works. 619 MB DB: race, EDGE-006 |
| 23 | Overlapping imports (autowatch + Settings import + legacy watch) | code: `BEGIN IMMEDIATE` serialises; read-modify-write of `sv_ack`, `rollup_pending` and `cart` happens inside the transaction | OK (locking: dbperf) |
| 24 | Cart edits from game and dashboard | INT-001/002 (known); cart full: `e12` | EDGE-009 |
| 25 | Settings changed mid-build | code: `run_once` does a post-build `quick_write`; `BuildMemo` is per build | no new defect |
| 26 | User changes character | code: `GoldIntelCharDB` per character, cart and requests per account | EDGE-010 (accounts) |
| 27 | Multiple characters with surnames ("Jarragar Lodeglimmer") | INT-008 (known); `Scanner.lua:175` compares the AH `owner` with the plain `UnitName` | IC-2 |
| 28 | Multiple WoW accounts | AutoWatcher watches all; legacy watcher only the newest (EDGE-007); request answers shared (EDGE-010) | — |
| 29 | Huge datasets | addon: 5,000 stored scans (S6) render fine; app: a scan row with n = 10^6 → 64 MB payload cap, scan kept in game forever and re-expanded every import (`e03`) | Info |
| 30 | Duplicates | mail identity INT-004/005 (known); cart duplicate keys are not de-duplicated by `save_cart` (`server.py:1683-1696`) | Info |
| 31 | False success sweep | backup "reused" (EDGE-001), cart "Added…" (EDGE-009), mail "Took 30g" (EDGE-012), Windows toast (EDGE-013), restore "ok" under a live server (EDGE-005), "imported" status after a failed post-import job (`autowatch.py:126-131`: the job's OperationalError is reported as state "busy" although the import committed) | see IDs |

## 4. Regression risk: duplicate or diverging implementations of one feature

| Feature | Implementations | Divergence | Ref |
|---|---|---|---|
| Import SavedVariables | `AutoWatcher` (`autowatch.py`), `importer.watch` (`cli watch`, start-mac), Settings import route, `watch --remote` push | Only AutoWatcher handles partial files, multiple accounts and busy DBs | EDGE-007, INT-011 |
| Start the app | `cli serve` (`serve_safely`), `python -m goldintel.api.server` (no guards), `start-mac.command` (no `--watch`) | Safety steps and watching differ | APP-018, EDGE-005/006/007 |
| Single instance | POSIX pidfile (`cli.py`), Windows launcher image check | POSIX is racy; Windows relies on the launcher only | EDGE-006 |
| Time-plausibility guards | Scans: `savedAt + 5 min` (`ingest/service.py:87`). Hub and Blizzard: Mac clock + 5 min. tabReq: now + 1 day. State records, ledger, mail: none | Inconsistent | EDGE-008 |
| Record type guards inside one importer | `_int` on some fields; raw binding of names, zones and house | Inconsistent | EDGE-004 |
| Time zone for hour-of-day | Dashboard IANA (`hours.tz_from`), in-game fixed offset (`intel._tz`) | DST shift | EDGE-011 |
| Medians | Lower weighted vs averaged daily (ENG-012); `datafile.variant_prices` uses `statistics.median` (averaged) | Known | ENG-012 |
| Character name | `importer.py:511-513` "Name Surname" vs `UnitName` in game; `Scanner.lua:175` plain name vs AH owner | Known + IC-2 | INT-008 |
| Cart line defaults | `save_cart` group default "cross" (`server.py:1688`), importer "item" (`importer.py:623`), data file "cross" for a missing group (`datafile.py:509`) | A legacy line with no group goes to the game as a cross buy with no sell house | Info |
| Notification "sent" | mac (SEC-008), windows (EDGE-013), discord (exception = failed, correct) | Exit codes ignored | EDGE-013 |
| "Already migrated" | inode cache vs `_forget_migrated` on restore | Delete or re-create not covered | EDGE-014 |
| Today's merges | unverified houses (`uv`, the installed addon is older: INT-019); BuildMemo (pickled copies, first caller gets the original; no defect found); rebase_ages (only for `shift > 0`: after a clock step back, ages are not reduced, Info); int-key cache restoration (verified by integration; mixed int/digit-string dicts would collapse, none found in the build); catalogue crafting default (route `catalog=1`, `Services.crafting` default False, data file `True` with a catalog filter: consistent where shown); tabReq queue (EDGE-010); quick_write vs full build (INT-016, INT-020, EDGE-017) | — | — |

## 5. In-client checks to add (RELEASE_CHECKLIST)

- **IC-1:** how WoW: Forever serialises a "secret" value or a `math.huge` stored in `GoldIntelDB` (EDGE-004, SEC-003 C-23).
- **IC-2:** for a character with a surname, what `C_AuctionHouse.GetReplicateItemInfo(...)` returns as `owner`:
  "Name" or "Name Surname" (Scanner.lua:175).
- **IC-3:** the delay between `TakeInboxMoney` and the header's money becoming 0 on a busy realm (EDGE-012).
- **IC-4:** compare `GetServerTime()` with the computer clock on the user's Mac. Note the skew next to the "file age"
  line (EDGE-016).
- **IC-5:** `string.format("%x", 2^31 + 1)` in the Forever client (Windows and Mac), for `accountKey` after 2038.

## 6. Reproduction index (`/home/claude/bughunt/work/edge/`)

| Script | Output | Shows |
|---|---|---|
| `lua/run.py`, `lua/harness.lua` | — | Runner (snapshot mock + Lua 5.1 emulation; OnShow fired like WoW) |
| `lua/e01_empty_sweep.lua` | `lua/e01.out` | Scenarios 2, 29 (S6); EDGE-015 |
| `lua/e01b_trace.lua` | (console) | Traceback helper (showed my first harness misuse of `Sh.go(key, sub)`; corrected) |
| `lua/e11_mail_collect_lag.lua` | (console, quoted) | EDGE-012 |
| `py/common.py`, `py/svgen.py` | — | Env switches; SV writer (round-trips through the app's parser) |
| `py/e02_fresh_routes.py` | `py/e02.out` | Scenario 1 |
| `py/e02b_sample_odd.py` | `py/e02b.out` | Scenario 3 |
| `py/e03_sv_fuzz.py` | `py/e03.out` | EDGE-004, scenarios 4, 5, 29 |
| `py/e04_future_state.py` | `py/e04.out` | EDGE-008 |
| `py/e05_clock_jump.py` | `py/e05.out` | EDGE-001 |
| `py/e06_legacy_watch.py` | `py/e06.out` | EDGE-007 |
| `py/e07_backup_interrupt.py` | `py/e07.out` | EDGE-002, EDGE-003 (tmpfs mount, unmounted after) |
| `py/e08_dv2_probe.py` | `py/e08.out` | The `/tmp/dv2.db` copy holds no user state (old schema, 6 settings rows), so it was useless for user-state probes; deleted |
| `py/e09_alert_growth.py` | `py/e09.out` | EDGE-013 |
| `py/e10_two_instances.sh`, `py/e10b_two_instances_bigdb.sh` | `py/e10.out`, `py/e10b*.out` | EDGE-006 |
| `py/e12_cart_full_and_dst.py` | `py/e12.out` | EDGE-009, EDGE-011 |
| `py/e13_restore_second_instance.sh` | `py/e13.out`, `py/e13_A.out` | EDGE-005 |
| `py/e14_tabreq_accounts_and_inode.py` | `py/e14.out` | EDGE-010, EDGE-014 |

## Appendix — Inspection register (files in this pass's scope)

| File | Status | Findings |
|---|---|---|
| core/goldintel/cli.py | inspected (full) | EDGE-005, EDGE-006, EDGE-007 |
| core/goldintel/backup.py | inspected (full) | EDGE-001, EDGE-002, EDGE-003, EDGE-005 |
| core/goldintel/maintenance.py | inspected (full) | EDGE-001 |
| core/goldintel/shutdown.py | inspected (full) | EDGE-002 |
| core/goldintel/recovery.py | partially (actions, run) | — (`start_fresh` keeps the inode, so EDGE-014 does not apply) |
| core/goldintel/appupdate.py | partially (restart_in_place, guard_on_start, watch_health, safe_update outline) | EDGE-002, EDGE-005 (guard order) |
| core/goldintel/alerts.py | inspected (full) | EDGE-013 |
| core/goldintel/companion/importer.py | inspected (full) | EDGE-004, EDGE-007, EDGE-008, EDGE-009 |
| core/goldintel/companion/autowatch.py | inspected (95-200, 30-55) | §3 rows 19, 31 |
| core/goldintel/companion/datafile.py | inspected (full) | EDGE-017; §4 (BuildMemo, rebase_ages, cache) |
| core/goldintel/companion/svparser.py | used through the fuzz (round trip) | — (SEC-003 known) |
| core/goldintel/companion/ingame/auctions.py | partially (225-296) | EDGE-010 |
| core/goldintel/companion/ingame/intel.py | partially (_tz and its use) | EDGE-011 |
| core/goldintel/market/hours.py | partially (215-250, 422-470) | EDGE-011 |
| core/goldintel/ingest/service.py | inspected (full) | EDGE-008 (guard comparison) |
| core/goldintel/ingest/variants.py | inspected (full) | — |
| core/goldintel/sources/hub.py | partially (sync_hub, history import, recipe catalog) | — (a future `last_modified` is retried, Info) |
| core/goldintel/db/repository.py | partially (connection, _MIGRATED, migrate head) | EDGE-014 |
| core/goldintel/db/app_repo.py | partially (settings, upsert_character) | — |
| core/goldintel/api/server.py | partially (routes table, dispatch/commit, save_cart, backups_restore, git_update_now, serve) | EDGE-005, EDGE-006, §4 |
| start-mac.command | inspected (full start section) | EDGE-007 |
| macos/install.command | partially (plist) | EDGE-006 context (KeepAlive) |
| addon/GoldIntel/Core.lua | inspected (full) | EDGE-016 context |
| addon/GoldIntel/Data.lua | partially (format, item rows, ages, ack/prune, receipt) | EDGE-015, EDGE-016 |
| addon/GoldIntel/AHPanel.lua | partially (cart 220-292) | EDGE-009 |
| addon/GoldIntel/TabAuctions.lua | partially (request queue 28-80) | EDGE-010 |
| addon/GoldIntel/Extras.lua | partially (mail collect and send 120-360) | EDGE-012 |
| addon/GoldIntel/Scanner.lua | partially (readRow) | IC-2 |
| addon/GoldIntel/Shell.lua | partially (nav, go, refresh, toggleUI) | — (ADD-501 known) |
| addon/GoldIntel/Collectors.lua | partially (recipe fix timer) | EDGE-015 |
| other addon files (Tabs, Tab*, Tooltip, UI, …) | exercised by the page sweep only | — |
| web/app.js | excluded: owned by companion, who ran the browser smoke; only the import message was checked | — |
| evidence/server.log, console.log | scanned (backup, restart, signal lines) | EDGE-002 evidence |
| /tmp/dv2.db (copy) | probed read-only, then deleted | not representative of user state |

Not covered, and why:
- DB locking, busy timeouts and performance under concurrency: dbperf scope (06/08 not yet available).
- A kill -9 during migration: dbperf scope.
- Real-client behaviour: IC-1 … IC-5.
- The dashboard JS under failure: covered by companion (APP-010).

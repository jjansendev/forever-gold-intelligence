# 10 — Master bug register (all reports, deduplicated)

Agent: consolidate. Snapshot audited: `/home/claude/bughunt/src` (main @ f739b56, read-only). Status on main checked against `/home/claude/forever-gold-intelligence` at `1ee9d57` (read-only: `git log`, `git diff f739b56 HEAD`, code read; no tests were run on main).
Sources: 01, 02a, 02b, 03, 04, 05, 06, 07, 08, 09, 11 (and AUDIT_PROGRESS). Every row below comes from one of those reports; nothing was added that a reporter did not find. Generator: `work/consolidate/findings.py` + `gen_master.py`.

## 1. Deduplication summary

- **Raw numbered findings across all reports: 186** (02a: 22, 02b: 25, 01: 13, 03: 23, 04: 20, 05: 18, 06: 17, 07: 15, 08: 16, 09: 17). 03's unnumbered Info items I-2 and I-3 are counted and given ids APP-I2/APP-I3; I-1, I-4, I-5 are not defects of their own (merged / no defect / known-in-flight). 11 reuses APP-908 and adds no new ids.
- **Merged as duplicates (aliases): 14.**
- **Non-defect observations (measurements, 'no defect found'), kept without a GB id: 6** (§4).
- **Canonical defects: 166** → GB-001 … GB-166, sorted by priority (real-world impact on this user: money-losing actions and data loss first, then integrity/sync, numbers, security, performance, UX, tests/CI).

### 1.1 Merges (each verified by reading the cited snapshot code)

| Alias | Canonical | Verification | Severity decision |
|---|---|---|---|
| ADD-506 | ADD-010 | Both cite `Extras.lua:202` `ns.on("MAIL_CLOSED", function() prep = nil end)` running before `local pending, prep` at :308; read in snapshot. | Low (both Low) |
| INT-009 | ADD-001 | Both cite `Bounds.lua:19-26` `ackTime()` with `type(ack) ~= "number"` against the format-2 `{t,skip}` ack; read in snapshot. | Medium (both Medium) |
| INT-004 | ADD-002 | Both describe k counted within one pass (`Mail.lua:112-117`, `occurrences[base]`) plus `mailSeen`; read in snapshot. INT-005 (bucket drift) is a different mechanism and stays separate. | Medium (both Medium) |
| ADD-011 | INT-006 | Both cite `Selling.lua:102-120` filtering on `r.t > since` (estimated arrival) instead of the read time `rt`; read in snapshot. | Medium (INT-006) over Low (ADD-011): lost deposits on the expiry rule |
| APP-002 | DB-001 | Both cite `backup.py:232-248` hashing `repr(MIGRATIONS)` (function addresses); read in snapshot. | High (DB-001) over Medium (APP-002) |
| APP-007 | DB-002 | Both cite `variants.py:123-148` backup before the stamp, started from `server.py:2375-2394`, with the same log lines. | Medium (both) |
| INT-001 | APP-003 | Same save path: `app.js` posts the whole `this.items`; `server.py:1704-1711` `gone = set(prev) - items` → `cart.done` tombstones. APP-003 trigger = failed load (empty list), INT-001 trigger = stale list. One fix (send the keys the page saw / per-line edits) covers both. | High (both High) |
| SEC-003 | EDGE-004 | SEC-003 (non-finite/huge numbers, unhashable keys, `_int` missing OverflowError at `importer.py:78-82`) is the numeric subset of EDGE-004's poison-record fuzz (30/73 shapes abort the import). | Medium (EDGE-004) over Low |
| SEC-011 | INT-014 | Both cite `datafile.py:717-742` `to_lua` writing `repr(float)` (inf/nan) and `[{k}]` for bool keys (bool is an int); read in snapshot. | Low (both Low) |
| SEC-015 | APP-901 | Both cite `.dockerignore:9` (`addon`) vs `Dockerfile:14` COPY of the TOC. | Medium: APP-901 said High, SEC-015 Info; no data loss and the user runs the Mac app, so High is not justified for this user |
| PERF-007 | DB-006 | PERF-007 says itself it is the performance view of DB-006 (`writer.py:135-155`, `refresh_rollups` one turn). | Medium (both) |
| INT-012 | ENG-006 | Both cite `calibration.py:43,332-337` hard-coded `DURATIONS_S`; read in snapshot. | Low (both); classification HIGH CONFIDENCE (INT-012) for the code defect, effect POTENTIAL (ENG-006) until C-01 |
| APP-008 | SEC-004 | Both cite `/healthz` answered before the `try` at `server.py:1995-1996` (read in snapshot); SEC-004 adds the missing `handle_error` override and old log content. | Low (both) |
| DB-901 | DB-016 | Overlap on `ingest_batch` / `ingest_rejection` never deleted; DB-901 adds orphan and write-only tables. One growth/orphan item. | Low (DB-901 Low part) over Info (DB-016) |

### 1.2 Related but kept separate (different code, different fix)

| IDs | Why separate |
|---|---|
| ADD-002 / INT-005 | k-per-pass loss vs 10-minute bucket drift (double count): opposite effects, different trigger. Same area of `Mail.lua`; a stable mail identity would fix both. |
| APP-003 / APP-014 / INT-002 / INT-003 / EDGE-009 | five different cart paths (whole-list save; re-check overwrite; importer skips known keys; bought counters pruned; cart-full refusal). |
| APP-011 / APP-013 | `state.status = null` after import vs `houseOf()`'s silent 'horde' default: two lines of code, both needed. |
| SEC-008 / EDGE-013 | notification exit code ignored for mac (plus escape-then-truncate bug) and windows: separate code blocks in `alerts.py`. |
| ENG-007 / INT-013 | refunded deposit grossed into the cost floor vs ceil rounding of `cb`: both in `posting.py`, different lines and effects. |
| ADD-004 / ENG-006 | addon measures the wrong auction's duration vs app ignores learned durations in calibration. |
| ADD-009 / ENG-016 | own listing taken as the market price: addon sniper vs app My auctions. |
| DB-002 / EDGE-003 | DB-002's note that rotation deletes before writing is EDGE-003 (canonical there); DB-002's own defect is the repeated re-key backup. |
| PERF-001 / DB-016 | inventory_snapshot growth is listed in DB-016; PERF-001 owns the quadratic queries it feeds. |
| EDGE-005 / EDGE-006 / APP-018 / APP-019 | four different start-path defects of the 'two processes, one DB' chain (09 C5). |
| INT-008 / KNOWN-IN-FLIGHT doubled rows | INT-008 is the root cause of the doubled rows; its My-auctions part is fixed on main, the crafting and mail-plan parts are not. |

## 2. Master table

Severity = highest justified among aliases (note in §1.1). Classification = the reporter's, with the evidence type. Status on main: OPEN unless stated; 'FIXED/PARTLY FIXED SINCE SNAPSHOT' only where verified by reading the main code (`git diff f739b56 HEAD`). Phase = roadmap phase in 12.

| GB | Canonical | Aliases | Title | Area | Sev | Classification | Location (snapshot) | Reporter | Cross-refs | Prior audit | Status on main | Ph |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| GB-001 | ENG-001 | — | 30-day median and volatility accepted on a 60-day history count; one day in the window becomes the flip resale anchor (money-losing buy recommendation) | ENG | Critical | CONFIRMED (repro, crafted inputs) | core/goldintel/market/history.py:236-243; market/quote.py:222-223; flipping/engine.py:104,130-141; services.py:400 | 05 | ENG-002, ENG-017; GI-002 | — | OPEN | 1 |
| GB-002 | ADD-509 | — | "Next action" key binding runs the hidden AH page's action (post/cancel/buy/snipe) instead of the button on screen | ADD | High | CONFIRMED (repro r09) | addon/GoldIntel/Selling.lua:830-837; AHPanel.lua:664; Shell.lua:89-94,362-365,377; Bindings.xml:3 | 02b | — | — | OPEN | 1 |
| GB-003 | ADD-511 | — | A refused search (AH busy) overwrites the previous target's buy quantity (nil = every unit under max); refusal message wiped | ADD | High | CONFIRMED (repro r11) | addon/GoldIntel/Shell.lua:259,305-307; AHPanel.lua:197-209; Selling.lua:602-605 | 02b | ADD-512, ADD-516 | — | OPEN | 1 |
| GB-004 | APP-003 | INT-001 | Dashboard cart save posts the whole list and tombstones every line it doesn't hold: a failed cart load wipes the saved cart (APP-003), and lines added in game after page load are deleted on both sides (INT-001) | APP/INT | High | CONFIRMED (repro app003_cart_wipe.js; cart_race.py) | web/app.js:1920-1935,1981-1982; core/goldintel/api/server.py:1679-1715 (gone = prev - items, 1704-1711); companion/importer.py:632-663; addon/GoldIntel/AHPanel.lua:277-283 | 03, 04 | APP-014, APP-019, EDGE-009, INT-003; GI-068, GI-080 | — | OPEN | 1 |
| GB-005 | ADD-512 | — | Home page deal click sets a buy target with no quantity: Buy buys every listing under the price | ADD | Medium | CONFIRMED (repro r12) | addon/GoldIntel/UI.lua:116-118; AHPanel.lua:511; Selling.lua:602-605 | 02b | ADD-511 | — | OPEN | 1 |
| GB-006 | INT-003 | — | cartBought (the game's only per-line bought counter) is wiped whenever the data file is unusable; next session asks to buy the full quantity again | INT | Medium | CONFIRMED (repro t_cartbought.lua) | addon/GoldIntel/AHPanel.lua:229-233,284-287; core/goldintel/companion/datafile.py:504-506 | 04 | INT-014, INT-019, EDGE-017 | — | OPEN | 1 |
| GB-007 | DB-001 | APP-002 | Pre-migration backup fingerprint hashes repr(MIGRATIONS) (function addresses), so every migrate() in a new process writes a full DB copy | DB | High | CONFIRMED (repro repro_fingerprint.py, app002_fingerprint.py; user log 4548 MB in 30.7 s) | core/goldintel/backup.py:232-248,251-285; db/repository.py:76-80 | 06, 03 | DB-010, DB-011, PERF-010, EDGE-002 | GI-020/GI-022 (backup before migrate) residual | OPEN | 1 |
| GB-008 | EDGE-003 | — | Backup rotation deletes the oldest backup before the new copy exists; a failed copy leaves fewer backups (none with keep=1) | EDGE/DB | Medium | CONFIRMED (repro e07 part 2, fault injection) | core/goldintel/backup.py:154-169,180,196-205 | 09, 06 (DB-002 part) | DB-002, EDGE-002 | — | OPEN | 1 |
| GB-009 | EDGE-002 | — | An interrupted backup leaves a DB-sized .partial file never listed or removed; shutdown drain and execv restart don't wait for a running backup | EDGE/DB | Medium | CONFIRMED (repro e07 + log near-miss) | core/goldintel/backup.py:60-79,177-180; shutdown.py:19-30; appupdate.py:524-529; api/server.py:1590,1898 | 09 | DB-001, DB-002, EDGE-003, PERF-010 | — | OPEN | 1 |
| GB-010 | DB-002 | APP-007 | Variant re-key takes its own full backup on every start until it finishes; never reuses one made minutes earlier (3 full copies in 3 min in the user's log) | DB | Medium | CONFIRMED (log + code) | core/goldintel/ingest/variants.py:123-149; api/server.py:2375-2396; backup.py:153-169 | 06, 03 | DB-001, DB-003, EDGE-003 | — | OPEN | 1 |
| GB-011 | EDGE-001 | — | A computer clock that runs ahead deletes all raw listings, then stalls hourly maintenance, daily backups and rotation; before_migrate reports a stale future backup as 'ok (reused)' | EDGE | High | CONFIRMED (repro e05) | core/goldintel/maintenance.py:55-75; backup.py:98,154,219-229,275-276 | 09 | EDGE-008, DB-009 | — | OPEN | 1 |
| GB-012 | DB-003 | — | An interrupted variant re-key never rebuilds the daily prices of keys it already moved (history of variant items lost) | DB | Medium | CONFIRMED (repro repro_rekey_interrupt.py) | core/goldintel/ingest/variants.py:85-117,123-138 | 06 | DB-002, PERF-015 | — | OPEN | 1 |
| GB-013 | ADD-002 | INT-004 | Mail occurrence index #k counts within one mailbox pass: an identical sale/return arriving after earlier ones were collected (same 10-min bucket) is never recorded | ADD/INT | Medium | CONFIRMED (repro t03_mail_k_collect.lua; t_mail_dupes.lua) | addon/GoldIntel/Mail.lua:50-60,109-123; core/goldintel/companion/importer.py:1070-1077 | 02a, 04 | INT-005, ENG-003; GI-009 | GI-009 (residual, STILL-OPEN) | OPEN | 2 |
| GB-014 | INT-006 | ADD-011 | Expire streak counts expiries by estimated arrival time, not read time: expiries read after a save but arrived before it are counted by neither side; Post next reposts and loses another deposit | INT/ADD | Medium | CONFIRMED (repro t_streak_boundary.lua; code analysis 02a) | addon/GoldIntel/Selling.lua:102-120 (106,115,118) | 04, 02a | GI-069 | GI-069 (residual, STILL-OPEN) | OPEN | 2 |
| GB-015 | ADD-003 | — | A commodity search row holding any of your units is treated as entirely yours: other sellers at that price ignored (Post next posts above a competitor; Buy sees nothing under target) | ADD | Medium | POTENTIAL (logic CONFIRMED in mock; Forever grouping UNVERIFIED, C-24) | addon/GoldIntel/AHPanel.lua:79-95,120-126 | 02a | ENG-016 | — | OPEN | 1 |
| GB-016 | EDGE-004 | SEC-003 | One malformed field (wrong type, non-finite, >2^63, unhashable key) in any of 12 SavedVariables sections aborts the whole import every cycle (poison record; no ack, SV grows) | EDGE/SEC | Medium | CONFIRMED mechanism (fuzz e03: 30/73 abort; svparse_cases.py); reachability POTENTIAL | core/goldintel/companion/importer.py:78-82,168-192,270,278,338,377,505,1063 (+ unguarded binds 494-1101); svparser.py:19,75-85,143 | 09, 07 | ADD-001, GI-008 | GI-087 (STILL-OPEN) | OPEN | 2 |
| GB-017 | ENG-002 | — | Short-history (provisional) flip rows pass the strategy confidence gate on the unscaled confidence (0.19 row shown under a >=0.4 rule) | ENG | Medium | CONFIRMED (repro t03 b) | core/goldintel/flipping/engine.py:132-135 | 05 | ENG-001 | — | OPEN | 3 |
| GB-018 | APP-006 | — | Opening the Shopping List page overwrites the in-game shopping list with this browser's localStorage (often empty) | APP | Medium | CONFIRMED (code analysis) | web/app.js:3659,3666-3672,3714; core/goldintel/api/server.py:1757-1766 | 03 | APP-010 | — | OPEN | 2 |
| GB-019 | PERF-001 | — | Inventory snapshots never pruned and the 'latest holdings' queries are quadratic in them; intel._held runs on every in-game data-file build (>10 s after ~30 logins/reloads) | PERF | High | CONFIRMED (code + measurement bench_inventory.py) | core/goldintel/companion/ingame/intel.py:101-113; services.py:725-728; companion/importer.py:913-926; db/app_repo.py:152-154; addon/GoldIntel/Collectors.lua:373-379,386-399 | 08 | DB-016, PERF-003 | — | OPEN | 5 |
| GB-020 | EDGE-005 | — | A second `cli serve` applies a pending restore under a running server before it checks for that server (DB swapped under live process: split brain) | EDGE | Medium | CONFIRMED (repro e13) | core/goldintel/cli.py:152-171 (158-162); backup.py:398-425 | 09 | EDGE-006, APP-018 | — | OPEN | 2 |
| GB-021 | INT-005 | — | One sale recorded twice when its estimated arrival time crosses a 10-minute bucket boundary between two mailbox visits | INT | Medium | POTENTIAL (mock repro; daysLeft precision UNVERIFIED) | addon/GoldIntel/Mail.lua:66,112-113; core/goldintel/companion/importer.py:1074-1077 | 04 | ADD-002; GI-009 drift (KNOWN/UNVERIFIED per 02a) | GI-009 (bucket drift) | OPEN | 2 |
| GB-022 | EDGE-006 | — | One-server-per-database check is check-then-act: two starts both pass; loser overwrites the pidfile and crashes, later starts no longer detected | EDGE | Medium | CONFIRMED (repro e10b, 619 MB DB) | core/goldintel/cli.py:162-171,222-229; api/server.py:2079-2080 | 09 | EDGE-005, APP-018, APP-019 | — | OPEN | 2 |
| GB-023 | DB-004 | — | Compact's VACUUM outlasts the 60 s busy timeout; writers outside the writer queue fail ('database is locked'); user log shows Compact ran with no pre-compact backup | DB | Medium | CONFIRMED (log + code) | core/goldintel/maintenance.py:92-98,184-188; writer.py:202-214; db/app_repo.py:45-48; sources/house_match.py:41-80; sources/community.py:37-80; sources/hub.py:339-405 | 06 | DB-005, DB-006; GI-017 | GI-017 (residual) | OPEN | 2 |
| GB-024 | DB-007 | — | Table rebuild runs a whole-database foreign_key_check: one unrelated orphan row makes the migration fail on every start (total outage, no recovery page) | DB | Medium | CONFIRMED mechanism (repro repro_fkcheck_migration.py) / POTENTIAL trigger | core/goldintel/db/repository.py:55-65,260-265,445-447 | 06 | — | — | OPEN | 2 |
| GB-025 | INT-002 | — | Quantity/limit edits to an in-game cart line are ignored once the app has its first copy (game later shows the app's old q) | INT | Medium | CONFIRMED (repro scenarios.py) | core/goldintel/companion/importer.py:648; addon/GoldIntel/AHPanel.lua:240-246; TabCraft.lua:56-57 | 04 | APP-003 | — | OPEN | 2 |
| GB-026 | EDGE-009 | — | In game 'Added ... to your cart' while the app refuses the line (cart full, 100 lines); the game later drops it with no message | EDGE | Low | CONFIRMED (repro e12 + code) | addon/GoldIntel/AHPanel.lua:249,278-283; core/goldintel/companion/importer.py:392-401,650-653; addon/GoldIntel/Data.lua:635-645 | 09 | APP-003, INT-003 | — | OPEN | 2 |
| GB-027 | ENG-004 | — | Net worth values stock at a raw lone high listing (no outlier/lone-high guard): 100x inflation possible | ENG | Medium | CONFIRMED (repro t09) | core/goldintel/worth.py:17-27,44 | 05 | — | — | OPEN | 3 |
| GB-028 | ENG-005 | — | Farming Routes values non-live materials at the plain 30-day median (no falling/last-seen guard) | ENG | Medium | CONFIRMED (repro t08 F) | core/goldintel/farming/route_value.py:98; market/quote.py:352-378 | 05 | GI-002 | GI-002 rule broken on this page | OPEN | 3 |
| GB-029 | ENG-003 | — | Realised farming income counts the refunded AH deposit as income | ENG | Medium | CONFIRMED (repro t08 A) | core/goldintel/farming/realized.py:34-39,105 | 05 | ENG-007 | — | OPEN | 3 |
| GB-030 | INT-007 | — | In-game 'Vendor sells for' is the vendor price per purchase (e.g. 200 arrows) shown as per unit; also MIN over all observations | INT | Medium | CONFIRMED (repro vendor_units.py + real file) | addon/GoldIntel/Collectors.lua:437; core/goldintel/companion/datafile.py:446-448; addon/GoldIntel/Tooltip.lua:131-134; TabIntel.lua:117; db/app_repo.py:219-231 | 04 | — | — | OPEN | 3 |
| GB-031 | INT-008 | — | Character identity by name: the app's 'Name Surname' never matches UnitName('player') (Crafting 'my recipes', mail plan recipient, My auctions merge) | INT | Medium | CONFIRMED (repro t_names.lua on real file); mail-send failure HIGH CONFIDENCE | core/goldintel/companion/importer.py:511-513; services.py:1914-1926; addon/GoldIntel/TabCraft.lua:37-41; Extras.lua:273-277,321; TabAuctions.lua:33,144 | 04, 02b (root-cause note) | DB-013; KNOWN-IN-FLIGHT doubled rows | — | PARTLY FIXED SINCE SNAPSHOT (b5c2345): My auctions merge now matches by GUID or bare name (TabAuctions.lua TA.isMine/matchLive); TabCraft.lua:37-41 myIndex and Extras.lua mail plan (`it.to ~= me`, recipient box) still compare the full stored name | 2 |
| GB-032 | ADD-001 | INT-009 | Bounds.lua ackTime() expects a number but the app writes the format-2 ack table: item catalogue (cap 20,000 / 30-day TTL) and npcLevels never trimmed | ADD/INT | Medium | CONFIRMED (repro t02_bounds_ack_table.lua; t_bounds_ack2.lua) | addon/GoldIntel/Bounds.lua:19-26,74-82 (vs Data.lua:572 ns.ackFor) | 02a, 04 | EDGE-004 | GI-039 (REGRESSION / STILL-OPEN) | OPEN | 2 |
| GB-033 | ADD-006 | — | Searches made at the AH are not saved on /reload ('Save now') or logout while the AH is open (flush only on AH close) | ADD | Medium | POTENTIAL (CONFIRMED in mock; event order at reload UNVERIFIED) | addon/GoldIntel/AHPanel.lua:151-170,315,369,385-388; Core.lua:182 | 02a | GI-008 | GI-008 family | OPEN | 2 |
| GB-034 | ADD-004 | — | Duration learning takes the newest owned auction of the item after a post without checking it is the new one (real file: code 2 = 4 h) | ADD | Medium | POTENTIAL (mechanism CONFIRMED in mock; real data suspicious) | addon/GoldIntel/Deposits.lua:197-219 | 02a | ENG-006 | GI-015 (durations) | OPEN | 3 |
| GB-035 | ADD-005 | — | A linked/guild/NPC profession window is saved as your recipes; recipes are never removed | ADD | Medium | POTENTIAL (code; Forever links UNVERIFIED) | addon/GoldIntel/Collectors.lua:261-310,448-462 | 02a | — | — | OPEN | 3 |
| GB-036 | APP-001 | — | '+ Cart' on variant item keys sends id NaN; server silently drops the line while the page says 'Added to the cart' | APP | Medium | CONFIRMED (repro app001_cart_variant.sh) | web/app.js:865,981,1658,1750,1836,1843; core/goldintel/api/server.py:1683-1691 | 03 | APP-003 | — | OPEN | 2 |
| GB-037 | APP-010 | — | Settings and other controls with no error handling: failures silent, control keeps the unsaved new state (privacy, alerts, addon-facing settings) | APP | Medium | CONFIRMED (code analysis; server side post_battery) | web/app.js:1266,1608,2814,3393,3668,3946-3953,3969-3970,4162,4168,4513 | 03 | APP-006, APP-009 | — | OPEN | 6 |
| GB-038 | APP-005 | — | Portfolio 'Unrealized' KPI counts positions without a live price as a full loss | APP | Medium | CONFIRMED (repro app005_portfolio.sh) | web/app.js:2980-2981; core/goldintel/services.py:2562-2565 | 03 | — | — | OPEN | 3 |
| GB-039 | APP-004 | — | Trust badges on cached pages show the data age frozen at build time (up to ~30-60 min too young; stale flag not re-evaluated) | APP | Medium | CONFIRMED (repro, /api/vendor-flips twice) | core/goldintel/api/server.py:488,513-519; web/app.js:113,196-233 | 03 | EDGE-016 | — | OPEN | 3 |
| GB-040 | EDGE-007 | — | start-mac.command's importer (legacy `cli watch`) dies on the first half-written save; nothing imported afterwards; only newest account watched | EDGE | Medium | CONFIRMED (repro e06) | start-mac.command:99-101,144-153; core/goldintel/companion/importer.py:1189-1219; docs/INSTALLATION.md:53 | 09 | INT-011, APP-018 | GI-067 (regression on this path) | OPEN | 2 |
| GB-041 | SEC-001 | — | Percent-encoded /api/ path bypasses the costly-GET token check (GI-084) and the remote view's BLOCKED_GET list | SEC | Medium | CONFIRMED (repro main_encoded_get.sh, remote_bypass.py) | core/goldintel/api/server.py:2011-2012,2034; api/httpguard.py:37-39; api/remote.py:40,225-227 | 07 | — | GI-084 (bypass of the fix) | OPEN | 4 |
| GB-042 | SEC-002 | — | No authentication for local clients: any local process/OS user fetches the write token and controls the app | SEC | Medium | CONFIRMED (repro local_user_writes.sh) | core/goldintel/api/server.py:2005-2007,2011,2073-2078 | 07 | — | — | OPEN | 4 |
| GB-043 | DB-006 | PERF-007 | A background job yields only to higher priorities: one rollup run blocks every other background writer (incl. Blizzard snapshots) for its whole duration (waits up to 157 s) | DB/PERF | Medium | CONFIRMED (log + repro repro_writer_starve.py + measurement) | core/goldintel/services.py:193-205; writer.py:135-155 (144) | 06, 08 | APP-021, PERF-004; GI-017 | GI-017 (residual) | OPEN | 5 |
| GB-044 | DB-005 | — | Lock watchdog reports the thread waiting for the write lock as its holder, and never sees VACUUM/ANALYZE or plain-sqlite holders | DB | Medium | CONFIRMED (repro repro_watchdog.py) | core/goldintel/db/repository.py:141-197 | 06 | DB-004 | GI-017 (diagnostics) | OPEN | 5 |
| GB-045 | ADD-503 | — | My auctions & trackers list jumps back to the top after every Check/AH result and every minute; clicks then land on other rows | ADD | Medium | CONFIRMED (repro r03) | addon/GoldIntel/TabAuctions.lua:127-131,176,205-215; Tabs.lua:437-441 | 02b | ADD-508 | — | OPEN (Tabs.lua SetRows still resets offset on a new rows table on main) | 6 |
| GB-046 | ADD-501 | — | Lua error on the first window open of every session or /reload (Shell.lua:541 indexes nil nav) | ADD | Medium | CONFIRMED (repro r01) | addon/GoldIntel/Shell.lua:527-541,754,770-775,841-842 | 02b | EDGE-015 | — | OPEN (refresh() still indexes BY[cur] before Sh.go on main) | 6 |
| GB-047 | PERF-002 | — | Default crafting result (catalog=True, 19.4 MB) exceeds the 16 MiB memo item cap: never memoised, every consumer rebuilds it | PERF | Medium | CONFIRMED (measurement memo_check.py) | core/goldintel/services.py:80,111-114,1849-1850; api/server.py:718 | 08 | PERF-004 | — | OPEN | 5 |
| GB-048 | PERF-003 | — | In-game data-file full build is ~99k per-item queries (30.9 s here, 15.7 s on the user's Mac), rebuilt up to every 5 min | PERF | Medium | CONFIRMED (measurement bench_datafile.py); real cadence UNVERIFIED | core/goldintel/companion/datafile.py:213-292,349-450,825-951 | 08 | PERF-001, PERF-005 | — | OPEN | 5 |
| GB-049 | PERF-004 | — | Warm process busy ~52% of a core after a restart; one Overview pre-build took 237 s | PERF | Medium | CONFIRMED (log) | core/goldintel/api/server.py:2210-2330; api/warmproc.py | 08, 03 (Info I-1) | PERF-002, PERF-005, DB-006 | GI-052 (residual) | OPEN | 5 |
| GB-050 | PERF-005 | — | N+1 query pattern in heavy pages (Overview 5,125 statements cold); signals_shortage not memoised | PERF | Medium | CONFIRMED (measurement bench_routes.py) | core/goldintel/market/history.py:141-146,217-225; db/repository.py:638-667; services.py (overview 2822, briefing 2581) | 08 | PERF-003 | — | OPEN | 5 |
| GB-051 | PERF-006 | — | Prune transactions sized by batch count, not rows (one chunk deleted 4.4 M rows in a single 16 s write); freed space never returned without Compact | PERF | Medium | CONFIRMED (measurement bench_prune.py) | core/goldintel/maintenance.py:40-100 | 08 | DB-009, PERF-010 | — | OPEN | 5 |
| GB-052 | APP-908 | — | Flaky test test_warm_process_returns_exactly_what_the_api_computes makes CI and the Windows release gate fail at random | APP (tests) | Medium | CONFIRMED (reproduced 1 fail in 3) | core/tests/test_writer_perf.py:735 | 01, 11 | — | — | OPEN | 7 |
| GB-053 | APP-901 | SEC-015 | Hosted Docker image cannot build: .dockerignore excludes addon/, Dockerfile copies addon/GoldIntel/GoldIntel.toc | APP/SEC | Medium | HIGH CONFIDENCE (code; Docker not available) | .dockerignore:9; Dockerfile:14 | 01, 07 | — | — | OPEN | 7 |
| GB-054 | ADD-007 | — | An 'Unknown' commodity status makes Post next post a stackable as a single item (deposit quoted for qty 1 too) | ADD | Low | POTENTIAL (logic CONFIRMED in mock) | addon/GoldIntel/Selling.lua:225-232,309-312; Deposits.lua:86-93 | 02a | — | — | OPEN | 1 |
| GB-055 | ADD-019 | — | Sniper profit threshold assumes every listed unit is at the cheapest price (false hits) | ADD | Low | CONFIRMED (code analysis) | addon/GoldIntel/Sniper.lua:31-35,109-110 | 02a | — | — | OPEN | 3 |
| GB-056 | ADD-009 | — | Sniper records your own listing as 'Lowest (your search)' (tooltip, Flip there, posting fallback for 5 min) | ADD | Low | CONFIRMED (repro t07 a) | addon/GoldIntel/Sniper.lua:100-105; Tooltip.lua:53-54,102; AHPanel.lua:396 | 02a | ENG-016 | — | OPEN | 3 |
| GB-057 | ENG-007 | — | Refunded deposit (from sale mail) treated as a cost and grossed up by the cut (cost floor too high; Scorecard returns understated) | ENG | Low | CONFIRMED (code + formula repro t08 C) | core/goldintel/posting.py:116-122,255-257; flipping/scorecard.py:144-150,195-196; addon/GoldIntel/Selling.lua:150-156 | 05 | INT-013, ENG-003 | — | OPEN | 3 |
| GB-058 | INT-013 | — | Cost basis sent to the game (cb) rounds per-unit deposit and cost up to whole copper: game holds items the app would post | INT | Low | CONFIRMED (code + real file) | core/goldintel/posting.py:263; addon/GoldIntel/Selling.lua:150-155 | 04 | ENG-007 | — | OPEN | 3 |
| GB-059 | ENG-017 | — | No outlier screening below 3 listings (1c x1 + 100000c x20 -> mv 75,000; 394 such items on the DB copy) | ENG | Low | CONFIRMED (repro t01 + real-data prevalence t06) | core/goldintel/market/stats.py:55-56 | 05 | ENG-018 | GI-040 (audit2 ENG-016, STILL-OPEN) | OPEN | 3 |
| GB-060 | ENG-018 | — | Cross-AH sell price is the raw minimum, including an excluded low outlier (conservative; kills real flips) | ENG | Low | CONFIRMED (code + real-data prevalence) | core/goldintel/flipping/crossah.py:119-125; market/stats.py:122 | 05 | ENG-017 | GI-108 (audit2 ENG-024, STILL-OPEN) | OPEN | 3 |
| GB-061 | ENG-006 | INT-012 | Share-of-sales calibration back-dates posts with hard-coded 2/8/24 h durations, ignoring the learned duration table | ENG/INT | Low | HIGH CONFIDENCE (code; t08 B formula); effect POTENTIAL until C-01 | core/goldintel/market/calibration.py:43,332-337 | 05, 04 | ADD-004 | GI-015 | OPEN | 3 |
| GB-062 | ENG-008 | — | A volatility of exactly 0.0 is treated as unknown (no STOCKPILE; ranking stability 0.5) | ENG | Low | CONFIRMED (repro t03 c) | core/goldintel/flipping/engine.py:269; crafting/ranking.py:130 | 05 | — | — | OPEN | 3 |
| GB-063 | ENG-009 | — | Capital allocation prices a partial lot at the lot's average unit cost (under-allocates; conservative) | ENG | Low | CONFIRMED (repro t03) | core/goldintel/flipping/engine.py:321-326 | 05 | — | — | OPEN | 3 |
| GB-064 | ENG-010 | — | Lifecycle sales_est can exceed its 'upper bound' sales_hi | ENG | Low | CONFIRMED (synthetic repro t08 D) | core/goldintel/market/lifecycle.py:175-192; data-repo/lifecycle.py (byte copy) | 05 | — | — | OPEN | 3 |
| GB-065 | ENG-011 | — | Prior-only demand reported as 'low' 0.7/day, outside its own 80% range; used by sell-through middle estimate | ENG | Low | CONFIRMED (repro t08 G, t05) | core/goldintel/market/demand.py:315-335,355-397,405; market/expiry.py:300 | 05 | — | — | OPEN | 3 |
| GB-066 | ENG-016 | — | My auctions 'undercut' can be your own cheaper listing (cheapest = house current_min incl. own auctions) | ENG | Low | POTENTIAL (code analysis) | core/goldintel/services.py:587-593 | 05 | ADD-009, ADD-515 | — | OPEN (b5c2345 fixed the unit price; current_min still includes own auctions) | 3 |
| GB-067 | APP-012 | — | moneyText -> parseMoney round trip lowers prices (default in-game 'Pay at most' below the shown price; untouched settings forms change values) | APP | Low | CONFIRMED (repro app_money_roundtrip.js) | web/app.js:43-49,861,1277,3947 | 03 | — | — | OPEN | 3 |
| GB-068 | APP-011 | — | After an import from Settings state.status is null: numbered houses lose faction, new cart lines fall back to 'horde' | APP | Low | CONFIRMED (code analysis) | web/app.js:1715,1908-1911,4508 | 03 | APP-013 | — | OPEN | 2 |
| GB-069 | APP-013 | — | houseOf() silently defaults to 'horde' for unknown markets | APP | Low | CONFIRMED (code analysis) | web/app.js:1908-1911 | 03 | APP-011 | — | OPEN | 2 |
| GB-070 | APP-014 | — | Cart 'Re-check prices' discards unsaved local cart edits | APP | Low | CONFIRMED (code analysis) | web/app.js:1918-1946,2044-2045 | 03 | APP-003 | — | OPEN | 2 |
| GB-071 | ADD-516 | — | Crafting shopping list skips a material when its search is refused; refusal text never shown on tab pages | ADD | Low | CONFIRMED (repro r13) | addon/GoldIntel/TabCraft.lua:434-441; TabDeals.lua:272-274; TabIntel.lua:269 | 02b | ADD-511 | — | OPEN | 6 |
| GB-072 | ADD-010 | ADD-506 | MAIL_CLOSED clears a global `prep` (handler at Extras.lua:202 runs before `local pending, prep` at :308): prepared 'Mail it to X' survives closing the mailbox; stray global | ADD | Low | CONFIRMED (repro t04/t05; r06/r06b) | addon/GoldIntel/Extras.lua:202,308,356-358 | 02a, 02b | — | — | OPEN (unchanged on main) | 6 |
| GB-073 | EDGE-012 | — | Mail 'Collect all' status over-counts gold and items when the server answers slower than 0.35 s (false success figure) | EDGE | Low | CONFIRMED (mock repro e11) | addon/GoldIntel/Extras.lua:123,153-172 | 09 | GI-102 | — | OPEN | 6 |
| GB-074 | EDGE-008 | — | A single future-dated state record (inventory, own auctions, gear) freezes that state permanently | EDGE | Low | CONFIRMED (repro e04) | core/goldintel/companion/importer.py:912-920,937-945,1026-1029,1050-1053 | 09 | EDGE-001, INT-010 | — | OPEN | 2 |
| GB-075 | EDGE-010 | — | In-game request answers (tabReq -> done) are one list for all WoW accounts, only newest 100 exported; other account's requests stay queued and replay later | EDGE | Low | CONFIRMED (repro e14) | core/goldintel/companion/ingame/auctions.py:39-42,228,255; addon/GoldIntel/TabAuctions.lua:28,43,60-69 | 09 | INT-020 | — | OPEN | 2 |
| GB-076 | INT-010 | — | An older save overwrites newer character facts (level, class, race, faction, home market) | INT | Low | CONFIRMED (repro scenarios.py) | core/goldintel/db/app_repo.py:116-118; companion/importer.py:515-517 | 04 | EDGE-008 | GI-032 (residual) | OPEN | 2 |
| GB-077 | INT-011 | — | A save read while WoW is still writing is marked broken under the completed file's signature, so the complete save isn't imported until WoW writes again | INT | Low | CONFIRMED (repro autowatch_partial.py) | core/goldintel/companion/autowatch.py:111-123,154-156 | 04 | EDGE-007 | — | OPEN | 2 |
| GB-078 | INT-015 | — | The 'auctions' inventory place is re-stamped now while including the other house's possibly days-old snapshot | INT | Low | HIGH CONFIDENCE (code) | addon/GoldIntel/AHButton.lua:125-129; core/goldintel/companion/importer.py:898-926 | 04 | — | — | OPEN | 2 |
| GB-079 | INT-016 | — | Child build writes GoldIntelData.lua outside the worker lock; a failed cache save lets the next quick write restore old prices | INT | Low | HIGH CONFIDENCE (code) | core/goldintel/companion/datafile.py:792-796,864-865,909-921 | 04 | EDGE-017 | GI-064 (residual) | OPEN | 2 |
| GB-080 | INT-014 | SEC-011 | Data-file writer emits non-finite floats as inf/-inf/nan identifiers and bool keys as [True]: -inf or a bool key makes the whole file fail to load in game | INT/SEC | Low | CONFIRMED (repro nonfinite.py, lua_roundtrip.py); producer POTENTIAL | core/goldintel/companion/datafile.py:717-742 | 04, 07 | INT-003, EDGE-015 | GI-087 (part, STILL-OPEN) | OPEN | 2 |
| GB-081 | INT-017 | — | Logs from the in-game data build (section failures, over-budget, unverified houses) never reach the server log | INT | Low | CONFIRMED (code + evidence) | core/goldintel/companion/datafile.py:459-461,813-819; companion/ingame/__init__.py:188-209 | 04 | EDGE-011 | — | OPEN | 2 |
| GB-082 | ADD-015 | — | Mail's name -> item-id index goes stale: sales/returns saved without an item id | ADD | Low | CONFIRMED (code analysis) | addon/GoldIntel/Mail.lua:24-34; Scanner.lua:180-182; Collectors.lua:16-28,52 | 02a | — | — | OPEN | 2 |
| GB-083 | ADD-008 | — | A ReplicateItems answer after the 90 s timeout is thrown away and the throttle not recorded | ADD | Low | CONFIRMED (repro t07 b) | addon/GoldIntel/Scanner.lua:151-153,255-257 | 02a | — | — | OPEN | 2 |
| GB-084 | ADD-018 | — | World positions stop being recorded at 6,000 without warning or capped count | ADD | Low | CONFIRMED (code analysis) | addon/GoldIntel/World.lua:56-61 | 02a | — | — | OPEN | 2 |
| GB-085 | ADD-021 | — | Bank bag indexes disagree with the bag range (reagent bag counted twice, last bank bag missed) | ADD | Low | POTENTIAL (layout UNVERIFIED, C-12) | addon/GoldIntel/Collectors.lua:351,360-371 | 02a | — | GI-070 (index part STILL-OPEN) | OPEN | 2 |
| GB-086 | ADD-022 | — | Collectors handlers index ns.char() before PLAYER_LOGIN (errors logged, readings missed) | ADD | Low | POTENTIAL (code) | addon/GoldIntel/Collectors.lua:142-155,158-206,332-347 | 02a | — | — | OPEN | 6 |
| GB-087 | ADD-017 | — | Several ADDON_LOADED handlers hard-code 'GoldIntel' (renamed folder: no defaults, prune, bounds, sniper settings) | ADD | Low | CONFIRMED (code analysis) | addon/GoldIntel/Data.lua:22-23,635-636; Deposits.lua:58,220; Bounds.lua:84-85; Sniper.lua:375-376 | 02a | — | — | OPEN | 6 |
| GB-088 | ADD-012 | — | Data.lua uses bare GetItemInfoInstant (probably absent on Forever): wand disenchant exclusion never runs | ADD | Low | HIGH CONFIDENCE | addon/GoldIntel/Data.lua:356-358 (vs Gear.lua:165) | 02a | — | — | OPEN | 3 |
| GB-089 | ADD-013 | — | Post, cancel, buy and 'Read my auctions' ignore the AH message throttle (misleading 15 s timeout) | ADD | Low | POTENTIAL | addon/GoldIntel/Selling.lua:290-291,423,551,620,640,655 | 02a | — | — | OPEN | 6 |
| GB-090 | ADD-014 | — | CancelCommoditiesPurchase reaches the AH outside the press gate (benign) | ADD | Low | CONFIRMED (code analysis) | addon/GoldIntel/Selling.lua:674,714,859 | 02a | GI-016 | — | OPEN | 6 |
| GB-091 | ADD-016 | — | While the sniper runs it treats Blizzard's own browse results as its pages | ADD | Low | POTENTIAL | addon/GoldIntel/Sniper.lua:224-240 | 02a | — | — | OPEN | 6 |
| GB-092 | DB-009 | — | Prune window's lower bound can leave old raw batches behind for good | DB | Low | HIGH CONFIDENCE (code) | core/goldintel/maintenance.py:59-70 | 06 | PERF-006, EDGE-001 | — | OPEN | 5 |
| GB-093 | DB-010 | — | Pre-migration backup skipped for low disk: migration goes ahead; only UI trace overwritten by the next backup | DB | Low | CONFIRMED (code + UI code) | core/goldintel/backup.py:156-163,251-285; db/repository.py:240-245; web/app.js:3415 | 06 | DB-001, EDGE-002 | — | OPEN | 1 |
| GB-094 | DB-011 | — | DDL outside schema.sql (signal_tag, auction_deposit, first ANALYZE) run from read/import paths invalidates the 'already migrated' stamp | DB | Low | CONFIRMED (repro repro_stamp.py) | core/goldintel/flipping/scorecard.py:53-60,373; market/deposits.py:43-60; maintenance.py:137-145 | 06 | DB-001 | — | OPEN | 1 |
| GB-095 | DB-012 | — | Leveling 'have' counts every character's bags and bank even when one character is selected | DB | Low | HIGH CONFIDENCE (code) | core/goldintel/services.py:2300-2309 | 06 | — | — | OPEN | 3 |
| GB-096 | DB-013 | — | Holdings grouped by character name: same-named characters on two realms merge (mail plan, held_by) | DB | Low | HIGH CONFIDENCE (code) | core/goldintel/companion/datafile.py:766-772; services.py:1896-1903 | 06 | INT-008 | — | OPEN | 3 |
| GB-097 | DB-014 | — | Duplicate-batch check runs outside the write turn (second importer fails with IntegrityError) | DB | Low | POTENTIAL (code) | core/goldintel/ingest/service.py:62-66,98-103 | 06 | — | — | OPEN | 2 |
| GB-098 | DB-015 | — | Multi-statement user writes committed piecemeal; test_notify writes without the write lock | DB | Low | CONFIRMED (code) | core/goldintel/api/server.py:880-886,1318-1325,1802-1806 | 06 | — | — | OPEN | 2 |
| GB-099 | DB-016 | DB-901 | Orphan, write-only and unbounded tables (inventory_snapshot, ingest_batch/ingest_rejection never deleted, supply_flow_batch, deal_alert, ...; 4 orphan tables, v1 demand tables) | DB | Low | CONFIRMED (code) | core/goldintel/db/schema.sql (66,162,182,254,280,308,394,515,526); companion/importer.py:918-926; sources/community.py:73-77; market/flow.py:110-113 | 06, 01 | PERF-001 | — | OPEN | 5 |
| GB-100 | EDGE-011 | — | Hour-of-day: in-game Intel profile uses one fixed UTC offset for the 30-day window; dashboard uses the DST-aware IANA zone | EDGE | Low | CONFIRMED (repro e12) | core/goldintel/companion/ingame/intel.py:51-56,197; market/hours.py:223-245 | 09 | INT-017 | — | OPEN | 3 |
| GB-101 | EDGE-013 | — | A failed Windows toast (PowerShell exit != 0) is recorded as sent | EDGE | Low | CONFIRMED (repro e09) | core/goldintel/alerts.py:235-242 | 09 | SEC-008 | — | OPEN | 6 |
| GB-102 | EDGE-014 | — | Per-process 'already migrated' cache keyed by inode: a DB deleted and re-created at the same path is used without its schema | EDGE | Low | CONFIRMED (repro e14) | core/goldintel/db/repository.py:226-236 | 09 | — | — | OPEN | 2 |
| GB-103 | SEC-004 | APP-008 | Unredacted tracebacks in console.log (/healthz answered outside try; no handle_error override); pre-redaction server.log keeps account folder name | SEC/APP | Low | CONFIRMED (evidence + code) | core/goldintel/api/server.py:1930-1947,1995-1996; logsetup.py | 07, 03 | — | GI-079 (redaction now works for new lines) | OPEN | 4 |
| GB-104 | SEC-005 | — | Backups and backup folder are 0644/0755 while the DB is 0600 | SEC | Low | CONFIRMED (repro perms_check.py) | core/goldintel/backup.py:147,171-192 | 07 | — | GI-086 (partial) | OPEN | 4 |
| GB-105 | SEC-006 | — | Remote-view listener never closes request DB connections; unauthenticated LAN requests pile up fds | SEC | Low | CONFIRMED (repro remote_fdleak.py) | core/goldintel/api/remote.py:180,195-196,222 | 07 | — | — | OPEN | 4 |
| GB-106 | SEC-007 | — | Remote pairing global 30/min limit lets a few LAN devices lock the owner out | SEC | Low | CONFIRMED (code) | core/goldintel/api/remote.py:44,102-117 | 07 | — | — | OPEN | 4 |
| GB-107 | SEC-008 | — | macOS notification: escaping before truncation can leave a trailing backslash; AppleScript never compiles; reported as sent | SEC | Low | CONFIRMED (code; osascript not available) | core/goldintel/alerts.py:227-232 | 07 | EDGE-013 | — | OPEN | 4 |
| GB-108 | SEC-009 | — | `watch --remote` sends the bearer token over plain HTTP to any host starting with localhost/127.0.0.1 | SEC | Low | CONFIRMED (code) | core/goldintel/companion/importer.py:1181 | 07 | — | — | OPEN | 4 |
| GB-109 | SEC-010 | — | 'Forget player names' pseudonymises with a salt stored in the same DB; names stay in backups and free pages | SEC | Low | CONFIRMED (code) | core/goldintel/privacy.py:55-85; web/app.js:4166-4168 | 07 | — | — | OPEN | 4 |
| GB-110 | PERF-008 | — | Response cache LRU reordered outside its lock: 'OrderedDict mutated during iteration' -> 500 for every waiter on that key | PERF | Low | CONFIRMED (stress repro repro_cache_race.py) | core/goldintel/api/server.py:454-460,509-516,558-581 | 08 | — | — | OPEN | 5 |
| GB-111 | PERF-009 | — | Heavy-results memo invalidated by every auctionhouse.fyi item (key not filtered by source) | PERF | Low | CONFIRMED (code) | core/goldintel/services.py:97-98; sources/community.py:73-77; sources/backfill.py:24-25 | 08 | — | — | OPEN | 5 |
| GB-112 | PERF-010 | — | Backup footprint: five rotating full copies of a 4.5 GB DB (~23 GB), each a 30-70 s full read | PERF | Low | CONFIRMED (log + code) | core/goldintel/backup.py:36,134-207,219-228 | 08 | DB-001, DB-002, EDGE-002 | — | OPEN | 5 |
| GB-113 | PERF-011 | — | Autowatcher opens a new DB connection every 3 s even when the SavedVariables file hasn't changed | PERF | Low | CONFIRMED (code + measurement) | core/goldintel/companion/autowatch.py:101-113,189-197 | 08 | — | — | OPEN | 5 |
| GB-114 | APP-009 | — | Input errors answered as 500 'internal error' with a traceback (bands, tracker value, gph, min_profit; /api/items/<huge id> OverflowError per 09) | APP | Low | CONFIRMED (repro post_battery.sh) | core/goldintel/api/server.py:837,877,1314,1348 | 03, 09 (scenario 3) | APP-010 | GI-077 (input validation, residual) | OPEN | 6 |
| GB-115 | APP-015 | — | Settings polls (compact, backups) never stop when the server is unreachable and outlive the page | APP | Low | CONFIRMED (code analysis) | web/app.js:3396,3433 | 03 | — | — | OPEN | 6 |
| GB-116 | APP-016 | — | Alerts page marks deals seen beyond the 200 shown | APP | Low | CONFIRMED (code analysis) | core/goldintel/api/server.py:1295-1303; web/app.js:3324 | 03 | — | — | OPEN | 6 |
| GB-117 | APP-017 | — | Cart card: dead onlyGroup filter (`\|\| true`); Max cost column sorts on c.max*c.q but shows c.max*left(c) | APP | Low | CONFIRMED (code analysis) | web/app.js:2051 | 03 | — | — | OPEN | 6 |
| GB-118 | APP-018 | — | `python -m goldintel.api.server` entry point skips every start/stop safety step (no pidfile, restore never applied, no drain) | APP | Low | CONFIRMED (code analysis) | core/goldintel/api/server.py:2576-2586; cli.py:48-51,152-184 | 03 | EDGE-005, EDGE-006 | — | OPEN | 2 |
| GB-119 | APP-019 | — | Mac app start race: the dashboard can load from the old service, which the prelaunch script then kills (with APP-003 a click can wipe the cart) | APP | Low | POTENTIAL | macos/GoldIntelApp.swift:40-55; macos/app-launcher.sh:38-43 | 03 | APP-003, EDGE-006 | — | OPEN | 2 |
| GB-120 | APP-020 | — | 'Run own sync now' starts an unguarded thread per click | APP | Low | POTENTIAL | core/goldintel/api/server.py:1824-1826 | 03 | — | — | OPEN | 5 |
| GB-121 | APP-021 | — | Dashboard renders nothing until /api/status answers (up to 59 s on the user's machine under lock contention) | APP | Low | HIGH CONFIDENCE (log) | web/app.js:541-555 | 03 | DB-006 | GI-017, GI-052 context | OPEN | 6 |
| GB-122 | APP-902 | — | flip_strategy setting is read but can never be written: alerts and briefing always use 'balanced' | APP | Low | CONFIRMED (code analysis) | core/goldintel/alerts.py:61; services.py:2596; api/server.py:1108-1111; web/app.js:1605-1622 | 01 | — | — | OPEN | 6 |
| GB-123 | APP-903 | — | Crafting 'My acquisition costs' has no way to enter costs; silently prices like current AH cost | APP | Low | CONFIRMED (code analysis) | web/app.js:2221; core/goldintel/api/server.py:709,1129-1137; services.py:1842 | 01 | — | — | OPEN | 6 |
| GB-124 | APP-904 | — | Scheduled Blizzard sync result/error recorded but never surfaced | APP | Low | CONFIRMED (code analysis) | core/goldintel/api/server.py:2454,2476,2482 | 01 | — | — | OPEN | 6 |
| GB-125 | ADD-901 | — | settings.quickScanBlocked is remembered but never consulted | ADD | Low | CONFIRMED (code analysis) | addon/GoldIntel/AHPanel.lua:380 | 01 | — | — | OPEN | 6 |
| GB-126 | ADD-502 | — | With 'Open beside the AH' off, closing the AH hides a window the user opened | ADD | Low | CONFIRMED (repro r02) | addon/GoldIntel/Shell.lua:835-855 | 02b | — | — | OPEN (AUCTION_HOUSE_CLOSED branch unchanged on main) | 6 |
| GB-127 | ADD-504 | — | 'Sort: name' sorts by display text ('10x' < '1x' < '2x'; '~ ' rows last) | ADD | Low | CONFIRMED (repro r04) | addon/GoldIntel/Shell.lua:164-168; AHPanel.lua:511,522,596,618 | 02b | — | — | OPEN | 6 |
| GB-128 | ADD-505 | — | Session badge restarts at every Save now (/reload) though it says 'since you logged in' | ADD | Low | CONFIRMED (repro r05) | addon/GoldIntel/Shell.lua:456-458,857 | 02b | — | — | OPEN | 6 |
| GB-129 | ADD-507 | — | Row tooltips show every number twice; 'App signal' shows the raw code ('B') | ADD | Low | CONFIRMED (repro r07, simulated tooltip) | addon/GoldIntel/Style.lua:300-305; Shell.lua:193-219; Tabs.lua:269-272; Tooltip.lua:164-170 | 02b | — | — | OPEN | 6 |
| GB-130 | ADD-508 | — | Item intel detail panel scrolls back to its first line on every refresh | ADD | Low | CONFIRMED (repro r08) | addon/GoldIntel/TabIntel.lua:165-171; Tabs.lua:437-441 | 02b | ADD-503 | — | OPEN | 6 |
| GB-131 | ADD-510 | — | Clicking a badge while the window is auto-compact switches page but keeps it hidden | ADD | Low | CONFIRMED (repro r10) | addon/GoldIntel/Shell.lua:505-507,663 | 02b | — | — | OPEN (badge click still clears only S().compact on main) | 6 |
| GB-132 | ADD-513 | — | Sidebar labels of added tabs overflow the 122 px sidebar; two 'My auctions' entries | ADD | Low | CONFIRMED (screenshot + code) | addon/GoldIntel/Shell.lua:20,702-704; TabAuctions.lua:470; TabCraft.lua:252 | 02b | — | — | OPEN (NAV_W 122 and LEFT-only label anchor unchanged on main) | 6 |
| GB-133 | ADD-514 | — | My auctions summary line truncated: live counts and '(est.)' cut off | ADD | Low | CONFIRMED (screenshot + code) | addon/GoldIntel/TabAuctions.lua:426-441,477-480 | 02b | — | — | PARTLY FIXED SINCE SNAPSHOT (865b9c7): summary is now T.fitLine (drops whole ' · ' parts, full line in a hover tooltip); the dropped part can still be the live counts | 6 |
| GB-134 | ADD-515 | — | Three different undercut counts (badge, summary, Home) | ADD | Low | CONFIRMED (screenshot + code) | addon/GoldIntel/Shell.lua:465-468; TabAuctions.lua:429,436; UI.lua:101-103 | 02b | ENG-016 | — | OPEN | 6 |
| GB-135 | ADD-517 | — | Right-click/dropdown menu not clamped to the screen | ADD | Low | CONFIRMED (code) | addon/GoldIntel/Style.lua:582-631 | 02b | — | — | OPEN (ui.menu still has no SetClampedToScreen on main) | 6 |
| GB-136 | ADD-518 | — | /gi reset clears scale/compact/lock but doesn't re-layout the open window | ADD | Low | CONFIRMED (code) | addon/GoldIntel/Options.lua:182-200 | 02b | — | — | PARTLY FIXED SINCE SNAPSHOT (865b9c7): ns.resetUI now calls ns.windows.resetAll(), whose onReset re-lays out the main window; Sh.autoCompact/dockScale are still not reset (not verified in client) | 6 |
| GB-137 | ADD-519 | — | Route: Stop clears whatever user waypoint is set; /reload leaves the game waypoint without the route | ADD | Low | POTENTIAL | addon/GoldIntel/RouteMap.lua:11,182-188 | 02b | — | — | OPEN | 6 |
| GB-138 | ADD-520 | — | App rows say 'cheapest' for a tie (live logic calls it 'matched') | ADD | Low | CONFIRMED (code + real data file) | addon/GoldIntel/TabAuctions.lua:189 | 02b | — | — | OPEN (statusText unchanged on main) | 6 |
| GB-139 | ADD-525 | — | Crafting plan summary fixed at 24 px (two lines): long summaries cut | ADD | Low | POTENTIAL | addon/GoldIntel/TabCraft.lua:279-283,156-166 | 02b | — | — | OPEN (height 24 unchanged on main) | 6 |
| GB-140 | APP-I3 | — | selftest turns off most workers but not GOLDINTEL_ADDON_DATA (throwaway server could start a DataFileWorker on the real WoW folder) | APP | Low | POTENTIAL | core/goldintel/cli.py:261-263 | 03 (Info I-3) | — | — | OPEN | 2 |
| GB-141 | ENG-012 | — | Even-split median conventions differ (lower weighted vs averaged daily, banker's rounding) | ENG | Info | CONFIRMED (repro t01/t02) | core/goldintel/market/stats.py:25-43; market/history.py:196,240 | 05 | — | — | OPEN | 3 |
| GB-142 | ENG-013 | — | gamma_quantile inaccurate for tiny shapes at low p (no financial effect) | ENG | Info | CONFIRMED (repro t05) | core/goldintel/market/demand.py:209-250 | 05 | — | — | OPEN | 3 |
| GB-143 | ENG-014 | — | crafting/leveling.plan is dead and picks the worst recipe on a zero-cost tie | ENG | Info | CONFIRMED (repro t08 E) | core/goldintel/crafting/leveling.py:83-95 | 05 | APP-907 | — | OPEN | 6 |
| GB-144 | ENG-015 | — | Configured deposit formula unreachable and has no house dimension | ENG | Info | CONFIRMED (code) | core/goldintel/fees.py:47-61,87-100; market/expiry.py:203-214 | 05 | — | — | OPEN | 3 |
| GB-145 | INT-018 | — | Real data file carries two account keys for one WTF account: GoldIntelDB apparently reset once (no app-side detection) | INT | Info | UNVERIFIED (SV not readable) | evidence/GoldIntelData.lua (ack); addon/GoldIntel/Core.lua:156 | 04, 02a (observation) | — | GI-067 (old -0 keys remain) | OPEN | 2 |
| GB-146 | INT-019 | — | Version skew: installed addon older than main (D.unverified missing; Core.lua relabels a newer SV schema as 2) | INT | Info | CONFIRMED (code + inst.sha) | addon/GoldIntel/Core.lua:131-136; Data.lua (installed 09a462a) | 04, 02a (mixed-install note) | — | — | OPEN | 2 |
| GB-147 | INT-020 | — | 'Save now ... You also get the app's newest prices' is not what happens (no build after an import) | INT | Info | HIGH CONFIDENCE (code) | addon/GoldIntel/Core.lua:249; core/goldintel/companion/datafile.py:899-907; autowatch.py:121-131 | 04 | EDGE-010 | — | OPEN | 2 |
| GB-148 | EDGE-015 | — | Addon validates only v and markets of the data file; one wrong-typed field breaks pages and tooltips | EDGE | Info | CONFIRMED (mock e01) | addon/GoldIntel/Data.lua:37-39,74; AHPanel.lua:257,297,511; UI.lua:278; Collectors.lua:318 | 09 | INT-014 | — | OPEN | 2 |
| GB-149 | EDGE-016 | — | Ages shown in game mix the game's clock with the computer's | EDGE | Info | CONFIRMED (code analysis) | addon/GoldIntel/Data.lua:147-150,625 | 09 | APP-004 | — | OPEN | 3 |
| GB-150 | EDGE-017 | — | Interrupted writers leave orphan files (.tmp, .restoring); data-file child survives execv; no fsync before os.replace | EDGE | Info | CONFIRMED (code analysis) | core/goldintel/companion/datafile.py:547-561,803-821; backup.py:418 | 09 | INT-016, INT-003 | — | OPEN | 2 |
| GB-151 | SEC-012 | — | Keychain save falls back to the ps-visible argv form whenever the read-back differs | SEC | Info | POTENTIAL (UNVERIFIED on macOS) | core/goldintel/secrets_store.py:46-62 | 07 | — | — | OPEN | 4 |
| GB-152 | SEC-013 | — | Native Mac app opens any URL scheme from target=_blank links; non-http schemes load in-view | SEC | Info | CONFIRMED (code) | macos/GoldIntelApp.swift:91-100,113-117 | 07 | — | — | OPEN | 4 |
| GB-153 | SEC-014 | — | Discord alerts have no allowed_mentions: names with @everyone ping the channel | SEC | Info | CONFIRMED (code) | core/goldintel/alerts.py:244-254 | 07 | — | — | OPEN | 4 |
| GB-154 | PERF-014 | — | backfill.candidates reads the whole market's raw rows each run (1.74 s per market) | PERF | Info | CONFIRMED (measurement) | core/goldintel/sources/backfill.py:35-46 | 08, 06 (DB-017) | — | — | OPEN | 5 |
| GB-155 | ADD-020 | — | addonUpdateNote can mistake a pcall error message for the launched version ('Restart WoW' for no reason) | ADD | Info | CONFIRMED (code analysis) | addon/GoldIntel/Core.lua:294-302 | 02a | — | — | OPEN | 6 |
| GB-156 | ADD-521 | — | First click on a table column sorts descending, including text (Z->A) | ADD | Info | CONFIRMED (code) | addon/GoldIntel/Tabs.lua:200-205 | 02b | — | — | OPEN (s.desc = true for a new key still on main) | 6 |
| GB-157 | ADD-522 | — | A 'Cancel' button drawn (dimmed) on every My-auctions row though only one row can enable it | ADD | Info | CONFIRMED (screenshot + code) | addon/GoldIntel/TabAuctions.lua:303-307 | 02b | — | — | FIXED SINCE SNAPSHOT (865b9c7): oneAction slot, Cancel only on the row Cancel next would cancel, Check elsewhere | 6 |
| GB-158 | ADD-523 | — | 'Sold 0' badge next to 'sold, in the mailbox 12g...' (count only from a chat message) | ADD | Info | UNVERIFIED | addon/GoldIntel/Shell.lua:459-462; Extras.lua:101-118 | 02b | — | — | OPEN | 6 |
| GB-159 | ADD-524 | — | Window background lets the quest tracker read through the content | ADD | Info | POTENTIAL | addon/GoldIntel/Style.lua:19; Shell.lua:953 | 02b | — | — | PARTLY FIXED SINCE SNAPSHOT (865b9c7): default background alpha is now 1 (Style.lua C.bg); the Settings 'Background' slider still goes down to 50% and a saved u.alpha still applies | 6 |
| GB-160 | APP-905 | — | Settings accepted and stored that nothing reads or no UI sets (capital, reserve, default_market, markets.per_realm) | APP | Info | CONFIRMED | core/goldintel/api/server.py:1138-1147; services.py; markets.py:40 | 01 | — | GI-077 (accepted) | OPEN | 6 |
| GB-161 | APP-906 | — | Routes no client calls (/api/best-days, /api/deposits) | APP | Info | CONFIRMED | core/goldintel/api/server.py:153,218 | 01 | — | — | OPEN | 6 |
| GB-162 | APP-907 | — | Dead Python functions (provider_from_env, other_houses_price, LastSeenProvider, recipe_rows, resolve_market_alias, ...) | APP | Info | CONFIRMED (AST scan + coverage) | see 01 §12 APP-907 list | 01 | ENG-014 | — | OPEN | 6 |
| GB-163 | INT-901 | — | GoldIntelData top-level `recipes` is always an empty table | INT | Info | CONFIRMED | core/goldintel/companion/datafile.py:357 | 01 | — | — | OPEN | 6 |
| GB-164 | ADD-902 | — | Settings defaults never read (autoRescan, sessionAutoStop) | ADD | Info | CONFIRMED | addon/GoldIntel/Data.lua:18; Core.lua:144 | 01 | — | — | OPEN | 6 |
| GB-165 | ADD-903 | — | Dead Lua functions and a dead cache branch (A.ahRowsCached never defined: every list refresh recomputes) | ADD | Info | CONFIRMED | addon/GoldIntel/Data.lua:271,520; Farming.lua:101; Press.lua:31; AHPanel.lua:711-713; Shell.lua:349 | 01 | — | — | OPEN | 6 |
| GB-166 | APP-I2 | — | Historical 'database is locked' unhandled errors on GET /api/version\|status\|overview (older line numbers; none in the current-version part of the log) | APP | Info | UNVERIFIED (for the snapshot) | evidence/server.log (services() -> SQLiteRepository()) | 03 (Info I-2) | DB-006 | GI-017 | OPEN | 5 |

### 2.1 Notes on individual rows

- **GB-004 (APP-003):** Merged: same root cause verified in code (client posts its whole list; server computes gone = prev - items and writes cart.done tombstones). Two triggers, one fix (per-line edits or seen-keys/version).
- **GB-007 (DB-001):** APP-002 rated Medium, DB-001 High; High kept: multi-GB unplanned writes, evicts restore points, feeds low-disk skips.
- **GB-008 (EDGE-003):** DB-002 reports the same rotation order as part of its finding; canonical here.
- **GB-010 (DB-002):** APP-007 classified HIGH CONFIDENCE; DB-002 CONFIRMED (log + code).
- **GB-013 (ADD-002):** Merged: same k-per-pass mechanism verified at Mail.lua:112-117.
- **GB-014 (INT-006):** ADD-011 rated Low; Medium kept (deposit lost on the 'stop after N expiries' rule).
- **GB-016 (EDGE-004):** SEC-003 (numeric subset, Low) is contained in EDGE-004; Medium kept.
- **GB-049 (PERF-004):** 03 Info I-1 is the same observation.
- **GB-053 (APP-901):** APP-901 rated High, SEC-015 Info. Medium chosen: every hosted deploy fails, but no data loss and the user runs the Mac app, not hosted mode.
- **GB-066 (ENG-016):** 05 rates it Info/Low; Low kept.
- **GB-072 (ADD-010):** Merged: identical location and mechanism in both reports.
- **GB-080 (INT-014):** SEC-011 also notes a lone surrogate in a name raises UnicodeEncodeError on write.
- **GB-099 (DB-016):** DB-016 Info + DB-901 Low/Info merged (overlap on ingest_batch/ingest_rejection); Low kept for unbounded write-only growth.
- **GB-103 (SEC-004):** APP-008 (healthz BrokenPipe noise) is the /healthz part of SEC-004.
- **GB-140 (APP-I3):** Unnumbered Info item in 03 §2; given a register id here.
- **GB-166 (APP-I2):** Unnumbered Info item in 03 §2; given a register id here.

## 3. Totals (canonical defects)

| Severity | Count |
|---|---|
| Critical | 1 |
| High | 6 |
| Medium | 45 |
| Low | 88 |
| Info | 26 |
| **Total** | **166** |

| Classification | Count |
|---|---|
| CONFIRMED | 134 |
| HIGH CONFIDENCE | 10 |
| POTENTIAL | 19 |
| UNVERIFIED | 3 |

Classification counts use the reporter's headline class. Where a reporter wrote 'CONFIRMED mechanism / POTENTIAL trigger' (EDGE-004, DB-007) it is counted CONFIRMED; 'POTENTIAL (logic CONFIRMED in mock)' (ADD-003, ADD-006, ADD-007, ADD-004) is counted POTENTIAL.

| Area (first listed) | Count |
|---|---|
| ADD | 48 |
| APP | 28 |
| DB | 15 |
| EDGE | 17 |
| ENG | 18 |
| INT | 17 |
| PERF | 11 |
| SEC | 12 |

## 4. Observations without a GB id (not defects)

| ID | Report | What | Related |
|---|---|---|---|
| DB-008 | 06 | Blizzard snapshot write turn includes the whole 176k-row insert (design trade-off, GI-011 atomicity); recorded, not counted | PERF-012 (same measurement) |
| PERF-012 | 08 | Snapshot import cost (2.7 s write, 4.8 s pairing; 40 s under contention on the Mac) | DB-008 |
| DB-017 | 06 | Query plans of the hot statements (EXPLAIN QUERY PLAN table) | PERF-014, PERF-001 |
| PERF-013 | 08 | Raw storage per listing and retention (bounded; wide index KNOWN GI-019) | — |
| PERF-015 | 08 | Variant re-key and migrations acceptable in isolation | DB-002, DB-003 |
| PERF-016 | 08 | Addon timers and OnUpdate handlers: no defect found | — |
| 03 I-1 | 03 | warmer pre-builds; KNOWN GI-052 | merged into PERF-004 note |
| 03 I-4 | 03 | GET /api/app-update is a CSRF-guarded sensitive GET; no defect | — |
| 03 I-5 | 03 | KNOWN-IN-FLIGHT My Auctions doubled rows / unit price | see KNOWN-IN-FLIGHT |

## 5. KNOWN-IN-FLIGHT items and their status on main now

Main checked at `1ee9d57` (`git log f739b56..HEAD`: `b5c2345` "Own auctions: right unit price for commodities end to end; one row per auction in game", merged in `829c007` "Merge branch 'fix/ownedunit'"; `865b9c7` "In-game UI: readable tables, resizable and scalable windows", merged in `1ee9d57`; `d543389` mypy baseline). Verified by reading the diff and the resulting code. **No test was run on main** (read-only); the commits add `core/tests/test_owned_unit.py`, `tools/addon_test/test_owned_merge.lua` and `tools/addon_test/test_uiresize.lua`, which this audit did not execute.

| KNOWN-IN-FLIGHT item (RULES.md) | Reported in | Status on main | Evidence in the main code |
|---|---|---|---|
| My auctions doubled rows (live/app merge fails) | 02a, 02b (root-cause note), 04 (INT-008), 03 I-5 | **FIXED SINCE SNAPSHOT (b5c2345)** | `TabAuctions.lua`: `TA.isMine(r)` compares the GUID (`r.g`, new row field from `ingame/auctions.py` `_mine_row`) or the bare name (`bareName` strips a realm or a second name part); `matchLive` matches by auction id regardless of the house it was filed under, then item+qty+unit (±1c) for id-less rows. |
| App owned-auction unit price divided by quantity twice | 02a, 02b, 03, 04, 05 | **FIXED SINCE SNAPSHOT (b5c2345)** | New `core/goldintel/market/owned.py` (`commodity_status`, `resolve`); `services.my_auctions` uses `resolve(...)` for `unit`/`total` and `net = total*(1-cut)`; `calibration.track_owned` stores the whole-auction buyout. Addon `ns.ownedAuctionPrice` also asks the client item cache for the stack size; `AHButton.lua` writes copper with `%.0f`. |
| Tabs.lua `place()` column overlap and clipping | 02b, 01 | **FIXED SINCE SNAPSHOT (865b9c7)** | `Tabs.lua` rewritten (+365 lines): one geometry for header labels and cells (`placeCell`), columns drop by priority (`prio`/`min`), no word wrap, cut values in the row tooltip, `T.moneyShort`. Column specs in TabAuctions/TabCraft/TabDeals/TabIntel carry `prio`/`min`/`short`. Not verified in the client. |
| Resizable / scalable windows | 02b, 01 | **FIXED SINCE SNAPSHOT (865b9c7)** | New `addon/GoldIntel/Windows.lua` (resize grip, per-window scale, saved in `settings.windows`), `Bounds.lua` `ns.keepOnScreen`; every `ui.window` registers with it. Not verified in the client. |

Related prior issue: **GI-031** (own-auction price semantics; AHButton line with unknown commodity status) — the app side now reads unit-less lines with its own item data (b5c2345); treat as FIXED on main for the app read path.

**Important for the user:** these fixes are on main only. The installed addon (0.12.0, `evidence/inst.sha`) predates even the snapshot for Data.lua/Shell.lua/Tabs.lua, so the doubled rows and 1c prices in `evidence/screenshot-myauctions.png` remain until the addon and app are updated from main.

## 6. Snapshot findings already fixed (or partly fixed) on main

Only rows verified in the main code are listed. Everything else in §2 is **still present on main**. Method: `git diff --stat f739b56 HEAD` lists 36 changed files; findings located in unchanged files are open by construction. For findings in the changed files the cited code was re-read on main and is unchanged in substance — explicitly checked: ADD-501 (`refresh()` indexes `BY[cur]`), ADD-502, ADD-503 (`SetRows` resets `offset`), ADD-504, ADD-505 (`Sh.loginMoney` on every PLAYER_LOGIN), ADD-507 (`SetItemByID` + card, raw `e.sig`), ADD-509 (`ns.nextAction` by `A.currentTab()`), ADD-510, ADD-511 (`A.target.want = d.want` after any search), ADD-512 (`ns.ah.search(d.id, d.b)` without want), ADD-513 (`NAV_W = 122`, LEFT-only label), ADD-515, ADD-516 (`st.next = i + 1`), ADD-517 (`ui.menu` not clamped), ADD-520, ADD-521, ADD-525, ADD-001 (Bounds `ackTime` unchanged; only `keepOnScreen` appended), ADD-010 (Extras.lua:202 handler still before the local), ADD-012, ADD-017, ENG-006 (`DURATIONS_S` unchanged), INT-020 (prompt text unchanged).

| GB | ID | Status | What changed / what remains |
|---|---|---|---|
| GB-157 | ADD-522 | FIXED SINCE SNAPSHOT (865b9c7) | `oneAction = true` on the My auctions table: Cancel only on the row Cancel next would cancel, Check on the others. |
| GB-133 | ADD-514 | PARTLY FIXED (865b9c7) | Summary is `T.fitLine`: drops whole " · " parts that don't fit and shows the full line on hover. The live-counts part can still be the one dropped. |
| GB-136 | ADD-518 | PARTLY FIXED (865b9c7) | `ns.resetUI` calls `ns.windows.resetAll()` → `Wn.reset` → the main window's `onReset` → `layout()`/`redock()`. `Sh.autoCompact`/`Sh.dockScale` not reset; Settings row refresh not checked. |
| GB-159 | ADD-524 | PARTLY FIXED (865b9c7) | `Style.lua` `C.bg` alpha 0.97 → 1 (opaque by default). The Background slider still allows 50% and a saved `u.alpha` still applies. |
| GB-031 | INT-008 | PARTLY FIXED (b5c2345) | My auctions merge by GUID / bare name. Still open: `TabCraft.lua:37-41` `myIndex` compares `c.n == UnitName("player")`; `Extras.lua` mail plan compares `it.to ~= me` and types `prep.to` ("Name Surname") into the recipient box; `importer.py:511-513` still stores "Name Surname". |
| GB-066 | ENG-016 | OPEN | b5c2345 fixed the unit, but `cheapest = a.current_min` still includes your own auctions. |

## 7. Prior-audit (GI) items re-verified still open on the snapshot

Each was verified on the snapshot by the reporting agent; none of them is touched by the post-snapshot commits.

| GI | State | Canonical finding(s) | Reporter |
|---|---|---|---|
| GI-039 | REGRESSION / STILL-OPEN (items, npcLevels trimming dead; deposits part fixed) | ADD-001 (= INT-009) | 02a, 04 |
| GI-009 | STILL-OPEN residual (k per pass); bucket-drift part KNOWN/UNVERIFIED | ADD-002 (= INT-004); INT-005 | 02a, 04 |
| GI-069 | STILL-OPEN residual (streak boundary) | INT-006 (= ADD-011) | 04, 02a |
| GI-032 | STILL-OPEN residual (older save overwrites character facts) | INT-010 | 04 |
| GI-064 | STILL-OPEN part (child build outside the lock) | INT-016 | 04 |
| GI-070 | STILL-OPEN (bank bag index part) | ADD-021 | 02a |
| GI-087 | STILL-OPEN (parser and writer edges) | EDGE-004 (= SEC-003), INT-014 (= SEC-011) | 07, 09, 04 |
| GI-040 (audit2 ENG-016) | STILL-OPEN | ENG-017 | 05 |
| GI-108 (audit2 ENG-024) | STILL-OPEN | ENG-018 | 05 |
| GI-084 | fix bypassed (percent-encoded path) | SEC-001 | 07 |
| GI-086 | PARTIAL (backups not 0600) | SEC-005 | 07 |
| GI-026 | STILL-OPEN (Windows updates checksum-only without a signer thumbprint) | — (07 known list) | 07 |
| GI-101 | STILL-OPEN (unpinned build deps, actions by tag) | — (07 known list) | 07, 01 |
| GI-110 | STILL-OPEN (container runs as root) | — (07 known list) | 07 |
| GI-027 | PARTIAL by design (plain HTTP remote view) | — | 07 |
| GI-007 | residual (signed git updates opt-in) | — | 07 |
| GI-067 | residual: legacy `cli watch` path watches only the newest account; existing `-0` keys remain | EDGE-007, INT-018 | 09, 02a |
| GI-017 | residual (writer queue gaps) | DB-004, DB-005, DB-006 | 06 |
| GI-052 | residual cost (warm process) | PERF-004 | 08, 03 |
| GI-002 | rule broken on one page | ENG-005 | 05 |
| GI-015 | duration table not used by calibration | ENG-006 (= INT-012) | 05, 04 |
| GI-077 | residual (input validation 500s; capital/reserve accepted but unread) | APP-009, APP-905 | 03, 01 |
| GI-008 | family (unsaved searches) | ADD-006 | 02a |
| GI-102, GI-103, GI-065 | KNOWN (not re-reported) | — | 02a, 04 |

Reported fixed on the snapshot by the agents (not open): GI-001, GI-016, GI-019, GI-021, GI-034, GI-035, GI-036, GI-062, GI-072, GI-074, GI-075, GI-076, GI-089, GI-104 (02a, 06); GI-085 effectively fixed in code although ISSUE_STATUS says OPEN (07).

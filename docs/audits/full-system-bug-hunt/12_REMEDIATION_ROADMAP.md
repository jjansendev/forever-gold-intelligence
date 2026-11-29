# 12 — Remediation roadmap (proposal only, nothing implemented)

> **Status: awaiting your approval.** This is a plan. No source, config, schema, dependency or test has been changed by this audit. Each work item below names the master ids (GB-###, see 10_MASTER_BUG_REGISTER.md) it closes, the files, the approach in one or two lines, the risk of the change, acceptance criteria, tests to add, and in-client checks. Items marked **[DECISION]** need a choice from you before work starts.

Baseline for every item: work on a branch from current main (`1ee9d57` or later), keep `pytest` (1063+ passing; APP-908 fixed in 7.1), `tools/luarun.py` (232+), ruff, the mypy ratchet and `gen_api_docs --check` green. The in-flight fixes already on main (doubled My-auctions rows, owned unit price, Tabs layout, resizable windows; 10 §5) are prerequisites, not part of this plan.

Phase order = priority: 1 money-losing + data loss + backup safety → 2 integrity/sync → 3 correctness of numbers → 4 security → 5 performance → 6 UX/low → 7 tests/CI. Items inside a phase are independent unless "Depends on" says otherwise.

---

## Phase 1 — Money-losing actions, data loss, backup safety

### 1.1 Flip history guards (GB-001 ENG-001, GB-017 ENG-002)
- **Files:** `core/goldintel/market/history.py` (summary), `market/quote.py` (`_median`), `flipping/engine.py` (gate, provisional conf), `services.py:400` consumer.
- **Approach:** return `days_30d = len(vals30)` from `summary()` and use it for every min-days guard and label; treat `volatility_30d is None` as a gate failure (or unknown → penalised) for strategies with a volatility limit; pass the scaled provisional `conf` to `strategy_gate`. Consider a SUSPECT_ROI guard like cross-AH (300%). **[DECISION]** reject vs. penalise a None volatility; whether short-history mode should keep its lowered threshold explicitly.
- **Risk:** Medium — fewer flips shown; Scorecard replay (GI-048) uses the same gate, so historical scores change.
- **Acceptance:** the 05 t03 example (one 900c day over 100c history) is rejected "needs 7+ days of history (have 1)"; a 0.19-confidence provisional row is rejected under balanced (0.4).
- **Tests:** port `work/engine/t02_history_quote.py`, `t03_flips.py` (a, b) into `test_engine_logic.py`.
- **In-client:** none.

### 1.2 Next-action key does what the visible button does (GB-002 ADD-509)
- **Files:** `addon/GoldIntel/Selling.lua:830-837`, `Shell.lua` (action bar handler), `AHPanel.lua:664`.
- **Approach:** when the window is shown, route `ns.nextAction` through the window's current action-bar main handler (respecting its enabled state); fall back to list logic only when the window is hidden.
- **Risk:** Low-Medium (key behaviour changes; users relying on the old mapping).
- **Acceptance:** `work/addonui/r09_next_key_on_tabs.lua` prints the same action for key and button on every page.
- **Tests:** Lua test per page (Home, Scan, Farm, Route, Settings, 4 added tabs, AH pages).
- **In-client:** 02b check 1 (My auctions after Sell: Next key must not post).

### 1.3 Buy quantity integrity (GB-003 ADD-511, GB-005 ADD-512, GB-071 ADD-516)
- **Files:** `Shell.lua:259,305-307`, `UI.lua:116-118`, `AHPanel.lua:197-209`, `TabCraft.lua:434-441`, `TabDeals.lua:272-274`, `TabIntel.lua:269`.
- **Approach:** set `A.target.want` only when `A.search` returned true; pass the deal's `u` as `want` from Home; don't clear `ns.sell.message` after a refusal and show it in tab statuses; advance the shopping list only on success.
- **Risk:** Low.
- **Acceptance:** r11, r12, r13 reproductions show unchanged target on refusal, Home deal want = d.u, material not skipped.
- **Tests:** the three repro scripts as Lua tests.
- **In-client:** click two rows quickly at a busy AH; the bar shows "AH busy" and Buy keeps the first item's quantity.

### 1.4 Cart: never delete lines the page didn't see (GB-004 APP-003+INT-001, GB-070 APP-014, GB-036 APP-001)
- **Files:** `web/app.js` (Cart.load/save/add, recheck 2044-2045, id parsing 865/981/1658/1750/1836/1843), `core/goldintel/api/server.py:1679-1715`.
- **Approach:** client sends the keys it loaded (or a cart version); server computes `gone` only against those keys and refuses a save while `loaded` is false (409 → client reloads/merges); recheck refuses while unsaved; one `baseId(key)` helper (split on `|`) and `save_cart` reports dropped lines.
- **Risk:** Medium (cart protocol change; GI-068/GI-080 semantics must hold). **[DECISION]** per-line edit API vs. seen-keys on the existing POST.
- **Acceptance:** `app003_cart_wipe.js` and `cart_race.py` leave the server cart intact; variant "+ Cart" saves the base id or shows an error.
- **Tests:** pytest for `save_cart` with `seen` keys; Playwright test from `app003_cart_wipe.js` (needs 7.3).
- **In-client:** add in game, edit on an already-open dashboard page, Save now: line survives in both places.
- **Depends on:** none; do before 2.2 (cart importer).

### 1.5 Keep bought counters and cart refusals visible (GB-006 INT-003, GB-026 EDGE-009)
- **Files:** `AHPanel.lua:229-233,249,278-287`, `companion/datafile.py:504-506`, `companion/importer.py:392-401,650-653`, `Data.lua:635-645`.
- **Approach:** skip the cartBought prune unless `D.ok()`; send `bought` back in cart rows; put the cart-full warning into `receipt.msg` and print it at login; mirror `MAX_CART` in `ns.cartAddLocal`.
- **Risk:** Low.
- **Acceptance:** `t_cartbought.lua` session 3 shows 5 left (not 20); `e12` receipt carries a message.
- **Tests:** both repros as tests.
- **In-client:** none beyond a /reload with the placeholder data file.

### 1.6 Backup safety (GB-007 DB-001, GB-010 DB-002, GB-008 EDGE-003, GB-009 EDGE-002, GB-093 DB-010, GB-094 DB-011, GB-112 PERF-010)
- **Files:** `core/goldintel/backup.py`, `ingest/variants.py:123-149`, `shutdown.py`, `appupdate.py:524-529`, `flipping/scorecard.py:53-60`, `market/deposits.py:43-60`, `maintenance.py:137-145`, `db/schema.sql`, `web/app.js:3415`.
- **Approach:** fingerprint `[(v, name)]` + step source instead of `repr(MIGRATIONS)`; reuse a backup <10 min old for the re-key and stamp "backup taken"; write and verify the new copy before rotating; delete `*.partial*` at start and before a backup; drain waits for/cancels a running backup and `restart_in_place` goes through drain; sticky "pre-migrate skipped" flag in `/api/status`; move `signal_tag`/`auction_deposit` DDL into schema.sql and re-stamp after ANALYZE. **[DECISION]** default `keep` for DBs >1 GB (PERF-010 suggests 2-3).
- **Risk:** Medium (backup code is the safety net; test on copies only).
- **Acceptance:** `repro_fingerprint.py` gives one fingerprint across processes; `repro_stamp.py` shows no backup after ANALYZE; `e07` part 1 leaves no partial, part 2 leaves the old backup.
- **Tests:** extend `test_backup.py` with the e07 fault-injection cases and a two-process fingerprint test.
- **In-client:** none (Mac: watch `server.log` across an update restart: one pre-migrate backup only).

### 1.7 Clock sanity in maintenance and backups (GB-011 EDGE-001, GB-074 EDGE-008)
- **Files:** `maintenance.py:55-75`, `backup.py:98,154,219-229,275-276`, `companion/importer.py:912-945,1026-1053`.
- **Approach:** clamp `now` to `max(last.at, newest observed_at) + a few days`; treat `last.at > now` as "run now"; ignore future-dated backups in rotation, `maybe_daily`, `before_migrate`; clamp state record times to `savedAt + skew`.
- **Risk:** Low-Medium.
- **Acceptance:** `e05_clock_jump.py` keeps raw rows within the newest data window and resumes maintenance after correction; `e04` accepts the corrected save.
- **Tests:** both repros as pytest.
- **In-client:** none.

### 1.8 Re-key resumability (GB-012 DB-003)
- **Files:** `ingest/variants.py:85-138`.
- **Approach:** persist "phase 2 pending" with its cell list or day range, or derive the cells from canonical keys' raw rows when the stamp is missing.
- **Risk:** Medium (long-running migration).
- **Acceptance:** `repro_rekey_interrupt.py` yields price_daily rows for the canonical key after restart.
- **Tests:** that repro.
- **Depends on:** 1.6 (re-key backup reuse).

### 1.9 Posting/sniping money guards (GB-015 ADD-003, GB-054 ADD-007, GB-055 ADD-019, GB-056 ADD-009)
- **Files:** `AHPanel.lua:79-95,120-126`, `Selling.lua:225-232,309-312`, `Deposits.lua:86-93`, `Sniper.lua:31-35,100-110`.
- **Approach:** treat `quantity - numOwnerItems` as other sellers' units; return nil for `Enum.ItemCommodityStatus.Unknown`; lot = 1 until a search confirms units under max; skip `D.seen` for your own listing.
- **Risk:** Low (ADD-003 depends on Forever's grouping).
- **Acceptance:** t06 reports a tie at 90c and 20 buyable; t07 (a, c) fixed.
- **Tests:** t06, t07 as Lua tests.
- **In-client:** **C-24** (list 1 unit at a used price, dump `GetCommoditySearchResultInfo`) before merging ADD-003.

### 1.10 Expire-streak boundary (GB-014 INT-006+ADD-011)
- **Files:** `addon/GoldIntel/Selling.lua:102-120`.
- **Approach:** filter on the record time `rt > since` (the time the ack is defined on), not the estimated arrival `t`.
- **Risk:** Low.
- **Acceptance:** `work/integration/t_streak_boundary.lua` gives `ns.expireStreak = 3`.
- **Tests:** that repro as a Lua test.
- **In-client:** log in to a mailbox with expiries, open it, Post next on that item: it stops at the configured N.

---

## Phase 2 — Integrity and sync

### 2.1 Stable mail identity (GB-013 ADD-002+INT-004, GB-021 INT-005, GB-082 ADD-015)
- **Files:** `addon/GoldIntel/Mail.lua:24-34,50-60,66,109-123`, `companion/importer.py:1070-1077`.
- **Approach:** key each mail by fields that survive taking other mail (invoice ETA/daysLeft rounding plus amount) or count per pass relative to keys already seen; tolerate ±1 bucket; invalidate the name index on `catalogItem`/`readRow`. **[DECISION]** migration of existing `mailSeen` keys (re-key vs. accept one-time overlap).
- **Risk:** Medium-High (both sides of the contract; double counting if wrong).
- **Acceptance:** t03 and t_mail_dupes record 3 / 2 distinct sales; one sale over two visits is stored once.
- **Tests:** t03_mail_k_collect.lua, t_mail_dupes.lua, scenarios.py (INT-005 part).
- **In-client:** keep one sale mail in the box, open the mailbox 20 times over a day (04 INT-005).

### 2.2 Cart and request sync (GB-025 INT-002, GB-075 EDGE-010, GB-147 INT-020)
- **Files:** `companion/importer.py:648`, `AHPanel.lua:240-246`, `TabCraft.lua:56-57`, `companion/ingame/auctions.py:39-42,228,255`, `TabAuctions.lua:28-69`, `datafile.py:899-907`, `autowatch.py:121-131`, `Core.lua:249`.
- **Approach:** merge q/max of game-origin keys by a per-line `t`; key `done` per `accountKey`; trigger a quick write after an import; reword the Save-now prompt.
- **Risk:** Medium. **Depends on:** 1.4.
- **Acceptance:** scenarios.py q=40; e14 exports all of account A's done keys.
- **Tests:** those repros.

### 2.3 Poison-record tolerant import (GB-016 EDGE-004+SEC-003, GB-080 INT-014+SEC-011, GB-148 EDGE-015)
- **Files:** `companion/importer.py` (`_Atomic.section`, `_int`, typed helpers), `svparser.py:19,75-85,143`, `datafile.py:717-742`, `Data.lua:37-39`.
- **Approach:** one `_str/_int` helper with 64-bit range; skip and count bad records; whole-import rollback only for DB errors; parser rejects non-finite/over-long numbers and unhashable keys with SVParseError; `to_lua` writes non-finite as nil and rejects bool keys; addon validates field types of the data file.
- **Risk:** Low-Medium.
- **Acceptance:** e03 fuzz: 0 of 73 abort the import; svparse_cases all give per-record warnings; nonfinite.py file loads.
- **Tests:** e03 fuzz as a parametrised pytest; lua_roundtrip.
- **In-client:** **C-23 / IC-1** (how Forever writes `math.huge` / secret values).

### 2.4 Bounds and SV growth (GB-032 ADD-001+INT-009, GB-084 ADD-018)
- **Files:** `addon/GoldIntel/Bounds.lua:19-26`, `World.lua:56-61`.
- **Approach:** `ackTime()` uses `ns.ackFor(db)` (keep the `> savedAt` guard); count dropped positions in `account.capped`.
- **Risk:** Low (first run after the fix trims a large backlog: check login time).
- **Acceptance:** t02 with the real file shape trims to caps; `svSizeText` shows positions capped.
- **Tests:** add a format-2 ack case to `test_bounds.lua`.
- **In-client:** `/gi size` before and after one login with the fix.

### 2.5 Character identity (GB-031 INT-008 remainder, GB-096 DB-013, GB-076 INT-010)
- **Files:** `companion/importer.py:511-517`, `services.py:1896-1926`, `datafile.py:766-772`, `ingame/crafting.py`, `TabCraft.lua:37-41`, `Extras.lua:273-277,321`, `db/app_repo.py:116-118`.
- **Approach:** carry the GUID (and plain name) in every app→game character reference, compare GUIDs in game (as b5c2345 did for My auctions); group holdings by `character_id`; time-guard character facts with `info.t`.
- **Risk:** Low-Medium (contract field addition; old addons ignore it).
- **Acceptance:** `t_names.lua` with the real file: `myIndex = 1`, mail plan treats your own character as yourself and types the plain name.
- **In-client:** mail plan to an alt with a surname.

### 2.6 Start paths and single instance (GB-020 EDGE-005, GB-022 EDGE-006, GB-040 EDGE-007, GB-118 APP-018, GB-119 APP-019, GB-102 EDGE-014, GB-140 APP-I3)
- **Files:** `cli.py:152-229,261-263`, `api/server.py:2079-2080,2576-2586`, `backup.py:398-425`, `start-mac.command`, `companion/importer.py:1189-1219`, `macos/GoldIntelApp.swift:40-55`, `macos/app-launcher.sh`, `db/repository.py:226-236`.
- **Approach:** `flock` the pidfile for the process lifetime before any guard/restore; bind the socket before building `App`; `api.server.main()` calls `cli.serve_safely`; `start-mac.command` uses `serve --watch` and retire `cli watch`; prelaunch synchronous with timeout; migrated-cache key includes `st_ctime_ns`/probe; selftest disables `GOLDINTEL_ADDON_DATA`. **[DECISION]** remove `cli watch` or keep it hardened.
- **Risk:** Medium (start-up path on Mac/Windows; Windows has no pidfile check).
- **Acceptance:** e10b: second start says "already running" and doesn't touch the pidfile; e13: restore not applied by the second process; e06: watcher survives a partial file.
- **Tests:** e10b/e13/e06 as integration tests (subprocess).
- **In-client:** none (Mac: open the app while the LaunchAgent restarts).

### 2.7 Other sync and state defects (GB-018 APP-006, GB-023 DB-004, GB-024 DB-007, GB-033 ADD-006, GB-068 APP-011, GB-069 APP-013, GB-077 INT-011, GB-078 INT-015, GB-079 INT-016, GB-081 INT-017, GB-083 ADD-008, GB-085 ADD-021, GB-097 DB-014, GB-098 DB-015, GB-145 INT-018, GB-146 INT-019, GB-150 EDGE-017)
- **Files / approach (one line each):**
  - APP-006 `web/app.js:3659-3714`, `server.py:1757-1766`: add `GET /api/shopping-list`, load from server, save only after an edit.
  - DB-004 `maintenance.py`, `writer.py:202-214`, `app_repo.set_setting`, `house_match.merge_house`, `community.py`, `hub.py`: route every write through `background()`/`user_write`; bypass path waits while Compact holds the pause.
  - DB-007 `repository.py:445-447`: `foreign_key_check(<table>)` for the rebuilt table and its referrers.
  - ADD-006 `AHPanel.lua:151-170`, `Core.lua:182`: flush searches (and a partial full scan) on PLAYER_LOGOUT.
  - APP-011/013 `web/app.js:1908-1911,4508`: `refreshAll()` after import; `houseOf()` returns null and the add is refused with a message.
  - INT-011 `autowatch.py:111-156`: record the pre-read signature as the failed one.
  - INT-015 `AHButton.lua:125-129`, `importer.py:898-926`: per-house `t`.
  - INT-016/EDGE-017 `datafile.py:547-561,792-821,864-921`: child writes a temp path; parent swaps under `_lock` with the cache; fsync before replace; clean orphan temps at start.
  - INT-017 `datafile.py:813-819`: return the section report in the child's JSON and log it.
  - ADD-008 `Scanner.lua:151-153,255-257`: record `lastReplicateT` on a late answer, accept it within minutes.
  - ADD-021 `Collectors.lua:351-371`: bank bags from `ns.lastBag() + 1` or `Enum.BagIndex` (after **C-12**).
  - DB-014 `ingest/service.py:62-103`: re-check inside the turn / treat the UNIQUE error as duplicate.
  - DB-015 `server.py:880-886,1318-1325,1802-1806`: one `user_write`/`set_settings_atomic` per handler.
  - INT-018/INT-019: detect an accountKey change and tell the user; keep `db.schema = max(own, stored)`; bump `vm` when markets gain semantics.
- **Risk:** Low-Medium individually. DB-004 and DB-007 Medium (migration/locking).
- **Acceptance:** each finding's repro (03/04/06/09 scripts) no longer reproduces.

---

## Phase 3 — Correctness of numbers

### 3.1 Valuation and income (GB-027 ENG-004, GB-028 ENG-005, GB-029 ENG-003, GB-057 ENG-007, GB-058 INT-013, GB-038 APP-005)
- **Files:** `worth.py`, `farming/route_value.py:98`, `farming/realized.py:34-39,105`, `posting.py:116-122,255-263`, `flipping/scorecard.py:144-150,195-196`, `Selling.lua:150-156`, `services.py:2562-2565`, `web/app.js:2980-2981`.
- **Approach:** worth uses `TrustModel.sell_price`; routes use `SellQuoteProvider(allow_stale)`; realised = gross − cut (reuse `_proceeds`); leave the refunded deposit out of the cost floor (or add expected deposit loss un-grossed) in app and addon together; send `cb` unrounded or per stack; portfolio sums cost only of live positions. **[DECISION]** whether the cost floor should include expected (not refunded) deposit loss.
- **Risk:** Medium — visible numbers change; app and addon must change together for ENG-007/INT-013.
- **Acceptance:** t09 → 100,000c; t08 A → 9,500; t08 C → 1,053c (or 1,113c by decision); t08 F → 400c; app005 → Unrealized excludes stale.
- **In-client:** **deposit refunded on sale on Forever** (05 §3) before 3.1's ENG-007 part.

### 3.2 Market statistics (GB-059 ENG-017, GB-060 ENG-018, GB-062 ENG-008, GB-063 ENG-009, GB-064 ENG-010, GB-065 ENG-011, GB-066 ENG-016, GB-141 ENG-012, GB-142 ENG-013, GB-144 ENG-015)
- **Files:** `market/stats.py`, `flipping/crossah.py:119-125`, `flipping/engine.py:269,321-326`, `crafting/ranking.py:130`, `market/lifecycle.py` + `data-repo/lifecycle.py`, `market/demand.py`, `market/expiry.py:300`, `services.py:587-593`, `fees.py`.
- **Approach:** 10× rule with 2 listings; sell price = min of kept listings; `is None` checks; tier-by-tier allocation; include `invisible` in `sales_hi` (both copies); "prior only" demand label; exclude own auction ids from "cheapest"; one median convention; gamma small-shape start; expose or remove the deposit formula. **[DECISION]** ENG-015 expose vs. remove.
- **Risk:** Low-Medium (changes rankings).
- **Acceptance:** 05 t01/t03/t05/t08 expected outputs.

### 3.3 Durations and calibration (GB-034 ADD-004, GB-061 ENG-006+INT-012)
- **Files:** `Deposits.lua:197-219`, `market/calibration.py:43,332-337`.
- **Approach:** only accept an auctionID absent before the post (or AUCTION_HOUSE_AUCTION_CREATED's id); need two agreeing samples to override a label; calibration reads `durations.table(repo)`.
- **Depends on:** **C-01** in client first (what code 2 lasts).
- **Acceptance:** t09_duration_owned records nothing for the old auction; t08 B gives 8 h / 1 h before.

### 3.4 Display numbers and defaults (GB-030 INT-007, GB-039 APP-004, GB-067 APP-012, GB-095 DB-012, GB-100 EDGE-011, GB-149 EDGE-016, GB-035 ADD-005, GB-088 ADD-012)
- **Approach:** export `vendor_buy_prices()` (per unit, latest); send `observed_at`/`built_at` and compute ages in the browser; `fmtGold()` for editable defaults; filter leveling `have` by character; pass the IANA zone to the in-game build; show clock skew next to file age; skip linked/guild/NPC profession windows and rebuild recipe sets per profession; `C_Item.GetItemInfoInstant` first.
- **In-client:** profession link from chat (ADD-005); `GetItemInfoInstant` presence (ADD-012); IC-4 clock skew.

---

## Phase 4 — Security

### 4.1 One path for checks and routing (GB-041 SEC-001)
- **Files:** `api/server.py:2011-2034`, `api/httpguard.py:37-39`, `api/remote.py:40,225-227`.
- **Approach:** unquote once at the top of `_handle` and use that string everywhere (or 400 on `%` in `/api/`).
- **Risk:** Low. **Acceptance:** `main_encoded_get.sh`/`remote_bypass.py` all 403.
- **Tests:** add encoded-path cases to `test_csrf.py` and `test_remote_hardening.py`.

### 4.2 Local authentication (GB-042 SEC-002) **[DECISION]**
- **Approach:** per-install secret in a 0600 file; the launcher/native app passes it (HttpOnly cookie via one-time URL); required on `/api/*` with CSRF on top. Decision: whether a multi-user machine is in your threat model; it changes the Mac app, the Windows launcher and Chrome `--app` start.
- **Risk:** Medium-High (every client path must carry the secret). **Acceptance:** `local_user_writes.sh` gets 401.

### 4.3 Hardening batch (GB-103 SEC-004+APP-008, GB-104 SEC-005, GB-105 SEC-006, GB-106 SEC-007, GB-107 SEC-008, GB-101 EDGE-013, GB-108 SEC-009, GB-109 SEC-010, GB-151 SEC-012, GB-152 SEC-013, GB-153 SEC-014)
- **Approach:** `handle_error` override + `/healthz` inside the try + scrub old logs; backups 0700/0600; remote listener on `AppServer` and cookie check before DB open; global pairing limiter reserve; truncate-then-escape + argv + return codes for mac and windows notifications; exact-host check and no redirects for `watch --remote`; HMAC with key outside the DB + VACUUM after purge (**[DECISION]** wording/semantics of "Forget"); Keychain: fail instead of argv fallback; http(s) only in the Mac app; `allowed_mentions: {parse: []}`.
- **Prior audit still open (not GB):** GI-026 signing, GI-101 pinned build deps, GI-110 non-root container, GI-007 signed updates opt-in — **[DECISION]** each.

---

## Phase 5 — Performance

### 5.1 Inventory history (GB-019 PERF-001, GB-099 DB-016 part)
- **Files:** `companion/ingame/intel.py:101-113`, `services.py:725-728`, `companion/importer.py:913-926`.
- **Approach:** JOIN/`ROW_NUMBER()` form for latest holdings; keep only the newest N snapshots per (character, location). **[DECISION]** N (history needed by any chart?).
- **Acceptance:** `bench_inventory.py` 30 snapshots: `_held` < 50 ms.

### 5.2 Writer fairness and diagnostics (GB-043 DB-006+PERF-007, GB-044 DB-005, GB-121 APP-021, GB-166 APP-I2)
- **Approach:** `handoff` yields to equal-priority waiters after N s (round-robin) or one turn per slice in `refresh_rollups`; watchdog clock starts after the first write returns and tracks VACUUM/ANALYZE; paint the dashboard shell before `/api/status`.
- **Acceptance:** `repro_writer_starve.py` wait < 1 s; `repro_watchdog.py` names the holder.

### 5.3 Build and page cost (GB-047 PERF-002, GB-048 PERF-003, GB-049 PERF-004, GB-050 PERF-005, GB-111 PERF-009, GB-154 PERF-014)
- **Approach:** memoise the slim crafting result; per-house bulk queries for latest times / 24 h counts / external_daily / demand2; skip full rebuilds when only user state changed; debounce the warmer on "data settled"; memo key excludes ahfyi; backfill candidates from `price_daily`.
- **Acceptance:** `bench_datafile.py` query count down by an order of magnitude; `memo_check.py` crafting memo entries = 1.

### 5.4 Prune and storage (GB-051 PERF-006, GB-092 DB-009, GB-112 PERF-010 (also 1.6), GB-113 PERF-011, GB-110 PERF-008, GB-120 APP-020)
- **Approach:** row-bounded delete slices with handoff; weekly unbounded prune via the batch index; stat before opening the DB in autowatch; lock `_touch`/`_invalidate`; single-flight own-sync. **[DECISION]** `auto_vacuum=INCREMENTAL` on new DBs.

---

## Phase 6 — UX and low-severity

### 6.1 Addon window and lists (GB-045 ADD-503, GB-046 ADD-501, GB-126 ADD-502, GB-127 ADD-504, GB-128 ADD-505, GB-129 ADD-507, GB-130 ADD-508, GB-131 ADD-510, GB-132 ADD-513, GB-133 ADD-514, GB-134 ADD-515, GB-135 ADD-517, GB-136 ADD-518, GB-137 ADD-519, GB-138 ADD-520, GB-139 ADD-525, GB-156 ADD-521, GB-158 ADD-523, GB-159 ADD-524)
- **Approach (02b suggested fixes):** keep the scroll offset when the section is unchanged; return early in `refresh()` when `BY[cur]` is nil; AH close respects the panel option; sort on item name; persist login money per character; tooltips add only row-specific lines and map `e.sig`; clear `Sh.autoCompact` on badge click; shorter sidebar labels; two-line summary or live counts in the header; one undercut definition with scope words; `menu:SetClampedToScreen(true)`; reset `autoCompact`/`dockScale` on `/gi reset`; clear only the addon's own waypoint; "matched" on ties; auto-height crafting summary; ascending first sort for text; sold-count fallback from mail; background slider floor ~0.85 (**[DECISION]**).
- **Note:** ADD-514, ADD-518, ADD-524 are partly fixed on main (865b9c7); ADD-522 (GB-157) is fixed — verify only.
- **Tests:** r01-r13 repros as Lua tests; `test_uiresize.lua` stays green.
- **In-client:** 02b checks 2-5.

### 6.2 Addon robustness (GB-072 ADD-010+ADD-506, GB-073 EDGE-012, GB-086 ADD-022, GB-087 ADD-017, GB-089 ADD-013, GB-090 ADD-014, GB-091 ADD-016, GB-125 ADD-901, GB-155 ADD-020)
- **Approach:** declare `local pending, prep` above Extras.lua:202 and clear `pending` too; count collected gold from the money delta; early return when `ns.char()` is nil; compare with the `ADDON` vararg; `ns.ahReady()` before every request and handle THROTTLED_MESSAGE_DROPPED (feature-detected); document or defer CancelCommoditiesPurchase; accept browse results only in sniper states; consult `quickScanBlocked`; check pcall's first return.
- **In-client:** AUCTION_HOUSE_THROTTLED_MESSAGE_DROPPED exists; IC-3 mail delay.

### 6.3 Dashboard and API (GB-037 APP-010, GB-114 APP-009, GB-115 APP-015, GB-116 APP-016, GB-117 APP-017, GB-122 APP-902, GB-123 APP-903, GB-124 APP-904)
- **Approach:** try/catch + toast + re-render from the server answer on every control; 400 with field names for ValueError/KeyError; stop polls when detached or after N failures; mark seen only the deals shown; fix the cart card filter/sort; persist `flip_strategy`; a user-costs editor or hide the option (**[DECISION]**); surface `last_scheduled_sync`.

### 6.4 Dead code and wiring (GB-143 ENG-014, GB-160 APP-905, GB-161 APP-906, GB-162 APP-907, GB-163 INT-901, GB-164 ADD-902, GB-165 ADD-903, GB-099 DB-016 orphan tables)
- **Approach:** remove or wire each item listed in 01 §12 (note `other_houses_price`, `LastSeenProvider` and `A.ahRowsCached` may have been meant to be wired: **[DECISION]**); drop or archive orphan tables in a numbered migration; prune `ingest_batch`/`ingest_rejection`.
- **Risk:** Low (migration for tables: Medium).

---

## Phase 7 — Tests and CI gaps

### 7.1 Fix the flaky test (GB-052 APP-908)
- `core/tests/test_writer_perf.py:735`: compare `_clockless(...) == _clockless(want)`. Acceptance: 20 consecutive passes.

### 7.2 Build the hosted image in CI (GB-053 APP-901+SEC-015)
- `.dockerignore`: add `!addon/GoldIntel/GoldIntel.toc`; add a `docker build` job. **[DECISION]** whether hosted mode is still supported at all.

### 7.3 Coverage gaps from 11 §7 and this audit
- Dashboard JS tests in CI (Playwright or a DOM-less harness) — needed for 1.4, 2.7 (APP-006), 6.3.
- Worker loops, restart/update paths, CLI single-instance guard (2.6), advisor tool functions.
- Real Lua 5.1 locally (CI has it); `lua_lint.py` without arguments should fail, not check 0 files.
- Inspect the 34 uninspected and 25 partially-read files (AUDIT_PROGRESS gaps), notably `cartcheck.py`, `gear/rules.py`, `sources/own_sync.py`, `sources/catalog_fetch.py`, `sources/blizzard.py`, `crafting/budget.py`, and `services.py` end to end; review the assertions of the 121 executed-only test files.
- Add every repro script cited in 10 as a regression test when its fix lands.
- RELEASE_CHECKLIST: add C-23, C-24, IC-1..IC-5 and the 02b checks.

---

## Additions after verification (GB-167 … GB-192, from 13/14 and verify) — proposal only

Appended by the verify agent (`15_COMPLETENESS_VERIFICATION.md`); the phases above are unchanged. Each item names the phase it joins.

### A.1 Phase 7, first — make CI able to go green (GB-172 TEST-Q-001, GB-173 VER-001)
- `fetch-depth: 0` on the test checkouts (ci.yml, windows-installer.yml build job), or skip the historical-schema test when `git rev-parse --is-shallow-repository` is true.
- `tabharness.lua:41`: use `(loadstring or load)(SCRIPT, "script")` so the harness runs on real Lua 5.1.
- **Why first:** the real GitHub Actions history shows every 'Tests' run failing (12 failures per Python version) and the Windows nightly build skipped. The roadmap's dependency "everything → a green CI gate" (7.1) cannot be met until both are fixed. Fixing only one leaves CI red.
- Then 7.1 (GB-052), plus GB-185 (TEST-Q-004: mark wall-clock tests `perf`), GB-187 (TEST-Q-005), GB-186 (GAP-011 bench tool).

### A.2 Phase 1 — money-misleading displays
- **GB-167 (GAP-001)** joins 1.4 (cart): in `recheck`, compare like with like (the quote's buy value when the line was priced from it, or store the raw value too). Add a non-live test case (TEST-Q-006).
- **GB-174 (SVC-008)** joins 1.1/3.1: apply `DepositRisk` to the AH leg of swing, disenchant finder, vendor flips and shopping list, or state "deposits not included" on those pages. Decide together with decision 6 (cost floor and deposits).

### A.3 Phase 3 — correctness of numbers
- **GB-168 (GAP-003)** advisor grounding: ground only on money-typed fields; slack relative to the value. Add a negative test.
- **GB-169 (GAP-002)** gear: map `*_rating` keys to the weight keys; needs in-client check V-02 first.
- **GB-170 (SVC-002 + SVC-011)** My auctions: one rule with alerts.py (`ends = seen_at + time_left`, capped 48 h); exclude ended rows from totals; show remaining time. Coordinate with the in-flight My auctions work on main (b5c2345).
- **GB-171 (SVC-001)** scorecard: require `hi` and an `at_h` from a day > d0.
- **GB-175 (GAP-009)** scorecard replay look-ahead; **GB-177 (GAP-005)** craft tracker stock cap; **GB-178 (SVC-007)** `table_for` in my_items; **GB-176 (SVC-009)** realm/faction scoping (with 2.5 identity).

### A.4 Phase 2 — integrity and sync
- **GB-179 (GAP-008)** own-house sync region. GAP-010 is now part of GB-098 (2.7), SVC-006/SVC-010 part of GB-114 (6.3).

### A.5 Phase 5 — performance
- **GB-184 (SVC-003 + SVC-004)** canonical memo key (bind the signature, freeze sets/dicts); together with GB-047 in 5.3 (otherwise crafting is still never memoised).
- **GB-183 (GAP-004)** one crafting build per house in the in-game section (with 5.3).
- **GB-188 (GAP-012)**, **GB-189 (GAP-013)**, **GB-192 (SVC-012)**.

### A.6 Phase 6 — UX and low severity
- **GB-180 (SVC-005)**, **GB-181 (GAP-006)**, **GB-182 (GAP-007)**, **GB-190 (GAP-014)**, **GB-191 (GAP-015)**.
- 6.1: GB-130 is merged into GB-045 (one `Tabs.lua` SetRows fix).
- Tests that encode defects must change with the fix: GB-057 (`test_strategy_v2.py:227-229`), GB-156 (`test_tabs.lua:142`), GB-125 (`test_ahpanel.lua:98`, `test_press.lua:162`).

### A.7 New in-client checks
- V-01 (GB-055) browse `totalQuantity` semantics; V-02 (GB-169) `GetItemStats` rating keys. See 02 §8.1.

**Still nothing implemented. Awaiting your approval.**

## Additions after the last gap pass (GB-193 … GB-201, from 16_GAP_LAST) — proposal only

Appended by the gaplast agent; the phases and A.1–A.7 above are unchanged. Each item names the phase it joins.

### B.1 Phase 3 — correctness of numbers (signals)
- **GB-193 (LAST-002)** joins 3.2: dips on short history. Seed the EWMA with the mean/median of the first days (or require about span/2 points); when fewer than `DECLINE_MIN_DAYS` days exist, label the answer rough or run a shorter trend test. Add a regression test with a steady −3 %/day series on 5–6 days (`work/gaplast/w02_dips_trend.py` is a ready template). **First of this block:** it presents falling items as buying chances.
- **GB-194 (LAST-001)** joins 3.2: shortage watch. Per item, use the newest batch whose scope covers it (one source family per house), and treat items of a stale or missing scope as unknown, not 0. Restore the `status='ok'`/`source!='ahfyi'` filters in the second lookup. Test: addon full scan + Blizzard snapshot of the same house (`w01_shortage_scopes.py`).
- **GB-196 (LAST-004)** joins 3.2: `house_sizes` on finished days only.
- **GB-195 (LAST-003)** joins 3.2: mark `price_hourly_batch.sales` when demand.py declines a pair (out of order / first snapshot), and check-and-mark in one write transaction.
- **GB-198 (LAST-006)** joins 3.4 (with GB-100): label buckets "hh:30–hh:30" in non-whole-hour zones.

### B.2 Phase 3 — gear data (with A.3 GB-169)
- **GB-197 (LAST-005)**: read `EffectBasePointsF` for equip auras in `data-repo/recipes.py` (fallback to `EffectBasePoints` + die sides), log the SpellEffect columns, and add a TriggerType=1 case to `test_recipes_pipeline.py`. Do the offline check **D-01** first (SpellEffect CSV header for build 1.60.1.71139; count of on-equip item effects). The fix lives in the data repo's pipeline; a regenerated `recipes.json.gz` reaches users through the hub sync and the bundled copy.

### B.3 Phase 7 — tests and tooling
- **GB-199 (LAST-007)**: tag recorded network attempts with the current test's node id, check once more at session end, and switch child processes offline (worker switches, `GIT_ALLOW_PROTOCOL=file`).
- **GB-200 (LAST-008)**: build farming_fixture's second snapshot from the first (removals, partial buys, new ids); honour the `market` argument.
- **GB-201 (LAST-009)**: `make_perf_db.py` runs `maintenance.prune(force=True)` at the end (or gets `--keep-raw`), so perf work measures production-shaped data and exercises the prune.

**Still nothing implemented. Awaiting your approval.**

## Dependencies

| Item | Depends on | Why |
|---|---|---|
| 1.8 re-key resume | 1.6 backup reuse | otherwise each retry takes another full copy |
| 2.2 cart importer | 1.4 cart save protocol | both change cart line identity |
| 2.1 mail identity | decision on `mailSeen` migration | addon and app must agree |
| 3.1 ENG-007/INT-013 | in-client deposit-refund check | app and addon change together |
| 3.3 durations | C-01 in client | the correct hours are unknown |
| 1.9 ADD-003 | C-24 in client | grouping unverified on Forever |
| 2.5 identity | b5c2345 (on main) | reuse its GUID matching |
| 6.1 UI | 865b9c7 (on main) | Tabs/Windows rewrite already landed |
| 1.4, 2.7 APP-006, 6.3 tests | 7.3 dashboard test harness | regression tests need it |
| everything | 7.1 flaky test **and A.1 (GB-172, GB-173)** | a green CI gate |
| B.2 GB-197 | offline check D-01 | the real SpellEffect column names are not available offline |

## Decisions needed from you

1. ENG-001/002: reject or penalise unknown volatility; keep a lowered threshold for short-history mode? (1.1)
2. Cart protocol: per-line edits or seen-keys on the existing POST? (1.4)
3. Backup `keep` default for large DBs (2-3 vs 5). (1.6)
4. `mailSeen` migration for the new mail identity. (2.1)
5. Remove legacy `cli watch` / `start-mac.command` importer, or harden it. (2.6)
6. Cost floor: include expected (unrefunded) deposit loss or not. (3.1)
7. Expose or remove the configured deposit formula. (3.2)
8. Local authentication for multi-user machines (SEC-002). (4.2)
9. "Forget player names": wording and whether to purge backups. (4.3)
10. GI-026 / GI-101 / GI-110 / GI-007 supply-chain items. (4.3)
11. Inventory snapshot retention N. (5.1)
12. `auto_vacuum=INCREMENTAL` for new databases. (5.4)
13. Background alpha floor. (6.1)
14. User-costs editor vs hiding the option; wire or delete `other_houses_price` / `LastSeenProvider` / `A.ahRowsCached`. (6.3, 6.4)
15. Keep hosted (Docker) mode? (7.2)

**Nothing above has been started. Awaiting your approval of the phases/items to implement.**

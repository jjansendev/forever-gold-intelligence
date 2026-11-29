# 03 — Companion app bug hunt (read-only)

**Agent:** companion. **Snapshot:** `/home/claude/bughunt/src` (main @ f739b56). **Port used:** 8874.
**Runtime used:** two server runs on a copy of `/tmp/dv2.db` in `work/companion/`. The copy and its backups are deleted.
- Run 1: `python3 -m goldintel.api.server --port 8874`, real clock.
- Run 2: `work/companion/shifted_server.py`, the same entry point with the wall clock moved back so the copy's newest scan was 15 min old. The warm-process child ran on the real clock, so flips and cross results from run 2 are not used as evidence.
- Both runs had every network worker, maintenance, rekey and the in-game data file switched off with env switches.
- `tools/ui_smoke.js` ran with Playwright/Chromium against run 1. All 32 routes rendered, with no console errors. Output: `work/companion/ui_smoke.out`; screenshots in `work/companion/shots/`.

Scripts and outputs are in `work/companion/repro/`. A finding is marked CONFIRMED only when a script there reproduced it, or when the code analysis was conclusive (stated each time).

---

## 1. Stack and architecture

| Layer | What it really is | Files |
|---|---|---|
| HTTP server | stdlib `ThreadingHTTPServer` (`AppServer`).<br>- One thread per connection, capped by a 64-slot semaphore.<br>- 30 s socket timeout.<br>- About 150 regex routes in `App.__init__`.<br>- JSON in and out. | `core/goldintel/api/server.py` |
| Guards | Host/Origin check (CSRF and DNS rebinding).<br>- Per-boot CSRF token from `GET /api/csrf`, sent in `X-GoldIntel-Token`.<br>- Content-Type check on POST.<br>- Bearer token in hosted mode. | `api/httpguard.py` |
| Dashboard | Plain JS, no build step.<br>- `web/index.html`, `web/app.js` (4,540 lines, 434 KB), `web/app.css`.<br>- Hash router (`route()`), 32 routes.<br>- `h()` DOM builder (text only, no innerHTML).<br>- `localStorage` under the `gi.` prefix. | `web/` |
| Cache layers | 1. Server response cache.<br>- LRU of 300 entries / 96 MB.<br>- Keyed by path and query; validated by a data fingerprint and `_cache_epoch`.<br>- TTL 300 s, then served stale for up to 1,800 s while it rebuilds.<br>- One build per key at a time.<br>2. Cache warmer: pre-builds recently opened pages, in a nice-10 child process (`warmproc`).<br>3. Services memo, invalidated by `SETTINGS_EPOCH`.<br>4. Browser `clientCache`.<br>- Keyed by path and `seen`.<br>- 180 s, then stale for up to 1,800 s. | `server.py:354-613, 2198-2324`, `warmproc.py`, `services.py`, `app.js:192-233` |
| Persistence | SQLite in WAL mode.<br>- One connection per request thread, closed after the request.<br>- Long-lived connections for workers.<br>- Schema stamp in `PRAGMA user_version`.<br>- Numbered migrations.<br>- Pre-migrate, pre-update, pre-compact, daily and rekey backups. | `db/repository.py`, `backup.py`, `writer.py` |
| Background | Supervised workers (`supervisor.spawn`): heartbeats and backoff, shown in `/api/version.workers_down`.<br>- warmer, addondata, hub, sync, alerts (DealWatcher), maintenance, everloot, guides, questdb, backfill, appupdate.<br>- Post-commit JOBS.<br>- One-off threads: obsindex, rekey, demand/flow/hours backfills. | `server.py:2071-2195`, `supervisor.py` |
| Start (production) | `python -m goldintel.cli serve --watch`.<br>- From the launchd plist (Mac) or `GoldIntel.exe --service` (Windows).<br>- Start-up sequence: env file and Keychain → logging → `serve_safely`.<br>- `serve_safely` runs: update guard → pending restore → one-instance pidfile → startup DB check (else the recovery page) → `serve()` → SIGTERM handler → background quick_check → `serve_forever` → drain. | `cli.py:48-184`, `macos/install.command:92-113`, `windows/goldintel_win.py:218-238` |
| Start (dev) | `python -m goldintel.api.server` → `main()`.<br>- Skips every `serve_safely` step (see APP-018). | `server.py:2576-2586` |
| Mac shell | `Gold Intel.app`.<br>- Swift WKWebView window (`GoldIntelApp.swift`), or `prelaunch.sh` (= `app-launcher.sh`) opening Chrome `--app`.<br>- The launcher kickstarts the LaunchAgent when HEAD or `settings.env` changed. | `macos/` |
| Restart / self-update | Git mode:<br>- `safe_update`: backup → ff-merge → selftest child → pending file.<br>- Then `restart_in_place` (`os.execv` with `restart_argv()`).<br>- After the restart: `guard_on_start` / `watch_health` confirm the update, or roll back.<br>Windows: `GoldIntel.exe --update` runs the installer. | `appupdate.py`, `server.py:1517-1541, 1885-1911` |
| Shutdown | SIGTERM → `srv.shutdown` on a helper thread → `drain`, which waits up to 20 s for active requests and the writer holder → `server_close`. | `shutdown.py`, `cli.py:177-183` |

---

## 2. Findings

Ordered by severity. Each finding gives its ID, severity, classification, location, reproduction, expected vs actual, evidence, impact and suggested fix.

### APP-003 · High · CONFIRMED (reproduced) · A failed cart load at page start makes the next "+ Cart" wipe the whole saved cart (and the in-game copy)

- **Location:**
  - `web/app.js:1920-1925`. `Cart.load()` swallows the error (`catch { /* ignore */ }`); `items` stays `[]`, `loaded=false`.
  - `web/app.js:1928-1934, 1981-1982`. `save()` / `add()` never check `loaded`, and POST the whole `this.items`.
  - `core/goldintel/api/server.py:1679-1715`. `save_cart` replaces the setting wholesale and records every missing key as a `cart.done` tombstone (GI-068).
- **Reproduction (ran):** `work/companion/repro/app003_cart_wipe.js` (Playwright). It seeds a 2-line cart, reloads the page with one failing `GET /api/cart` (503), then makes the item page's `Cart.add` call. Output (`app003.out`):
  ```
  server cart before: [ 'Linen Cloth', 'Wool Cloth' ]
  page Cart.items after failed load: 0 loaded flag: false
  server cart after one + Cart: [ 'Copper Ore' ]
  ```
- **Expected:** a cart that failed to load is reloaded (or merged) before the first save, or the save is refused.
- **Actual:** every saved line is deleted and tombstoned. The tombstones also stop the in-game copy from bringing them back. No message is shown.
- **Evidence:** the triggers occur in the real setup.
  - The page opens while the service restarts: the launcher's `kickstart -k`, a self-update `execv`, or a busy DB at start.
  - The user's `server.log` shows `slow request: GET /api/cart` and 10 historical `unhandled error on POST /api/cart`.
- **Impact:** data loss of the shopping cart and its in-game sync state.
- **Suggested fix:** `Cart.load()` keeps a failed state and retries. `save()` refuses to save (or reloads and merges first) while `loaded` is false.
- **Related:** near GI-068 and GI-080 (both DONE); this is a new path.

### APP-002 · Medium · CONFIRMED (reproduced) · The pre-migrate backup fingerprint changes every process, so a full DB backup is taken whenever `migrate()` runs

- **Location:**
  - `core/goldintel/backup.py:232-248`. `_schema_fingerprint` hashes `repr(MIGRATIONS)`, which contains function objects (`<function _m7_… at 0x7f…>`). The address differs per process.
  - `backup.py:251-282`. `before_migrate`: `st["schema_fingerprint"] == fp` is never true in a new process, so it always runs `create_backup(…, "pre-migrate")`. The only exception is a backup under 10 min old (`PRE_MIGRATE_SKIP_S`).
- **Reproduction (ran):** `work/companion/repro/app002_fingerprint.py`, three runs, three different fingerprints (`app002.out`).
  - In the runtime test, the second start of the same code on the same DB copy logged `backup (pre-migrate): writing … 1548 MB in 12.5s` before serving.
- **When `migrate()` runs:** whenever the schema stamp (`user_version` = hash of code + `PRAGMA schema_version`) no longer matches:
  - a new version with a schema change;
  - any schema-cookie change since the last stamp. Tested in a scratch DB: VACUUM bumps the cookie (3 → 4), and so does the first ANALYZE. Compact runs both.
  - The new-process children (warm process, in-game file builder) migrate too.
- **Expected:** a backup only when this code's schema or migrations differ from the last backed-up ones.
- **Actual:** a full copy every time a migration runs in a new process.
- **Evidence:** the user's log at 16:28:25 shows `backup (pre-migrate): … 4548 MB in 30.7s`, so the dashboard did not answer until 16:29:05. The log also has `addon data build process failed: self.migrate()` (a child migrating).
- **Impact:**
  - 30-70 s longer starts on a 4.5 GB DB.
  - Multi-GB writes.
  - Backup rotation pushes out useful backups.
  - On a short disk (the user's Compact reported 1,822 MB free) backups are skipped.
- **Suggested fix:** hash `[(v, name) for v, name, _ in MIGRATIONS]`, as `_code_hash` already does. Consider restamping after Compact.
- **Overlap:** dbperf owns backup and migration; recorded here as a start-up defect.

### APP-007 · Medium · HIGH CONFIDENCE (log + code) · The variant re-key takes a full backup at every start until it has finished; restarts while it runs repeat multi-GB backups

- **Location:**
  - `core/goldintel/ingest/variants.py:123-148`. The stamp is written only after the whole `rekey_history` completes. Each attempt first calls `create_backup(db, "rekey-variants")`.
  - `api/server.py:2375-2394`. It is started 20 s after every boot.
- **Evidence (`evidence/server.log`):**
  - `16:29:25 backup (rekey-variants) … 4591 MB in 60.5s`.
  - SIGTERM at 16:30:25.
  - After the restart: `16:31:18 backup (rekey-variants) … 4730 MB in 70.0s`.
  - The re-key was still running at 16:46:51 (`rekey variants: daily prices waited 102.0s for its write turn`).
  - That is three full copies in 3 minutes (with the 16:28 pre-migrate one).
- **Reproduction:** not run (rekey was switched off to save disk).
- **Expected:** one backup per re-key, and an interrupted re-key resumes without another full copy.
- **Actual:** a new backup each start, while the re-key holds write turns for 20+ min per run.
- **Impact:**
  - Disk churn and space use.
  - Slower starts.
  - Write-turn contention: blizzard snapshots waited 150 s, rollups held 145 s.
- **Suggested fix:** record "backup done at X" (or a progress stamp) before slicing, and skip the backup when a rekey backup since the last schema change exists.

### APP-004 · Medium · CONFIRMED (reproduced) · Trust badges on cached pages show the data age frozen at build time (up to ~30-60 min too young)

- **Location:**
  - `api/server.py:488, 513-519`. Pages are served from the cache for 300 s, and stale up to `STALE_MAX_S=1800`.
  - `web/app.js:196-233`. The client cache adds 180 s fresh and 1,800 s stale.
  - `web/app.js:113`. `trustOf` takes `row.age` (seconds, computed on the server at build time) as-is. It recomputes from `observed_at` only when no `age` is present.
- **Reproduction (ran):** `GET /api/vendor-flips` twice, 75 s apart, gave the same `age 1105` (item 6217). The command is in the session log; the same check is easy with curl.
- **Expected:** the age shown is "now − observed_at". Equivalently, a cached copy shows its age plus the cache age, and the stale flag is re-evaluated.
- **Actual:** "18 min ago" stays "18 min ago" for as long as the copy is served. The `stale` flag (decided at build time) can also be missing for data that has since gone stale.
- **Impact:** the freshness/trust signal on every recommendation table understates the age. On the server log's slow pages (cross-ah avg 29.7 s, max 211.8 s) the copies are routinely served stale.
- **Suggested fix:** send `observed_at` (or `built_at`) and compute ages in the browser, or add the cache age on serve.
- **Related:** GI-002 (medians shown as "just now") is a different root cause.

### APP-005 · Medium · CONFIRMED (reproduced) · Portfolio "Unrealized" KPI counts positions without a live price as a full loss

- **Location:**
  - `web/app.js:2980-2981`: `money(d.open_value_live - d.open_cost)`, labelled "Before AH cut; stale positions excluded".
  - `core/goldintel/services.py:2562-2565`: `invested += cost` for every open position, but `value += cur or 0`.
- **Reproduction (ran):** `work/companion/repro/app005_portfolio.sh` → `open_cost 100000 open_value_live 0 -> page KPI Unrealized = -100000`. The per-row `unrealized` is correctly `None`.
- **Expected:** stale positions are excluded from both terms, as the label says.
- **Actual:** −10g is shown as an unrealized loss for an item that simply has no current scan.
- **Impact:** a wrong financial figure on the portfolio page.
- **Suggested fix:** sum the cost only of positions with a live value (or return `open_cost_live`), and show the excluded count.

### APP-006 · Medium · CONFIRMED (code analysis) · Opening the Shopping List page overwrites the in-game shopping list with this browser's localStorage

- **Location:**
  - `web/app.js:3659`: the list comes from `localStorage` only.
  - `web/app.js:3666-3672, 3714`: `paintList()` runs on page open and calls `saveServer()`, which POSTs `/api/shopping-list/save` 800 ms later.
  - `server.py:1757-1766`: replaces `shopping.list` and triggers the in-game data file.
- **Reproduction:** not run in a browser. The path is direct, and the page never reads the server copy.
- **Expected:** the server copy (what the game shows) is the source, or the two are merged.
- **Actual:** opening the page anywhere else (the Mac WKWebView vs Chrome `--app`, another browser, cleared storage) replaces the list the addon shows with that browser's list, often an empty one.
  - Save errors are swallowed (`.catch(() => {})`).
- **Impact:** silent loss of the in-game shopping list, and inconsistent state between the dashboard and the game.
- **Suggested fix:** load the list from the server (add a `GET`) on open, and save only after a user edit.

### APP-010 · Medium · CONFIRMED (code analysis) · Settings and other controls with no error handling: failures are silent, and the control keeps the unsaved new state

- **Location (`web/app.js`):**
  - `3946`: notification checkboxes.
  - `3947`: min vendor-flip profit. An invalid value gives a server 500, see APP-009.
  - `3953`: "Send a test".
  - `3969-3970`: remote view on/off, new PIN.
  - `4162`: allow cloud LLM, a privacy switch.
  - `4168`: "Forget them" (purge names).
  - `4513`: ruleset save. Its "Saved." also appears in the Import card's message element.
  - `2814`: "Stop showing" route.
  - `3393`: "Compact database now".
  - `1266`: event "Remove". No confirmation either.
  - `1608`: Flipping "Short history", which the addon follows (`.catch(() => {})`).
  - `3668`: shopping list save (`.catch(() => {})`).
- **Reproduction:** server side ran (`post_battery.out`, e.g. `alert-settings {"min_profit":"zz"}` → 500). The UI paths are traced in code.
- **Expected:** an error toast, and the control reverts.
- **Actual:**
  - Unhandled promise rejections.
  - The checkbox stays ticked, or the field keeps its text, though nothing was saved.
  - "Saved." toasts appear only on success, so a failure shows nothing at all.
- **Impact:** a user believes privacy, alert or addon-facing settings changed when they did not, most likely while the DB is busy (503 "NOT saved" from `userwrite`).
- **Suggested fix:** wrap each in try/catch with a toast, and re-render from the server's answer.

### APP-001 · Medium · CONFIRMED (reproduced) · "+ Cart" on variant item keys sends `id: NaN`; the server drops the line silently while the page says "Added to the cart"

- **Location:**
  - `web/app.js:865`: item page, `id: +String(key).split(":")[0]`. Keys are `9974|bz:12760;`, so it should split on `|`.
  - `web/app.js:981` (Swing), `1658` (Flipping), `1750`, `1843` (Neutral ⇄ Faction): `id: +r.item_key`.
  - `web/app.js:1836`: "Set cart to this plan" matches with `String(x.id) === String(r.item_key)`.
  - `server.py:1683-1691`: `int(None)` → `continue`. The line is dropped, the response is 200 with `saved` = the smaller count, and the client takes the server's list.
  - Contrast: `app.js:1657, 1868` (`realisedCol`) split correctly with `/[|:]/`.
- **Reproduction (ran):** `work/companion/repro/app001_cart_variant.sh` → `client id = NaN  JSON = {"id":null}` … `POST /api/cart -> saved 0 items 0`.
  - The DB copy has 143,160 distinct variant keys in `price_daily`.
- **Expected:** the base item id (the part before `|`), or a visible error.
- **Actual:** the toast says "Added to the cart" and the cart stays without it. The button never shows "In cart" (NaN never equals NaN), so repeated clicks repeat the loss.
- **Impact:** variant gear can't be bought through the cart, and the failure is silent.
- **Suggested fix:** one helper `baseId(key) = +String(key).split("|")[0]` at every site. Also make `save_cart` report the dropped lines.
- **Note:** cross, flip and swing rows with variant keys are HIGH CONFIDENCE (same code path). The copy produced no flip rows.

### APP-009 · Low · CONFIRMED (reproduced) · Input errors answered as 500 "internal error" with a traceback in the log

- **Location (`api/server.py`):**
  - `877` (`set_bands`: `int(d[k])` KeyError / ValueError, not caught).
  - `837` (`tracker_remove` `parse_money(value)`).
  - `1348` (`guide_state` `user_gph`).
  - `1314` (`save_alert_settings` `min_profit`).
- **Reproduction (ran):** `work/companion/repro/post_battery.sh` → `post_battery.out` (500 "internal error: ValueError: unrecognised money value…").
- **UI exposure:**
  - Planner "bands" form with an empty field (`app.js:2584`).
  - Flip/Craft Tracker "got back" field (`app.js:1008`).
  - Notification min profit (`app.js:3947`).
- **Impact:** a confusing message, and ERROR log noise that hides real errors.
- **Suggested fix:** catch ValueError/KeyError and return 400 with the field name.
- **Same battery, minor:**
  - `POST /api/alerts` with `item_key:""` and `/api/watchlist` with `item_key:"garbage!!"` are accepted.
  - Deleting a non-existent alert or event returns `{"ok": true}`.
  - `own-sync {"enabled":"no"}` → `bool("no") == True`.
  - `alert-settings min_profit "0"` can't be set (`parse_money("0") or DEFAULT`, `server.py:1314`).

### APP-008 · Low · CONFIRMED (code + evidence) · `/healthz` replies outside the error handler: broken-pipe tracebacks in console.log at start-up

- **Location:** `api/server.py:1995-1996`. The `return self._send(200, …)` for `/healthz` sits before the `try:` at 2000, so `(TimeoutError, ConnectionError)` isn't caught.
- **Evidence:** `evidence/console.log`: five interleaved `BrokenPipeError` tracebacks at `server.py, line 1995, in _handle` (snapshot line numbers).
  - These are healthz probes queued during the 40 s pre-migrate backup (APP-002). Their clients timed out before the server accepted them. The 5 `GET /healthz` lines at 16:29:05.799-801 in server.log match.
- **Impact:** noise in the only crash log (console.log) and confusing diagnostics. Not functional.
- **Suggested fix:** move the healthz branch inside the try, or catch `ConnectionError` around `_send`.

### APP-011 · Low · CONFIRMED (code analysis) · After an import from Settings, `state.status` is set to null: numbered houses lose their faction and new cart lines fall back to "horde"

- **Location:**
  - `web/app.js:4508`: `state.status = null; state.chars = null;`. Nothing re-fetches until a reload or the "New data" pill.
  - `web/app.js:1908-1911`: `houseOf()` → `"horde"` when it can't find the market.
  - `web/app.js:1715`: `marketLabel` drops " · Alliance".
- **Impact:**
  - Until the next refresh, "+ Cart" on `forever.us.house-N` markets writes `from:"horde"` for Alliance houses. The addon then groups and buys at the wrong house.
  - The market selector doesn't show markets the import created.
- **Suggested fix:** call `refreshAll()` (or fetch status and `paintChrome()`) after a successful import.

### APP-012 · Low · CONFIRMED (reproduced) · `moneyText` → `parseMoney` round trips lower prices

- **Location:**
  - `web/app.js:43-49` (`moneyText` rounds: 12345c → "1.23g").
  - `web/app.js:861`: item page "+ Cart" default "Pay at most" = `moneyText(market_value)`.
  - `web/app.js:1277` (sniper min profit) and `3947` (alert min profit) show `moneyText`, which is re-parsed on save.
- **Reproduction (ran):** `work/companion/repro/app_money_roundtrip.js` → `12345 → 1.23g → 12300 (below the price: 45c)`, `1234567 → 123g → 1230000 (4567c below)`.
- **Impact:**
  - The default in-game buy cap sits below the price shown, so the addon ("never pays more") can skip the listing it was added for.
  - Saving an untouched settings form silently changes stored values.
- **Suggested fix:** use `fmtGold()` (exact) for editable defaults.

### APP-014 · Low · CONFIRMED (code analysis) · Cart "Re-check prices" discards unsaved local cart edits

- **Location:** `web/app.js:2044-2045` (`Cart.items = r.items` from the server's stored cart) vs `app.js:1918-1946` (unsaved edits kept in `gi.cart.unsaved` and retried).
- **Impact:**
  - While a save is pending (busy DB), a re-check replaces the browser's edits with the server copy.
  - The scheduled retry then saves the server copy and clears `cart.unsaved`, so the edit is lost.
- **Suggested fix:** refuse to re-check while `Cart.unsaved`, or save first.

### APP-013 · Low · CONFIRMED (code analysis) · `houseOf()` silently defaults to "horde"

- **Location:** `web/app.js:1908-1911`.
- **Behaviour:** any market whose id doesn't end in a faction and isn't in `state.status.markets` (status not loaded yet, provisional house, vendor) becomes `"horde"`. Every `Cart.button({from: houseOf(state.market)…})` inherits it.
- **Suggested fix:** return null and refuse the add with a message.

### APP-015 · Low · CONFIRMED (code analysis) · Settings polls never stop when the server is unreachable, and outlive the page

- **Location:** `web/app.js:3396` (compact: `if (!d || d.requested) poll()`, every 10 s) and `3433` (backups: `if (!d || d.busy) poll()`, every 3 s).
- **Behaviour:** neither checks `body.isConnected`, so each Settings visit during an outage starts another endless loop.
- **Suggested fix:** stop when the card is detached or after N failures.

### APP-018 · Low · CONFIRMED (code analysis) · The `python -m goldintel.api.server` entry point skips every start/stop safety step

- **Location:** `api/server.py:2576-2586` vs `cli.py:48-51, 152-184`.
- **Missing on this path:**
  - no `settings.env` / Keychain loading;
  - no pending restore;
  - no pidfile (two servers on one DB);
  - no startup DB check or recovery page;
  - no SIGTERM drain;
  - no update guard or health watch.
- **Consequence:** Settings → Backups → Restore on this path answers `"restart": "now"`, re-execs `-m goldintel.api.server` (`restart_argv`), and the restore is never applied.
  - Production uses `cli serve`. The brief and docs present this entry point as a way to run it.
- **Suggested fix:** make `api.server.main()` call `cli.serve_safely`.

### APP-016 · Low · CONFIRMED (code analysis) · Alerts page marks deals seen beyond those shown

- **Location:** `server.py:1295-1303`.
  - `deals()` returns the newest 200 and counts `unseen` within them.
  - `deals_seen` runs `UPDATE … WHERE seen_at IS NULL` on every row.
  - `app.js:3324` calls it on every visit.
- **Impact:** older unseen deals are marked seen without ever being displayed, and the badge count is capped by the window.

### APP-017 · Low · CONFIRMED (code analysis) · Small Cart card defects

- **Location:** `web/app.js:2051` and the Max cost column of the cart table.
  - `cartCard(onlyGroup)`: the filter `!onlyGroup || c.group === onlyGroup || true` makes the parameter dead.
  - The "Max cost" column sorts on `c.max * c.q` but shows `c.max * left(c)` (units still to buy).

### APP-019 · Low · POTENTIAL · Mac app start race: the dashboard can load from the old service, which the prelaunch script then kills

- **Location:**
  - `macos/GoldIntelApp.swift:40-55`: `runPrelaunch()` doesn't wait; `waitForServer()` polls `/healthz` at once.
  - `macos/app-launcher.sh:38-43`: `launchctl kickstart -k` when HEAD or `settings.env` changed.
- **Behaviour:**
  - The page loads, the service gets SIGTERM, and in-flight reads show "can't reach Gold Intel" until `pollVersion` sees a new `boot` and reloads.
  - `retryLater` only covers navigation failures.
  - Combined with APP-003, a click in that window wipes the cart.
- **Evidence:** in the log, `signal 15` at 16:30:25 came 2 min after the self-update restart, and the dashboard was loaded at 16:30:55. The trigger can't be proven: `git_install` writes `running-commit`.
- **Fix:** run prelaunch synchronously (with a timeout) before polling.

### APP-020 · Low · POTENTIAL · "Run own sync now" starts an unguarded thread per click

- **Location:** `server.py:1824-1826`.
- **Behaviour:** a new `sync_once` thread starts on every POST, concurrently with the scheduled `sync` loop and with earlier clicks. The result is duplicate Blizzard downloads and competing write turns.
- **Fix:** a module-level lock or a "running" flag.

### APP-021 · Low · HIGH CONFIDENCE (log) · The dashboard renders nothing until `/api/status` answers, which took up to 59 s on the user's machine

- **Location:** `web/app.js:541-555`: `boot()` awaits `/api/status?full=0` before painting the chrome or rendering any page. No spinner (the 150 ms spinner is in `render()`).
- **Evidence:** `server.log` has 55 `slow request: GET /api/status`, avg 37.0 s, max 59.0 s.
  - Also 32 slow `/api/version` (max 3.0 s), the poll that runs every 5 s.
  - On the DB copy without contention both take about 20 ms, so the root cause is lock contention. That belongs to dbperf (cf. GI-017, GI-052).
- **Fix:** paint the shell and the route first; fill the chrome when status arrives.

### Info

- **I-1.** The warmer pre-built "4 page(s)" in 20-80 s about every 1-3 min (16:36-16:49) while only `/api/version` was polled. JOBS `on_done` epoch bumps (rekey slices, rollups) re-poke it. KNOWN as GI-052 (perf); the evidence is recent.
- **I-2.** The historical `unhandled error on GET /api/version|status|overview` with `sqlite3.OperationalError: database is locked` came from `services()` → `SQLiteRepository()` (older line numbers). None appear in the timestamped (current-version) part of the log. UNVERIFIED for the snapshot.
- **I-3.** `selftest` (`cli.py:261-263`) turns off most workers but not `GOLDINTEL_ADDON_DATA`. The throwaway server could start a DataFileWorker on the real WoW folder; its 30 s initial wait makes that unlikely. POTENTIAL, Low.
- **I-4.** `GET /api/app-update` is a CSRF-guarded "sensitive GET" (403 without the token). The UI always sends it; no defect.
- **I-5.** KNOWN-IN-FLIGHT: My Auctions doubled rows and the owned-auction unit price divided twice (not re-reported). The My Auctions view only renders `/api/my-auctions`.

---

## 3. Screen-by-screen report (32 routes, `web/app.js`)

The smoke test rendered every route with no console errors (stale copy).
- Data-dependent views on the copy: 0 flips, cross or swing rows (no current or history-qualified items), and no recipes. Their row-level controls were checked in code, and on the API where possible.

| # | Route | API calls | Interactive elements | Status | Findings |
|---|---|---|---|---|---|
| 1 | overview | overview, briefing (`ai=1` toggle), meta | Write with AI / Rule-based toggle, KPI cards, movers rows → item | Working with defects | APP-004 (ages), APP-021 |
| 2 | auction | items?q&limit=200 | Search box (Enter / button), sortable table, CSV, row → item | Working | — |
| 3 | item/:key | items/:key, items/:key/signals, items/:key/hours, item-sales | Watch, Alert… (askBox), + Cart (askBox), charts, tables | Working with defects | APP-001, APP-012 |
| 4 | swing | swing?horizon | Horizon select, + Cart per row, detail rows | Working with defects | APP-001 |
| 5 | tracker | flip-tracker?days, tracker/remove, …/undo | Days select, Remove… (qty, reason, value), Undo | Working with defects | APP-009 (value field) |
| 6 | crafttracker | craft-tracker?days, tracker/remove, …/undo | Same as tracker | Working with defects | APP-009 |
| 7 | events/:id | events, events/:id/plan, POST events, events/:id/delete | Event cards, rise/days inputs, Update, Add-event form, Remove | Working with defects | APP-010 (Remove: no error handling, no confirm) |
| 8 | posting | posting-rules, sniper-settings, POST both, item-names | Rule editors, item picker, Remove, Save rules, Save sniper | Working with defects | APP-012 (sniper min profit) |
| 9 | intel | flips, watchlist, alerts, signals/flow, signals/dips, signals/shortage, hours | WATCH toggle, watch Remove, alert Delete, flow select, decline checkbox | Working with defects | APP-004 |
| 10 | flips | meta, flips, flip-tracker, craft-tracker, capital-plan, capital-rank | Strategy and filters, Short history (POST settings), Apply, + Cart, capital plan form, capital rank card | Working with defects | APP-001, APP-010 (short history), APP-004 |
| 11 | cross | cross-ah (`plan_from=cart` & `cv=` signature), overview (All my gold) | Filters, Capital, All my gold, Plan from, + Cart, Set cart to plan, Add whole plan | Working with defects | APP-001, APP-004 |
| 12 | cart | cart, POST cart, cart/recheck, addon-data poll | Qty inputs, ✕, Remove group, Re-check, Clear all (confirm), Send to game | Working with defects | APP-003, APP-014, APP-017 |
| 13 | crafting | crafting (many params), craft-plan GET/POST/clear, capital-rank/crafts | Filters, budget plan, Save plan, Clear plan, plan → cart | Unable to verify (no recipes in copy); code reviewed | — |
| 14 | planner | leveling, POST recipes/:id/bands | Character / profession / skill / route selects, bands form | Working with defects | APP-009 (bands with an empty field → 500) |
| 15 | shuffles | shuffles | Depth / ROI / DE controls, + Cart | Unable to verify (empty) | — |
| 16 | disenchant | disenchant?min_roi | ROI input, + Cart | Unable to verify (empty) | — |
| 17 | shopping | recipe-names, shopping-list, shopping-list/save | Recipe select, Times, Add, Remove, Clear, craft checkbox | Working with defects | APP-006 |
| 18 | farming | farming, everloot, POST everloot/sync | Sync now | Working (empty) | — |
| 19 | routes | world, farming/route, farming/route/active GET/POST | Map select, route build, Show in game, Stop showing | Working with defects | APP-010 (Stop showing) |
| 20 | ledger | ledger, POST ledger/manual | Days / character, manual entry | Working | — |
| 21 | portfolio | portfolio, POST portfolio, …/close, …/delete | Add form (picker), Close… (askBox), ✕ (confirm) | Working with defects | APP-005 |
| 22 | myauctions | my-auctions | Table | KNOWN-IN-FLIGHT | I-5 |
| 23 | myitems | my-items | Table | Working (empty) | — |
| 24 | stockhealth | inventory-health?days | Days select | Working | — |
| 25 | upgrades | upgrades, POST upgrades/weights, characters | Character / slot / filters, weights editor, + Cart | Unable to verify (no class data) | APP-001 risk (`group:upgrade` uses an id field; not traced to a variant) |
| 26 | characters | characters, characters/worth | Table | Working | — |
| 27 | scorecard | scorecard, scorecard/rules | Days select | Working | — |
| 28 | alerts | deals, POST deals/seen | Table | Working with defects | APP-016 |
| 29 | vendorflips | vendor-flips | + Cart | Working with defects | APP-004 (reproduced here) |
| 30 | guides | guides, guides/state, link, follow, refresh, guides/check | Filters, state buttons, follow, link, Check now | Working (network off) | APP-009 (gph field) |
| 31 | advisor | advisor/status, advisor/history, advisor/chat | Profile, character, send | Unable to verify (no LLM) | — |
| 32 | settings | status, settings, import, db-compact, backups, app-update, perf, addon-data, hub, own-sync, calibration, secrets, alert-settings, remote, privacy, backfill | About 20 cards: import, ruleset, compact, backup / restore / keep, token, update check / auto / channel, write data file now, hub repo, own sync, calibrate, keys, notifications, remote, streamer, AI, backfill | Working with defects | APP-010, APP-011, APP-015, APP-018 |

**Chrome (every page):**
- **Market select:** `onchange` → render. Working.
- **Finder:** `/` focuses it; uses item-names. Working.
- **Nav toggle:** Working.
- **Freshness pill** (autowatch error → retry dialog): Working.
- **Live updates:** `pollVersion` every 5 s. Shows the worker banner, the backfill pill and the "New data" pill. Reloads on a boot change. Working.
- **App-update pill and install flow:** traced. Unable to verify (no git).
- **Deal badge:** about once a minute. Working.
- **CSRF:** every request goes through `apiFetch`, which adds `X-GoldIntel-Token`. A 403 `csrf` refetches the token and retries once.
  - The only POSTs that bypass `api()` (`apiFetch` for shopping-list/save) still send the token.
  - No UI POST without a token was found.

---

## 4. Major workflows

| Workflow | Classification | Notes |
|---|---|---|
| Start-up, production (`cli serve`) | Working with defects | APP-002 (full backup when migrating), APP-007 (rekey backups), APP-008 |
| Start-up, dev (`-m goldintel.api.server`) | Working with defects | APP-018 |
| Shutdown (SIGTERM drain) | Working | `shutdown.install` / `drain` traced. The log shows a 20 s grace and a clean restart at 16:30:25-16:30:55. Windows `taskkill /F` can't drain (documented). |
| Restart / self-update (git) | Unable to verify (no git checkout) | Code traced: backup → ff → selftest → pending → `execv`. See I-3, APP-019. |
| Restore backup | Working with defects | Only on the `cli serve` path (APP-018). Frozen builds need a manual restart (message shown). |
| Dashboard navigation and render | Working | Smoke test: 32/32 routes, 0 console errors |
| Cache / stale handling | Working with defects | APP-004. Fingerprint invalidation works; client `seen` keying works. |
| Cart (add / edit / send / recheck) | Working with defects | APP-001, APP-003 (data loss), APP-011, APP-013, APP-014 |
| Shopping list | Working with defects | APP-006 |
| Settings saves | Working with defects | APP-010, APP-009 |
| Portfolio | Working with defects | APP-005 |
| Import from Settings | Working with defects | APP-011 |
| Background workers (supervision, banner) | Working | Backoff and banner traced. Log: workers kept running despite "database is locked" errors (GI-017). |
| One-off start jobs (rekey, backfills) | Working with defects | APP-007 |
| Alerts / deals | Working with defects | APP-016 |
| AI advisor and briefing | Unable to verify | No model configured |

---

## 5. Per-file inspection register

| File | Status | Findings |
|---|---|---|
| core/goldintel/api/server.py (2,590) | Inspected in full | APP-001, 003, 004, 008, 009, 016, 018, 020 |
| core/goldintel/api/httpguard.py | Partially: call sites in server.py; owned by security | — |
| core/goldintel/api/warmproc.py | Inspected | — |
| core/goldintel/api/remote.py | Excluded: security owns it; toggle route only | — |
| web/app.js (4,540) | Inspected: core, components, API layer, Cart, 32 routes. Chart and markdown helpers skimmed | APP-001, 003, 004, 005, 006, 010-015, 017, 021 |
| web/index.html | Inspected | — |
| web/app.css | Excluded: style only | — |
| core/goldintel/cli.py | Inspected | APP-018, I-3 |
| core/goldintel/shutdown.py | Inspected | — |
| core/goldintel/supervisor.py | Inspected | — |
| core/goldintel/appupdate.py | Partially: restart, guard, health, note-running-commit, safe_update, settings | APP-019 (context) |
| core/goldintel/backup.py | Partially: before_migrate, fingerprint, startup check | APP-002 |
| core/goldintel/db/repository.py | Partially: open / migrate / stamp / batch-ref index; dbperf owns the rest | APP-002 |
| core/goldintel/ingest/variants.py | Partially: auto_rekey | APP-007 |
| core/goldintel/companion/datafile.py | Partially: DataFileWorker; integration owns the format | — |
| core/goldintel/companion/autowatch.py | Partially: find_saved_variables | — |
| core/goldintel/services.py | Partially: portfolio, cross_ah plan_from_cart, swing skip reasons | APP-005 |
| core/goldintel/flipping/engine.py | Partially: evaluate_flip reasons; engine owns the math | — |
| core/goldintel/secrets_store.py | Partially: save | — |
| core/goldintel/logsetup.py | Inspected: configure | — |
| core/goldintel/userwrite.py, writer.py | Excluded: dbperf (write turns); call sites only | — |
| macos/app-launcher.sh | Inspected | APP-019 |
| macos/GoldIntelApp.swift | Inspected | APP-019 |
| macos/install.command | Partially: plist / env / app bundle (lines 80-173) | — |
| macos/uninstall.command, start-mac.command | Partially (grep) | — |
| windows/goldintel_win.py | Partially: service_env, run_service, stop / start / ensure, selftest, main | — |
| windows/installer.iss, release_decide.sh, requirements* | Excluded: build packaging, not runnable here | — |
| tools/ui_smoke.js | Executed | — |
| evidence/server.log, console.log | Analysed (error and slow-request histograms, last two boots) | APP-002, 007, 008, 021, I-1, I-2 |
| Remaining core modules (market/*, crafting/*, gear/*, sources/*, ledger, guides, advisor, alerts.py, maintenance.py, …) | Excluded: engine / integration / dbperf / security scope; touched only through API calls | — |

## 6. Counts

- **Findings:** 21 numbered (APP-001 to APP-021), plus 5 Info items.
  - By severity: High 1 (APP-003), Medium 7 (APP-001, 002, 004, 005, 006, 007, 010), Low 13 (APP-008, 009, 011-021).
  - By classification: CONFIRMED 17 (7 reproduced: APP-001, 002, 003, 004, 005, 009, 012; 10 by code analysis or code plus log evidence), HIGH CONFIDENCE 2 (APP-007, APP-021), POTENTIAL 2 (APP-019, APP-020).
- **Scratch artefacts:**
  - `work/companion/repro/`: app001_cart_variant.sh, app002_fingerprint.py, app003_cart_wipe.js, app005_portfolio.sh, post_battery.sh, app_money_roundtrip.js, and their `.out` files.
  - `work/companion/ui_smoke.out`, `work/companion/shots/`, `work/companion/shifted_server.py`.
- **DB copy:** deleted, together with its backups folder.

## 7. Additions after verification (verify agent; from 13_GAP_SERVICES and 14_GAP_FILES)

Appended by the verify agent; sections 1-6 are unchanged. Full rows are in 10 (GB-167 … GB-192); repro scripts in `work/gapservices/`, `work/gapfiles/` (re-run copies in `work/verify/gap/`).

| GB | Source id | Title (short) | Sev | Classification |
|---|---|---|---|---|
| GB-167 | GAP-001 | Cart re-check: false 'moved_down' and inflated profit for lines priced from a non-live quote | Medium | CONFIRMED (re-run) |
| GB-168 | GAP-003 | Advisor grounding accepts invented round amounts | Medium | CONFIRMED (re-run) |
| GB-170 | SVC-002 (+SVC-011) | My auctions counts ended auctions as active; 'Time left' as of last save | Medium | CONFIRMED (re-run) |
| GB-171 | SVC-001 | Scorecard page TypeError when a BUY signal has no price in the horizon | Medium | CONFIRMED (re-run) |
| GB-174 | SVC-008 | Deposit cost on some recommendation pages only | Low | CONFIRMED (code) |
| GB-176 | SVC-009 | Holdings/recipes/enchanter not scoped to realm/faction | Low | POTENTIAL |
| GB-178 | SVC-007 | My items: no Classic disenchant fallback | Low | CONFIRMED (re-run) |
| GB-180 | SVC-005 | 'Add guide link' id collisions; second link dropped silently | Low | CONFIRMED (re-run) |
| GB-182 | GAP-007 | Guide 'gold per hour' parse drops thousands | Low | CONFIRMED (re-run) |
| GB-184 | SVC-003 (+SVC-004) | Services memo key: unhashable kwargs bypass, spelling variants duplicate | Low | CONFIRMED (re-run) |
| GB-190 | GAP-014 | Curated guide upsert never updates url/date/source/kind | Info | CONFIRMED (code) |
| GB-192 | SVC-012 | `_CROSS_MEMO` ignores the settings epoch | Info | UNVERIFIED |
| GB-114 (existing) | SVC-006, SVC-010 | `/api/item-names` 500 on unicode digits / 30 digits; `/api/capital-plan` unknown strategy 500 | Low | CONFIRMED (re-run) |
| GB-098 (existing) | GAP-010 | `POST /api/cart/recheck` writes outside `_user_write` | Low | CONFIRMED (code) |

Verification of this report's own findings (15 §2): APP-001, APP-003, APP-005 and APP-012 were re-run by verify on port 8873 against a synthetic sample DB (APP-003 with Playwright): all four reproduced with the same output (APP-005 needed the sample DB's market id instead of `forever.us.house-114`).

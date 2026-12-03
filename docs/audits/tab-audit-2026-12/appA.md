# appA: dashboard tab audit (read-only)

**Scope:** Overview/Briefing, Auction House, Item page (including "Disenchants into" and the tooltip card), Market Intelligence, Alerts, Content Events (raid playbook), Gold Guides, AI Advisor, Characters, every Settings card, the header (market selector, latest scan, update indicator, item search) and the app-wide item tooltip.

**Snapshot:** `/home/claude/bughunt2/src` at 2f28d50 (0.14.1). Nothing under `src/` was modified.

**Server:** `python3 -B -m goldintel.cli serve --port 8971`, with network workers switched off. See `work/appA/run_server.sh`.

Two databases were used, one after the other:

1. **dv2.** A copy of `/tmp/dv2.db` (1.5 GB, realistic). Its newest data was 6.3 days old, so it covered the stale, empty and error states. The copy has been deleted.
2. **perf.** Built with `tools/make_perf_db.py` (2,500 items, 7 days). Its data was live (9 min to 3 days old), so it covered the live-value checks.

**How the tabs were exercised:**

- **Signed-in requests:** `work/appA/gi.py`, using the Bearer key from `local-auth.key`.
- **Playwright (Python):** scripts in `work/appA/pw/t_*.py`, signed in with a one-time link built from the key.
- **`tools/ui_smoke.js`:**
  - dv2: all routes `ok`, no console errors. Output in `work/appA/smoke/out.txt`.
  - perf: same result. Output in `work/appA/smoke2/out.txt`.
- **JS harness `tools/web_test`:** 57/57 pass. Extra repros are in `work/appA/js/`.

Every ID below was checked against `10_MASTER_BUG_REGISTER.md`. None is a re-report of a FIXED GB; where one is related, it says so.

---

## Findings

### TAB-APPA-001: Header "Latest scan" shows the newest scan of any house, not the selected market

- **Tab:** Header (every page)
- **Severity:** Medium
- **Classification:** CONFIRMED (repro)
- **Where:**
  - `web/app.js:784-799`: `paintFreshness`, `Math.max(...state.status.sources.map(s => s.at))`
  - `web/app.js:775`: the market `onchange` doesn't repaint it either
- **Repro:** `work/appA/pw/t_fresh.py` (perf DB). Switch the market and read the header and the first Auction House row.

  | Market | Header says | First row "Seen" |
  |---|---|---|
  | horde | Latest scan: 12 min ago | 12 min ago |
  | alliance | Latest scan: 12 min ago | 72 min ago |
  | neutral | Latest scan: 12 min ago (green) | 3 d ago |

  A 2-row CSV import (TAB-APPA-005) also turns it into "just now".
- **Expected:** The header shows the age of the selected house's latest complete scan. A house whose data is days old shows a red or amber pill.
- **Actual:** It shows the freshest source across all 15 houses, and partial imports count too. A user looking at a 3-day-old Neutral house sees a green "12 min ago".
- **Fix:** Filter `sources` by `state.market`, ideally to complete full-scope batches. Call `paintFreshness()` from the market `onchange`.

### TAB-APPA-002: Overview "Write with AI" returns a 500 when a cloud model is chosen but its key is missing, and the briefing card is lost

- **Tab:** Overview/Briefing (also affects Advisor)
- **Severity:** Medium
- **Classification:** CONFIRMED (repro)
- **Where:** `core/goldintel/api/server.py:1311-1314`. `provider_from_settings()` sits outside the `try` that is meant to fall back ("the rule-based briefing is always there"). `AnthropicProvider()`/`OpenAICompatibleProvider()` raise `RuntimeError("…_API_KEY is not set")` (`advisor/providers.py:44,80`).
- **Repro:**
  1. Settings → AI model → "Claude (Anthropic API key)" → Save, with no key added. Equivalent API call: `POST /api/settings {"llm":{"provider":"anthropic"}}`.
  2. Overview → Write with AI (`work/appA/pw/t_header.py`, dv2).
  3. Output: `AI briefing: MARKET BRIEFING / Could not load: internal error: RuntimeError: ANTHROPIC_API_KEY is not set (providers.py:44)`, plus a console 500.
  4. Advisor with the same setting: `Error: AI model not configured: ANTHROPIC_API_KEY is not set` (a 400, not the advertised `rule_based_fallback`).
- **Expected:** The rule-based briefing stays, with `ai_note` "AI model unavailable (…)", as for any other provider failure. The "Rule-based version" button remains.
- **Actual:** HTTP 500 "internal error". The whole briefing card is replaced by an error box with no way back except reloading the page.
- **Fix:** Move `provider_from_settings` inside the `try` in `briefing()`, or catch `RuntimeError` and return `ai_note`. Consider the rule-based fallback for `/api/advisor/chat` too.

### TAB-APPA-003: Removing the selected event leaves Content Events stuck on "Could not load: no such event"

- **Tab:** Events
- **Severity:** Medium
- **Classification:** CONFIRMED (repro)
- **Where:**
  - `web/app.js:1779-1780`: `pick = +(eid || store.get("event", 0)) || …`, never checked against `evs`
  - `web/app.js:1939`: Remove calls `render()` without clearing `gi.event` or the hash
- **Repro:** `work/appA/pw/t_events.py` (dv2):
  1. Add "AppA test raid" (2026-12-20, fire). The POST carried `playbooks:["raid_general","fire_resistance"]`, as expected.
  2. Open the new event. Hash `#/events/88`, playbook and countdown "In 17 days · phase: stock-up window" both correct.
  3. Remove it. The page shows `Could not load: no such event`, no card is selected, and the console has 404s.
  4. A fresh visit to `#/events` shows the same error, because `gi.event`=88 is still stored.
- **Expected:** After a removal, or when the stored or URL event doesn't exist, the page falls back to the next upcoming event (as it does on first visit).
- **Actual:** The whole plan/playbook area is an error until the user clicks another event card.
- **Fix:** Only use `eid`/stored id if `evs.some(e => e.event_id === id)`. On Remove, clear `gi.event` and set `location.hash = "#/events"`. Also select the newly added event after Add: `post` returns `event_id`, but the page currently stays on the old one.

### TAB-APPA-004: Days-old listings shown as "right now" on the Item page and Auction House

- **Tabs:** Item, Auction House
- **Severity:** Medium
- **Classification:** CONFIRMED (repro)
- **Where:**
  - `core/goldintel/services/items.py:33`: `buy20_avg` uses the depth of the newest snapshot of any age
  - `core/goldintel/services/items.py:229-233` and `:247`: `listings` and `depth` built from `a.observed_at` whether or not `a.live`
  - `web/app.js:1221`: "Buy 20 (avg)" tip says "if you bought 20 right now"
  - `web/app.js:1285`: "Current min / median"
  - `web/app.js:1304-1310`: "Cost by quantity … what buying N units costs right now"
  - `web/app.js:1341`: "Current listings"
- **Repro:** dv2, house 114, newest scan 151 h old.
  1. `GET /api/items/2589?...&days=60` returns `analysis.live=false`, `market_value=null`, `current_min=21`, `listings=709`, `units=42425`, and `depth={'5': {avg 21}, '20': {avg 21}, '100': {avg 21}, available 42425}`.
  2. Item page screenshot `work/appA/smoke/shot_item_2589.png`:
     - "Current market value n/a, Stale or missing" (correct)
     - next to it, "CURRENT MIN / MEDIAN 21c … 709 listings, 42425 units" with no age or stale flag
     - "Cost by quantity" filled in
  3. Auction House `work/appA/smoke/shot_auction.png`: every row has Current "n/a" but "Buy 20 (avg)" and Supply filled from the 6-day-old scan.
- **Expected:** Values from a non-live scan are marked stale with their age, or shown as n/a, consistent with "Prices older than the source's freshness window are shown as n/a, not as current" (the page's own note).
- **Actual:** Six-day-old listing prices and quantities are presented as what buying costs now.
- **Fix:** Gate `depth`/`buy20_avg`/`listings` on `a.live`, or return their `observed_at` and let the UI show a stale badge and age on those cards and columns.

### TAB-APPA-005: Settings → Import data stores a few CSV/JSON rows as a complete full scan of the house

- **Tab:** Settings (Import data); effects show on Overview, Item, Events and the header
- **Severity:** Medium
- **Classification:** CONFIRMED (repro)
- **Where:**
  - `core/goldintel/models.py:125`: `ParsedBatch.complete = True` by default; `parse_csv` never changes it
  - `core/goldintel/ingest/service.py:108`
  - `web/app.js:5466`: the UI sends no `complete`/scope and offers no partial option
- **Repro:** `work/appA/pw/t_import.py` (perf DB). Import `pw/obs.csv` (2 rows: Test Ore ×5 at 6s 10c, Sample Herb ×3 at 4s) as "CSV observations".
  1. Result: `batch 525 … status ok` stored as `scope='all', complete=1`.
  2. Sample Herb now reads `live=True, units=3, listings=1, source='csv'`. Before the import it was 115 units from the Blizzard snapshot, and the depth now shows "not enough listed" for 5 units.
  3. The briefing says `Latest full scan 0.0 h ago: 2 listings`.
  4. The Events plan prices Sample Herb from the CSV ("live scan 2 min ago", `units_listed` 3).
  5. The header shows "Latest scan: just now".
- **Expected:** A hand-made observation file is a partial (targeted) batch unless the user says it's a full scan. It should never replace the house's full snapshot or be named the "latest full scan".
- **Actual:** It becomes the current view of those items and the house's "latest full scan".
- **Fix:** Default CSV/JSON imports to `complete=False` with a non-`all` scope, and add an explicit "this file is a complete scan of the house" checkbox in the Import card.

### TAB-APPA-006: The client accepts decimal amounts ("1.5g", "12.5g", "12.5%") that the server refuses

- **Tabs:** Item (Alert…), Guides (I tried it), Settings (costs editor, notification min profit, capital/reserve)
- **Severity:** Medium
- **Classification:** CONFIRMED (repro)
- **Where:**
  - `web/app.js:3019-3026`: `parseMoney` accepts `\d+\.\d+[gs]` ("how moneyText writes it")
  - `web/app.js:45-51`: `moneyText` writes "12.5g", "2.55g"
  - `core/goldintel/money.py:10,31-42` and `api/inputs.py:74-94`: only `Ng Ns Nc` or integers
  - `web/app.js:1249-1255`: the alert check uses `parseMoney`, then sends the raw text
  - `web/app.js:4965-4968`: the guide value is prefilled with `moneyText(g.user_gph)` and the "/h" suffix is allowed
  - `web/app.js:3090-3111`, `4866-4870`, `2391-2395`
- **Repro:** `work/appA/pw/t_live.py`, `t_guides.py`, `t_settings.py`, plus API calls. The dialog closes in each Alert case, so the input is lost.

  | Where | Input | Result |
  |---|---|---|
  | Item → Alert… | "12.5" (under median) | toast `Couldn't save: invalid literal for int() with base 10: '12.5'` |
  | Item → Alert… | "6.5s" | `Couldn't save: unrecognised money value: '6.5s'` |
  | Item → Alert… | "0.65g" | same |
  | Guides → I tried it | "12g 50s" | saves; the card then reads "You measured: 12.5g/hour" |
  | Guides → I tried it, opened again | prefilled "12.5g", Save | `user_gph: enter an amount like 5g or 50s` |
  | Guides → I tried it | "35g/h" | the client's check passes; server refuses |
  | Settings → costs Add | "1.5g" | `Not saved (add cost): user_costs: unrecognised money value: '1.5g'` |
  | Settings → notifications min profit | "1.5g" | `Not saved (minimum profit): …` |
  | API, `capital` | "1.20g" | 400 |

- **Expected:** One money grammar on both sides. Values the app displays can be typed back. A percent with decimals is accepted or refused in the dialog with a friendly message.
- **Actual:** The client validates input the server rejects, and raw Python error text reaches the user. The guide's own prefilled value can't be saved.
- **Fix:** Teach `money.parse_money`/`as_money` the decimal "1.5g"/"2.5s" form (and strip a trailing "/h" for gph), or make `parseMoney` refuse it and prefill with `fmtGold`. Parse `pct_under_median` as a float, or reject decimals in the dialog's `check`.

### TAB-APPA-007: Access token "Save" shows its message in the Import data card

- **Tab:** Settings
- **Severity:** Low
- **Classification:** CONFIRMED (repro)
- **Where:** `web/app.js:5496`. The Access token form writes to `msg`, which belongs to the Import card (`:5455`). This is the same class as the realm-type fix noted at `:5479`.
- **Repro:** `work/appA/pw/t_settings.py`. Type "abc", Save.
  - Access token card: `ACCESS TOKEN / Save / Needed only when …` (no feedback)
  - Import data card: `… Import / Token saved in this browser.`
- **Expected:** Feedback in the Access token card.
- **Actual:** The message appears in another card; the token card shows nothing.
- **Fix:** Give the token form its own message span.

### TAB-APPA-008: "Export CSV" writes `[object HTMLSpanElement]` and run-together badge text

- **Tab:** Auction House (and any table whose cell render returns an array, or the Trust column)
- **Severity:** Low
- **Classification:** CONFIRMED (repro)
- **Where:** `web/app.js:381-382`. A render result that's an array isn't a `Node`, so `String(array)` is written. Trust badges are exported as raw `textContent` with no separators.
- **Repro:** `work/appA/pw/t_csv.py` (perf DB).
  - Auction House CSV: `Perf Item 707,,0.123,…,0.35,81 min ago,[object HTMLSpanElement]` and `…,"[object HTMLSpanElement],[object HTMLSpanElement]"` in the Flags column.
  - Item "At every house" CSV, Trust column: `High21 min agolive scanfalling market`.
- **Expected:** `stale short_history` style text; trust as "High; 21 min ago; live scan; falling market".
- **Actual:** As shown in the repro.
- **Fix:** In `csv()`, wrap an array result in a fragment (or join each element's `textContent` with spaces). Give badges a `data-csv` text.

### TAB-APPA-009: The item tooltip keeps old answers after "New prices — refresh" and after Settings changes

- **Tab:** App-wide item tooltip
- **Severity:** Low
- **Classification:** CONFIRMED (repro)
- **Where:**
  - `web/app.js:548-606`: `ItemTip.cache`, TTL 120 s, never cleared
  - `web/app.js:853-861`: `refreshAll` clears `clientCache` only
  - `web/app.js:5443-5446`: the "Use my disenchant rates" save clears nothing client-side (the server calls `_forget_all()`)
- **Repro:** `node work/appA/js/repro_tipcache.js`
  - `first hover: Resale value1s`
  - after new prices (999c), `clientCacheClear()` and a settings save: `hover after refresh + settings save: Resale value1s | item-tip requests: 1`
- **Expected:** After a refresh or a disenchant-rate change, the next hover asks again, so the tooltip agrees with the refreshed page.
- **Actual:** For up to 2 minutes the card shows the old resale value, rates label and disenchant total.
- **Fix:** Call `ItemTip.cache.clear()` in `clientCacheClear()`, or key the cache on `seen`, the version.

### TAB-APPA-010: Tooltip says "no price for its materials" when the real reason is no item band

- **Tab:** Item tooltip and Item page "Disenchants into"
- **Severity:** Low
- **Classification:** CONFIRMED (repro)
- **Where:**
  - `core/goldintel/services/flips.py:217-219`: `de_outcome` returns `None` for "no band covers it", and so does `disenchant_value`
  - `core/goldintel/services/itemtip.py:183-186`: that becomes `{"can": True, "value": None}`
  - `web/app.js:688`: shows "no price for its materials"
  - `web/app.js:1320`: the Item page silently hides the whole card in the same case
- **Repro:** perf DB, Sample Sword (rare weapon, `item_level=None`):
  - `GET /api/item-tip/9000009` returns `disenchant: {can: true, value: null}`
  - hover in Auction House (`t_live.py`) shows `… Disenchant / no price for its materials`
  - `GET /api/items/9000009` returns `disenchant: null`, so the Item page has no card
- **Expected:** "Item level unknown: can't tell what it disenchants into", or similar, consistently on both surfaces.
- **Actual:** A wrong reason on the tooltip and nothing on the Item page.
- **Fix:** Return a reason from `disenchant_value` (no band / no prices) and show it in both places.

### TAB-APPA-011: "Compact database now" never finishes when the maintenance worker is off

- **Tab:** Settings (Compact)
- **Severity:** Low
- **Classification:** CONFIRMED (repro)
- **Where:**
  - `core/goldintel/api/server.py:1232-1238`: sets `db.compact_requested`, then `App.maintenance_worker.trigger()` only if the worker exists
  - `core/goldintel/maintenance.py:204-209`: only the worker clears it
  - `core/goldintel/update/runner.py:67`: automatic updates wait while the flag is set
- **Repro:** Server with `GOLDINTEL_MAINTENANCE=0` (a documented worker switch).
  1. `POST /api/db-compact` returns `"requested": true`.
  2. Polled every 5 s for 150 s; still `requested: true`. The card says "Compacting… background imports and syncs are paused until it finishes", with no cancel.
  3. After a restart with maintenance on, the stale request ran by itself at start (`server.log` 13:46:00 "compact database …").
- **Expected:** Refuse with "maintenance is turned off (GOLDINTEL_MAINTENANCE=0)", or run it on demand.
- **Actual:** A permanent "Compacting…" card, a false "imports paused" message, and automatic updates blocked.
- **Fix:** Return 409 when `App.maintenance_worker is None`, as the guide feed already does.

### TAB-APPA-012: Intel "Price alerts" shows the raw item key and hides which house an alert is for

- **Tab:** Market Intelligence
- **Severity:** Low
- **Classification:** CONFIRMED (repro)
- **Where:** `web/app.js:2149-2153`: `{ key: "item_key", label: "Item" }` with no name and no market column. `GET /api/alerts` (`server.py:257`) returns no name.
- **Repro:** Screenshot `work/appA/smoke2/shot_intel.png`: the alert row reads `9000001 · price below · 8s`. The same alert on Overview reads "Test Ore". Alerts are global: one created on the Horde page is listed unlabelled on the Neutral page.
- **Expected:** Item name with tooltip, plus a House column like the Watchlist's.
- **Actual:** As shown in the repro.
- **Fix:** Join names in `price_alerts()` and render `qname` plus `marketLabel(r.market_id)` when it differs from `state.market`.

### TAB-APPA-013: Add event accepts zero categories (silently becomes a raid event) and shows raw date errors

- **Tab:** Events
- **Severity:** Low
- **Classification:** CONFIRMED (repro)
- **Where:** `core/goldintel/api/server.py:1486`: `raw = d.get("categories") or ["raid_consumables","consumable_mats"]`, so an empty list is falsy and gets the default.
- **Repro:** API calls via `gi.py`. The UI sends an empty list when every box is unticked.

  | Body | Result |
  |---|---|
  | `{"name":"x","date":"2026-12-20","categories":[]}` | `200 {"event_id": 4}`, stored as `raid_consumables,consumable_mats` |
  | `{"date":""}` | `bad event: Invalid isoformat string: ''` |
  | `{"name":null}` | stored as the name "None" |

  The test events were deleted afterwards.
- **Expected:** "Pick at least one category" (the server already has that message); "Pick a date".
- **Actual:** A raid event the user didn't ask for, and raw parser errors.
- **Fix:** Use `d.get("categories")` with an `is None` check for the default, and validate name and date with friendly messages.

### TAB-APPA-014: "Send a test" says "enable a channel first" when the desktop channel is on but failed

- **Tab:** Settings (Notifications)
- **Severity:** Low
- **Classification:** CONFIRMED on Linux (repro); HIGH CONFIDENCE for a failing osascript or PowerShell
- **Where:** `web/app.js:4876`; `core/goldintel/alerts.py:248-270` (a failure just isn't appended to `sent`).
- **Repro:**
  1. `GET /api/alert-settings` shows `enabled: true, mac: true`.
  2. `POST /api/deals/test` returns `{"sent": []}`.
  3. The UI toast reads "Nothing sent — enable a channel first." (`t_settings.py`).
- **Expected:** "Desktop notification failed (see log)" or "not supported on this system".
- **Actual:** It tells the user to enable a channel that is already enabled.
- **Fix:** Return the failures or skipped channels with reasons from `notify()` and show them.

### TAB-APPA-015: Header search: Enter before the results arrive does nothing, and there's no "no match" feedback

- **Tab:** Header (item search)
- **Severity:** Low
- **Classification:** CONFIRMED (repro)
- **Where:** `web/app.js:714-727`. Enter acts only on `items[on]`, which a 120 ms debounce plus a fetch fill. The `itemPicker` (`:510`) handles a numeric id on Enter; the header search doesn't.
- **Repro:** `work/appA/pw/t_header.py`:
  - `fill("2592")` then Enter: the hash stayed `#/item/2570` (the previous page)
  - "zzzzqqq" then Enter: nothing happens and no message
- **Expected:** Enter on a typed id opens it; Enter on text waits for, or triggers, the search; "No items match" otherwise.
- **Actual:** Silent no-op.
- **Fix:** Mirror `itemPicker`'s numeric fallback, run the search immediately on Enter, and show an empty-list message.

### TAB-APPA-016: Intel "Shortage watch" took 10.8 s cold on the realistic database

- **Tab:** Market Intelligence (performance)
- **Severity:** Low
- **Classification:** POTENTIAL (single measurement)
- **Where:** `/api/signals/shortage` (`server.py:133`). Related to GB-050 ("signals_shortage not memoised", FIXED); a residual cold cost on big houses.
- **Repro:** `work/appA/sweep.py` on dv2: `200 10.75s 80026 /api/signals/shortage?market=forever.us.house-114`.

  | Request | Cold | Warm |
  |---|---|---|
  | shortage, house 114 | 10.75 s | 0.10 s |
  | shortage, house 116 | 1.72 s | — |
  | shortage, house 110 | 1.23 s | — |
  | `/api/items/2589/signals` (Item page card) | 4.0 s | — |

  The page itself renders in under 4 s; only the lazy card waits.
- **Expected:** Under ~5 s.
- **Actual:** The card spinner shows for about 11 s on the first visit after start.
- **Fix:** Profile with `/api/profile?path=/api/signals/shortage&market=…`; pre-warm it with the Intel page in the warmer.

### TAB-APPA-017: The bankroll and reserve kept in the app can't be cleared

- **Tab:** Settings (capital/reserve; the control lives on Flipping)
- **Severity:** Low
- **Classification:** HIGH CONFIDENCE (code)
- **Where:**
  - `web/app.js:2391-2395`: `saveCapital` skips empty fields, so `{capital:null}` is never sent
  - `web/app.js:2358`: `if (!cp.bankroll && saved.capital) cp.bankroll = fmtGold(saved.capital)`
- **Repro (code path):** Clear "Available gold" and press Plan. Nothing is saved, and the browser stores "". On the next visit the empty local value is refilled from the old saved capital. The API itself clears fine: `POST /api/settings {"capital":null}` → `capital: null` (verified).
- **Expected:** Clearing the field clears the saved amount.
- **Actual:** The old amount comes back.
- **Fix:** Send `null` for an emptied field when a saved value exists.

### TAB-APPA-018: Some settings writes skip the retrying user-write path

- **Tab:** Settings (Backups)
- **Severity:** Low
- **Classification:** POTENTIAL
- **Where:** `core/goldintel/api/server.py:1650-1660`. `backups_keep` calls `set_setting` and `commit` directly, without `_user_write`/the write lock. Every other Settings save is retried with backoff (GI-017).
- **Repro (code):** Under a busy database this raises `sqlite3.OperationalError` and becomes a 500 instead of the documented "NOT saved / retry". `int(1.5)` is also silently accepted as 1.
- **Expected:** The same busy handling as `/api/settings`.
- **Actual:** As described above.
- **Fix:** Wrap it in `self._user_write(...)`.

### TAB-APPA-019: Characters: a profession's "Seen" can read "20790 d ago"

- **Tab:** Characters
- **Severity:** Info
- **Classification:** POTENTIAL
- **Where:** `web/app.js:3939` uses `age(p.observed_at)`, and `age()` (`:57`) treats only 0 as "never".
- **Repro:** dv2: `character_profession` row `(1, 333, 133, 150, 1)` → `GET /api/characters` shows `observed_at: 1` and the page renders "Seen 20790 d ago". The importer writes 0 for "no time" (`companion/importer.py:1166`); the `1` probably came from older data or a test.
- **Expected:** "unknown"/"never" for sentinel timestamps.
- **Actual:** As shown in the repro.
- **Fix:** Treat `ms < 1e11` (before 1973) as unknown in `age()`.

### TAB-APPA-020: Smaller inconsistencies

- **Tabs:** various
- **Severity:** Info
- **Classification:** CONFIRMED (code or repro)

1. **Item page sell and buy quotes.** "Selling it fetches / Buying it costs" say "no current, recent or historical price", while the next card shows a 30-day median. The median needs 5+ days (GB-001), and the label doesn't say so. dv2 Linen Cloth: `sell_quote.label` vs `hist_median_30d=26`, 2 days.
2. **Native `confirm()`.** Privacy "Also delete backups older than now" (`app.js:5103`) and Hub "Save" (`:5224`) use the blocking `confirm()`, against the in-page `modal` convention (`:449`).
3. **Orphaned playbook choices.** Deleting a user event leaves its entry in `events.playbooks` (`server.py:1512-1516`). Harmless: ids are AUTOINCREMENT.
4. **Ignored resistance boxes.** In Add event, the "Resistance raid" boxes are silently ignored unless "Raid consumables" is ticked (`app.js:1926-1928`).
5. **Overlapping Advisor requests.** "Ask" can be pressed again while a request is in flight. Two parallel requests with `conversation_id=null` start two conversations (`app.js:4009-4020`).
6. **Mismatched cache-keep lists.** The client `KEEPS_CACHE` and the server `NO_INVALIDATE` differ: backups/create|keep and app-update/channel (`app.js:205` vs `server.py:379-382`). Harmless.

---

## Per-tab checklist

### Header

| Control | Status |
|---|---|
| Market selector: lists 15/3 markets, switches page, remembered per browser | OK |
| Latest scan pill | **BUG** TAB-APPA-001 |
| "● Live" / Import error pill (autowatch off here) | UNVERIFIED (needs the addon watcher) |
| "New prices — refresh" pill: appeared after an import, click refreshes in place and disappears | OK |
| Update indicator / progress wheel: header states, Restarting…, Updated, Failed, Stalled, reduced motion | OK (harness `test_app.js`, 9 tests) |
| Real install | UNVERIFIED (`GIT_UPDATES=0`) |
| Item search: "/" focus, list, arrows, Enter on a listed match, mousedown | OK |
| Item search: Enter before results, numeric id, no-match | **BUG** TAB-APPA-015 |
| Worker banner | OK (code) |
| Backfill pill | UNVERIFIED (backfill off) |

### App-wide item tooltip

| Control | Status |
|---|---|
| Hover delay | OK (Playwright on Auction House, Overview briefing) |
| Focus shows at once; Esc hides; hides on leave and scroll | OK |
| Card content (name, kind, sell price, resale + trust, median, trend, sales/day) | OK |
| Per-market cache | OK |
| Stale cache after refresh or settings change | **BUG** TAB-APPA-009 |
| "Disenchant" line wording | **BUG** TAB-APPA-010 |
| "Disenchants into" block (materials, chance, quantity, value, rates tag) | OK (harness `test_detracker`). Not seen with real data: neither database had a priced, item-levelled disenchantable item. |

### Overview / Briefing

| Control | Status |
|---|---|
| Rule-based briefing, with item-name anchors and per-line trust badges | OK |
| Write with AI, provider none: shows `ai_note` | OK |
| Write with AI, cloud provider without a key | **BUG** TAB-APPA-002 |
| "Rule-based version" button | OK (code) |
| KPIs (total gold, daily/weekly/monthly net) | OK; match `/api/overview` and the Characters account total (128g 45s 67c) |
| Best farming / crafting / flip / Neutral⇄Faction cards and their trust badges | OK |
| Coming up: links to `#/events/<id>`, day counts (20793/20794/20796 checked against the calendar) | OK |
| Market alerts table | OK |
| Price movement: row click opens the item | OK |
| Profession performance | OK |
| Empty states (dv2: no live prices) | OK |

### Auction House

| Control | Status |
|---|---|
| Search box + Enter, Search button, remembered query | OK |
| Column sort (asc/desc toggle, keyboard) | OK |
| Row click → Item page | OK |
| List values match Item page and tooltip (6 items: current, 30d avg, trend, units, demand) | OK |
| Export CSV | **BUG** TAB-APPA-008 |
| Stale rows: Buy 20 and Supply | **BUG** TAB-APPA-004 |
| Load time 0.7 s | OK |

### Item page

| Control | Status |
|---|---|
| Watch (toast; idempotent) | OK |
| Alert… dialog (3 kinds, check messages) | OK |
| Alert… with decimal values | **BUG** TAB-APPA-006 |
| + Cart (default "pay at most" = market value, toast) | OK |
| Buying it costs / Selling it fetches | OK on live data; wording Info (020.1) |
| Current market value (stale handling) | OK |
| Current min / median, Cost by quantity, Current listings | **BUG** TAB-APPA-004 |
| 30-day median / avg, Trend & risk, chart + forecast note | OK |
| At every house (flip column: 6s 35c → Neutral usual 10s after the 15% cut = 2s 15c, checked) | OK |
| Best days, Best hours (lazy) | OK |
| Your sales at this house | OK |
| "Disenchants into" card | OK (harness render with stub `work/appA/js/repro_de_item.js`); hidden-when-unvalued is **BUG** TAB-APPA-010 |
| Flags, Demand, Supply/borrowed/impact card (4.0 s cold on dv2, see TAB-APPA-016) | OK |
| Individual observations | OK |
| Load time 0.7 s (perf) / 2.7 s cold (dv2) | OK |

### Market Intelligence

| Control | Status |
|---|---|
| Signals table, "Show the N WATCH items" toggle, row detail | OK |
| Watchlist: Remove, row click, house column | OK |
| Price alerts: Delete | OK |
| Price alerts: display | **BUG** TAB-APPA-012 |
| Shortage watch | OK; cold time **BUG** TAB-APPA-016 |
| Supply in/out select (empty-state message) | OK |
| Dips + "Include structural decline" | OK |
| Best hours (whole house) | OK |
| Page load 2.1-3.5 s | OK |

### Alerts

| Control | Status |
|---|---|
| Deals table (test deal shown, kinds, "Sent to") | OK |
| Mark-seen of shown unseen deals only; nav badge refresh | OK (harness GB-116 + Playwright) |
| Raid pill on rows | OK (harness `test_events`) |

### Content Events

| Control | Status |
|---|---|
| Event cards, selection | OK |
| Selection after removal | **BUG** TAB-APPA-003 |
| Raid playbook card: countdown "In N days · phase", phase words, sources, timing, not-in-Forever list | OK |
| Playbook table (role, confidence, now/median/vs usual, listed, you hold, craft cost → sells for, suggested actions, row detail with evidence) | OK (harness + Playwright) |
| Measured / earlier-events column | OK (harness "after the event") |
| Scenario: rise/days inputs, Update, totals | OK |
| Started view (measured categories) | OK (API, past event) |
| Recurring view (fishing, DMF) | OK |
| Announced schedule card | OK |
| Add event POST with playbooks (`raid_general` + ticked resistance) | OK |
| Add event validation | **BUG** TAB-APPA-013 |
| Remove (confirm dialog) | OK |
| Navigation after remove | **BUG** TAB-APPA-003 |

### Gold Guides

| Control | Status |
|---|---|
| Search / topic / character / state filters | OK |
| Save / Unsave, Notes, Hide/Unhide, Mark reviewed, Flag exploit | OK (code + one Playwright save) |
| I tried it | **BUG** TAB-APPA-006 |
| Check with my data (items table, zones, claim vs your sessions) | OK |
| Add a guide yourself (bad URL message, duplicate message) | OK |
| Follow / Check now (feed disabled → clear 409 message) | OK |
| Real YouTube fetch | UNVERIFIED (network blocked) |

### AI Advisor

| Control | Status |
|---|---|
| Rule-based answer (flip list with confidence, "all amounts checked") | OK |
| Character and profile selects, New conversation, history reload | OK |
| Cloud provider without key | **BUG** TAB-APPA-002 (400 instead of fallback) |
| Double-submit | Info (020.5) |
| Real LLM | UNVERIFIED |

### Characters

| Control | Status |
|---|---|
| Account net worth (gold + stock; basis line "AH now 2.55g") | OK |
| Per-character gold and age, stock, net worth | OK |
| Professions table | OK; "Seen" sentinel is Info TAB-APPA-019 |
| Inventory details table with value/basis/trust | OK |
| Empty state | OK |

### Settings

| Card | Status |
|---|---|
| Your realm type: Save, own message, revert on failure | OK |
| Import data: format select, file, observed-at, "Choose a file first", duplicate re-import message, chrome refresh | OK |
| Import data: imported batch semantics | **BUG** TAB-APPA-005 |
| Data sources / Addon diagnostics / Data quality | OK |
| Compact database (perf DB: backup + analyze + vacuum, card cleared) | OK |
| Compact database with maintenance off | **BUG** TAB-APPA-011 |
| Backups: Back up now with busy poll, list, Keep validation (0 and 60 refused with a message), Restore (confirm → restart → page reloaded by itself, "Restored … kept as …") | OK |
| Backups: keep write path | POTENTIAL TAB-APPA-018 |
| Access token | **BUG** TAB-APPA-007 |
| App updates: disabled message (`GIT_UPDATES=0`); progress list | OK (harness) |
| App updates: Check now / Update now / auto / channel | UNVERIFIED (no git or release channel here) |
| Speed (slow-request list) | OK |
| In-game data ("addon not found", Write now) | OK; real write UNVERIFIED |
| Shared data repo / Own-house sync / Calibration / API keys | OK (load, render) |
| Shared data repo / Own-house sync / Calibration / API keys: actions that need network or keys | UNVERIFIED |
| Notifications: checkboxes save with toast and revert on failure; min profit | OK |
| Notifications: min profit decimals | **BUG** TAB-APPA-006 |
| Notifications: Send a test | **BUG** TAB-APPA-014 |
| Remote view: on (URL, PIN), New PIN, off; via API, the UI paint follows the same answers | OK |
| Streamer mode | OK |
| AI model: provider/model Save, Check, status | OK |
| Privacy: cloud switch (harness GB-037), purge names (none stored here) | OK |
| Privacy: native `confirm()` | Info |
| My acquisition costs: add via picker, edit, remove, revert on failure | OK |
| My acquisition costs: decimals | **BUG** TAB-APPA-006 |
| Capital/reserve: saved and read | OK |
| Capital/reserve: clearing | **BUG** TAB-APPA-017 |
| Use my disenchant rates: toggle saves; min_n 3 refused, reverted to 20 | OK |
| Use my disenchant rates: tooltip cache | **BUG** TAB-APPA-009 |
| auctionhouse.fyi card, Blizzard houses card, Attribution | OK (render) |
| Sign-in: no session → "Open Gold Intel from its app"; expired/used link → clear page; valid link → dashboard | OK |

### In-game parity

Not applicable to these tabs beyond the item tooltip (the in-game tooltip is gameA/gameB scope). Dashboard tooltip, Item page and Auction House values agree with each other (6 items checked).

---

## Counts

| Severity | IDs | Count |
|---|---|---|
| Critical | — | 0 |
| High | — | 0 |
| Medium | 001, 002, 003, 004, 005, 006 | 6 |
| Low | 007, 008, 009, 010, 011, 012, 013, 014, 015, 016, 017, 018 | 12 |
| Info | 019, 020 (6 sub-items) | 2 |

**Total:** 20 IDs (6 Medium, 12 Low, 2 Info).

**By classification:** 15 CONFIRMED (of which 14 by reproduction, 1 (TAB-APPA-014) on Linux by reproduction, high confidence elsewhere), 1 HIGH CONFIDENCE (017), 3 POTENTIAL (016, 018, 019), 1 CONFIRMED by code or repro (020, Info).

**Artifacts:**
- `work/appA/pw/*.py` (Playwright)
- `work/appA/js/*.js` (harness repros)
- `work/appA/gi.py`, `work/appA/sweep.py`
- `work/appA/smoke*/out.txt` and screenshots

# gameB: in-game audit (Farm, Route, Deals, Crafting, Trackers, Item intel, Settings, tooltips, professions, mail, disenchant, diagnostics, Core lifecycle, Bounds)

Snapshot: `/home/claude/bughunt2/src` (0.14.1, 2f28d50). Nothing under `src/` was modified. Port 8975 wasn't needed: the data files were written in-process by the app's own writer (`datafile.build` + `datafile.write`).

## How this was run

- **Realistic data files.** Both were written by the app's own writer (`work/gameB/gen.py`).
  - `GoldIntelData_perf.lua`: from `tools/make_perf_db.py --days 3`, about 2,500 items per house.
  - `GoldIntelData_dv2.lua`: from one copy of `/tmp/dv2.db`, about 4,500 items per house, with Enchanting and priced disenchant materials.
  - Both database copies were deleted afterwards.
- **Boot harness.** `work/gameB/boot.lua` boots the real addon in TOC order in `mock_wow.lua` plus `compat51.lua` (Lua 5.4 with the 5.1 emulation; no real 5.1 library is installed here).
- **Stricter client layer.** `work/gameB/strict.lua` records the following:
  - bad `SetPoint` anchors and offsets, NaN/inf/negative `SetWidth`/`SetHeight`/`SetSize`;
  - `SetFormattedText` format errors;
  - non-number `SetTextColor`/`SetAlpha`/`SetValue`;
  - bad `AddLine` colour or wrap arguments, and `table.concat` failures;
  - every capitalised widget method the mock silently no-ops.
- **Scenario scripts.** `work/gameB/s1_*.lua` … `s15_*.lua` drive every control listed below. Run one with `python3 -B work/gameB/run.py work/gameB/<script> <data file> [args]`. Each output is saved next to its script as `work/gameB/out_*.txt`.
- **Baseline.** The existing suite passes: `python3 -B tools/luarun.py` gives 414 passed, 0 failed.
- **Client-API results.** Across all runs, strict.lua flagged nothing except `SetText(number)` on route pin numbers (RouteMap.lua:323). The real client accepts that, so it is not a bug.
  - The no-op'd methods were all real API for their widget types: SetAllPoints, SetJustifyH/V, SetMaxLines, GetStringHeight, SetFontObject, SetMaxLetters, SetPropagateKeyboardInput, SetObeyStepOnDrag and similar.
  - No `string.format('%d', float)`, `table.concat` or `#`-on-holes problem was reproducible.

---

## Findings

### TAB-GAMEB-001: In-game tabs ignore the clock-skew correction (GB-149 fix incomplete): wrong ages, false "stale" banner, wrong "since the app's data" counts
- **Tab:** Deals & flips, Crafting, Trackers, Item intel (every `ns.tabs` page)
- **Severity:** Medium
- **Classification:** CONFIRMED (repro)
- **Where:**
  - `addon/GoldIntel/Tabs.lua:56-59` (`T.age = ns.now() - sec.t`), also used by lines 78 (`T.rowTrust`), 112-119 (`T.ageText`) and 217-219 (stale banner);
  - `TabAuctions.lua:258` (`histRows`: `since = sec.t`) and `:547` (`ns.de.since(sec.t)`);
  - `Disenchant.lua:369-377`.
- **The bug:** GB-149 made the core ages use the computer-clock correction `D.fileTime()` (Data.lua). The extension sections' own `t` (computer clock) is still compared raw with `ns.now()` (realm clock).
- **Repro:** `work/gameB/s3_skew.lua` with the computer 5 h behind the realm (detected through the ack, `D.skew = -17400`) and data written 10 min ago:
  - Core: `D.fileAge=1210s`, Home "Prices: 30 min ago", badge "Prices 30 min ago".
  - Every tab header: "Data as of 08:25 · 5 h old" (`out_s3_skew_5h.txt`).
  - With 7 h behind, Deals shows the stale banner on fresh data: `TabDeals … 7 h old … stale=true` (`out_s3_skew_7h.txt`).
  - Without skew, both agree (`out_s3_skew_none.txt`).
- **Consequences:**
  - Row trust badges (age = `ag` + section age) are inflated the same way.
  - History's "read in game since the app's data" rows and the Disenchant view's "N in game since the app's data" compare realm-clock record times with the computer-clock `sec.t`. Mail the app already imported is shown a second time (computer behind), or new mail is hidden (computer ahead).
- **Expected:** the same age as the core (about 20 min). **Actual:** 5 h, plus a stale banner at 6 h for Deals.
- **Fix:** use `D.fileTime(sec.t)` in `T.age`, `histRows` and `de.since` (one helper, e.g. `T.secTime(sec)`).

### TAB-GAMEB-002: "Everything is saved" while in-game changes are waiting: cart adds, watch/unwatch/tracker removals, disenchants, crafts and trainer data are never counted as unsaved
- **Tab:** Home bar and banner, Save prompt (affects Deals, Crafting, Trackers, Disenchant capture)
- **Severity:** Medium
- **Classification:** CONFIRMED (repro)
- **Where:**
  - `addon/GoldIntel/UI.lua:15-27`: `dirtySummary` only sums scans, searches, sales, sessions, recipes and cart.
  - `Disenchant.lua:197` (`markDirty("disenchants")`), `Collectors.lua:550` (`"crafts"`) and `:601` (`"trainer"`) mark kinds the summary never reads.
  - `AHPanel.lua:399-412` (`ns.cartAddLocal`), `TabDeals.lua:64-84` and `TabAuctions.lua:44-56` (`TA.request`) never call `markDirty` at all. `"cart"` has a label in `DIRTY_LABEL`, but nothing marks it.
- **Repro:** `work/gameB/s4_dirty.lua` adds a Deals-tab cart line, queues one watch request and records one disenchant cast. `out_s4_dirty.txt` shows:
  - `ns.dirty: disenchants = 1`, `dirtySummary: 0 ''`;
  - Home bar "Everything is saved. Prices: 11 min ago.", banner hidden;
  - Save prompt "Save your data for Gold Intel and load the app's newest prices?".
- **Expected:** "Not saved yet: 1 cart change, 1 watchlist change, 1 disenchant …". **Actual:** "Everything is saved."
- **Fix:** add the missing kinds to `DIRTY_LABEL` and the summary's order list. Call `ns.markDirty("cart")` in `cartAddLocal`/`cartRemove`/TabDeals' other-house add, and `ns.markDirty("requests")` in `TA.request`.

### TAB-GAMEB-003: Read-only (newer-schema) mode still offers "Save it to Gold Intel now?" and "Not saved yet: …", but everything done in the session is discarded
- **Tab:** Core lifecycle, Home, Farm, Save prompt, Settings
- **Severity:** Medium
- **Classification:** CONFIRMED (repro)
- **Where:**
  - `addon/GoldIntel/Core.lua:202-212` (read-only mode) and `:385-397` (`offerSave` / `askSave`);
  - `UI.lua:89-92` and `:284-303` (Settings info has no read-only line);
  - `Shell.lua:512-516`.
- **Repro:** `work/gameB/s15_ro.lua` loads saved data with `schema = 3`, then starts and stops a farming session. `out_s15_ro.txt` shows:
  - prompt shown, "Farming session finished (2 min). Save it to Gold Intel now?";
  - Home bar "Not saved yet: 1 farming session. Saving reloads your UI for a moment.", banner shown.
  - `s8_core.lua` confirms that at logout the original table is restored and the session, cart line and setting change are gone (`out_s8_core.txt`).
  - The only notice is one chat line 5 s after login. The window, Settings info and badges never mention it (`Settings info mentions read-only: false`, update badge empty).
- **Expected:** no save offer, plus a persistent banner or badge saying "read-only: nothing from this session is kept, update the addon". **Actual:** the user is invited to save and silently loses the session, cart adds and mail records.
- **Fix:** in read-only mode, skip `offerSave`, have `askSave`/the Home bar say read-only, show `ns.schemaNote` in the update badge and the Settings info.

### TAB-GAMEB-004: Item tooltip and Item intel tab show different medians and confidence for the same item and house
- **Tab:** Item intel vs item tooltips (in-game consistency)
- **Severity:** Low
- **Classification:** CONFIRMED (repro; the root cause is app-side)
- **Where:**
  - `addon/GoldIntel/Tooltip.lua:56,65` (the market row `med`/`days`/`cf`);
  - `TabIntel.lua:93,103-105` (the intel row `md`/`dh`/`cf`);
  - app side: the core items string (trustexport) vs `core/goldintel/companion/ingame/intel.py:189-196` (`hist_median_30d`, the sell-quote confidence).
- **Repro:** `work/gameB/s13_cons.lua` on the perf file (`out_s13_cons.txt`):
  - Item 9000005, tooltip: "31-day median 4s 33c", "Confidence 66%". Item intel: "30-day median 4s 45c", trust 76%.
  - Item 9000001: 9s 1c vs 8s 79c.
  - Item 9000009: the tooltip shows no median (med == mv), while Item intel shows "26-day median 45g 80s 29c". Confidence 32% vs 36%.
- **Expected:** one median and one confidence per item and house, or labels that say which is which. **Actual:** two different "N-day median" values for the same item.
- **Fix:** export the same median window to both (or label the intel one "30-day history median"), and name the confidence ("price confidence" vs "resale confidence").

### TAB-GAMEB-005: Farming session counts disenchant (and any non-mob loot-window) materials as farmed loot
- **Tab:** Farm
- **Severity:** Low
- **Classification:** CONFIRMED (repro)
- **Where:** `addon/GoldIntel/Farming.lua:30-34` and `:76-91`. Every bag increase during any loot window counts. The disenchanted item leaving the bags isn't subtracted.
- **Repro:** `work/gameB/s12_de.lua` starts a session, then disenchants a bag item (loot source `Item-…`). `out_s12_de.txt` shows `farm session items: 10940 = 2`. The Strange Dust is valued on the Farm page and in "per hour".
- **Expected:** materials from disenchanting your own items (loot source GUID `Item-…`; also lockboxes and clams) are not farm income. **Actual:** they are counted.
- **Fix:** in `LOOT_OPENED`, read `GetLootSourceInfo(1)`. Don't set `lootOpen` when the source is an `Item-` GUID, or while `ns.de` has an open cast.

### TAB-GAMEB-006: Damaged SavedVariables list elements (not whole fields) break Home, Farm, Trackers and the cart login reconcile
- **Tab:** Core lifecycle (damaged SV), Home, Farm, Trackers
- **Severity:** Low
- **Classification:** CONFIRMED (repro)
- **Where:**
  - `addon/GoldIntel/Core.lua:174-189,226-228`: GB-148 repairs only wrong-typed top-level fields, not elements.
  - Element crashes: `UI.lua:36,109` (a scan without `t`), `UI.lua:207,213` (non-table session), `TabAuctions.lua:58-60,70` (non-table `tabReq` entry), `AHPanel.lua:518` (non-table `cartAdd` entry). The last aborts the cart reconcile at login.
- **Repro:** `work/gameB/s8_core.lua`, second part (`out_s8_core.txt`):
  - `PLAYER_LOGIN: AHPanel.lua:518: table index is nil`
  - `page:Home: UI.lua:109: attempt to perform arithmetic on a nil value`
  - `page:Farm: UI.lua:213: attempt to index a number value`
  - `page:TabAuctions: TabAuctions.lua:70: attempt to index a number value`
- **Expected:** bad entries moved to `GoldIntelDB.damaged` like whole fields, and the pages working. **Actual:** page errors (shown on the page and in chat).
- **Fix:** at ADDON_LOADED, filter non-table elements out of `scans`, `sessions`, `cartAdd`, `tabReq` (and require `t` on scans), keeping them under `damaged`. Not a regression of GB-148, which was about the app's data file and whole SV fields.

### TAB-GAMEB-007: Shopping list "Search" is offered (and spends the press's AH request) for materials you already have enough of
- **Tab:** Crafting > Shopping list
- **Severity:** Low
- **Classification:** CONFIRMED (repro)
- **Where:** `addon/GoldIntel/TabCraft.lua:414-415`. `enabled = ns.scan.ahOpen and r.src == "a"` has no `toBuy(r) > 0` check; the Cart button on line 413 has it.
- **Repro:** `work/gameB/s14_plan.lua` (`out_s14_plan.txt`):
  - Sample Cloth shows Buy 0 (have 10 of 5): "Cart shown=false … Search shown=true".
  - Clicking it sends `SendSearchQuery 9000007` with target `want = 0`.
- **Expected:** no Search on a row with nothing to buy, as the action bar's `nextSearch` already does. **Actual:** a wasted AH request and a target that can never buy.
- **Fix:** `enabled = function(r) return ns.scan.ahOpen and r.src == "a" and toBuy(r) > 0 end`.

### TAB-GAMEB-008: Route page title repeats the zone when the route has no name ("Tanaris · Tanaris")
- **Tab:** Route
- **Severity:** Low (cosmetic)
- **Classification:** CONFIRMED (repro)
- **Where:** `addon/GoldIntel/RouteMap.lua:499`. `datafile.py:598` writes `name = act.get("name") or ""`, so an empty name is normal.
- **Repro:** `work/gameB/s10_map.lua` gives "route name (empty name): 'Tanaris  ·  Tanaris'" (`out_s10_map.txt`).
- **Expected:** "Tanaris". **Actual:** "Tanaris · Tanaris".
- **Fix:** append the zone only when `r.name ~= ""` and `r.name ~= r.zone`.

### TAB-GAMEB-009: Mail records over 2,000 per list are dropped silently (not counted, no chat note)
- **Tab:** Mail
- **Severity:** Low
- **Classification:** CONFIRMED (code is conclusive)
- **Where:** `addon/GoldIntel/Mail.lua:66-72`: `while #list > MAX do table.remove(list, 1) end`, with no `ns.noteCapped`.
  - Disenchant does count its cap (`Disenchant.lua:191-194`, `deDropped`), and positions/drops/sessions do too (GB-084, Bounds.lua).
  - Unimported sales/purchases/returns beyond 2,000 per character vanish without a trace; `/gi size` and the capped note never mention them.
- **Expected:** counted in `account.capped.mail` and said once, like the other caps. **Actual:** silent.
- **Fix:** call `ns.noteCapped("mail", 1)` plus a one-time `ns.print` in `store()` when it trims.

### TAB-GAMEB-010: `/gi item <name>` fails for an item that is in the export but not in the client's cache
- **Tab:** Item intel (`/gi item`)
- **Severity:** Low
- **Classification:** CONFIRMED (repro)
- **Where:** `addon/GoldIntel/TabIntel.lua:57-68`. `I.resolve` uses only `C_Item.GetItemInfo(name)`, which needs the item cached; the export's own rows carry `n`.
- **Repro:** `work/gameB/s16_itemname.lua` (`out_s16_itemname.txt`): "Sample Herb in the export rows: true", then "Item intel: couldn't find 'Sample Herb' (the client may not have it cached: shift-click it instead)." With the client cache simulated, `s6_intel.lua` resolves the same name.
- **Expected:** exported items resolve by name from `sec.houses[*].rows[*].n`. **Actual:** "couldn't find".
- **Fix:** before the client lookup, match the lower-cased text against the section rows' `n`.

### TAB-GAMEB-011: Crafting "My recipes" chip shows ON while it isn't applied (your character isn't in the app's list)
- **Tab:** Crafting > Top crafts
- **Severity:** Low
- **Classification:** CONFIRMED (repro)
- **Where:** `addon/GoldIntel/TabCraft.lua:77` (`mine = st.mine and me ~= nil`) and `:426` (`pg.mineChip:SetOn(st.mine)`).
- **Repro:** `work/gameB/s2_tabs.lua` (`out_s2_tabs.txt`). The player isn't one of `sec.chars` (`myIndex=nil`), yet the chip is lit and the summary reads "every character's recipes". Clicking the chip changes nothing visible.
- **Expected:** the chip greyed out (or "My recipes (character not in the app's data)"). **Actual:** ON but ignored.
- **Fix:** `pg.mineChip:SetOn(st.mine and myIndex(sec) ~= nil)`, plus a tip when `me == nil`.

### TAB-GAMEB-012: Adding an item that is already on the in-game cart changes its quantity silently
- **Tab:** Deals & flips (Cart), Crafting (Mats, shopping Cart, All to cart)
- **Severity:** Info
- **Classification:** CONFIRMED (repro)
- **Where:** `addon/GoldIntel/AHPanel.lua:402-404`. The update branch of `ns.cartAddLocal` doesn't print; only a new line prints "Added …".
- **Repro:** `work/gameB/s2_tabs.lua`. Mats pressed twice prints "Added 20x …" once; the second press raises the line to 40 with no message (`out_s2_tabs.txt`, `cartAdd … q = 40`).
- **Expected:** "Cart: item now 40x (was 20x)". **Actual:** no feedback.
- **Fix:** print an "updated" line in that branch.

### TAB-GAMEB-013: The main window's Scale slider rescales the window that holds the slider while you drag it
- **Tab:** Settings (Windows row)
- **Severity:** Low
- **Classification:** UNVERIFIED (needs the real client)
- **Where:** `addon/GoldIntel/Windows.lua:255-264`: the slider's `OnValueChanged` calls `Wn.setScale(row.sel, v)` live. For "Main window" that is the frame the Settings page is in (`Shell.lua:824-829`).
- **The risk:** in the client, a slider drag maps cursor position to value in the slider's own scaled coordinates. Scaling its parent mid-drag moves the thumb under the cursor, which can feed back (jumpy or runaway values). The mock can't simulate a drag.
- **Expected:** a smooth drag. **Actual:** unknown; it needs an in-client check.
- **Fix:** for the window that holds the slider, apply the scale on `OnMouseUp` (show the value live, apply on release).

---

## Per-tab checklist

**Deals & flips (TabDeals.lua)**: script `s2_tabs.lua`

| Item | Result |
|---|---|
| View tabs Flips / N<->Faction / AH>vendor / Vendor>AH | OK |
| Empty texts (and the app's `why`) | OK |
| House chip cycling (Horde (here) > Alliance > Neutral > back) | OK |
| Upcoming raid header line, its house only | OK |
| "top N of M" | OK |
| Row trust badge | BUG TAB-GAMEB-001 (age under clock skew) |
| Cart, same house (`cartAddLocal`, at = here) | OK |
| Cart, other house (cross N > H, at = neutral, own line + message) | OK |
| Cart repeat | BUG TAB-GAMEB-012 (Info) |
| Search: one SendSearchQuery per press, two clicks in one press = 1 request | OK |
| Search hidden on rows bought at another house | OK |
| Search hidden while the chip shows another house | OK (by design) |
| Action bar: Save now / Buy after a search | OK |
| Row click opens the app URL (route exists in web/app.js) | OK |
| Vendor > AH "App" action | OK |

**Crafting (TabCraft.lua)**: scripts `s2_tabs.lua`, `s14_plan.lua`

| Item | Result |
|---|---|
| Top crafts list, summary, profession menu, Mats xN chip (1/5/10/20 cycle) | OK |
| Mats adds q × N at this house | OK |
| Open | OK |
| My recipes chip | BUG TAB-GAMEB-011 |
| Level plan: plan menu, summary (ok=0 "Can't get past"), gather legs ("Mine:"/"time") | OK |
| Leg Mats (vendor items listed, AH items to cart, totals rounded up) | OK |
| Shopping list rows, Cart | OK |
| Shopping Search | BUG TAB-GAMEB-007 |
| Action bar "Search: next material" / "All to cart" at the AH | OK |
| Identity via GUID / bare name | OK |

**Trackers (TabAuctions.lua)**: scripts `s1_pages.lua`, `s12_de.lua`; the existing `test_tab_auctions.lua` covers the merge, Cancel, Check and watch flows.

| Item | Result |
|---|---|
| Six views and their empty texts | OK |
| Summaries | OK |
| Live merge, Read my auctions / Cancel / Check one per press | OK (suite) |
| Watch / Unwatch / Remove queue | OK, but unsaved state BUG TAB-GAMEB-002 |
| History "game" rows and Disenchant "since" counts | BUG TAB-GAMEB-001 |

**Item intel (TabIntel.lua)**: script `s6_intel.lua`

| Item | Result |
|---|---|
| List, filter (match and "not in export"), row click, detail lines | OK |
| Hours lines | OK (code; no hourly data in either file) |
| DE breakdown lines | OK (code + tooltip path) |
| `/gi item` link, id, hovered, empty | OK |
| `/gi item` by name of an uncached exported item | BUG TAB-GAMEB-010 |
| Shift-click hook (HandleModifiedItemClick) | OK |
| Search one per press | OK |
| Show in the app | OK |
| Consistency with the tooltip | BUG TAB-GAMEB-004 |

**Settings (UI.lua P[5], Shell.buildDisplaySettings, Windows.settingsRow, Options.lua)**: script `s7_settings.lua`

| Item | Result |
|---|---|
| All options, Save now, Run diagnostics, Delete stored scans (two presses) | OK (code) |
| Display checks: locked, compact, navMini, bagColors, toasts | OK |
| Window picker (8 windows), Scale slider, Reset window, Reset all | OK in mock; drag UNVERIFIED, TAB-GAMEB-013 |
| Show guide, Show hidden items | OK |
| Blizzard options panel: all 20 checkboxes, including "Show in Blizzard AH window" | OK (state mirrors settings, toggles persist) |
| Size line | OK |
| Settings info read-only notice | BUG TAB-GAMEB-003 |

**Tooltips (Tooltip.lua)**: scripts `s5_tip.lua`, `s13_cons.lua`

| Item | Result |
|---|---|
| Market, lowest, median, resale, caution, confidence, sales, verdict, Neutral/flip there, craft cost, vendor | OK |
| Shift = stack | OK |
| DE breakdown line ("1-2 Strange Dust 75% · 1-2 Lesser Magic Essence 20% = ~1s 93c (typical)") | OK |
| Variant line ("This variant = 9g") | OK |
| Consistency with Item intel | BUG TAB-GAMEB-004 |

**Profession panel (Professions.lua)**: script `s11_prof_mail.lua`. Learned-only rows, priced only, profit order, selection via EventRegistry, closes with the window: OK.

**Mail (Mail.lua, Extras.lua)**: script `s11_prof_mail.lua`

| Item | Result |
|---|---|
| Sale / purchase / expired read once; second pass adds nothing | OK |
| Send-to-crafter press 1 attaches, press 2 sends (mailName without surname), the book credits what was attached | OK |
| Collect cart items (all houses' cart ids) | OK |
| Collect all (money + items, "Took 1g and 1 item") | OK |
| 2,000 cap | BUG TAB-GAMEB-009 |

**Disenchant capture (Disenchant.lua)**: script `s12_de.lua`

| Item | Result |
|---|---|
| Loot-window path, reopen never twice, corpse loot ignored, chat fallback, diagnostics counters, `/gi diag` line | OK |
| Effect on Farm | BUG TAB-GAMEB-005 |
| Unsaved-count | BUG TAB-GAMEB-002 |

**Farm (UI.lua P[3], Farming.lua)**: script `s9_farm_route.lua`

| Item | Result |
|---|---|
| Start/Stop via the bar; stats (loot coin, items worth at max(AH after cut, vendor), per hour) | OK, values traced to the data file |
| Last session shown after stop | OK |
| Disenchant loot counted | BUG TAB-GAMEB-005 |

**Route (RouteMap.lua, World.lua)**: scripts `s9_farm_route.lua`, `s10_map.lua`

| Item | Result |
|---|---|
| Page list, Start (nearest stop, arrival advances), waypoint, tracker text/distance, "Go to zone" when away, Skip/Stop | OK |
| Map overlay draw and the option off hides it | OK |
| `/gi route` / `route diag` / `route stop` | OK |
| Arrow bearing math | OK (checked by hand) |
| Title with an empty name | BUG TAB-GAMEB-008 |

**Diagnostics**: script `s7_settings.lua`. `/gi diag`, `/gi errors` (empty and with errors), `/gi size`, `/gi perf`: OK.

**Core lifecycle (Core.lua)**: script `s8_core.lua`

| Item | Result |
|---|---|
| Login | OK |
| Read-only newer schema: the original is restored at logout, untouched | OK |
| Read-only UX | BUG TAB-GAMEB-003 |
| Damaged whole fields kept in `damaged` | OK |
| Damaged elements | BUG TAB-GAMEB-006 |
| Restart / reload note (`addonUpdateNote`) | OK (code) |
| Slash chain (Core → Options → RouteMap → TabIntel → Press): every `/gi` subcommand exercised | OK |

**Bounds (Bounds.lua)**: acked-only trimming, session cap with note, drops cap counted, `fitRect`/`keepOnScreen`: OK (code). Mail cap: BUG TAB-GAMEB-009.

**Performance:** booting with either real data file and opening all 14 pages takes well under 1 s in the mock, so nothing came near ~5 s.

---

## Counts

- **Findings:** 13 (TAB-GAMEB-001 … 013)
- **By severity:**

| Severity | Count | Findings |
|---|---|---|
| Critical | 0 | |
| High | 0 | |
| Medium | 3 | 001, 002, 003 |
| Low | 9 | 004, 005, 006, 007, 008, 009, 010, 011, 013 |
| Info | 1 | 012 |

- **By classification:**

| Classification | Count | Findings |
|---|---|---|
| CONFIRMED | 12 | 001-012 (011 by repro, 009 by code) |
| HIGH CONFIDENCE | 0 | |
| POTENTIAL | 0 | |
| UNVERIFIED | 1 | 013 |

- **GB register:** 001 is an incomplete fix of GB-149 for the extension tabs; the core path is fixed. 006 extends GB-148's scope and is not a regression. No other GB is re-reported.

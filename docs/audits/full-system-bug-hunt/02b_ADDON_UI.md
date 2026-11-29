# 02b — Addon UI bug register (agent `addonui`)

Scope: the addon's UI Lua in `src/addon/GoldIntel`: Shell.lua, Style.lua, UI.lua, Tabs.lua, TabDeals.lua, TabCraft.lua, TabAuctions.lua, TabIntel.lua, AHPanel.lua, Options.lua, Extras.lua, RouteMap.lua, Tooltip.lua (the rendering and hook side), Bindings.xml and GoldIntel.toc. The data path (Selling/Scanner/Collectors/Data) belongs to `addoncore`. This report cites it only where a UI defect runs through it.

Snapshot: `f739b56` (read-only). Client: WoW Forever 1.60.1, `## Interface: 16001`, Mainline code family (see `/home/claude/audit2/addon.md:26`).

**Method**
- Every UI file was read in full.
- Reproductions were run with the snapshot's own mock client (`src/tools/addon_test/mock_wow.lua`) through `tools/luarun.py`'s Lua runner. They live in `/home/claude/bughunt/work/addonui/`:
  - `run.py`: the runner.
  - `harness.lua`: boots the addon in TOC order. Unlike the stock mock, it fires `OnShow` when a hidden frame is shown, as WoW does.
  - `r01…r13*.lua`: one script per finding.
  - `all_outputs.txt`: the captured output of every script.
- Baseline: the existing suite passes, `python3 tools/luarun.py` → `addon tests: 232 passed, 0 failed`.
- `git status` in `src` was clean after every run.

**Installed build vs main:** the user's installed build has its own Shell.lua and Tabs.lua (sha1 match: commit `1055cc2`; copies in `work/addonui/inst/`). Against main, they differ only in the unverified-house badge and the header note (`Shell.lua:477-483`, `Tabs.lua:135`). So every Shell/Tabs finding below applies to the installed build too, unless it says otherwise.

## Summary

| ID | Title | Sev | Class |
|---|---|---|---|
| ADD-509 | "Next action" key runs a different AH action than the button on screen (posts/buys while "Cancel X" is shown) | High | CONFIRMED (repro) |
| ADD-511 | A refused search (AH busy, one-per-press) overwrites the *previous* item's buy quantity; Buy then buys the wrong amount (up to every unit under the max); the refusal message is wiped | High | CONFIRMED (repro) |
| ADD-512 | A deal clicked on Home sets the buy target without the app's quantity: Buy buys every listing under the price | Medium | CONFIRMED (repro) |
| ADD-501 | The first time the window opens each session or /reload, a Lua error is raised (`Shell.lua:541`, nil `nav`) | Medium | CONFIRMED (repro) |
| ADD-503 | My auctions & trackers > Auctions jumps back to the top after every Check/AH result and every minute | Medium | CONFIRMED (repro) |
| ADD-502 | With "Open beside the AH" off, closing the AH hides a window the user opened | Low | CONFIRMED (repro) |
| ADD-506 | Mail helper: `MAIL_CLOSED` clears a *global* `prep`; the prepared "Mail it to X" state survives closing the mailbox | Low | CONFIRMED (repro) |
| ADD-516 | Crafting > Shopping list: a refused "Search: X" press still advances to the next material; refusal text never shown on tab pages | Low | CONFIRMED (repro) |
| ADD-504 | "Sort: name" sorts by display text ("10x" < "1x" < "2x"; "~ " rows last) | Low | CONFIRMED (repro) |
| ADD-505 | Session badge restarts at every Save now (/reload) although it says "since you logged in" | Low | CONFIRMED (repro) |
| ADD-507 | Row tooltips show every number twice; "App signal" shows the raw code ("B") | Low | CONFIRMED (repro, simulated client tooltip) |
| ADD-508 | Item intel detail panel scrolls back to its first line on every refresh | Low | CONFIRMED (repro) |
| ADD-510 | Clicking a badge while the window is auto-compact switches page but keeps it hidden | Low | CONFIRMED (repro) |
| ADD-513 | Sidebar labels of added tabs overflow the 122 px sidebar ("My auctions & track…"); two "My auctions" entries | Low | CONFIRMED (screenshot + code) |
| ADD-514 | My auctions summary line truncated: the live counts and "(est.)" are cut off | Low | CONFIRMED (screenshot + code) |
| ADD-515 | Undercut counts disagree: badge "Undercut 1", summary "8 undercut (app)", Home "Undercut" stat (third source) | Low | CONFIRMED (screenshot + code) |
| ADD-520 | App rows show "cheapest" for a tie (live logic calls the same thing "matched") | Low | CONFIRMED (code + real data file) |
| ADD-517 | Right-click/dropdown menu is not clamped to the screen | Low | CONFIRMED (code) |
| ADD-518 | `/gi reset` clears scale/compact/lock but does not re-layout the open window | Low | CONFIRMED (code) |
| ADD-519 | Route: Stop clears whatever user waypoint is set; a /reload leaves the game waypoint without the route | Low | POTENTIAL |
| ADD-525 | Crafting summary fixed at 24 px (two lines): long plan summaries are cut | Low | POTENTIAL |
| ADD-521 | First click on a table column sorts descending, including text (Z→A) | Info | CONFIRMED (code) |
| ADD-522 | A "Cancel" button on every My-auctions row, though only one row can ever enable it | Info | CONFIRMED (screenshot + code) |
| ADD-523 | "Sold 0" badge next to "sold, in the mailbox 12g…" (chat-message counter; Forever message UNVERIFIED) | Info | UNVERIFIED |
| ADD-524 | Window background lets the quest tracker read through the content (screenshot) | Info | POTENTIAL |

**Counts:** 25 findings: 2 High, 3 Medium, 16 Low, 4 Info. 21 CONFIRMED (13 by a reproduction run, 8 by code analysis, the screenshot or the real data file), 3 POTENTIAL, 1 UNVERIFIED.

### KNOWN-IN-FLIGHT (reference only)
- **Tabs.lua `place()` column overlap/clipping and resizable/scalable windows.** Seen in the screenshot as:
  - the "Item" and "Qty" headers drawn over each other (with the sort arrow);
  - quantities printed over item names;
  - "Profit" values cut ("-13g 40s …");
  - item names cut ("Aquadynamic Fish A…").
- **My auctions doubled rows and the app's owned-auction unit price divided by quantity twice.**
  - Screenshot: each auction appears twice, an app row ("cheapest", source "4 h", Each 1c/0c) and a live row ("not checked", source "new").
  - Observation for whoever owns the fix (not a new finding): the merge needs `r.ch == me` (`TabAuctions.lua:33,144`), and `me` is `c.info.name` from `UnitName("player")` (`Core.lua:160-166`). The surname is stored separately as `nameSuffix`. The real data file writes `ch="Jarragar Lodeglimmer"` (evidence `GoldIntelData.lua`, `ext.auctions.mine.rows`), while the header shows "Jarragar". The comparison can never succeed for a character with a surname.

---

## Findings

### ADD-509 · High · CONFIRMED (repro) — "Next action" key binding runs the hidden AH page's action, not the one on screen
- **Location:**
  - `Selling.lua:830-837` (`ns.nextAction` picks the action from `A.currentTab()`);
  - `AHPanel.lua:664` (`A.currentTab` = `Sh.listName()`);
  - `Shell.lua:89-94` (for any non-list page, `listName()` returns the first list of the *last AH page used*, `S().ahPage`);
  - `Bindings.xml:3` (`GOLDINTEL_NEXT`);
  - `Shell.lua:362-365, 377` (the `[key]` hint is only added on list pages).
- **Reproduction:** `work/addonui/r09_next_key_on_tabs.lua`. At the AH, open Sell, then My auctions & trackers. The bar shows "Read my auctions" (with live owned auctions it would show "Cancel <item>").
  ```
  page on screen: TabAuctions | action bar main button: Read my auctions
  Next action key ran: postNext
  the button itself ran: queryOwned
  ```
- **Expected:** the bound "Next action" key does what the gold button on the visible page does (Cancel / Check / Read my auctions / Search material / Buy).
- **Actual:** it posts (last AH page Sell), cancels (Mine), snipes (Snipe), or buys / searches (Buy, Cart). This happens on every added tab (Deals & flips, Crafting & planner, My auctions & trackers, Item intel) and on Home, Scan, Farm, Route and Settings.
- **Impact:** one key press makes an AH request the user didn't see offered: an unintended post (deposit, a listing at the rules price), a buy step, or a cancel. The screenshot situation (bar says "Cancel Unstable Trigger") is exactly where a user would press the key.
- **Suggested fix:** route `ns.nextAction` through the window's current action-bar handler (`win.bar.main.run`, enabled state included) when the window is shown, and fall back to the list logic only when it isn't.

### ADD-511 · High · CONFIRMED (repro) — a refused search rewrites the previous target's quantity
- **Location:**
  - `Shell.lua:305-307` (row click: `A.search(d.id, d.max); if A.target then A.target.want = d.want end; ns.sell.message = nil`);
  - `Shell.lua:259` (menu "Search the Auction House", same pattern);
  - `AHPanel.lua:197-209` (on refusal `A.target` is left as it was);
  - `Selling.lua:602-605` (`buyPlan` buys `min(want, under)`, or every unit under the max when `want` is nil).
- **Reproduction:** `work/addonui/r11_refused_search_want.lua`:
  ```
  searched: SendSearchQuery 2589 | target: 2589 want 20
  Buy would buy: 20x 2589
  Iron Ore click: target is still 2589 want now 10 | bar status: nil
  Buy would buy: 10x 2589
  menu Search on a row without a quantity: target 2589 want nil
  Buy would buy: 50x 2589 for 4500c (every unit under the max)
  ```
- **Expected:** a refused search changes nothing about the existing target, and the bar says why (refusal text).
- **Actual:**
  - The old target's `want` is overwritten with the clicked row's quantity. Rows with no quantity (Vendor list, Sell, Mine, Shopping-list headers) set it to nil, so Buy buys every listing under the max.
  - The row-click handler also clears `ns.sell.message`, so "The Auction House is busy: press again" is never shown (`bar status: nil`).
- **Impact:** a wrong quantity is bought on the next Buy/Confirm press. Each unit is under the app's max, but the quantity can be far above what the app planned. This is easy to trigger by clicking rows quickly (one request per press; the AH throttle).
- **Suggested fix:** set `want` only when `A.search` returned true (as `TabDeals.lua:89-90` already does), and don't clear the message after a refusal.

### ADD-512 · Medium · CONFIRMED (repro) — Home deal click buys every listing under the price
- **Location:** `UI.lua:116-118` (`ns.ah.search(d.id, d.b)`, with no `want`). Compare `AHPanel.lua:511`, where the Buy page row has `want = d.u`, and `Selling.lua:602-605`.
- **Reproduction:** `work/addonui/r12_home_deal_want.lua`:
  ```
  Home deal row: Linen Cloth (the app says buy 20)
  target want: nil | Buy would buy: 500x for 4g 50s
  ```
- **Expected:** the same target as clicking the deal on Buy (up to `d.u` = 20 units).
- **Actual:** the target has no quantity, so Buy (the key binding, or the Buy page bar) buys every unit listed under `d.b`.
- **Impact:** over-buying far beyond the app's sized recommendation and demand.
- **Suggested fix:** pass the row's `u` as `want` after a successful search, as in `Shell.lua:305-306` (once ADD-511 is fixed).

### ADD-501 · Medium · CONFIRMED (repro) — Lua error on the first window open of every session or /reload
- **Location:** `Shell.lua:754` (`win:HookScript("OnShow", Sh.refresh)`); `Shell.lua:527-541` (`refresh` indexes `nav.lists` with `cur == nil`). The paths that hit it:
  - `Shell.lua:770-775` (`ns.toggleUI` calls `win:Show()` before `Sh.go`);
  - `Shell.lua:841-842` (`AUCTION_HOUSE_SHOW` does the same).
- **Reproduction:** `work/addonui/r01_first_open.lua`. The harness fires `OnShow` on `Show()` like the client:
  ```
  after /gi (first open): current page = Home  shown = true
  OnShow script errors: 1
     .../Shell.lua:541: attempt to index a nil value (local 'nav')
  ```
- **Expected:** no error.
- **Actual:** the error goes to the game's error handler: a popup with "Display Lua errors" on, and an entry in BugSack and similar tools. The window still opens because `Sh.go` runs next.
- **Impact:** an error on every first `/gi`, minimap click or AH visit per session and per Save now. It hides real errors among false ones. It applies to the installed build (identical code).
- **Suggested fix:** in `refresh()`, return early when `BY[cur]` is nil, or set `cur` before `win:Show()`.

### ADD-503 · Medium · CONFIRMED (repro) — My auctions list scrolls back to the top on every AH result and every minute
- **Location:**
  - `TabAuctions.lua:127-131, 176`: the memo key includes `ns.ah.gen`, `S.gen` and `math.floor(now()/60)`, and each change builds a new `out` table;
  - `Tabs.lua:437-441`: `SetRows` resets `offset = 0` whenever the rows table is a different table;
  - the same pattern in `histRows` (`TabAuctions.lua:205-215`).
- **Reproduction:** `work/addonui/r03_tab_scroll_reset.lua`:
  ```
  after scrolling: offset = 15
  plain refresh (nothing changed): offset = 15
  after an AH result (ns.ah.gen+1): offset = 0
  scrolled again: offset = 15
  a minute later, nothing changed: offset = 0
  ```
- **Expected:** the scroll position stays while the user works down the list.
- **Actual:**
  - Every Check press (its search result bumps `A.gen`, `AHPanel.lua:36`), every owned-auctions update and every minute rebuilds the list from the top.
  - The rows under the cursor change, so the next click on a row's Check/Cancel button hits a different auction.
- **Impact:** with 72+ rows (screenshot "top 72 of 81"), working down the list with Check is impractical, and button clicks land on rows the user didn't aim at.
- **Suggested fix:** keep the offset (clamped) when the section is unchanged, e.g. compare `sec` rather than row-table identity, or pass a keepScroll flag.

### ADD-502 · Low · CONFIRMED (repro) — with the AH-panel option off, closing the AH hides the user's window
- **Location:** `Shell.lua:835-855`: `AUCTION_HOUSE_SHOW` returns early (line 836) without setting `Sh.wasShown`, and `AUCTION_HOUSE_CLOSED` then takes the `win:Hide()` branch (lines 847-853).
- **Reproduction:** `work/addonui/r02_ahclose_hides.lua`:
  ```
  window open on Farm before the AH: true Farm
  AH open (panel option off): shown = true page = Farm
  AH closed: window shown = false  (expected true ...)
  ```
- **Expected:** with the option off, the AH never shows, hides or moves the window.
- **Actual:** the window closes when the AH closes.
- **Suggested fix:** in `AUCTION_HOUSE_CLOSED`, return when the panel option is off (or when `Sh.wasShown == nil`).

### ADD-506 · Low · CONFIRMED (repro) — mail "Send" state leaks across mailbox visits (global `prep`)
- **Location:**
  - `Extras.lua:202`: `ns.on("MAIL_CLOSED", function() prep = nil end)` runs before `local pending, prep` is declared at line 308, so it assigns the global `prep`;
  - `Extras.lua:356-358`: `paintSendButton` returns early while the local `prep` is set.
- **Reproduction:** `work/addonui/r06_mail_prep_global.lua` and `r06b_global_write.lua`:
  ```
  after press 1: Mail it to Gearhead | status: Attached 25 items for Gearhead: press Send again ...
  next visit, Send button: Mail it to Gearhead (stale: still the old prepared mail)
  press on the next visit -> Nothing is attached any more (items locked or moved?). Press Send to try again.
  globals created by MAIL_SHOW/MAIL_CLOSED: GoldIntelMailBar, prep
  ```
- **Expected:** closing the mailbox forgets the attach step; the next visit shows "Send to <crafter>".
- **Actual:**
  - The button keeps "Mail it to X" across visits.
  - The first press on the next visit is wasted on an error message.
  - The addon writes a stray global `prep`.
- **Suggested fix:** move `local pending, prep` above line 202 (or clear it inside the later block).

### ADD-516 · Low · CONFIRMED (repro) — Crafting shopping list skips a material when its search is refused
- **Location:**
  - `TabCraft.lua:438-441`: `st.next = i + 1` runs even when `ns.ah.search` returns false;
  - the action statuses ignore `ns.sell.message`: `TabCraft.lua:434, 441`, `TabDeals.lua:272-274`, `TabIntel.lua:269`.
- **Reproduction:** `work/addonui/r13_craft_next_skips.lua`:
  ```
  bar: Search: Linen Cloth
  pressed while the AH is busy: searches sent = 0 | bar now: Search: Linen Cloth
  after refresh, bar: Search: Silk Cloth (Linen Cloth was never searched)
  ```
- **Expected:** the material stays next until its search goes; the bar says "AH busy, press again".
- **Actual:** the material is skipped (the list wraps, so it comes back only after all the others), and nothing on the tab says why.
- **Suggested fix:** advance only on success, and show `ns.sell.message` in the tab action statuses.

### ADD-504 · Low · CONFIRMED (repro) — "Sort: name" sorts by display text
- **Location:**
  - `Shell.lua:164-168` (`plain(a.left) < plain(b.left)`);
  - row text from `AHPanel.lua:596` ("Nx name"), `618` (Mine "Nx name"), `511/522` ("~ " prefix).
- **Reproduction:** `work/addonui/r04_sort_name.lua`:
  ```
  Sell, Sort: name -> 10x Linen Cloth | 1x Green Bracers | 2x Silk Cloth | 3x Iron Ore
  Deals, Sort: name -> Iron Ore | Silk Cloth | ~ Green Bracers | ~ Linen Cloth
  ```
- **Expected:** alphabetical by item name.
- **Actual:** ordered by the quantity string (lexicographic). Provisional ("~") rows are grouped last.
- **Suggested fix:** sort on `ns.itemName(r.id)` (fall back to `plain(r.left)`).

### ADD-505 · Low · CONFIRMED (repro) — Session badge restarts at every Save now
- **Location:** `Shell.lua:857` (`Sh.loginMoney` is set on every `PLAYER_LOGIN`, which fires after /reload); `Shell.lua:456-458` (tooltip: "since you logged in").
- **Reproduction:** `work/addonui/r05_session_reload.lua`: `before Save now: Session +19g 65s 23c` → `after Save now (/reload): Session +0c`.
- **Impact:** the badge is wrong after any Save now, and the addon pushes the user to Save now often.
- **Suggested fix:** persist the login money per character in `GoldIntelCharDB`, reset on real login only (`PLAYER_ENTERING_WORLD` `isInitialLogin`), or relabel the badge.

### ADD-507 · Low · CONFIRMED (repro with a simulated client `SetItemByID`) — duplicated row tooltips and a raw signal code
- **Location:**
  - `Style.lua:300-305` (`SetItemByID`, then the row card);
  - `Shell.lua:193-219` (the card repeats Market value, Median, Lowest listed, Confidence and sales/day);
  - `Shell.lua:214` (`{ "App signal", e.sig }`, the raw letter);
  - `Tabs.lua:269-272` (item tooltip plus trust lines, so "Confidence" appears twice);
  - `Tooltip.lua:164-170` (the TooltipDataProcessor post-call adds the Gold Intel block to every item tooltip, including these).
- **Reproduction:** `work/addonui/r07_row_tooltip_dupes.lua`. The output shows "Market value", "Median", "Lowest listed" and the sales/day line twice, plus `Signal = Buy` alongside `App signal = B`.
- **Impact:** a cluttered tooltip. Users see an unexplained "B" (or "H"/"A").
- **Suggested fix:** when the item tooltip already carries the Gold Intel block, add only the row-specific lines (Expected profit, Vendor pays). Map `e.sig` through `D.SIGNALS`.

### ADD-508 · Low · CONFIRMED (repro) — Item intel detail panel resets its scroll on every refresh
- **Location:** `TabIntel.lua:165-171` (a new `lines` table on each refresh) and `Tabs.lua:437-441`.
- **Reproduction:** `work/addonui/r08_intel_detail_scroll.lua`: `scrolled detail: offset = 6` → `after a refresh ...: offset = 0`.
- **Impact:** up to about 16 detail lines in a panel that shows about 7. Each bag update or the 10 s fallback jumps it back to the top.
- **Suggested fix:** keep the offset when the item shown is unchanged.

### ADD-510 · Low · CONFIRMED (repro) — badge click while auto-compact keeps the page hidden
- **Location:** `Shell.lua:663` (it only clears `S().compact`, not `Sh.autoCompact`); `Shell.lua:505-507`.
- **Reproduction:** `work/addonui/r10_badge_autocompact.lua`: `after clicking a badge: page = Auctions  content shown: false`.
- **Suggested fix:** also clear `Sh.autoCompact` (as the "+" button does, `Shell.lua:648`) before `Sh.go`.

### ADD-513 · Low · CONFIRMED (screenshot + code) — sidebar labels overflow; duplicate navigation entries
- **Location:**
  - `Shell.lua:20` (`NAV_W = 122`);
  - `Shell.lua:702-704` (the label is anchored LEFT only, with no width and no truncation);
  - long labels from `TabAuctions.lua:470` ("My auctions & trackers") and `TabCraft.lua:252` ("Crafting & planner").
- **Evidence:** screenshot. The sidebar reads "My auctions & track", cut at the page edge. It lists both "My auctions" and "My auctions & trackers", and both "Buy" and "Deals & flips".
- **Suggested fix:** shorter labels (or a RIGHT anchor with word-wrap off, plus a tooltip), and wording that tells the core lists and the app tabs apart.

### ADD-514 · Low · CONFIRMED (screenshot + code) — My auctions summary truncated
- **Location:** `TabAuctions.lua:426-441` (up to 5 parts joined) and `477-480` (one line, word-wrap off).
- **Evidence:** screenshot: "…expected profit -33g 3s …". The "(est.)" qualifier and the whole live part ("live here: N auctions, M undercut") are cut.
- **Impact:** the live/app distinction the summary was written for is invisible, and the estimate isn't marked as one.
- **Suggested fix:** two lines, or move the live counts into the header extra.

### ADD-515 · Low · CONFIRMED (screenshot + code) — three different undercut counts
- **Location:**
  - `Shell.lua:465-468`: the badge counts live item groups in state undercut **or matched**, else `#A.undercuts`;
  - `TabAuctions.lua:429`: the app's per-auction count across all characters;
  - `TabAuctions.lua:436`: the live per-group count, undercut only;
  - `UI.lua:101-103`: Home counts `#ns.ah.undercuts`.
- **Evidence:** screenshot: badge "Undercut 1" next to "8 undercut (app)".
- **Suggested fix:** one definition (auctions or items; whether ties count), plus a scope word on each ("here", "all characters").

### ADD-520 · Low · CONFIRMED (code + real data file) — app rows say "cheapest" for a tie
- **Location:** `TabAuctions.lua:189` (`r.cn and "cheapest"`, where `cn` is a price). The live logic treats an equal price as "matched", because the newest listing sells first on Forever (`AHPanel.lua:33-40`).
- **Evidence:** real `GoldIntelData.lua`: Brilliant Smallfish `u=136, cn=136, ua=0` and no `uc`. It is shown as "cheapest" (also in the screenshot).
- **Suggested fix:** show "matched" when `cn == u` (and `ua == 0`), consistent with the live status.

### ADD-517 · Low · CONFIRMED (code) — menu not clamped to the screen
- **Location:** `Style.lua:582-631`: the menu opens at the cursor and never calls `SetClampedToScreen`.
- **Impact:** a right-click near the bottom or right of the screen opens a menu partly off-screen. That includes the tracker "Remove → why?" list (7 entries) and the profession list.
- **Suggested fix:** `menu:SetClampedToScreen(true)`.

### ADD-518 · Low · CONFIRMED (code) — `/gi reset` doesn't apply to the open window
- **Location:** `Options.lua:182-200`: clears `s.ui.compact/scale/locked` and re-anchors, but never calls `ns.shell.layout()`.
- **Impact:** the window keeps its old scale/compact state until something else re-lays it out, and the Settings slider shows the stale value.
- **Suggested fix:** call `ns.shell.layout()` (and reset `Sh.autoCompact` / `dockScale`).

### ADD-519 · Low · POTENTIAL — route waypoint handling
- **Location:**
  - `RouteMap.lua:182-188`: `R.stop` always calls `C_Map.ClearUserWaypoint()`, even when the user has since placed their own pin or `R.usingGame` is false;
  - `RouteMap.lua:11`: `R.active` and `R.step` are not saved, so after Save now (/reload) the client's user waypoint (it persists on Mainline) is left without the route or tracker.
- **In-client check:** start a route, /reload, then Stop with your own map pin set.
- **Suggested fix:** clear only a waypoint the addon set (compare the coordinates), and restore or clear on login.

### ADD-525 · Low · POTENTIAL — Crafting plan summary cut at two lines
- **Location:** `TabCraft.lua:279-283` (fixed height 24 px, word-wrap on). `planSummary` (`TabCraft.lua:156-166`) can reach 3+ lines with the "Train:" and "Can't get past" parts, and the table starts at -54.
- **In-client check:** a plan with recipes to train.

### ADD-521 · Info · CONFIRMED (code) — first click on a column sorts descending
- **Location:** `Tabs.lua:200-205` (`s.desc = true` for a new key), so the first click on Item, House or Material sorts Z→A.

### ADD-522 · Info · CONFIRMED (screenshot + code) — Cancel button on every row
- **Location:** `TabAuctions.lua:303-307`: the button is enabled only for the single top cancel row, but drawn (dimmed) on every row, including other characters' and other houses' rows and sold rows. The screenshot shows a column of dim "Cancel" buttons while the bar offers "Cancel Unstable Trigger", a row that isn't in view.
- **Suggestion:** hide it on rows that can never be cancelled.

### ADD-523 · Info · UNVERIFIED — "Sold 0" while sales sit in the mailbox
- **Location:** `Shell.lua:459-462`; `Extras.lua:101-118`.
- **Behaviour:** the count comes only from the `ERR_AUCTION_SOLD_S` chat message, account-wide per local day. The screenshot shows "Sold 0" beside "sold, in the mailbox 12g 35s 48c".
- **Unknown:** whether Forever sends that system message.
- **In-client check:** sell an auction while online, then check the badge and a toast.

### ADD-524 · Info · POTENTIAL — window background readability
- **Evidence:** in the screenshot the objective tracker ("All Objectives", quest lines) and other UI read clearly through the sidebar and the page. The header and the action bar are opaque (`C.header` alpha 1).
- **Cause:** the default `C.bg[4]` is 0.97 (`Style.lua:19`), and the Settings slider goes down to 0.5 (`Shell.lua:953`). The user's alpha setting is not readable (WTF access denied).
- **Suggestion:** a minimum of about 0.85, or an opaque page background behind tables.

---

## Screenshot review (`evidence/screenshot-myauctions.png`)
| Visible element | Verdict |
|---|---|
| Header "Gold Intel · Jarragar · Neutral AH", "-" and the close button | OK ("-" is the compact button) |
| Badges: gold, Session, Sold 0, Listed 22, Undercut 1, Prices 2 h ago | Session resets on reload (ADD-505); Undercut count conflicts (ADD-515); Sold 0 (ADD-523); Listed 22 vs 38 active is a different scope, explained by the tooltip |
| Sidebar "My auctions & track…" | ADD-513 |
| Header line "Data as of 16:31 · 5 min old · top 72 of 81 · live + app" | OK |
| View tabs Auctions/Sales/History/Trackers/Watchlist | OK |
| Summary line ending "…expected profit -33g 3s …" | ADD-514 |
| Column headers "Item"/"Qty" drawn over each other, with "^" | KNOWN-IN-FLIGHT (place()) |
| Qty over names; "Profit" cut "-13g 40s …" | KNOWN-IN-FLIGHT |
| Each 1c / 0c on app rows | KNOWN-IN-FLIGHT (unit ÷ qty twice) |
| Each auction twice ("4 h"/cheapest and "new"/not checked) | KNOWN-IN-FLIGHT (merge; root-cause note above) |
| Status "cheapest" on tied rows | ADD-520 |
| Source column "4 h" / "new" | by design (documented `TabAuctions.lua:6-7`) |
| Dim "Cancel" on every row, gold "Check" | ADD-522; the Check state is correct (at the house, AH open) |
| Status line "Undercut: your rules repost at 38s 98c." | OK (matches the data: Unstable Trigger cn 3898) |
| Action bar "Cancel Unstable Trigger", "Save now" | Button OK; the bound key does something else (ADD-509) |
| Quest tracker visible through the window | ADD-524 |

## Per-frame / per-tab interaction checklist
Legend: **OK** works (code-read and/or mock); **DEF** defect (ID); **UV** unable to verify in the mock (client-only geometry, rendering or timing).

**Window shell (Shell.lua / Style.lua)**

| Control | Verdict |
|---|---|
| Open (`/gi`, minimap, AH) | DEF ADD-501 (first open error); otherwise OK |
| Header drag / lock / saved position | OK (ui.window save; the docked-drag restore hook `Shell.lua:630-641`); UV (geometry) |
| Compact "-" / "+" | OK; DEF ADD-510 (badge path) |
| Close "x", Esc closes (non-combat), Esc ignored in combat | OK (`Core.lua:216-235`) |
| Badges: update, gold, session, sold, listed, undercut, cart, data, with click-to-jump | gold/cart/data OK; session ADD-505; under ADD-515; sold ADD-523; click ADD-510 |
| Sidebar: 10 core + 4 added buttons, hover tooltip, selected state, desaturated AH icons | OK; DEF ADD-513 |
| "<<" sidebar toggle | OK |
| Action bar main / alt (one press each, `ns.pressed`) | OK as buttons; DEF ADD-509 (key binding diverges) |
| Status line / progress bar | OK; DEF ADD-516 (refusal text missing on tabs) |
| Docking left/right/scaled/compact, undock restore | OK in the mock; DEF ADD-502; UV geometry (C-09) |
| First-run guide (Next/Skip/Done, ring) | OK |
| URL box (copy link) | OK (40-char limit; app URLs are ≤ 37 chars, `datafile.py:370`) |
| Right-click menu | OK; DEF ADD-517 |

**List pages (Buy/Cart/Sell/My auctions/Snipe)**

| Control | Verdict |
|---|---|
| Sub-tabs (Deals / Neutral↔Faction / Vendor) | OK; scroll resets on list change by design |
| Search box (plain find, per list, clear "x", Esc/Enter) | OK; invalid input is safe (plain=true) |
| Filter chips (group any / across all) | OK |
| Sort chip cycle; profit/price comparators nil-safe (-1) | OK; DEF ADD-504 (name) |
| Rows: click = one search per press | DEF ADD-511 (refused search); otherwise OK |
| Rows: right-click menu (Search / Add to cart / Hide / Show in app) | DEF ADD-511 (Search); others OK |
| Row hover tooltip | DEF ADD-507 |
| Mouse wheel, offset clamp, thumb | OK (`Style.lua:317, 366-369`) |
| Row reuse (no per-refresh frames) | OK |
| Empty / "Nothing matches" text, "showing N of M" | OK |
| Settings > Show hidden items | OK |

**Home / Scan / Farm / Route / Settings (UI.lua, RouteMap.lua)**

| Control | Verdict |
|---|---|
| Home Save banner and "Save now" | OK (prompt) |
| Home stats | OK; Undercut is ADD-515 |
| Home deals click | DEF ADD-512 |
| Scan reminder toggle, stored-scans list | OK |
| Farm stats / loot list (sorted by value) | OK |
| Route: Show on map, Skip stop, stop rows (click starts/goes) | OK; ADD-519 POTENTIAL |
| Route tracker (arrow, Skip, Map, Stop, x) | OK; UV rotation and position |
| World-map pins, line, layer | UV (client map canvas) |
| Settings: All options, Save now, Run diagnostics, Delete stored scans (two-press arm) | OK |
| Settings: size/background sliders, 5 checkboxes, Show the guide, Show hidden items | OK |

**Added tabs (Tabs.lua framework)**

| Control | Verdict |
|---|---|
| State banners (no file / missing / version / error / stale) | OK (`Tabs.lua:34-52, 537-543`) |
| Header text / colour | OK |
| Table filter | OK |
| Column sort (stable, nil last, mixed types) | OK; ADD-521 |
| Scrolling | DEF ADD-503 / ADD-508 where rows are rebuilt; otherwise OK |
| Row tooltip | DEF ADD-507 |
| Action buttons: "ah" kind = one press; others not a press | OK |
| Deals & flips: 4 view tabs, house chip cycle, Cart (this/other house), Search (buy house only), App, row click → URL | OK; action bar Buy OK |
| Crafting & planner: 3 views, My recipes / profession menu / Mats xN / Plan menu | OK |
| Crafting & planner: Mats (accumulates), Open (recipe or app), Cart (replaces) | OK; the add semantics differ by button (by design, documented) |
| Crafting & planner: action bar "Search: X" / "All to cart" | DEF ADD-516 |
| Crafting & planner: summary | ADD-525 |
| My auctions & trackers: 5 view tabs (remembered), summary | ADD-514 |
| My auctions & trackers: Cancel (top row only) | ADD-522 |
| My auctions & trackers: Check, Remove (reason menu), Unwatch, Search, row menu (Watch / Show in app), queue to the app | OK |
| My auctions & trackers: action bar Read my auctions / Cancel X / Check next | OK as buttons; key: ADD-509 |
| Item intel: filter (unknown item → "not in export" panel), row click → detail, Search, shift-click hook, `/gi item` [name/link/id/hover] | OK |
| Item intel: detail scroll | ADD-508 |

**Elsewhere**

| Control | Verdict |
|---|---|
| Item tooltips (TooltipDataProcessor post-call; Shift = stack) | OK in the mock (test_tooltip); UV rendering |
| Unit/Object drop tooltips | OK (feature-detected) |
| AH post helper "Use price" | OK in the mock; UV placement (C-09) |
| Mail bar: Collect all / Collect cart / Send (2 presses) | OK; DEF ADD-506 |
| Sold toast | OK; ADD-523 |
| Bag marks (Settings toggle) | OK in the mock; UV (`ContainerFrame_Update` probably absent on Mainline, so it relies on OnShow + BAG_UPDATE_DELAYED) |
| Minimap button (click, right-click menu, drag around) | OK |
| Options panel: 19 checkboxes synced OnShow, size line | OK; UV canvas height (19 × 26 + 56 ≈ 550 px) |
| Slash commands: `/gi` [diag, start, stop, save, recipe, options, config, panel, quick, reset, errors, snipe…, perf, selljunk, size, tooltip, junk, minimap, reminder, route…, item…] | OK (wrapper chain Core → Options → RouteMap → TabIntel, then the Press wrap at PLAYER_LOGIN); reset is ADD-518 |
| Key bindings (6) with BINDING_HEADER/NAME strings (`Selling.lua:845-850`, `Sniper.lua:402`) | Names OK; behaviour ADD-509 |
| Combat lockdown | OK. No secure frames except the save prompt's button (`Style.lua:180-187`, shown only out of combat, hidden on PLAYER_REGEN_DISABLED). Keyboard propagation is guarded (`Core.lua:217-234`) |
| Frame leaks | none found: rows, lines, chips, menu rows, pins, lines, toast, helper, mail bar and URL box are each created once and reused |
| OnUpdate | the window's 1 s accumulator (badges each second; full refresh on Home/Scan/Farm, else every 10 s); map watcher 5/s only while the map is open; route ticker 4/s only while a route runs; minimap drag only while dragging. All cheap |

## WoW API compatibility (UI files)
Basis: Forever is a Mainline-family client (`audit2/addon.md:26`; wiki per the prior audit). Nothing below was verified in the client. "FD" means feature-detected or pcall-guarded in code.

| API / object | Lines | On 1.60.1 (Mainline family)? | Verdict |
|---|---|---|---|
| CreateFrame Frame/Button/EditBox/Slider; SetColorTexture, SetTexCoord, SetDesaturated, SetVertexColor | Style.lua throughout, Shell.lua 597-756 | yes (core widget API) | OK |
| Frame:CreateLine / Line:SetThickness / SetStartPoint / SetEndPoint | RouteMap.lua:272-284 | yes (since 7.x) | OK (FD: `overlay.CreateLine`) |
| Texture:SetRotation | RouteMap.lua:428-430 | yes | OK (FD) |
| Slider SetObeyStepOnDrag / SetThumbTexture / SetOrientation | Style.lua:546-558 | yes | OK (FD on ObeyStep) |
| EditBox SetFocus / HighlightText / SetMaxLetters | Style.lua:429-457, Shell.lua:240 | yes | OK |
| EnableKeyboard / SetPropagateKeyboardInput | Core.lua:216-235 (used by every ui.window) | yes; restricted in combat on Mainline | OK (guarded) |
| SecureActionButtonTemplate type=macro, macrotext=/reload, RegisterForClicks("AnyUp","AnyDown") | Style.lua:180-187 | yes; the click-once behaviour depends on ActionButtonUseKeyDown (Mainline 10.x+) | OK / UV (in-client: one reload per click) |
| GameTooltip SetOwner/AddLine/AddDoubleLine/SetItemByID/GetItem | Style.lua 158-161, 299-307; Tabs.lua 267-283; TabIntel.lua 197-201 | yes | OK (SetItemByID pcall) |
| TooltipDataProcessor.AddTooltipPostCall, Enum.TooltipDataType.Item/Unit/Object | Tooltip.lua:164-170, 214-227 | yes (Mainline since 10.0.2); OnTooltipSetItem was removed there, so the fallback at 171-181 is dead on this client | OK (FD) |
| hooksecurefunc HandleModifiedItemClick | TabIntel.lua:276-283 | yes (FrameXML global) | OK (FD) |
| hooksecurefunc ContainerFrame_Update | Extras.lua:448 | probably absent on Mainline (10.x container rewrite) | OK (FD; the hook simply doesn't happen) |
| ContainerFrameN:EnumerateValidItems, ContainerFrameCombinedBags | Extras.lua:420-447 | yes on Mainline | OK (FD) |
| C_Item.GetItemIconByID / GetItemIcon | Style.lua:235-243 | yes / deprecated | OK (FD) |
| C_Item.GetItemInfo / GetItemInfo | TabIntel.lua:61-65 | yes | OK (FD) |
| GetBindingKey | Shell.lua:363 | yes | OK |
| Settings.RegisterCanvasLayoutCategory / RegisterAddOnCategory / OpenToCategory(ID) | Options.lua:84-96 | yes (InterfaceOptions_AddCategory fallback is removed on 11.x; not reached) | OK |
| UICheckButtonTemplate | Options.lua:59 | yes | OK |
| Minimap, GetCursorPosition, GetEffectiveScale, math.atan2 | Options.lua:104-145 | yes (WoW Lua 5.1 has atan2) | OK |
| C_Map.GetPlayerMapPosition / GetBestMapForUnit / GetWorldPosFromMapPos / GetMapPosFromWorldPos / GetMapInfo / SetUserWaypoint / ClearUserWaypoint; UiMapPoint.CreateFromCoordinates; C_SuperTrack.SetSuperTrackedUserWaypoint; C_Navigation.GetDistance | RouteMap.lua:32-114 | yes (Mainline); restricted positions in instances return nil | OK (FD, pcall) |
| GetPlayerFacing, PlaySound(SOUNDKIT.MAP_PING), OpenWorldMap(mapID), WorldMapFrame.ScrollContainer.Child / GetMapID / OnMapChanged | RouteMap.lua:141-334 | yes | OK (FD) |
| C_TradeSkillUI.OpenRecipe, ProfessionsFrame / TradeSkillFrame | TabCraft.lua:60-68 | yes (Mainline Professions UI) | OK (FD) |
| C_AuctionHouse.MakeItemKey / SendSearchQuery / Get*SearchResult* / IsThrottledMessageSystemReady; Enum.AuctionHouseTimeLeftBand.Short; Enum.AuctionHouseSortOrder.Price | AHPanel.lua:115-187 | yes (commodity AH per RULES) | OK; hardware-event semantics are C-02/C-03 (addoncore) |
| AuctionHouseFrame.SearchBar.SearchBox, CommoditiesSellFrame/ItemSellFrame:SetItem/GetItem, PriceInput:SetAmount | AHPanel.lua:189-195, 434-485 | yes (Mainline AH frame) | OK (FD, pcall); taint C-08 |
| Events: AUCTION_HOUSE_SHOW/CLOSED, OWNED_AUCTIONS_UPDATED, AUCTION_HOUSE_AUCTION_CREATED, AUCTION_CANCELED, AUCTION_HOUSE_PURCHASE_COMPLETED, COMMODITY_/ITEM_SEARCH_RESULTS_UPDATED, AUCTION_HOUSE_BROWSE_RESULTS_UPDATED, COMMODITY_PURCHASE_SUCCEEDED/FAILED, AUCTION_HOUSE_THROTTLED_SYSTEM_READY, BAG_UPDATE(_DELAYED), MAIL_*, MERCHANT_*, PLAYER_MONEY, CHAT_MSG_SYSTEM, UI_ERROR_MESSAGE | Shell.lua:869-881; AHPanel; Extras | all Mainline events | OK; Shell registers each one in pcall (unknown names are skipped) |
| Mail: GetInboxNumItems / GetInboxHeaderInfo / GetInboxItem / TakeInboxMoney / TakeInboxItem / ClickSendMailItemButton / GetSendMailItem / SendMail / ClearSendMail / MailFrameTab_OnClick; C_Container.*; CursorHasItem / ClearCursor; ERR_AUCTION_SOLD_S, ERR_INV_FULL, ERR_BAG_FULL | Extras.lua:144-389 | yes | OK (pcall); send timing C-21 |
| date("%H:%M"), debugprofilestop, GetTime, GetMoney, UnitName | Tabs.lua:102-107, Core | yes | OK |
| Bindings.xml `<Binding name header category="ADDONS">` + BINDING_HEADER/NAME globals | Bindings.xml:3-8, Selling.lua:845-850, Sniper.lua:402 | yes (auto-loaded, not listed in the TOC) | OK (behaviour ADD-509) |
| TOC `## Interface: 16001`, SavedVariables / PerCharacter, IconTexture | GoldIntel.toc | matches the target client | OK. Info: `## Author: (you)` is a placeholder |

## Appendix — per-file inspection register
| File | Status | Findings |
|---|---|---|
| Shell.lua (989) | inspected, all lines | ADD-501, 502, 504, 505, 507, 510, 511, 513, 515; part of 509 |
| Style.lua (636) | inspected | ADD-507, 517; list/scroll/reuse verified OK |
| UI.lua (299) | inspected | ADD-512, 515 |
| Tabs.lua (572) | inspected (the place() overlap is KNOWN-IN-FLIGHT) | ADD-503, 507, 508, 521 |
| TabDeals.lua (276) | inspected | refusal status in ADD-516 |
| TabCraft.lua (447) | inspected | ADD-516, 525 |
| TabAuctions.lua (535) | inspected (doubled rows / unit price KNOWN-IN-FLIGHT; root-cause note added) | ADD-503, 514, 515, 520, 522 |
| TabIntel.lua (297) | inspected | ADD-508; refusal status in ADD-516 |
| AHPanel.lua (718) | inspected (UI side; the data path belongs to addoncore) | ADD-511 (with Shell); a 509 link |
| Options.lua (251) | inspected | ADD-518 |
| Extras.lua (451) | inspected | ADD-506, 523 |
| RouteMap.lua (496) | inspected | ADD-519 |
| Tooltip.lua (227) | inspected (hook and rendering side) | ADD-507 |
| Bindings.xml (9) | inspected | ADD-509 (behaviour) |
| GoldIntel.toc (40) | inspected | none (Author placeholder, Info) |
| Core.lua 80-312, Press.lua, Selling.lua 586-608 / 830-850, Data.lua 50-75 / 535-560, Diagnostics.lua 45-101 | read for context only (addoncore's scope) | cited in 509, 511, 512 |
| Installed Shell.lua / Tabs.lua (`1055cc2`) | diffed against main | same UI behaviour; every Shell/Tabs finding applies |

## In-client checks to add
1. ADD-509: on My auctions & trackers at the AH, after visiting Sell, press the bound Next key. Expected: no post.
2. ADD-523: does `ERR_AUCTION_SOLD_S` fire on Forever when an auction sells while online?
3. ADD-519: start a route, then /reload. Does the user waypoint persist without the tracker?
4. ADD-524: Settings > Background at 97% vs 50%: is the tracker still readable through the window?
5. Save-prompt button: one /reload per click, with "cast on key down" both on and off.

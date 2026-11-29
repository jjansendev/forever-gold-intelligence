# 02 — Addon bug register (WoW: Forever 1.60.1, Interface 16001)

Consolidated by the consolidate agent from **02a_ADDON_CORE.md** (agent addoncore: non-UI Lua, data and AH request paths) and **02b_ADDON_UI.md** (agent addonui: frames, tabs, interactions), plus the addon wiring findings ADD-901..903 from **01_REPOSITORY_INVENTORY.md** §12. Snapshot `src/` @ f739b56 (read-only). IDs are kept as the agents assigned them; the GB id is the master register id (10_MASTER_BUG_REGISTER.md). Both source reports are reproduced in full as Appendix A and Appendix B, so no content (API compatibility tables, event table, per-frame checklist, screenshot review, SavedVariables lifecycle, inspection registers, in-client checks) is lost.

Status on main = checked against `/home/claude/forever-gold-intelligence` @ 1ee9d57 by reading the code (see 10 §5-6). The user's **installed** addon (0.12.0) predates the snapshot for Data.lua, Shell.lua and Tabs.lua (`evidence/inst.sha`); 02a and 02b found that every finding below applies to the installed build as well.

## 1. Baseline (both agents)

- `python3 tools/luarun.py`: 232 passed, 0 failed (Lua 5.4 with the 5.1 emulation layer); `tools/lua_lint.py`: 0 problems (02a, 02b).
- Real `evidence/GoldIntelData.lua` parses through the real Data.lua: 6,439 Alliance + 4,644 Neutral items, recipes, drops, cost bases, both format-2 acks; tooltips render for every item (02a t01).
- Reproduction harnesses: `work/addoncore/run.py` + `harness.lua` (t01..t09), `work/addonui/run.py` + `harness.lua` (r01..r13; fires OnShow like the client).

## 2. Unified addon register

| ID | GB | Title | Sev | Classification | Location | From | Status on main |
|---|---|---|---|---|---|---|---|
| ADD-001 | GB-032 | Bounds.lua ackTime() expects a number but the app writes the format-2 ack table: item catalogue (cap 20,000 / 30-day TTL) and npcLevels never trimmed | Medium | CONFIRMED (repro t02_bounds_ack_table.lua; t_bounds_ack2.lua) | addon/GoldIntel/Bounds.lua:19-26,74-82 (vs Data.lua:572 ns.ackFor) | 02a, 04 | OPEN |
| ADD-002 | GB-013 | Mail occurrence index #k counts within one mailbox pass: an identical sale/return arriving after earlier ones were collected (same 10-min bucket) is never recorded | Medium | CONFIRMED (repro t03_mail_k_collect.lua; t_mail_dupes.lua) | addon/GoldIntel/Mail.lua:50-60,109-123; core/goldintel/companion/importer.py:1070-1077 | 02a, 04 | OPEN |
| ADD-003 | GB-015 | A commodity search row holding any of your units is treated as entirely yours: other sellers at that price ignored (Post next posts above a competitor; Buy sees nothing under target) | Medium | POTENTIAL (logic CONFIRMED in mock; Forever grouping UNVERIFIED, C-24) | addon/GoldIntel/AHPanel.lua:79-95,120-126 | 02a | OPEN |
| ADD-004 | GB-034 | Duration learning takes the newest owned auction of the item after a post without checking it is the new one (real file: code 2 = 4 h) | Medium | POTENTIAL (mechanism CONFIRMED in mock; real data suspicious) | addon/GoldIntel/Deposits.lua:197-219 | 02a | OPEN |
| ADD-005 | GB-035 | A linked/guild/NPC profession window is saved as your recipes; recipes are never removed | Medium | POTENTIAL (code; Forever links UNVERIFIED) | addon/GoldIntel/Collectors.lua:261-310,448-462 | 02a | OPEN |
| ADD-006 | GB-033 | Searches made at the AH are not saved on /reload ('Save now') or logout while the AH is open (flush only on AH close) | Medium | POTENTIAL (CONFIRMED in mock; event order at reload UNVERIFIED) | addon/GoldIntel/AHPanel.lua:151-170,315,369,385-388; Core.lua:182 | 02a | OPEN |
| ADD-007 | GB-054 | An 'Unknown' commodity status makes Post next post a stackable as a single item (deposit quoted for qty 1 too) | Low | POTENTIAL (logic CONFIRMED in mock) | addon/GoldIntel/Selling.lua:225-232,309-312; Deposits.lua:86-93 | 02a | OPEN |
| ADD-008 | GB-083 | A ReplicateItems answer after the 90 s timeout is thrown away and the throttle not recorded | Low | CONFIRMED (repro t07 b) | addon/GoldIntel/Scanner.lua:151-153,255-257 | 02a | OPEN |
| ADD-009 | GB-056 | Sniper records your own listing as 'Lowest (your search)' (tooltip, Flip there, posting fallback for 5 min) | Low | CONFIRMED (repro t07 a) | addon/GoldIntel/Sniper.lua:100-105; Tooltip.lua:53-54,102; AHPanel.lua:396 | 02a | OPEN |
| ADD-010 | GB-072 | MAIL_CLOSED clears a global `prep` (handler at Extras.lua:202 runs before `local pending, prep` at :308): prepared 'Mail it to X' survives closing the mailbox; stray global | Low | CONFIRMED (repro t04/t05; r06/r06b) | addon/GoldIntel/Extras.lua:202,308,356-358 | 02a, 02b | OPEN (unchanged on main) |
| ADD-011 | GB-014 | **duplicate of INT-006** — see that row | — | — | — | — | — |
| ADD-012 | GB-088 | Data.lua uses bare GetItemInfoInstant (probably absent on Forever): wand disenchant exclusion never runs | Low | HIGH CONFIDENCE | addon/GoldIntel/Data.lua:356-358 (vs Gear.lua:165) | 02a | OPEN |
| ADD-013 | GB-089 | Post, cancel, buy and 'Read my auctions' ignore the AH message throttle (misleading 15 s timeout) | Low | POTENTIAL | addon/GoldIntel/Selling.lua:290-291,423,551,620,640,655 | 02a | OPEN |
| ADD-014 | GB-090 | CancelCommoditiesPurchase reaches the AH outside the press gate (benign) | Low | CONFIRMED (code analysis) | addon/GoldIntel/Selling.lua:674,714,859 | 02a | OPEN |
| ADD-015 | GB-082 | Mail's name -> item-id index goes stale: sales/returns saved without an item id | Low | CONFIRMED (code analysis) | addon/GoldIntel/Mail.lua:24-34; Scanner.lua:180-182; Collectors.lua:16-28,52 | 02a | OPEN |
| ADD-016 | GB-091 | While the sniper runs it treats Blizzard's own browse results as its pages | Low | POTENTIAL | addon/GoldIntel/Sniper.lua:224-240 | 02a | OPEN |
| ADD-017 | GB-087 | Several ADDON_LOADED handlers hard-code 'GoldIntel' (renamed folder: no defaults, prune, bounds, sniper settings) | Low | CONFIRMED (code analysis) | addon/GoldIntel/Data.lua:22-23,635-636; Deposits.lua:58,220; Bounds.lua:84-85; Sniper.lua:375-376 | 02a | OPEN |
| ADD-018 | GB-084 | World positions stop being recorded at 6,000 without warning or capped count | Low | CONFIRMED (code analysis) | addon/GoldIntel/World.lua:56-61 | 02a | OPEN |
| ADD-019 | GB-055 | Sniper profit threshold assumes every listed unit is at the cheapest price (false hits) | Low | CONFIRMED (code analysis) | addon/GoldIntel/Sniper.lua:31-35,109-110 | 02a | OPEN |
| ADD-020 | GB-155 | addonUpdateNote can mistake a pcall error message for the launched version ('Restart WoW' for no reason) | Info | CONFIRMED (code analysis) | addon/GoldIntel/Core.lua:294-302 | 02a | OPEN |
| ADD-021 | GB-085 | Bank bag indexes disagree with the bag range (reagent bag counted twice, last bank bag missed) | Low | POTENTIAL (layout UNVERIFIED, C-12) | addon/GoldIntel/Collectors.lua:351,360-371 | 02a | OPEN |
| ADD-022 | GB-086 | Collectors handlers index ns.char() before PLAYER_LOGIN (errors logged, readings missed) | Low | POTENTIAL (code) | addon/GoldIntel/Collectors.lua:142-155,158-206,332-347 | 02a | OPEN |
| ADD-501 | GB-046 | Lua error on the first window open of every session or /reload (Shell.lua:541 indexes nil nav) | Medium | CONFIRMED (repro r01) | addon/GoldIntel/Shell.lua:527-541,754,770-775,841-842 | 02b | OPEN (refresh() still indexes BY[cur] before Sh.go on main) |
| ADD-502 | GB-126 | With 'Open beside the AH' off, closing the AH hides a window the user opened | Low | CONFIRMED (repro r02) | addon/GoldIntel/Shell.lua:835-855 | 02b | OPEN (AUCTION_HOUSE_CLOSED branch unchanged on main) |
| ADD-503 | GB-045 | My auctions & trackers list jumps back to the top after every Check/AH result and every minute; clicks then land on other rows | Medium | CONFIRMED (repro r03) | addon/GoldIntel/TabAuctions.lua:127-131,176,205-215; Tabs.lua:437-441 | 02b | OPEN (Tabs.lua SetRows still resets offset on a new rows table on main) |
| ADD-504 | GB-127 | 'Sort: name' sorts by display text ('10x' < '1x' < '2x'; '~ ' rows last) | Low | CONFIRMED (repro r04) | addon/GoldIntel/Shell.lua:164-168; AHPanel.lua:511,522,596,618 | 02b | OPEN |
| ADD-505 | GB-128 | Session badge restarts at every Save now (/reload) though it says 'since you logged in' | Low | CONFIRMED (repro r05) | addon/GoldIntel/Shell.lua:456-458,857 | 02b | OPEN |
| ADD-506 | GB-072 | **duplicate of ADD-010** — see that row | — | — | — | — | — |
| ADD-507 | GB-129 | Row tooltips show every number twice; 'App signal' shows the raw code ('B') | Low | CONFIRMED (repro r07, simulated tooltip) | addon/GoldIntel/Style.lua:300-305; Shell.lua:193-219; Tabs.lua:269-272; Tooltip.lua:164-170 | 02b | OPEN |
| ADD-508 | GB-130 | Item intel detail panel scrolls back to its first line on every refresh | Low | CONFIRMED (repro r08) | addon/GoldIntel/TabIntel.lua:165-171; Tabs.lua:437-441 | 02b | OPEN |
| ADD-509 | GB-002 | "Next action" key binding runs the hidden AH page's action (post/cancel/buy/snipe) instead of the button on screen | High | CONFIRMED (repro r09) | addon/GoldIntel/Selling.lua:830-837; AHPanel.lua:664; Shell.lua:89-94,362-365,377; Bindings.xml:3 | 02b | OPEN |
| ADD-510 | GB-131 | Clicking a badge while the window is auto-compact switches page but keeps it hidden | Low | CONFIRMED (repro r10) | addon/GoldIntel/Shell.lua:505-507,663 | 02b | OPEN (badge click still clears only S().compact on main) |
| ADD-511 | GB-003 | A refused search (AH busy) overwrites the previous target's buy quantity (nil = every unit under max); refusal message wiped | High | CONFIRMED (repro r11) | addon/GoldIntel/Shell.lua:259,305-307; AHPanel.lua:197-209; Selling.lua:602-605 | 02b | OPEN |
| ADD-512 | GB-005 | Home page deal click sets a buy target with no quantity: Buy buys every listing under the price | Medium | CONFIRMED (repro r12) | addon/GoldIntel/UI.lua:116-118; AHPanel.lua:511; Selling.lua:602-605 | 02b | OPEN |
| ADD-513 | GB-132 | Sidebar labels of added tabs overflow the 122 px sidebar; two 'My auctions' entries | Low | CONFIRMED (screenshot + code) | addon/GoldIntel/Shell.lua:20,702-704; TabAuctions.lua:470; TabCraft.lua:252 | 02b | OPEN (NAV_W 122 and LEFT-only label anchor unchanged on main) |
| ADD-514 | GB-133 | My auctions summary line truncated: live counts and '(est.)' cut off | Low | CONFIRMED (screenshot + code) | addon/GoldIntel/TabAuctions.lua:426-441,477-480 | 02b | PARTLY FIXED SINCE SNAPSHOT (865b9c7): summary is now T.fitLine (drops whole ' · ' parts, full line in a hover tooltip); the dropped part can still be the live counts |
| ADD-515 | GB-134 | Three different undercut counts (badge, summary, Home) | Low | CONFIRMED (screenshot + code) | addon/GoldIntel/Shell.lua:465-468; TabAuctions.lua:429,436; UI.lua:101-103 | 02b | OPEN |
| ADD-516 | GB-071 | Crafting shopping list skips a material when its search is refused; refusal text never shown on tab pages | Low | CONFIRMED (repro r13) | addon/GoldIntel/TabCraft.lua:434-441; TabDeals.lua:272-274; TabIntel.lua:269 | 02b | OPEN |
| ADD-517 | GB-135 | Right-click/dropdown menu not clamped to the screen | Low | CONFIRMED (code) | addon/GoldIntel/Style.lua:582-631 | 02b | OPEN (ui.menu still has no SetClampedToScreen on main) |
| ADD-518 | GB-136 | /gi reset clears scale/compact/lock but doesn't re-layout the open window | Low | CONFIRMED (code) | addon/GoldIntel/Options.lua:182-200 | 02b | PARTLY FIXED SINCE SNAPSHOT (865b9c7): ns.resetUI now calls ns.windows.resetAll(), whose onReset re-lays out the main window; Sh.autoCompact/dockScale are still not reset (not verified in client) |
| ADD-519 | GB-137 | Route: Stop clears whatever user waypoint is set; /reload leaves the game waypoint without the route | Low | POTENTIAL | addon/GoldIntel/RouteMap.lua:11,182-188 | 02b | OPEN |
| ADD-520 | GB-138 | App rows say 'cheapest' for a tie (live logic calls it 'matched') | Low | CONFIRMED (code + real data file) | addon/GoldIntel/TabAuctions.lua:189 | 02b | OPEN (statusText unchanged on main) |
| ADD-521 | GB-156 | First click on a table column sorts descending, including text (Z->A) | Info | CONFIRMED (code) | addon/GoldIntel/Tabs.lua:200-205 | 02b | OPEN (s.desc = true for a new key still on main) |
| ADD-522 | GB-157 | A 'Cancel' button drawn (dimmed) on every My-auctions row though only one row can enable it | Info | CONFIRMED (screenshot + code) | addon/GoldIntel/TabAuctions.lua:303-307 | 02b | FIXED SINCE SNAPSHOT (865b9c7): oneAction slot, Cancel only on the row Cancel next would cancel, Check elsewhere |
| ADD-523 | GB-158 | 'Sold 0' badge next to 'sold, in the mailbox 12g...' (count only from a chat message) | Info | UNVERIFIED | addon/GoldIntel/Shell.lua:459-462; Extras.lua:101-118 | 02b | OPEN |
| ADD-524 | GB-159 | Window background lets the quest tracker read through the content | Info | POTENTIAL | addon/GoldIntel/Style.lua:19; Shell.lua:953 | 02b | PARTLY FIXED SINCE SNAPSHOT (865b9c7): default background alpha is now 1 (Style.lua C.bg); the Settings 'Background' slider still goes down to 50% and a saved u.alpha still applies |
| ADD-525 | GB-139 | Crafting plan summary fixed at 24 px (two lines): long summaries cut | Low | POTENTIAL | addon/GoldIntel/TabCraft.lua:279-283,156-166 | 02b | OPEN (height 24 unchanged on main) |
| ADD-901 | GB-125 | settings.quickScanBlocked is remembered but never consulted | Low | CONFIRMED (code analysis) | addon/GoldIntel/AHPanel.lua:380 | 01 | OPEN |
| ADD-902 | GB-164 | Settings defaults never read (autoRescan, sessionAutoStop) | Info | CONFIRMED | addon/GoldIntel/Data.lua:18; Core.lua:144 | 01 | OPEN |
| ADD-903 | GB-165 | Dead Lua functions and a dead cache branch (A.ahRowsCached never defined: every list refresh recomputes) | Info | CONFIRMED | addon/GoldIntel/Data.lua:271,520; Farming.lua:101; Press.lua:31; AHPanel.lua:711-713; Shell.lua:349 | 01 | OPEN |

Duplicates inside the addon register: **ADD-506 = ADD-010** (same `Extras.lua:202` global `prep`; canonical ADD-010). Cross-report duplicates: **ADD-001 = INT-009**, **ADD-002 = INT-004**, **ADD-011 = INT-006** (canonical INT-006, Medium).

Counts (canonical addon ids, ADD-506 and ADD-011 counted under their canonical rows): 48 — Critical 0, High 2, Medium 9, Low 30, Info 7.

## 3. Addon-side defects reported by other agents

These live (fully or partly) in addon Lua but were reported by integration, edge or engine; listed so the addon owner sees them.

| ID | GB | Title | Sev | Addon location | From |
|---|---|---|---|---|---|
| INT-006 | GB-014 | Expire streak counts expiries by estimated arrival time, not read time: expiries read after a save but arrived before it are counted by neither side; Post next reposts and loses another deposit | Medium | addon/GoldIntel/Selling.lua:102-120 (106,115,118) | 04, 02a |
| INT-003 | GB-006 | cartBought (the game's only per-line bought counter) is wiped whenever the data file is unusable; next session asks to buy the full quantity again | Medium | addon/GoldIntel/AHPanel.lua:229-233,284-287 | 04 |
| INT-002 | GB-025 | Quantity/limit edits to an in-game cart line are ignored once the app has its first copy (game later shows the app's old q) | Medium | addon/GoldIntel/AHPanel.lua:240-246; TabCraft.lua:56-57 | 04 |
| INT-008 | GB-031 | Character identity by name: the app's 'Name Surname' never matches UnitName('player') (Crafting 'my recipes', mail plan recipient, My auctions merge) | Medium | addon/GoldIntel/TabCraft.lua:37-41; Extras.lua:273-277,321; TabAuctions.lua:33,144 | 04, 02b (root-cause note) |
| INT-007 | GB-030 | In-game 'Vendor sells for' is the vendor price per purchase (e.g. 200 arrows) shown as per unit; also MIN over all observations | Medium | addon/GoldIntel/Collectors.lua:437; addon/GoldIntel/Tooltip.lua:131-134; TabIntel.lua:117 | 04 |
| INT-013 | GB-058 | Cost basis sent to the game (cb) rounds per-unit deposit and cost up to whole copper: game holds items the app would post | Low | addon/GoldIntel/Selling.lua:150-155 | 04 |
| INT-015 | GB-078 | The 'auctions' inventory place is re-stamped now while including the other house's possibly days-old snapshot | Low | addon/GoldIntel/AHButton.lua:125-129 | 04 |
| INT-019 | GB-146 | Version skew: installed addon older than main (D.unverified missing; Core.lua relabels a newer SV schema as 2) | Info | addon/GoldIntel/Core.lua:131-136 | 04, 02a (mixed-install note) |
| INT-020 | GB-147 | 'Save now ... You also get the app's newest prices' is not what happens (no build after an import) | Info | addon/GoldIntel/Core.lua:249 | 04 |
| EDGE-009 | GB-026 | In game 'Added ... to your cart' while the app refuses the line (cart full, 100 lines); the game later drops it with no message | Low | addon/GoldIntel/AHPanel.lua:249,278-283; addon/GoldIntel/Data.lua:635-645 | 09 |
| EDGE-012 | GB-073 | Mail 'Collect all' status over-counts gold and items when the server answers slower than 0.35 s (false success figure) | Low | addon/GoldIntel/Extras.lua:123,153-172 | 09 |
| EDGE-015 | GB-148 | Addon validates only v and markets of the data file; one wrong-typed field breaks pages and tooltips | Info | addon/GoldIntel/Data.lua:37-39,74; AHPanel.lua:257,297,511; UI.lua:278; Collectors.lua:318 | 09 |
| EDGE-016 | GB-149 | Ages shown in game mix the game's clock with the computer's | Info | addon/GoldIntel/Data.lua:147-150,625 | 09 |
| ENG-007 | GB-057 | Refunded deposit (from sale mail) treated as a cost and grossed up by the cut (cost floor too high; Scorecard returns understated) | Low | addon/GoldIntel/Selling.lua:150-156 | 05 |

## 4. KNOWN-IN-FLIGHT (reference only) and status now

- Tabs.lua `place()` column overlap/clipping; resizable/scalable windows → **FIXED SINCE SNAPSHOT (865b9c7)** on main (Tabs.lua geometry rewrite, new Windows.lua). Not verified in the client.
- My auctions doubled rows; app owned-auction unit price ÷ quantity twice → **FIXED SINCE SNAPSHOT (b5c2345)** on main (TabAuctions `TA.isMine` by GUID/bare name and `matchLive`; app `market/owned.py`). The name mismatch behind it (INT-008) remains for Crafting and the mail plan.

## 5. Where the required tables are

| Content | Location in this file |
|---|---|
| API compatibility table, non-UI APIs (evidence key D/F/S/A5/M) | Appendix A, "API compatibility table (Interface 16001)" |
| API compatibility table, UI files | Appendix B, "WoW API compatibility (UI files)" |
| Event table | Appendix A, "Event table" |
| Press gate analysis (one AH request per press) | Appendix A, "Press.lua: does every AH request come from exactly one press?" |
| SavedVariables lifecycle, growth, serialisation; TOC and data-file consumption | Appendix A |
| Prior GI issues verified on the snapshot | Appendix A, "Prior issues verified on the snapshot" |
| Screenshot review | Appendix B, "Screenshot review" |
| Per-frame / per-tab interaction checklist | Appendix B |
| Per-file inspection registers | §6 (merged) and both appendices (originals) |
| Proposed in-client checks | §7 (merged) and both appendices |

## 6. Merged per-file inspection register (addon)

| File | Status / tests | Findings |
|---|---|---|
| `addon/GoldIntel/GoldIntel.toc` | inspected (02a: boot under mock; 02b) | —; `## Author: (you)` placeholder (Info, 02b) |
| `addon/GoldIntel/Bindings.xml` | inspected (02a, 02b) | ADD-509 (behaviour) |
| `addon/GoldIntel/Core.lua` | inspected (02a t01,t05); 02b context 80-312 | ADD-020; stale header (02a) |
| `addon/GoldIntel/Press.lua` | inspected, every request site traced (02a; test_press, t07) | ADD-013, ADD-014 |
| `addon/GoldIntel/Diagnostics.lua` | inspected (02a t01) | — |
| `addon/GoldIntel/GoldIntelData.lua` | inspected: stub + real evidence file (02a t01) | ADD-001 (ack shape) |
| `addon/GoldIntel/Data.lua` | inspected (02a t01,t02,t07) | ADD-012, ADD-017, ADD-902, ADD-903 |
| `addon/GoldIntel/Bounds.lua` | inspected (02a t02) | ADD-001, ADD-017, ADD-018 (policy) |
| `addon/GoldIntel/Collectors.lua` | inspected (02a t05) | ADD-005, ADD-021, ADD-022 |
| `addon/GoldIntel/Scanner.lua` | inspected (02a t07 b) | ADD-008 |
| `addon/GoldIntel/AHButton.lua` | inspected (02a) | GI-031 KNOWN (fixed on main, b5c2345) |
| `addon/GoldIntel/Selling.lua` | inspected (02a t06, t07 c); 02b context 586-608, 830-850 | ADD-007, ADD-011(=INT-006), ADD-013, ADD-014; ADD-509 path |
| `addon/GoldIntel/Sniper.lua` | inspected (02a t07 a) | ADD-009, ADD-016, ADD-017, ADD-019 |
| `addon/GoldIntel/Mail.lua` | inspected (02a t03) | ADD-002, ADD-015 |
| `addon/GoldIntel/Deposits.lua` | inspected (02a t09) | ADD-004, ADD-007, ADD-017 |
| `addon/GoldIntel/Farming.lua` | inspected (02a) | ADD-903 (dead fn, 01) |
| `addon/GoldIntel/World.lua` | inspected (02a) | ADD-018 |
| `addon/GoldIntel/Gear.lua` | inspected (02a) | — |
| `addon/GoldIntel/Professions.lua` | inspected, data path (02a); panel frames not separately listed by 02b | (ADD-005 upstream) |
| `addon/GoldIntel/Helpers.lua` | inspected (02a) | — |
| `addon/GoldIntel/Tooltip.lua` | inspected: data path (02a t01) + hook/rendering (02b r07) | ADD-009 (consumer), ADD-507 |
| `addon/GoldIntel/AHPanel.lua` | inspected: request/data paths (02a t06,t08) + UI side (02b r11) | ADD-003, ADD-006, ADD-511, ADD-901, ADD-903 |
| `addon/GoldIntel/Extras.lua` | inspected: mail data paths (02a t04,t05) + frames (02b r06) | ADD-010 (=ADD-506), ADD-523 |
| `addon/GoldIntel/Options.lua` | inspected (02b); slash subcommands (02a) | ADD-518 |
| `addon/GoldIntel/Shell.lua` | inspected, all lines (02b r01,r02,r04,r05,r07,r09,r10,r11) | ADD-501, 502, 504, 505, 507, 509, 510, 511, 513, 515, 903 |
| `addon/GoldIntel/Style.lua` | inspected (02b) | ADD-507, ADD-517 |
| `addon/GoldIntel/UI.lua` | inspected (02b r12) | ADD-512, ADD-515 |
| `addon/GoldIntel/Tabs.lua` | inspected (02b r03, r08) | ADD-503, 507, 508, 521 |
| `addon/GoldIntel/TabDeals.lua` | inspected (02b) | ADD-516 (refusal status) |
| `addon/GoldIntel/TabCraft.lua` | inspected (02b r13) | ADD-516, ADD-525 |
| `addon/GoldIntel/TabAuctions.lua` | inspected (02b) | ADD-503, 514, 515, 520, 522 |
| `addon/GoldIntel/TabIntel.lua` | inspected (02b r08) | ADD-508, ADD-516 |
| `addon/GoldIntel/RouteMap.lua` | inspected (02b) | ADD-519 |
| `addon/GoldIntel/README.md (addon)` | not listed in 02a or 02b register | GAP (documentation only) |

Other agents also read addon files for their scope (04 integration contract readers, 05 engine maths duplicates, 08 timers, 09 edge sweeps); see AUDIT_PROGRESS.md for the combined per-file view.

## 7. In-client checks proposed by the addon agents (merged)

- C-24: commodity search row grouping (`numOwnerItems`) — ADD-003 (02a)
- C-01 with an owned-list read just after a post — ADD-004 (02a)
- Open a profession link from chat, then `/gi recipe <name>` — ADD-005 (02a)
- Does AUCTION_HOUSE_CLOSED fire before PLAYER_LOGOUT on `/reload` at the AH? — ADD-006 (02a)
- Is the global `GetItemInfoInstant` present? — ADD-012 (02a)
- Does AUCTION_HOUSE_THROTTLED_MESSAGE_DROPPED exist? — ADD-013 (02a)
- At the AH on My auctions & trackers, after visiting Sell, press the bound Next key: expected no post — ADD-509 (02b)
- Does ERR_AUCTION_SOLD_S fire on Forever when an auction sells while online? — ADD-523 (02b)
- Start a route, /reload: does the user waypoint persist without the tracker? — ADD-519 (02b)
- Background 97% vs 50%: is the tracker readable through the window? — ADD-524 (02b)
- Save-prompt button: one /reload per click with 'cast on key down' on and off (02b)

---

# Appendix A — 02a_ADDON_CORE.md (verbatim, headings shifted)

### 02a — Addon core (non-UI Lua): defect register

Agent: addoncore · Snapshot: `src/` @ f739b56 (read-only) · Reproductions: `work/addoncore/` · Port reserved: 8872 (no server needed).

Scope: `src/addon/GoldIntel/` Core, Press, Diagnostics, Helpers, Data, Collectors, Scanner, Selling, Sniper, Mail, Deposits, Farming, World, Gear, Professions, Bounds, AHButton, Tooltip (data/lookup path). Also: the TOC load order, how `GoldIntelData.lua` is consumed, and the AH/mail data paths of AHPanel.lua and Extras.lua (the request and data paths only; their frames belong to `addonui`).

#### How the work was done
- I read every in-scope file line by line and followed each AH request from the press to its server event.
- `python3 tools/luarun.py` on the snapshot: **232 passed, 0 failed** (Lua 5.4 with the 5.1 emulation layer). `tools/lua_lint.py`: 31 files, 0 problems.
- **Harness:** `work/addoncore/run.py` + `harness.lua` boot the real addon files in TOC order against the mock client (`tools/addon_test/mock_wow.lua`). With `--evidence`, the user's real `evidence/GoldIntelData.lua` replaces the stub data file.
- **Real data file through the real Data.lua** (`t01_evidence_parse.lua`, output in `t01_evidence_parse.out`):
  - format v=2, vm=1;
  - every row parses with no Lua error, no unknown code letter and no nil verdict: 6,439 Alliance items, 4,644 Neutral items, 147+147 recipes, 377 drop sources and 54 cost bases;
  - tooltips render for every item;
  - `ns.ackFor` reads both format-2 acks.
  - The file's `ack` is the format-2 table shape that ADD-001 mishandles.
- **Installed build** (`evidence/inst.sha`):
  - The installed `Data.lua` is commit 09a462a. Its only difference from the snapshot is that it lacks `D.unverified`/`D.unverifiedNote` (562f917). Every Data.lua finding below therefore applies to the installed build too.
  - Core, Collectors, Selling, AHButton, AHPanel and Gear hash-match the snapshot.
  - Bounds, Mail, Press, Scanner, Sniper, Extras, Deposits, Helpers, World, Farming, Professions and Diagnostics are not in `inst.sha`. Their last commits all predate 09a462a, so the installed copies are very probably identical (HIGH CONFIDENCE, not hashed).
  - Tooltip.lua changed after the installed build (562f917), so the installed copy is the older version.

#### Summary
| Severity | Count |
|---|---|
| Critical | 0 |
| High | 0 |
| Medium | 6 |
| Low | 15 |
| Info | 1 |

| Classification | Count |
|---|---|
| CONFIRMED | 12 |
| HIGH CONFIDENCE | 1 |
| POTENTIAL | 9 |
| UNVERIFIED | 0 |

KNOWN-IN-FLIGHT, referenced only:
- **My auctions doubled rows:** the live/app merge fails. Visible in `evidence/screenshot-myauctions.png`: each item appears twice, as an app row and as a "new" live row.
- **App owned-auction unit price divided by quantity twice:** the screenshot's app rows show 1c for Black Diamond where the live row shows 1s.

---

#### Findings

##### ADD-001 · Medium · CONFIRMED (reproduction) — Bounds ignores the format-2 ack, so the item catalogue and mob levels are never trimmed (GI-039 regression)
- **Location:** `addon/GoldIntel/Bounds.lua:19-26` (`ackTime`), used by `ns.applyBounds` at `:74-82`.
- **What happens:**
  - `ackTime()` does `if type(ack) ~= "number" … return nil`.
  - Since data-file format 2 (commit 015867c), the app writes `ack[accountKey] = { t =, skip = {} }`. The real file has exactly that: `ack={["6b0735b2-0"]={t=1795901931,skip={}},…}`.
  - So `ackTime()` always returns nil. `trimAcked()` then returns 0, and `GoldIntelDB.items` (cap 20,000 plus a 30-day TTL) and `GoldIntelDB.npcLevels` (cap 3,000) are never trimmed.
  - `ns.pruneImported` (`ns.ackFor`, Data.lua:572) reads both shapes correctly. Bounds reimplements the read and gets it wrong.
- **Reproduction:** `python3 work/addoncore/run.py work/addoncore/t02_bounds_ack_table.lua --evidence` (output in `t02_bounds_ack_table.out`):
  ```
  format-2 ack (real file shape):  items left 25000 of 25000 (cap 20000, TTL 30d)  npcLevels left 4000 of 4000 (cap 3000)  B.last.items 0
  format-1 ack (number):           items left 0  npcLevels left 3000  removed 25000 1000
  ```
- **Expected:** acked catalogue entries older than 30 days go, and the counts hold at their caps.
- **Actual:** nothing is ever removed.
- **Impact:** the item catalogue (about 180 B per item, GI-039) and mob levels grow without bound, which slows every login, `/reload` and save. Applies to the installed build.
- **Suggested fix:** use `ns.ackFor(db)` (keep the `ack > savedAt` guard) in `ackTime()`, and add a Lua test with a table-shaped ack.

##### ADD-002 · Medium · CONFIRMED (reproduction) — A mail's occurrence index `#k` is per mailbox pass, so identical sales or returns that arrive after earlier ones were collected are never recorded
- **Location:** `addon/GoldIntel/Mail.lua:109-123` (fingerprint `list|name|qty|amount|floor(t/600)` + `#k`, where k counts within the current pass), `:50-60` (`store`).
- **What happens:**
  - k numbers identical mails within the mail currently in the box.
  - Two identical sales are recorded as `#1` and `#2`. You collect them (Collect all, or by hand), and a third identical sale arrives in the same 10-minute arrival bucket.
  - On the next pass that mail is alone, so it gets `#1`, which is already in `mailSeen`. It is never recorded.
  - The same happens:
    - when the box holds more than 50 mails and hidden ones scroll into view as you collect;
    - to identical expiries and cancellations (amount 0).
- **Reproduction:** `python3 work/addoncore/run.py work/addoncore/t03_mail_k_collect.lua` (output in `t03_mail_k_collect.out`):
  ```
  visit 1: recorded 2
  visit 2: recorded 0 (expected 1)
  sales on record 2 (expected 3 distinct sales)
  ```
- **Expected:** 3 sale records.
- **Actual:** 2.
- **Impact:** sales, revenue, Flip/Craft Tracker profit, expiry streaks and calibration are undercounted. Commodity sellers routinely get many identical partial-sale mails within 10 minutes. This is a residual of the GI-009 fix: the bucket-drift part of GI-009 stays KNOWN and UNVERIFIED. Applies to the installed build.
- **Suggested fix:** give each mail an identity that survives taking other mail, for example the invoice ETA (`etaHour`/`etaMin`) plus amount. Or, if the box holds more identical mail than `mailSeen` has for that base, record the surplus as new.

##### ADD-003 · Medium · POTENTIAL (logic CONFIRMED in the mock) — A commodity search row that holds your units is treated as entirely yours, so other sellers at the same price are ignored
- **Location:** `addon/GoldIntel/AHPanel.lua:120-126` (`mine = numOwnerItems > 0 or containsOwnerItem`), `:79-95` (`summarise`: `otherMin`, `under`).
- **What happens:**
  - On the modern AH, commodity search results are grouped by unit price: `quantity` holds every seller's units at that price, and `numOwnerItems` says how many are yours.
  - A row with any of your units is excluded from `otherMin`, from the buyable `under` count, and from tie detection.
- **Reproduction:** `python3 work/addoncore/run.py work/addoncore/t06_commodity_mixed_row.lua`. The test has 40 units at 90c (20 yours, 20 another seller's) and 50 units at 105c:
  ```
  others' lowest (A.others): 105 (expected 90)
  units buyable at/under 100c (r.under): 0 (expected 20)
  undercut/matched rows: 0 (expected 1 tie at 90c)
  Post next would post at: 105 matches the cheapest listing (a competitor already sits at 90c)
  ```
- **Expected and actual:**
  - Expected: a tie at 90c is reported, 20 units are buyable under target, and Post next matches 90c.
  - Actual: Post next posts above a competitor, Buy says nothing is under target, and Cancel next never sees the tie. The code itself notes that ties matter on Forever, where the newest listing at a price sells first.
- **Evidence:** code and mock. Whether Forever groups commodity rows by price like Mainline is UNVERIFIED.
- **In-client check (proposed C-24):** list 1 unit at a price another seller already uses, search it, and dump `GetCommoditySearchResultInfo` (quantity, numOwnerItems).
- **Suggested fix:** treat `quantity - numOwnerItems` as other sellers' units at that price, both for `otherMin`/`under` and for tie detection.

##### ADD-004 · Medium · POTENTIAL (mechanism CONFIRMED in the mock; real data suspicious) — Duration learning measures the wrong auction
- **Location:** `addon/GoldIntel/Deposits.lua:197-218` (`ns.learnDurationFromOwned`), `:219` (OWNED_AUCTIONS_UPDATED).
- **What happens:**
  - After any post (a hook on `C_AuctionHouse.PostItem`/`PostCommodity`), the first OWNED_AUCTIONS_UPDATED within 120 s takes "the newest auction (highest auctionID) of that item". It records `ceil(timeLeftSeconds/3600)` as the hours for the posted code.
  - Nothing checks that this auction is the one just posted: it is not created after the post, and it is not missing from the previous owned list.
  - If the owned list refreshes before the new auction is listed, or the post was rejected, an older auction of the same item is measured.
- **Reproduction:** `python3 work/addoncore/run.py work/addoncore/t09_duration_owned.lua`. An older auction has 3.5 h left, then a code-2 post: `durations[2] recorded: 4 h`.
- **Evidence:** the real data file says `durations={h={[1]=2,[2]=4,[3]=24},src="client"}`. Code 2 = 4 h matches neither the documented 2/8/24 nor 12/24/48 (`core/goldintel/market/durations.py:33-35`), which is what this mis-measurement would produce.
- **Impact:** the app's expiry model and the duration labels in deposits/posting take the client value. "owned" wins over "label", so one bad reading sticks.
- **In-client check:** C-01. Post with code 2 and read the AH's own time left.
- **Suggested fix:** only accept an auctionID that was absent from the owned list before the post (snapshot the ids in the hook), or the id from AUCTION_HOUSE_AUCTION_CREATED. Never let one reading overwrite a contradicting label without a second sample.

##### ADD-005 · Medium · POTENTIAL — A linked or other player's profession window is saved as your recipes, and old recipes are never removed
- **Location:** `addon/GoldIntel/Collectors.lua:261-310` (`collectRecipes` on TRADE_SKILL_SHOW / TRADE_SKILL_LIST_UPDATE).
- **What happens:**
  - Every `info.learned` recipe of whatever window is open is written to `c.recipes[id]`. There is no `C_TradeSkillUI.IsTradeSkillLinked()` / `IsTradeSkillGuild()` / `IsNPCCrafting()` check (none appears anywhere in the addon).
  - Opening a recipe link, or a guildmate's or crafting-order profession, therefore records their recipes as yours.
  - `c.recipes` is only ever added to, so recipes from a profession you dropped also stay.
- **Impact:**
  - The app plans and ranks crafts this character cannot make (Crafting & planner, the profit panel, craft tracking keyed on `c.recipes`).
  - `onCast` (Collectors.lua:448-462) also counts a cast as a craft only when it is in `c.recipes`.
- **Evidence:** code read. Whether Forever offers profession links or guild views is UNVERIFIED.
- **In-client check:** open a profession link from chat, then `/gi recipe <name>`.
- **Suggested fix:** skip the collection when the window is linked, guild or NPC crafting. Rebuild each profession's recipe set when its own window is read, instead of only adding.

##### ADD-006 · Medium · POTENTIAL (CONFIRMED in the mock) — Searches made at the AH are not saved on `/reload` ("Save now") or logout while the AH is open
- **Location:** `addon/GoldIntel/AHPanel.lua:151-170` (`flushSearches`), called only at `:315` (quick scan done), `:369` (quick-scan stop) and `:385-388` (AUCTION_HOUSE_CLOSED). `Core.lua:182` (PLAYER_LOGOUT) flushes nothing.
- **What happens:**
  - Search results (yours, Blizzard's, quick-scan items in flight) live in `searchRows` until the AH closes.
  - The "Save now" button is shown while docked at the AH (see the screenshot), and the save prompt offered after a full scan reloads the UI.
- **Reproduction:** `python3 work/addoncore/run.py work/addoncore/t08_search_flush_logout.lua` → `search scans in the save written at logout: 0`.
- **Expected:** the visit's searches are in the save.
- **Actual:** they are lost, unless the client fires AUCTION_HOUSE_CLOSED before PLAYER_LOGOUT on `/reload` or logout (UNVERIFIED; on Mainline a reload tears the UI down without it).
- **Impact:** partial scans are silently lost. This breaks the "no unsaved data loss" rule (GI-008 family).
- **Suggested fix:** call `A.flushSearches()` (and store a partial of a running full scan) from a PLAYER_LOGOUT handler.

##### ADD-007 · Low · POTENTIAL (logic CONFIRMED in the mock) — An "Unknown" commodity status makes Post next post a stackable as a single item
- **Location:** `addon/GoldIntel/Selling.lua:225-232` (`isCommodity`), `:309-312`.
- **What happens:** `GetItemCommodityStatus` returns `Enum.ItemCommodityStatus.Unknown` (0) while item data is not loaded. `st == Commodity` is then `false`, not nil, so the catalogue fallback (stack > 1) is skipped. The post goes out as `PostItem(loc, dur, 1, nil, price)`.
- **Reproduction:** `t07_misc.lua` (c): `call: PostItem 0,1 2 1 30` for a commodity stack of 20.
- **Impact:** the post fails, or one unit is listed instead of the stack. The same pattern is in `Deposits.lua:86-93`, where the deposit is quoted for quantity 1.
- **Suggested fix:** return nil for Unknown and fall through to the catalogue.

##### ADD-008 · Low · CONFIRMED (reproduction) — A ReplicateItems answer that arrives after the 90 s timeout is thrown away and the throttle is not recorded
- **Location:** `addon/GoldIntel/Scanner.lua:151-153` (timeout → `finish("failed")`), `:255-257` (the handler returns unless `state == "requesting"`; `lastReplicateT` is set only there).
- **Reproduction:** `t07_misc.lua` (b):
  ```
  after 95 s: failed … late answer -> state failed | entries 0 | cooldown recorded: 0
  ```
  An empty "failed" scan record is also stored.
- **Impact:**
  - On a big house, a slow answer loses the whole scan.
  - The 15-minute server throttle is consumed but not shown, so the next presses silently time out again.
  - The throttle on Forever is UNVERIFIED (C-04).
- **Suggested fix:** when REPLICATE_ITEM_LIST_UPDATE arrives with no scan running, record `lastReplicateT`. Accept a late answer for a scan that timed out within a few minutes.

##### ADD-009 · Low · CONFIRMED (reproduction) — The sniper records your own listing as "Lowest (your search)"
- **Location:** `addon/GoldIntel/Sniper.lua:100-105`: `D.seen(id, price)` runs before the `containsOwnerItem` check. Compare AHPanel.lua:25-30 and :91, which exclude your own listings.
- **Reproduction:** `t07_misc.lua` (a): `live min after browse of my own listing: 77 minLive true`.
- **Impact:** for 5 minutes this price feeds:
  - the item tooltip's "Lowest (your search)" line (Tooltip.lua:53-54);
  - the "Flip there" buy price (Tooltip.lua:102);
  - the posting helper's fallback (AHPanel.lua:396).
- **Suggested fix:** skip `D.seen` when `r.containsOwnerItem` is true and the price equals your own minimum.

##### ADD-010 · Low · CONFIRMED (reproduction) — MAIL_CLOSED clears a global `prep`, so a half-done "Send crafting materials" survives closing the mailbox
- **Location:** `addon/GoldIntel/Extras.lua:202` (`ns.on("MAIL_CLOSED", function() prep = nil end)`). It runs before the file-local `local pending, prep` at `:308`, so it assigns the global `prep`, not the local.
- **Reproduction:** `t04_extras_prep_global.lua` and `t05_globals.lua`:
  - `prep` is the only stray global the addon writes;
  - after attach, close and reopen, the button still reads "Mail it to …" and the next press says "Nothing is attached any more";
  - on a client without `GetSendMailItem`, the stale plan sends an empty mail (`SendMail Gearhead `) and credits 20 units as sent.
- **Impact:** a confusing extra press, and a polluted global. On a client without read-back it would charge postage for an empty mail and wrongly mark materials as delivered.
- **Suggested fix:** move the MAIL_CLOSED handler below the local declaration (or declare `prep` and `pending` at the top), and clear `pending` there too.

##### ADD-011 · Low · CONFIRMED (code analysis) — The local expiry streak filters on arrival time, not record time, so some expiries are counted by neither the app nor the addon
- **Location:** `addon/GoldIntel/Selling.lua:102-120` (`(r.t or 0) > since`, where `since` is the ack's save stamp).
- **What happens:** the app's count (`xs`) covers the records it imported, which are those with `rt <= ack`. The addon adds only mail that *arrived* after the ack. An expiry that arrived before the save but was read after it (`t <= ack < rt`) is counted by neither side until the next import.
- **Impact:** "stop after N expiries" can repost one extra time. This is a GI-069 residual.
- **Suggested fix:** filter on `rt > since` (the record time the ack is defined on).

##### ADD-012 · Low · HIGH CONFIDENCE — Data.lua uses the bare `GetItemInfoInstant`, so the wand exclusion from disenchanting never runs on Forever
- **Location:** `addon/GoldIntel/Data.lua:356-358`. Gear.lua:165 does it right: `(C_Item and C_Item.GetItemInfoInstant) or GetItemInfoInstant`.
- **Evidence:**
  - Forever has removed the deprecated item globals: `GetItemInfo` was confirmed absent in the client (RELEASE_CHECKLIST A1, Diagnostics.lua:26-31).
  - `GetItemInfoInstant` belongs to the same deprecation batch. The guard is skipped silently.
- **Impact:** wands get a disenchant value and verdict ("wands can't be disenchanted on Forever"). This is currently masked because the real file's `de.bands` is empty. Applies to the installed build.
- **Suggested fix:** use `C_Item.GetItemInfoInstant` first.

##### ADD-013 · Low · POTENTIAL — Post, cancel, buy and "Read my auctions" ignore the AH message throttle
- **Location:** `Selling.lua:290-291, 423, 551, 620, 640, 655`. Only searches and sniper pages check `ns.ahReady()` (AHPanel.lua:183, Sniper.lua:174/189).
- **What happens:** when the throttle is not ready, the request may be dropped (Mainline raises AUCTION_HOUSE_THROTTLED_MESSAGE_DROPPED, which is not registered). The user then waits 15 s for "No answer from the AH…".
- **Impact:** a misleading timeout; the press is wasted.
- **Suggested fix:** check `ns.ahReady()` before every request and handle AUCTION_HOUSE_THROTTLED_MESSAGE_DROPPED (feature-detect it).

##### ADD-014 · Low · CONFIRMED (code analysis) — `CancelCommoditiesPurchase` reaches the AH outside the press gate
- **Location:** `Selling.lua:674` (COMMODITY_PRICE_UPDATED handler), `:714` (15 s timer), `:859` (AUCTION_HOUSE_CLOSED). All three call it through `ns.safe`, not `ns.ahRequest`.
- **What happens:** Press.lua's header says "Nothing reaches the AH from a timer or an event handler". These are the only C_AuctionHouse messages sent outside a press. (`GetItemKeyInfo` reads may also trigger a client item-key query; those are data reads.)
- **Impact:** the user's one-press rule is broken in letter. It is benign in effect: it releases a quote.
- **Suggested fix:** document the exception, or let the quote lapse and cancel it on the next press.

##### ADD-015 · Low · CONFIRMED (code analysis) — Mail's name → item-id index goes stale, so sales and returns are saved without an item id
- **Location:** `addon/GoldIntel/Mail.lua:24-34`. The index is rebuilt only on `NAMES`, which the background name loader emits (Collectors.lua:52).
- **What happens:** names written by `Scanner.readRow` (Scanner.lua:180-182) or by `ns.catalogItem` (Collectors.lua:16-28) do not invalidate the index. A mailbox opened earlier in the session keeps the old index, so later mails for newly named items get `id = nil`.
- **Impact:** name-only sale records in the app. The real file's `ext.auctions.sales` has `id="s:n:<name>"` rows like that.
- **Suggested fix:** reset `nameIndex` inside `catalogItem` and `readRow` when a name is written, or look up `GoldIntelDB.items` on a miss.

##### ADD-016 · Low · POTENTIAL — While the sniper runs, it treats Blizzard's own browse results as its pages
- **Location:** `addon/GoldIntel/Sniper.lua:224-240` (handlers for AUCTION_HOUSE_BROWSE_RESULTS_UPDATED/ADDED run whenever `SN.running` and `state ~= "idle"`).
- **What happens:** a search typed into Blizzard's AH window while the sniper is in state "more" or "done" is read as a sniper round. `roundDone` and the counters advance, and the next "Next page" press pages Blizzard's query.
- **Impact:** wrong round statistics and hits from a filtered list. Not money-losing: Buy re-checks the price.
- **Suggested fix:** accept results only in "waiting"/"paging" after the sniper's own query.

##### ADD-017 · Low · CONFIRMED (code analysis) — Several ADDON_LOADED handlers hard-code "GoldIntel"
- **Location:** `Data.lua:22-23, 635-636`, `Deposits.lua:58, 220`, `Bounds.lua:84-85`, `Sniper.lua:375-376`. Core.lua:127-128 uses `ADDON` (the folder name).
- **What happens:** if the addon folder is renamed (for example a `GoldIntel-main` zip folder), Core initialises but:
  - settings defaults are not applied (`tooltip` stays nil, so no tooltips);
  - imported data is not pruned;
  - bounds, deposits pruning and the app's sniper settings never run.
- **Suggested fix:** compare with the `ADDON` vararg everywhere.

##### ADD-018 · Low · CONFIRMED (code analysis) — Positions stop being recorded at 6,000 without warning
- **Location:** `addon/GoldIntel/World.lua:56-61`.
- **What happens:** once 6,000 positions are stored, new farming positions are dropped. Unlike drops and sessions, nothing is counted in `account.capped` and no warning is printed. That is against the "never silent" policy in Bounds.lua:3-11. Pruning only happens after the app's ack.
- **Suggested fix:** count the drops with `capped("positions", 1)` and show them in `svSizeText`.

##### ADD-019 · Low · CONFIRMED (code analysis) — The sniper's profit threshold assumes every listed unit is at the cheapest price
- **Location:** `addon/GoldIntel/Sniper.lua:31-35, 109-110` (`lot = min(totalQuantity, 100)`; `profit * lot >= minProfit`).
- **What happens:** `totalQuantity` counts units at every price. One cheap unit among thousands at market passes the per-hit minimum and is ranked by `profit * min(qty, 20)`.
- **Impact:** false hits and wasted presses. Buy then finds only the one cheap unit.
- **Suggested fix:** use 1 for the lot until a search confirms how many units are under the max.

##### ADD-020 · Info · CONFIRMED (code analysis) — `addonUpdateNote` can mistake an error message for the launched version
- **Location:** `addon/GoldIntel/Core.lua:294-302` (`select(2, pcall(meta, …))`).
- **What happens:** if `GetAddOnMetadata` raises, the error string becomes `launched`. With `restart=true` (the real file has `addon={v="0.12.0",restart=true}`) the user is told to "Restart WoW" for no reason.
- **Suggested fix:** check pcall's first return before using the second.

##### ADD-021 · Low · POTENTIAL (STILL-OPEN part of GI-070) — Bank bag indexes disagree with the bag range
- **Location:** `Collectors.lua:351` (`ns.lastBag` = `NUM_TOTAL_EQUIPPED_BAG_SLOTS` or `NUM_BAG_SLOTS`) vs `:360-371` (classic bank bags start at `NUM_BAG_SLOTS + 1`).
- **What happens:** on a client with a reagent bag (5) and a classic bank, bag 5 is counted in both bags and bank, and the last bank bag is missed. The re-read on change from GI-070 is fixed; the index part is not. The layout is UNVERIFIED (C-12).
- **Suggested fix:** start bank bags at `ns.lastBag() + 1`, or use `Enum.BagIndex.BankBag_1..7`.

##### ADD-022 · Low · POTENTIAL — Collectors handlers index `ns.char()` before PLAYER_LOGIN
- **Location:** `Collectors.lua:142-155` (PLAYER_MONEY), `:158-206` (`collectProfessions` on SKILL_LINES_CHANGED), `:332-347`.
- **What happens:** `ns.char()` is nil until Core's PLAYER_LOGIN creates the record. If SKILL_LINES_CHANGED or PLAYER_MONEY fire during loading, `c.professions = …` raises. The error is pcall'd, so the only result is entries in `GoldIntelDB.errors` (`/gi errors`) and a missed reading.
- **Suggested fix:** return early when `ns.char()` is nil.

---

#### Press.lua: does every AH request come from exactly one press?
- **The gate** (`ns.pressed` / `ns.ahRequest`) is sound:
  - the token is set at depth 1 and consumed on the first `ahRequest`;
  - nested presses share it;
  - it is reset even when a handler errors.
- **Every server request goes through `ns.ahRequest`:**
  - ReplicateItems (Scanner.lua:145);
  - SendSearchQuery (AHPanel.lua:186);
  - SendBrowseQuery and RequestMoreBrowseResults (Sniper.lua:177, 190);
  - QueryOwnedAuctions (Selling.lua:423);
  - Post/ConfirmPost Item/Commodity (Selling.lua:290-291);
  - CancelAuction (Selling.lua:551);
  - Start/ConfirmCommoditiesPurchase (Selling.lua:640, 620);
  - PlaceBid (Selling.lua:655).
- **Every entry point is a press:**
  - key bindings (`Bindings.xml` → `GoldIntel_*` = `ns.pressed`);
  - `/gi`, wrapped at PLAYER_LOGIN after all files added their subcommands (Press.lua:97-101);
  - the AH scan button, menu items and list rows (Style.lua:290, 616), and the Shell action bar (Shell.lua:742-746).
- **No timer or event handler calls a request function:** the quick-scan, sniper and buy timers only report.
- **The only exception** is ADD-014 (CancelCommoditiesPurchase).
- **Non-AH:** Sell junk sells up to 10 items per press (documented), and Collect all takes mail on a 0.35 s timer (GI-102, KNOWN). Core.lua:2-4 still says "every vendor sale or mail … one per press", which is stale wording.
- **Throttle:** only searches and sniper pages check it (ADD-013).
- **Blocked actions:** both ADDON_ACTION_FORBIDDEN and ADDON_ACTION_BLOCKED are handled (GI-034 fixed). Whether they fire synchronously inside the call (needed for `blockedCall`) is UNVERIFIED (C-02).

#### Prior issues verified on the snapshot
| GI | Status now (code / mock) |
|---|---|
| GI-001 | **Fixed:** prune uses `rt` (record time) and the skip list (Data.lua:583-614) |
| GI-008 | **Fixed:** byte cap, searches dropped first, counted and printed (Scanner.lua:50-79) |
| GI-016 | **Fixed:** the press gate (see above) |
| GI-034 | **Fixed:** both events handled |
| GI-035 | **Fixed:** results come from server events |
| GI-036 | **Fixed:** read-back before crediting |
| GI-039 | **Partly:** deposits are fixed; items and npcLevels are **regressed** (ADD-001) |
| GI-062 | **Fixed:** schema 2, with a newer-schema note |
| GI-067 | **Fixed for new keys** (`keyEntropy`). Existing `…-0` keys remain: the real file has two |
| GI-072 | **Fixed:** one press per batch |
| GI-074 | **Fixed:** coalesced, and RegisterUnitEvent |
| GI-075 | **Fixed:** a callback list |
| GI-076 | **Fixed:** cost read before cancel |
| GI-104 | **Fixed:** `ns.on` pcall |
| GI-009 | Fingerprint drift is still KNOWN/UNVERIFIED; a new residual is ADD-002 |
| GI-031 | The AHButton line with unknown commodity status writes `total = raw`; KNOWN, see also the in-flight fix |
| GI-070 | Index part STILL-OPEN (ADD-021) |
| GI-102, GI-103 | KNOWN |

#### Evidence observations for other agents (not addon defects)
- **Demand values** (engine): the data file's per-item `dpd` (units/day) reaches 358,704 (item 8069, Alliance), and 56 Alliance and 10 Neutral items exceed 10,000/day. The tooltip prints them verbatim ("Est. sales ~358704/day").
- **Disenchanting** (integration): `de={ench=true, bands={}}`. The user has Enchanting, but no bands are exported, so in-game disenchant values and verdicts never appear.
- **Two account keys:** `ack` has two keys (`6b072ea0-0`, `6b0735b2-0`) created about 30 minutes apart (by the hex time). The server log shows only one WoW account folder being imported, so GoldIntelDB was probably recreated once (reset, or a SavedVariables load failure). Cause UNVERIFIED. Records under the old key are no longer acked or pruned for this DB.
- **C-06 is effectively answered:**
  - the addon's live My auctions rows show Black Diamond at 1s while the app's own rows show 1c (`ext.auctions.mine` has `q=79,u=100`);
  - so `buyoutAmount` is per unit for commodities, as `ns.ownedAuctionPrice` assumes when the key info is known.
- **A2 is consistent:** with ReplicateItems `buyoutPrice` being the whole-auction total, unit prices in the file are plausible (Runecloth 5s11c, Thorium Bar 17s29c, arrows 1c).

#### API compatibility table (Interface 16001)
**Evidence key:**
- **D:** in-client `/gi diag` on 2026-11-24 (RELEASE_CHECKLIST A1). All REQUIRED paths in Diagnostics.lua were present; only `GetItemInfo`, `GetSkillLineInfo` and `GetMerchantItemInfo` were absent.
- **F:** the real GoldIntelData.lua, whose content proves the API returned data (scans: receipt 37,796 rows; mail history; own auctions; vendors `v="addon"`; durations `src="client"`).
- **S:** the screenshot.
- **A5:** checklist item A5.
- **M:** modern-engine API, assumed and not proven.

| API / global | Files:lines | On 1.60.1? Evidence | Args/returns as used | Verdict |
|---|---|---|---|---|
| CreateFrame, RegisterEvent, SetScript, HookScript, RegisterUnitEvent | Core:12,54; Collectors:398,466; Gear:99 | yes (addon loads, D) | RegisterEvent pcall'd (GI-104); RegisterUnitEvent feature-detected | OK |
| GetServerTime | Core:19 | yes (D serverTime) | seconds | OK |
| issecretvalue | Core:25 | unknown; nil is handled | (v) → bool | OK either way |
| UnitGUID / UnitName / UnitClass / UnitRace / UnitLevel / UnitFactionGroup | Core:39,118,167-174; Data:53; Scanner:136,281; World:145-150,216-231 | yes (F: char info imported; S: faction house shown) | standard returns; "npc" unit for the auctioneer | OK |
| GetCurrentRegion, GetRealmName, GetBuildInfo | Core:158,171,175 | M | 1 = us | OK |
| debugprofilestop, GetTime, time, date, strsplit, wipe, strtrim | various | yes | standard | OK |
| C_Timer.After | many | yes (D timers) | (sec, fn) | OK |
| C_Timer.NewTimer / NewTicker | Scanner:151,264; Collectors:68,307; Selling:269,712; Sniper:155; Gear:319 | HIGH CONFIDENCE (not in diag; scans and name loading worked, F) | handle:Cancel() | OK; add to diag |
| C_UI.Reload / ReloadUI | Core:210 | M; fallback | on a click (save prompt) | OK |
| InCombatLockdown, EnableKeyboard, SetPropagateKeyboardInput | Core:217-233 | M (guarded for combat) | | OK |
| C_AddOns.GetAddOnMetadata / GetAddOnMetadata | Core:294 | M; fallback | (addon, field) | OK (ADD-020) |
| C_AuctionHouse.IsThrottledMessageSystemReady | Press:61 | M; feature-detected | → bool | OK (ADD-013) |
| C_AuctionHouse.ReplicateItems / GetNumReplicateItems / GetReplicateItemInfo / GetReplicateItemLink | Scanner:145,170,190,258 | yes (D, F) | 0-based index; 18 returns (count, quality, level, minBid, buyout total, owner, itemID, hasAllInfo) | OK; buyout = total (F) |
| C_AuctionHouse.SendBrowseQuery / GetBrowseResults / RequestMoreBrowseResults / HasFullBrowseResults | Sniper:131,177,190,208 | yes (D sniper) | query {searchString, sorts, filters, itemClassFilters}; rows {itemKey, minPrice, totalQuantity, containsOwnerItem} | OK (ADD-009, 016, 019) |
| C_AuctionHouse.MakeItemKey / SendSearchQuery | AHPanel:181-186 | M (search results imported as "search" scans, F) | (key, sorts, separateOwnerItems=true) | OK |
| C_AuctionHouse.GetNumCommoditySearchResults / GetCommoditySearchResultInfo | AHPanel:118-122 | M | 1-based; {unitPrice, quantity, numOwnerItems, containsOwnerItem, timeLeftSeconds} | grouping UNVERIFIED (ADD-003) |
| C_AuctionHouse.GetNumItemSearchResults / GetItemSearchResultInfo | AHPanel:136-140; Selling:569-573 | M | 1-based; {auctionID, buyoutAmount (total), quantity, timeLeft band, containsOwnerItem} | OK |
| C_AuctionHouse.GetNumOwnedAuctions / GetOwnedAuctionInfo | Selling:388-392; AHButton:97-102; Deposits:201-206 | yes (F: ext.auctions.mine; S) | {auctionID, itemKey, quantity, buyoutAmount (per unit for commodities, F/S), status, timeLeftSeconds} | OK |
| C_AuctionHouse.QueryOwnedAuctions | Selling:423 | M | (sorts {}) | OK |
| C_AuctionHouse.GetItemKeyInfo | Data:661; AHButton:134 | M; feature-detected | → {isCommodity} | OK |
| C_AuctionHouse.GetItemCommodityStatus | Selling:226; Deposits:88-89 | M | (ItemLocation) → Enum 0/1/2 | ADD-007 (Unknown) |
| C_AuctionHouse.PostItem / PostCommodity / ConfirmPostItem / ConfirmPostCommodity | Selling:287-291; hooks Collectors:124, Deposits:141-147 | M (C-03, C-05 open) | PostItem(loc, dur, qty, bid, buyout); PostCommodity(loc, dur, qty, unit) → needsConfirmation | UNVERIFIED in-client |
| C_AuctionHouse.CancelAuction / GetCancelCost | Selling:535-551 | M (C-07) | (auctionID) | UNVERIFIED |
| C_AuctionHouse.Start/Confirm/CancelCommoditiesPurchase, PlaceBid | Selling:620,640,655,674,714,859 | M (C-03) | (itemID, qty); PlaceBid(auctionID, amount) | UNVERIFIED; ADD-014 |
| C_AuctionHouse.CalculateItemDeposit / CalculateCommodityDeposit | Deposits:61-72 | listed OPTIONAL in diag; N6 open | (loc, dur, qty) / (itemID, dur, qty) | OK, feature-detected |
| ItemLocation:CreateFromBagAndSlot, C_Item.GetItemID | Selling:307; Deposits:112,126 | M | | OK |
| C_Item.GetItemInfo (GetItemInfo absent, D) | Collectors:7; Gear:244 | yes (D itemInfo) | 13 returns; sellPrice 11, classID 12, subclassID 13 | OK |
| GetItemInfoInstant (global) | Data:356 | **probably absent** (same deprecation batch as GetItemInfo) | | **ADD-012** |
| C_Item.GetItemInfoInstant, C_Item.GetItemStats, C_TooltipInfo.GetHyperlink, ARMOR_TEMPLATE | Gear:18,165,210,216 | M; feature-detected, with fallbacks | | OK |
| C_Container.GetContainerNumSlots / GetContainerItemInfo | Collectors:335-338; Selling:208-211; Helpers:53-55 | yes (D bags) | info {itemID, stackCount, quality, isLocked, isBound, hasNoValue, hyperlink} | OK |
| C_Container.UseContainerItem | Helpers:88 | M (may be restricted; handled via ACTION_BLOCKED) | (bag, slot) at a merchant | UNVERIFIED |
| NUM_TOTAL_EQUIPPED_BAG_SLOTS, NUM_BAG_SLOTS, NUM_BANKBAGSLOTS, BANK_CONTAINER, Enum.BagIndex.CharacterBankTab_1 | Collectors:351-371; Diagnostics:74 | C-12 / A6 open | | ADD-021 |
| GetMoney | Collectors:131; Deposits:133,154; World:171 | yes (D money) | | OK |
| GetProfessions / GetProfessionInfo | Collectors:162-166 | yes (D) | 5 indexes; name, _, rank, max, …, skillLine (7th) | OK |
| C_TradeSkillUI.GetAllProfessionTradeSkillLines / GetProfessionInfoBySkillLineID / GetProfessionInfoByRecipeID / GetTradeSkillLineForRecipe / GetChildProfessionInfo / GetBaseProfessionInfo | Collectors:177-236, 268 | yes (D professionLines); the others feature-detected | | OK |
| C_TradeSkillUI.GetAllRecipeIDs / GetRecipeInfo / GetRecipeSchematic / OpenRecipe | Collectors:263-281; Professions:18-34,78 | yes (D recipes); A3 field names open | schematic {outputItemID, quantityMin/Max, reagentSlotSchematics[].reagents[1].itemID, quantityRequired} | OK; ADD-005 |
| IsTradeSkillLinked / IsTradeSkillGuild | not used | | | ADD-005 |
| GetNumSkillLines / GetSkillLineInfo | Collectors:190-198 | **absent** (D); optional | | OK |
| GetMerchantNumItems / GetMerchantItemID / C_MerchantFrame.GetItemInfo | Collectors:410-442 | yes (D, A5) | {price, stackCount, numAvailable, hasExtendedCost} | OK |
| GetMerchantItemInfo | Collectors:419 | **absent** (D); optional | | OK |
| GetNumTrainerServices / GetTrainerServiceInfo / …SkillReq / …Cost / …LevelReq / Get/SetTrainerServiceTypeFilter | Collectors:477-513 | M (trainers imported? not shown in F) | SkillReq → name, rank | UNVERIFIED |
| GetInboxNumItems / GetInboxHeaderInfo / GetInboxInvoiceInfo / GetInboxItem | Mail:64-104 | yes (F: mail=6 in the receipt; sale/expired/purchase rows with quantities) | header: sender 3, subject 4, money 5, daysLeft 7, hasItem 8; invoice: type, name, player, bid, buyout, deposit, cut, …, count (11) | OK |
| AUCTION_EXPIRED_MAIL_SUBJECT / AUCTION_REMOVED_MAIL_SUBJECT, AUCTION_DURATION_ONE/TWO/THREE, ERR_AUCTION_SOLD_S | Mail:21-22; Deposits:166; Extras:103 | M; English fallbacks | | OK |
| TakeInboxMoney / TakeInboxItem / SendMail / GetSendMailItem / ClickSendMailItemButton / C_Container.SplitContainerItem / PickupContainerItem | Extras:158-349 | M (C-21 open) | | UNVERIFIED |
| C_Map.GetBestMapForUnit / GetPlayerMapPosition / GetMapInfo | World:13-33 | M (positions; route tab) | pos:GetXY | OK |
| GetNumLootItems / GetLootSourceInfo / GetLootSlotLink / GetLootSlotType / GetLootSlotInfo, Enum.LootSlotType | World:99-174 | M (drops are imported; C-11 open) | sources: guid, qty pairs | OK |
| UnitExists / UnitIsPlayer / UnitCanAttack | Scanner:279; World:216-220 | M | | OK |
| GetInventoryItemLink, GetNumTalentTabs / GetTalentTabInfo / GetNumTalents / GetTalentInfo | Gear:32-91 | M (Classic return shapes handled) | TalentInfo rank = 5th; TabInfo both shapes | OK |
| TooltipDataProcessor.AddTooltipPostCall / Enum.TooltipDataType; OnTooltipSetItem fallback | Tooltip:164-181,214-227 | M (either path) | data.id, data.hyperlink, data.guid | OK |
| EventRegistry ProfessionsRecipeList.SelectionChanged | Professions:123-131 | M; pcall'd | | OK |
| hooksecurefunc(RepairAllItems / C_AuctionHouse.PostItem / PostCommodity) | Collectors:119-127; Deposits:141-147 | M | post-hooks (no taint) | OK |
| PlaySound / SOUNDKIT, FlashClientIcon, UIErrorsFrame:AddMessage, DEFAULT_CHAT_FRAME | Sniper:86-87; Helpers:38; Core:47 | M | | OK |
| GetZoneText / GetSubZoneText (English town names) | Scanner:276; Helpers:28 | yes (S: "Neutral AH" detected) | | A8 (localisation) KNOWN |

#### Event table
Handlers run through `ns.on` (one frame, each handler pcall'd), unless "own frame" is noted.

| Event | Handlers (file:line) | Exists / payload as used | Notes |
|---|---|---|---|
| ADDON_LOADED | Core:127; Data:22,635; Deposits:58,220; Bounds:84; Sniper:375 | (name) | Core runs first (TOC order). Others hard-code "GoldIntel" (ADD-017) |
| PLAYER_LOGIN | Core:162,306; Press:97; Diagnostics:101; Data:641; Collectors:136,205,313,381; Scanner:302; Farming:110; Extras:442 | — | Order: Core creates the character, then diag sets features, then collectors. Also fires after `/reload` |
| PLAYER_LOGOUT | Core:182 (savedAt); Collectors:382 (bags) | — | No flush of AH searches (ADD-006) |
| PLAYER_ENTERING_WORLD | Helpers:42; World:248; Gear:100 (own frame) | (isLogin, isReload) unused | Every loading screen; cheap, coalesced |
| ZONE_CHANGED / _NEW_AREA / _INDOORS | Helpers:42; World:247 | — | Neutral reminder after 2 s (English names) |
| ADDON_ACTION_FORBIDDEN / _BLOCKED | Press:92-93 | (addon, func) | Both handled; timing UNVERIFIED (C-02) |
| AUCTION_HOUSE_SHOW / _CLOSED | Scanner:294-299; Collectors:106-107; Selling:852-861; Sniper:362-363; Deposits:232; AHButton:140; AHPanel:385; Farming:16-27 | — | State resets per visit |
| REPLICATE_ITEM_LIST_UPDATE | Scanner:255 | — | Only while "requesting" (ADD-008) |
| AUCTION_HOUSE_BROWSE_RESULTS_UPDATED / _ADDED / _FAILURE | Sniper:239-247 | ADDED (results table) | Also fires for Blizzard browses (ADD-016) |
| COMMODITY_SEARCH_RESULTS_UPDATED | AHPanel:115 | (itemID) | Grouping (ADD-003) |
| ITEM_SEARCH_RESULTS_UPDATED | AHPanel:131; Selling:567 | (itemKey, auctionID) | Read twice (500 rows each); fine |
| OWNED_AUCTIONS_UPDATED | Selling:416; AHButton:132; Deposits:219 | — | Duration learning (ADD-004) |
| ITEM_KEY_ITEM_INFO_RECEIVED | Selling:418; AHButton:135 | (itemID) | Re-read only when unsure |
| AUCTION_HOUSE_AUCTION_CREATED / POST_WARNING / POST_ERROR / AUCTION_CANCELED / AUCTION_HOUSE_PURCHASE_COMPLETED / AUCTION_HOUSE_SHOW_ERROR | Selling:772-813 | (auctionID) / (error) | Blizzard-frame posts also resolve the oldest pending post (minor) |
| COMMODITY_PRICE_UPDATED / _UNAVAILABLE / COMMODITY_PURCHASE_SUCCEEDED / _FAILED | Selling:668-705; Sniper:358-359 | (unitPrice, totalPrice) | OK |
| AUCTION_HOUSE_THROTTLED_MESSAGE_DROPPED | **not registered** | | ADD-013 |
| MAIL_SHOW / MAIL_CLOSED / MAIL_INBOX_UPDATE | Mail:137; Selling:139; Collectors:108-109; Extras:200-203 | — | Scanned 0.5 s after the first update; Extras:202 global (ADD-010) |
| MAIL_SEND_SUCCESS / MAIL_FAILED / UI_ERROR_MESSAGE / CHAT_MSG_SYSTEM | Extras | (errType, msg) / (msg) | — |
| MERCHANT_SHOW / _CLOSED | Collectors:110-111,425; Helpers:100; Farming:16-27 | — | Vendor read 0.3 s later |
| BAG_UPDATE_DELAYED | Helpers:108; Selling:857; Farming:72; Extras:389,450; Collectors:397-400 (own frames, pcall'd) | — | 5 handlers; all cheap or coalesced |
| BANKFRAME_OPENED / _CLOSED, PLAYERBANKSLOTS_CHANGED, PLAYERBANKBAGSLOTS_CHANGED | Collectors:395-400 | — | Last two pcall-registered (may not exist on modern) |
| PLAYER_MONEY | Collectors:142; Deposits:150 | — | Before login: ADD-022 |
| SKILL_LINES_CHANGED | Collectors:206 | — | ADD-022 |
| TRADE_SKILL_SHOW / _LIST_UPDATE / _CLOSE | Collectors:309-310; Professions:106-110 | — | Coalesced (GI-074 fixed); linked windows (ADD-005) |
| UNIT_SPELLCAST_SUCCEEDED | Collectors:464-471 (own frame, RegisterUnitEvent "player") | (unit, castGUID, spellID) | OK |
| TRAINER_SHOW / _CLOSED | Collectors:112-113,514 | — | Filters restored |
| LOOT_OPENED / LOOT_CLOSED | World:99,178; Farming:31-32; Collectors:114-115 | — | OK |
| PLAYER_TARGET_CHANGED / UPDATE_MOUSEOVER_UNIT | World:240-241 | — | Frequent; cheap |
| PLAYER_EQUIPMENT_CHANGED / CHARACTER_POINTS_CHANGED / PLAYER_LEVEL_UP / PLAYER_TALENT_UPDATE | Gear:99-109 (own frame, pcall) | — | Coalesced 0.5 s |
| GET_ITEM_INFO_RECEIVED | Collectors:80; Selling:419 | (itemID, success) | OK |
| TRADE_SHOW / _CLOSED, QUEST_TURNED_IN | Collectors:116-118 | — | Money context |
| PLAYER_REGEN_DISABLED / _ENABLED | Core:287, Core:219 (temporary frame) | — | OK |

#### SavedVariables: lifecycle, growth and serialisation
- **Init and migration:**
  - ADDON_LOADED creates every table and forces `schema = 2`, with a note when a newer schema is found.
  - `pressRule` turns autoScan off once; `keepScans` is removed.
  - `migrateMailSeen` converts fingerprints from schema 1 to `#1`.
  - Character records are created at PLAYER_LOGIN. Fields added later (sales, owned, crafts, gear) are created lazily.
  - Nothing breaks on a DB from 0.10/0.11 (code read).
- **Logout:** `savedAt` and a bag snapshot are written. AH searches are not flushed (ADD-006).
- **Growth:**

  | Data | Limit |
  |---|---|
  | scans | 32 MB byte cap, plus ack |
  | moneyLog | 5,000 per character |
  | sales / purchases / returns | 2,000 each, plus ack |
  | mailSeen | 31 days |
  | crafts | 400 |
  | deposits | 3,000 |
  | itemStats | 20,000 |
  | drops | 5,000 sources |
  | sessions | 500, plus ack |
  | errors | 50 |
  | positions | 6,000, silent (ADD-018) |
  | items, npcLevels | **unbounded on a format-2 file** (ADD-001) |
  | vendors, trainers, maps | unbounded, but small |

- **Serialisation:** no functions, frames or timer handles are stored (Scanner clears `seen`/`mult` before storing; Selling and Sniper state is not saved). No NaN or inf paths were found.
- **Real data file:** 22.5k distinct constants, far below Lua 5.1's 262,143-per-function limit.

#### TOC and GoldIntelData.lua consumption
- **Load order:** Core → Press → Diagnostics → GoldIntelData.lua → Data → Bounds → Style → Collectors → … → Tooltip → Mail → … Each file's top-level references (`ns.data`, `ns.ah`, `ns.ui`) are defined by earlier files; boot under the mock produces no errors.
- **Bindings.xml** is auto-loaded, as it should be (not listed in the TOC).
- **Fields read from the file:** v, vm, t, markets[kind].{t, cur, uv, items, tr, recipes, vars, deals…}, fees, durations, post, cb, xs, de, drops, vendor, ack, receipt, addon, app, snipe, mailPlan, cart, cartDone, route, ext.
- **Parsed and checked against the real file:** items (11 columns, house defaults from `tr`), recipes, drops (n/o/c), cb, xs, fees, durations, post, ack, receipt, addon. All parse.
- **Absent from the real file:** `vars`, `snipe` and `uv` (older app build). The addon tolerates their absence.
- **Mixed installs:** the snapshot's Tooltip.lua needs `D.unverified`, which the installed Data.lua (09a462a) does not have. An install that updates Tooltip.lua without Data.lua would log an error on every item tooltip. `add()` is pcall'd, so it would not break the game. There is no per-file version guard (Info).

#### Appendix: per-file inspection register
| File | Status | Tests / reproductions | Findings |
|---|---|---|---|
| GoldIntel.toc | inspected | boot under mock | — (load order OK) |
| Bindings.xml | inspected | — | — |
| Core.lua | inspected | t01, t05 | ADD-020; stale header (Press section) |
| Press.lua | inspected (every request site traced) | existing test_press; t07 | ADD-013, ADD-014 (gate itself sound) |
| Diagnostics.lua | inspected | t01 | — |
| GoldIntelData.lua (stub + real evidence file) | inspected | t01 (every row parsed) | ADD-001 (ack shape); observations |
| Data.lua | inspected (snapshot; installed differs only by D.unverified) | t01, t02, t07 | ADD-012; the prune path is correct |
| Bounds.lua | inspected | t02 | ADD-001, ADD-018 (policy) |
| Collectors.lua | inspected | t05 | ADD-005, ADD-021, ADD-022 |
| Scanner.lua | inspected | t07(b) | ADD-008 |
| AHButton.lua | inspected | — | GI-031 KNOWN |
| Selling.lua | inspected | t06, t07(c) | ADD-007, ADD-011, ADD-013, ADD-014 |
| Sniper.lua | inspected | t07(a) | ADD-009, ADD-016, ADD-019 |
| Mail.lua | inspected | t03 | ADD-002, ADD-015 |
| Deposits.lua | inspected | t09 | ADD-004, ADD-007 (same pattern) |
| Farming.lua | inspected | — | — |
| World.lua | inspected | — | ADD-018 |
| Gear.lua | inspected | — | — |
| Professions.lua | inspected (data path; panel frames belong to addonui) | — | (ADD-005 upstream) |
| Helpers.lua | inspected | — | — (GI-072 fixed) |
| Tooltip.lua | inspected (data/lookup path) | t01 (tooltips for all 11k items) | ADD-009 (consumer); mixed-install note |
| AHPanel.lua | partially: search, results, flush, quick-scan request paths; UI excluded (addonui) | t06, t08 | ADD-003, ADD-006 |
| Extras.lua | partially: mail collect/send, sold toast and data paths; bag-colour frames excluded (addonui) | t04, t05 | ADD-010 |
| Options.lua | partially: slash subcommands only (frames belong to addonui) | — | — |
| UI.lua, Style.lua, Shell.lua, Tabs.lua, TabDeals.lua, TabCraft.lua, TabAuctions.lua, TabIntel.lua, RouteMap.lua | excluded: frames/tabs/rendering belong to addonui. Only press wiring was checked (Style:290,616; Shell:742-746; Tabs:331) | — | — |

**Reproduction scripts** (all in `/home/claude/bughunt/work/addoncore/`; run with `python3 run.py <script> [--evidence]`):
- `t01_evidence_parse.lua`
- `t02_bounds_ack_table.lua`
- `t03_mail_k_collect.lua`
- `t04_extras_prep_global.lua`
- `t05_globals.lua`
- `t06_commodity_mixed_row.lua`
- `t07_misc.lua`
- `t08_search_flush_logout.lua`
- `t09_duration_owned.lua`

Each has a matching `.out` file. `api_lines.txt` maps each API to its call sites.

**Proposed in-client checks:**
- C-24: commodity search row grouping (`numOwnerItems`), for ADD-003.
- C-01 with an owned-list read just after a post, for ADD-004.
- Open a profession link from chat, for ADD-005.
- Whether AUCTION_HOUSE_CLOSED fires before PLAYER_LOGOUT on `/reload` at the AH, for ADD-006.
- `GetItemInfoInstant` global present, for ADD-012.
- AUCTION_HOUSE_THROTTLED_MESSAGE_DROPPED exists, for ADD-013.


---

# Appendix B — 02b_ADDON_UI.md (verbatim, headings shifted)

### 02b — Addon UI bug register (agent `addonui`)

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

#### Summary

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

##### KNOWN-IN-FLIGHT (reference only)
- **Tabs.lua `place()` column overlap/clipping and resizable/scalable windows.** Seen in the screenshot as:
  - the "Item" and "Qty" headers drawn over each other (with the sort arrow);
  - quantities printed over item names;
  - "Profit" values cut ("-13g 40s …");
  - item names cut ("Aquadynamic Fish A…").
- **My auctions doubled rows and the app's owned-auction unit price divided by quantity twice.**
  - Screenshot: each auction appears twice, an app row ("cheapest", source "4 h", Each 1c/0c) and a live row ("not checked", source "new").
  - Observation for whoever owns the fix (not a new finding): the merge needs `r.ch == me` (`TabAuctions.lua:33,144`), and `me` is `c.info.name` from `UnitName("player")` (`Core.lua:160-166`). The surname is stored separately as `nameSuffix`. The real data file writes `ch="Jarragar Lodeglimmer"` (evidence `GoldIntelData.lua`, `ext.auctions.mine.rows`), while the header shows "Jarragar". The comparison can never succeed for a character with a surname.

---

#### Findings

##### ADD-509 · High · CONFIRMED (repro) — "Next action" key binding runs the hidden AH page's action, not the one on screen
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

##### ADD-511 · High · CONFIRMED (repro) — a refused search rewrites the previous target's quantity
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

##### ADD-512 · Medium · CONFIRMED (repro) — Home deal click buys every listing under the price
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

##### ADD-501 · Medium · CONFIRMED (repro) — Lua error on the first window open of every session or /reload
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

##### ADD-503 · Medium · CONFIRMED (repro) — My auctions list scrolls back to the top on every AH result and every minute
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

##### ADD-502 · Low · CONFIRMED (repro) — with the AH-panel option off, closing the AH hides the user's window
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

##### ADD-506 · Low · CONFIRMED (repro) — mail "Send" state leaks across mailbox visits (global `prep`)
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

##### ADD-516 · Low · CONFIRMED (repro) — Crafting shopping list skips a material when its search is refused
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

##### ADD-504 · Low · CONFIRMED (repro) — "Sort: name" sorts by display text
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

##### ADD-505 · Low · CONFIRMED (repro) — Session badge restarts at every Save now
- **Location:** `Shell.lua:857` (`Sh.loginMoney` is set on every `PLAYER_LOGIN`, which fires after /reload); `Shell.lua:456-458` (tooltip: "since you logged in").
- **Reproduction:** `work/addonui/r05_session_reload.lua`: `before Save now: Session +19g 65s 23c` → `after Save now (/reload): Session +0c`.
- **Impact:** the badge is wrong after any Save now, and the addon pushes the user to Save now often.
- **Suggested fix:** persist the login money per character in `GoldIntelCharDB`, reset on real login only (`PLAYER_ENTERING_WORLD` `isInitialLogin`), or relabel the badge.

##### ADD-507 · Low · CONFIRMED (repro with a simulated client `SetItemByID`) — duplicated row tooltips and a raw signal code
- **Location:**
  - `Style.lua:300-305` (`SetItemByID`, then the row card);
  - `Shell.lua:193-219` (the card repeats Market value, Median, Lowest listed, Confidence and sales/day);
  - `Shell.lua:214` (`{ "App signal", e.sig }`, the raw letter);
  - `Tabs.lua:269-272` (item tooltip plus trust lines, so "Confidence" appears twice);
  - `Tooltip.lua:164-170` (the TooltipDataProcessor post-call adds the Gold Intel block to every item tooltip, including these).
- **Reproduction:** `work/addonui/r07_row_tooltip_dupes.lua`. The output shows "Market value", "Median", "Lowest listed" and the sales/day line twice, plus `Signal = Buy` alongside `App signal = B`.
- **Impact:** a cluttered tooltip. Users see an unexplained "B" (or "H"/"A").
- **Suggested fix:** when the item tooltip already carries the Gold Intel block, add only the row-specific lines (Expected profit, Vendor pays). Map `e.sig` through `D.SIGNALS`.

##### ADD-508 · Low · CONFIRMED (repro) — Item intel detail panel resets its scroll on every refresh
- **Location:** `TabIntel.lua:165-171` (a new `lines` table on each refresh) and `Tabs.lua:437-441`.
- **Reproduction:** `work/addonui/r08_intel_detail_scroll.lua`: `scrolled detail: offset = 6` → `after a refresh ...: offset = 0`.
- **Impact:** up to about 16 detail lines in a panel that shows about 7. Each bag update or the 10 s fallback jumps it back to the top.
- **Suggested fix:** keep the offset when the item shown is unchanged.

##### ADD-510 · Low · CONFIRMED (repro) — badge click while auto-compact keeps the page hidden
- **Location:** `Shell.lua:663` (it only clears `S().compact`, not `Sh.autoCompact`); `Shell.lua:505-507`.
- **Reproduction:** `work/addonui/r10_badge_autocompact.lua`: `after clicking a badge: page = Auctions  content shown: false`.
- **Suggested fix:** also clear `Sh.autoCompact` (as the "+" button does, `Shell.lua:648`) before `Sh.go`.

##### ADD-513 · Low · CONFIRMED (screenshot + code) — sidebar labels overflow; duplicate navigation entries
- **Location:**
  - `Shell.lua:20` (`NAV_W = 122`);
  - `Shell.lua:702-704` (the label is anchored LEFT only, with no width and no truncation);
  - long labels from `TabAuctions.lua:470` ("My auctions & trackers") and `TabCraft.lua:252` ("Crafting & planner").
- **Evidence:** screenshot. The sidebar reads "My auctions & track", cut at the page edge. It lists both "My auctions" and "My auctions & trackers", and both "Buy" and "Deals & flips".
- **Suggested fix:** shorter labels (or a RIGHT anchor with word-wrap off, plus a tooltip), and wording that tells the core lists and the app tabs apart.

##### ADD-514 · Low · CONFIRMED (screenshot + code) — My auctions summary truncated
- **Location:** `TabAuctions.lua:426-441` (up to 5 parts joined) and `477-480` (one line, word-wrap off).
- **Evidence:** screenshot: "…expected profit -33g 3s …". The "(est.)" qualifier and the whole live part ("live here: N auctions, M undercut") are cut.
- **Impact:** the live/app distinction the summary was written for is invisible, and the estimate isn't marked as one.
- **Suggested fix:** two lines, or move the live counts into the header extra.

##### ADD-515 · Low · CONFIRMED (screenshot + code) — three different undercut counts
- **Location:**
  - `Shell.lua:465-468`: the badge counts live item groups in state undercut **or matched**, else `#A.undercuts`;
  - `TabAuctions.lua:429`: the app's per-auction count across all characters;
  - `TabAuctions.lua:436`: the live per-group count, undercut only;
  - `UI.lua:101-103`: Home counts `#ns.ah.undercuts`.
- **Evidence:** screenshot: badge "Undercut 1" next to "8 undercut (app)".
- **Suggested fix:** one definition (auctions or items; whether ties count), plus a scope word on each ("here", "all characters").

##### ADD-520 · Low · CONFIRMED (code + real data file) — app rows say "cheapest" for a tie
- **Location:** `TabAuctions.lua:189` (`r.cn and "cheapest"`, where `cn` is a price). The live logic treats an equal price as "matched", because the newest listing sells first on Forever (`AHPanel.lua:33-40`).
- **Evidence:** real `GoldIntelData.lua`: Brilliant Smallfish `u=136, cn=136, ua=0` and no `uc`. It is shown as "cheapest" (also in the screenshot).
- **Suggested fix:** show "matched" when `cn == u` (and `ua == 0`), consistent with the live status.

##### ADD-517 · Low · CONFIRMED (code) — menu not clamped to the screen
- **Location:** `Style.lua:582-631`: the menu opens at the cursor and never calls `SetClampedToScreen`.
- **Impact:** a right-click near the bottom or right of the screen opens a menu partly off-screen. That includes the tracker "Remove → why?" list (7 entries) and the profession list.
- **Suggested fix:** `menu:SetClampedToScreen(true)`.

##### ADD-518 · Low · CONFIRMED (code) — `/gi reset` doesn't apply to the open window
- **Location:** `Options.lua:182-200`: clears `s.ui.compact/scale/locked` and re-anchors, but never calls `ns.shell.layout()`.
- **Impact:** the window keeps its old scale/compact state until something else re-lays it out, and the Settings slider shows the stale value.
- **Suggested fix:** call `ns.shell.layout()` (and reset `Sh.autoCompact` / `dockScale`).

##### ADD-519 · Low · POTENTIAL — route waypoint handling
- **Location:**
  - `RouteMap.lua:182-188`: `R.stop` always calls `C_Map.ClearUserWaypoint()`, even when the user has since placed their own pin or `R.usingGame` is false;
  - `RouteMap.lua:11`: `R.active` and `R.step` are not saved, so after Save now (/reload) the client's user waypoint (it persists on Mainline) is left without the route or tracker.
- **In-client check:** start a route, /reload, then Stop with your own map pin set.
- **Suggested fix:** clear only a waypoint the addon set (compare the coordinates), and restore or clear on login.

##### ADD-525 · Low · POTENTIAL — Crafting plan summary cut at two lines
- **Location:** `TabCraft.lua:279-283` (fixed height 24 px, word-wrap on). `planSummary` (`TabCraft.lua:156-166`) can reach 3+ lines with the "Train:" and "Can't get past" parts, and the table starts at -54.
- **In-client check:** a plan with recipes to train.

##### ADD-521 · Info · CONFIRMED (code) — first click on a column sorts descending
- **Location:** `Tabs.lua:200-205` (`s.desc = true` for a new key), so the first click on Item, House or Material sorts Z→A.

##### ADD-522 · Info · CONFIRMED (screenshot + code) — Cancel button on every row
- **Location:** `TabAuctions.lua:303-307`: the button is enabled only for the single top cancel row, but drawn (dimmed) on every row, including other characters' and other houses' rows and sold rows. The screenshot shows a column of dim "Cancel" buttons while the bar offers "Cancel Unstable Trigger", a row that isn't in view.
- **Suggestion:** hide it on rows that can never be cancelled.

##### ADD-523 · Info · UNVERIFIED — "Sold 0" while sales sit in the mailbox
- **Location:** `Shell.lua:459-462`; `Extras.lua:101-118`.
- **Behaviour:** the count comes only from the `ERR_AUCTION_SOLD_S` chat message, account-wide per local day. The screenshot shows "Sold 0" beside "sold, in the mailbox 12g 35s 48c".
- **Unknown:** whether Forever sends that system message.
- **In-client check:** sell an auction while online, then check the badge and a toast.

##### ADD-524 · Info · POTENTIAL — window background readability
- **Evidence:** in the screenshot the objective tracker ("All Objectives", quest lines) and other UI read clearly through the sidebar and the page. The header and the action bar are opaque (`C.header` alpha 1).
- **Cause:** the default `C.bg[4]` is 0.97 (`Style.lua:19`), and the Settings slider goes down to 0.5 (`Shell.lua:953`). The user's alpha setting is not readable (WTF access denied).
- **Suggestion:** a minimum of about 0.85, or an opaque page background behind tables.

---

#### Screenshot review (`evidence/screenshot-myauctions.png`)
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

#### Per-frame / per-tab interaction checklist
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

#### WoW API compatibility (UI files)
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

#### Appendix — per-file inspection register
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

#### In-client checks to add
1. ADD-509: on My auctions & trackers at the AH, after visiting Sell, press the bound Next key. Expected: no post.
2. ADD-523: does `ERR_AUCTION_SOLD_S` fire on Forever when an auction sells while online?
3. ADD-519: start a route, then /reload. Does the user waypoint persist without the tracker?
4. ADD-524: Settings > Background at 97% vs 50%: is the tracker still readable through the window?
5. Save-prompt button: one /reload per click, with "cast on key down" both on and off.

## 8. Additions after verification (verify agent, see 15 and 10 §1.3)

Kept separate from the sections above; nothing above was changed.

| Change | GB | Note |
|---|---|---|
| ADD-508 merged into ADD-503 | GB-045 (GB-130 retired) | both are `Tabs.lua:437-441` `tb:SetRows` resetting `offset` for any new rows table; one fix |
| ADD-019 classification CONFIRMED → HIGH CONFIDENCE | GB-055 | needs `BrowseResultInfo.totalQuantity` to span several prices on Forever (unproven); check V-01 below |
| TEST-Q-003 (test_tabs.lua:142 expects Z→A) | alias of GB-156 (ADD-521) | the fix must update this expectation |
| TEST-Q-007 (test_ahpanel.lua:98, test_press.lua:162 assert quickScanBlocked) | alias of GB-125 (ADD-901) | tests pass while the implied behaviour does not exist |
| VER-001: `tools/addon_test/tabharness.lua:41` uses `load(string)`; real Lua 5.1 refuses it | **GB-173** (High, CONFIRMED by GitHub Actions logs) | 11 tab tests fail in every CI run (liblua5.1 installed); they pass locally only on Lua 5.4 + emulation |
| GAP-002: in-game item stats (`ITEM_MOD_*_RATING_SHORT` → `*_rating`) never scored by the app | **GB-169** (Medium, POTENTIAL) | app side (`gear/rules.py:159-167`); payload from the addon's `GetItemStats` |

Evidence from the real CI (not available to the addon agents): in runs 46193603242 (commit f739b56) and 46194998979 the addon suite ran on **real Lua 5.1.5** inside `test_addon_lua.py`: "addon tests: 232 passed, 0 failed" (252 on the later commit). The addon code itself therefore loads and passes its unit tests on WoW's Lua version; only the tab-section harness (GB-173) is 5.1-incompatible.

### 8.1 In-client checks added by verification
- **V-01 (GB-055):** at the AH, browse an item listed at two prices; `/dump` the `C_AuctionHouse.GetBrowseResults()` entry: is `totalQuantity` the sum over all prices or only at `minPrice`?
- **V-02 (GB-169, from 14):** `/dump C_Item.GetItemStats(link)` on an item with "Improves your chance to hit by 1%" and one with "+N Defense"; record the keys and values.

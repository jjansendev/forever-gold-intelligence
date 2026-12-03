# Parity audit: app pages vs in-game tabs, and the data that flows between them

Agent: **parity**. Target: the snapshot in `/home/claude/bughunt2/src` (0.14.1, 2f28d50). It was read only and never modified.

## How this was run

- **Database.** Built with `python3 -B tools/make_perf_db.py work/parity/perf.db --days 9 --items 900 --listings 3000`, which took 5 min 20 s. The result has two faction houses and Neutral, 216 hourly snapshots per faction house, 674k rows after the prune, and three recipes. The first try used 3 days of data, which was too little for flips, so it was rebuilt.
- **Synthetic save.** A synthetic SavedVariables file went through the real importer (`companion/importer.import_export`). It held:
  - an Alliance character with owned auctions (active and sold);
  - bags and auctions inventory;
  - purchases, sales and an expired return in the auction mail;
  - three disenchant records;
  - item metadata.
- **App side.** The API was called through `App.dispatch` (the same handlers the server on port 8976 runs). The data file was built with the real writer: `datafile.build` / `datafile.write`. The background writer `DataFileWorker.run_once` was used for the staleness test.
- **Game side.** The file was loaded into the real addon in the mock client, through `tools/addon_test/mock_wow.lua`, the harness `core/tests/ingame_harness.render_tab`, and a runner in `work/parity/common.py` that boots the TOC. In the game:
  - cart actions: `ns.cartAddLocal`, `ns.cartNoteBought`, Clear/Remove (the existing tests cover these);
  - tab requests: `TA.removeFromTracker`, `TA.watch`, `TA.unwatch`;
  - a sale read from the mailbox with `ns.scanMailbox()`;
  - a real Disenchant cast with a loot window.
  
  `serializeSV` wrote GoldIntelDB, the importer read it back, and the app pages were compared, then the next data file, then the game again.
- **Existing tests.** The parity-related suites pass on the snapshot (77 passed, 2 skipped): `test_cart_clear`, `test_cart_game`, `test_cart_protocol`, `test_cartalloc`, `test_deals_section`, `test_auctions_section` and `test_intel_section`.
- **Files.** All scripts and their outputs are in `/home/claude/bughunt2/work/parity/` (`sN_*.py` and `sN_*.out`). The ids, names and prices are synthetic.

## Findings

### TAB-PAR-001: In-game Deals & flips tab, in-game Home and tooltip buy signals ignore the saved Flipping strategy
- **Tab:** Deals & flips (game) ↔ Flipping (app), and Home (game) ↔ Home / alerts / briefing (app)
- **Severity:** Medium
- **Classification:** CONFIRMED (repro)
- **Where:**
  - `core/goldintel/companion/ingame/deals.py:36` (`STRATEGY = "balanced"`) and `:140`
  - `core/goldintel/companion/datafile.py:390` (`svc.flips(m)`, which feeds `markets[kind].deals` for the in-game Home "Best deals" list, the `sig` tooltip signals and the Intel "d" candidates)
  - Compare: `alerts.py:61`, `services/overview.py:31` and `web/app.js:2287` follow `flip_strategy` (GB-122).
- **Repro:** `work/parity/s3_strategy.py` → `s3_strategy.out`. Save `flip_strategy=aggressive` (with short history on), build the file and compare.
  - At Alliance, `/api/flips?strategy=aggressive` (what the Flipping page loads) has **51** rows.
  - `ext.deals.houses.alliance.flips` has **11** rows (`st = "balanced"`), and so does `markets.alliance.deals`.
  - Row ids differ from the 2nd row on: page `9100887, 9100666, 9100449, 9100893…` against tab `9100887, 9100449, 9100669, 9100730…`.
- **Expected:** TabDeals.lua's header comment says "Same row ids and numbers as the app", and the deal alerts and briefing follow the saved strategy. The game should show the Flipping page's list.
- **Actual:** The game always shows "balanced", so the in-game Home and Deals list differ from the app's Flipping page, alerts and briefing whenever another strategy is saved.
- **Fix:** Read `repo.get_setting("flip_strategy")` (validated, default balanced) in `deals.house_lists` and `datafile.build`. Add `flip_strategy` to the DataFileWorker token (see TAB-PAR-002).

### TAB-PAR-002: Settings and watchlist changes made in the app never reach the game until new price data arrives
- **Tab:** Settings (reserve, disenchant rates), Watchlist and Flipping strategy (app) ↔ in-game Cart "Fit to my gold", tooltip and Intel disenchant values, Trackers > Watchlist, Deals
- **Severity:** Medium
- **Classification:** CONFIRMED (repro)
- **Where:**
  - `core/goldintel/companion/datafile.py:1094-1098`. The token is `data_token` plus `shopping.list, cart, craft_plan, sv_ack, sv_receipt, route.active, flip.short_history, post.rules, sniper.settings`. It has no `reserve`, `de.my_rates`, `de.min_n`, `flip_strategy` or `capital`, and no watchlist signature.
  - `api/server.py:1139-1186` (`set_settings`) and `:1071-1092` (`add_watch` / `del_watch`) never call `datafile_worker.trigger()`. Even `trigger()` would not help, because `run_once()` returns "unchanged" on an equal token.
  - The quick write (Send to game) refreshes only `USER_KEYS` (`datafile.py:515`). That includes `cap` but not `de` (disenchant bands), `markets[*].watch` or the `ext` sections.
  - `web/app.js:5443` tells the user "Saved. The game gets it with the next data file."
- **Repro:** `work/parity/s5_worker_token.py` → `s5_worker_token.out`. Forced build, then:
  - reserve 250g → `run_once: unchanged | file cap now: cap: absent`;
  - de.my_rates off → `unchanged`;
  - flip_strategy → `unchanged`;
  - watchlist add (POST /api/watchlist) → `unchanged`;
  - after `trigger()` → `unchanged`.
- **Expected:** A setting the game uses reaches the next data file within the writer's normal 2-minute cycle.
- **Actual:** The game keeps the old reserve, disenchant bands and watchlist until the next price batch or import changes the token. With no new data (offline, or the data repo stalled), that never happens.
- **Fix:** Add these settings and a cheap watchlist signature (`COUNT` / `MAX(created_at)`) to the token. Call `trigger()` after settings and watchlist writes.

### TAB-PAR-003: The in-game tooltip shows a different median, resale value and confidence than the Item page and the Item intel tab
- **Tab:** Item page (app) ↔ in-game tooltip. The Item intel tab matches the app. The tooltip numbers also drive the in-game posting "usual price".
- **Severity:** Medium
- **Classification:** CONFIRMED (repro)
- **Where:**
  - `core/goldintel/companion/datafile.py:262-269` takes `price_daily … day BETWEEN today-30 AND today`, which is up to **31** days and leaves out the auctionhouse.fyi `external_daily` days.
  - `core/goldintel/companion/trustexport.py:129` uses `int(median(vals))`, which truncates.
  - `trustexport.py:160` takes "last seen" as the last **daily rollup value**.
  - The app uses `market/history.py:250-261`: 30 days (`d > today - n`) with `median_value`, and the last raw observation (`pv.last_value`).
- **Repro:** `work/parity/s11_item.py` (33 items, 75 differing fields) and `s12_tooltip.py`, which captures the real tooltip lines from `ns.tooltipLines` at the Horde house.

  | Item | In-game tooltip | Item page and Intel tab |
  |---|---|---|
  | 9000005 | "31-day median 4s 33c", "Confidence 66%" | 30-day median 445c, confidence 76% |
  | 9100669 | "Resale value ~33s 60c", "Confidence 10%" | sell quote 2936c (29s 36c), confidence 19% |
  | 9100887 @Horde | "Resale ~2g 80s 88c", confidence 6% | 28079c, 20% |
  | 9000009 | — | median 458029 (26 d); the tooltip row has 451320 (27 d) |

  - Medians are off by 1c on most items because of truncation.
  - The tooltip's demand per day is rounded to whole units (4.5 → "4").
- **Expected:** The same item at the same house shows the same median, days, resale value and confidence in the tooltip, the Intel tab and the Item page. The posting rule "usual = resale" is documented as the app's sell quote.
- **Actual:** The tooltip, and the in-game posting usual price (`Selling.lua:176-179` reads `e.med` / `D.resale(e)`), use a 31-day truncated median and a resale value built from the daily rollup. The resale can be 14% above the app's sell quote (9100669). Confidence is lower, which can flip the verdict ("!" against "?").
- **Fix:** In `bulk_items` / `item_trust`:
  - use the same window as `HistoryService.summary` (`day > today - 30`, with external days);
  - use `median_value` for the median;
  - use the newest raw observation (`latest_snapshot_time` / last price) for `last`.
  
  Add a parity test: core item row against `item_detail` for N items.

### TAB-PAR-004: In-game "Add to cart" for an item already in the app's cart adds a second line, which the app imports
- **Tab:** Cart (game) ↔ Cart (app)
- **Severity:** Medium
- **Classification:** CONFIRMED (repro)
- **Where:**
  - `addon/GoldIntel/AHPanel.lua:399-413` (`ns.cartAddLocal` looks only in `GoldIntelDB.cartAdd`, never at `GoldIntelData.cart`)
  - `addon/GoldIntel/TabDeals.lua:66-80`
  - `core/goldintel/companion/importer.py:911-969`: a new key becomes a new "Picked by hand" line, whereas the app's own `Cart.same()` merges by group, item, houses and why.
- **Repro:** `work/parity/s4_cart_rt.py` → `s4_cart_rt.out`.
  - The app's cart has `cA` (2589, q10, flip, Horde).
  - In game at Horde, `ns.cartAddLocal(2589, 5, 120)` gives two lines for 2589: `cA … left10 | g1796304871 2589 … q5`.
  - After the save and import, the app's cart has `('cA', 2589, 10, …, 'flip')` and `('g…2589', 2589, 5, 120, 'item', 'added in game')`.
- **Expected:** Adding an item that is already in the cart for that house changes that line, or at least says it is already there. 10 units are wanted.
- **Actual:** There are two lines and 15 units to buy, on both sides. This happens from the right-click menu (`Shell.lua:308`), the Deals tab Cart action and the Crafting tab.
- **Fix:** In `cartAddLocal` (and `addToCart`), look through `cartList()` for a line with the same id and house first, and update it or tell the player. Make the importer treat a game line for an item and house already in the cart as an edit of that line.

### TAB-PAR-005: After one round trip, changing an in-game cart line's quantity creates a new line (GB-025's edit path is lost)
- **Tab:** Cart (game) ↔ Cart (app); also Crafting (game) "Cart"
- **Severity:** Medium
- **Classification:** CONFIRMED (repro)
- **Where:**
  - `addon/GoldIntel/AHPanel.lua:495-501`: PLAYER_LOGIN drops the `cartAdd` copy once the app's file carries the key.
  - `AHPanel.lua:401-404`: the edit-in-place only searches `cartAdd`.
  - `addon/GoldIntel/TabCraft.lua:56-59`: `have` is summed from `cartAdd` only.
  - `importer.py:933-946`: the GB-025 update path only fires for the same key.
- **Repro:** `work/parity/s4_cart_rt.py`, game session 2.
  - The in-game line `g…4306` (q2) went to the app and came back in `cart2.lua`.
  - After /reload, `cartAdd after login: 0`.
  - `ns.cartAddLocal(4306, 8, 750)` gives a new line `g…4306:q8` next to `g…4306:q2`.
  - The app imports both: `('g17963048714306', 4306, 2, 700)` and `('g17963048754306', 4306, 8, 750)`.
- **Expected:** The player asked for 8, so 8 should be bought. This is the GB-025 behaviour, which works only until the next /reload.
- **Actual:** 10 units are planned in two lines. In the Crafting tab, "have + q" restarts from 0 after a /reload, so the quantities double up too.
- **Fix:** Same root cause as TAB-PAR-004. Resolve "the line for this item at this house" against `cartList()`, not only `cartAdd`. For an app-owned line, queue a game edit by key; the importer already handles `gq`/`gmax` for known keys.

### TAB-PAR-006: A bought-out cart line added again from a page keeps its bought count, so the game buys nothing
- **Tab:** Cart (app, "+ Cart" / Craft plan → cart) ↔ in-game Cart
- **Severity:** Low
- **Classification:** CONFIRMED (repro of the API and the file; the `Cart.put` key reuse is from code)
- **Where:**
  - `web/app.js:2727-2738`: `Cart.put` finds the line by group, id, from, to and why, keeps its key, and sets q to the full quantity ("a re-add is the full quantity again").
  - `core/goldintel/api/server.py:2043-2048`: `cart_view` keeps `cart.bought[k]`.
  - `importer.py:971-978`: counts only ever go up.
  - `datafile.py:565-569`
- **Repro:** `work/parity/s15_readd.py` → `s15_readd.out`.
  - The line `cX`, q10, is bought out in game; the import gives `bought 10`.
  - It is saved again with the same key, `edited=[cX]` and q10. The answer is "saved 1" with nothing dropped.
  - The app's cart and the data file both say `('cX', 10, 10)`, and the game shows `left0`.
- **Expected:** Adding the line again means buying the quantity again.
- **Actual:** The page reports it as added, but the game shows the line as done and buys 0. Nothing says why.
- **Fix:** When a page adds a line again (the `added` time changes on an existing key), clear `cart.bought[k]` on the server, or give the re-add a new key.

### TAB-PAR-007: Item intel tab "You hold" counts every character's bags at every house (Item page scopes them, GB-176)
- **Tab:** Item intel (game) ↔ Item page (app)
- **Severity:** Low
- **Classification:** CONFIRMED (repro)
- **Where:**
  - `core/goldintel/companion/ingame/intel.py:102-118` (`_held`, which is all characters) is used for `q` and for the "i" (bags) candidates of every house.
  - `services/items.py:239-245` counts only `characters_at(market_id)` (GB-176, fixed on the app side).
- **Repro:** `work/parity/s11_item.py` → `s11_item.out`. The Alliance character holds 9100887 ×15 (bags and AH). At the Horde house:
  - the Intel tab row has `q=15` ("You hold 15"), and so do 9100449 (5), 9100669 (4), 9100730 (2) and 9100700 (2);
  - `/api/items/<id>?market=horde` has `held_units` 0.
- **Expected:** Both show what you hold where you can sell it.
- **Actual:** The game says you hold items at a house where none of your characters can sell them, and lists them as "your bags" candidates there.
- **Fix:** Compute `_held` per house with `svc.characters_at(market_id)`, as `item_detail` does.

### TAB-PAR-008: Deals tab "Upcoming: <event> in N days" is frozen at build time
- **Tab:** Deals & flips header (game) ↔ Events page (app)
- **Severity:** Low
- **Classification:** CONFIRMED (repro)
- **Where:** `core/goldintel/companion/ingame/deals.py:166-176` writes days-until (`d`); `addon/GoldIntel/TabDeals.lua:248-252` shows it as is.
- **Repro:** `work/parity/s14_event_days.py` → `s14_event_days.out`. The same file was viewed at +0, +3 and +7 days. Each time the header reads "Upcoming: Raids unlock: Barrow Deeps, Hyjal Summi… **in 6 days**". At +7 days the event is under way, and the Events page would say so.
- **Expected:** The countdown follows today's date, as the Events page does.
- **Actual:** The tab keeps the count from build time. The stale banner shows, but the countdown is still wrong.
- **Fix:** Export the event's epoch day and compute days-until in game from `ns.now()`.

### TAB-PAR-009: Neutral ⇄ Faction rows below the advertised 15% ROI (consistent in both UIs; label mismatch)
- **Tab:** Neutral ⇄ Faction (app) ↔ Deals tab "N <-> Faction"
- **Severity:** Info
- **Classification:** POTENTIAL (the cause is from code reading)
- **Where:**
  - `core/goldintel/flipping/crossah.py:140` and `:228`: `buy_below` uses `min_roi`, but the reported ROI is after impact and deposit.
  - `TabDeals.lua:22` empty text: "above 15% return".
  - `web/app.js:2555`: "profitable at 15%+ ROI".
- **Repro:** `work/parity/s6_render_deals.py` / `s2_deals.out`. The tab and `/api/cross-ah?min_roi=0.15` both list Alliance → Neutral rows with ROI 12%, 11%, 7% and 9%. The page and the game agree with each other, so this is not a parity break.
- **Expected:** The rows clear the threshold the page and the tab state.
- **Actual:** Rows below 15% are listed under a "15%+" label.
- **Fix:** Filter on the final ROI, or reword the label to say the threshold applies before impact and deposit.

## Per-pair checklist

### Flips / Cross / Vendor flips ↔ Deals & flips tab
| Item | Status |
|---|---|
| Flip rows, Alliance and Horde (`b`, `p`, `u`, `s` against /api/flips with the same strategy) | OK (11/11 identical, `s2_deals.out`) |
| Flip row ids (`flip:<key>`) and order | OK with the same strategy; BUG TAB-PAR-001 when another strategy is saved |
| Trust `cf` / `ag` against the page row | OK (cf within ±1 from age decay; `ag` relative to section `t`) |
| Short history flag (`sh`) follows the saved toggle | OK (`flip.short_history` is also in the writer token) |
| N ⇄ Faction rows (`b`, `p`, `u`, `s`), min_roi 0.15 | OK (20/20 identical); Info TAB-PAR-009 |
| N ⇄ Faction cart limit `cm` | OK (code matches the app.js `cartButton` rule) |
| AH → vendor / Vendor → AH lists | UNVERIFIED (empty on synthetic data on both sides; both empty, no mismatch) |
| Rendered cells in the mock (money, ROI, trust badge) | OK (`s6_render_deals.py`) |
| Upcoming-event line | BUG TAB-PAR-008 |
| Cart action from a row: group, to and s sent | OK |
| Cart action from a row: duplicates against the app's cart | BUG TAB-PAR-004 |

### Crafting / Planner ↔ Crafting tab
| Item | Status |
|---|---|
| Craft rows `c`/`r`/`p`/`cf` against /api/crafting (Horde, Neutral) | OK (6/6 identical, `s13b_craft.py`) |
| `markets[kind].recipes` (tooltip "your best recipe") against the tab | OK |
| Planner plans exported per character and profession | OK (exported; step values not compared, UNVERIFIED on 3-recipe data) |
| Crafting tab "Cart" (have + q) | BUG TAB-PAR-005 |
| User costs (method "user") | OK (the app's default is "current", same as the game) |

### My auctions / Trackers / Disenchant Tracker / Watchlist ↔ Trackers tab
| Item | Status |
|---|---|
| My auctions summary (active, undercut, listed value, sold waiting, expected profit) | OK (identical) |
| My auctions rows (qty, each, undercut by, net, expected profit, sold state, age) | OK (incl. rendered cells) |
| Sales per item and totals | OK |
| History (app rows plus mail read in game since; no double count after rebuild) | OK (`s10_trk_rt.out`: game 1 → after import and rebuild game 0, app sales 3) |
| Flip/Craft Tracker rows (q, realised, projected) and summaries | OK |
| Tracker removal request → importer → Flip Tracker → `done` → game queue pruned | OK |
| Disenchant Tracker summary and rows | OK |
| In-game disenchant → record → import → DE count +1; "N in game since" cleared after rebuild | OK |
| Watch / unwatch from the game → app watchlist → next file | OK |
| Watchlist change in the app → game | BUG TAB-PAR-002 |

### Item page ↔ Item intel tab and tooltip
| Item | Status |
|---|---|
| Intel tab `s`/`cf`/`md`/`dh`/`mv`/`mn`/`d`/`b` against /api/items | OK (identical for all 33 items) |
| Intel "You hold" | BUG TAB-PAR-007 |
| Tooltip median, days, resale, confidence and demand against the Item page | BUG TAB-PAR-003 |
| Tooltip disenchant value against the Item page | UNVERIFIED (no priced DE materials in the synthetic DB) |

### Cart (capital split, clear, remove, bought counts) ↔ in-game Cart
| Item | Status |
|---|---|
| App cart → file → game lines (k, id, q, max, at, g) | OK |
| Bought counts game → importer → Cart page `bought` → file `bought` → game `left` | OK (`cA` 3/10 on both sides) |
| Capital split "best" and "prop" (app /api/cart/allocation against game CartFit, same lines, capital and bought) | OK (identical n, state and spent) |
| Reserve from the app in game ("Fit to my gold" = gold − reserve) | OK (but staleness: TAB-PAR-002) |
| Send with Fit (q0 snapshot) | OK (code; covered by `test_cartalloc`) |
| Clear cart / Remove in game → importer → tombstones → next file | OK (`test_cart_clear` round trip passes) |
| In-game add of an item already in the cart | BUG TAB-PAR-004 |
| In-game quantity change after a round trip | BUG TAB-PAR-005 |
| Re-add a bought-out line from a page | BUG TAB-PAR-006 |

### Settings ↔ in-game behaviour
| Item | Status |
|---|---|
| Reserve → `cap.reserve` | OK on a full build or a cart send; BUG TAB-PAR-002 for a settings-only change |
| Disenchant rates (`de.my_rates`, `de.min_n`) → `de` bands | BUG TAB-PAR-002 |
| Posting rules (`post.rules`) → `post` | OK (in the token and in USER_KEYS) |
| Posting "usual price" (median / resale) in game against the app's median and sell quote | BUG TAB-PAR-003 (the game uses the tooltip's 31-day median and its own resale) |
| Flip strategy | BUG TAB-PAR-001 / TAB-PAR-002 |

### Events ↔ Deals tab upcoming line
| Item | Status |
|---|---|
| Event name and days on the build day | OK (6 days in both) |
| Days on later days | BUG TAB-PAR-008 |

### Alerts / briefing ↔ Home
| Item | Status |
|---|---|
| In-game Home "Best deals" against app Home best flip, with balanced saved | OK (same top row, `s3b_home.py`) |
| Alerts and briefing follow the saved strategy; in-game Home does not | BUG TAB-PAR-001 |

### Performance (realistic synthetic DB)
| Item | Status |
|---|---|
| Full data-file build | OK (4–16 s) |
| Tab renders in the mock | OK (under 1 s each) |
| Importer | OK |

## Counts

9 findings: 0 Critical, 0 High, 5 Medium (TAB-PAR-001, -002, -003, -004, -005), 3 Low (TAB-PAR-006, -007, -008), 1 Info (TAB-PAR-009).

By classification: 8 CONFIRMED by repro, 1 POTENTIAL. UNVERIFIED checks: Vendor-flip lists (empty on both sides), Planner step values, tooltip disenchant value.

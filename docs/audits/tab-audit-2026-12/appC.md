# appC: tab-by-tab bug audit (read-only)

**Scope:** Crafting, Planner, Flip Tracker, Craft Tracker, Disenchant Tracker, Ledger, Portfolio, Farming, Routes, Cart and Shopping List (web/app.js routes plus their API handlers and services).
**Target:** snapshot `/home/claude/bughunt2/src` (0.14.1). Nothing under `src/` was modified.
**Port:** 8973.

## Environment and method

- **Realistic market data.** One copy of `/tmp/dv2.db` (1.5 GB) at `work/appC/db/gi.db`. It has 15 Blizzard `house-NNN` markets, 5.4 M observations, 2,510 catalog recipes and one character. Its latest data is about 6 days old, so every "current" price on it is stale.
  - I used it for performance, for market ids as a real install has them, and for the cart, recheck and send flows.
  - Deleted when I was done. The app's own start-up backups of it (pre-migrate, rekey-variants, daily; about 1.4 GB each) were deleted as soon as they appeared.
- **Fresh data plus user data.** `tools/make_perf_db.py` output at `work/appC/perf/perf.db`: three canonical pvp houses, 21 days, about 2,500 items. I seeded it with:
  - `work/appC/s/seed.py`: auction mail (flips across houses, a resale, purchases outside the look-back), craft log, 26 disenchants, a removal and holdings;
  - `work/appC/s/scale.py`: 6,000 mails, 1,500 disenchants and 800 crafts, for timing;
  - CSV price imports through `/api/import/observations` for the materials and cloth.
- **How I exercised it.** Signed-in requests (Bearer, `work/appC/s/c.sh`). The JS harness (`tools/web_test` loader; my tests in `work/appC/js/`). Chromium via Playwright (`work/appC/pw/*.js`; screenshots and text in `work/appC/pw/{dv2,perf,int}/`).
- **Send-to-game success path.** Tested with a fake WoW tree: `GOLDINTEL_SV=work/appC/wow/_forever_/WTF/Account/X/SavedVariables/GoldIntel.lua`.
- **Existing tests.** The four existing `tools/web_test` suites pass (40/40, 8/8, 6/6, 3/3).

---

## Findings

### TAB-APPC-001: Planner "Disenchant them" credits the full, uncapped AH value when no character can disenchant

- **Tab:** Planner.
- **Severity:** High.
- **Classification:** CONFIRMED (API reproduction and in-browser reproduction).
- **Files:**
  - `core/goldintel/crafting/madecredit.py:109-112`: `de_ok False` turns mode `de` into `ah`.
  - `core/goldintel/services/crafting.py:537`: the demand cap (`_leveling_demand_cap`) runs only for `credit in ("ah", "best")`.
- **Repro.** On the perf DB with cloth prices imported, no Enchanting on any Horde character:
  - Request: `GET /api/leveling?market=forever.us.pvp.horde&character=&profession=First%20Aid&target=150&current=1&credit=<mode>`.
  - Output (`/tmp/lv_*.json`): `none` total_cost 16060, `vendor` 10466, `ah` 10464 (the bandages have no demand evidence, so they are credited at vendor price), `best` 10464, **`de` 0**.
  - Every leg shows `used: 'ah'` with `credit_per_craft` = full AH value (57, 142, 237, 380) and no `sell_through`.
  - In the page (`work/appC/pw/craft.js`): "planner de 1 → 150 | **0c**" versus "planner ah … 1g 4s 64c".
- **Expected:** bandages can't be disenchanted, so "Disenchant them" should give no credit (or at most the same demand-capped AH/vendor credit as "Sell on the AH").
- **Actual:** the route's net cost is shown as 0. The ENG-011 "every unit sells" assumption comes back through this mode. Paradoxically, a player with Enchanting gets *less* credit (0 for non-disenchantable products) than one without.
- **Fix:** when `de` falls back to `ah`, run the same `_leveling_demand_cap` (add `"de"` to the condition when `de_ok` is False). Alternatively, fall back to vendor only.

### TAB-APPC-002: Cart "Fit to my capital" → "Apply to cart" with no capital sets every line to quantity 0

- **Tab:** Cart.
- **Severity:** Medium.
- **Classification:** CONFIRMED (harness and Chromium).
- **File:** `web/app.js:2847` (the Apply button is shown whenever `o.on && r`, including `source: "none"` / capital 0), with `2852` and `2856-2866`.
- **Repro:** `node work/appC/js/t_cartfit.js`. Output:
  - `summary mentions no capital: true`
  - `Apply to cart button shown: true`
  - `cart after Apply: [{"k":"a1","q":0,"q0":100},{"k":"a2","q":0,"q0":40}]`
  - The posted cart has q=0 on both lines. Toast: "2 lines set to the capital split."
  - In Chromium with a 3g amount, the "doesn't fit" line (Test Ore) also became q 0 / q0 30. The game data file then carries `q=0,q0=30` (`work/appC/wow/.../GoldIntelData.lua`).
- **Expected:** Apply is disabled (or asks first) when no capital is saved or typed. At minimum it should not silently zero the whole cart.
- **Actual:** every line becomes 0. Recoverable only with "Restore full quantities", and a Send in between sends zeros.
- **Fix:** hide or disable Apply when `r.capital <= 0` or `r.source === "none"`. Confirm before zeroing lines.

### TAB-APPC-003: Send to game with no WoW/addon folder hangs on "Writing the in-game file…" for up to 10 minutes, then shows a wrong reason

- **Tab:** Cart.
- **Severity:** Medium.
- **Classification:** CONFIRMED (server and Chromium).
- **Files:**
  - `web/app.js:2710-2720` (`waitForFile` needs `checked_at >= since`);
  - `core/goldintel/companion/datafile.py:1052-1056` (`quick_once` → `set_status`);
  - `core/goldintel/writer.py:410,414-428` (`checked_at` is refreshed at most every 600 s).
- **Repro (dv2 server, no WoW folder).**
  - `POST /api/cart {... "send":true}` returned `sending: true`.
  - `/api/addon-data` stayed `{"state":"no_addon","checked_at":1796304266243}` (8 minutes old).
  - Chromium (`work/appC/pw/cart.js`, perf server without `GOLDINTEL_SV`): 20 s after Send the page still said "Writing the in-game file…" and the button "Sending…".
  - With `GOLDINTEL_SV` set, the same flow shows "✓ Sent … type /reload" within 20 s.
- **Expected:** "Couldn't find the addon folder…" within a second or two.
- **Actual:** the spinner runs for up to 600 s. After that, waitForFile reports "the app is still building the price data", which is wrong.
- **Fix:** have `save_cart(send)` answer `no_addon` synchronously, or write `checked_at` unconditionally on a send-triggered check (bypass `set_status`'s refresh throttle).

### TAB-APPC-004: Crafting budget plan proposes recipes no character at this house can make (GB-176 scoping incomplete)

- **Tab:** Crafting.
- **Severity:** Medium.
- **Classification:** CONFIRMED (API reproduction and in-browser reproduction).
- **File:** `core/goldintel/services/crafting.py:227` (`r["known"] = rid in known_any or rid in mine`, not scoped to `characters_at(market)`) and `:255` (the plan pool keeps `known` rows).
- **Repro.** Added an Alliance character, Allyalt, who alone knows "Sample Healing Potion".
  - Request: `GET /api/crafting?market=forever.us.pvp.horde&…&budget=2000000`.
  - Result: `craft Sample Healing Potion 20 crafter None [] profit 8466` (82% of the plan's profit), with its herbs and vials on the shopping list. The recipe row shows `known True` (no "not known" pill).
  - In the page, "Save plan & add to cart" put Sample Herb ×22 and Sample Vial ×11 in the cart, and the plan row read "no character knows it yet".
- **Expected:** per GB-176 (FIXED), only recipes a character at this market knows are planned. Others are flagged "not known".
- **Actual:** the plan proposes and buys materials for an impossible craft.
- **Fix:** compute `known` from `character_recipe` of `characters_at(market_id)` (as `knows` already is, about line 268).

### TAB-APPC-005: Flip and Craft Tracker results depend on the look-back

- **Tabs:** Flip Tracker, Craft Tracker.
- **Severity:** Medium.
- **Classification:** CONFIRMED (API reproduction).
- **Summary:** FIFO is matched only within the window, so held items vanish from Open positions, realised profit changes, and removals show "0 *".
- **Files:**
  - `core/goldintel/flipping/tracker.py:103-107` (mail only `occurred_at>=since`, removals all-time);
  - `core/goldintel/crafting/tracker.py:32-40`;
  - `web/app.js:1487,1550` (14/30/60/90 select) and `1559-1561`.
- **Repro.** `work/appC/s/seed.py`: buy 20 Perf Item 1 at 70 d, buy 10 at 40 d, sell 15 at Neutral at 30 d. Output of `/api/flip-tracker?days=N`:

  | Look-back | Realised flip | Open positions | Removal row (3 asked) |
  |---|---|---|---|
  | 90 days | qty 15, cost 15000, profit 9225 | Perf Item 1 qty 15, cost 17000 | 3 |
  | 60 days | qty 10, cost 12000, profit 4150 | Perf Item 1 gone (still in bags) | `qty 0, asked 3` ("0 *") |
  | 14 days | none | none | — |

  Hand check (90 days): 24225 − 15000 = 9225 ✓.

  The Craft Tracker with 14 days shows "No crafts recorded yet…" although 10 crafts (15 d ago) and their 4 unsold bars exist. With 30 days it shows profit 9300 ✓ (18000 − 2700 − 6000).
- **Expected:** the look-back filters what's *listed* (sales, crafts), but lots and open positions are computed over the full history. The empty state should say "none in the last N days".
- **Actual:** profit, ROI and open stock change with the selector, and still-held items disappear.
- **Fix:** match over all mail (or look-back + a long margin), then filter realised rows by `sold >= since`. Always return open positions. Reword the empty states.

### TAB-APPC-006: Ledger manual adjustment counts an expense category as income when the amount is positive, and manual entries can't be removed

- **Tab:** Ledger.
- **Severity:** Medium.
- **Classification:** CONFIRMED (API reproduction).
- **Files:**
  - `web/app.js:3805-3816` (no sign hint or validation per category);
  - `core/goldintel/api/server.py:971-986`;
  - `core/goldintel/ledger/ledger.py:183-188` (grouping by sign only).
- **Repro:**
  - `POST /api/ledger/manual {"amount":"5g","category":"repair","character_id":"1"}` → inserted.
  - `{"amount":"-2g","category":"vendor_sale"}` → inserted.
  - Lifetime groups become `{'Other (in)': 50000, 'Other (out)': 20000, …}`. Day income rises 2500 → 52500.
  - There is no delete or undo endpoint or button for ledger rows.
- **Expected:** the sign follows the category (repair, training and vendor_purchase are money out), or the form refuses a mismatch. A mistaken manual entry can be removed.
- **Actual:** "Repair 5g" is recorded as +5g "Other (in)", permanently.
- **Fix:** apply the category's sign server-side (or 400 on a mismatch). Add a delete for `source='manual'` rows.

### TAB-APPC-007: CSV export writes tagged money cells as text, inputs as empty, and button labels as data

- **Tabs:** Trackers, Cart, and others.
- **Severity:** Low.
- **Classification:** CONFIRMED (harness).
- **File:** `web/app.js:378-394` (a cell counts as gold only if its whole text is the money text). Cells with `actTag`/`estTag` (e.g. 1523, 1536, 1577, 1620), input cells (cart Qty 2935-2945) and button columns (1525, 2963) break it.
- **Repro:** `node work/appC/js/t_csv.js` (Flip Tracker):
  - `Profit (actual)` column → `50sactual`, `−76s 55cactual`.
  - `Expected profit` → `9s 75cest`.
  - Last column → `Remove…`.
- **Repro:** `node work/appC/js/t_cartcsv.js` (Cart):
  - `Qty` → empty.
  - `Trust` → `Unratedjust now`.
  - Last column → `✕`.
- **Repro (Chromium, Disenchant Tracker by-item CSV):** `Profit realised` → `n/a`. Rows with values would also carry the tag.
- **Expected:** numeric gold columns, the quantity value, and no button columns.
- **Fix:** let columns declare a `csv(r)` value (or mark tag spans to be skipped). Export `input.value`. Skip columns without a label.

### TAB-APPC-008: Cart: adding one variant marks every variant of the item "✓ In cart"; clicking another variant removes the first

- **Tabs:** Cart and the pages with + Cart.
- **Severity:** Low.
- **Classification:** CONFIRMED (harness).
- **File:** `web/app.js:2643` (`same()` compares base id only), `2754-2760`, `2458` (`baseId(o.item_key)`).
- **Repro:** `node work/appC/js/t_variant.js`.
  - After adding "…of the Monkey": `✓ In cart / ✓ In cart`.
  - After clicking "…of the Eagle": `cart: []`.
- **Expected:** variants are separate lines, or the button says the base item is already in the cart with another limit.
- **Actual:** the second variant can't be added, and clicking it deletes the first.
- **Fix:** include the variant (item_key) in the line identity, or show "Replace (other variant in cart)".

### TAB-APPC-009: Disenchant Tracker "Projected" treats unpriced materials as 0 without saying so

- **Tab:** Disenchant Tracker.
- **Severity:** Low.
- **Classification:** CONFIRMED (Chromium screenshot `work/appC/pw/perf/detracker.png`).
- **Files:** `core/goldintel/disenchanting/tracker.py:276-285`, `_summary` (`unpriced` is computed); `web/app.js:1679-1680,1688,1700` (never shown).
- **Repro:** with the shard and dust quotes at "no price":
  - The KPI reads "Projected 1g 90s" (= realised only).
  - "Unsold (estimate) 0c" in the 30/60/90 and by-item tables.
  - Projected ROI −100%.
  - The Materials table says "no price".
- **Expected:** "n/a" or "partial: N unpriced" on the projected values.
- **Fix:** show `summary.unpriced` and render projected as partial or n/a when it is above 0.

### TAB-APPC-010: Tracker "Remove…" toast reports the quantity typed, not what was taken off

- **Tabs:** Flip Tracker, Craft Tracker.
- **Severity:** Low.
- **Classification:** CONFIRMED (Chromium).
- **File:** `web/app.js:1459-1460`.
- **Repro:** `work/appC/pw/interact.js` (STEP=tracker). Typing 999 on Test Ore (40 open) gave the toast "999 × Test Ore taken off the tracker". The table shows "40 *".
- **Fix:** cap the input at `r.qty` (and validate), or word the toast from the server's answer.

### TAB-APPC-011: Flip Tracker KPIs ignore same-house resales that the Realised flips table lists

- **Tab:** Flip Tracker.
- **Severity:** Low.
- **Classification:** CONFIRMED (API and code).
- **File:** `web/app.js:1494-1510` uses `d.cross` only. `core/goldintel/flipping/tracker.py:179` returns `all`, which the page never uses.
- **Repro:** `/api/flip-tracker?days=14` returns `cross.flips 0`, `all.flips 1 profit 1088`. The page shows Realised 0c and Hit rate "n/a · 0 of 0", above a table with a +10s 88c resale.
- **Fix:** add an "All flips" KPI from `d.all` (or label the table "includes resales, not in the totals").

### TAB-APPC-012: Silent row caps

- **Tabs:** Crafting, trackers.
- **Severity:** Low.
- **Classification:** CONFIRMED (code and dv2 counts).
- **Summary:** lists are cut at 500 rows (300 for one list) with no "showing N of M".
- **Files:**
  - `web/app.js:355` (`sorted.slice(0, opts.limit || 500)`);
  - `flipping/tracker.py:179` (`flips[:500]`);
  - `crafting/tracker.py` return (`batches[:300]`, `sales[:500]`).
- **Repro.** On dv2, the Crafting tab label reads "Missing prices (2300)", but the table renders 500 rows, with no note. In the scaled perf DB the Flip Tracker returns `flips: 500`, while `all.flips` counts all of them. Only the Disenchant Tracker has an "N of M" note.
- **Fix:** add a footer note when rows are truncated (table opts can pass the total).

### TAB-APPC-013: Crafting default tab says "No recipes … come from your profession windows" when every recipe is under Missing prices

- **Tab:** Crafting.
- **Severity:** Low.
- **Classification:** CONFIRMED (Chromium on dv2, `work/appC/pw/dv2/crafting.txt`).
- **File:** `web/app.js:3197`.
- **Repro:** on the realistic DB (data 6 days old) the page shows "Immediate profit (0)…Missing prices (2300)", then "No recipes in this list. Recipes come from your characters' profession windows (addon)."
- **Fix:** when the tab is empty but `incomplete` isn't, say "No priced recipes: N are missing prices (stale or unscanned): see Missing prices".

### TAB-APPC-014: Cart line priced from a stale last-seen price, but its trust badge says "no price"

- **Tab:** Cart.
- **Severity:** Low.
- **Classification:** CONFIRMED (dv2).
- **Files:** `core/goldintel/cartcheck.py:110-114` (`v = p["value"] or q.value or p["last"]`, stored with `basis` = q.basis "none", conf 0.0); `web/app.js:2795-2797`.
- **Repro:** on dv2, saving a cart line returned `price: 502, basis: 'none', conf: 0.0`. The page shows Price 5s 2c next to a "Low · age unknown · no price" badge.
- **Fix:** when the price comes from `last`, store basis `last_seen` with its age and conf.

### TAB-APPC-015: Planner "Recipe colours" problems

- **Tab:** Planner.
- **Severity:** Low.
- **Classification:** CONFIRMED (API).
- **Summary:** an override can't be removed, any recipe id is accepted, and there is no feedback.
- **Files:** `core/goldintel/api/server.py:900-912`; `web/app.js:3494-3500`.
- **Repro:**
  - `POST /api/recipes/999999999/bands {1,2,3,4}` → `{"ok": true}`.
  - Empty fields → 400 ("orange is required"), so there is no way to clear an override.
  - Setting 3275 to 1/2/3/4 changed the First Aid route to `(1,4,'Linen Bandage')…`. I restored it by hand to 1/30/45/60. A user needs the original numbers to undo.
- **Fix:** 404 for an unknown recipe. Add a "reset to database" (empty = delete override). Toast on save.

### TAB-APPC-016: Crafting Profits first load can exceed 5 s on the realistic DB

- **Tab:** Crafting.
- **Severity:** Low.
- **Classification:** POTENTIAL (measured under start-up and background load).
- **File:** `core/goldintel/services/crafting.py` (catalog evaluation of about 2,300 recipes).
- **Measurements on dv2:**
  - First run, while start-up jobs were running: `method=current` 18.7 s (house-113), `historical` 12.9 s; Chromium page load 5.2 s (house-114).
  - After a restart, once the warmer had finished: 0.3–2.3 s.
  - Each new character/method/budget combination is a cold build, and the cache is dropped on every new snapshot.
- **Fix:** include the Crafting page (default params) in the warmer's seed list. Consider building the catalog evaluation once per data version.

### TAB-APPC-017: Ledger filter inconsistencies

- **Tab:** Ledger.
- **Severity:** Low.
- **Classification:** CONFIRMED (code).
- **Files:** `core/goldintel/ledger/ledger.py:186` (`duplicates_excluded` has no character filter); `services/ledger.py:16-19` ("day" = the last 24 h, labelled "Today"); `web/app.js:3779,3792,3798`.
- **Details:**
  - The "N duplicate(s) excluded" count ignores the character picked.
  - "Today" is a rolling 24 h window.
  - The Auction sales card and the Balances table are not filtered by the character selector.
- **Fix:** filter the dup count by character, label "Last 24 h", and filter or label the sales and balances cards.

### TAB-APPC-018: Routes: Everloot failure shown as "Downloading positions from Everloot:. Everloot unavailable (<urlopen error Tunnel …>)"

- **Tab:** Routes.
- **Severity:** Low.
- **Classification:** CONFIRMED (Chromium, `work/appC/pw/perf/routes.txt`).
- **File:** `web/app.js:3603-3610`.
- **Expected:** "Everloot unreachable; retrying in an hour", without the raw exception and the dangling "…:." text.
- **Fix:** branch on `sync.state` (`waiting`/error) and show a plain message.

### TAB-APPC-019: Crafting "+ Cart" under "My acquisition costs" adds your own-cost reagents to the AH buy list at 105% of your cost

- **Tab:** Crafting.
- **Severity:** Low.
- **Classification:** HIGH CONFIDENCE (code and API).
- **File:** `web/app.js:3139-3149` (only `vendor` and `crafted_cost` are special-cased).
- **Repro:** `method=user` returns `(9000005, 300, 'user')`. "+ Cart" would add Sample Herb with `max = ceil(300×1.05) = 315` from the AH, where the cheapest listing is 415. The in-game cart then shows a line it will never fill.
- **Fix:** skip `method === "user"` reagents (you farm them), or add them priced at the AH quote.

### TAB-APPC-020: Flip and Craft Tracker "Sell at" never considers Blizzard-numbered houses

- **Tabs:** Flip Tracker, Craft Tracker.
- **Severity:** Low.
- **Classification:** POTENTIAL.
- **Files:** `core/goldintel/flipping/tracker.py:18-21,149`; `crafting/tracker.py:205` (`_faction()` reads the id suffix only).
- **Detail:** the realistic DB's only markets are `forever.us.house-NNN` (faction known only in the `market` table). For such installs every open position shows "no price elsewhere" and no expected profit, unless the addon's canonical markets have their own scans.
- **Fix:** use `repo.get_market(m).faction` (as `houseOf()` does in the page).

### TAB-APPC-021: Minor wording

- **Tabs:** Cart, Crafting, Shopping.
- **Severity:** Info.
- **Classification:** CONFIRMED.
- **Details:**
  - The Fit summary per house reads "Horde 2.95g, a vendor 2.0s" (`web/app.js:2615,2841`).
  - The crafting calculation detail lists "2 x item 9000005" instead of names (`explain` from crafting/ranking).
  - The Shopping List's "Buy" ignores what you hold (unlike the Planner and the budget plan).

---

## Hand-checked math (all matched)

- **Cart allocation, 1g, best mode** (dv2 lines; profit per unit p / pay-up-to max): Silk Cloth (p 184 / max 300) 33 units (9900), Runecloth (p 200 / max 700) 0, Linen Cloth (no profit estimate, max 50) 2 units (100) → spent 10000 ✓.
- **Cart allocation, 3g** (perf): spent 29700 (Horde 29500, vendor 200) ✓.
- **Disenchant Tracker:**
  - realised 19000 (10 shards × (2000 − 100)) ✓;
  - projected 39900 + 1710 ✓;
  - cost_sold 2,400,000 ✓ (8 fully sold events × 300000);
  - realised profit −2,381,000 / ROI −0.9921 ✓;
  - projected profit −7,441,100 ✓;
  - luck 2394 / 1995 = 1.2 ✓;
  - 30-day count 15 ✓.
- **Flip Tracker (90 days):** 9225 ✓. Open average cost 1133, expected (1570 − 1133.3) × 15 = 6550 ✓. Resale 3088 − 2000 = 1088 ✓.
- **Craft Tracker:** materials 10000, proceeds 15300, profit 9300, ROI 1.55, open expected (2746 − 1000) × 4 = 6984 ✓.
- **Crafting:** Healing Potion 2 × 415 + 15 = 845, net 1527 − 77 = 1450, profit 605, ROI 0.716 ✓. My-costs 2 × 300 + 15 = 615 ✓.
- **Shopping List:** produce 7350 + 1731 = 9081, net 8627, cost 6350 + 1166 = 7516, profit 1111 ✓.
- **Planner:**
  - Linen Bandage leg 61 crafts × 30c ✓; vendor credit 10c/craft ✓.
  - DE credit with an Enchanting character: 1.125 × 900 = 1012 (mats kept, no cut) ✓; rates labelled "typical".
- **Portfolio:** partial close of 4 @ 2000 ah → 1900 net, realised 3600 ✓; open value 1470 × 10 ✓.
- **Farming:** session net 2500 + 25480 − 1274 = 26706 ✓; zone median 42132 ✓; realised 11000 = 33000 / 3 h ✓.
- **Route:** value/visit 2.5 × 394 + 0.2 × 14 = 987.8 ✓; loop 3 spots → 2963 ✓.

## Performance (scaled perf DB: 6k mails, 1.5k disenchants, 800 crafts)

- Flip Tracker 90 d: 0.06 s.
- Craft Tracker: 0.26 s.
- Disenchant Tracker: 0.17 s (filters 0.12–0.14 s).
- On dv2, every tab of mine loaded in under 1.2 s in Chromium except Crafting (see TAB-APPC-016).
- Planner on dv2: 1.6–2.2 s.

---

## Per-tab checklist

### Crafting
- Character, Profession and Reagent valuation selects: OK.
- "My acquisition costs" option (appears only with costs, server validates "abc" → 400): OK.
- Tabs ×7 and their counts: OK. Caps: BUG (TAB-APPC-012). Empty message: BUG (TAB-APPC-013).
- Recipe detail rows: OK (ids instead of names: TAB-APPC-021).
- "not known" pill: BUG (TAB-APPC-004, scoping).
- Budget plan, swaps, max crafts, use held, include unverified: OK, apart from the plan contents (BUG TAB-APPC-004).
- Save plan & add to cart / Replace: OK.
- Saved plan card, Clear plan, Add materials to cart: OK.
- + Cart per recipe: OK; under My costs, BUG (TAB-APPC-019).
- Math: OK.
- Performance: POTENTIAL (TAB-APPC-016).
- Error box on a bad budget: OK.

### Planner
- Character, profession, from/to, Route objective, Only recipes I know (disabled without a character): OK.
- What you make:
  - none / vendor / ah (demand cap, "no demand evidence → vendor"): OK.
  - de: BUG (TAB-APPC-001).
  - best: OK.
  - DE credit with your rates: OK (typical label; "your rates" path not exercised with ≥20 disenchants of a crafted product: UNVERIFIED).
- ✕ / Put back: OK.
- Shopping list, Add to cart: OK.
- What you make card: OK.
- Recipe colours: BUG (TAB-APPC-015).
- Empty / unreachable states: OK.

### Flip Tracker
- Look-back: BUG (TAB-APPC-005).
- KPIs: BUG (TAB-APPC-011).
- Open table, Sell at: OK on canonical markets; POTENTIAL on house-NNN (TAB-APPC-020).
- Realised table: OK; cap BUG (TAB-APPC-012).
- Remove… flow: OK; toast BUG (TAB-APPC-010).
- Undo: OK.
- Removed card: OK.
- Empty state: OK.
- CSV: BUG (TAB-APPC-007).

### Craft Tracker
- Look-back and empty state: BUG (TAB-APPC-005).
- KPIs, By recipe, Unsold stock, Sales, Craft log, Remove/Undo: OK.
- CSV: BUG (TAB-APPC-007).

### Disenchant Tracker
- KPI cards: OK; projected BUG (TAB-APPC-009).
- 30/60/90 table: OK.
- By item: OK.
- Materials (trust badge): OK.
- Outcome rates vs typical: OK.
- My disenchant rates panel: OK.
- Log (500 cap with note): OK.
- Filters (days, character list kept while filtered, cost basis, search across items/log/materials): OK.
- Filtered empty state: OK.
- CSV: BUG (TAB-APPC-007).

### Ledger
- KPIs: OK; "Today" label BUG (TAB-APPC-017).
- Charts, category bars, Balances: OK; filter BUG (TAB-APPC-017).
- Recent transactions: OK.
- Manual adjustment: validation OK; sign BUG and no delete (TAB-APPC-006).
- Sales card: BUG (TAB-APPC-017).

### Portfolio
- KPIs, Open/Closed tables, Add (validation messages), Close…/partial close math, Remove: OK.
- Trust badges: OK.

### Farming
- Tabs ×7, rankings math, sessions table and details: OK.
- Empty states: OK.

### Routes
- Character → level range, filters, map select, search: OK.
- Plan route (math, errors 400 → error box): OK.
- Show in game / Stop showing: OK.
- Sync now (re-enable after failure not checked): UNVERIFIED.
- Everloot note: BUG (TAB-APPC-018).

### Cart
- **Fit to my capital:**
  - toggle, modes (best/prop hand-checked), house, amount (bad input → toast; −5g → 400): OK.
  - Apply to cart: BUG (TAB-APPC-002).
  - Restore: OK.
  - Qty "N of M" display: OK.
- **Re-check:** OK; trust wording BUG (TAB-APPC-014).
- **Send to game** (seen/base_rev merge, fit snapshot → q/q0 in the data file, /reload message): OK when the folder is found; BUG when it isn't (TAB-APPC-003).
- **Clear all:** OK (code).
- **Variant keys:** BUG (TAB-APPC-008).
- **"Where to buy" summary:** OK.
- **Per-group remove, ✕, unsaved-retry banner:** OK (code).
- **CSV:** BUG (TAB-APPC-007).
- **In-game behaviour of q=0 lines:** UNVERIFIED (real client).

### Shopping List
- Recipe picker, Add, Times, Remove, Clear, Craft-materials toggle: OK.
- Saved list from the app (GB-018 fix holds): OK.
- Failed save toast: OK (code).
- Unknown recipes note: OK.
- Pricing math: OK.
- Holdings: Info (TAB-APPC-021).

---

## Counts

| Severity | Count |
|---|---|
| Critical | 0 |
| High | 1 |
| Medium | 5 |
| Low | 14 |
| Info | 1 |
| **Total** | **21** |

By classification:
- CONFIRMED: 18
- HIGH CONFIDENCE: 1 (TAB-APPC-019)
- POTENTIAL: 2 (TAB-APPC-016, TAB-APPC-020)
- UNVERIFIED (checklist items): 3

GB cross-references:
- TAB-APPC-004 shows that GB-176 (FIXED) is incomplete for the crafting `known` flag and the budget-plan pool.
- TAB-APPC-001 re-opens the ENG-011 "every unit sells" assumption through the `de` fallback.

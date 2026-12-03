# appB — Companion dashboard tab audit (read-only)

Target: snapshot `src/` (main 2f28d50, v0.14.1). No file under `src/` was changed. Server on port 8972 only.

Tabs in scope: Flipping (flips), Neutral ⇄ Faction (cross), Swing Trades, Vendor Flips, Disenchanting (finder),
Profession Shuffles, Upgrades for you, Posting & Sniper Rules, My Auctions, Inventory Health (stockhealth),
My Items, Signal Scorecard. That includes their + Cart buttons and cross-page consistency (flips vs item page vs cart).

## How it was tested

| What | Where / how |
|---|---|
| Sample DB (small, has every table) | `tools/make_sample_db.py` → `work/appB/sample/sample.db` (kept: the Python repro scripts copy it) |
| Realistic multi-week DB | `tools/make_perf_db.py perf.db --days 22 --listings 4000` (46 days of daily prices, 3 houses). Seeded with 5 own auctions and 4 BUY signals to exercise My Auctions and the Scorecard. Deleted at the end. |
| Real data (big) | One copy of `/tmp/dv2.db` (1.5 GB, 2 days, Blizzard-numbered houses), used for cold-load timings. Deleted when done. |
| API | Signed-in requests with the Bearer key: `work/appB/scripts/gi.sh` |
| JS harness | `tools/web_test/load_app.js`; my tests are in `work/appB/js/t_appb.js`, output in `t_appb.out`. FAIL = bug reproduced. The 4 stock suites pass: 40/40, 8/8, 6/6, 3/3. |
| Browser | `tools/ui_smoke.js` on the perf DB: all routes OK, every trust check passes, no console errors except favicon. My Playwright walks are `work/appB/pw/ui_appb.py` and `ui_cross.py`: strategy saved and restored, cross capital plan, + Cart, My Auctions filters, swing horizon. |
| Python repros | `work/appB/scripts/r_*.py`, each with a `.out` next to it. They copy the sample DB to a temp dir and call the real `Services` code. |

A note on the realistic DBs: they're thin for some tabs. The perf DB's latest horde snapshot holds only the 8 sample items, so 393 of 400 flip candidates say "no current price". The dv2 copy is 6 days old, so every current-price gate is closed. Vendor flips, the disenchant finder and upgrades therefore show their empty states on both. Their checklist lines say which checks were done on code only.

Known items I checked and did not re-report: GB-036 (variant → base id: fixed, but see TAB-APPB-008 for a follow-on), GB-117, GB-122 (strategy saved and restored: verified in the browser), GB-171 (the scorecard with a no-data signal renders: verified), GB-174 (finder and others now state "deposits not included"), GB-176 (My Items scoped; Inventory Health isn't, see TAB-APPB-015), GB-181.

---

## Findings

### TAB-APPB-001 — Flipping: resale anchored at the 30-day median while the app's own sell quote is lower (falling market); the row can lose money at the app's own resale price
- Tab: Flipping (also feeds the capital planner, deal alerts and the in-game Deals tab)
- Severity: **Medium** · CONFIRMED (repro)
- Location: `core/goldintel/flipping/engine.py:161-166` (falls back from the median only when `trends["30d"] < -0.15`)
- Repro: `work/appB/scripts/r_flips_numbers.py` (output in `r_flips_numbers.out`)
  ```
  balanced: item 9000003 strategy min_roi 20% row roi 15.6% | buy avg 15.0c, resale 20c (30-day median) vs sell quote 15c (live, flags ['falling']) -> profit at the sell quote -14c vs shown 42c
  aggressive: ... buy avg 15.6c, resale 20c (30-day median) vs sell quote 15c ... -> profit at the sell quote -59c vs shown 72c
  ```
  The same item on the perf DB API: Flipping resale 20c, ROI 12%. The item page `/api/items/9000003` shows sell_quote 15c (live), and the row's own `sell_quote` field also says 15c.
- Expected: the resale estimate on Flipping matches the shared sell quote (GI-002 rule: when the item is flagged "falling", the median overstates what it sells for), or the row is dropped. GB-028 fixed the same rule for Farming Routes.
- Actual: the median (20c) is used because the 30-day trend isn't below −15%. The row says profit 42c / 72c; at the app's own sell quote it loses 14c / 59c. The badge does show "falling market".
- Fix: resale = min(30-day median, the trust model's sell quote) whenever the sell quote carries `falling` or `diverging`. Re-check ROI against the strategy after that.

### TAB-APPB-002 — Flipping: rows shown under the strategy's own minimum ROI
- Tab: Flipping
- Severity: Low · CONFIRMED (repro)
- Location: `core/goldintel/flipping/engine.py:166` (min ROI only sets buy_below), `:203-224` (impact taken off later; only `profit <= 0` rejects)
- Repro: `r_flips_numbers.py`, line 1: balanced (min ROI 20%) shows a row at **15.6%**. The sample server API gave the same (`/api/flips?...strategy=balanced` → roi 0.1556, impact 8.6%).
- Expected: a strategy row meets its stated minimum return. Conservative says "30%+ ROI after fees".
- Actual: the market-impact discount and the sell-through adjustment are taken off after the gate, so a row can sit anywhere above 0%.
- Fix: after impact and sell-through, drop rows (or cut their quantity) with `roi < strategy.min_roi`.

### TAB-APPB-003 — Capital allocation (Flipping page) spends gold on rows the Scorecard demoted
- Tab: Flipping → Capital allocation (POST `/api/capital-plan`)
- Severity: **Medium** · CONFIRMED (repro, demotion injected)
- Location: `core/goldintel/services/flips.py:706-715` (the `FlipOpportunity` fields drop `demoted`); `flipping/engine.py:357` (`allocate` doesn't filter)
- Repro: `work/appB/scripts/r_capital_plan_demoted.py` (output in `.out`):
  ```
  flips rows: [('9000003', True)]                      <- demoted, hidden on the page by default
  capital plan allocations: [('9000003', 45, 700)]    <- gold allocated to it
  capital rank rows (excludes demoted): [] | 1 row(s) from rules the Scorecard demoted left out
  ```
- Expected: the planner skips demoted rows like the table and Rank by gold per day do. The Scorecard says they are "ranked last and hidden on the Flipping page".
- Actual: the planner allocates to rules that lost money after fees. The row isn't even visible in the table above it.
- Fix: in `capital_plan`, drop `o.get("demoted")` rows, or apply the page's demoted toggle.

### TAB-APPB-004 — Flipping: "Why items were skipped" doesn't group; each price is its own reason
- Tab: Flipping
- Severity: Low · CONFIRMED (repro)
- Location: `core/goldintel/services/flips.py:362` (the regex strips only "(have…)/(cheapest…)", not the price in "no listings at or below 124c")
- Repro: `r_flips_numbers.out`. The card shows 6 lines, `no listings at or below 124c` … `423c`, each "1 item". It only has room for the top 6 (`most_common(6)`), so on real data the main reasons are crowded out.
- Fix: normalise "no listings at or below Nc" (and the other numeric reasons) to one text before counting.

### TAB-APPB-005 — Neutral ⇄ Faction "Plan from: My cart": variant items and the other faction's lines are reported as "Not in today's flips"
- Tab: Neutral ⇄ Faction (spending plan)
- Severity: **Medium** · CONFIRMED (repro)
- Location: `core/goldintel/services/crossah.py:227-233`: the cart is keyed by `str(c["id"])` (the base id the page stores, GB-036) but looked up by `o["item_key"]` (a variant key such as `9974|bz:12760;`). Cart lines aren't filtered to this market's pair.
- Repro: `work/appB/scripts/r_cross_cart_variant.py` (output in `.out`):
  ```
  row '9974': plan_cart={'items': 1, 'used': 1, 'missing': []} plan rows=1
  row '9974|bz:12760;': plan_cart={'items': 1, 'used': 0, 'missing': [{'item_key': '9974', ...}]} plan rows=0
  horde page, alliance cart line: {'items': 1, 'used': 0, 'missing': [{... 'direction': 'neutral -> alliance' ...}]}
  ```
  On real data (dv2), 143,160 of 149,043 item keys priced in the last 30 days are variant keys.
- Expected: a line added with + Cart is planned. Lines for another house pair are left out quietly, not called "no longer profitable".
- Actual: the plan spends nothing on it. The page says "Not in today's flips (the price moved, it sold out, or it's no longer profitable after the cut)".
- Fix: match on `split_item_key(item_key)[0]` (or store the full key on the line), and skip cart lines whose from/to aren't this pair's houses.

### TAB-APPB-006 — Neutral ⇄ Faction + Cart: the price limit is always Buy ≤ because the API drops `tiers`
- Tab: Neutral ⇄ Faction (main table + Cart)
- Severity: Low · CONFIRMED (repro + browser)
- Location: `core/goldintel/services/crossah.py:264-265` (`o.pop("tiers")` before answering) vs `web/app.js:2454-2457` (cartButton caps max at ceil(dearest planned listing × 1.05) "never the break-even")
- Repro: `work/appB/scripts/r_cross_cart_limit.sh` (output in `.out`): `tiers in response: False | cart max sent = buy_below 498913 | planned unit 451320 | intended limit 473886`. In the browser (`pw/ui_cross.py`), the line stored was `["cross",9000009,1,498913,"horde","neutral",451320,…]`.
- Expected: the limit is about 5% over what the plan buys at.
- Actual: in game, Buy may pay up to Buy ≤ (10.5% above the planned price here). The page's capping code is dead.
- Fix: keep a slim `tiers` (or the dearest planned unit) in each opportunity row.

### TAB-APPB-007 — Neutral ⇄ Faction → Cart: the cart's expected profit is the pre-sell-through number
- Tab: Neutral ⇄ Faction → Cart (cross-page consistency)
- Severity: Low · CONFIRMED (repro)
- Location: `web/app.js:2791` (`profit: o.profit_per_unit`); `core/goldintel/services/crossah.py:190-202` (`profit` is adjusted for sell-through and deposits, `profit_per_unit` isn't)
- Repro: `/api/cross-ah` on the perf DB: `9000009 units 1 profit 94924 ppu*units 94973 … sell_through lost 49`. The page shows 9g 49s 24c; the cart line shows 9g 49s 73c. Flipping uses `expected_net_profit / units` (the adjusted value), so the two pages put different numbers in the cart.
- Fix: send `profit: o.profit / o.units` from the page, or update `profit_per_unit` server-side after `apply_deposit_risk`.

### TAB-APPB-008 — + Cart: two variant rows of one item share one cart line (adding one marks both "In cart"; the other's click removes it)
- Tabs: Flipping, Neutral ⇄ Faction, Disenchanting (rows are per item_key, and the cart id is the base id)
- Severity: **Medium** · CONFIRMED (JS harness)
- Location: `web/app.js:2643` (`Cart.same` matches group/id/from/to/why), `:2347`, `:2458`, `:4414` (id = baseId(item_key) or item_id)
- Repro: `work/appB/js/t_appb.js` test "+ Cart: two variant rows…" (output in `t_appb.out`):
  ```
  after + Cart on variant A: A = ✓ In cart | B = ✓ In cart | lines: [[9974,3,500]]
  after clicking B:           A = + Cart | B = + Cart | lines: []
  ```
- Expected: each row's own quantity and price limit go to the cart, or the page says that both variants share one line.
- Actual: variant B can't be added. Its button shows "✓ In cart" with A's q/max, and clicking it removes A. On real data most item keys are variants (see 005).
- Fix: put the variant (or the full item_key) in `Cart.same`, e.g. via `why` or a new `key` field. The in-game buy filter then needs the variant too (in-client check).

### TAB-APPB-009 — My Auctions: variant-key auctions are never compared with the market and show "cheapest"; an unknown cheapest also shows "cheapest"
- Tab: My Auctions
- Severity: **Medium** · CONFIRMED (repro + browser)
- Location: `core/goldintel/services/auctions.py:92` (`analyse_item(..., str(iid))`, which uses the base key only); `web/app.js:4362` (the Status falls through to "cheapest" when `undercut` is false, even when `cheapest` is null)
- Repro: `work/appB/scripts/r_myauctions_variant.py` (output in `.out`). A 5s listing of `9000004|sfx:1203` exists; my auction is at 999g:
  ```
  {'item_id': 9000004, 'unit': 9999999, 'cheapest': None, 'undercut': False, ...}
  ```
  In the browser (perf DB, seeded): the row "9000004 … 9,999g 0s · Cheapest now n/a · Status **cheapest**".
- Expected: suffix/variant gear is compared with its own variant's listings. With no market data, the Status says "unknown", not "cheapest".
- Actual: gear auctions (most of a real house, see 005) never show undercut. The undercut count and the in-app "Undercut only" filter miss them.
- Fix: carry the auction's item_key/variant from the addon (or compare with all keys of the item id). Render a neutral "no market data" pill when `cheapest == null`.

### TAB-APPB-010 — My Auctions: ended and sold rows still show live estimates
- Tab: My Auctions
- Severity: Low · CONFIRMED (browser, seeded perf DB)
- Location: `core/goldintel/services/auctions.py:102-130` (cheapest, units_ahead and days_to_sell are computed for every state)
- Repro: the `pw/ui_appb.py` dump: the ended row "Test Bar … ended · Units cheaper 0 · Pays 61s 75c **EST** · Days to sell 0.8"; the sold row "Sample Vial … sold · Days to sell 1.5".
- Expected: only active auctions get "Cheapest now / Units cheaper / Days to sell". Ended rows show no "Pays (est.)". There's also no "Ended" option in Show.
- Fix: null those fields when `state != "active"`, and add `["ended","Ended"]` to the Show select.

### TAB-APPB-011 — Posting rules editor: Save rules wipes copper rules (min_c/normal_c/max_c) and per-type/per-item craft_floor; a copper-only item rule is deleted
- Tab: Posting & Sniper Rules
- Severity: **Medium** · CONFIRMED (JS harness)
- Location: `web/app.js:1996-2005` (`read()` rebuilds a rule only from the editor's fields; `craft_floor` only for the default). `posting.py:37` and `Selling.lua:186` support `*_c`.
- Repro: `work/appB/js/t_appb.js` test "posting: …" (output in `t_appb.out`):
  ```
  loaded items: {"2589":{"min_c":120,"normal_c":200,"keep":5},"2592":{"max_c":5000}} class 7: {"7":{"craft_floor":false}}
  POSTed items: {"2589":{"keep":5}} class 7: {}
  ```
  Item 2592's rule is gone. Trade goods' "craft floor off" is gone. Pressing Save without editing anything is enough.
- Expected: fields the editor doesn't show are kept (round-trip).
- Actual: they are silently dropped on any save, and the game then posts by % again.
- Fix: start `read()` from a copy of the loaded rule and overwrite only the fields the editor owns. Alternatively, show the copper fields and craft_floor.

### TAB-APPB-012 — Posting rules: an item or type rule can't override "never post" back to off
- Tab: Posting & Sniper Rules
- Severity: Low · CONFIRMED (code)
- Location: `web/app.js:2002` (only `hold: true` is written; an unchecked box = inherit)
- Expected: an item rule can say "post this one" under a held type (e.g. hold all Recipes except one).
- Actual: unchecked always inherits. The default's hold can only be turned off at the default.
- Fix: make hold a tri-state (same / on / off) like Ignore expiring.

### TAB-APPB-013 — Swing Trades: "Beat naive by" sorts the wrong way
- Tab: Swing Trades
- Severity: Low · CONFIRMED (JS harness)
- Location: `web/app.js:1429` (sortVal = skill, display = 1 − skill)
- Repro: `t_appb.js` test "swing…": after one click (descending): `10%, 40%, 70%`.
- Fix: `sortVal: (r) => 1 - r.backtest.skill`.

### TAB-APPB-014 — Shuffles + Cart and Neutral ⇄ Faction "Add whole plan to cart" say "Added N items" when the cart refused them
- Tabs: Profession Shuffles, Neutral ⇄ Faction
- Severity: Low · CONFIRMED (JS harness)
- Location: `web/app.js:4146`, `web/app.js:2552` (the success toast is unconditional and replaces `Cart.put`'s refusal toast)
- Repro: `t_appb.js` test "shuffles…", on a numbered house before the status is loaded (houseOf = null): `cart lines: 0 | saves: 0 | toast: Added 1 item for 100 Iron Ore`.
- Expected: the refusal ("can't tell which house…") stays, or the toast counts what was stored.
- Fix: use the count of accepted lines and the `save()` result (`Cart.addMany` already knows `n`).

### TAB-APPB-015 — Inventory Health: counts every character at any house; values and shares differ from My Items
- Tab: Inventory Health (vs My Items)
- Severity: Low · CONFIRMED (repro)
- Location: `core/goldintel/inventory_health.py:26-38, 82` (`_stock` is not scoped like `my_items` after GB-176); `:21` (fixed 25% share vs the measured share elsewhere); `:41-55` (latest daily value vs the live market value on My Items)
- Repro: `work/appB/scripts/r_stockhealth_scope.py`: an Alliance alt's 500 Sample Herb appear on the Horde house: `My Items (horde): [(9000001, 40)] total 25480`, `Inventory Health (horde): [(9000005, 500, True), (9000001, 40, True)] value 232060`. Test Ore is 637 each on My Items and 614 on Inventory Health (sample server).
- Fix: filter `_stock` by `svc.characters_at(market_id)`, use `demand.share()`, and say which price each page uses.

### TAB-APPB-016 — Item page "At every house" flip sells at the median, above the other house's current lowest listing (≠ Neutral ⇄ Faction)
- Tab: item page vs Neutral ⇄ Faction (cross-page consistency)
- Severity: Low · CONFIRMED (repro, sample DB)
- Location: `core/goldintel/services/items.py:170-181`
- Repro: `/api/items/9000005?market=forever.us.pvp.neutral` → horde row `current_min 415, median_30d 445, flip_profit 221` (445×0.95−202). Neutral ⇄ Faction for the same flip: sell 415, profit 157/unit after impact, 192 without.
- Expected: the same rule as the cross page (lower of the current lowest listing and the median).
- Fix: `sell = min(med_ok, a.current_min)` when live.

### TAB-APPB-017 — Vendor Flips: a stale full scan reads as "Nothing listed below vendor price"
- Tab: Vendor Flips
- Severity: Low · CONFIRMED (code)
- Location: `core/goldintel/services/flips.py:659, 697` (sends `scan_stale` / `ah_to_vendor_note`); `web/app.js:4248, 4259` never read them
- Expected: "your latest full scan is N h old (over 12 h): scan again".
- Actual: the AH → vendor table isn't computed, but the empty state says nothing is listed below vendor price.
- Fix: render `d.ah_to_vendor_note` as the empty text when `d.scan_stale`.

### TAB-APPB-018 — Money inputs: an unreadable amount silently means "no filter"
- Tabs: Flipping (Min profit), Neutral ⇄ Faction (Min profit), Upgrades (Max price)
- Severity: Low · CONFIRMED (code + browser)
- Location: `web/app.js:3019-3026` (`parseMoney` returns 0 for "1,5g", "-5g", "5 gold"); used at `:2313`, `:2483`, `:4493`
- Repro: Playwright `pw/ui_appb.py` typed "1,5g" into Min profit, pressed Apply, and every row stayed. The Cross capital field and the cart Fit amount warn; these three don't.
- Fix: the same check as the capital field: when `s.trim() && !parseMoney(s)`, show "Couldn't read …" and don't apply.

### TAB-APPB-019 — Vendor Flips AH → vendor + Cart: the price limit is rounded to whole copper and can fall under the listing's exact unit price
- Tab: Vendor Flips
- Severity: Low · POTENTIAL (in-game compare UNVERIFIED)
- Location: `core/goldintel/services/flips.py:670, 687` (`max_unit` can be fractional, GI-065 exact unit); `web/app.js:4258` → `Cart.put` uses `Math.round(e.max)` (`:2728`)
- Expected: limit = ceil(max_unit).
- Actual: e.g. 12.4 → 12, so a 124c stack of 10 is over the limit. Whether the game skips it depends on the addon's per-unit compare (needs the real client).
- Fix: `Math.ceil` for max in `Cart.put`, or send `ceil` from the page.

### TAB-APPB-020 — Flipping: first load per house on a real 1.5 GB database takes 8–13 s
- Tab: Flipping (Capital rank and alerts share the evaluation)
- Severity: Low · CONFIRMED (timing)
- Repro: dv2 copy, cold, signed-in curl: `/api/flips?market=forever.us.house-114…` **13.5 s** (with the background pre-build running), house-110 **8.1 s**, house-123 4.1 s, house-120 1.8 s. Other strategies after that: 0.03–0.34 s (shared analysis). On the perf DB every tab of mine loads in under 1.7 s cold.
- Note: dv2 is 6 days old, so all 400 items stop at "no current price". With fresh data more work runs per item, so real loads are probably no faster.
- Fix: pre-build `/api/flips` for the selected market in the warmer, or prefetch the 400 analyses in bulk (as GB-048 did for listings).

### TAB-APPB-021 — Tables show 500 rows at most, with no "showing 500 of N"
- Tabs: Neutral ⇄ Faction (up to 2,000 items × 2 directions), any long table
- Severity: Info · POTENTIAL
- Location: `web/app.js:355`
- Actual: the note above says "N pass your filters", but rows past 500 (in the current sort) aren't shown. CSV export does include them.
- Fix: add a "showing 500 of N" footer.

---

## Per-tab checklist

**Flipping**
- Strategy select: OK. It saves `flip_strategy` (POST /api/settings) and is restored after reload (browser, GB-122).
- Strategy description: OK.
- Min profit: BUG 018.
- Min ROI %, Max risk, Min confidence filters: OK (code).
- Short history checkbox: saves; revert on failure OK (code).
- Apply: OK.
- Demoted note / "show them": OK (code).
- Why items were skipped: BUG 004.
- Columns:
  - Buy ≤, Units, Cost, AH cut: OK.
  - Resale/unit: BUG 001.
  - Net profit / ROI: BUG 001, 002.
  - Impact*, Deposit*: OK (values traced).
  - Days to sell: OK.
- Trust badges: OK (ui_smoke).
- You realised: OK.
- + Cart: per unit = cost/units, profit/unit, house refused when unknown: OK. Variant keys: BUG 008.
- Rank by gold per day: OK (excludes demoted).
- Capital allocation: BUG 003.
- Empty state: OK.
- Performance: BUG 020.

**Neutral ⇄ Faction**
- Direction, Min profit, Min ROI, Demand, Items (quest) filters: OK. Min profit text: BUG 018.
- Capital + "All my gold": OK.
- Max per item %: OK.
- Plan from: cart BUG 005; all OK.
- Auto re-plan after + Cart: OK (browser).
- Spending plan:
  - KPIs: OK.
  - "check" ROI warning: OK.
  - Set cart to this plan: OK (code).
  - Add whole plan: BUG 014.
- Columns:
  - Units / limited_by: OK.
  - Cost, Sell at, AH cut, Profit, Impact, Deposit: OK (values traced).
  - ROI: OK.
  - Demand both sides: OK.
  - Buy/Sell data age: OK.
- Trust: OK.
- + Cart: price limit BUG 006; profit BUG 007; variants BUG 008.
- No-pair / no-neutral-scan states: OK (dv2: the "ruleset isn't known" text).
- Row cap: 021.

**Swing Trades**
- Hold-for select (1–7 days): OK (browser).
- History banner, short and ready-on dates: OK (harness + API: house_days 46, short false).
- Funnel: OK (perf DB: 2508 → 150 → … → 0).
- Near misses: OK.
- Accuracy cards: OK.
- Table sort "Beat naive by": BUG 013.
- + Cart: avg cost, profit/unit: OK (code).
- Empty states: OK.

**Vendor Flips**
- Both tables render; empty states: OK.
- Stale scan state: BUG 017.
- AH → vendor limit rounding: 019 (POTENTIAL).
- Vendor → AH + Cart (from vendor, to house): OK (code).
- Numbers per unit vs stack (exact unit, GI-065): OK (code).
- With data: UNVERIFIED (no qualifying rows in either DB).

**Disenchanting (finder)**
- Min ROI, Show (kind), Enchanting skill, Refresh: OK (code + empty state).
- Uses `de_outcome` and the rated table (your rates / blended / typical), value before the cut × (1 − cut) once: OK. Same function and sell quote as the item page and My Items.
- "Deposits not included" note: OK (GB-174 as fixed).
- Vendor-it pill: OK.
- + Cart: per-unit price and profit_each: OK. Variants: BUG 008.
- Rows with data: UNVERIFIED (no full scan of DE-able gear within 12 h in the test DBs).

**Profession Shuffles**
- Recipes of, Up to, Min ROI, Batch, Include disenchanting, Demand, Multi-step only: OK (browser + API).
- Profit per run / batch, Deposit*: OK (values traced).
- Row detail tree and shopping text: OK.
- + Cart (lines per input, profit on the main input): OK. Toast: BUG 014.

**Upgrades for you**
- Character, House, Slot, Max price, Below typical, Neutral, Levels, Refresh: OK (API, no gear data). Max price text: BUG 018.
- Weights save/reset: OK (code).
- Rows, + Cart and trust: UNVERIFIED (no character gear or item stats in the test DBs). GB-169 stays as an in-client check.

**Posting & Sniper Rules**
- Default / type / item editors, usual price (median vs resale), duration labels: OK.
- Save rules: BUG 011.
- Hold override: BUG 012.
- Add item picker, Remove: OK (code).
- Sniper settings save; an invalid amount gives a server message: OK.

**My Auctions**
- Character and Show filters: OK (browser: undercut 1, active 3, sold 1).
- Commodity / no-unit price resolution: OK (seeded row: 40 × 1s 90c read per unit).
- Undercut against other sellers: OK for base items. Variant items and unknown cheapest: BUG 009.
- Ended/sold rows: BUG 010.
- KPIs (would pay, mailbox, expected profit, deposit): OK.
- Empty state: OK.

**Inventory Health**
- Cards, Return per strategy, Aged stock, Days of cover (200-row limit): OK on render.
- Scope, share and valuation: BUG 015.

**My Items**
- Totals, 7-day change, sell-where verdict (auction / vendor / disenchant with Classic fallback, GB-178), days to sell, trust: OK.
- Valuation vs Inventory Health: see 015.

**Signal Scorecard**
- Win / loss / pending / no-data rows (seeded): OK. Hit rate 1/1, median return 35.7%.
- GB-171: not regressed.
- Rules v2 card: primary / recorded / replay tables: OK.
- Demoted list: OK.
- Empty states: OK.

**Cross-page consistency**
- Flips → cart, per-unit price and profit: OK.
- Cross → cart profit: BUG 007.
- Flips resale vs item page sell quote: BUG 001.
- Item page per-house flip vs cross page: BUG 016.
- My Items vs Inventory Health: BUG 015.
- Disenchant value, finder vs item page: OK (same `de_outcome` and sell quote).

## Counts

| Severity | Count | IDs |
|---|---|---|
| Critical | 0 | |
| High | 0 | |
| Medium | 6 | 001, 003, 005, 008, 009, 011 |
| Low | 14 | 002, 004, 006, 007, 010, 012, 013, 014, 015, 016, 017, 018, 019, 020 |
| Info | 1 | 021 |
| **Total** | **21** | CONFIRMED 19 (repro, harness or browser: 15; code: 3; timing: 1) · POTENTIAL 2 (019, 021) |

Artifacts: `work/appB/scripts/` (r_*.py, `.out`, gi.sh), `work/appB/js/t_appb.js` and `t_appb.out`, `work/appB/pw/` (ui_appb.py, ui_cross.py, screenshots), `work/appB/smoke/` (ui_smoke screenshots).

# gameA: in-game pages audit (Gold Intel 0.14.1, snapshot 2f28d50)

Auditor: gameA (read-only). Scope: Shell.lua pages, AHPanel.lua, UI.lua, Style.lua, Tabs.lua (shared widgets), Press.lua,
Selling.lua, Sniper.lua, Scanner.lua, CartFit.lua. Pages: Home, Buy, Cart, Sell, My auctions, Snipe, Scan, plus the action
bar, badges and header, window resize/scale/dock, row tooltips and the AH "Suggested price" helper.

## Method

- Realistic data. `tools/make_perf_db.py work/gameA/perf.db --days 3` built a DB with 3 houses and about 1.2 M rows.
  `work/gameA/mkdata.py` then stored a 24-line cart in it (lines at neutral, horde, alliance and vendor; one capital-split
  `q0`; `cart.bought`; reserve 50g) and wrote `work/gameA/GoldIntelData.lua` (230 KB) with the app's own
  `datafile.build` + `datafile.render`. The DB was deleted afterwards.
- The real addon was loaded in the mock client in TOC order, with that data file in place of the placeholder. The harness
  is `work/gameA/run.py` + `work/gameA/h/boot.lua`, on Lua 5.4 with the repo's 5.1 emulation.
- `h/boot.lua` adds an extra client-strict layer on top of the mock:
  - `SetPoint`: anchor names checked, no self-anchor, no 1-level anchor loops, no NaN or inf offsets;
  - `SetWidth`, `SetHeight` and `SetSize`: no nil, NaN or inf;
  - `SetTextColor` and `SetColorTexture`: numbers only;
  - `SetTexture`: a string, a number or nil;
  - `SetScale`: must be > 0;
  - any use of `SetFormattedText` is flagged;
  - `EditBox:SetText` fires `OnTextChanged`, as the client does.
- Every control was driven by scripts in `work/gameA/h/*.lua`, with each output saved in `work/gameA/out/*.txt`.
  Error checks after each step: `GoldIntelDB.errors` (the window's pcall-logged errors), uncaught Lua errors and
  strict-layer hits. AH requests were counted from `MOCK.calls`.
- The baseline suite `python3 -B tools/luarun.py` passes: 414 passed, 0 failed.

**Lua errors found: none.** Every page, sub-list, chip, row click, right-click menu, tooltip (39 rows), slash command
(20 variants) and window operation ran with 0 logged errors and 0 strict-layer hits. This held with the realistic data
file, with no data file, and with the AH open and closed.

**One press = one AH request: OK on every in-game action tested.** That covers row click, Search next, Buy, Confirm buy,
Post next (search press, then post press), Skip (0 requests), Read my auctions, Check next, Cancel next, Start sniper,
Next page, Take top hit, Start full scan (a second press while waiting sends 0), each Quick scan press, and a click on a
cart line at another house (0 requests).

## Findings

### TAB-GAMEA-001: At the Neutral AH, Home "best deals" and the Cart page's shopping list use your faction house's prices; a click sets a buy target at the wrong house's price
- Tab: Home (deals list); Cart (Shopping list section); Quick scan / Search next list
- Severity: Medium
- Classification: CONFIRMED (repro)
- Where:
  - `addon/GoldIntel/UI.lua:127-136`: `D.market(D.playerKind())`, and the click runs `ns.ah.search(d.id, d.b, d.u)` at the AH you stand at.
  - `addon/GoldIntel/AHPanel.lua:953-962`: the Shopping rows come from `hm.shopping` (the home market) with `max = s.max`.
  - `addon/GoldIntel/AHPanel.lua:533`: `quickList` takes `home.shopping`.
  - The app writes one shopping list per market (`core/goldintel/companion/datafile.py:449-451`, `shopping_for(svc, m)` inside the per-market loop).
- Repro: `python3 -B work/gameA/run.py work/gameA/h/home.lua work/gameA/h/fx_home.lua` (output in `out/home.txt`). Fixture: a Horde deal for Linen Cloth (buy ≤ 4s, +15s), Neutral value 1s50c, standing at the Gadgetzan AH.
  ```
  current house: neutral
  Buy > Deals rows here: 0   empty: No deals in the latest data...
  Home 'BEST DEALS AT YOUR AUCTION HOUSE' row: Linen Cloth | buy <= 4s   +15s
  search sent: SendSearchQuery 2589  target max 400  want 20
  Buy bar: Buy | Linen Cloth: 50 at or under 4s (1g 20s) · cheapest 1s 40c
  buyPlan: 20 units, 4800c
  ```
- Expected: at the Neutral AH, Home shows the Neutral house's deals (as Buy > Deals does) or labels them as the faction
  house's. A click never sets a buy limit taken from another house. The Cart page's "Shopping list" and Quick scan use
  `D.market(here).shopping`.
- Actual: Home shows the Horde deal under "BEST DEALS AT YOUR AUCTION HOUSE". The click makes Buy offer 20 units at up to
  4s at an AH where the item is worth 1s50c. Buy > Deals at the same AH shows no deals.
- Fix: use `D.market(D.currentKind())` for the Home deals list and for the Shopping list rows and the Quick-scan list, or
  refuse the click with a "faction-house deal" message, as the cart already does with `A.refuseElsewhere`.

### TAB-GAMEA-002: The AH "Suggested price" helper disagrees with the Sell page and Post next: it falls back to the app's stale lowest-listed price even after a fresh search found nobody else
- Tab: Sell / AH panel (posting helper beside Blizzard's sell frame)
- Severity: Medium
- Classification: CONFIRMED (repro)
- Where: `addon/GoldIntel/AHPanel.lua:641`
  ```lua
  if lowest == nil and not (ns.ignoredShort and ns.ignoredShort(itemID)) then lowest = A.others[itemID] or (e.minLive and e.min) or e.min end
  ```
  The Sell rows and `ns.postNext` use `ns.postLowest` only (`Selling.lua:255-256`).
- Repro: `python3 -B work/gameA/run.py work/gameA/h/helper.lua work/gameA/GoldIntelData.lua` (output in `out/helper.txt`). The item is from the generated data file, with mv 1470, min 1442, med 1648.
  ```
  Sell page row: post 16s 48c ? | nobody else lists it: your normal price ...
  AH 'Suggested price' helper: 1442 matches the cheapest listing (14s 42c)
  Post next after the search: SendSearchQuery 9000002; PostCommodity 0,1 2 5 1648
  helper after the search: 1442
  ```
- Expected: the helper's price ("Use price" fills it in) matches what the Sell page shows and Post next posts for the
  same item. After a search shows no other seller, nobody's old listing is matched.
- Actual: the helper says "matches the cheapest listing (14s 42c)" while the Sell page and Post next use 16s 48c. It
  keeps saying so after a live search found no listing, because `A.others[id]` is nil and the code falls through to the
  app's `e.min`. With "Use price" you would post about 12% lower than your own rules say.
- Fix: use `ns.postLowest(itemID)` alone, as `sellPrice` does, or use `e.min` only when the item has not been searched or
  scanned this visit (`ns.priceAge(itemID) == nil`).

### TAB-GAMEA-003: The "Price 1c under the cheapest listing" option does nothing whenever the app's data file is loaded
- Tab: Sell (undercut setting; Options)
- Severity: Medium (a setting that silently does nothing)
- Classification: CONFIRMED (code + repro)
- Where:
  - `addon/GoldIntel/Selling.lua:36-38`: `if GoldIntelDB.settings.undercut1c then r.mode = "undercut" end`, then `merge(P.d)`.
  - `core/goldintel/posting.py:103-106`: `for_addon` always writes `d` = the full default rule, including `mode = "match"`, even when you never set posting rules.
  - `addon/GoldIntel/Options.lua:20`: the label promises "Your Posting Rules in the app take over once set".
- Repro: `out/sell.txt`, from `h/sell.lua`. With `settings.undercut1c = true` it prints `undercut1c rule.mode: match`. The generated data file
  holds `post={d={...,mode="match",...},c={},i={}}` (line 19 of `work/gameA/GoldIntelData.lua`), straight from a fresh DB
  with no saved rules.
- Expected: the in-game option applies until you save posting rules in the app.
- Actual: with any data file loaded, the app's default `mode = "match"` always overrides it. The option works only with no
  data file at all.
- Fix: send `d` (or its `mode`) only when the user saved rules in the app, or send a flag such as `post.set = true` and apply
  `undercut1c` when it is absent.

### TAB-GAMEA-004: After a full scan, the Scan page and the action bar never show the 15-minute cooldown; "Start full scan" stays disabled with an old "Scan complete" line
- Tab: Scan (and the AH-page action bar)
- Severity: Low
- Classification: CONFIRMED (repro)
- Where:
  - `addon/GoldIntel/UI.lua:175-176` and `addon/GoldIntel/Shell.lua:525-526`: `(s.message ~= "" and s.message) or (cd > 0 and "Next full scan in ...")`.
  - `Scanner.lua:256` sets a lasting "Scan complete" message, which only the next scan attempt clears (`setState`).
- Repro: `out/scan.txt` (`h/scan.lua`).
  ```
  after scan:  Start full scan  false ... Scan complete: 3000 listings (0 skipped, 0 unreadable)
  2 min later: Start full scan  false ... Scan complete: 3000 listings (0 skipped, 0 unreadable)
  page state:  Scan complete: 3000 listings (0 skipped, 0 unreadable)
  ```
- Expected: "Next full scan in 12m 58s (15-minute server limit)." while the button is disabled.
- Actual: the disabled button sits beside the old completion text, with no countdown on this visit or the next ones.
- Fix: show the cooldown whenever `cd > 0` and no scan is running, for example by appending it to the message, or clear
  `S.message` on `AUCTION_HOUSE_SHOW` or when the cooldown starts.

### TAB-GAMEA-005: The action bar's status line keeps an old message over the live status (sniper round, a search that has since answered, a confirmed buy)
- Tab: Snipe, Buy/Cart, all AH list pages (action bar)
- Severity: Low
- Classification: CONFIRMED (repro)
- Where:
  - `addon/GoldIntel/AHPanel.lua:1017-1020`: `status()` returns `ns.sell.message` first, before `ns.sniperStatus()` and the search result.
  - `Sniper.lua:322` sets a message at Start.
  - `Selling.lua:646-654`: the confirm press sets no message.
- Repro (`out/snipe.txt`, `out/search.txt`, `out/cart.txt`):
  - Snipe: after the first page is read, the status still reads "Sniper on: each press of Next reads one page...". The
    round summary ("Round 1: N listings read, M with Gold Intel prices, K hit(s)") never shows while you stay on the page.
  - A refused click ("The last search hasn't answered yet: press again") still shows after the search has answered: the
    bar reads `Buy | The last search hasn't answered yet: press again in a moment.`
  - Confirm buy: after the confirming press, the bar reads `Buy | 8x Thing 9100001 for 35g 20s (4g 40s each). Press Buy
    again to confirm.` while the purchase is already on its way. The label "Buy" plus that text invites a third press.
- Expected: the live status (round stats, search answer, "Buying...") replaces a message that no longer applies.
- Actual: the message stays until another action or a page switch.
- Fix:
  - Clear `ns.sell.message` when its subject is resolved: a search answer for the refused item, the first sniper page read, the confirm press (set "Buying 8x ...").
  - Or show `sniperStatus()` before the message on the Snipe page.
  - In `nextLabel`, return "Buying..." while `S.buy.state == "buying"`.

### TAB-GAMEA-006: State from the last AH visit carries over to the other house: My auctions, the Listed badge, Quick scan and search badges show the previous house's data
- Tab: My auctions, badges, Quick scan, row search badges/status
- Severity: Low
- Classification: CONFIRMED (repro)
- Where:
  - `addon/GoldIntel/Selling.lua:923-927`: AH show resets `ownedAt` but not `S.owned`, `S.ownedMin` or `S.cancelled`.
  - `addon/GoldIntel/AHPanel.lua:1108-1111`: resets `A.mine` and `A.others` but not `A.undercuts`, `A.results` or `A.lastSearch`.
  - `AHPanel.lua:336-346`: `searchBadge` ignores `ls.house`.
  - `Shell.lua:549-556`: the Listed badge uses `#ns.sell.owned`.
- Repro: `out/mine.txt` (`h/mine.lua`). Read 3 Horde auctions, check one, cancel it, close the AH, then open the Gadgetzan AH.
  ```
  at neutral: A.undercuts 1
  neutral listed badge: Listed 3
    neutral row 9100002 Thing 9100002 | yours 3g · not checked
    neutral row 9100004 2x Thing 9100004 | yours 9s · not checked
  bar at neutral: Read my auctions ... Thing 9100001: cheapest 1g 50s     (the Horde search result)
  quickList has undercut item: true
  ```
- Expected: at a different house, My auctions is empty until "Read my auctions", the Listed badge counts that house, and
  Quick scan, row badges and the status show only this house's searches.
- Actual: the Horde auctions and undercut show at Neutral; the Listed badge says 3. Also, a row's "N listed · cheapest X ·
  8 under limit" badge stays for 10 minutes even after you bought those units (`out/cart.txt`: `row now: 9x Thing
  9100001 | 3 listed · cheapest 4g · 8 under limit  bought`).
- Fix:
  - On `AUCTION_HOUSE_SHOW`, when `D.currentKind()` differs from the last visit's: reset `S.owned`, `S.ownedMin` and `A.undercuts`, and drop `A.results` and `A.lastSearch`.
  - Check `ls.house == D.currentKind()` in `searchBadge` and `status`.
  - Clear the badge's under-limit count after a purchase of that item.

### TAB-GAMEA-007: Right-click "Add to cart (buy here)" on a Cart line adds a duplicate line
- Tab: Cart (right-click menu)
- Severity: Low
- Classification: CONFIRMED (repro)
- Where:
  - `addon/GoldIntel/Shell.lua:308`: the menu item is offered on every row, cart lines included.
  - `addon/GoldIntel/AHPanel.lua:399-404`: `cartAddLocal` de-duplicates only against `GoldIntelDB.cartAdd`, not the app's cart lines.
- Repro: `out/dup.txt` (`h/dup.lua`).
  ```
  Added 36x Thing 9100005 to your cart (up to 3g 7s 64c each)...
    ~ 36 of 46x Thing 9100005 | <= 3g 7s 64c ...
    36x Thing 9100005         | <= 3g 7s 64c
  rows for 9100005: 2   cart summary lines: 25
  ```
- Expected: on a cart line the item isn't offered, or it says "already in your cart".
- Actual: a second line plans 36 more units, which Quick scan, Fit and the app (after the save) all count.
- Fix: hide "Add to cart" when `type(r.k) == "string"`, or have `cartAddLocal` check `cartList()` for the same id and house.

### TAB-GAMEA-008: The Cart page's header and empty state are wrong after Clear cart (and with Fit on)
- Tab: Cart
- Severity: Low
- Classification: CONFIRMED (repro)
- Where:
  - `addon/GoldIntel/AHPanel.lua:1085-1093`: `subText` counts `#GoldIntelData.cart`, the file, not what is shown or removed.
  - `addon/GoldIntel/Shell.lua:458-462`: `total` counts the Fit pin row as a line.
- Repro: `out/cart.txt` (`h/cart.lua`). Clear cart, confirm, with Fit on.
  ```
  after clear: 1 (rows: only the "Fit to your gold" pin)  | empty: Nothing matches the search or filters.  false
  hint: App's cart: 24 lines, file of just now · after Send to game: /reload
  ```
- Expected: "Your cart is empty in game..." (`A.EMPTY.Shopping`), and a header that says the lines were removed here.
- Actual: only a "Fit to your gold: ... 0 of 2450g" pin shows. The header still says "App's cart: 24 lines" and the
  empty-text logic picks the filters message.
- Fix: in `refreshListPage`, count only rows with an `id` for `total`. In `A.subText`, count `cartList()` (or say "N removed
  here, sent with your next save").

### TAB-GAMEA-009: The Snipe page shows two "Start sniper" buttons while the sniper is off
- Tab: Snipe (action bar)
- Severity: Info
- Classification: CONFIRMED (repro)
- Where: `addon/GoldIntel/Shell.lua:486` (alt = "Start sniper" / "Stop sniper"); `Sniper.lua:278` (main = "Start sniper" when not running).
- Repro: `out/tour.txt`: `Snipe bar=[Start sniper] en=true alt=[Start sniper]`.
- Expected: one start control, or a main button with a different job.
- Actual: two identical buttons side by side.
- Fix: hide or disable the second button while `not SN.running`, or label the main one "Next round".

### TAB-GAMEA-010: A purchase made in Blizzard's AH UI while a Gold Intel quote is pending is counted as Gold Intel's (cart counter, Buy target)
- Tab: Buy / Cart / Snipe (Buy flow)
- Severity: Low
- Classification: POTENTIAL (code; it depends on Blizzard's UI being used during the quote window, so check in the client)
- Where: `addon/GoldIntel/Selling.lua:712-723`. `COMMODITY_PURCHASE_SUCCEEDED` → `bought(true)` whenever `S.buy` exists,
  in any state, including "quoted" before your Confirm press. Then `cartNoteBought(b.id, b.qty)`.
- Repro: code reading only. The events carry no item id, so a success for another item bought in Blizzard's commodity
  UI during the 15-second window is credited to the pending quote's item and quantity.
- Expected: only a success after Gold Intel's own `ConfirmCommoditiesPurchase` (state "buying") counts.
- Actual: any success while `S.buy` is set counts.
- Fix: in `bought(ok)`, return unless `S.buy.state == "buying"`.

### TAB-GAMEA-011: Mock client gaps that let tests pass where the client behaves differently
- Tab: test infrastructure (all pages)
- Severity: Info
- Classification: CONFIRMED (repro, mock)
- Where: `tools/addon_test/mock_wow.lua`
- Gaps:
  1. `AuctionHouseFrame` (`:534`) stays `IsShown()` after `AUCTION_HOUSE_CLOSED`. Shell's row click takes it as an open
     AH, so in the mock a row click with the AH closed sends a `SendSearchQuery`. `out/misc.txt`, before I added
     `AuctionHouseFrame:Hide()` to the script, showed `closed-AH click: searches 1`; after, it shows 0 and the right
     message. Tests of "AH closed" paths can pass or fail for the wrong reason.
  2. `EditBox:SetText` doesn't fire `OnTextChanged`; the client does. The search boxes and the Cart gold box call
     `SetText` from refresh. My harness emulated it and found no loop or error, but the shipped tests don't cover it.
  3. Unsized frames are 100 px wide, so `fitBadges` hides every badge but "gold" in tests; badge layout is untested.
- Fix: hide `AuctionHouseFrame` on `AUCTION_HOUSE_CLOSED` in the mock; fire `OnTextChanged` from EditBox `SetText`;
  size the badge strip from its anchors.

### TAB-GAMEA-012: Every cart line in the generated file is marked "Don't trust this price: no price (0%)", even where the house prices the item (for the app auditors)
- Tab: Cart (row badges and "~" prefix)
- Severity: Info
- Classification: UNVERIFIED (outside this scope: app-side `companion/trustexport.py:213-228` `cart_trust`)
- Repro: `work/gameA/GoldIntelData.lua`, `cart={... {k="c01",id=9100001,... cf=0,fl="Xx",vd="!"} ...}`, while
  `markets.horde.items[9100001]="1638,1638,8,1323,,t2p?,3.2,21"`. In game every here-line reads
  `~ 8x Thing 9100001 | <= 4g 85s 40c ... 0% · no price 5m` (`out/tour.txt`). The cart was written straight into the
  `cart` setting by my script without `price` or `market` fields, so this may be how the test cart was built and not a
  defect. Passing it on for the appA/parity auditors.

## Per-tab checklist

| Tab / area | Control or feature | Result |
|---|---|---|
| Home | Stat tiles (gold, prices age, last scan, sales 7d, undercut, farming) | OK |
| Home | Save now banner / button | OK (no error; opens the save prompt) |
| Home | Best deals list + click (search, one request) | BUG TAB-GAMEA-001 (wrong house at Neutral); one request OK |
| Home | Action bar (Save now / Start farming) | OK |
| Buy | Sub-tabs Deals / Neutral↔Faction / Vendor | OK |
| Buy | Search box, profit chips (1g+, 10g+), Sort chip cycle | OK |
| Buy | Row click → "searching…" → "N listed · cheapest X · N under limit" / "no answer from the AH" after 6 s | OK |
| Buy | Refused click (search in flight): chat line, row flash, tooltip, bar | OK (bar text goes stale: TAB-GAMEA-005) |
| Buy | Search next (one search per press, target shown) | OK |
| Buy | Buy → quote → Confirm buy → success counted | OK (status after confirm: TAB-GAMEA-005; foreign purchase: TAB-GAMEA-010) |
| Buy | Quick scan (alt): one search per press, progress, finish, flush | OK |
| Buy | Right-click menu (Search, Add to cart, Hide, Show in the app) | OK |
| Cart | By-house grouping: here first, by group; other houses' headings; vendor reminders | OK |
| Cart | "To buy here" chip (other houses' rows hidden, headings stay) | OK |
| Cart | Fit to my gold chip, mode chip (Best return first ↔ Proportional), pin row | OK |
| Cart | Gold box ("50", "12g 30s", less spent since, empty → your gold) | OK |
| Cart | Clear cart chip + confirm window + Yes | OK (header and empty state: TAB-GAMEA-008) |
| Cart | Remove from cart (right-click) | OK |
| Cart | Add to cart on a cart line | BUG TAB-GAMEA-007 |
| Cart | Row click → one search; "searching…" → result; line at another house → no request + where to buy | OK |
| Cart | Capital split (q0) lines, bought counts, `bought` from file | OK |
| Cart | Search next / Buy from the Cart page | OK |
| Cart | Cart line trust badges | UNVERIFIED (TAB-GAMEA-012, app side) |
| Sell | Rows (qty, plan, "?" not fresh), chips (To post, Trade goods, Consumables, Gear, Other), search | OK |
| Sell | Post next: stale price → search press, then post press (one request each); AUCTION_HOUSE_AUCTION_CREATED | OK |
| Sell | Skip (0 requests), "Post next posts only: ..." group label | OK |
| Sell | Usual price (median / market value / max / min rules) | OK (matches posting.py) |
| Sell | Undercut setting (Price 1c under) | BUG TAB-GAMEA-003 |
| Sell / AH panel | "Suggested price" helper and Use price | BUG TAB-GAMEA-002 |
| Sell | Confirm post (needsConfirmation) | UNVERIFIED in my run (existing tests cover it) |
| My auctions | Read my auctions → rows → Check next → Cancel next → AUCTION_CANCELED | OK |
| My auctions | Needs attention chip; undercut and matched rows | OK |
| My auctions | Another house's auctions shown at the next AH | BUG TAB-GAMEA-006 |
| Snipe | Start sniper (browse query), Next page, hits list, Take top hit → search → Buy | OK |
| Snipe | Stop sniper (alt), right-click (Buy it, Never snipe, Show in app), kind chips | OK |
| Snipe | Status line (round statistics) | BUG TAB-GAMEA-005 |
| Snipe | Duplicate Start buttons | BUG TAB-GAMEA-009 (Info) |
| Scan | Start full scan (one ReplicateItems; second press refused), reading 3,000 rows, stored scans list | OK |
| Scan | Throttle / cooldown display | BUG TAB-GAMEA-004 |
| Scan | Quick scan from the Scan page; Scan reminder toggle | OK |
| Action bar | Label, enabled state and run per page; key binding mirrors the bar (GB-002) | OK |
| Badges | Gold, Session, Sold, Listed, Undercut, Cart, Data age; badge click jumps (expands when compact) | OK (Listed at another house: TAB-GAMEA-006; badge fitting UNVERIFIED in the mock: TAB-GAMEA-011) |
| Header | Subtitle (name · house AH / page), compact button, close | OK |
| Window | Grip resize (clamped to min height 405 with 14 tabs), right-click reset, Ctrl+wheel scale 0.6–1.5, compact, icons-only sidebar | OK |
| Window | Dock beside the AH (right/left/scaled/compact fallback), undock and restore position | OK in the mock; real geometry UNVERIFIED (C-09) |
| Tooltips | Item tooltip + row card on every list row (39 rows over 7 pages) | OK (no strict-API errors) |
| Slash | /gi, diag, panel, quick, errors, perf, snipe (pct/min/clear), cart clear, size, tooltip, options, reset, start, stop, unknown | OK |
| States | No data file: every page, every chip | OK (clear messages) |
| States | AH closed: list pages, row click refused with a message, bar disabled | OK |
| Performance | Window refresh on realistic data (16 bag items, 24-line cart, 2.5k items per house): Buy 0.2 ms, Cart 0.5 ms, Sell 3.3 ms (mock) | OK |
| Client-strict APIs | SetText, SetPoint anchors, SetWidth/Height/Size, SetTextColor, SetTexture, SetScale, SetFormattedText, EditBox OnTextChanged | OK (0 hits) |

## Notes
- Cancel next can repost far below a competitor when that competitor is above your max: with the cheapest at 1g50s and
  your max 48s27c, it cancels a 2g listing to repost at 48s27c (`out/mine.txt`). This matches the app's
  `posting.py:169-170` ("cheapest listing is above max: max price"), so it is design, not a defect here.
- No FIXED GB entry was seen to regress.
- Python ran with `-B`. Nothing under `src/` was edited. The perf DB was deleted after the data file was generated.

## Counts
- Critical: 0
- High: 0
- Medium: 3 (TAB-GAMEA-001, 002, 003)
- Low: 6 (TAB-GAMEA-004, 005, 006, 007, 008, 010)
- Info: 3 (TAB-GAMEA-009, 011, 012)
- Total: 12 findings
- By classification: 10 CONFIRMED, 1 POTENTIAL (010), 1 UNVERIFIED (012)

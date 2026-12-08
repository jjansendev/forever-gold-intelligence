# Release checklist

**Verdict: beta for personal use; a broader release still needs the open checks below** (and the audit's release gates:
`AUDIT_MASTER_REPORT.md` §8). The version being released is the addon TOC's (`python3 tools/check_version.py`).

## Automated (every push: `.github/workflows/ci.yml`; counts as of 2026-11-29, bug-hunt final verification)
| # | Check | Result |
|---|---|---|
| T1 | `python3 -m pytest -q core/tests` (1,428 tests, 2 of them opt-in parity tests that the CI parity job runs: prices, fees, deposits, demand, crafting, farming, flips, ledger, imports and migrations, workers, API routes, advisor, security, privacy, logging, version, docs) and `python3 tools/luarun.py` (335 addon tests with a WoW API mock; real Lua 5.1 in CI); the dashboard's JS tests (`tools/web_test/test_app.js`, 20) run inside pytest | run in CI; a red run blocks the Windows build |
| T1b | `ruff check .` (rule set F) clean; `tools/mypy_ratchet.py` no new type errors; `tools/check_version.py`; `tools/gen_api_docs.py --check` | run in CI |
| T2 | End to end: addon SavedVariables → companion → DB → engines → API (`test_e2e_perf.py`) | ✅ pass |
| T3 | Dashboard: all 32 views load with no console errors and a trust badge on every recommendation row (`tools/ui_smoke.js`, sample DB, signed in) | CI job `ui-smoke` (GI-100: Playwright + Chromium installed in the job only). `tools/cart_ui_check.js` stays manual: it has no sign-in yet |
| T4 | Calculations checked against hand-worked examples (smelt profit/ROI/break-even, multi-output break-even, flip 20@15c → 80c, allocation caps, leveling expected cost) | ✅ pass |
| T5 | Performance: 70,000-auction house (6.8 MB) imports in ~0.9 s (budget 10 s); 1,500-item daily rollup ~1 s; overview 0.05 s on the sample DB | ✅ pass |
| T6 | Security: hostile SavedVariables rejected (code, deep nesting, bad escapes, 3,000-case fuzz); path traversal blocked; token auth with constant-time compare; refuses a public bind without a token; secrets kept out of URLs and logs | ✅ pass |
| T7 | Lua structural lint of the addon (`tools/lua_lint.py`, self-tested against 7 broken samples) | ✅ pass |
| T8 | Production screens contain no fabricated data. Sample data only through `make_sample_db.py`, which sets `sample_data` and shows a banner | ✅ by design + test |

## Open — requires the game client (do these first)

The bug-hunt final verification (`docs/audits/full-system-bug-hunt/17_REMEDIATION_VERIFICATION.md` §4) lists every check below once, grouped and ordered by risk.
| # | Check | Why it matters |
|---|---|---|
| A1 | Addon loads on 1.60.1 with no Lua errors; `/gi diag` all green, or the failures understood | **Partly done 2026-11-24:** loads in the client; diag showed only `GetItemInfo`, `GetSkillLineInfo` and `GetMerchantItemInfo` absent, all fallbacks (now marked optional in v0.1.1) |
| A2 | `ReplicateItems` works on Forever; real throttle; `buyoutPrice` is the **whole-auction** total (the addon divides by count) | Unit price correctness |
| A3 | `GetRecipeSchematic` returns `outputItemID`, `quantityMin/Max`, `reagentSlotSchematics[].quantityRequired` on Forever | Recipe database correctness |
| A4 | First Aid appears in the Professions tab via `C_TradeSkillUI.GetProfessionInfoBySkillLineID` (v0.1.1; `GetSkillLineInfo` is absent on Forever), and skill-line IDs match the classic IDs | Profession mapping |
| A5 | ✅ API present in the client; field names (`price`, `stackCount`, `numAvailable`, `hasExtendedCost`) match the wiki's MerchantItemInfo. Still to see: a vendor's prices appearing after an import | Vendor prices |
| A6 | Bank container indexes (tabbed vs classic) | Bank inventory |
| A7 | Money and item IDs aren't "secret" values outside combat | Ledger/scanner |
| A8 | Neutral-AH detection by subzone name (non-English clients need localised names) | Market attribution |

One-press rule and server confirmations (addon; audit §6.3). The addon gates every AH request to one per press and listens for both `ADDON_ACTION_FORBIDDEN` and `ADDON_ACTION_BLOCKED`; these confirm what the client itself does:

| # | Check | Why it matters |
|---|---|---|
| C-02 | Which event (FORBIDDEN, BLOCKED or none) a debug build gets calling SendBrowseQuery / SendSearchQuery / ReplicateItems / RequestMoreBrowseResults from a timer; `/gi diag` lists what Gold Intel saw | Fallback messages |
| C-03 | Each AH call from a press works: scan, search, sniper page, Read my auctions, post, confirm, cancel, buy | One-press flows |
| C-04 | ReplicateItems throttle on Forever (15 min on Retail?) | Scan cooldown |
| C-05 | A post far below market: `needsConfirmation` / `AUCTION_HOUSE_POST_WARNING`, then Post next confirms (ConfirmPostItem/Commodity) | Confirm press |
| C-06 | `GetOwnedAuctionInfo().buyoutAmount` for a 20x commodity: per unit or total. Seen per unit on 2026-11-28 (326 Aquadynamic Fish Attractors, 454 = 4s 54c each); still check: after a /reload at the AH, My auctions shows each auction once (source "live"), with the same "Each" in the app's My Auctions page after the next save | Own-auction unit price, merge |
| C-07 | `GetCancelCost` read before `CancelAuction` shows the cost in the Cancel message | Cancel cost |
| C-08 | `/console taintLog 1`: search with Gold Intel, then buy with Blizzard's buttons; no Gold Intel taint | AH taint |
| C-09 | At UI scale 1 on 16:9 (1365 px) and 16:10: the window docks right, left, or not at all, never over the AH; the post helper sits under the docked window | Layout |
| C-11 | Re-open a partly looted corpse: `/gi diag` "last loot source" says "seen before" | Drop rates |
| C-13 | Visit a token or currency vendor (e.g. Darkmoon Faire): `C_MerchantFrame.GetItemInfo` reports an extended cost for those items, so they are not stored as gold prices (GI-044; the Everloot field names in `sources/community.py` EXTENDED_COST_KEYS are unverified as well) | Vendor prices |
| C-15 | Two accounts (or a reset of the saved data) get different `GoldIntelDB.accountKey` values whose random part is not 0 (`math.random` was unseeded on this client; the key now mixes the GUID and the timer, GI-067) | Account identity |
| C-12 | Bag 5 is the reagent bag (NUM_TOTAL_EQUIPPED_BAG_SLOTS); the bank count updates after a deposit with the bank open | Inventory |
| C-21 | Send crafting materials: press 1 attaches (split stacks show in the slots), press 2 sends; credited counts match the mail | Crafting plan |
| C-16 | Settings shows "Saved data: about N MB"; compare with the SavedVariables file size | SV bounds |
| C-22 | How many realms share a region and ruleset on Forever, and whether each realm has its own auction houses. If they do, turn on per-realm markets (`POST /api/settings {"markets.per_realm": true}`; off by default): the addon's scans, deposits, own auctions, mail and home markets are then filed under `forever.<region>.<ruleset>.r-<realm>.<house>` and the in-game file carries the current realm's houses | Markets |
| C-14 | Whether a random-suffix item's suffix is item-string field 7 or a bonus id (variant keys); and whether the tooltip data carries `data.hyperlink` on Forever (the 'This variant' line falls back to `tt:GetItem()`, Tooltip.lua) | Variants |
| C-01 | Post with code 2: the AH's own time left matches what `GoldIntelDB.durations[2].owned` records; `AUCTION_HOUSE_AUCTION_CREATED` passes the new auction's id (GB-034: else only an auction absent before the post is measured). App side: 2/8/24 h or 12/24/48 h? Until confirmed the share-of-sales calibration dates posts against both tables (GB-061), and one owned reading contradicting the post frame's label is ignored until a second sample agrees | Durations, calibration |
| C-25 | Open a profession link from chat (and a guild member's window, if Forever has one): `/gi recipe <name>` shows none of its recipes saved as yours; `C_TradeSkillUI.IsTradeSkillLinked` / `IsTradeSkillGuild` / `IsNPCCrafting` present (GB-035) | My recipes |
| C-25b | Unlearn a profession at its trainer, wait a minute, then gain a skill point elsewhere or `/reload`: `/gi recipe <a recipe of it>` shows nothing saved, and after the app imports, its recipes are gone for this character only. `C_TradeSkillUI.GetAllProfessionTradeSkillLines` / `GetProfessions` no longer list it after the unlearn (GB-035) | My recipes |
| C-26 | `/dump C_Item.GetItemInfoInstant(5240)` works and the bare `GetItemInfoInstant` is absent: a wand shows no disenchant value (GB-088) | Disenchant |
| C-27 | A ReplicateItems answer later than 90 s (big house): the scan is read as "late", and the cooldown shows (GB-083, with C-04) | Scan |
| C-28 | `/reload` (Save now) at the AH after a search: the search is in the save (`/gi size`, or the app's next import shows a search batch) (GB-033) | Searches |
| C-29 | A sale mail's money is gross − cut + the deposit (the deposit is refunded on a sale on Forever). The app counts a refunded deposit as neither cost nor income, and only the expected unrefunded deposit (deposit × P(expire)) in the posting cost floor (decision 6; GB-029, GB-057) | Realised income, cost floor |
| C-30 | Cost floor in game equals the app's preview for an item with a fractional cost basis (`cb` now carries decimals, e.g. `1000.4,2.5,c`: GB-058); Selling.lua holds only below ceil(cost/(1−cut) + expected deposit loss) | Posting |
| C-48 | Disenchant an item from your bags (Disenchant Tracker, addon `Disenchant.lua`): `/gi diag` prints "disenchants: 1 cast(s); item from use 1; materials from loot 1". Confirms that `UNIT_SPELLCAST_SUCCEEDED` fires for the player with Disenchant's spell id (13262 in Classic; another id matched by name is listed under `GoldIntelDB.diagnostics.de.ids`), that the bag click reaches the post-hook on `C_Container.UseContainerItem` (or `UseContainerItem`) while the spell is aimed ("item from use"; "sent" = found by `UNIT_SPELLCAST_SENT`'s target name; "none" = item unknown), and that a loot window opens after the cast ("materials from loot"; "chat" = read from `CHAT_MSG_LOOT`). `GoldIntelDB.diagnostics.de.hooks` lists which of these APIs the client has (`containerUse`, `useItem`, `spellTarget`, `lootSource`, `spellInfo`) | Disenchant Tracker |
| C-49 | After a disenchant, `/dump GetLootSourceInfo(1)` with the loot window open: an `Item-…` GUID (or nil). A `Creature-`/`GameObject-` GUID there would mean disenchant loot is ignored (Disenchant.lua treats those sources as a corpse or node). Close the loot window with a material left and re-open it: the record keeps each material once (`/dump GoldIntelDB.characters[<key>].disenchants`) | Disenchant Tracker |
| C-50 | Disenchant with auto-loot on and with it off; disenchant two items back to back; `/reload` right after a cast: each cast is one record with its own item and materials (`m`), the reloaded one marked `cut = 1`; after the app imports and the next login, the records the app has are gone from the SavedVariables | Disenchant Tracker |
| C-31 | Intel tab "Best hours" in a :30 zone (e.g. India) shows hh:30 times; after a DST change the in-game best hour matches the dashboard's (GB-100, GB-198) | Hour of day |
| V-02 | `/dump C_Item.GetItemStats(link)` on an item with "Improves your chance to hit by 1%" and one with "+N Defense": record the keys and values; values above 10 stay unscored (GB-169) | Upgrades |
| IC-4 | Set the computer's clock an hour ahead, let the app write the file, `/reload`: the import line in Settings ends "your computer's clock is about 60 min ahead" and price ages grow from the load (GB-149) | Ages |
| IC-4b | Set the computer's clock an hour BEHIND, `/reload` (the app imports the save and writes the file), `/reload` again: Settings says "your computer's clock is at least 60 min behind the realm's" and the file's age is minutes, not an hour (GB-149: detected from the receipt's import time / the file's t vs the savedAt they report; before the first import nothing can show it) | Ages |

Addon trading and window (bug-hunt remediation, addontrade). Each is implemented defensively (both possible client behaviours handled, or feature-detected); confirm in the client:

| # | Check | Why it matters |
|---|---|---|
| T-01 (GB-002) | At the AH: Sell page, then My auctions & trackers (sidebar "Trackers"): the Next-action key does exactly what the gold button shows (never posts); with the window hidden it still runs the last AH list's action | Key binding |
| T-02 (GB-003) | Click two rows quickly at a busy AH: the bar says "busy" and Buy keeps the first item's quantity | Buy quantity |
| C-24 (GB-015) | List 1 unit at a price another seller already uses, search it and `/dump C_AuctionHouse.GetCommoditySearchResultInfo(id, 1)`: one row with `quantity` = all units and `numOwnerItems` = yours, or one row per seller. Either way My auctions must say "matched" and Buy must count only the other seller's units (`ns.ah.mixedRows` counts grouped rows seen) | Posting / buying next to your own listing |
| T-03 (GB-054) | Right after login, Post next a stack whose item isn't cached: it posts the whole stack as a commodity (`GetItemCommodityStatus` = Unknown falls back to the stack size) | Post quantity |
| V-01 (GB-055) | Browse a commodity listed at several prices: is `BrowseResultInfo.totalQuantity` all units or only those at `minPrice`? The sniper now assumes one unit until a search confirms more | Sniper hits |
| T-04 (GB-089) | `AUCTION_HOUSE_THROTTLED_MESSAGE_DROPPED` exists (`ns.throttleDropEvent` true); pressing fast shows "busy" instead of a 15 s timeout | AH throttle |
| T-05 (GB-090) | A quote cancelled because the price rose (or the AH closed) leaves no stuck purchase; `ns.press.released` counts it | Quote release |
| T-06 (GB-128) | `PLAYER_ENTERING_WORLD` passes isInitialLogin / isReloadingUi: the Session badge survives Save now and restarts on a real login | Session badge |
| T-07 (GB-137) | Start a route, place your own map pin, Stop: your pin stays; start a route, /reload: the route's leftover waypoint is cleared (`C_Map.GetUserWaypoint` present) | Waypoints |
| T-08 (GB-158) | On a day with sales but no "A buyer has been found" message, the Sold badge counts the sales read from mail | Sold badge |
| IC-3 (GB-073) | Collect all on a busy realm: each mail's gold is taken once and the status figure equals the gold received | Mail collect |
| T-09 (GB-132/139/159) | Sidebar labels stay inside the sidebar; the crafting plan summary pushes the table down; the Background slider stops at 85% | Layout |

Cart row clicks and the AH throttle (fix/cartfix, 2026-11-29: "clicking a cart row doesn't search"). The throttle API is now advisory (Press.lua `ns.ahReady`); `/gi diag` ends with four lines: presses / requests sent / refused, the throttle API and its events, the last AH request, the last refusal (what, why, when, item). Confirm in the client:

| # | Check | Why it matters |
|---|---|---|
| C-40 | At the AH, before any search: `/dump C_AuctionHouse.IsThrottledMessageSystemReady()` (exists? true/false/nil?), and again 5 s after a search. `/gi diag` line "AH throttle API: present, now …; 'not ready' overridden N" — N > 0 means Forever reads false at rest (the cause of the cart-row bug) | AH throttle |
| C-41 | Which throttle events Forever raises: `/gi diag` "events QUEUED=… SENT=… RESPONSE_RECEIVED=… DROPPED=… SYSTEM_READY=…" after a few searches (0 everywhere: none fire, the addon then never waits on them) | AH throttle |
| C-42 | Click a Cart row: exactly one search goes (the row shows "searching…" then "N listed · cheapest X"; Blizzard's own list does NOT show an addon's search; `/gi diag` "last AH request: SendSearchQuery" and "last search: … answered: N listing row(s)"). Click a second row before the first answers: the chat says "not searched … hasn't answered yet", the row flashes, its tooltip says why; a click after the answer works | Cart row click |
| C-43 | Click a cart row for an item never seen this session (after a fresh login): it still searches (`ns.ah.keyFallback` / `ns.ah.loadRequested` count the plain key / the item load), and the results show the right item | Uncached items |
| C-44 | Options → "Show the item in Blizzard's AH window" ON, click a Cart row (commodity, e.g. Linen Cloth, and a non-commodity): Blizzard's window opens the item and lists it; `/gi diag` "via Blizzard's AH window", "AH requests sent" +1 per click (not 2), no "Interface action failed"/ADDON_ACTION_BLOCKED; then buy one unit with Gold Intel's Buy and with Blizzard's Buy button (no taint error). If anything is blocked the option turns itself off (chat says so) | Blizzard AH window (opt-in) |
| C-45 | App: Neutral ⇄ Faction "+ Cart" on an "alliance -> neutral" row, Send to game, `/reload` at the Neutral AH on an Alliance character: the Cart page shows "Nothing in your cart to buy here at the Neutral AH" and the line under "Buy at the Alliance AH … you're at Neutral"; clicking it searches nothing and says to go to the Alliance AH. At the Alliance AH the line is buyable | Cart by house |
| C-46 | Cart page line under the search box: "App's cart: N lines, file of HH:MM · after Send to game: /reload": HH:MM matches the dashboard's "✓ Sent at" time after a /reload | Cart file time |
| C-47 | Dashboard Cart: Fit to my capital ON with an amount, Send to game, `/reload`: in game each split line reads "N of M x Item", Buy stops at N; Fit to my capital OFF, Send, `/reload`: full quantities again | Capital split in game |
| C-44 | Settings "Type the item's name into Blizzard's AH search box" on: a Cart row click types the name; Buy then buys that row's quantity (or, with "Fit cart to my gold" on, the allocated N) | Search box, Buy |
| C-45 | Cart page "Fit to my gold" on: the lines read "buy N of M", the header shows the total vs your gold minus the reserve; Buy / Next stop at N; off again restores the full quantities | Capital split |
| C-56 | Item tooltips in Gold Intel windows: hover a row on Buy, Cart, Sell, My auctions, Snipe, Scan, Farm, Route, the Deals / Crafting / Trackers / Item intel tabs and the profession panel: the game's own item tooltip (name, quality, binding, stats) with Gold Intel's price lines, then the row's lines (quantity, limit, trust, why), then the click hint. No Lua error (`/gi errors` empty), no flicker | Item tooltips (Tooltip.lua `ns.itemTip`) |
| C-57 | Sell page with a random-suffix item in your bags ("… of the Bear"): its row's tooltip names the suffix and shows the "This variant" line (SetHyperlink with the bag link) | Variant tooltip |
| C-58 | Hover a gear row and hold Shift: the comparison tooltips (your equipped item) appear beside it, if Forever's `GameTooltip_ShowCompareItem` exists (`/dump GameTooltip_ShowCompareItem`); releasing Shift removes them; leaving the row hides them too | Shift compare |
| C-59 | After a fresh login, hover a row whose item this session hasn't seen: "Retrieving item information" + "Loading the item from the game...", then within a second the full tooltip without moving the mouse (`GET_ITEM_INFO_RECEIVED` or `ITEM_DATA_LOAD_RESULT`; `/dump C_Item.IsItemDataCachedByID(id)`) | Item load events |
| C-60 | Cart page: "Clear cart" opens Gold Intel's own confirm window (not Blizzard's StaticPopup) with the line count and the gold; Cancel keeps the cart; Clear empties it, no taint / "Interface action failed". `/gi cart clear` does the same. `/reload`: still empty. Save, let the app import: the dashboard's Cart has lost those lines (a line added in the app meanwhile stays); Send to game, `/reload`: the cleared lines don't come back | Clear cart round trip |
| C-61 | Cart row right-click → "Remove from cart": only that line goes, here and (after the next save) in the app | Remove one line |
| C-62 | Disenchant breakdown: hover a green weapon / armour in your bags: one line "DE: 1-2 Strange Dust 75% · Lesser Magic Essence 20%" with "~value (typical)" on the right, not wider than the game's tooltip normally gets (long names: two materials and "+N more"); a wand has no DE line; Options "...including what it disenchants into" off removes it. After 20+ recorded disenchants of one band, Save, let the app import, Send / reload: that band's items read "(your rates, N)"; Item intel on such an item shows "Disenchants into" with the same materials. Settings in the app "Use my disenchant rates" off, reload: "(typical)" again | Disenchant rates in game |
| C-63 | Two suffix variants of one green item: + Cart both, Send to game, `/reload`: two "(one variant)" lines; Buy on one skips the other suffix's cheaper listing and counts toward that line only (also confirms the suffix is in field 7 of the search result's item link) | Variant cart lines (TAB-APPB-008) |
| C-64 | An app cart line (e.g. Linen at Horde): Deals right-click → Add to cart for the same item: one line, new quantity, chat "now Nx (was Mx)"; `/reload` before the app imports: kept; after import + `/reload`: still one line. Cart rows offer no "Add to cart" | Cart edits, no duplicates (TAB-PAR-004/005) |
| C-65 | Computer clock set hours off: Deals, Trackers, Item intel ages match Home; no false stale banner | Clock skew in tabs (TAB-GAMEB-001) |
| C-66 | Add to cart from Deals, watch an item, disenchant something: Home says "Not saved yet: …" listing them | Unsaved count (TAB-GAMEB-002) |
| C-67 | Read-only mode (saved data from a newer schema, see S8): no save prompt after farming or a scan; Home, the window badge and Settings say read-only | Read-only (TAB-GAMEB-003) |
| C-68 | Full scan, then Scan page / action bar: "Scan complete · Next full scan in …" counts down. Sniper: after the first page the bar shows the round line; confirming a commodity says "Buying …" | Status lines (TAB-GAMEA-004/005) |
| C-69 | Read your auctions at Horde, then open the Gadgetzan AH: My auctions empty, Listed badge 0, no Horde search badges; Home deals and the shopping list are the Neutral house's | House switch (TAB-GAMEA-001/006) |
| C-70 | Item in the AH sell frame, searched with no other sellers: helper price = Sell page price; before any search it says "not searched this visit" | Suggested price (TAB-GAMEA-002) |
| C-71 | No Posting Rules saved: "1c under" undercuts by 1c. Save rules in the app, `/reload`: the rules win | 1c under (TAB-GAMEA-003) |
| C-72 | Flipping strategy aggressive in the app (or reserve / watchlist change with no new prices), wait ~2 min, `/reload`: Deals, Home, Fit to my gold and Watchlist follow | Settings reach the game (TAB-PAR-001/002) |
| C-73 | A tooltip's N-day median and resale equal Item intel's for the same item; Deals "Upcoming: … in N days" drops by one a day without a rebuild | Tooltip parity, event countdown (TAB-PAR-003/008) |
| C-74 | Farming session: disenchant an item and open a lockbox: neither counts as loot. Buy in Blizzard's AH window with a Gold Intel quote waiting: the cart's bought count doesn't change | Farming loot, own purchases (TAB-GAMEB-005, GAMEA-010) |
| C-75 | Snipe page, sniper off: one start button. Cart after Clear cart: header "N removed here". `/gi item <exported name>` for an uncached item works. Crafting tab on a character with no app recipes: "My recipes" unlit. Settings Scale slider applies on release | Addon controls (batch D) |
| C-76 | App Shopping List with "Use what I hold" on: an item in a Horde character's bags shows under "You hold" and Buy drops by that much; an Alliance alt's bags don't count at the Horde house; off: Buy is the full need. In game the AH shopping list's Have/Buy columns are unchanged (the game subtracts its own bags) | Shopping list uses held (TAB-APPC-021) |
| C-77 | Fresh install (option untouched): at a house with a cart line for a material (e.g. Linen Cloth), click the Cart row: Blizzard's AH window opens Linen Cloth's buy page; its quantity box shows the units the line still needs (or the units at/under the limit, if fewer); the strip under Blizzard's window says "Cart: buy N more …". Type a bigger number in Blizzard's box: the strip turns red ("N more than your cart needs"). Buy with Blizzard's Buy Now: chat/bar "Bought Nx … in Blizzard's window: counted toward your cart", the Cart row's left count drops. Gold Intel's bar button reads "Buy Nx". `/gi diag`: "Blizzard's window: follows the cart; quantity via …; hooks: commodityBuy, qtyBox" — report the "quantity via" text. A gear cart line: Blizzard's window lists its auctions; buying one counts toward the line. No "Interface action failed" / ADDON_ACTION_BLOCKED | Blizzard window follows the cart |
| C-78 | Blizzard's window shows each clicked item: click a cart line (Blizzard's window opens it), then click a different cart line without backing out: Blizzard's window goes back to its list for a moment and opens the second item with its own listings (not still the first). Repeat for a third item. No "Interface action failed". `/gi diag` still says "Blizzard's window: follows the cart" | Blizzard window switches items |
| C-79 | Gap scans (needs the collector updated: collector/README.md "Updating an existing collector"): Settings → Shared sales → tick **Share my gap scans**. Take a full scan 20+ minutes after the house's last Blizzard update, Save now: within a minute "Gap scans: last check … sent 1 scan(s)". On a second install with **Use** on, the item page of a scanned item shows "Newer price from other players" until the next Blizzard update lands | Gap scans pooled |
| C-80 | Profit if bought now: open the AH, search an item the app prices (e.g. Linen Cloth), hover a listing row in Blizzard's window: the tooltip ends with "Profit if bought now: +… (…%)" (or "none: resells for …"), and "Your board: … is within/over the buy limit" when it is on the board. Hover a bag item: no such line. Report the line for a commodity and for an item auction (stacks) | Buy-now tooltip line |
| C-81 | Guided session: Home → **Start session** (board loaded): chat lists the trades and the gold; the Cart tab has the lines. At the AH press Search next: Blizzard's window opens the first trade with its quantity; Buy; Search next moves to the second. **Skip**, then **Stop session**: chat prints trades done, units bought and the expected profit. No "Interface action failed" | Guided session |
| C-82 | Vendor price refresh: after a day with 0.17.1, hover Bottled Screams (or scan the AH): `/dump GoldIntelDB.items[273131]` shows today's `t` and the price your client gives; if it changed, `sellWas` holds the old one. Save: the app's Vendor Flips shows the new price, and the item leaves the AH → vendor list if the vendor pays less than the listings | Vendor prices refreshed |
| C-83 | Disenchant cart lines: in the app add a Disenchant row to the cart (Disenchanting page or Opportunities) and Send to game, /reload. Cart tab: under "To disenchant". Click it: the strip says "… to disenchant". Buy 1: Sell tab shows it as "to disenchant" (not posted by Post next); its tooltip says "Your cart: to disenchant (1 bought, not posted)". Disenchant it: the Sell row goes | Disenchant lines labelled |
| C-84 | Item stats format 3: with an existing save from 0.17.2 (long `ITEM_MOD_…` keys), log in and wait ~30 s: no hitch at login or after; `/dump GoldIntelDB.schema` is 3; `/run local n,l=0,0 for _,e in pairs(GoldIntelDB.itemStats) do n=n+1 if e.s and e.s.ITEM_MOD_STAMINA_SHORT then l=l+1 end end print(n,l)` prints the entry count and 0 long entries (a few may stay until seen again or the next login). Scan the AH: a new entry's `s` holds `STA`/`INT`/`ARM` codes. Save: the app imports it (no "update the app") and Upgrades for you still lists in-game stats. Report the file size before/after a few sessions | itemStats short codes (sync Y2) |
| C-85 | Older addon on a format-3 save: put the 0.17.2 addon back over a format-3 save, log in: chat says it only reads the newer data; /reload: the file is unchanged (schema 3). Put this version back: everything is there | Format 3 downgrade safe (GB-146) |
| C-86 | Unchanged sections: with the app running, Save now twice without scanning or looting in between: the second import is noticeably quicker; the app's status (`last_addon_import.report.unchanged` in the status JSON) lists `itemStats` and `items`. Scan the AH, Save now: `itemStats` is no longer in that list (imported again). Upgrades for you and item names are as before | Import skips unchanged sections (sync Y1) |
| C-87 | Item stats kept: count the entries (the C-84 `/run` line) before and after a /reload, with the app running, a week after some entries were read: entries the app imported and that were read more than 7 days ago are gone, gear you wear stays (`/dump GoldIntelDB.itemStats["<id>::"]` for a worn item), the count stays at or under 20,000 | itemStats pruning (sync Y3) |
| C-88 | Database upgrade (migrations 17, 18): start the app on a copy of a real database from 0.17.2: the log says a pre-migration backup was made (Settings → Backups lists "pre-migrate"); if the log names removed repeated `loot_table_entry` rows, Farming still lists the same drop rates for those npcs/objects. `GET /api/db/health`: `plans.findings` empty, `strict_tables` has `db_slow_query`, no error | Migrations 17/18 |
| C-89 | Scan archive: after a full AH scan older than 10 days is pruned (or with `GOLDINTEL_RAW_RETENTION_DAYS=8` and a scan 9 days old), `<db>-archive/raw-YYYY-MM.csv.gz` exists (0600), `GET /api/db/health` → `archive.last_archived_day` is that scan's day; `python -m goldintel.cli archive-restore <file> --db <copy of the db>` reports the rows inserted, and a second run reports 0 | Raw-scan archive |
| C-90 | Health and upkeep: leave the app running with the dashboard closed for 15+ minutes: `GET /api/db/health` → `integrity.ok` true with its seconds, `upkeep.at` within the last 5 minutes, `wal_mb` well under 64 after an addon import (Save now with a big scan). Open the dashboard during a running check: it stops (`integrity_attempt.stopped`) and the page answers at once | DB health upkeep |
| C-91 | Item stats stubs: with the app running, scan the AH, Save now, wait for the import, /reload, wait ~40 s, Save now again. `/run local n,s=0,0 for _,e in pairs(GoldIntelDB.itemStats) do n=n+1 if not e.s then s=s+1 end end print(n,s)` shows most entries as stubs; `/dump GoldIntelDB.account.statsDb` is the id in `GoldIntelData.ack[<account>].db`. No hitch at login or while it runs. `GoldIntel.lua` in SavedVariables is clearly smaller (report the size). Scan again: stubbed items are not read again (`/dump GoldIntelDB.itemStats["<id>::"]` stays `{t,u}` with a new `u`); a worn item's entry still has `s`. Upgrades for you in the app lists the same in-game stats as before | itemStats stubs |
| C-92 | Stub guard: with stubs in the save, point the app at a new, empty database (or restore an older backup), let it import, /reload: the app's import warnings say "item stats: N reading(s) … not in this database"; in game the stub count (C-91 line) is 0 after the /reload and `GoldIntelDB.account.statsDb` is nil. Scan the AH and Save now: the items are read again and the app's Upgrades for you has their stats; after one more /reload stubbing resumes under the new database's id | Stubs re-sent to a new database |
| C-93 | Stubs and an older app: with the 0.17.2 app (its ack has no `db`), no entry is ever stubbed (stub count stays 0 over several sessions) | No stubs without a database id |

## Open — requires credentials or network
| # | Check |
|---|---|
| N1 | One live `sync-blizzard --ruleset pvp`: houses, item and commodity payloads parse with zero rejections; record the response headers' update cadence |
| N2 | Automatic now (`sources/house_match.py`): verify on the real data that your PvP Horde house matches with a clear margin (Settings → Blizzard houses) |
| N3 | One live auctionhouse.fyi read for `forever.pvp.horde.us`; check their terms before scheduled polling |
| N4 | One live Everloot sync (attribution saved and displayed) |
| N5 | Advisor with a real model: answers cite tool data and the grounding check reports zero unverified amounts on 10 test questions |
| N6 | Deposit: compare `C_AuctionHouse.CalculateCommodityDeposit` / `CalculateItemDeposit` on a few items against the configured model |

## Open — release engineering (needs the maintainer)
| # | Check |
|---|---|
| R1 | Windows code signing (GI-026): certificate bought and configured (`docs/WINDOWS.md` → Signing); one signed release published; an installed copy updates to it |
| R2 | `windows/requirements-build.txt` generated with hashes (`python tools/lock_build_deps.py`) and committed |
| R3 | GitHub Actions pinned by commit SHA (now by tag) |
| R4 | macOS: Keychain save through `security -i` confirmed on a Mac (Settings → API keys: save a key, then `security find-generic-password -s GoldIntel -a <KEY> -w` shows it; `ps` never shows it). A save that can't be read back now fails instead of using the argv form (GB-151) |
| R5 | macOS app (the CI job `macos` type-checks `GoldIntelApp.swift` with `swiftc -typecheck` and runs the Python and Lua suites on macOS, GI-028; the behaviour below still needs a Mac): open the app while the LaunchAgent restarts the service (prelaunch `kickstart -k`): the window waits for the new service and never loads from the old one (GB-119); a `target=_blank` link with a non-http(s) scheme (e.g. `file:`) is not opened, http(s) links open in the browser (GB-152) |
| L1 | Local sign-in (decision 8, GB-042) on every start path: the Mac app, the Windows launcher, the Chrome `--app` start and `python -m goldintel.cli open-dashboard` each open the dashboard signed in (no "unauthorised" page); a `watch --remote` client still pushes with its bearer token; a second browser without the one-time link gets the sign-in page |

## Open — hosted deployment
| # | Check |
|---|---|
| D1 | Docker image builds on the host (not buildable here: no Docker engine). The container layout and env were simulated locally: health check open, API 401 without token, dashboard sign-in works |
| D2 | Volume mounted at `/data`; the database survives a redeploy |
| D3 | Scheduled sync (`GOLDINTEL_SYNC_MINUTES`) runs and `last_scheduled_sync` shows no error |

## Open — addon ↔ app sync (bug hunt fixes, fix/appsync)
| # | Check |
|---|---|
| S1 | GB-013/021 mail identity: keep one sale mail in the box and open the mailbox ~20 times over a day: `#sales` grows by 1 only. Then take the gold of one sale and let an identical one (same item, stack, price) sell a few minutes later: both are recorded. The match window (`Mail.lua` MATCH_S = 60 s) assumes `daysLeft` is precise to seconds; if the client rounds it, widen MATCH_S |
| S2 | GB-013 migration (decision 4): after updating the addon with mail already in the box, the first mailbox visit records nothing new for mail recorded before the update |
| S3 | GB-004/025 cart: add a line in game, keep a dashboard Cart page open, /reload in game, then edit another line on that page: the in-game line survives in both places. Raise an in-game line's quantity and /reload: the app shows the new quantity |
| S4 | GB-026 cart full: with 100 lines in the app's cart, add one in game and /reload twice: the Gold Intel status shows "cart full (100 lines) ... not added" and, about 6 s after the login, the chat line "Last import by the app ... N cart line(s) not added: the app's cart is full" |
| S5 | GB-016 / C-23: how Forever writes `math.huge` / NaN into SavedVariables (`inf`, `-nan(ind)`, `1.#INF`): all are read and left out (Settings → import warnings say "bad values"), the rest imports |
| S6 | GB-014: log in to a mailbox with expiries of an item, open it, Post next on that item: it stops at the configured number of expiries |
| S7 | GB-031: Crafting tab "my recipes" selects the logged-in character (surnamed characters), and the materials mail plan types the plain name |
| S8 | GB-146 read-only mode: with saved data stamped by a newer Gold Intel (`GoldIntelDB.schema` above this addon's `EXPORT_SCHEMA`), log in: the chat says "This older version only reads it"; scan or open the mailbox, then /reload: `GoldIntel.lua` in SavedVariables is unchanged (same schema stamp, no new scans). Relies on WoW saving the global `GoldIntelDB` as it stands after PLAYER_LOGOUT |
| S9 | GI-112 / C-24: an item whose name came from the data repo or Blizzard with `|c...|r` markup shows as plain text in tooltips and every tab |

## Known limitations (documented, not bugs)
- Demand is an upper-bound estimate (cancellations look like sales).
- The skill-up model is the classic community formula and is unverified for Forever. Recipes need user-entered thresholds.
- Farming rankings use only your own sessions. Theoretical GPH (Farming Routes) requires your own speed and time per kill/gather; realised GPH counts coin plus AH sales matched to the looted items.
- Realized sales aren't yet matched to farming sessions ("Realized: not matched yet").
- Item icons aren't shown (quality-coloured names instead).
- The dashboard is plain JS and the API is stdlib, chosen deliberately for zero dependencies (see ARCHITECTURE §3).
- The remote (LAN) view is plain HTTP (no TLS): trusted home networks only.

# Gold Intel addon — setup and reference

## Install
1. Copy `addon/GoldIntel/` into `World of Warcraft/_forever_/Interface/AddOns/`, so the folder contains `GoldIntel.toc`.
2. Fully restart the game. New addon files are read at launch, not on `/reload`.
3. In the AddOns list, make sure **Gold Intel** is enabled. If the client says it's out of date, the TOC interface number has changed; see Troubleshooting.
4. Log in and type `/gi diag`. This prints which game APIs are available on your client. Entries shown as **fallback not needed** are older APIs that Forever has removed; the addon uses their modern replacements instead.

## Commands
| Command | Does |
|---|---|
| `/gi` | open or close the window |
| `/gi diag` | run diagnostics and print the results |
| `/gi start`, `/gi stop` | start or stop a farming session |
| `/gi save` | save data for Gold Intel now (reloads the UI); also loads the app's newest prices |
| `/gi options` | open the options panel (also Game Menu > Options > AddOns > Gold Intel, or right-click the minimap button) |
| `/gi panel` | show or hide the Gold Intel window at the AH |
| `/gi quick` | quick scan at the AH (your watchlist, shopping list, deals, flips and undercut items) |
| `/gi scan` | read your bags now, and the bank if it is open, then offer to save (also "Scan inventory" on the Farm tab) |
| `/gi selljunk` | sell grey items now (at a vendor) |
| `/gi reset` | put every Gold Intel window back in its default place, size and scale (nothing is deleted) |
| `/gi errors` | show the addon's last few errors in chat (useful when something misbehaves) |
| `/gi route` | start the farming route from the app (again: open the Route tab); `/gi route next`, `/gi route stop`, `/gi route map` |
| `/gi tooltip`, `/gi junk`, `/gi minimap`, `/gi reminder` | turn tooltip prices, automatic junk selling, the minimap button or the Neutral reminder on/off |

## What it records (and when)
| Data | Trigger | API |
|---|---|---|
| Character: name, class, race, level, faction, region | login | `UnitName`, `UnitClass`, `UnitRace`, `UnitFactionGroup`, `GetCurrentRegion` |
| Gold and every change, with context (vendor, AH, mail, loot, quest, trainer, repair, trade) | `PLAYER_MONEY` | `GetMoney` |
| Professions and skill | login, `SKILL_LINES_CHANGED` | `GetProfessions` + `GetProfessionInfo`; `C_TradeSkillUI.GetAllProfessionTradeSkillLines` + `GetProfessionInfoBySkillLineID` for First Aid and other secondaries |
| Known recipes with **exact reagents and quantities** | when you open a profession window | `C_TradeSkillUI.GetAllRecipeIDs`, `GetRecipeInfo`, `GetRecipeSchematic` |
| Bags (at login and when they change); bank (when opened) | — | `C_Container.*` (modern tabbed bank or classic containers, detected) |
| Vendor prices | when a merchant opens | `GetMerchantItemID` + `C_MerchantFrame.GetItemInfo` |
| Item names, quality, vendor price, class | whenever an item is seen | `C_Item.GetItemInfo` / `GetItemInfo` |
| AH prices (full scans) | Auctionator's scan; read through `Auctionator.API.v1` (no full scan of Gold Intel's own since 0.27) | `GetAuctionPriceByItemID`, `GetAuctionAgeByItemID`, `RegisterForDBUpdate` |
| Your active auctions (0.6.0+) | when the AH opens | `C_AuctionHouse.QueryOwnedAuctions` + `OWNED_AUCTIONS_UPDATED` |
| Auction mail (0.7.0+): sales with price, AH cut and buyer; purchases; expired/cancelled auctions | when you open the mailbox (nothing is taken or deleted) | `GetInboxHeaderInfo`, `GetInboxInvoiceInfo`, `GetInboxItem` |
| Listings from any AH search (0.7.0+), saved as a partial scan | when search results arrive (yours, Blizzard's, quick scan) | `COMMODITY_SEARCH_RESULTS_UPDATED`, `ITEM_SEARCH_RESULTS_UPDATED` |
| Farming loot | during a session, as bag-count increases (not while a vendor/mail/AH/trade/bank window is open) | `BAG_UPDATE_DELAYED` |

**It never:** sends addon messages or makes network calls, and never buys, posts, cancels, searches, scans or sends mail on its own: each is one press of yours (below). It reads auction owner names only to recognise your own listings in a scan, and it saves the buyer or seller named in your auction mail; the app stores only a keyed hash of that name, never the name (`docs/PRIVACY.md`).

## The Gold Intel window (0.10.0)
One window for everything: `/gi`, the minimap button, or open the Auction House (it docks beside the AH and goes back where it was when you close it). First open shows a 3-step guide (Settings → Show the guide).
- **Header badges:** gold, this session (+/- since login), auctions sold today, auctions listed, undercuts, cart items left and how old the prices are. Click one to jump to it. **-** makes the window compact (badges and action bar only).
- **Sidebar:** Home, Buy (Deals, Neutral <-> Faction, Vendor), Cart, Sell, My auctions, Snipe, Scan, Farm, Route, Settings. **<<** shows icons only.
- **Action bar:** the gold button does the next thing on the page, one press each: buy, post, cancel/check, take a snipe, start a scan, start/stop a session or route. It shows your key binding. The second button: Quick scan, Skip, Start sniper, Next stop... A status line and a progress bar show where you are (checked 3 of 8, bought 10 of 15, posted 4 of 9).
- **Lists:** a search box, filter chips (e.g. 1g+ profit, To buy here, Trade goods / Consumables / Gear, Needs attention, Vendor / Flip / Resale) and a sort chip, remembered per list. Rows have item icons, quality colours and a profit bar; hover for market value, 30-day median, lowest listed, sales per day, the app's signal and the vendor price. **Right-click** a row: search the AH, add to cart, hide it on this list, or get a link to open it in the app.
- **Posting a group:** on Sell, filter by search or item type: **Post next** then posts only that group, one press per item.
- **Cart:** grouped like the app's Cart page (Neutral <-> Faction, Resale flip, Crafting materials...). Items you add in game go to the app with your next save. Adding an item that is already in the cart at that house (the app's line too) changes that line's quantity and limit and says so in chat; it doesn't add a second line. Cart rows don't offer "Add to cart" on right-click. A line for one variant of a gear item ("(one variant)") buys only that suffix when the AH listing's link shows it.
  - **Clicking a cart line opens it in Blizzard's AH window** (on by default; Options → "Show the item in Blizzard's AH window"). Blizzard's window makes the one search for your press, and for materials its quantity box is filled with what the line still needs — never more than what's listed at or under the line's limit. A strip under Blizzard's window shows "Cart: buy N more … (bought X of Y) · up to P each", and turns red when Blizzard's quantity is more than the cart needs, when the cheapest is over your limit, or when the line is done ("Anything more is over your cart"). You can buy with Blizzard's Buy Now or with Gold Intel's Buy (its button says exactly how many, e.g. "Buy 7x"): both count toward the cart line. Gear is one auction at a time in Blizzard's window: pick ones at or under the limit; each one bought is counted. If the client refuses Blizzard's window, the option turns itself off and says so in chat; `/gi diag` shows how the quantity was set.
- **Settings:** window size, background, lock, compact, sidebar icons, bag colours, sale pop-ups, the guide, and **Show hidden items**.
- **Minimap button:** left-click opens; right-click is a quick menu (cart, sniper, route, farming session, save, options).
- **Sold pop-up:** when the game says an auction sold, a toast shows what you listed it at; it also counts toward Sold today.
- **Send crafting materials:** with a saved crafting plan (app → Crafting Profits), the mailbox shows **Send to <crafter>**: one press mails that character the plan's materials from this character's bags (up to 12 stacks a mail, only what they still need; postage applies). Press again for the next crafter. Sent amounts are remembered per plan.
- **Mailbox:** **Collect all** (gold and items, skipping cash-on-delivery mail) or **Collect cart items** (only items on your cart). One press starts it; it stops when bags are full or you close the mailbox.
- **Bag colours:** a small mark on bag items: green = auction it, gold = vendor it, purple = disenchant it (same verdict as the tooltip).

## Farming route on your world map (0.8.0)
In the app: **Farming Routes** → tick mobs/nodes → **Plan route** → **Show in game**. In WoW: **Save now** (or `/reload`), then `/gi route` or **Start route** on the Route tab.
- The world map shows the route on the zone's own map: numbered stops in walking order joined by a gold line; the stop you're heading to is green. Hover a stop for what's there; click it to go there next.
- You get the game's own waypoint arrow and distance to the next stop (where this client has it), plus a small tracker with a direction arrow, the distance and **Skip stop** / **Map**. Arriving within ~35 yards moves you to the next stop, round the loop. It starts at the stop nearest to you.
- A stop covers the spots within about 80 yards of it: work them, then follow the arrow.
- Turn the world-map drawing off in Options ("Show your farming route on the world map").

## Fast loading (0.8.0)
WoW reads and writes the whole saved-data file at every login, `/reload` and save. Once the app has imported a save, it tells the addon (through GoldIntelData.lua) and the addon drops what the app already has: AH scans, gold changes, finished farming sessions, recorded mail and positions. Item names, vendors, drop counts and settings stay. In a test with 10 stored full scans the file went from 3.6 MB to 0.3 MB (parsing 93 ms → 8 ms). Each WoW account's data is tracked separately, and nothing is dropped unless the app confirmed it imported that save. The app's confirmation names any scan it could not store (for example a scan without a faction); those scans stay in your save, and an import that failed confirms nothing, so everything stays for the next try. **Settings** shows the app's last import (scans, listings, mail, anything skipped) and what was cleaned up.

Scans are kept until the app has imported them (no longer only the last two). If the stored scans grow past 32 MB, the oldest are dropped, search batches first, with a message in chat and a count in Settings. **Delete stored scans** asks for a second press, because it deletes scans the app hasn't imported.

## In game (0.7.0)
The app writes **GoldIntelData.lua** into this addon's folder whenever prices change (Settings → In-game data shows when). WoW reads it at login and every UI reload, so after `/gi save` you see the newest data.

- **Tooltips:** market value, the cheapest listing (from the app or your own search this session), the 30-day median, demand (units/day, an upper bound), the signal, the Neutral AH price, craft cost/profit for items you can make, and vendor prices. Hold **Shift** for a full stack. At a Neutral AH the tooltip switches to Neutral prices.
- **At the AH** the Gold Intel window docks beside it (see above). Click a row: the AH searches for it and shows how many are listed at or below the target price and what they'd cost.
- **Quick scan** (button in the panel, or `/gi quick`): searches your important items one after another, one search per press. If this client only allows one search per click, the quick scan stops and says so; click the rows instead.
- **Posting helper:** put an item in Blizzard's sell form and a box next to the AH suggests a price (1c under the cheapest other seller, but never chasing a dump far below the usual price) with **Use** to fill it in. You click Post.
- **Undercuts:** after a search, or Auctionator's scan, your listings that someone has undercut are listed under **Mine** (and mentioned in chat).
- **Profession window:** a panel beside it lists your recipes by profit, with cost and profit; click one to open it.
- **Mail:** sales, purchases and expired auctions are recorded when you open the mailbox and appear in the app (Gold Ledger → Auction sales, and on item pages).
- **Action times (0.22.0):** the time of each post, purchase, mail take and auction-house open/close is kept per character (the newest 500, about 7 KB) so the app can rank trades by gold per hour of your own time. Recorded after the game's own calls; no extra press or action is added.
- **Neutral reminder:** entering Gadgetzan, Booty Bay or Everlook with Neutral prices older than 6 hours prints a reminder to scan.
- **Junk:** grey items are sold when you open a vendor (total in chat). If the client blocks this, it turns itself off and says so.
- **Minimap button:** left-click opens the window, right-click opens the quick menu, drag to move.

## Scanning (Auctionator)
- **From 0.27:** Gold Intel no longer scans the whole Auction House itself. Full scans are **Auctionator's**:
  install Auctionator and use its Full Scan. Gold Intel reads Auctionator's prices through Auctionator's public API
  (`Auctionator.API.v1`), feature-detected; it is not yet verified on the Forever client.
- **Tooltips:** for an item the app's file has no price for, Gold Intel shows Auctionator's price with its age,
  labelled as Auctionator's (option: *...including Auctionator's price*).
- **Undercuts:** when the AH opens and whenever Auctionator's database updates (its scan finished), your auctions at
  that house are checked against Auctionator's lowest price. Only a price strictly under yours counts: Auctionator
  gives one lowest price, which may be your own auction, so a matching price is not flagged. A search at the AH
  gives the live picture.
- **Your Auctionator scans reach the app:** when Auctionator's scan finishes, Gold Intel asks Auctionator's API for
  the price of every item it knows (the app's items for that house and the items your account has seen), a few
  hundred per frame, and keeps those Auctionator scanned that day, per house (a scan at Gadgetzan / Booty Bay /
  Everlook is kept as Neutral). Where that scan is newer than the app's prices, tooltips ("Your Auctionator scan")
  and profession profits use it. Your next save sends it to the app: the Umbral Market page and an item's Umbral tab
  show it as **Your scan**, with its age. Auctionator's own save file is never read (its price database is stored in
  a private packed format).
- **Auctionator's cancel scan** (its Cancelling tab) searches each item you have listed. The game shares those
  search results with every addon, so Gold Intel reads them too: your undercut auctions are listed under **Mine**,
  with your own listings told apart from other sellers', and announced in chat once per item per AH visit. The
  tooltip shows the lowest other seller from that search ("Lowest (search here)").
- **Tooltip not showing a price?** `/gi price` followed by an item link (shift-click the item) or an item id says
  what Gold Intel knows about it: whether the app's file is loaded and for which houses, the app's price, Auctionator's
  price and age, and the last search here.
- **Quick scan** (action bar on the Scan page, or `/gi quick`) still searches your important items, one search per
  press. What your searches show is stored and sent to the app with your next save, as before.
- The app's market prices come from its own sources (Umbral Market, Blizzard snapshots, Forever AH), not from the
  addon.

## Positions for farming routes
- From 0.4.0 the addon notes where you are when you loot a gathering node or a mob (node/mob id, map, your x/y), merged per ~1% map cell, up to 6,000 spots. It also records the names of maps you visit. Positions are skipped inside instances.
- From 0.5.0 it counts what each node/mob dropped: loot windows opened, how often each item appeared and how many. Re-opening the same corpse or node isn't counted twice. These become your own drop rates and stack sizes in Farming Routes.

## Saving to Gold Intel
WoW writes addon data to disk only on a UI reload, logout or exit. When a scan or farming session finishes, the addon asks **"Save it to Gold Intel now?"**. Click **Save now** for a one-second UI reload, after which the dashboard updates on its own. The prompt waits until item names have loaded, so both are saved together. Turn the prompt off in the addon's Settings tab; `/gi save` or any **Save now** button does the same thing.

## Item names
Item names come from the AH data when the game already has them. For the rest, the addon asks the game client in the background (about 250 items per second); the Scan tab shows how many are left. Older stored scans are backfilled at login.

## Export
Data is written to `WTF/Account/<ACCOUNT>/SavedVariables/GoldIntel.lua` when you log out, exit, or `/reload` (there's a "Save now" button). The companion imports that file. The export format is versioned (`schema = 2`: mail records carry their occurrence `k` so identical mails are each recorded, and your auction lines carry the unit price; the app reads 1 and 2 and refuses a newer one with a message). The app's file GoldIntelData.lua is versioned too (`v = 2`); an addon that is older than the file says so instead of misreading it.

## Troubleshooting
- **"GoldIntel has been blocked from an action only available to the Blizzard UI" when pressing Esc:** fixed in 0.3.1. Earlier versions used Blizzard's shared popup and Esc-to-close lists, which taints Blizzard's Escape handling on Forever's client. Update the addon and restart WoW.
- **"Out of date":** after a patch, update `## Interface:` in `GoldIntel.toc` to the new value (`/dump select(4, GetBuildInfo())`), or enable out-of-date addons.
- **No recipes:** open each profession window once per character.
- **Scanner button disabled:** the AH must be open and the cooldown must be at zero.
- **Errors:** the last 50 are stored in the export (`errors`) and counted in the Settings tab.

## Verification status
The addon runs in the WoW: Forever client and is tested outside it by `tools/luarun.py` (a WoW API mock) and a structural Lua lint (`tools/lua_lint.py`). The checks that still need the client are listed in `RELEASE_CHECKLIST.md`.

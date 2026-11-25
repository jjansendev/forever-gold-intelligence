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
| `/gi panel` | show or hide the Gold Intel panel at the AH |
| `/gi quick` | quick scan at the AH (your watchlist, shopping list, deals, flips and undercut items) |
| `/gi selljunk` | sell grey items now (at a vendor) |
| `/gi tooltip`, `/gi junk`, `/gi minimap`, `/gi reminder` | turn tooltip prices, automatic junk selling, the minimap button or the Neutral reminder on/off |

## What it records (and when)
| Data | Trigger | API |
|---|---|---|
| Character: name, class, race, level, faction, region | login | `UnitName`, `UnitClass`, `UnitRace`, `UnitFactionGroup`, `GetCurrentRegion` |
| Gold and every change, with context (vendor, AH, mail, loot, quest, trainer, repair, trade) | `PLAYER_MONEY` | `GetMoney` |
| Professions and skill | login, `SKILL_LINES_CHANGED` | `GetProfessions` + `GetProfessionInfo`; `C_TradeSkillUI.GetAllProfessionTradeSkillLines` + `GetProfessionInfoBySkillLineID` for First Aid and other secondaries |
| Known recipes with **exact reagents and quantities** | when you open a profession window | `C_TradeSkillUI.GetAllRecipeIDs`, `GetRecipeInfo`, `GetRecipeSchematic` |
| Bags (login/logout); bank (when opened) | — | `C_Container.*` (modern tabbed bank or classic containers, detected) |
| Vendor prices | when a merchant opens | `GetMerchantItemID` + `C_MerchantFrame.GetItemInfo` |
| Item names, quality, vendor price, class | whenever an item is seen | `C_Item.GetItemInfo` / `GetItemInfo` |
| AH scan | when you click Scan / Start scan, or on opening the AH if auto-scan is on | `C_AuctionHouse.ReplicateItems` + `GetReplicateItemInfo` |
| Your active auctions (0.6.0+) | when the AH opens | `C_AuctionHouse.QueryOwnedAuctions` + `OWNED_AUCTIONS_UPDATED` |
| Auction mail (0.7.0+): sales with price, AH cut and buyer; purchases; expired/cancelled auctions | when you open the mailbox (nothing is taken or deleted) | `GetInboxHeaderInfo`, `GetInboxInvoiceInfo`, `GetInboxItem` |
| Listings from any AH search (0.7.0+), saved as a partial scan | when search results arrive (yours, Blizzard's, quick scan) | `COMMODITY_SEARCH_RESULTS_UPDATED`, `ITEM_SEARCH_RESULTS_UPDATED` |
| Farming loot | during a session, as bag-count increases (not while a vendor/mail/AH/trade/bank window is open) | `BAG_UPDATE_DELAYED` |

**It never:** buys, posts, cancels, sends mail or addon messages, reads other players' names, or makes network calls. Auction owner and bidder fields are not read.

## In game (0.7.0)
The app writes **GoldIntelData.lua** into this addon's folder whenever prices change (Settings → In-game data shows when). WoW reads it at login and every UI reload, so after `/gi save` you see the newest data.

- **Tooltips:** market value, the cheapest listing (from the app or your own search this session), the 30-day median, demand (units/day, an upper bound), the signal, the Neutral AH price, craft cost/profit for items you can make, and vendor prices. Hold **Shift** for a full stack. At a Neutral AH the tooltip switches to Neutral prices.
- **Gold Intel panel at the AH** (right of the AH window): tabs **Deals** (BUY signals), **Flips** (Neutral ⇄ Faction items to buy at *this* house), **Vendor** (AH → vendor and vendor → AH), **Shopping** (the list from the app's Shopping List page) and **Mine** (where you've been undercut). Click a row: the AH searches for it, and the panel shows how many are listed at or below the target price and what they'd cost. You buy with Blizzard's buttons.
- **Quick scan** (button in the panel, or `/gi quick`): searches your important items one after another, when the full scan is on its 15-minute cooldown. If this client only allows one search per click, the quick scan stops and says so; click the rows instead.
- **Posting helper:** put an item in Blizzard's sell form and a box next to the AH suggests a price (1c under the cheapest other seller, but never chasing a dump far below the usual price) with **Use** to fill it in. You click Post.
- **Undercuts:** after a full scan or a search, your listings that someone has undercut are listed under **Mine** (and mentioned in chat).
- **Profession window:** a panel beside it lists your recipes by profit, with cost and profit; click one to open it.
- **Mail:** sales, purchases and expired auctions are recorded when you open the mailbox and appear in the app (Gold Ledger → Auction sales, and on item pages).
- **Neutral reminder:** entering Gadgetzan, Booty Bay or Everlook with Neutral prices older than 6 hours prints a reminder to scan.
- **Junk:** grey items are sold when you open a vendor (total in chat). If the client blocks this, it turns itself off and says so.
- **Minimap button:** left-click opens the window, right-click opens options, drag to move.

## Scanner
- **From 0.6.0:** a **Scan** button sits next to the Auction House window. Left-click scans; right-click turns **auto-scan** on or off (on by default: a scan starts by itself when you open the AH and the 15-minute cooldown has passed). Hover it for the cooldown.
- Or open the **Scanner** tab in the addon window and click **Start scan**.
- The full scan uses `ReplicateItems`. On Mainline that call allows one scan per 15 minutes per account, so the addon tracks your last successful scan and shows a countdown. The Forever throttle hasn't been verified; diagnostics will reveal it.
- Results are read in small chunks (up to 500 rows and about 8 ms per frame) so the game stays smooth. The progress bar shows rows read out of the total.
- A row that can't be read (unexpected or hidden "secret" value) is skipped and counted, never fatal. When the scan ends, chat shows how many rows were skipped and the first error, so it can be reported.
- If reading stops advancing for 15 seconds, the scan is saved as `partial` with the row it stopped at. It never hangs.
- **States:** `requesting` → `receiving` → `complete`; `partial` if you close the AH while it's reading or reading stalls; `failed` if the server doesn't respond within 90 s.
- Partial scans are imported as partial. They never count as evidence that an item sold out.
- **Neutral house:** scans taken at the Neutral auction house (Gadgetzan, Booty Bay, Everlook; 15% cut) are stored as a separate market, e.g. `forever.us.pvp.neutral`. The addon detects it two ways: the town you're in, and whether the auctioneer has no Alliance/Horde faction. The Scanner tab shows **"Neutral house"** when it's detected — check it before scanning. The import note records which signal was used. Neutral prices only come from your own scans; auctionhouse.fyi and the Blizzard API don't cover that house.

## Positions for farming routes
- From 0.4.0 the addon notes where you are when you loot a gathering node or a mob (node/mob id, map, your x/y), merged per ~1% map cell, up to 6,000 spots. It also records the names of maps you visit. Positions are skipped inside instances.
- From 0.5.0 it counts what each node/mob dropped: loot windows opened, how often each item appeared and how many. Re-opening the same corpse or node isn't counted twice. These become your own drop rates and stack sizes in Farming Routes.

## Saving to Gold Intel
WoW writes addon data to disk only on a UI reload, logout or exit. When a scan or farming session finishes, the addon asks **"Save it to Gold Intel now?"**. Click **Save now** for a one-second UI reload, after which the dashboard updates on its own. The prompt waits until item names have loaded, so both are saved together. Turn the prompt off in the addon's Settings tab; `/gi save` or the Export tab's button do the same thing.

## Item names
Item names come from the AH data when the game already has them. For the rest, the addon asks the game client in the background (about 250 items per second); the Scanner tab shows how many are left. Older stored scans are backfilled at login.

## Export
Data is written to `WTF/Account/<ACCOUNT>/SavedVariables/GoldIntel.lua` when you log out, exit, or `/reload` (there's a "Save now" button). The companion imports that file. The export format is versioned (`schema = 1`).

## Troubleshooting
- **"GoldIntel has been blocked from an action only available to the Blizzard UI" when pressing Esc:** fixed in 0.3.1. Earlier versions used Blizzard's shared popup and Esc-to-close lists, which taints Blizzard's Escape handling on Forever's client. Update the addon and restart WoW.
- **"Out of date":** after a patch, update `## Interface:` in `GoldIntel.toc` to the new value (`/dump select(4, GetBuildInfo())`), or enable out-of-date addons.
- **No recipes:** open each profession window once per character.
- **Scanner button disabled:** the AH must be open and the cooldown must be at zero.
- **Errors:** the last 50 are stored in the export (`errors`) and counted in the Settings tab.

## Verification status
The addon passes a structural Lua lint (`tools/lua_lint.py`). It has **not yet been run in the game client.** See `RELEASE_CHECKLIST.md`, items A1–A8, for the in-client checks to do before relying on it.

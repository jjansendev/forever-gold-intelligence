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
| `/gi save` | save data for Gold Intel now (reloads the UI) |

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
| Farming loot | during a session, as bag-count increases (not while a vendor/mail/AH/trade/bank window is open) | `BAG_UPDATE_DELAYED` |

**It never:** buys, posts, cancels, sends mail or addon messages, reads other players' names, or makes network calls. Auction owner and bidder fields are not read.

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

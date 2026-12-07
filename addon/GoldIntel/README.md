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
| `/gi quick` | the next quick-scan search (one per press) |
| `/gi selljunk` | sell up to 10 grey items at an open merchant |
| `/gi size` | how big the saved data is |
| `/gi cart clear` | empty the cart (asks first; the app's cart loses the same lines with your next save) |

## What it records (and when)
| Data | Trigger | API |
|---|---|---|
| Character: name, class, race, level, faction, region | login | `UnitName`, `UnitClass`, `UnitRace`, `UnitFactionGroup`, `GetCurrentRegion` |
| Gold and every change, with context (vendor, AH, mail, loot, quest, trainer, repair, trade) | `PLAYER_MONEY` | `GetMoney` |
| Professions and skill | login, `SKILL_LINES_CHANGED` | `GetProfessions` + `GetProfessionInfo`; `C_TradeSkillUI.GetAllProfessionTradeSkillLines` + `GetProfessionInfoBySkillLineID` for First Aid and other secondaries |
| Known recipes with **exact reagents and quantities** | when you open a profession window | `C_TradeSkillUI.GetAllRecipeIDs`, `GetRecipeInfo`, `GetRecipeSchematic` |
| Bags (login/logout, incl. the reagent bag where the client has one); bank (when opened, and again when its slots change while open) | — | `C_Container.*` (modern tabbed bank or classic containers, detected) |
| Vendor prices | when a merchant opens | `GetMerchantItemID` + `C_MerchantFrame.GetItemInfo` |
| Item names, quality, vendor price, class | whenever an item is seen | `C_Item.GetItemInfo` / `GetItemInfo` |
| AH scan | **only when you press** the AH's Gold Intel scan button or Start full scan | `C_AuctionHouse.ReplicateItems` + `GetReplicateItemInfo` |
| Your auctions | when the AH sends them (its Auctions tab, a post or cancel), or on your first My auctions press of a visit | `QueryOwnedAuctions`, `GetOwnedAuctionInfo` |
| Farming loot | during a session, bag-count increases while a loot window is open (or just closed), not while a vendor/mail/AH/trade/bank window is open | `LOOT_OPENED`/`LOOT_CLOSED`, `BAG_UPDATE_DELAYED` |

## One press, one action
Every Auction House request (full scan, search, sniper page, quick-scan step, reading your auctions,
post, confirm, cancel, buy) runs only on your press of a Gold Intel button, list row, key binding or
slash command, and **one request per press** (`Press.lua` refuses a second one and anything from a
timer or event). Idling at the AH sends nothing. The same goes for the rest:
- **Sniper:** Start sniper reads the first page; each Next press reads one more page, or starts the next round.
- **Quick scan:** each press searches the next item on the list.
- **Scan reminder** (off by default): when the AH opens and a full scan is possible, the button says "Scan available" and, with the reminder on, chat tells you once. The scan waits for your press.
- **Post / cancel / buy** count only when the AH confirms them (`AUCTION_HOUSE_AUCTION_CREATED`, `AUCTION_CANCELED`, `AUCTION_HOUSE_PURCHASE_COMPLETED`); an error or no answer within 15 s is reported and nothing is counted. A post the AH asks you to confirm takes one more press.
- **Sell junk:** a button beside the merchant window; each press sells up to 10 grey items.
- **Send crafting materials:** press 1 attaches, press 2 sends that one mail; only what the game shows attached is counted as sent.
- **Mail collection** (Collect all / cart items) is one press that then takes one mail item every 0.35 s; the one-press rule as written covers sends.
- If the client refuses a Gold Intel call (`ADDON_ACTION_FORBIDDEN` or `ADDON_ACTION_BLOCKED`), the feature stops, says why, and `/gi diag` lists it.
- Gold Intel doesn't drive Blizzard's AH window by default (no `SetDisplayMode` / `StartSearch`): Blizzard's window doesn't list a search an addon sends, so the clicked row shows it instead ("searching…", then "N listed · cheapest X · N under limit", or "no answer from the AH"), the action bar's Buy takes that item, and `/gi diag` prints the last search. An option types the searched item's name into Blizzard's search box (no request). The experimental option "Show the item in Blizzard's AH window" (off by default) asks Blizzard's window to open the item (`AuctionHouseFrame:SelectBrowseResult`): Blizzard's search is then the press's one request instead of Gold Intel's; it turns itself off if the client blocks it.
- **Cart page:** every line of the app's cart, by house: the house you're at first (by group), then each other house under its heading ("Buy at the Alliance AH: N lines · you're at Neutral"; a faction house your character can't use is marked), then vendor reminders. A click on another house's line searches nothing and says where to buy it. "To buy here" hides the other houses' rows, not their headings. After **Send to game** in the app, type `/reload`: WoW reads the app's file only at login or /reload (the line under the search box shows the file's time).
- **Capital split:** with the app's "Fit to my capital" on at Send to game, each line comes with the split's quantity ("N of M"); Buy stops at N. "Fit to my gold" in game divides what's left of those.

**It never:** sends addon messages or makes network calls. It buys, posts, cancels and mails only on your press, as above. It reads auction owner names only to recognise your own listings in a scan, and it stores the buyer or seller named in your auction mail.

## Guided session and the buy-now line
- **Home → Start session** (with the app's Opportunities board loaded): the board's trades you can start at this
  house (bought here with a buy limit; not crafts or vendor buys), best first, up to 8, go into your cart; an item
  already in the cart keeps its line. At the Auction House each **Search next** (or your Next key) searches the
  current trade with what's left to buy, and **Buy** buys under its limit, one press each. **Skip** moves on;
  **Stop session** ends it and prints what was bought and the board's expected profit for it (an estimate).
- **Profit if bought now:** hovering a listing in Blizzard's AH window adds what one unit makes after the cut,
  here or at the other house (whichever is more), and whether its price is within your board's buy limit.
  Options → "...including the profit if you buy the listing under the mouse". Read from the row's own data; nothing
  is clicked or sent.

## Cart lines and what they're for
Every cart line keeps its purpose (the app's group): lines you add in game from the Deals tab, the Craft tab
(Crafting materials) or a guided session (the board's kind) are labelled the same way in game and in the app.
A **To disenchant** line: the strip under Blizzard's window says "to disenchant", the item's tooltip says "Your
cart: to disenchant", and the units you bought on it are held back on the Sell tab (Post next never posts them)
until your Disenchant Tracker records that many disenchants of that item.

## Scanner
- Open the Auction House and click **Scan available** (the Gold Intel button beside the AH) or **Start full scan** on the Scan page. One press, one scan.
- The full scan uses `ReplicateItems`. On Mainline that call allows one scan per 15 minutes per account, so the addon tracks your last successful scan and shows a countdown. The Forever throttle hasn't been verified; diagnostics will reveal it.
- Results are read in small chunks (up to 500 rows and about 8 ms per frame) so the game stays smooth. The progress bar shows rows read out of the total.
- A row that can't be read (unexpected or hidden "secret" value) is skipped and counted, never fatal. When the scan ends, chat shows how many rows were skipped and the first error, so it can be reported.
- If reading stops advancing for 15 seconds, the scan is saved as `partial` with the row it stopped at. It never hangs.
- **States:** `requesting` → `receiving` → `complete`; `partial` if you close the AH while it's reading or reading stalls; `failed` if the server doesn't respond within 90 s.
- Partial scans are imported as partial. They never count as evidence that an item sold out.

## Saving to Gold Intel
WoW writes addon data to disk only on a UI reload, logout or exit. When a scan or farming session finishes, the addon asks **"Save it to Gold Intel now?"**. Click **Save now** for a one-second UI reload, after which the dashboard updates on its own. The prompt waits until item names have loaded, so both are saved together. Turn the prompt off in the addon's Settings tab; `/gi save` or any **Save now** button does the same thing.

## Item names
Item names come from the AH data when the game already has them. For the rest, the addon asks the game client in the background (about 250 items per second); the Scan tab shows how many are left. Older stored scans are backfilled at login.

## Export
Data is written to `WTF/Account/<ACCOUNT>/SavedVariables/GoldIntel.lua` when you log out, exit, or `/reload` (there's a "Save now" button). The companion imports that file. The export format is versioned (`schema = 2`; the app reads 1 and 2).

## Troubleshooting
- **"Out of date":** after a patch, update `## Interface:` in `GoldIntel.toc` to the new value (`/dump select(4, GetBuildInfo())`), or enable out-of-date addons.
- **No recipes:** open each profession window once per character.
- **Scanner button disabled:** the AH must be open and the cooldown must be at zero.
- **Errors:** the last 50 are stored in the export (`errors`) and counted in the Settings tab.

## Verification status
The addon passes the Lua 5.1 lint and the offline tests (`python3 tools/luarun.py`). It loads and scans in the game client (2026-11-24). Which AH calls Forever restricts, the events it raises, `needsConfirmation`, and the window layout at UI scale 1 still need checking in the client: see `docs/RELEASE_CHECKLIST.md`, items A1–A8 and C-02…C-21.

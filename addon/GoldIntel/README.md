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
| `/gi demand` | the app's demand jumps at this house: items whose estimated sales a day jumped, and whether the price has moved yet |
| `/gi quick` | the next quick-scan search (one per press) |
| `/gi scan` | read your bags now, and the bank if it is open, then offer to save (also "Scan inventory" on the Farm tab) |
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
| Bags (at login and when they change, incl. the reagent bag where the client has one); bank (when opened, and again when its slots change while open) | — | `C_Container.*` (modern tabbed bank or classic containers, detected) |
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

## The window at a glance
The window uses the Gold Intel app's colours: dark neutral surfaces and borders, with gold only for the title,
the active page or tab marker, a selection and the main button. Green and red are profit and loss, and a
profit or loss always has its sign too (`+1g 20s`, `-45s`).
- **Top line:** your character, your gold, how old the prices are for the house you stand at (green: fresh,
  under 6 h; amber: ageing; red: stale, over 12 h or no current scan, when the app values from medians), and
  what is waiting to be saved ("Unsaved 3": hover for what; click for Save now). Under it: this session, sold
  today, listed, undercut and the cart; click one to jump there.
- **Home:** tiles for the last scan, sales, undercuts and farming; one line per house in the app's data with
  the age of its newest scan; then **Best trades here** (or the house's deals) and the guided session buttons.
- **Trade lists** (Home, Buy → Deals / Neutral ⇄ Faction / Vendor): the app's column order, item, buy, sell,
  profit, ROI, confidence, data age (Home's board: buy, profit, per day, days, confidence), numbers
  right-aligned. A narrow window drops columns, least important first (age, confidence, ROI, sell; profit
  stays); the row's tooltip always has everything.
- **Details:** clicking a row on Home opens its details inside the window, above the action bar: the plan, the
  numbers, **Add to cart** (the in-game cart; no Auction House request) and **Search** (one press, one search,
  at the house the trade is bought at, while the Auction House is open). A row you can start here is still
  searched by the click itself, as before. Home's tiles fold away while the panel is open. The x closes the
  panel; leaving the page closes it too. With the
  window hidden or compact, the plan is printed to chat instead.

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
Data is written to `WTF/Account/<ACCOUNT>/SavedVariables/GoldIntel.lua` when you log out, exit, or `/reload` (there's a "Save now" button). The companion imports that file. The export format is versioned (`schema = 3`; the app reads 1, 2 and 3).

**Format 3**: the only change from 2 is in the item stats cache (`GoldIntelDB.itemStats`, Gear.lua). Each entry's stats `s` are saved under short codes instead of the game's long keys: `ITEM_MOD_INTELLECT_SHORT` → `INT`, `RESISTANCE0_NAME` → `ARM`, `ITEM_MOD_SPELL_HEALING_DONE_SHORT` → `HEAL`, … (the full table is `ns.STAT_CODES` in Gear.lua and `core/goldintel/companion/statcodes.py`; a test keeps them identical). A key without a code is saved as the game gave it. New readings are written short; entries an older version saved are converted 250 per frame starting 20 s after login (and any entry is converted when it is seen again), so a file can hold both forms for a while. Both the addon (`ns.itemStatValue`, `ns.itemStatsLong`) and the app read both forms; the app stores the game's own keys in `item_link_stats` as before. Measured on a copy of a real 7.4 MB save: the itemStats section goes from 5.70 MB to 4.60 MB (−19 %), the file from 7.42 MB to 6.33 MB.

Compatibility: an app that reads only formats 1–2 refuses a format-3 save with "update the app" (nothing is imported or deleted; the addon keeps everything until an app that reads it acknowledges it). An older addon that finds a format-3 save runs read-only and leaves it untouched (GB-146). The current app still reads formats 1 and 2.

**Item stats kept** (Gear.lua `ns.pruneItemStats`, at load and whenever the read queue empties). What the cache is for: the app's Upgrades for you page reads `item_link_stats`, which keeps every reading the app imported; in game an entry only saves asking the client again during the 7 days after its reading (`STATS_REREAD_S`). So: an entry the app has imported (reading time up to the app's acknowledgement) whose reading is older than 7 days is dropped (it has no use left: its next sighting reads it again either way); over the cap (`ns.itemStatsCap` = 20,000) the newest by last seen stay (trimmed to 95 % of the cap, so the sort that needs runs about once per 1,000 new readings instead of after every burst of reads), but entries the app hasn't imported yet go after those it has, and the variants your characters wear are never evicted. Without the app (no acknowledgement) it is the plain newest-20,000-by-last-seen as before. The numbers behind keeping 20,000 (a copy of a real save, 2026-12-08): 20,000 entries (the cap was full), every one seen within the last 4.6 hours (`u`), readings 0–9.3 days old (`t`; median 0.95 days, 46 older than 7 days), 4,444 distinct items in 20,000 variants (15,569 with a random suffix or bonus ids), all imported by the app. The cache is in active use up to its cap, so a lower cap would only make the next AH scan read the same items again; the 7-day rule drops what is truly stale.

**Stubs** (format 3, Gear.lua): once the app has acknowledged an item stats entry (its reading time is at or before the ack), the game only needs to remember "read at `t`, last seen at `u`" so it doesn't ask the client again during the 7-day window. So the entry is cut down to `{ t, u }` with no `s`: a stub. It happens in the same background walk as the conversion (250 entries per frame, starting 20 s after login), never in read-only mode, and never without the app. Kept whole: entries the app hasn't acknowledged yet and the variants your characters wear. Nothing else in the addon reads the cache's fields (only Gear.lua touches `GoldIntelDB.itemStats`). A stub older than 7 days is dropped by the rule above, and a stub seen again after 7 days is read again in full.

The app's database is then the only full copy, so there is a guard on both sides:
- Every ack now names the app database that made it (`GoldIntelData.ack[account].db`, a random id stored in the database as `db.id`). The addon stubs only under an ack that carries this id (an older app writes none, so nothing is ever stubbed for it) and remembers which database its stubs belong to (`GoldIntelDB.account.statsDb` / `statsT`).
- At load (`ns.verifyItemStubs`), if the ack is missing, comes from another database, has gone back in time (a restored backup) or asks for a resend, every stub is deleted: those items are read again the next time they are seen and the next save carries them whole.
- The importer never imports a stub and never replaces or deletes a stored reading because of one. If a save contains stubs whose reading the database does not have (a new database, a restored older backup, another install), the ack says so (`rs = 1`) and the import warnings name the count; the addon then drops its stubs as above. The request ends with the next import that has none.

Formats 1 and 2 know no stubs (an entry without `s` there is imported as it always was). Measured on the same real save (format 3, after the app acknowledged it): 19,919 of 20,000 entries become stubs (81 worn variants stay whole); the itemStats section goes from 4.60 MB to 1.34 MB and the file from 6.33 MB to 3.06 MB (from 7.42 MB before format 3). Parsing the whole file drops from 1.65 s to 0.66 s; importing the stubbed save takes 0.68 s (0.39 s when unchanged) against 2.49 s for the full one, with `item_link_stats` identical before and after.

**Unchanged sections** (app side): the importer splits the file into its sections without parsing them and skips both the parse and the import of `itemStats` and `items` when their text is the same as at the last import of that account and their tables are exactly as that import left them (see `core/goldintel/companion/importer.py`). On the same real save a full parse takes about 2.4 s; an unchanged re-import parses in about 0.3–0.4 s (the whole import about 0.6 s instead of 3.2 s). Nothing changes in the addon for this.

## Troubleshooting
- **"Out of date":** after a patch, update `## Interface:` in `GoldIntel.toc` to the new value (`/dump select(4, GetBuildInfo())`), or enable out-of-date addons.
- **No recipes:** open each profession window once per character.
- **Scanner button disabled:** the AH must be open and the cooldown must be at zero.
- **Errors:** the last 50 are stored in the export (`errors`) and counted in the Settings tab.

## Verification status
The addon passes the Lua 5.1 lint and the offline tests (`python3 tools/luarun.py`). It loads and scans in the game client (2026-11-24). Which AH calls Forever restricts, the events it raises, `needsConfirmation`, and the window layout at UI scale 1 still need checking in the client: see `docs/RELEASE_CHECKLIST.md`, items A1–A8 and C-02…C-21.

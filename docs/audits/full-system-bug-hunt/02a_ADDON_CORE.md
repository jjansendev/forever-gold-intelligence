# 02a — Addon core (non-UI Lua): defect register

Agent: addoncore · Snapshot: `src/` @ f739b56 (read-only) · Reproductions: `work/addoncore/` · Port reserved: 8872 (no server needed).

Scope: `src/addon/GoldIntel/` Core, Press, Diagnostics, Helpers, Data, Collectors, Scanner, Selling, Sniper, Mail, Deposits, Farming, World, Gear, Professions, Bounds, AHButton, Tooltip (data/lookup path). Also: the TOC load order, how `GoldIntelData.lua` is consumed, and the AH/mail data paths of AHPanel.lua and Extras.lua (the request and data paths only; their frames belong to `addonui`).

## How the work was done
- I read every in-scope file line by line and followed each AH request from the press to its server event.
- `python3 tools/luarun.py` on the snapshot: **232 passed, 0 failed** (Lua 5.4 with the 5.1 emulation layer). `tools/lua_lint.py`: 31 files, 0 problems.
- **Harness:** `work/addoncore/run.py` + `harness.lua` boot the real addon files in TOC order against the mock client (`tools/addon_test/mock_wow.lua`). With `--evidence`, the user's real `evidence/GoldIntelData.lua` replaces the stub data file.
- **Real data file through the real Data.lua** (`t01_evidence_parse.lua`, output in `t01_evidence_parse.out`):
  - format v=2, vm=1;
  - every row parses with no Lua error, no unknown code letter and no nil verdict: 6,439 Alliance items, 4,644 Neutral items, 147+147 recipes, 377 drop sources and 54 cost bases;
  - tooltips render for every item;
  - `ns.ackFor` reads both format-2 acks.
  - The file's `ack` is the format-2 table shape that ADD-001 mishandles.
- **Installed build** (`evidence/inst.sha`):
  - The installed `Data.lua` is commit 09a462a. Its only difference from the snapshot is that it lacks `D.unverified`/`D.unverifiedNote` (562f917). Every Data.lua finding below therefore applies to the installed build too.
  - Core, Collectors, Selling, AHButton, AHPanel and Gear hash-match the snapshot.
  - Bounds, Mail, Press, Scanner, Sniper, Extras, Deposits, Helpers, World, Farming, Professions and Diagnostics are not in `inst.sha`. Their last commits all predate 09a462a, so the installed copies are very probably identical (HIGH CONFIDENCE, not hashed).
  - Tooltip.lua changed after the installed build (562f917), so the installed copy is the older version.

## Summary
| Severity | Count |
|---|---|
| Critical | 0 |
| High | 0 |
| Medium | 6 |
| Low | 15 |
| Info | 1 |

| Classification | Count |
|---|---|
| CONFIRMED | 12 |
| HIGH CONFIDENCE | 1 |
| POTENTIAL | 9 |
| UNVERIFIED | 0 |

KNOWN-IN-FLIGHT, referenced only:
- **My auctions doubled rows:** the live/app merge fails. Visible in `evidence/screenshot-myauctions.png`: each item appears twice, as an app row and as a "new" live row.
- **App owned-auction unit price divided by quantity twice:** the screenshot's app rows show 1c for Black Diamond where the live row shows 1s.

---

## Findings

### ADD-001 · Medium · CONFIRMED (reproduction) — Bounds ignores the format-2 ack, so the item catalogue and mob levels are never trimmed (GI-039 regression)
- **Location:** `addon/GoldIntel/Bounds.lua:19-26` (`ackTime`), used by `ns.applyBounds` at `:74-82`.
- **What happens:**
  - `ackTime()` does `if type(ack) ~= "number" … return nil`.
  - Since data-file format 2 (commit 015867c), the app writes `ack[accountKey] = { t =, skip = {} }`. The real file has exactly that: `ack={["6b0735b2-0"]={t=1795901931,skip={}},…}`.
  - So `ackTime()` always returns nil. `trimAcked()` then returns 0, and `GoldIntelDB.items` (cap 20,000 plus a 30-day TTL) and `GoldIntelDB.npcLevels` (cap 3,000) are never trimmed.
  - `ns.pruneImported` (`ns.ackFor`, Data.lua:572) reads both shapes correctly. Bounds reimplements the read and gets it wrong.
- **Reproduction:** `python3 work/addoncore/run.py work/addoncore/t02_bounds_ack_table.lua --evidence` (output in `t02_bounds_ack_table.out`):
  ```
  format-2 ack (real file shape):  items left 25000 of 25000 (cap 20000, TTL 30d)  npcLevels left 4000 of 4000 (cap 3000)  B.last.items 0
  format-1 ack (number):           items left 0  npcLevels left 3000  removed 25000 1000
  ```
- **Expected:** acked catalogue entries older than 30 days go, and the counts hold at their caps.
- **Actual:** nothing is ever removed.
- **Impact:** the item catalogue (about 180 B per item, GI-039) and mob levels grow without bound, which slows every login, `/reload` and save. Applies to the installed build.
- **Suggested fix:** use `ns.ackFor(db)` (keep the `ack > savedAt` guard) in `ackTime()`, and add a Lua test with a table-shaped ack.

### ADD-002 · Medium · CONFIRMED (reproduction) — A mail's occurrence index `#k` is per mailbox pass, so identical sales or returns that arrive after earlier ones were collected are never recorded
- **Location:** `addon/GoldIntel/Mail.lua:109-123` (fingerprint `list|name|qty|amount|floor(t/600)` + `#k`, where k counts within the current pass), `:50-60` (`store`).
- **What happens:**
  - k numbers identical mails within the mail currently in the box.
  - Two identical sales are recorded as `#1` and `#2`. You collect them (Collect all, or by hand), and a third identical sale arrives in the same 10-minute arrival bucket.
  - On the next pass that mail is alone, so it gets `#1`, which is already in `mailSeen`. It is never recorded.
  - The same happens:
    - when the box holds more than 50 mails and hidden ones scroll into view as you collect;
    - to identical expiries and cancellations (amount 0).
- **Reproduction:** `python3 work/addoncore/run.py work/addoncore/t03_mail_k_collect.lua` (output in `t03_mail_k_collect.out`):
  ```
  visit 1: recorded 2
  visit 2: recorded 0 (expected 1)
  sales on record 2 (expected 3 distinct sales)
  ```
- **Expected:** 3 sale records.
- **Actual:** 2.
- **Impact:** sales, revenue, Flip/Craft Tracker profit, expiry streaks and calibration are undercounted. Commodity sellers routinely get many identical partial-sale mails within 10 minutes. This is a residual of the GI-009 fix: the bucket-drift part of GI-009 stays KNOWN and UNVERIFIED. Applies to the installed build.
- **Suggested fix:** give each mail an identity that survives taking other mail, for example the invoice ETA (`etaHour`/`etaMin`) plus amount. Or, if the box holds more identical mail than `mailSeen` has for that base, record the surplus as new.

### ADD-003 · Medium · POTENTIAL (logic CONFIRMED in the mock) — A commodity search row that holds your units is treated as entirely yours, so other sellers at the same price are ignored
- **Location:** `addon/GoldIntel/AHPanel.lua:120-126` (`mine = numOwnerItems > 0 or containsOwnerItem`), `:79-95` (`summarise`: `otherMin`, `under`).
- **What happens:**
  - On the modern AH, commodity search results are grouped by unit price: `quantity` holds every seller's units at that price, and `numOwnerItems` says how many are yours.
  - A row with any of your units is excluded from `otherMin`, from the buyable `under` count, and from tie detection.
- **Reproduction:** `python3 work/addoncore/run.py work/addoncore/t06_commodity_mixed_row.lua`. The test has 40 units at 90c (20 yours, 20 another seller's) and 50 units at 105c:
  ```
  others' lowest (A.others): 105 (expected 90)
  units buyable at/under 100c (r.under): 0 (expected 20)
  undercut/matched rows: 0 (expected 1 tie at 90c)
  Post next would post at: 105 matches the cheapest listing (a competitor already sits at 90c)
  ```
- **Expected and actual:**
  - Expected: a tie at 90c is reported, 20 units are buyable under target, and Post next matches 90c.
  - Actual: Post next posts above a competitor, Buy says nothing is under target, and Cancel next never sees the tie. The code itself notes that ties matter on Forever, where the newest listing at a price sells first.
- **Evidence:** code and mock. Whether Forever groups commodity rows by price like Mainline is UNVERIFIED.
- **In-client check (proposed C-24):** list 1 unit at a price another seller already uses, search it, and dump `GetCommoditySearchResultInfo` (quantity, numOwnerItems).
- **Suggested fix:** treat `quantity - numOwnerItems` as other sellers' units at that price, both for `otherMin`/`under` and for tie detection.

### ADD-004 · Medium · POTENTIAL (mechanism CONFIRMED in the mock; real data suspicious) — Duration learning measures the wrong auction
- **Location:** `addon/GoldIntel/Deposits.lua:197-218` (`ns.learnDurationFromOwned`), `:219` (OWNED_AUCTIONS_UPDATED).
- **What happens:**
  - After any post (a hook on `C_AuctionHouse.PostItem`/`PostCommodity`), the first OWNED_AUCTIONS_UPDATED within 120 s takes "the newest auction (highest auctionID) of that item". It records `ceil(timeLeftSeconds/3600)` as the hours for the posted code.
  - Nothing checks that this auction is the one just posted: it is not created after the post, and it is not missing from the previous owned list.
  - If the owned list refreshes before the new auction is listed, or the post was rejected, an older auction of the same item is measured.
- **Reproduction:** `python3 work/addoncore/run.py work/addoncore/t09_duration_owned.lua`. An older auction has 3.5 h left, then a code-2 post: `durations[2] recorded: 4 h`.
- **Evidence:** the real data file says `durations={h={[1]=2,[2]=4,[3]=24},src="client"}`. Code 2 = 4 h matches neither the documented 2/8/24 nor 12/24/48 (`core/goldintel/market/durations.py:33-35`), which is what this mis-measurement would produce.
- **Impact:** the app's expiry model and the duration labels in deposits/posting take the client value. "owned" wins over "label", so one bad reading sticks.
- **In-client check:** C-01. Post with code 2 and read the AH's own time left.
- **Suggested fix:** only accept an auctionID that was absent from the owned list before the post (snapshot the ids in the hook), or the id from AUCTION_HOUSE_AUCTION_CREATED. Never let one reading overwrite a contradicting label without a second sample.

### ADD-005 · Medium · POTENTIAL — A linked or other player's profession window is saved as your recipes, and old recipes are never removed
- **Location:** `addon/GoldIntel/Collectors.lua:261-310` (`collectRecipes` on TRADE_SKILL_SHOW / TRADE_SKILL_LIST_UPDATE).
- **What happens:**
  - Every `info.learned` recipe of whatever window is open is written to `c.recipes[id]`. There is no `C_TradeSkillUI.IsTradeSkillLinked()` / `IsTradeSkillGuild()` / `IsNPCCrafting()` check (none appears anywhere in the addon).
  - Opening a recipe link, or a guildmate's or crafting-order profession, therefore records their recipes as yours.
  - `c.recipes` is only ever added to, so recipes from a profession you dropped also stay.
- **Impact:**
  - The app plans and ranks crafts this character cannot make (Crafting & planner, the profit panel, craft tracking keyed on `c.recipes`).
  - `onCast` (Collectors.lua:448-462) also counts a cast as a craft only when it is in `c.recipes`.
- **Evidence:** code read. Whether Forever offers profession links or guild views is UNVERIFIED.
- **In-client check:** open a profession link from chat, then `/gi recipe <name>`.
- **Suggested fix:** skip the collection when the window is linked, guild or NPC crafting. Rebuild each profession's recipe set when its own window is read, instead of only adding.

### ADD-006 · Medium · POTENTIAL (CONFIRMED in the mock) — Searches made at the AH are not saved on `/reload` ("Save now") or logout while the AH is open
- **Location:** `addon/GoldIntel/AHPanel.lua:151-170` (`flushSearches`), called only at `:315` (quick scan done), `:369` (quick-scan stop) and `:385-388` (AUCTION_HOUSE_CLOSED). `Core.lua:182` (PLAYER_LOGOUT) flushes nothing.
- **What happens:**
  - Search results (yours, Blizzard's, quick-scan items in flight) live in `searchRows` until the AH closes.
  - The "Save now" button is shown while docked at the AH (see the screenshot), and the save prompt offered after a full scan reloads the UI.
- **Reproduction:** `python3 work/addoncore/run.py work/addoncore/t08_search_flush_logout.lua` → `search scans in the save written at logout: 0`.
- **Expected:** the visit's searches are in the save.
- **Actual:** they are lost, unless the client fires AUCTION_HOUSE_CLOSED before PLAYER_LOGOUT on `/reload` or logout (UNVERIFIED; on Mainline a reload tears the UI down without it).
- **Impact:** partial scans are silently lost. This breaks the "no unsaved data loss" rule (GI-008 family).
- **Suggested fix:** call `A.flushSearches()` (and store a partial of a running full scan) from a PLAYER_LOGOUT handler.

### ADD-007 · Low · POTENTIAL (logic CONFIRMED in the mock) — An "Unknown" commodity status makes Post next post a stackable as a single item
- **Location:** `addon/GoldIntel/Selling.lua:225-232` (`isCommodity`), `:309-312`.
- **What happens:** `GetItemCommodityStatus` returns `Enum.ItemCommodityStatus.Unknown` (0) while item data is not loaded. `st == Commodity` is then `false`, not nil, so the catalogue fallback (stack > 1) is skipped. The post goes out as `PostItem(loc, dur, 1, nil, price)`.
- **Reproduction:** `t07_misc.lua` (c): `call: PostItem 0,1 2 1 30` for a commodity stack of 20.
- **Impact:** the post fails, or one unit is listed instead of the stack. The same pattern is in `Deposits.lua:86-93`, where the deposit is quoted for quantity 1.
- **Suggested fix:** return nil for Unknown and fall through to the catalogue.

### ADD-008 · Low · CONFIRMED (reproduction) — A ReplicateItems answer that arrives after the 90 s timeout is thrown away and the throttle is not recorded
- **Location:** `addon/GoldIntel/Scanner.lua:151-153` (timeout → `finish("failed")`), `:255-257` (the handler returns unless `state == "requesting"`; `lastReplicateT` is set only there).
- **Reproduction:** `t07_misc.lua` (b):
  ```
  after 95 s: failed … late answer -> state failed | entries 0 | cooldown recorded: 0
  ```
  An empty "failed" scan record is also stored.
- **Impact:**
  - On a big house, a slow answer loses the whole scan.
  - The 15-minute server throttle is consumed but not shown, so the next presses silently time out again.
  - The throttle on Forever is UNVERIFIED (C-04).
- **Suggested fix:** when REPLICATE_ITEM_LIST_UPDATE arrives with no scan running, record `lastReplicateT`. Accept a late answer for a scan that timed out within a few minutes.

### ADD-009 · Low · CONFIRMED (reproduction) — The sniper records your own listing as "Lowest (your search)"
- **Location:** `addon/GoldIntel/Sniper.lua:100-105`: `D.seen(id, price)` runs before the `containsOwnerItem` check. Compare AHPanel.lua:25-30 and :91, which exclude your own listings.
- **Reproduction:** `t07_misc.lua` (a): `live min after browse of my own listing: 77 minLive true`.
- **Impact:** for 5 minutes this price feeds:
  - the item tooltip's "Lowest (your search)" line (Tooltip.lua:53-54);
  - the "Flip there" buy price (Tooltip.lua:102);
  - the posting helper's fallback (AHPanel.lua:396).
- **Suggested fix:** skip `D.seen` when `r.containsOwnerItem` is true and the price equals your own minimum.

### ADD-010 · Low · CONFIRMED (reproduction) — MAIL_CLOSED clears a global `prep`, so a half-done "Send crafting materials" survives closing the mailbox
- **Location:** `addon/GoldIntel/Extras.lua:202` (`ns.on("MAIL_CLOSED", function() prep = nil end)`). It runs before the file-local `local pending, prep` at `:308`, so it assigns the global `prep`, not the local.
- **Reproduction:** `t04_extras_prep_global.lua` and `t05_globals.lua`:
  - `prep` is the only stray global the addon writes;
  - after attach, close and reopen, the button still reads "Mail it to …" and the next press says "Nothing is attached any more";
  - on a client without `GetSendMailItem`, the stale plan sends an empty mail (`SendMail Gearhead `) and credits 20 units as sent.
- **Impact:** a confusing extra press, and a polluted global. On a client without read-back it would charge postage for an empty mail and wrongly mark materials as delivered.
- **Suggested fix:** move the MAIL_CLOSED handler below the local declaration (or declare `prep` and `pending` at the top), and clear `pending` there too.

### ADD-011 · Low · CONFIRMED (code analysis) — The local expiry streak filters on arrival time, not record time, so some expiries are counted by neither the app nor the addon
- **Location:** `addon/GoldIntel/Selling.lua:102-120` (`(r.t or 0) > since`, where `since` is the ack's save stamp).
- **What happens:** the app's count (`xs`) covers the records it imported, which are those with `rt <= ack`. The addon adds only mail that *arrived* after the ack. An expiry that arrived before the save but was read after it (`t <= ack < rt`) is counted by neither side until the next import.
- **Impact:** "stop after N expiries" can repost one extra time. This is a GI-069 residual.
- **Suggested fix:** filter on `rt > since` (the record time the ack is defined on).

### ADD-012 · Low · HIGH CONFIDENCE — Data.lua uses the bare `GetItemInfoInstant`, so the wand exclusion from disenchanting never runs on Forever
- **Location:** `addon/GoldIntel/Data.lua:356-358`. Gear.lua:165 does it right: `(C_Item and C_Item.GetItemInfoInstant) or GetItemInfoInstant`.
- **Evidence:**
  - Forever has removed the deprecated item globals: `GetItemInfo` was confirmed absent in the client (RELEASE_CHECKLIST A1, Diagnostics.lua:26-31).
  - `GetItemInfoInstant` belongs to the same deprecation batch. The guard is skipped silently.
- **Impact:** wands get a disenchant value and verdict ("wands can't be disenchanted on Forever"). This is currently masked because the real file's `de.bands` is empty. Applies to the installed build.
- **Suggested fix:** use `C_Item.GetItemInfoInstant` first.

### ADD-013 · Low · POTENTIAL — Post, cancel, buy and "Read my auctions" ignore the AH message throttle
- **Location:** `Selling.lua:290-291, 423, 551, 620, 640, 655`. Only searches and sniper pages check `ns.ahReady()` (AHPanel.lua:183, Sniper.lua:174/189).
- **What happens:** when the throttle is not ready, the request may be dropped (Mainline raises AUCTION_HOUSE_THROTTLED_MESSAGE_DROPPED, which is not registered). The user then waits 15 s for "No answer from the AH…".
- **Impact:** a misleading timeout; the press is wasted.
- **Suggested fix:** check `ns.ahReady()` before every request and handle AUCTION_HOUSE_THROTTLED_MESSAGE_DROPPED (feature-detect it).

### ADD-014 · Low · CONFIRMED (code analysis) — `CancelCommoditiesPurchase` reaches the AH outside the press gate
- **Location:** `Selling.lua:674` (COMMODITY_PRICE_UPDATED handler), `:714` (15 s timer), `:859` (AUCTION_HOUSE_CLOSED). All three call it through `ns.safe`, not `ns.ahRequest`.
- **What happens:** Press.lua's header says "Nothing reaches the AH from a timer or an event handler". These are the only C_AuctionHouse messages sent outside a press. (`GetItemKeyInfo` reads may also trigger a client item-key query; those are data reads.)
- **Impact:** the user's one-press rule is broken in letter. It is benign in effect: it releases a quote.
- **Suggested fix:** document the exception, or let the quote lapse and cancel it on the next press.

### ADD-015 · Low · CONFIRMED (code analysis) — Mail's name → item-id index goes stale, so sales and returns are saved without an item id
- **Location:** `addon/GoldIntel/Mail.lua:24-34`. The index is rebuilt only on `NAMES`, which the background name loader emits (Collectors.lua:52).
- **What happens:** names written by `Scanner.readRow` (Scanner.lua:180-182) or by `ns.catalogItem` (Collectors.lua:16-28) do not invalidate the index. A mailbox opened earlier in the session keeps the old index, so later mails for newly named items get `id = nil`.
- **Impact:** name-only sale records in the app. The real file's `ext.auctions.sales` has `id="s:n:<name>"` rows like that.
- **Suggested fix:** reset `nameIndex` inside `catalogItem` and `readRow` when a name is written, or look up `GoldIntelDB.items` on a miss.

### ADD-016 · Low · POTENTIAL — While the sniper runs, it treats Blizzard's own browse results as its pages
- **Location:** `addon/GoldIntel/Sniper.lua:224-240` (handlers for AUCTION_HOUSE_BROWSE_RESULTS_UPDATED/ADDED run whenever `SN.running` and `state ~= "idle"`).
- **What happens:** a search typed into Blizzard's AH window while the sniper is in state "more" or "done" is read as a sniper round. `roundDone` and the counters advance, and the next "Next page" press pages Blizzard's query.
- **Impact:** wrong round statistics and hits from a filtered list. Not money-losing: Buy re-checks the price.
- **Suggested fix:** accept results only in "waiting"/"paging" after the sniper's own query.

### ADD-017 · Low · CONFIRMED (code analysis) — Several ADDON_LOADED handlers hard-code "GoldIntel"
- **Location:** `Data.lua:22-23, 635-636`, `Deposits.lua:58, 220`, `Bounds.lua:84-85`, `Sniper.lua:375-376`. Core.lua:127-128 uses `ADDON` (the folder name).
- **What happens:** if the addon folder is renamed (for example a `GoldIntel-main` zip folder), Core initialises but:
  - settings defaults are not applied (`tooltip` stays nil, so no tooltips);
  - imported data is not pruned;
  - bounds, deposits pruning and the app's sniper settings never run.
- **Suggested fix:** compare with the `ADDON` vararg everywhere.

### ADD-018 · Low · CONFIRMED (code analysis) — Positions stop being recorded at 6,000 without warning
- **Location:** `addon/GoldIntel/World.lua:56-61`.
- **What happens:** once 6,000 positions are stored, new farming positions are dropped. Unlike drops and sessions, nothing is counted in `account.capped` and no warning is printed. That is against the "never silent" policy in Bounds.lua:3-11. Pruning only happens after the app's ack.
- **Suggested fix:** count the drops with `capped("positions", 1)` and show them in `svSizeText`.

### ADD-019 · Low · CONFIRMED (code analysis) — The sniper's profit threshold assumes every listed unit is at the cheapest price
- **Location:** `addon/GoldIntel/Sniper.lua:31-35, 109-110` (`lot = min(totalQuantity, 100)`; `profit * lot >= minProfit`).
- **What happens:** `totalQuantity` counts units at every price. One cheap unit among thousands at market passes the per-hit minimum and is ranked by `profit * min(qty, 20)`.
- **Impact:** false hits and wasted presses. Buy then finds only the one cheap unit.
- **Suggested fix:** use 1 for the lot until a search confirms how many units are under the max.

### ADD-020 · Info · CONFIRMED (code analysis) — `addonUpdateNote` can mistake an error message for the launched version
- **Location:** `addon/GoldIntel/Core.lua:294-302` (`select(2, pcall(meta, …))`).
- **What happens:** if `GetAddOnMetadata` raises, the error string becomes `launched`. With `restart=true` (the real file has `addon={v="0.12.0",restart=true}`) the user is told to "Restart WoW" for no reason.
- **Suggested fix:** check pcall's first return before using the second.

### ADD-021 · Low · POTENTIAL (STILL-OPEN part of GI-070) — Bank bag indexes disagree with the bag range
- **Location:** `Collectors.lua:351` (`ns.lastBag` = `NUM_TOTAL_EQUIPPED_BAG_SLOTS` or `NUM_BAG_SLOTS`) vs `:360-371` (classic bank bags start at `NUM_BAG_SLOTS + 1`).
- **What happens:** on a client with a reagent bag (5) and a classic bank, bag 5 is counted in both bags and bank, and the last bank bag is missed. The re-read on change from GI-070 is fixed; the index part is not. The layout is UNVERIFIED (C-12).
- **Suggested fix:** start bank bags at `ns.lastBag() + 1`, or use `Enum.BagIndex.BankBag_1..7`.

### ADD-022 · Low · POTENTIAL — Collectors handlers index `ns.char()` before PLAYER_LOGIN
- **Location:** `Collectors.lua:142-155` (PLAYER_MONEY), `:158-206` (`collectProfessions` on SKILL_LINES_CHANGED), `:332-347`.
- **What happens:** `ns.char()` is nil until Core's PLAYER_LOGIN creates the record. If SKILL_LINES_CHANGED or PLAYER_MONEY fire during loading, `c.professions = …` raises. The error is pcall'd, so the only result is entries in `GoldIntelDB.errors` (`/gi errors`) and a missed reading.
- **Suggested fix:** return early when `ns.char()` is nil.

---

## Press.lua: does every AH request come from exactly one press?
- **The gate** (`ns.pressed` / `ns.ahRequest`) is sound:
  - the token is set at depth 1 and consumed on the first `ahRequest`;
  - nested presses share it;
  - it is reset even when a handler errors.
- **Every server request goes through `ns.ahRequest`:**
  - ReplicateItems (Scanner.lua:145);
  - SendSearchQuery (AHPanel.lua:186);
  - SendBrowseQuery and RequestMoreBrowseResults (Sniper.lua:177, 190);
  - QueryOwnedAuctions (Selling.lua:423);
  - Post/ConfirmPost Item/Commodity (Selling.lua:290-291);
  - CancelAuction (Selling.lua:551);
  - Start/ConfirmCommoditiesPurchase (Selling.lua:640, 620);
  - PlaceBid (Selling.lua:655).
- **Every entry point is a press:**
  - key bindings (`Bindings.xml` → `GoldIntel_*` = `ns.pressed`);
  - `/gi`, wrapped at PLAYER_LOGIN after all files added their subcommands (Press.lua:97-101);
  - the AH scan button, menu items and list rows (Style.lua:290, 616), and the Shell action bar (Shell.lua:742-746).
- **No timer or event handler calls a request function:** the quick-scan, sniper and buy timers only report.
- **The only exception** is ADD-014 (CancelCommoditiesPurchase).
- **Non-AH:** Sell junk sells up to 10 items per press (documented), and Collect all takes mail on a 0.35 s timer (GI-102, KNOWN). Core.lua:2-4 still says "every vendor sale or mail … one per press", which is stale wording.
- **Throttle:** only searches and sniper pages check it (ADD-013).
- **Blocked actions:** both ADDON_ACTION_FORBIDDEN and ADDON_ACTION_BLOCKED are handled (GI-034 fixed). Whether they fire synchronously inside the call (needed for `blockedCall`) is UNVERIFIED (C-02).

## Prior issues verified on the snapshot
| GI | Status now (code / mock) |
|---|---|
| GI-001 | **Fixed:** prune uses `rt` (record time) and the skip list (Data.lua:583-614) |
| GI-008 | **Fixed:** byte cap, searches dropped first, counted and printed (Scanner.lua:50-79) |
| GI-016 | **Fixed:** the press gate (see above) |
| GI-034 | **Fixed:** both events handled |
| GI-035 | **Fixed:** results come from server events |
| GI-036 | **Fixed:** read-back before crediting |
| GI-039 | **Partly:** deposits are fixed; items and npcLevels are **regressed** (ADD-001) |
| GI-062 | **Fixed:** schema 2, with a newer-schema note |
| GI-067 | **Fixed for new keys** (`keyEntropy`). Existing `…-0` keys remain: the real file has two |
| GI-072 | **Fixed:** one press per batch |
| GI-074 | **Fixed:** coalesced, and RegisterUnitEvent |
| GI-075 | **Fixed:** a callback list |
| GI-076 | **Fixed:** cost read before cancel |
| GI-104 | **Fixed:** `ns.on` pcall |
| GI-009 | Fingerprint drift is still KNOWN/UNVERIFIED; a new residual is ADD-002 |
| GI-031 | The AHButton line with unknown commodity status writes `total = raw`; KNOWN, see also the in-flight fix |
| GI-070 | Index part STILL-OPEN (ADD-021) |
| GI-102, GI-103 | KNOWN |

## Evidence observations for other agents (not addon defects)
- **Demand values** (engine): the data file's per-item `dpd` (units/day) reaches 358,704 (item 8069, Alliance), and 56 Alliance and 10 Neutral items exceed 10,000/day. The tooltip prints them verbatim ("Est. sales ~358704/day").
- **Disenchanting** (integration): `de={ench=true, bands={}}`. The user has Enchanting, but no bands are exported, so in-game disenchant values and verdicts never appear.
- **Two account keys:** `ack` has two keys (`6b072ea0-0`, `6b0735b2-0`) created about 30 minutes apart (by the hex time). The server log shows only one WoW account folder being imported, so GoldIntelDB was probably recreated once (reset, or a SavedVariables load failure). Cause UNVERIFIED. Records under the old key are no longer acked or pruned for this DB.
- **C-06 is effectively answered:**
  - the addon's live My auctions rows show Black Diamond at 1s while the app's own rows show 1c (`ext.auctions.mine` has `q=79,u=100`);
  - so `buyoutAmount` is per unit for commodities, as `ns.ownedAuctionPrice` assumes when the key info is known.
- **A2 is consistent:** with ReplicateItems `buyoutPrice` being the whole-auction total, unit prices in the file are plausible (Runecloth 5s11c, Thorium Bar 17s29c, arrows 1c).

## API compatibility table (Interface 16001)
**Evidence key:**
- **D:** in-client `/gi diag` on 2026-11-24 (RELEASE_CHECKLIST A1). All REQUIRED paths in Diagnostics.lua were present; only `GetItemInfo`, `GetSkillLineInfo` and `GetMerchantItemInfo` were absent.
- **F:** the real GoldIntelData.lua, whose content proves the API returned data (scans: receipt 37,796 rows; mail history; own auctions; vendors `v="addon"`; durations `src="client"`).
- **S:** the screenshot.
- **A5:** checklist item A5.
- **M:** modern-engine API, assumed and not proven.

| API / global | Files:lines | On 1.60.1? Evidence | Args/returns as used | Verdict |
|---|---|---|---|---|
| CreateFrame, RegisterEvent, SetScript, HookScript, RegisterUnitEvent | Core:12,54; Collectors:398,466; Gear:99 | yes (addon loads, D) | RegisterEvent pcall'd (GI-104); RegisterUnitEvent feature-detected | OK |
| GetServerTime | Core:19 | yes (D serverTime) | seconds | OK |
| issecretvalue | Core:25 | unknown; nil is handled | (v) → bool | OK either way |
| UnitGUID / UnitName / UnitClass / UnitRace / UnitLevel / UnitFactionGroup | Core:39,118,167-174; Data:53; Scanner:136,281; World:145-150,216-231 | yes (F: char info imported; S: faction house shown) | standard returns; "npc" unit for the auctioneer | OK |
| GetCurrentRegion, GetRealmName, GetBuildInfo | Core:158,171,175 | M | 1 = us | OK |
| debugprofilestop, GetTime, time, date, strsplit, wipe, strtrim | various | yes | standard | OK |
| C_Timer.After | many | yes (D timers) | (sec, fn) | OK |
| C_Timer.NewTimer / NewTicker | Scanner:151,264; Collectors:68,307; Selling:269,712; Sniper:155; Gear:319 | HIGH CONFIDENCE (not in diag; scans and name loading worked, F) | handle:Cancel() | OK; add to diag |
| C_UI.Reload / ReloadUI | Core:210 | M; fallback | on a click (save prompt) | OK |
| InCombatLockdown, EnableKeyboard, SetPropagateKeyboardInput | Core:217-233 | M (guarded for combat) | | OK |
| C_AddOns.GetAddOnMetadata / GetAddOnMetadata | Core:294 | M; fallback | (addon, field) | OK (ADD-020) |
| C_AuctionHouse.IsThrottledMessageSystemReady | Press:61 | M; feature-detected | → bool | OK (ADD-013) |
| C_AuctionHouse.ReplicateItems / GetNumReplicateItems / GetReplicateItemInfo / GetReplicateItemLink | Scanner:145,170,190,258 | yes (D, F) | 0-based index; 18 returns (count, quality, level, minBid, buyout total, owner, itemID, hasAllInfo) | OK; buyout = total (F) |
| C_AuctionHouse.SendBrowseQuery / GetBrowseResults / RequestMoreBrowseResults / HasFullBrowseResults | Sniper:131,177,190,208 | yes (D sniper) | query {searchString, sorts, filters, itemClassFilters}; rows {itemKey, minPrice, totalQuantity, containsOwnerItem} | OK (ADD-009, 016, 019) |
| C_AuctionHouse.MakeItemKey / SendSearchQuery | AHPanel:181-186 | M (search results imported as "search" scans, F) | (key, sorts, separateOwnerItems=true) | OK |
| C_AuctionHouse.GetNumCommoditySearchResults / GetCommoditySearchResultInfo | AHPanel:118-122 | M | 1-based; {unitPrice, quantity, numOwnerItems, containsOwnerItem, timeLeftSeconds} | grouping UNVERIFIED (ADD-003) |
| C_AuctionHouse.GetNumItemSearchResults / GetItemSearchResultInfo | AHPanel:136-140; Selling:569-573 | M | 1-based; {auctionID, buyoutAmount (total), quantity, timeLeft band, containsOwnerItem} | OK |
| C_AuctionHouse.GetNumOwnedAuctions / GetOwnedAuctionInfo | Selling:388-392; AHButton:97-102; Deposits:201-206 | yes (F: ext.auctions.mine; S) | {auctionID, itemKey, quantity, buyoutAmount (per unit for commodities, F/S), status, timeLeftSeconds} | OK |
| C_AuctionHouse.QueryOwnedAuctions | Selling:423 | M | (sorts {}) | OK |
| C_AuctionHouse.GetItemKeyInfo | Data:661; AHButton:134 | M; feature-detected | → {isCommodity} | OK |
| C_AuctionHouse.GetItemCommodityStatus | Selling:226; Deposits:88-89 | M | (ItemLocation) → Enum 0/1/2 | ADD-007 (Unknown) |
| C_AuctionHouse.PostItem / PostCommodity / ConfirmPostItem / ConfirmPostCommodity | Selling:287-291; hooks Collectors:124, Deposits:141-147 | M (C-03, C-05 open) | PostItem(loc, dur, qty, bid, buyout); PostCommodity(loc, dur, qty, unit) → needsConfirmation | UNVERIFIED in-client |
| C_AuctionHouse.CancelAuction / GetCancelCost | Selling:535-551 | M (C-07) | (auctionID) | UNVERIFIED |
| C_AuctionHouse.Start/Confirm/CancelCommoditiesPurchase, PlaceBid | Selling:620,640,655,674,714,859 | M (C-03) | (itemID, qty); PlaceBid(auctionID, amount) | UNVERIFIED; ADD-014 |
| C_AuctionHouse.CalculateItemDeposit / CalculateCommodityDeposit | Deposits:61-72 | listed OPTIONAL in diag; N6 open | (loc, dur, qty) / (itemID, dur, qty) | OK, feature-detected |
| ItemLocation:CreateFromBagAndSlot, C_Item.GetItemID | Selling:307; Deposits:112,126 | M | | OK |
| C_Item.GetItemInfo (GetItemInfo absent, D) | Collectors:7; Gear:244 | yes (D itemInfo) | 13 returns; sellPrice 11, classID 12, subclassID 13 | OK |
| GetItemInfoInstant (global) | Data:356 | **probably absent** (same deprecation batch as GetItemInfo) | | **ADD-012** |
| C_Item.GetItemInfoInstant, C_Item.GetItemStats, C_TooltipInfo.GetHyperlink, ARMOR_TEMPLATE | Gear:18,165,210,216 | M; feature-detected, with fallbacks | | OK |
| C_Container.GetContainerNumSlots / GetContainerItemInfo | Collectors:335-338; Selling:208-211; Helpers:53-55 | yes (D bags) | info {itemID, stackCount, quality, isLocked, isBound, hasNoValue, hyperlink} | OK |
| C_Container.UseContainerItem | Helpers:88 | M (may be restricted; handled via ACTION_BLOCKED) | (bag, slot) at a merchant | UNVERIFIED |
| NUM_TOTAL_EQUIPPED_BAG_SLOTS, NUM_BAG_SLOTS, NUM_BANKBAGSLOTS, BANK_CONTAINER, Enum.BagIndex.CharacterBankTab_1 | Collectors:351-371; Diagnostics:74 | C-12 / A6 open | | ADD-021 |
| GetMoney | Collectors:131; Deposits:133,154; World:171 | yes (D money) | | OK |
| GetProfessions / GetProfessionInfo | Collectors:162-166 | yes (D) | 5 indexes; name, _, rank, max, …, skillLine (7th) | OK |
| C_TradeSkillUI.GetAllProfessionTradeSkillLines / GetProfessionInfoBySkillLineID / GetProfessionInfoByRecipeID / GetTradeSkillLineForRecipe / GetChildProfessionInfo / GetBaseProfessionInfo | Collectors:177-236, 268 | yes (D professionLines); the others feature-detected | | OK |
| C_TradeSkillUI.GetAllRecipeIDs / GetRecipeInfo / GetRecipeSchematic / OpenRecipe | Collectors:263-281; Professions:18-34,78 | yes (D recipes); A3 field names open | schematic {outputItemID, quantityMin/Max, reagentSlotSchematics[].reagents[1].itemID, quantityRequired} | OK; ADD-005 |
| IsTradeSkillLinked / IsTradeSkillGuild | not used | | | ADD-005 |
| GetNumSkillLines / GetSkillLineInfo | Collectors:190-198 | **absent** (D); optional | | OK |
| GetMerchantNumItems / GetMerchantItemID / C_MerchantFrame.GetItemInfo | Collectors:410-442 | yes (D, A5) | {price, stackCount, numAvailable, hasExtendedCost} | OK |
| GetMerchantItemInfo | Collectors:419 | **absent** (D); optional | | OK |
| GetNumTrainerServices / GetTrainerServiceInfo / …SkillReq / …Cost / …LevelReq / Get/SetTrainerServiceTypeFilter | Collectors:477-513 | M (trainers imported? not shown in F) | SkillReq → name, rank | UNVERIFIED |
| GetInboxNumItems / GetInboxHeaderInfo / GetInboxInvoiceInfo / GetInboxItem | Mail:64-104 | yes (F: mail=6 in the receipt; sale/expired/purchase rows with quantities) | header: sender 3, subject 4, money 5, daysLeft 7, hasItem 8; invoice: type, name, player, bid, buyout, deposit, cut, …, count (11) | OK |
| AUCTION_EXPIRED_MAIL_SUBJECT / AUCTION_REMOVED_MAIL_SUBJECT, AUCTION_DURATION_ONE/TWO/THREE, ERR_AUCTION_SOLD_S | Mail:21-22; Deposits:166; Extras:103 | M; English fallbacks | | OK |
| TakeInboxMoney / TakeInboxItem / SendMail / GetSendMailItem / ClickSendMailItemButton / C_Container.SplitContainerItem / PickupContainerItem | Extras:158-349 | M (C-21 open) | | UNVERIFIED |
| C_Map.GetBestMapForUnit / GetPlayerMapPosition / GetMapInfo | World:13-33 | M (positions; route tab) | pos:GetXY | OK |
| GetNumLootItems / GetLootSourceInfo / GetLootSlotLink / GetLootSlotType / GetLootSlotInfo, Enum.LootSlotType | World:99-174 | M (drops are imported; C-11 open) | sources: guid, qty pairs | OK |
| UnitExists / UnitIsPlayer / UnitCanAttack | Scanner:279; World:216-220 | M | | OK |
| GetInventoryItemLink, GetNumTalentTabs / GetTalentTabInfo / GetNumTalents / GetTalentInfo | Gear:32-91 | M (Classic return shapes handled) | TalentInfo rank = 5th; TabInfo both shapes | OK |
| TooltipDataProcessor.AddTooltipPostCall / Enum.TooltipDataType; OnTooltipSetItem fallback | Tooltip:164-181,214-227 | M (either path) | data.id, data.hyperlink, data.guid | OK |
| EventRegistry ProfessionsRecipeList.SelectionChanged | Professions:123-131 | M; pcall'd | | OK |
| hooksecurefunc(RepairAllItems / C_AuctionHouse.PostItem / PostCommodity) | Collectors:119-127; Deposits:141-147 | M | post-hooks (no taint) | OK |
| PlaySound / SOUNDKIT, FlashClientIcon, UIErrorsFrame:AddMessage, DEFAULT_CHAT_FRAME | Sniper:86-87; Helpers:38; Core:47 | M | | OK |
| GetZoneText / GetSubZoneText (English town names) | Scanner:276; Helpers:28 | yes (S: "Neutral AH" detected) | | A8 (localisation) KNOWN |

## Event table
Handlers run through `ns.on` (one frame, each handler pcall'd), unless "own frame" is noted.

| Event | Handlers (file:line) | Exists / payload as used | Notes |
|---|---|---|---|
| ADDON_LOADED | Core:127; Data:22,635; Deposits:58,220; Bounds:84; Sniper:375 | (name) | Core runs first (TOC order). Others hard-code "GoldIntel" (ADD-017) |
| PLAYER_LOGIN | Core:162,306; Press:97; Diagnostics:101; Data:641; Collectors:136,205,313,381; Scanner:302; Farming:110; Extras:442 | — | Order: Core creates the character, then diag sets features, then collectors. Also fires after `/reload` |
| PLAYER_LOGOUT | Core:182 (savedAt); Collectors:382 (bags) | — | No flush of AH searches (ADD-006) |
| PLAYER_ENTERING_WORLD | Helpers:42; World:248; Gear:100 (own frame) | (isLogin, isReload) unused | Every loading screen; cheap, coalesced |
| ZONE_CHANGED / _NEW_AREA / _INDOORS | Helpers:42; World:247 | — | Neutral reminder after 2 s (English names) |
| ADDON_ACTION_FORBIDDEN / _BLOCKED | Press:92-93 | (addon, func) | Both handled; timing UNVERIFIED (C-02) |
| AUCTION_HOUSE_SHOW / _CLOSED | Scanner:294-299; Collectors:106-107; Selling:852-861; Sniper:362-363; Deposits:232; AHButton:140; AHPanel:385; Farming:16-27 | — | State resets per visit |
| REPLICATE_ITEM_LIST_UPDATE | Scanner:255 | — | Only while "requesting" (ADD-008) |
| AUCTION_HOUSE_BROWSE_RESULTS_UPDATED / _ADDED / _FAILURE | Sniper:239-247 | ADDED (results table) | Also fires for Blizzard browses (ADD-016) |
| COMMODITY_SEARCH_RESULTS_UPDATED | AHPanel:115 | (itemID) | Grouping (ADD-003) |
| ITEM_SEARCH_RESULTS_UPDATED | AHPanel:131; Selling:567 | (itemKey, auctionID) | Read twice (500 rows each); fine |
| OWNED_AUCTIONS_UPDATED | Selling:416; AHButton:132; Deposits:219 | — | Duration learning (ADD-004) |
| ITEM_KEY_ITEM_INFO_RECEIVED | Selling:418; AHButton:135 | (itemID) | Re-read only when unsure |
| AUCTION_HOUSE_AUCTION_CREATED / POST_WARNING / POST_ERROR / AUCTION_CANCELED / AUCTION_HOUSE_PURCHASE_COMPLETED / AUCTION_HOUSE_SHOW_ERROR | Selling:772-813 | (auctionID) / (error) | Blizzard-frame posts also resolve the oldest pending post (minor) |
| COMMODITY_PRICE_UPDATED / _UNAVAILABLE / COMMODITY_PURCHASE_SUCCEEDED / _FAILED | Selling:668-705; Sniper:358-359 | (unitPrice, totalPrice) | OK |
| AUCTION_HOUSE_THROTTLED_MESSAGE_DROPPED | **not registered** | | ADD-013 |
| MAIL_SHOW / MAIL_CLOSED / MAIL_INBOX_UPDATE | Mail:137; Selling:139; Collectors:108-109; Extras:200-203 | — | Scanned 0.5 s after the first update; Extras:202 global (ADD-010) |
| MAIL_SEND_SUCCESS / MAIL_FAILED / UI_ERROR_MESSAGE / CHAT_MSG_SYSTEM | Extras | (errType, msg) / (msg) | — |
| MERCHANT_SHOW / _CLOSED | Collectors:110-111,425; Helpers:100; Farming:16-27 | — | Vendor read 0.3 s later |
| BAG_UPDATE_DELAYED | Helpers:108; Selling:857; Farming:72; Extras:389,450; Collectors:397-400 (own frames, pcall'd) | — | 5 handlers; all cheap or coalesced |
| BANKFRAME_OPENED / _CLOSED, PLAYERBANKSLOTS_CHANGED, PLAYERBANKBAGSLOTS_CHANGED | Collectors:395-400 | — | Last two pcall-registered (may not exist on modern) |
| PLAYER_MONEY | Collectors:142; Deposits:150 | — | Before login: ADD-022 |
| SKILL_LINES_CHANGED | Collectors:206 | — | ADD-022 |
| TRADE_SKILL_SHOW / _LIST_UPDATE / _CLOSE | Collectors:309-310; Professions:106-110 | — | Coalesced (GI-074 fixed); linked windows (ADD-005) |
| UNIT_SPELLCAST_SUCCEEDED | Collectors:464-471 (own frame, RegisterUnitEvent "player") | (unit, castGUID, spellID) | OK |
| TRAINER_SHOW / _CLOSED | Collectors:112-113,514 | — | Filters restored |
| LOOT_OPENED / LOOT_CLOSED | World:99,178; Farming:31-32; Collectors:114-115 | — | OK |
| PLAYER_TARGET_CHANGED / UPDATE_MOUSEOVER_UNIT | World:240-241 | — | Frequent; cheap |
| PLAYER_EQUIPMENT_CHANGED / CHARACTER_POINTS_CHANGED / PLAYER_LEVEL_UP / PLAYER_TALENT_UPDATE | Gear:99-109 (own frame, pcall) | — | Coalesced 0.5 s |
| GET_ITEM_INFO_RECEIVED | Collectors:80; Selling:419 | (itemID, success) | OK |
| TRADE_SHOW / _CLOSED, QUEST_TURNED_IN | Collectors:116-118 | — | Money context |
| PLAYER_REGEN_DISABLED / _ENABLED | Core:287, Core:219 (temporary frame) | — | OK |

## SavedVariables: lifecycle, growth and serialisation
- **Init and migration:**
  - ADDON_LOADED creates every table and forces `schema = 2`, with a note when a newer schema is found.
  - `pressRule` turns autoScan off once; `keepScans` is removed.
  - `migrateMailSeen` converts fingerprints from schema 1 to `#1`.
  - Character records are created at PLAYER_LOGIN. Fields added later (sales, owned, crafts, gear) are created lazily.
  - Nothing breaks on a DB from 0.10/0.11 (code read).
- **Logout:** `savedAt` and a bag snapshot are written. AH searches are not flushed (ADD-006).
- **Growth:**

  | Data | Limit |
  |---|---|
  | scans | 32 MB byte cap, plus ack |
  | moneyLog | 5,000 per character |
  | sales / purchases / returns | 2,000 each, plus ack |
  | mailSeen | 31 days |
  | crafts | 400 |
  | deposits | 3,000 |
  | itemStats | 20,000 |
  | drops | 5,000 sources |
  | sessions | 500, plus ack |
  | errors | 50 |
  | positions | 6,000, silent (ADD-018) |
  | items, npcLevels | **unbounded on a format-2 file** (ADD-001) |
  | vendors, trainers, maps | unbounded, but small |

- **Serialisation:** no functions, frames or timer handles are stored (Scanner clears `seen`/`mult` before storing; Selling and Sniper state is not saved). No NaN or inf paths were found.
- **Real data file:** 22.5k distinct constants, far below Lua 5.1's 262,143-per-function limit.

## TOC and GoldIntelData.lua consumption
- **Load order:** Core → Press → Diagnostics → GoldIntelData.lua → Data → Bounds → Style → Collectors → … → Tooltip → Mail → … Each file's top-level references (`ns.data`, `ns.ah`, `ns.ui`) are defined by earlier files; boot under the mock produces no errors.
- **Bindings.xml** is auto-loaded, as it should be (not listed in the TOC).
- **Fields read from the file:** v, vm, t, markets[kind].{t, cur, uv, items, tr, recipes, vars, deals…}, fees, durations, post, cb, xs, de, drops, vendor, ack, receipt, addon, app, snipe, mailPlan, cart, cartDone, route, ext.
- **Parsed and checked against the real file:** items (11 columns, house defaults from `tr`), recipes, drops (n/o/c), cb, xs, fees, durations, post, ack, receipt, addon. All parse.
- **Absent from the real file:** `vars`, `snipe` and `uv` (older app build). The addon tolerates their absence.
- **Mixed installs:** the snapshot's Tooltip.lua needs `D.unverified`, which the installed Data.lua (09a462a) does not have. An install that updates Tooltip.lua without Data.lua would log an error on every item tooltip. `add()` is pcall'd, so it would not break the game. There is no per-file version guard (Info).

## Appendix: per-file inspection register
| File | Status | Tests / reproductions | Findings |
|---|---|---|---|
| GoldIntel.toc | inspected | boot under mock | — (load order OK) |
| Bindings.xml | inspected | — | — |
| Core.lua | inspected | t01, t05 | ADD-020; stale header (Press section) |
| Press.lua | inspected (every request site traced) | existing test_press; t07 | ADD-013, ADD-014 (gate itself sound) |
| Diagnostics.lua | inspected | t01 | — |
| GoldIntelData.lua (stub + real evidence file) | inspected | t01 (every row parsed) | ADD-001 (ack shape); observations |
| Data.lua | inspected (snapshot; installed differs only by D.unverified) | t01, t02, t07 | ADD-012; the prune path is correct |
| Bounds.lua | inspected | t02 | ADD-001, ADD-018 (policy) |
| Collectors.lua | inspected | t05 | ADD-005, ADD-021, ADD-022 |
| Scanner.lua | inspected | t07(b) | ADD-008 |
| AHButton.lua | inspected | — | GI-031 KNOWN |
| Selling.lua | inspected | t06, t07(c) | ADD-007, ADD-011, ADD-013, ADD-014 |
| Sniper.lua | inspected | t07(a) | ADD-009, ADD-016, ADD-019 |
| Mail.lua | inspected | t03 | ADD-002, ADD-015 |
| Deposits.lua | inspected | t09 | ADD-004, ADD-007 (same pattern) |
| Farming.lua | inspected | — | — |
| World.lua | inspected | — | ADD-018 |
| Gear.lua | inspected | — | — |
| Professions.lua | inspected (data path; panel frames belong to addonui) | — | (ADD-005 upstream) |
| Helpers.lua | inspected | — | — (GI-072 fixed) |
| Tooltip.lua | inspected (data/lookup path) | t01 (tooltips for all 11k items) | ADD-009 (consumer); mixed-install note |
| AHPanel.lua | partially: search, results, flush, quick-scan request paths; UI excluded (addonui) | t06, t08 | ADD-003, ADD-006 |
| Extras.lua | partially: mail collect/send, sold toast and data paths; bag-colour frames excluded (addonui) | t04, t05 | ADD-010 |
| Options.lua | partially: slash subcommands only (frames belong to addonui) | — | — |
| UI.lua, Style.lua, Shell.lua, Tabs.lua, TabDeals.lua, TabCraft.lua, TabAuctions.lua, TabIntel.lua, RouteMap.lua | excluded: frames/tabs/rendering belong to addonui. Only press wiring was checked (Style:290,616; Shell:742-746; Tabs:331) | — | — |

**Reproduction scripts** (all in `/home/claude/bughunt/work/addoncore/`; run with `python3 run.py <script> [--evidence]`):
- `t01_evidence_parse.lua`
- `t02_bounds_ack_table.lua`
- `t03_mail_k_collect.lua`
- `t04_extras_prep_global.lua`
- `t05_globals.lua`
- `t06_commodity_mixed_row.lua`
- `t07_misc.lua`
- `t08_search_flush_logout.lua`
- `t09_duration_owned.lua`

Each has a matching `.out` file. `api_lines.txt` maps each API to its call sites.

**Proposed in-client checks:**
- C-24: commodity search row grouping (`numOwnerItems`), for ADD-003.
- C-01 with an owned-list read just after a post, for ADD-004.
- Open a profession link from chat, for ADD-005.
- Whether AUCTION_HOUSE_CLOSED fires before PLAYER_LOGOUT on `/reload` at the AH, for ADD-006.
- `GetItemInfoInstant` global present, for ADD-012.
- AUCTION_HOUSE_THROTTLED_MESSAGE_DROPPED exists, for ADD-013.

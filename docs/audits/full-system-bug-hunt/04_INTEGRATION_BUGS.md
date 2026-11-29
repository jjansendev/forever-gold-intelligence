# 04 — Integration bug register (addon ⇄ companion app)

Agent: integration. Snapshot `/home/claude/bughunt/src` (main @ f739b56), read-only. Scratch and reproductions: `/home/claude/bughunt/work/integration/`.
Evidence used: `evidence/GoldIntelData.lua` (the real 593,524-byte file), `server.log`, `console.log`, `inst.sha`.
The app server was not started. Every reproduction ran in-process against throw-away SQLite files or in-memory DBs in the work directory. No user DB copy was needed, so port 8875 was never opened.

## 0. Summary

| Sev | Count | IDs |
|---|---|---|
| High | 1 | INT-001 |
| Medium | 8 | INT-002 … INT-009 |
| Low | 8 | INT-010 … INT-017 |
| Info | 3 | INT-018 … INT-020 |

That is 20 findings. 15 are CONFIRMED (12 by a reproduction I ran, 3 by code analysis plus the real file or the real log) and 3 are HIGH CONFIDENCE. INT-005 is POTENTIAL and INT-018 is UNVERIFIED (Info). INT-019 is CONFIRMED by code and the evidence, with no current impact. INT-020 is HIGH CONFIDENCE.

Four of them are left over from GI issues marked DONE: GI-009 (INT-004/005), GI-069 (INT-006), GI-039 (INT-009) and GI-032 (INT-010). GI-064 is partly still open (INT-016). Two KNOWN-IN-FLIGHT items are referenced only (§4).

What holds up (verified): re-importing the same file, also after an app restart, changes no row (`roundtrip.py`). The app's own parser and writer reproduce the user's real data file **byte for byte**. The quick-write JSON cache round-trips the real file exactly, including int keys (`cache_roundtrip.py`). All 11,083 item rows of the real file parse in the addon's `D.item`/`D.resale` without error, and every in-game tab renders the real file with no errors (`t_evidence.lua`, `render_real.py`). The real file uses about 22.5k Lua constants, against the 5.1 limit of 262,143. The existing suites pass: `tools/luarun.py` 232/232, and the pytest import/ack/datafile suites 41/41.

## 1. Pathway map (what really exists)

```
WoW client (addon, Lua)                                   Companion app (Python)                           Inputs joined
──────────────────────                                    ───────────────────────                          ──────────────
GoldIntelDB (account SV, WTF/Account/*/SavedVariables/    autowatch.AutoWatcher (3 s poll, every account   Blizzard API (sources/blizzard →
 GoldIntel.lua), written by WoW at logout / reload  ───►   file; stable-size check 0.5 s) → svparser →      ingest/parsers: bz:<bonus;mods>)
GoldIntelCharDB (per character: activeSession only;        importer.import_export (ONE transaction,         data repo / hub (sources/hub,
 never read by the app)                                     savepoint per section/scan) → SQLite            relabelled repo:blizzard_api)
                                                           writes sv_ack / sv_receipt / cart / cart.done /   auctionhouse.fyi (fyi:<n>)
                                                           ingame.auctions.done / inventory.seen / ...      Everloot (vendors, drops)
GoldIntelData.lua (Interface/AddOns/GoldIntel/), loaded ◄── datafile.DataFileWorker: full build in a child
 by WoW at login and /reload; Data.lua reads it              process (_child_main → write + .addondata.json
 (D.ok: v ∈ {1,2}); Tab*.lua read ext.*                       cache), quick_write (cart / rules / ack patched
                                                            into the cached build, rebase_ages), ext sections
                                                            from companion/ingame/* (v=1), trustexport rows
In-game requests back: cartAdd, cartBought, tabReq (watch/unwatch/tracker removal), durations, deposits, mail,
owned auctions … all via the NEXT SavedVariables save. Posting rules, sniper settings, cart, cartDone, mailPlan,
ack/receipt, fees, durations, cb/xs go app → game via GoldIntelData.lua.
Local API used by the addon: NONE (verified: no network in the addon; GoldIntelData.app is a URL only shown
to the user, "Show in the app"). "marks" in the brief: no such app⇄addon channel exists.
```

Versions: SV `schema` 2 (the app reads 1 and 2 and refuses newer), data file `v`=2/`vm`=1 (the addon reads 1 and 2 and refuses newer), `ext.v`=1, each section `v`=1.

## 2. Contract table (every shared field)

Units: copper unless stated; times are unix seconds in SV and in the data file, and ms in the DB (`_t_ms`). The addon's clock is `GetServerTime()`; the app's is the Mac clock.

| Writer (file:line) | Field | Type / units | Reader (file:line) | Mismatch? |
|---|---|---|---|---|
| Core.lua:136,156,182 | `schema`, `accountKey`, `savedAt` | int; str `%x-%x`; s | importer.py:270-281 | Downgrade relabels a newer schema as 2 (Core.lua:131-136), INT-019. A key reset produces a second key, INT-018. |
| Core.lua:172-176 | `characters[guid].info` {name, nameSuffix, guid, class, race, level, faction, region, realm, t} | str/int | importer.py:502-517, app_repo.py:86-127 | The name is stored as `name.." "..nameSuffix`, while the game compares `UnitName` (INT-008). No time guard on level/class (INT-010). |
| Collectors.lua:139,154 | `money` {copper, t} | copper, s | importer.py:833-839 | OK (INSERT OR IGNORE per (cid,t)). |
| Collectors.lua:146-150 | `moneyLog[]` {seq,t,delta,bal,ctx} | copper | importer.py:967-979 | OK. The ref is `cid:seq:t`, so it stays unique after a seq restart. |
| Collectors.lua:158-202 | `professions{name}` {skill,max,skillLine,parent,t} | int | importer.py:840-853 | OK. An empty `{}` does not wipe anything. |
| Collectors.lua:279-295 | `recipes{id}` {name,prof,profParent,profFix,out,qmin,qmax,reagents{{id,n}},diff,t} | int | importer.py:856-888 | OK. Recipes are only ever added, never unlearned (by design). |
| Collectors.lua:452-460 | `crafts[]` {r,t,t2,n} | s | importer.py:890-897 | OK. The fingerprint is `cid|r|t` and n merges with MAX. |
| Collectors.lua:377,391; AHButton.lua:129 | `inventory.{bags,bank,auctions}` {t, items{id=qty}} | units | importer.py:898-928 | `auctions` carries both houses' snapshots stamped *now* (INT-015). |
| AHButton.lua:115-123 | `owned.{n,f}` {t, list "id,qty,total,status,secs,aid,unit"} | total whole-auction copper; unit per unit or blank | importer.py:929-966, 982-994 | The unit price is KNOWN-IN-FLIGHT. No other unit mismatch was found on this line. |
| Mail.lua:66-96,112-117 | `sales/purchases/returns[]` {t (estimated arrival), rt (read), id,name,qty,gross/paid,cut,deposit,net,k,house,why} | copper, s | importer.py:1070-1108 | Identity is a 10-minute bucket of an *estimate* plus k (INT-004, INT-005). |
| Scanner.lua:135-143, 218; AHPanel.lua:105,161 | `scans[]` {id,t,tEnd,status,faction,neutral,houseBy,me,entries "id,count,buyoutTotal,minBid,q,lvl,itemString[,n]"} | buyout = stack total | importer.py:91-111, 1111-1175 | OK. The app computes unit = total // count (sub-copper floor is the known GI-065). Search rows are price levels, so their listing count is understated (Info). |
| Farming.lua:47-61 | `sessions[]` {id,char,startT,endT,startMoney,endMoney,items,lootCopper,otherCopper,resumedT} | copper | importer.py:774-798 | OK. Idempotent via external_ref. |
| Collectors.lua:432-441 | `vendors[npc]` {name,zone,t,items{id={price,qty,limited}}} | price **per purchase of qty** | importer.py:558-573 → app_repo.py:212 (unit_qty kept) → **datafile.py:446** | The data file sends the per-purchase price as per-unit (INT-007). |
| World.lua:62 | `positions[key]` {k,id,map,x,y,t,n,name,lv} | % map | importer.py:576-598 | OK. Pruned by the ack. |
| World.lua:74-84,198 | `drops["npc:id"]` {w,cw,c,items{id={d,q}}} | counts, copper | importer.py:719-771 | OK (per account, newest save wins). |
| World.lua:229-232 | `npcLevels[id]` {n,lo,hi,t} | int | importer.py:682-697 | OK (min/max merge). Bounds trimming is dead (INT-009). |
| Collectors.lua:505-511 | `trainers[prof][name]` {s,c,l,t} | copper | importer.py:700-716 | OK (newest wins). |
| Deposits.lua:24-37 | `deposits["id:qty:dur:house"]` = "deposit,src,t" | copper for qty | market/deposits.py:63-87 | OK. |
| Deposits.lua:169-220 | `durations[code]` {label,owned,t} | hours | market/durations.py:166-195 | Learned, but calibration ignores it (INT-012). |
| Gear.lua | `itemStats`, `characters.gear/talents` | — | importer.py:525-533, 1022-1059 | Partially inspected (time-guarded replace). |
| AHPanel.lua:240-251 | `cartAdd[]` {k,id,q,max,at,to,g,w} | max = copper per unit | importer.py:632-663 | Later q/max edits are ignored (INT-002). |
| AHPanel.lua:264-272 | `cartBought{k=n}` | units | importer.py:665-672 | Wiped in game when the file is unusable (INT-003). |
| TabAuctions.lua:39-52 | `tabReq[]` {k,op,id,m,at,tr,q,why,t} | — | ingame/auctions.py:241-296 | OK (applied once by key). The answer only reaches the game after a full build (INT-020). |
| datafile.py:357-449 | `v`,`vm`,`t`,`markets[kind]` {id,t,cur,items,tr,deals,cross,vendorFlips,toVendor,shopping,recipes,watch,vars,uv,uvn} | items "mv,min,dpd,med,sig,code,lo,cf,days,ag,rs", copper per unit | Data.lua:36-38,171-216, 152-167 | OK on the real file. `uv` is unknown to the installed addon (INT-019). |
| datafile.py:446-448 | `vendor[id]` | **per purchase** | Data.lua:469-471, Tooltip.lua:131-134, TabIntel.lua:117 (per unit) | INT-007 |
| importer.py:428-436 | `ack[acct]` {t,skip} | s (= savedAt) | Data.lua:572-614 (prune), **Bounds.lua:19-26** | Bounds expects a number (INT-009). |
| importer.py:439-445 | `receipt[acct]` | — | Data.lua:617-633 | OK |
| datafile.py:496-512 | `cart[]` {k,id,q,max,at,to,s,g,w,cf,ag,fl,vd}, `cartDone[]` | copper per unit | AHPanel.lua:224-238, 277-288 | No "bought" goes back, so in-game counters are the only copy (INT-003). |
| datafile.py:756-781 | `mailPlan` {id, items{to,id,q}} | units | Extras.lua:271-386 | `to` is "Name Surname" (INT-008). |
| posting.py:102-105, 261-265 | `post` {d,c,i}, `cb` "cost,dep,src", `xs` | % / copper per unit | Selling.lua:31-44, 102-148 | `cb` is ceiled (INT-013). The `xs` boundary is wrong (INT-006). |
| fees.py / durations.py / posting.sniper_load | `fees`, `durations` {h,src}, `snipe` {…,t} | rate, hours, s | Data.lua (cut), Deposits.lua:223-230, Sniper.lua:381-387 | OK. The real file says durations 2/4/24 h, from the client (INT-012). |
| ingame/*.py | `ext.v`, `ext.<name>` {v,t,…} | — | Tab*.lua, Tabs.lua:55-80 | OK. Rows are dated by the section's own `t`, which a quick write keeps. Names: INT-008. |
| datafile.py:363-370 | `de`, `drops`, `addon` {v,restart}, `app` | — | Data.lua, Core.lua:291-304 | `addon`/`app` are refreshed only by a full build (cosmetic). |

## 3. Findings

### INT-001 · High · Dashboard cart save deletes, and tombstones, in-game cart additions that the importer added after the page loaded
- **Classification:** CONFIRMED (reproduction run).
- **Source → destination:** dashboard (`web/app.js` Cart) → app `/api/cart` → `cart.done` → game (`GoldIntelData.cartDone`).
- **Affected data:** the in-game cart lines (`cartAdd`).
- **Location:** `web/app.js:1920-1935` (the page holds the list it loaded and posts it whole; `cart.unsaved` replays an even older list at line 1923); `core/goldintel/api/server.py:1704-1711` (`gone = set(prev) - items` → `cart.done`); `core/goldintel/companion/importer.py:632-663` (the import appends to `cart`); `addon/GoldIntel/AHPanel.lua:277-283` (the game drops `cartDone` keys).
- **Failure pathway:**
  1. The page loads the cart.
  2. A save from WoW is imported and appends line G.
  3. The user edits anything on the still-open page; it posts its stale list without G.
  4. The server treats G as deleted in the app, writes it to `cart.done`, and the next data file tells the game to drop G.
  5. G is gone on both sides with no message.
- **Reproduction:** `python3 -I work/integration/cart_race.py` (real `App.dispatch`, sample DB). Output:

  ```
  after import, app cart keys: ['cweb1', 'g1795600000772']
  after the page saves its edit, app cart keys: ['cweb1']
  cart.done (tombstones): ['g1795600000772']
  GoldIntelData.cartDone sent to the game: ['g1795600000772']
  ```
- **Expected:** an edit on the page changes only the lines it touched; lines the page never saw survive.
- **Actual:** they are deleted and tombstoned.
- **Impact:** silent loss of cart lines added in game (a planned buy disappears from both UIs).
- **Suggested fix:** send per-line edits or the cart version the page loaded; compute `gone` only against lines the client had seen.

### INT-002 · Medium · Quantity or limit edits to an in-game cart line are ignored once the app has its first copy
- **Classification:** CONFIRMED (reproduction run).
- **Source → destination:** game `cartAdd` → importer → app `cart`.
- **Location:** `importer.py:648` (`k in have` → skip); `AHPanel.lua:240-246` (`ns.cartAddLocal` updates `q/max` of the existing key); `TabCraft.lua:56-57` (adds to the existing key).
- **Failure pathway:** an item is added in game with q=5 and saved; the app imports it. Before the next data file reaches the game, the user raises q to 40 (same key) and saves again. The importer skips the known key. At the next login the game removes its copy (`AHPanel.lua:279-283`) and shows the app's q=5.
- **Reproduction:** `python3 -I work/integration/scenarios.py`. Output: `after save 1 (q=5): [('g1795600000123', 5)]` / `after save 2 (game now says q=40): [('g1795600000123', 5)]`.
- **Expected:** q=40. **Actual:** q=5.
- **Impact:** buys planned in game are under-counted without notice.
- **Suggested fix:** merge q/max for keys that came from the game (newest record wins, by a `t` on the line), or give the edit a new key.

### INT-003 · Medium · `cartBought` (the only record of what the game bought per cart line) is wiped whenever the data file is unusable
- **Classification:** CONFIRMED (reproduction run).
- **Source → destination:** data file (missing, the shipped placeholder, or a newer format) → `AHPanel.lua` PLAYER_LOGIN.
- **Location:** `AHPanel.lua:229-233,284-287` (`cartList()` is empty when `D.ok()` is false, and every app-line counter is deleted); `datafile.py:504-506` (cart rows carry no bought count back).
- **Reproduction:** `python3 work/integration/run_lua.py work/integration/t_cartbought.lua`. Output: `session 1: left to buy of cA = 5` / `session 2 (file refused): cartBought.cA = nil` / `session 3: left to buy of cA = 20 (15 already bought)`.
- **Expected:** counters survive a session without usable app data.
- **Actual:** the game asks you to buy the full quantity again. The app keeps `cart.bought` with max-merge, so the app and the game now disagree.
- **Impact:** a risk of over-buying (money). The trigger is a version skew (app FORMAT newer than the installed addon, which is the user's situation in general), the placeholder after a manual addon copy, or a failed write.
- **Suggested fix:** skip the prune unless `D.ok()`, and send `bought` back in the cart rows.

### INT-004 · Medium · A second identical sale in the same 10-minute bucket is never recorded once the first was collected (STILL-OPEN residual of GI-009)
- **Classification:** CONFIRMED in the mock client (reproduction run).
- **Source → destination:** mailbox → `Mail.lua` → SV → `auction_mail`.
- **Location:** `Mail.lua:112-117` (k = occurrence *within one pass*), `Mail.lua:50-53` (`mailSeen[key]` blocks the key); `importer.py:1070-1077` (same identity in the app).
- **Failure pathway:**
  1. Sale #1 arrives; the pass records it under key `…|bucket#1`.
  2. You take the gold, so the mail is gone.
  3. Four minutes later an identical sale #2 (same item, qty, price, same bucket) arrives.
  4. The next pass numbers it k=1 again. The seen key blocks it, so it is never stored and never reaches the app.
- **Reproduction:** `t_mail_dupes.lua` → `identical sales that arrived 4 min apart, the first collected first: records = 1 (2 real sales)`.
- **Impact:** lost sales, so understated income, sell-through and flip profit. The cart and expire-streak logic also uses sales.
- **Suggested fix:** key mail by something stable per mail (the invoice's own fields plus `daysLeft` rounded to the server's resolution, or count per pass relative to the keys already seen in that pass), not by occurrence order alone.

### INT-005 · Medium · One sale recorded twice when its estimated arrival time crosses a 10-minute boundary between two mailbox visits
- **Classification:** POTENTIAL. The mock reproduction assumes 2 s of jitter in `now - (30 - daysLeft)·86400`; the client's `daysLeft` precision is UNVERIFIED.
- **Location:** `Mail.lua:66,112-113`; `importer.py:1074-1077` (the bucket `t // 600`).
- **Reproduction:**
  - `t_mail_dupes.lua` → `sales records after two visits to ONE mail: 2` (t=1795600199 and 1795600201, buckets 2992666 and 2992667).
  - `scenarios.py` → `auction_mail sale rows: 2 gross total: 4000 (one real sale of 2000)`.
- **Impact:** double-counted sales and profit. The chance is roughly jitter/600 s per visit per mail, and mail stays up to 30 days.
- **In-client check:** keep one sale mail in the box, open the mailbox at least 20 times over a day, then check `#sales`.
- **Suggested fix:** the same as INT-004 (a stable identity), or tolerate ±1 bucket when matching `mailSeen`.

### INT-006 · Medium · Expiries read after a save, but which arrived before it, are counted by neither side (STILL-OPEN residual of GI-069)
- **Classification:** CONFIRMED (reproduction run).
- **Source → destination:** app `xs` (as of the import) plus the game's own mail since the ack → `ns.expireStreak` → Post next.
- **Location:** `Selling.lua:106,115,118` compare the **estimated arrival** `r.t` with the ack's save stamp. The app counts whatever was in the imported save; mail read later has `rt > since` but `t < since`.
- **Reproduction:** `t_streak_boundary.lua` → `app's xs (not imported yet) = 0; mail read after the save: 3 expiries; ns.expireStreak = 0`.
- **Impact:** the "stop after N expiries" rule fails exactly after logging in to a full mailbox; the addon reposts and loses another deposit.
- **Suggested fix:** compare `rt` (the time the mail was read) with the ack's `t`.

### INT-007 · Medium · "Vendor sells for" in game is the vendor's price per purchase (for example a stack of 200 arrows) shown as per unit
- **Classification:** CONFIRMED (reproduction run, plus the real file).
- **Source → destination:** `Collectors.lua:437` {price, qty} → `vendor_price.unit_qty` → `datafile.py:446` `MIN(price)` with no division → `Tooltip.lua:131-134`, `TabIntel.lua:117`.
- **Reproduction:** `python3 -I work/integration/vendor_units.py`. Output: `stored: price 10 for 200 units` / `GoldIntelData.vendor[2512] …: 10` / `app vendor_buy_prices()[2512] (per unit): 1`.
- **Evidence (real file):** `vendor[2512]=9`, `[2515]=45`, `[3030]=270`, `[11285]=900` are arrow and bullet prices per 200, while the same file's AH rows are per unit (`items[2512]="1,1,…"`).
- **Secondary problem:** the query also takes the MIN over every observation ever, while the app's `vendor_buy_prices` (`app_repo.py:219-231`) uses the latest per vendor.
- **Impact:** in-game vendor prices up to 200× too high for stack-sold goods, and inconsistent with the app's vendor flips.
- **Suggested fix:** export `vendor_buy_prices()` (per unit, latest) instead of the raw MIN.

### INT-008 · Medium · Character identity by name: the app's "Name Surname" never matches the game's `UnitName("player")`
- **Classification:** CONFIRMED for the tab matching (reproduction on the real file). HIGH CONFIDENCE for the mail-send failure (in-client check).
- **Source → destination:** `importer.py:511-513` (`name + " " + nameSuffix`) → `character.name` → `ext.crafting.chars[].n` / `ext.auctions.mine[].ch` / `services.py:1914-1926` crafter → `datafile.mail_plan` `to` → `TabCraft.lua:37-41`, `Extras.lua:273-277,321`, `TabAuctions.lua:33,144`.
- **Reproduction:** `t_names.lua` with the real file and `UnitName`="Jarragar". Output: `ext.crafting.chars[1].n = Jarragar Lodeglimmer`, `TabCraft myIndex = nil (expected 1)`, `My auctions rows whose ch equals this character's info.name: 0 of 37`.
- **Evidence:** all 4 characters in the real file carry a surname.
- **Impact:**
  - "My recipes / my plans" are never selected in Crafting.
  - The crafting-material mail plan treats your own character as someone else. It puts "Name Surname" in the recipient box, so the mail is refused ("didn't go").
  - The same mismatch explains the KNOWN-IN-FLIGHT doubled My-auctions rows.
- **Suggested fix:** carry the plain name (`info.name`) or the GUID in every app→game character reference, and compare GUIDs in game.

### INT-009 · Medium · Bounds.lua never trims: it expects the ack as a number, the app writes a table (STILL-OPEN residual of GI-039)
- **Classification:** CONFIRMED (reproduction run).
- **Location:** `Bounds.lua:22-23` against `importer.py:428-436` (format 2 `{t=,skip=}`); `Data.lua:572-581` handles both shapes.
- **Reproduction:** `t_bounds_ack2.lua` → format 1: `items removed = 5`; format 2 (as the app writes it): `items removed = 0 left = 5`.
- **Impact:** the item cache (30-day TTL, 20,000 cap) and the npcLevels cap are dead, so the SavedVariables grow without bound and /reload and logout slow down. No data is lost.
- **Suggested fix:** use `ns.ackFor(db)` in `ackTime()`, and add a format-2 case to `test_bounds.lua`.

### INT-010 · Low · An older save overwrites newer character facts (level, class, race, faction, home market) (residual of GI-032)
- **Classification:** CONFIRMED (reproduction run).
- **Location:** `app_repo.py:116-118` (`COALESCE(?, level)` with no time guard); `importer.py:515-517`.
- **Reproduction:** `scenarios.py` → `newer save (level 60): 60` / `then an OLDER save (level 52…): 52 older_ignored: {}`.
- **When it happens:** a restored or copied WTF, a second WoW root in `WOW_ROOTS`, or a re-imported `.bak`.
- **Suggested fix:** keep `info.t` per character and update only when it is newer.

### INT-011 · Low · A save read while WoW is still writing it is then marked "broken" under the signature of the completed file, so the complete save is not imported until WoW writes again
- **Classification:** CONFIRMED (reproduction run).
- **Location:** `autowatch.py:111-123` (stable-size check, then read); `154-156` (re-`stat` after the failure).
- **Reproduction:** `python3 -I work/integration/autowatch_partial.py` → `complete file on disk: size 7891 | watcher's 'don't retry' signature size: 7891` / `tick 2 …: NOT imported`.
- **Impact:** import and ack are delayed until the next logout or reload, and the status shows "error". No data is lost, because the addon keeps unacked records.
- **Suggested fix:** record the signature taken *before* the read as the failed one.

### INT-012 · Low · Demand calibration ignores the auction durations the addon learned in game
- **Classification:** HIGH CONFIDENCE (code). Effect UNVERIFIED.
- **Location:** `market/calibration.py:43,332-337` (hard-coded 2/8/24 h) against `market/durations.py:85-104`. The expiry model and the data file use the learned table.
- **Evidence:** the real file has `durations = {h={2,4,24}, src="client"}`, which is not the assumed 2/8/24.
- **Impact:** if code 2 really is 4 h, post times are misestimated by up to 4 h, which skews your sales-share calibration.
- **In-client check:** C-01. Confirm what code 2 lasts. 4 h may itself come from a wrong label/owned detection: worth checking `GoldIntelDB.durations[2]` (label vs owned).
- **Suggested fix:** derive `DURATIONS_S` from `durations.table(repo)`.

### INT-013 · Low · The cost basis sent to the game (`cb`) rounds the per-unit deposit and cost up to whole copper
- **Classification:** CONFIRMED (code plus the real file).
- **Location:** `posting.py:263` (`math.ceil`) against `Selling.lua:150-155`. The app's own preview (`posting.price`) uses the unrounded values.
- **Evidence:** `cb["6289"]="3,1,f"`, `cb["2320"]="11,1,f"`.
- **Impact:** for 1-20 c commodities the in-game cost floor rises by up to (1 c + 1 c)/(1-cut). It can *hold* items that the app's preview would post. The app and the game disagree.
- **Suggested fix:** send decimals, or per-stack totals.

### INT-014 · Low · The data-file writer emits non-finite floats as `inf`/`-inf`/`nan`; `-inf` makes the whole file fail to load in game
- **Classification:** CONFIRMED for the writer (reproduction run). POTENTIAL for reachability: no current producer was found.
- **Location:** `datafile.py:724-725`.
- **Reproduction:** `python3 -I work/integration/nonfinite.py` → `nan`/`inf` load as nil fields; `-inf: … attempt to perform arithmetic on a nil value (global 'inf')`. GoldIntelData stays nil, which also triggers INT-003.
- **Suggested fix:** map non-finite values to nil, or raise, in `to_lua`.

### INT-015 · Low · The "auctions" inventory place is re-stamped *now* while it includes the other house's possibly days-old snapshot
- **Classification:** HIGH CONFIDENCE (code).
- **Location:** `AHButton.lua:125-129` → `importer.py:898-926` (stored with t = now).
- **Impact:** auctions that sold or expired at the house not visited stay counted as held stock (worth, Inventory Health, the trackers' `on_ah`), with a fresh date.
- **Suggested fix:** export per-house `t`, or the min of the two houses' `t`.

### INT-016 · Low · The child build writes `GoldIntelData.lua` outside the worker lock, and a failed cache save lets the next quick write restore old prices (residual of GI-064)
- **Classification:** HIGH CONFIDENCE (code). Not reproduced.
- **Location:** `datafile.py:792-796` (child: write, then `save_cache`; an OSError is only logged), `909-921`, `864-865`.
- **Failure pathways:**
  - A quick write ("Cart sent to the game") can be overwritten by the child's file built from the cart as it was at start. The post-build quick write fixes it unless the child fails after writing, which leads to an in-process rebuild that takes minutes.
  - If `save_cache` fails, the post-build quick write puts the previous build's prices back, with `prices_at = now`.
- **Suggested fix:** the child writes to a temp path only; the parent swaps it in under `_lock` and only together with a successful cache.

### INT-017 · Low · Logs from the in-game data build (section failures, over-budget, unverified houses) never reach the server log
- **Classification:** CONFIRMED (code plus evidence).
- **Location:** `datafile.py:813-819` (child stdout and stderr are captured; stderr is logged only on a non-zero exit); `datafile.py:459-461`; `ingame/__init__.py:188-209`.
- **Evidence:** `server.log` has 0 `datafile section` lines, although the real file has 4 ext sections built.
- **Impact:** a broken in-game tab section (`err = "build failed"`) is invisible to the user and to support.
- **Suggested fix:** return the section report in the child's JSON summary and log it in the parent.

### INT-018 · Info · The real data file carries two account keys for the one WTF account: GoldIntelDB was apparently reset once
- **Classification:** UNVERIFIED (the user's SavedVariables could not be read).
- **Evidence:**
  - `ack = {"6b072ea0-0": t=1795634608, "6b0735b2-0": t=1795901931}`.
  - The second key's time part, 0x6b0735b2 = 1795634610, is 2 s after the first key's last acknowledged save.
  - `server.log` names only one account folder.
  - Both keys end in `-0`, so they were made by the pre-c01769e key code.
- **Impact:** a reset loses mailSeen, cartBought, cartAdd and tabReq in game. The app has no detection or notice for it.
- **In-client check:** look at `GoldIntelDB.accountKey` and `db.characters` against the app's characters; check whether `GoldIntel.lua.bak` exists or a load error occurred around that time.

### INT-019 · Info · Version skew: the installed addon is older than main
- **Classification:** CONFIRMED (code plus `inst.sha`). No current impact.
- **Evidence:** `inst.sha` Data.lua = commit 09a462a's, which lacks `D.unverified`.
- **Impact:** a market sent as an unverified Blizzard house (`markets[kind].uv`) is shown by the installed addon as your own verified market. The current real file has no `uv`.
- **Related contract issue:** `Core.lua:131-136` relabels a newer SV schema as its own (2). If a future schema 3 changes a field's meaning, the app would import it as schema 2.
- **Suggested fix:** keep `db.schema` at max(own, stored) and let the importer decide; bump `vm` or `v` when markets gain semantics the old addon would misread.

### INT-020 · Info · "Save now … You also get the app's newest prices" is not what happens
- **Classification:** HIGH CONFIDENCE (code).
- **Location:** `Core.lua:249`; `datafile.py:899-907` (a full build only on a token change and at least max(5 min, 3× build time) apart; no trigger after an import); `autowatch.py:121-131` (no `trigger()`).
- **Impact:** the ack, receipt, `tabReq` answers (`ext.auctions.done`) and the prices of a save reach the game only after the next full build *and* another /reload. Requests stay "pending" in game for several reloads.
- **Suggested fix:** call `trigger()` / `quick_once()` after an import (ack, receipt and done are user state), and word the prompt as "prices from the app's last build".

## 4. KNOWN-IN-FLIGHT (reference only)
- My auctions doubled rows (the live/app merge fails): the root cause in this snapshot is the name mismatch in INT-008 (`TabAuctions.lua:144` `r.ch == me`).
- Owned-auction unit price divided twice: being fixed on another branch. No other unit mismatch was found on the owned-auction line, but see INT-007 and INT-013 for others nearby.
- Tab column overlap and clipping, resizable windows: not in scope here.

## 5. Synchronisation checks done (no defect found)
- **Idempotency:** the same file twice, then after an app restart (new connection), gives identical row counts in 12 tables; the second import stores 0 scans (`roundtrip.py`). The existing suites `test_import_identity`, `test_import_atomicity` and `test_ack_protocol` pass.
- **Ack/prune ordering:** the ack is `savedAt` of an imported save, and prune runs at the next ADDON_LOADED, only for records ≤ t. Records created after the save carry later times, and a pruned record is always in a file already on disk that the app has imported. No loss path was found apart from a DB restore from backup, which the restore warning already covers.
- **Interrupted import:** a single transaction with savepoints (GI-011, test passes). A partial SV read is covered in INT-011.
- **Partial writes of GoldIntelData.lua:** mkstemp plus `os.replace`, so the game reads either the old or the new file. On Windows, `os.replace` over a file WoW holds open is UNVERIFIED.
- **Multi-account:** every account file is watched (`autowatch.py:45-90`); ack and receipt are keyed per account.
- **Encoding:** UTF-8 names round-trip; `_lua_str` escapes `"` `\` and control characters as `\ddd`. No long strings are used, so `]]` cannot break the file.
- **Data file size:** 593 KB and about 22.5k constants, well under the Lua 5.1 limits. Load in the mock took 35 ms (not WoW).

## Appendix A — Reproduction scripts (all in `/home/claude/bughunt/work/integration/`)

| Script | What it shows |
|---|---|
| `parse_evidence.py` | The real file through the app's svparser; field checks |
| `drive.lua`, `run_lua.py` | Runner for Lua tests with the addon's mock and an optional real data file |
| `t_evidence.lua` | The real file through Data.lua (11,083 rows, 0 errors) |
| `render_real.py` | Every tab rendered with the real file |
| `cache_roundtrip.py` | Real file: parse, cache, render, byte-identical |
| `roundtrip.py` + `export_sv.lua` | Idempotency with an addon-written SV (from `test_zz_export.lua` via `luarun.run_addon_tests(EXPORT_PATH)`) |
| `scenarios.py` | INT-002, INT-005 (app side), INT-010, the key reset |
| `cart_race.py` | INT-001 |
| `t_cartbought.lua` | INT-003 |
| `t_mail_dupes.lua` | INT-004, INT-005 |
| `t_streak_boundary.lua` | INT-006 |
| `vendor_units.py` | INT-007 |
| `t_names.lua` | INT-008 |
| `t_bounds_ack2.lua` | INT-009 |
| `autowatch_partial.py` | INT-011 |
| `nonfinite.py` | INT-014 |

Synthetic DBs were deleted after the runs. Python may have written `__pycache__` bytecode under `src/`; no source file was changed.

## Appendix B — Per-file inspection register

| File | Status | Findings |
|---|---|---|
| core/goldintel/companion/svparser.py | inspected (full) | — (robust; the latin-1 fallback is noted) |
| core/goldintel/companion/importer.py | inspected (full) | INT-002, 004, 005, 008, 010, 015 |
| core/goldintel/companion/autowatch.py | inspected (full) | INT-011, 020 |
| core/goldintel/companion/datafile.py | inspected (full) | INT-007, 014, 016, 017, 020 |
| core/goldintel/companion/trustexport.py | inspected (full) | — |
| core/goldintel/companion/ingame/__init__.py | inspected (full) | INT-017 |
| core/goldintel/companion/ingame/auctions.py | inspected (full) | INT-008 (ch) |
| core/goldintel/companion/ingame/crafting.py | partially (chars, trust) | INT-008 |
| core/goldintel/companion/ingame/deals.py, intel.py | partially (trust fields) | — |
| core/goldintel/db/app_repo.py | partially (characters, items, inventory, vendor) | INT-007, 010 |
| core/goldintel/market/durations.py | inspected (full) | INT-012 |
| core/goldintel/market/deposits.py | partially (import_saved) | — |
| core/goldintel/market/calibration.py | partially (track_owned, _post_time) | INT-012 |
| core/goldintel/posting.py | partially (rules, v2 export) | INT-013 |
| core/goldintel/ingest/variants.py | inspected (full) | — (C-14 is known) |
| core/goldintel/ingest/parsers.py | partially (Blizzard units) | — (units are consistent) |
| core/goldintel/api/server.py | partially (save_cart, datafile/autowatch wiring) | INT-001 |
| core/goldintel/services.py | partially (my_auctions, crafter) | INT-008 |
| core/goldintel/appupdate.py, backup.py | partially (rollback/restore effect on the ack) | — |
| web/app.js | partially (Cart) | INT-001 |
| addon/GoldIntel/GoldIntel.toc, Core.lua, Bounds.lua, Collectors.lua | inspected (full) | INT-009, 019, 020 |
| addon/GoldIntel/Data.lua | inspected (~75%: format, rows, trust, ack, owned price) | INT-003 (via D.ok) |
| addon/GoldIntel/Mail.lua | partially (1-140: read/store) | INT-004, 005 |
| addon/GoldIntel/AHPanel.lua | partially (search rows, cart) | INT-002, 003 |
| addon/GoldIntel/AHButton.lua | partially (owned auctions) | INT-015 |
| addon/GoldIntel/Scanner.lua | partially (row format, store) | — |
| addon/GoldIntel/Selling.lua | partially (rules, streak, cost basis) | INT-006, 013 |
| addon/GoldIntel/Deposits.lua | partially (deposits, durations) | INT-012 |
| addon/GoldIntel/Sniper.lua | partially (settings sync) | — |
| addon/GoldIntel/Farming.lua, World.lua | partially (SV writers) | — |
| addon/GoldIntel/TabAuctions.lua, TabCraft.lua, Tabs.lua, Extras.lua, Tooltip.lua | partially (contract readers) | INT-007, 008 |
| addon/GoldIntel/GoldIntelData.lua (placeholder) | inspected | INT-003 trigger |
| addon/GoldIntel/Gear.lua, TabDeals.lua, TabIntel.lua, Shell.lua, UI.lua, Options.lua, Press.lua, Professions.lua, Helpers.lua, Style.lua, RouteMap.lua, Diagnostics.lua | excluded / only rendered (`render_real.py`) | UI and logic belong to the addon agents; the contract was exercised by the render with the real file |
| core/goldintel/sources/hub.py, blizzard.py, house_match.py, everloot_sync.py | excluded | hub and Blizzard inputs belong to the companion and security agents; joining with addon keys was checked via variants.py and parsers.py only |
| evidence/server.log, console.log | scanned | INT-017, INT-018. console.log has HTTP handler tracebacks (companion scope) |

# Gold Intel: in-client and live verification (release engineer checklist)

Audited 2026-12-09, version 0.19.0 (`3870a5f`). This is the ordered list of what can only be confirmed in the live
WoW: Forever client or against live Blizzard, data-repo and platform endpoints. Sources: `docs/RELEASE_CHECKLIST.md`
(IDs kept), `docs/RISKS.md` (R*, M11), `docs/audits/full-system-bug-hunt/17_REMEDIATION_VERIFICATION.md` §4 and §6
(NEEDS IN-CLIENT CHECK), `docs/audits/ISSUE_STATUS.md` (USER ACTION).

Nothing here was run by this audit: no client, credentials or Mac/Windows machine were available. Expected
observations come from the code and the checklist, not from the game. Where the code handles two possible client
behaviours, both are named.

## 0. Before you start

1. Install the addon and app from the commit being released (`python3 tools/check_version.py` → "version X everywhere";
   in game `/gi` shows the same version).
2. Back up `WTF/Account/<account>/SavedVariables/GoldIntel.lua` and the app database (Settings → Backups → Create).
3. Use a character with a little gold at a faction AH; a second character or account for the two-seller checks.
4. Record for every check: date, client build (`/dump GetBuildInfo()`), UI scale, result, and the `/gi diag` lines
   quoted in the row. Keep the record in the repository (`QA_GAPS.md` Q-28).
5. `/console taintLog 1` for the session; `/gi errors` must be empty at the end.

**ID collisions in `docs/RELEASE_CHECKLIST.md`:** C-44 and C-45 each name two checks. Below they are C-44a/C-44b and
C-45a/C-45b; renumber them in the checklist.

## 1. Minimum set: release blocked until these pass

A wrong result here costs gold or corrupts sales records. Order = order to run.

| # | ID | Steps | Expected | If it fails: change |
|---|---|---|---|---|
| 1 | A1 | Log in; `/gi diag` | No Lua error; every line green or a known optional API (`GetItemInfo`, `GetSkillLineInfo`, `GetMerchantItemInfo` absent is expected) | Mark the API optional or add a fallback in `addon/GoldIntel/Diagnostics.lua` and the collector that uses it |
| 2 | C-03, C-02 | At the AH press, one at a time: Scan, a search, a sniper page, Read my auctions, Post next, confirm, Cancel next, Buy. Then `/gi diag` | Each press sends exactly one AH request ("presses / requests sent / refused" grows by 1 per press); no `ADDON_ACTION_FORBIDDEN` / `BLOCKED` listed | `Press.lua` (press gate, `ns.ahReady`); the fallback message for the event actually seen |
| 3 | T-01 (GB-002) | Sell page, then Trackers; press the Next-action key on each; hide the window and press it | The key does exactly what the gold button shows; never posts from a page whose button is something else | `Selling.lua` `ns.nextAction`, `Shell.lua` `barAction`; add the case to `tools/addon_test/test_trade_buyqty.lua` |
| 4 | T-02 (GB-003) | At a busy AH click two rows quickly, then Buy | Bar says "busy"; Buy keeps the first item's quantity | `AHPanel.lua` search target handling (target and quantity set together only when a search goes) |
| 5 | C-24 (GB-015) | List 1 unit at a price another seller uses; search it; `/dump C_AuctionHouse.GetCommoditySearchResultInfo(id, 1)` | One row with `quantity` = all units and `numOwnerItems` = yours, or one row per seller; My auctions says "matched"; Buy counts only the other seller's units | `AHPanel.lua` own-units handling (`ns.ah.mixedRows`); `tools/addon_test/test_ahpanel.lua` |
| 6 | V-01 (GB-055) | Browse a commodity listed at several prices; compare `totalQuantity` with units at `minPrice` | Record which it is. The sniper assumes one unit until a search confirms more, so either is safe | If `totalQuantity` is only the cheapest price's units: `Sniper.lua` may use it for sizing; else keep. Update the comment and `test_sniper.lua` |
| 7 | T-03 (GB-054) | Fresh login, Post next on a stack whose item is not cached | Posts the whole stack as a commodity | `Selling.lua` commodity-status fallback |
| 8 | C-05 | Post far below market | `needsConfirmation` or `AUCTION_HOUSE_POST_WARNING`, then a second press confirms | `Selling.lua` confirm path (`ConfirmPostItem` / `ConfirmPostCommodity`); `test_confirm.lua` |
| 9 | C-07, T-05 | Cancel an auction with bids impossible, read the message; start a commodity quote then let the price rise or close the AH | Cancel message shows `GetCancelCost`; no stuck purchase, `ns.press.released` counts it | `Selling.lua` cancel text; `Press.lua` quote release |
| 10 | C-08 | With taint logging on: search with Gold Intel, then buy with Blizzard's own buttons | No Gold Intel line in `Logs/taint.log` | The hook named in the log; if it is the Blizzard-window option, turn its default off (`AHPanel.lua` "Show it in Blizzard's AH window") |
| 11 | A2 | Full scan; pick a 20-stack auction and compare the addon's unit price with the AH | `buyoutPrice` is the whole-auction total and the addon divides by count: unit price matches | `Scanner.lua` row parse; importer `parse_scan_row` (`companion/importer.py:209`); every stored unit price from scans is then wrong by the stack size: re-scan after the fix |
| 12 | C-06 | Post 20 of a commodity; `/dump C_AuctionHouse.GetOwnedAuctionInfo(1)`; `/reload` at the AH; open My auctions in game and in the app | `buyoutAmount` per unit (seen per unit on 2026-11-28); each auction listed once, same "Each" in the app | `market/owned.py`, `companion/importer.py` `parse_owned_line`; `test_owned_unit.py`, `test_owned_merge.lua` |
| 13 | C-29 (GB-029/057) | Sell one auction; read the sale mail | Money = gross − cut + deposit (deposit refunded on a sale) | If not refunded: `fees.py` `quote` (`deposit_refunded_on_sale`), `market/expiry.py` (deposit is then a certain cost), `posting.py` `cost_floor`, `farming/realized.py`; update RISKS R4 |
| 14 | N6 | For 5 items (cheap and dear, stack 1 and 20, each duration): note `C_AuctionHouse.CalculateCommodityDeposit` / `CalculateItemDeposit`; let the addon learn them (`Deposits.lua`), save, import | App shows the same deposits as "observed"; the in-flight estimate (if merged) is within its stated error of them | The estimate's candidate formula (`market/deposit_estimate.py`, in flight) or keep "unknown"; never hard-code a formula that these samples contradict. Reword N6 in the checklist (it still says "configured model") |
| 15 | C-01 (GB-034/061) | Post with each duration code 1, 2, 3; compare the AH's time left with `/dump GoldIntelDB.durations`; note whether `AUCTION_HOUSE_AUCTION_CREATED` passes the auction id | A full table from "owned" readings. The code assumes 2/8/24 h; an earlier real file had `{2, 4, 24}` | If not 2/8/24: nothing to edit in the table (the client reading overrides `ASSUMED_HOURS` in `market/durations.py`); re-run calibration; update `docs/USER_GUIDE.md`, RISKS, the data repo's workflow comment; check `data-repo/lifecycle.py` uses the same hours |
| 16 | S1, S2 (GB-013/021) | Keep one sale mail; open the mailbox ~20 times over a day; then let an identical sale arrive minutes after collecting one. After an addon update with mail in the box, open the mailbox | `#sales` grows by 1, then both identical sales are recorded; nothing new for mail recorded before the update | `Mail.lua` `MATCH_S` (60 s; widen if `daysLeft` is rounded); `companion/importer.py` `mail_fingerprint`; `test_mail_identity.lua`, `test_mail_identity_roundtrip.py` |
| 17 | IC-3 (GB-073) | Collect all on a busy mailbox | Each mail's gold taken once; status figure = gold received | `Mail.lua` collect loop |
| 18 | C-30 (GB-058) | An item with a fractional cost basis: compare the in-game cost floor with the app's Posting preview | Equal; `Selling.lua` holds only below ceil(cost ÷ (1 − cut) + expected deposit loss) | `posting.py` `cost_floor` / `Selling.lua` |
| 19 | N1 | `python3 -m goldintel.cli sync-blizzard --ruleset pvp` with your keys | 15 houses; item and commodity payloads parse with zero rejections; note `Last-Modified` cadence | `ingest/parsers.py` `parse_blizzard_house`, `sources/blizzard.py`; a recorded response as a fixture in `core/tests/test_sources.py` |
| 20 | N2 | One full in-game scan, import; Settings → Blizzard houses | Your house matched with overlap ≥ 30% and 3× the runner-up (`sources/house_match.py`) | Thresholds `MIN_OVERLAP`, `MIN_MARGIN`, `WINDOW_MS`; record the real overlap as a fixture in `test_house_match.py` |
| 21 | Data repo | Compare the published `fetch.py`, `lifecycle.py` with `data-repo/` (finding GF-09); open `manifest.json` on the `data` branch | Files identical; newest snapshot under 2 h old; no `errors` | Push the app's copies to the data repo; re-enable the schedule on the Actions tab if paused |
| 22 | L1 | Start by each path: Mac app, Windows launcher, Chrome `--app`, `python -m goldintel.cli open-dashboard`; a second browser without the link; `watch --remote` | Signed in on the first four; sign-in page on the fifth; the bearer client pushes | `api/localauth.py`, the launcher in `macos/` or `windows/goldintel_win.py` |
| 23 | C-88 | Start the app on a copy of a real 0.17.2 database | Log names a pre-migration backup; `GET /api/db/health`: `plans.findings` empty, no error; Farming drop rates unchanged | `db/repository.py` migration step 17 or 18; restore the backup |

## 2. Run next (ordered by risk)

### 2.1 Records: sales, cart, saved data
| ID | Steps | Expected | If it fails: change |
|---|---|---|---|
| S6 (GB-014) | Mailbox with expiries of an item; Post next on it | Stops at the configured number of expiries | `Selling.lua` expire-streak guard; `test_expire_streak.lua` |
| S3 (GB-004/025) | Add a cart line in game; keep the dashboard Cart open; `/reload`; edit another line in the app. Raise an in-game quantity and `/reload` | The in-game line survives both sides; the app shows the new quantity | `companion/cartsync.py`, importer `_import_cart` |
| S4 (GB-026) | 100 lines in the app's cart; add one in game; `/reload` twice | "cart full (100 lines) … not added" in status and chat | importer `_import_cart`, `ack_for_addon` |
| S5 (GB-016) | Force a non-finite number into the save (e.g. a division by zero in a debug build) | `inf` / `-nan(ind)` / `1.#INF` read and left out; import warning "bad values"; the rest imports | `companion/svparser.py` number grammar; add the spelling to `test_input_fuzz.py` |
| C-21 | Send crafting materials: press 1 attaches, press 2 sends | Credited counts match the mail | `Mail.lua` materials plan; `crafting/plancredit.py` |
| S7 (GB-031) | Surnamed character: Crafting tab "my recipes"; materials mail plan | Selects the logged-in character; types the plain name | importer `_claim_surnamed_row`, `TabCraft.lua` |
| C-15 | Two accounts, or reset the saved data | Different `GoldIntelDB.accountKey`, random part not 0 | `Core.lua` account key |
| S8, C-67 (GB-146) | Saved data stamped by a newer schema; log in; scan; `/reload` | Chat "This older version only reads it"; file unchanged; Home and Settings say read-only | `Core.lua` read-only mode; relies on WoW saving `GoldIntelDB` as it stands after `PLAYER_LOGOUT` |
| C-85 | Put the 0.17.2 addon over a format-3 save, log in, `/reload`; put this version back | File unchanged (schema 3); everything present | `Core.lua` schema guard |
| C-60, C-61, C-64 | Clear cart (own confirm window), remove one line, add the same item from Deals; round-trip through the app | Lines cleared stay cleared; one line per item; no taint | `AHPanel.lua` cart functions, importer `_import_cart_removals` |
| C-63 | Two suffix variants in the cart; Buy one | Two "(one variant)" lines; Buy skips the other suffix; confirms the suffix is field 7 of the item link | `ingest/variants.py`, `Tooltip.lua`, `AHPanel.lua` variant match; with C-14 |
| C-45a, C-46, C-47, C-45b | Cart by house at the Neutral AH on an Alliance character; file time line; Fit to my capital on and off | As the checklist rows describe: lines for another house are not buyable here; HH:MM matches "✓ Sent at"; split lines "N of M", Buy stops at N | `AHPanel.lua` (`ns.cartHere`), `CartFit.lua`, `cartalloc.py` |

### 2.2 Calibration: scans, throttles, demand assumptions
| ID | Steps | Expected | If it fails: change |
|---|---|---|---|
| C-04 | Full scan; try again at once; time until allowed | Throttle length recorded (the addon self-throttles 15 min: `Scanner.lua` `THROTTLE`) | `Scanner.lua` `THROTTLE`; ARCHITECTURE §2 |
| C-27 (GB-083) | A scan whose answer comes after 90 s (big house) | Read as "late"; cooldown shows | `Scanner.lua` late-answer path; `test_scanner_late.lua` |
| C-40, C-41 | Before any search and 5 s after one: `/dump C_AuctionHouse.IsThrottledMessageSystemReady()`; `/gi diag` throttle lines | Record present / true / false / nil and which events fire | `Press.lua` `ns.ahReady` (advisory); if it reads false at rest, keep the override |
| T-04 (GB-089) | Press fast | "busy", not a 15 s timeout; `ns.throttleDropEvent` true | `Press.lua` |
| M11 | Buy 1 unit of a commodity with several prices | The cheapest unit is taken first | `market/lifecycle.py` ("proven cancel", buy frontier); RISKS M11 |
| C-28 (GB-033) | Search at the AH, `/reload` without closing it | The search is in the save (`/gi size` or a search batch in the app) | `AHPanel.lua` flush at `PLAYER_LOGOUT` |
| C-22 | Ask or test: do realms of one region and ruleset share auction houses? | Record the answer | If per realm: `POST /api/settings {"markets.per_realm": true}` (`markets.py` `PER_REALM_SETTING`); document it |
| A8 | Open the AH in Gadgetzan, Booty Bay, Everlook; on a non-English client too | Detected as Neutral, cut 15% in the helper | `Helpers.lua` `NEUTRAL_TOWNS` (English names only): add localised names or detect by the AH NPC |
| C-69 | Read auctions at Horde, then open the Gadgetzan AH | My auctions empty, Listed 0; Home deals are the Neutral house's | `AHPanel.lua`, `Shell.lua` house switch |
| C-79 | Collector updated; Share my gap scans; a full scan 20+ min after the house's last Blizzard update | "Gap scans: … sent 1 scan(s)"; a second install shows "Newer price from other players" | `sources/shared_sales.py`, `collector/src/index.js` |

### 2.3 Data capture: recipes, inventory, prices
| ID | Steps | Expected | If it fails: change |
|---|---|---|---|
| A3 | Open a profession; `/gi recipe <name>` | `outputItemID`, `quantityMin/Max`, reagent `quantityRequired` present | `Collectors.lua` recipe capture; importer recipe section |
| A4 | A character with First Aid | Shown in the Professions tab; skill-line ids are the classic ones | `Collectors.lua` skill-line fallback |
| A5, C-82 | Visit a vendor; later hover an item whose vendor price changed | Vendor prices appear after an import; `GoldIntelDB.items[id]` has today's `t`, `sellWas` on a change; AH → vendor list follows | `Collectors.lua` vendor capture; `market/vendor_check.py` |
| C-13 | Visit a token or currency vendor | Extended-cost items are not stored as gold prices | `Collectors.lua`; `sources/community.py` `EXTENDED_COST_KEYS` |
| A6, C-12 (GB-085) | Bank open: deposit an item; check bag 5 | Bag 5 is the reagent bag; bank count updates | `Collectors.lua` bag ranges; `test_bank_bags.lua` |
| A7 | In and out of combat: money and item ids readable | Not secret outside combat | `issecretvalue` guards (`ns.isSecret`) |
| C-25, C-25b (GB-035) | Open a linked profession from chat and a guild member's; unlearn a profession | None saved as yours; an unlearned profession's recipes go for that character only | `Collectors.lua` (`IsTradeSkillLinked`, `IsTradeSkillGuild`, `IsNPCCrafting`); `test_recipes_window.lua` |
| C-26 (GB-088) | `/dump C_Item.GetItemInfoInstant(5240)`; hover a wand | Works; bare `GetItemInfoInstant` absent; a wand shows no disenchant value | `Data.lua` |
| C-14 | A random-suffix item: is the suffix item-string field 7 or a bonus id? Does tooltip data carry `data.hyperlink`? | Record both | `ingest/variants.py`, `Tooltip.lua` (`tt:GetItem()` fallback) |
| C-11 | Re-open a partly looted corpse; `/gi diag` | "last loot source" says "seen before" | `Farming.lua` loot source key |
| C-48, C-49, C-50, C-74 | Disenchant from bags with auto-loot on and off, two back to back, `/reload` right after; in a farming session disenchant and open a lockbox | One record per cast with its item and materials; `/gi diag` "disenchants: 1 cast(s); item from use 1; materials from loot 1"; neither counts as farming loot | `Disenchant.lua` hooks (spell id by name, `GetLootSourceInfo`); `Farming.lua` |
| C-16 | Settings "Saved data: about N MB" vs the file size | Close | `Bounds.lua` size estimate |
| C-84, C-86, C-87, C-91, C-92, C-93 | Item-stats format 3, unchanged sections, pruning, stubs, the stub guard (run the `/run` one-liners in the checklist) | As each checklist row says; no hitch at login | `Gear.lua`, `Bounds.lua`, `companion/statcodes.py`, importer `_import_item_stats`, `_without_stubs` |
| IC-4, IC-4b, C-65 (GB-149) | Computer clock an hour ahead, then behind; `/reload` | Settings names the skew; ages in tabs match Home; no false stale banner | `Data.lua` clock-skew handling; `companion/datafile.py` receipt time |
| S9 (GI-112) | An item whose name came from the data repo or Blizzard with WoW colour escape codes in it | Plain text in tooltips and every tab | `companion/datafile.py` name cleaning; `test_markup_names.py` |
| V-02 (GB-169) | `/dump C_Item.GetItemStats(link)` on an item with "+1% hit" and one with "+N Defense" | Record keys and values; values above 10 stay unscored | `gear/itemstats.py`, `gear/rules.py` rating keys |

### 2.4 Trading helpers and the Blizzard window
| ID | Steps | Expected | If it fails: change |
|---|---|---|---|
| C-42, C-43 | Click a Cart row; click a second before the first answers; click one for an item never seen this session | One search per click; "not searched … hasn't answered yet" on the second; uncached items still search | `AHPanel.lua` search path (`ns.ah.keyFallback`, `loadRequested`) |
| C-44a, C-77, C-78 | Option "Show the item in Blizzard's AH window" on; click cart rows in turn; buy with Blizzard's Buy Now | Blizzard's window opens each item; quantity box shows what the line needs; purchases counted; no "Interface action failed" | `AHPanel.lua` lines 1320-1596 (Blizzard window follow, strip, buy hooks); if blocked the option turns itself off: make that the default |
| C-44b | Option "Type the item's name into Blizzard's AH search box" | The name is typed; Buy buys the row's quantity | `AHPanel.lua` |
| C-70, C-71 | Item in the sell frame with no other sellers; no Posting Rules saved, then saved | Helper price = Sell page price; "1c under" undercuts by 1c; saved rules win after `/reload` | `Selling.lua`, `posting.py` |
| C-80 | Hover a listing row in Blizzard's window; hover a bag item | "Profit if bought now: …" on listings only | `Tooltip.lua` |
| C-81 | Home → Start session; Search next, Buy, Skip, Stop session | Trades listed; window follows; summary printed; no blocked action | `Shell.lua` session functions |
| C-83 | A Disenchant cart line from the app; buy 1 | Under "To disenchant"; not posted by Post next | `AHPanel.lua`, `Selling.lua` |
| C-72, C-73 | Change the flipping strategy in the app; wait 2 min; `/reload`. Compare a tooltip's median with Item intel | In-game lists follow; numbers equal | `companion/datafile.py` rebuild trigger; `companion/trustexport.py` |
| C-76 | Shopping List "Use what I hold" on | Held items at that house reduce Buy; an alt at another faction does not | `services/auctions.py` shopping list |
| T-07, T-08, T-06 | Route waypoint and your own pin; a day with sales but no chat message; Save now | Your pin stays; Sold badge counts mail; Session badge survives `/reload` | `RouteMap.lua`, `Shell.lua` badges |

### 2.5 Display and layout (no gold at stake)
| ID | Steps | Expected | If it fails: change |
|---|---|---|---|
| C-09, T-09 | UI scale 1 at 16:9 (1365 px) and 16:10 | Window docks beside the AH, never over it; sidebar labels fit; Background slider stops at 85% | `Shell.lua` docking and layout, `Windows.lua` |
| C-31 | A :30 time zone; after a DST change | Best hours show hh:30; match the dashboard | `market/hours.py`, `TabIntel.lua` |
| C-56..C-59 | Hover rows on every page; a suffix item; hold Shift on gear; a never-seen item after login | Game tooltip plus Gold Intel lines; suffix named; compare tooltips if `GameTooltip_ShowCompareItem` exists; loads within a second | `Tooltip.lua` `ns.itemTip` |
| C-62 | Hover a green item; a wand; after 20+ recorded disenchants of a band | One "DE:" line; none on a wand; "(your rates, N)" after import | `Tooltip.lua`, `disenchanting/rates.py` |
| C-66, C-68, C-75 | Unsaved changes; after a full scan; snipe page controls, `/gi item`, Scale slider | "Not saved yet: …"; "Next full scan in …" counts down; controls as listed | `Shell.lua`, `UI.lua`, `Sniper.lua` |
| C-94..C-99 | The restyled window at UI scales 0.65, 0.8, 1.0; narrow it; open a detail panel; tabs and tooltips | Readable; nothing overlaps; columns drop in the stated order | `Style.lua`, `Shell.lua`, `Tabs.lua` |
| C-100 | `/gi` open on Home for a minute at and away from the AH; a full scan with the window open | No frame hitching; scan as fast as before | `Shell.lua` refresh (`Sh.refreshSoon`), remove any per-frame work |

### 2.6 Live endpoints, platforms, hosting
| ID | Steps | Expected | If it fails: change |
|---|---|---|---|
| N3 | One read of auctionhouse.fyi for your market; read their terms | Parses; terms allow the polling the backfill does | Turn `GOLDINTEL_AHFYI_BACKFILL` off by default; RISKS R10 |
| N4 | One Everloot sync | Data imported; attribution stored and shown | `sources/everloot_sync.py`, `sources/community.py` |
| N5 | 10 questions to the advisor with a real model; and `python3 -m goldintel.advisor.eval --provider <p>` | Answers cite tool data; zero unverified amounts | `advisor/grounding.py`, `advisor/router.py`; record results in `docs/ADVISOR_EVAL.md` |
| C-89, C-90 | With `GOLDINTEL_RAW_RETENTION_DAYS=8` and a 9-day-old scan; leave the app idle 15 min | `<db>-archive/raw-YYYY-MM.csv.gz` exists (0600), restore is idempotent; `integrity.ok` true, WAL well under 64 MB | `db/archive.py`, `db/health.py`, `maintenance.upkeep` |
| R4 | On a Mac save an API key in Settings; `security find-generic-password -s GoldIntel -a <KEY> -w`; watch `ps` | Stored; never on a command line | `secrets_store.py` |
| R5 | Open the Mac app while the LaunchAgent restarts; a `file:` link with `target=_blank` | Waits for the new service; non-http link refused | `macos/GoldIntelApp.swift` |
| R1, R2, R3 | Certificate configured; `python tools/lock_build_deps.py`; actions pinned by SHA | One signed release; an installed copy updates to it; build uses `--require-hashes` | `docs/WINDOWS.md` Signing; `windows/requirements-build.txt`; workflow files |
| D1, D2, D3 | Deploy the image; redeploy; set `GOLDINTEL_SYNC_MINUTES` | Health open, API 401 without a token, database survives, `last_scheduled_sync` has no error | `Dockerfile`, `render.yaml`, `workers/sync.py` |
| USER ACTION | GI-007 signed Mac updates; GI-111 rotate the client id (optional); GI-114 licence and API terms | Decisions recorded | `docs/SECURITY.md`, a `LICENSE` file |

## 3. After every failed check

1. Write the observed client behaviour into the row's record (exact `/dump` output).
2. Reproduce it in `tools/addon_test/mock_wow.lua` behind a switch and add a failing test in the file named in the
   row (`QA_GAPS.md` Q-14); then fix.
3. If the failure changes a number the app shows (durations, deposit refund, buyout semantics, commodity order):
   list the before/after on one concrete item, update `docs/RISKS.md` and `docs/USER_GUIDE.md`, and re-run
   calibration (`market/calibration.py`) before trusting demand figures again.
4. Never encode a mechanic from one observation: durations and deposits need the sample counts the code already
   asks for (`market/durations.py` ignores a single "owned" reading that contradicts the label until a second agrees).

## 4. Post-release monitoring (first two weeks)

| What | Where to look | Healthy | Act when |
|---|---|---|---|
| Shared data freshness | `GET /api/hub` (Settings → Shared data repo); the data repo's `manifest.json` newest `last_modified`, `errors` | newest snapshot under 2 h old; no errors | older than 6 h (the workflow's own loop is 5.5 h): check the Actions tab (GitHub pauses schedules after 60 days of inactivity); `sources/own_sync.py` should have taken over for your houses |
| Addon import | `GET /api/status` → `last_addon_import` (report, warnings, `unchanged`) | an import after each save; no "bad values" | repeated warnings or no import for a play session: `companion/autowatch.py` status, Settings → retry |
| Price freshness per house | dashboard header age; in game the header's age colour | green under 6 h | amber or red for your main house during play |
| Worker health | `GET /api/status` workers (supervisor heartbeats, `supervisor.py`); `server.log` | every worker "ok" or "paused" | a worker restarting in a loop; an exception repeated in the log |
| Error rate | `server.log` (rotated 2 MB × 5), `/gi errors` in game | no tracebacks; empty list | any new traceback: file it with the masked log line |
| Slow requests and plans | `GET /api/perf`, `GET /api/db/health` (`plans.findings`, slow-query counts, `wal_mb`, `integrity`) | no page over a few seconds warm; findings empty; WAL under 64 MB | a page repeatedly slow (see `PERFORMANCE_FINDINGS.md`); any plan finding |
| Database growth | `GET /api/db/health`, Settings → Database | size levels off after the retention window (10 days raw) | steady growth past two weeks: check `maintenance.prune` last run |
| Advisor grounding | `GET /api/advisor/metrics` (`advisor/metrics.py`); 10 real questions a week | zero `[unverified]` amounts in sampled answers | any ungrounded figure: keep the transcript, add a scenario to `advisor/eval/scenarios.py` |
| Prediction quality | Flips → Scorecard, the track record (`services/track_record.py`) | predicted vs realised within the stated ranges | a strategy losing on realised trades: lower its rank or demote it (`flipping/scorecard.py`) |
| Backups | Settings → Backups; `<db>-backups/status.json` | one a day, newest under 24 h | "low_disk" or no recent backup |
| Windows and Mac updates | `GET /api/app-update` | the installed version equals the released one | a failed install: `update/progress.py` status, roll back |

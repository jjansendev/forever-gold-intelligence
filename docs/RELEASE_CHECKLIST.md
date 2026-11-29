# Release checklist

**Verdict: beta for personal use; a broader release still needs the open checks below** (and the audit's release gates:
`AUDIT_MASTER_REPORT.md` §8). The version being released is the addon TOC's (`python3 tools/check_version.py`).

## Automated (every push: `.github/workflows/ci.yml`; counts as of 2026-11-28)
| # | Check | Result |
|---|---|---|
| T1 | `python3 -m pytest -q core/tests` (about 780 tests: prices, fees, deposits, demand, crafting, farming, flips, ledger, imports and migrations, workers, API routes, advisor, security, privacy, logging, version, docs) and `python3 tools/luarun.py` (about 180 addon tests in Lua 5.4 with a WoW API mock) | run in CI; a red run blocks the Windows build |
| T1b | `ruff check .` (rule set F) clean; `tools/mypy_ratchet.py` no new type errors; `tools/check_version.py`; `tools/gen_api_docs.py --check` | run in CI |
| T2 | End to end: addon SavedVariables → companion → DB → engines → API (`test_e2e_perf.py`) | ✅ pass |
| T3 | Dashboard: all 32 views load with no console errors (`tools/ui_smoke.js`, sample DB; manual, needs Playwright) | run before a release |
| T4 | Calculations checked against hand-worked examples (smelt profit/ROI/break-even, multi-output break-even, flip 20@15c → 80c, allocation caps, leveling expected cost) | ✅ pass |
| T5 | Performance: 70,000-auction house (6.8 MB) imports in ~0.9 s (budget 10 s); 1,500-item daily rollup ~1 s; overview 0.05 s on the sample DB | ✅ pass |
| T6 | Security: hostile SavedVariables rejected (code, deep nesting, bad escapes, 3,000-case fuzz); path traversal blocked; token auth with constant-time compare; refuses a public bind without a token; secrets kept out of URLs and logs | ✅ pass |
| T7 | Lua structural lint of the addon (`tools/lua_lint.py`, self-tested against 7 broken samples) | ✅ pass |
| T8 | Production screens contain no fabricated data. Sample data only through `make_sample_db.py`, which sets `sample_data` and shows a banner | ✅ by design + test |

## Open — requires the game client (do these first)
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
| C-12 | Bag 5 is the reagent bag (NUM_TOTAL_EQUIPPED_BAG_SLOTS); the bank count updates after a deposit with the bank open | Inventory |
| C-21 | Send crafting materials: press 1 attaches (split stacks show in the slots), press 2 sends; credited counts match the mail | Crafting plan |
| C-16 | Settings shows "Saved data: about N MB"; compare with the SavedVariables file size | SV bounds |
| C-22 | How many realms share a region and ruleset on Forever, and whether each realm has its own auction houses. If they do, turn on per-realm markets (`POST /api/settings {"markets.per_realm": true}`; off by default): the addon's scans, deposits, own auctions, mail and home markets are then filed under `forever.<region>.<ruleset>.r-<realm>.<house>` and the in-game file carries the current realm's houses | Markets |
| C-14 | Whether a random-suffix item's suffix is item-string field 7 or a bonus id (variant keys) | Variants |
| C-01 | Post with duration code 2 and read the AH's own time left (and codes 1 and 3): 2/8/24 h or 12/24/48 h. Until then the share-of-sales calibration dates posts against both tables (GB-061), and one owned-auction reading that contradicts the post frame's label is ignored until a second sample agrees (GB-034, app side) | Calibration, expiry and deposit models |
| C-23 | A sale mail's money is gross − cut + the deposit (the deposit is refunded on a sale on Forever). The app counts a refunded deposit as neither cost nor income, and only the expected unrefunded deposit (deposit × P(expire)) in the posting cost floor (decision 6; GB-029, GB-057) | Realised income, cost floor |
| C-24 | Cost floor in game equals the app's preview for an item with a fractional cost basis (`cb` now carries decimals, e.g. `1000.4,2.5,c`: GB-058); Selling.lua holds only below ceil(cost/(1−cut) + expected deposit loss) | Posting |
| C-25 | Intel tab "Best hours" in a :30 zone (e.g. India) shows hh:30 times; after a DST change the in-game best hour matches the dashboard's (GB-100, GB-198) | Hour of day |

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
| R4 | macOS: Keychain save through `security -i` confirmed on a Mac (Settings → API keys: save a key, then `security find-generic-password -s GoldIntel -a <KEY> -w` shows it; `ps` never shows it) |

## Open — hosted deployment
| # | Check |
|---|---|
| D1 | Docker image builds on the host (not buildable here: no Docker engine). The container layout and env were simulated locally: health check open, API 401 without token, dashboard sign-in works |
| D2 | Volume mounted at `/data`; the database survives a redeploy |
| D3 | Scheduled sync (`GOLDINTEL_SYNC_MINUTES`) runs and `last_scheduled_sync` shows no error |

## Known limitations (documented, not bugs)
- Demand is an upper-bound estimate (cancellations look like sales).
- The skill-up model is the classic community formula and is unverified for Forever. Recipes need user-entered thresholds.
- Farming rankings use only your own sessions. Theoretical GPH (Farming Routes) requires your own speed and time per kill/gather; realised GPH counts coin plus AH sales matched to the looted items.
- Realized sales aren't yet matched to farming sessions ("Realized: not matched yet").
- Item icons aren't shown (quality-coloured names instead).
- The dashboard is plain JS and the API is stdlib, chosen deliberately for zero dependencies (see ARCHITECTURE §3).
- The remote (LAN) view is plain HTTP (no TLS): trusted home networks only.

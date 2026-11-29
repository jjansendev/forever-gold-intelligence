
## 5. KNOWN-IN-FLIGHT items and their status on main now

Main checked at `1ee9d57` (`git log f739b56..HEAD`: `b5c2345` "Own auctions: right unit price for commodities end to end; one row per auction in game", merged in `829c007` "Merge branch 'fix/ownedunit'"; `865b9c7` "In-game UI: readable tables, resizable and scalable windows", merged in `1ee9d57`; `d543389` mypy baseline). Verified by reading the diff and the resulting code. **No test was run on main** (read-only); the commits add `core/tests/test_owned_unit.py`, `tools/addon_test/test_owned_merge.lua` and `tools/addon_test/test_uiresize.lua`, which this audit did not execute.

| KNOWN-IN-FLIGHT item (RULES.md) | Reported in | Status on main | Evidence in the main code |
|---|---|---|---|
| My auctions doubled rows (live/app merge fails) | 02a, 02b (root-cause note), 04 (INT-008), 03 I-5 | **FIXED SINCE SNAPSHOT (b5c2345)** | `TabAuctions.lua`: `TA.isMine(r)` compares the GUID (`r.g`, new row field from `ingame/auctions.py` `_mine_row`) or the bare name (`bareName` strips a realm or a second name part); `matchLive` matches by auction id regardless of the house it was filed under, then item+qty+unit (±1c) for id-less rows. |
| App owned-auction unit price divided by quantity twice | 02a, 02b, 03, 04, 05 | **FIXED SINCE SNAPSHOT (b5c2345)** | New `core/goldintel/market/owned.py` (`commodity_status`, `resolve`); `services.my_auctions` uses `resolve(...)` for `unit`/`total` and `net = total*(1-cut)`; `calibration.track_owned` stores the whole-auction buyout. Addon `ns.ownedAuctionPrice` also asks the client item cache for the stack size; `AHButton.lua` writes copper with `%.0f`. |
| Tabs.lua `place()` column overlap and clipping | 02b, 01 | **FIXED SINCE SNAPSHOT (865b9c7)** | `Tabs.lua` rewritten (+365 lines): one geometry for header labels and cells (`placeCell`), columns drop by priority (`prio`/`min`), no word wrap, cut values in the row tooltip, `T.moneyShort`. Column specs in TabAuctions/TabCraft/TabDeals/TabIntel carry `prio`/`min`/`short`. Not verified in the client. |
| Resizable / scalable windows | 02b, 01 | **FIXED SINCE SNAPSHOT (865b9c7)** | New `addon/GoldIntel/Windows.lua` (resize grip, per-window scale, saved in `settings.windows`), `Bounds.lua` `ns.keepOnScreen`; every `ui.window` registers with it. Not verified in the client. |

Related prior issue: **GI-031** (own-auction price semantics; AHButton line with unknown commodity status) — the app side now reads unit-less lines with its own item data (b5c2345); treat as FIXED on main for the app read path.

**Important for the user:** these fixes are on main only. The installed addon (0.12.0, `evidence/inst.sha`) predates even the snapshot for Data.lua/Shell.lua/Tabs.lua, so the doubled rows and 1c prices in `evidence/screenshot-myauctions.png` remain until the addon and app are updated from main.

## 6. Snapshot findings already fixed (or partly fixed) on main

Only rows verified in the main code are listed. Everything else in §2 is **still present on main**. Method: `git diff --stat f739b56 HEAD` lists 36 changed files; findings located in unchanged files are open by construction. For findings in the changed files the cited code was re-read on main and is unchanged in substance — explicitly checked: ADD-501 (`refresh()` indexes `BY[cur]`), ADD-502, ADD-503 (`SetRows` resets `offset`), ADD-504, ADD-505 (`Sh.loginMoney` on every PLAYER_LOGIN), ADD-507 (`SetItemByID` + card, raw `e.sig`), ADD-509 (`ns.nextAction` by `A.currentTab()`), ADD-510, ADD-511 (`A.target.want = d.want` after any search), ADD-512 (`ns.ah.search(d.id, d.b)` without want), ADD-513 (`NAV_W = 122`, LEFT-only label), ADD-515, ADD-516 (`st.next = i + 1`), ADD-517 (`ui.menu` not clamped), ADD-520, ADD-521, ADD-525, ADD-001 (Bounds `ackTime` unchanged; only `keepOnScreen` appended), ADD-010 (Extras.lua:202 handler still before the local), ADD-012, ADD-017, ENG-006 (`DURATIONS_S` unchanged), INT-020 (prompt text unchanged).

| GB | ID | Status | What changed / what remains |
|---|---|---|---|
| see §2 | ADD-522 | FIXED SINCE SNAPSHOT (865b9c7) | `oneAction = true` on the My auctions table: Cancel only on the row Cancel next would cancel, Check on the others. |
| see §2 | ADD-514 | PARTLY FIXED (865b9c7) | Summary is `T.fitLine`: drops whole " · " parts that don't fit and shows the full line on hover. The live-counts part can still be the one dropped. |
| see §2 | ADD-518 | PARTLY FIXED (865b9c7) | `ns.resetUI` calls `ns.windows.resetAll()` → `Wn.reset` → the main window's `onReset` → `layout()`/`redock()`. `Sh.autoCompact`/`Sh.dockScale` not reset; Settings row refresh not checked. |
| see §2 | ADD-524 | PARTLY FIXED (865b9c7) | `Style.lua` `C.bg` alpha 0.97 → 1 (opaque by default). The Background slider still allows 50% and a saved `u.alpha` still applies. |
| see §2 | INT-008 | PARTLY FIXED (b5c2345) | My auctions merge by GUID / bare name. Still open: `TabCraft.lua:37-41` `myIndex` compares `c.n == UnitName("player")`; `Extras.lua` mail plan compares `it.to ~= me` and types `prep.to` ("Name Surname") into the recipient box; `importer.py:511-513` still stores "Name Surname". |
| see §2 | ENG-016 | OPEN | b5c2345 fixed the unit, but `cheapest = a.current_min` still includes your own auctions. |

## 7. Prior-audit (GI) items re-verified still open on the snapshot

Each was verified on the snapshot by the reporting agent; none of them is touched by the post-snapshot commits.

| GI | State | Canonical finding(s) | Reporter |
|---|---|---|---|
| GI-039 | REGRESSION / STILL-OPEN (items, npcLevels trimming dead; deposits part fixed) | ADD-001 (= INT-009) | 02a, 04 |
| GI-009 | STILL-OPEN residual (k per pass); bucket-drift part KNOWN/UNVERIFIED | ADD-002 (= INT-004); INT-005 | 02a, 04 |
| GI-069 | STILL-OPEN residual (streak boundary) | INT-006 (= ADD-011) | 04, 02a |
| GI-032 | STILL-OPEN residual (older save overwrites character facts) | INT-010 | 04 |
| GI-064 | STILL-OPEN part (child build outside the lock) | INT-016 | 04 |
| GI-070 | STILL-OPEN (bank bag index part) | ADD-021 | 02a |
| GI-087 | STILL-OPEN (parser and writer edges) | EDGE-004 (= SEC-003), INT-014 (= SEC-011) | 07, 09, 04 |
| GI-040 (audit2 ENG-016) | STILL-OPEN | ENG-017 | 05 |
| GI-108 (audit2 ENG-024) | STILL-OPEN | ENG-018 | 05 |
| GI-084 | fix bypassed (percent-encoded path) | SEC-001 | 07 |
| GI-086 | PARTIAL (backups not 0600) | SEC-005 | 07 |
| GI-026 | STILL-OPEN (Windows updates checksum-only without a signer thumbprint) | — (07 known list) | 07 |
| GI-101 | STILL-OPEN (unpinned build deps, actions by tag) | — (07 known list) | 07, 01 |
| GI-110 | STILL-OPEN (container runs as root) | — (07 known list) | 07 |
| GI-027 | PARTIAL by design (plain HTTP remote view) | — | 07 |
| GI-007 | residual (signed git updates opt-in) | — | 07 |
| GI-067 | residual: legacy `cli watch` path watches only the newest account; existing `-0` keys remain | EDGE-007, INT-018 | 09, 02a |
| GI-017 | residual (writer queue gaps) | DB-004, DB-005, DB-006 | 06 |
| GI-052 | residual cost (warm process) | PERF-004 | 08, 03 |
| GI-002 | rule broken on one page | ENG-005 | 05 |
| GI-015 | duration table not used by calibration | ENG-006 (= INT-012) | 05, 04 |
| GI-077 | residual (input validation 500s; capital/reserve accepted but unread) | APP-009, APP-905 | 03, 01 |
| GI-008 | family (unsaved searches) | ADD-006 | 02a |
| GI-102, GI-103, GI-065 | KNOWN (not re-reported) | — | 02a, 04 |

Reported fixed on the snapshot by the agents (not open): GI-001, GI-016, GI-019, GI-021, GI-034, GI-035, GI-036, GI-062, GI-072, GI-074, GI-075, GI-076, GI-089, GI-104 (02a, 06); GI-085 effectively fixed in code although ISSUE_STATUS says OPEN (07).

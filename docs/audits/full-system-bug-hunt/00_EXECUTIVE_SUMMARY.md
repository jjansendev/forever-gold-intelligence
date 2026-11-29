# 00 — Executive summary: full-system bug hunt of Gold Intel

**Scope:** the WoW: Forever addon (Interface 16001) and the companion app (Python service, dashboard, Mac/Windows packaging, data-repo pipeline).
**Snapshot audited:** `main @ f739b56`, frozen in `/home/claude/bughunt/src`. The audit was read-only and nothing in it was changed.
**Status on main:** checked afterwards against `/home/claude/forever-gold-intelligence` @ `1ee9d57` by reading the code only. No tests were run on main locally; the real GitHub Actions logs of main were read (15 §2).
**Verification:** updated by the independent **verify** agent after the gap reports 13 and 14 (15_COMPLETENESS_VERIFICATION.md): totals, Critical/High, top 20 and gaps below reflect the 191-defect register. **Updated again by the gaplast agent after 16_GAP_LAST** (the last 8 partly-read / executed-only files read in full): totals now reflect the **200-defect** register; top 20 re-evaluated, unchanged.

**Reports:**

| Report | Covers |
|---|---|
| 01 | Inventory |
| 02 | Addon (merged from 02a and 02b) |
| 03 | Companion app |
| 04 | Integration |
| 05 | Gold engine |
| 06 | Database |
| 07 | Security |
| 08 | Performance |
| 09 | Edge cases |
| 10 | Master register (GB-ids) |
| 11 | Test coverage |
| 12 | Remediation roadmap |
| 13 | Gap: services.py end to end |
| 14 | Gap files and test-suite quality |
| 15 | Completeness verification (independent re-run of reproductions, verdict) |
| 16 | Last gap: hours, shrinkage, watch, recipes.py and 4 test helpers read in full (GB-193 … GB-201) |
| 17 | Remediation verification (independent final verifier, main 5d24ff8): status, commit, test and reproduction result per GB |
| AUDIT_PROGRESS | Per-file register |

> **Update 2026-11-29 (remediation):** the user approved all fixes and recommendations (decisions in `REMEDIATION_DECISIONS.md`). They are merged to main and verified independently in **17_REMEDIATION_VERIFICATION.md**; see §11 below. The rest of this summary is the audit as written, kept as history.

> **Not fixed — awaiting approval** (historical: the audit's own notice, before the remediation). This audit found and documented defects. It did not change any source, config, schema, dependency or test. Nothing in 12_REMEDIATION_ROADMAP.md will be done until you explicitly approve it. The only exception is the work already merged to main by the in-flight branches (see "Already fixed on main").

---

## 1. Totals

### Files (AUDIT_PROGRESS.md, 343 rows = every file in the snapshot; after 13, 14, verification and 16)

| State | Files | Notes |
|---|---|---|
| Inspected in full by at least one agent | **226** (218 before 16) | Includes `services.py` (read end to end by 13) and the 34 former gap files plus the 3 former exclusions (14). |
| Test files run, assertions scanned and read where relevant | 117 | 14's scan of 823 Python test functions and 38 Lua files; suites run by 11 and by verify. |
| Partially read | **0** (4 before 16) | `market/hours.py`, `market/shrinkage.py`, `market/watch.py`, `data-repo/recipes.py` were read in full by 16. |
| Executed only, never read as code | **0** (4 before 16) | `core/tests/conftest.py`, `farming_fixture.py`, `ingame_harness.py`, `tools/make_perf_db.py` were read as code by 16. |
| Excluded | 0 | The earlier exclusions (`crafting/budget.py`, `sources/blizzard.py`, `web/app.css`) were inspected by 14; the first two did not hold. |
| **Not inspected by anyone (gap)** | **0** | (34 before 13/14.) |

Before 13/14 the register had 160 inspected, 25 partial, 121 run-only tests, 3 excluded and 34 never inspected.

### Suites and checks run on the snapshot (01, 11, plus per-agent runs)

| Check | Result |
|---|---|
| pytest (full suite) | 1063 passed, 1 failed (the flaky test APP-908 / GB-052), 2 skipped. A rerun under coverage: 1064 passed. Verify's rerun: 1064 passed, 2 skipped. |
| **Real CI (GitHub Actions, read with `gh`)** | **Every recent 'Tests' run on main failed**, including the run at f739b56: 12 failures per Python version = GB-172 (shallow clone) + 11 × GB-173 (tab harness on real Lua 5.1). The Windows nightly build is skipped since the gate was added. The addon suite itself passed on real Lua 5.1.5 inside CI. |
| Python line coverage | 90.0% |
| `tools/luarun.py` (Lua 5.4 with the 5.1 emulation layer) | 232/232 addon tests passed |
| Lua line coverage | ≈92.6% |
| Linters | ruff clean; mypy ratchet 358 = baseline; `lua_lint` 0 problems |
| Dashboard (Playwright smoke, run by companion on a DB copy) | 32/32 routes rendered, 0 console errors |
| Reproductions | Every CONFIRMED-by-repro finding has its script and output under `work/<agent>/`. **Verify re-ran 52: 50 reproduced, 2 not completed (harness limits), 0 contradicted** (15 §2). |

### Findings

- **230 raw findings → 200 canonical defects (GB-001 … GB-201; GB-130 retired into GB-045).**
  - 01–11: 186 raw → 166 (14 aliases, 6 observations; 10 §1.1).
  - 13 + 14: 34 raw, plus 1 found by verify (GB-173) → 26 new rows GB-167 … GB-192 (8 merged, 1 observation; 10 §1.3).
  - 16 (gaplast): 9 raw (LAST-001 … LAST-009) → 9 new rows GB-193 … GB-201, none merged (10 §1.4).
  - Verification changed 3 rows: GB-172 raised to CONFIRMED (real CI logs), GB-055 lowered to HIGH CONFIDENCE (unproven Forever payload), and GB-016's count corrected to 26/73. It also merged GB-130 into GB-045.

| Severity | Count |
|---|---|
| Critical | 1 |
| High | 8 |
| Medium | 53 |
| Low | 102 |
| Info | 36 |

| Classification | Count |
|---|---|
| CONFIRMED | 160 |
| HIGH CONFIDENCE | 13 |
| POTENTIAL | 23 |
| UNVERIFIED | 4 |

CONFIRMED means a reproduction was run, or conclusive code, log, screenshot or CI-log analysis exists. Each row of 10 says which.

| By area (first listed) | ADD | APP | INT | ENG | DB | SEC | PERF | EDGE | TEST |
|---|---|---|---|---|---|---|---|---|---|
| Canonical defects | 47 | 34 | 20 | 31 | 15 | 12 | 15 | 18 | 8 |

## 2. Already fixed on main since the snapshot (verified by reading the code)

| Item | Commit | State on main |
|---|---|---|
| KNOWN-IN-FLIGHT: My auctions doubled rows | b5c2345 | **FIXED.** Rows are matched by GUID or bare name, then by auction id. |
| KNOWN-IN-FLIGHT: app owned-auction unit price divided by quantity twice | b5c2345 | **FIXED.** New `market/owned.py`. |
| KNOWN-IN-FLIGHT: Tabs.lua column overlap and clipping | 865b9c7 | **FIXED.** |
| KNOWN-IN-FLIGHT: resizable and scalable windows | 865b9c7 | **FIXED.** New `Windows.lua`. |
| ADD-522 (GB-157): dim Cancel button on every row | 865b9c7 | **FIXED.** |
| ADD-514 (GB-133): summary line cut off | 865b9c7 | Partly fixed |
| ADD-518 (GB-136): `/gi reset` | 865b9c7 | Partly fixed |
| ADD-524 (GB-159): translucent background | 865b9c7 | Partly fixed. The default is opaque, but the slider still goes down to 50%. |
| INT-008 (GB-031): name mismatch | b5c2345 | Partly fixed. The My auctions part is fixed; the Crafting "my recipes" and mail-plan recipient parts are not. |

**Your installed addon (0.12.0) has none of these fixes.** Its Data.lua, Shell.lua and Tabs.lua predate even the snapshot (`evidence/inst.sha`). The doubled rows and 1c prices in your screenshot stay until you update the addon from main. Every other defect below is **still present on main**.

## 3. Critical and High

| GB | ID | Sev | Defect | Evidence |
|---|---|---|---|---|
| GB-001 | ENG-001 | **Critical** | The flip engine checks "N days of history" on a 60-day count but takes its resale price from the 30-day median, so a single day can become the anchor. Missing volatility also passes every strategy gate. In the reproduction, one 900c print over 100c history makes "rare" recommend buying 200 units at up to 570c (shown as 635% ROI). | Reproduced: `work/engine/t02`, `t03` |
| GB-002 | ADD-509 | High | The bound **"Next action" key** runs the action of the last AH page you used (post / cancel / buy / snipe), not the button on screen. On My auctions it posted from the Sell rules. | Reproduced: `work/addonui/r09` |
| GB-003 | ADD-511 | High | A row click whose search the AH refuses (busy, one request per press) **overwrites the previous target's buy quantity**. Rows with no quantity set it to "everything under the max", and the "AH busy" message is wiped. | Reproduced: `r11` |
| GB-004 | APP-003 + INT-001 | High | The dashboard cart saves its whole list and tombstones every line it doesn't hold. A cart that failed to load at page start is **wiped by the next "+ Cart"**. Lines added in game after the page loaded are **deleted on both sides**. | Reproduced: `app003_cart_wipe.js`, `cart_race.py` |
| GB-007 | DB-001 (+APP-002) | High | The pre-migration backup's "unchanged" fingerprint hashes function addresses, so **every migrate() in a new process writes a full 4.5 GB copy** (30–70 s). This pushes good restore points out of the rotation. | Reproduced; your log at 16:28 |
| GB-011 | EDGE-001 | High | A computer clock that runs ahead deletes every raw listing in one run. After the clock is corrected, maintenance, daily backups and rotation stall until real time catches up. Migration then reports a stale future-dated backup as "ok (reused)". | Reproduced: `work/edge/e05` |
| GB-019 | PERF-001 | High | Inventory snapshots are never pruned. The "latest holdings" query is quadratic in them and runs on every in-game data-file build: over 10 s after about 30 logins, reloads or bank visits per character, growing forever. | Measured: `bench_inventory.py` |
| GB-172 | TEST-Q-001 | High | CI checks out shallow, so `test_every_historical_schema_migrates_to_the_current_shape` fails (`assert 1 >= 30`) on every run. The Tests workflow is always red, and the Windows release gate (`needs: tests`) blocks every build. | Real GitHub Actions logs (15 §2.1 #52) |
| GB-173 | VER-001 (new, verify) | High | `tools/addon_test/tabharness.lua:41` calls `load(string)`, which real Lua 5.1 rejects. 11 tab tests fail in every CI run. This is a second, independent CI blocker: fixing GB-172 alone leaves CI red. | Real GitHub Actions logs (15 §2.4) |

All 9 were re-run or re-confirmed by the verify agent.

## 4. Major functional failures (a feature that doesn't do what it says)

| GB | ID | Failure |
|---|---|---|
| GB-002 | ADD-509 | Key binding acts on a hidden page. |
| GB-004 | APP-003 + INT-001 | Cart lines lost. |
| GB-018 | APP-006 | Opening the Shopping List page replaces the in-game shopping list with this browser's copy, often an empty one. |
| GB-016 | EDGE-004 + SEC-003 | One malformed field stops **all** addon → app sync, every cycle; 26 of 73 fuzzed shapes did this (verify re-run; 09 had written 30). |
| GB-040 | EDGE-007 | The "run without installing" path (`start-mac.command`) stops importing at the first half-written save. |
| GB-032 | ADD-001 + INT-009 | Bounds trimming of the item catalogue and mob levels is dead, a GI-039 regression, so SavedVariables grow without limit. |
| GB-031 | INT-008, partly fixed on main | Crafting "my recipes" is never selected. The materials mail plan puts "Name Surname" in the recipient box, so the mail is refused. |
| GB-036 | APP-001 | "+ Cart" on variant gear says "Added" but saves nothing. |
| GB-037 | APP-010 | Settings toggles (privacy, alerts, addon-facing) fail silently and stay ticked. |
| GB-118 | APP-018 | A Restore started from the `python -m goldintel.api.server` entry point is never applied. |
| GB-122 | APP-902 | The flip strategy you choose is never used by alerts or the briefing. |
| GB-123 | APP-903 | "My acquisition costs" has no input. |
| GB-053 | APP-901 + SEC-015 | The hosted Docker image can't build. |
| GB-052 | APP-908 | A flaky test fails CI and the Windows release gate at random. |
| GB-172 + GB-173 | TEST-Q-001, VER-001 | CI can't pass at all, and no Windows build has run since the gate (real CI history). |
| GB-171 | SVC-001 | The Scorecard page crashes (500) for every signal when one BUY signal's item has no price in its horizon. |
| GB-170 | SVC-002 (+SVC-011) | My auctions shows ended auctions as active and undercut (dashboard and in game). "Time left" is the value at the last save. |
| GB-168 | GAP-003 | The advisor's "[unverified]" safeguard lets invented round gold and silver amounts through. |
| GB-180 | SVC-005 | "Add guide link" says it was saved but drops the link (id collision). |
| GB-169 | GAP-002 (POTENTIAL) | Gear upgrades ignore hit, crit and defense when the stats come from the game. |

## 5. Data-integrity issues

| Kind | GB | ID | What happens |
|---|---|---|---|
| Lost or duplicated records | GB-013 | ADD-002 + INT-004 | Identical sales collected one after another are never recorded. |
| | GB-021 | INT-005 | A sale can be double-counted (POTENTIAL). |
| | GB-082 | ADD-015 | Sales are saved without an item id. |
| | GB-029 | ENG-003 | Realised farming income counts refunded deposits. |
| Cart and requests | GB-004 | APP-003 + INT-001 | Cart lines deleted (see §3). |
| | GB-006 | INT-003 | "Bought" counters are wiped when the data file is unusable, so the game asks you to buy again. |
| | GB-025 | INT-002 | Quantity edits made in game are ignored. |
| | GB-026 | EDGE-009 | A line refused because the cart is full shows as "Added" in game. |
| | GB-070 | APP-014 | Re-check discards unsaved edits. |
| | GB-075 | EDGE-010 | Requests from a second WoW account stay queued and replay later. |
| History and DB | GB-012 | DB-003 | An interrupted re-key loses the daily prices of variant items. |
| | GB-011 | EDGE-001 | Clock jump (see §3). |
| | GB-024 | DB-007 | One orphan row makes a migration fail on every start: a total outage. |
| | GB-020 | EDGE-005 | A second `serve` swaps the DB under a running server. |
| | GB-022 | EDGE-006 | Pidfile race. |
| | GB-074 | EDGE-008 | One future-dated record freezes that state for good. |
| | GB-076 | INT-010 | An older save overwrites newer character facts. |
| | GB-079 | INT-016 | A quick write can restore old prices. |
| | GB-080 | INT-014 + SEC-011 | One non-finite value or bool key empties the in-game data. |
| Backups (safety net) | GB-007 | DB-001 | Unplanned full copies (see §3). |
| | GB-010 | DB-002 + APP-007 | Repeated re-key backups: 3 full copies in 3 minutes in your log. |
| | GB-008 | EDGE-003 | Rotation deletes before the new copy exists, so a failed copy leaves fewer backups. |
| | GB-009 | EDGE-002 | An interrupted backup leaves a 4.5 GB `.partial` that nothing removes. |
| | GB-093 | DB-010 | A backup skipped for low disk is nearly invisible. |
| | GB-023 | DB-004 | Your log shows Compact ran without its pre-compact backup, and syncs failed during VACUUM. |
| Added by 13/14 | GB-167 | GAP-001 | Cart re-check reports a price drop that didn't happen, and an inflated profit. |
| | GB-179 | GAP-008 | Own-house sync files EU house data under a new US provisional market (POTENTIAL). |
| | GB-177 | GAP-005 | Craft Tracker drops crafted stock when no holding snapshot is newer than the craft. |
| | GB-180, GB-190 | SVC-005, GAP-014 | User guide links lost; curated guide corrections never applied. |

## 6. Security issues (practical, local-first app)

| GB | ID | Sev | Issue |
|---|---|---|---|
| GB-041 | SEC-001 | Medium | Encoding one letter of an `/api/` path (`%70rofile`, `%62riefing?ai=1`, `%73ecrets` on the remote view) bypasses the GI-084 token rule and the remote-view blocklist. This allows paid LLM calls, a profiler DoS and reading secrets status. |
| GB-042 | SEC-002 | Medium | No authentication for other local users or processes. Any of them can fetch the write token, switch the data repo (fake prices) or set their own webhook. |
| GB-103 – GB-109 | SEC-004 to SEC-010 | Low | Unredacted tracebacks and old log content; backups 0644; remote-view fd leak; pairing lockout; mac notification "sent" when it failed; `watch --remote` token sent to look-alike hosts; reversible "forget names". |
| GB-151 – GB-153 | SEC-012 to SEC-014 | Info | |

Still open from the prior audit: GI-026, GI-101, GI-110, GI-027 (by design) and the GI-007 residual (10 §7).

## 7. Performance issues (measured)

| GB | ID | Issue |
|---|---|---|
| GB-019 | PERF-001 | Quadratic inventory query (see §3). |
| GB-043 | DB-006 + PERF-007 | One rollup holds the writer for up to 145 s. Blizzard snapshots and the re-key waited up to 157 s; 42 waits totalled 1,499 s in 21 minutes of your log. |
| GB-047 | PERF-002 | The crafting result (19.4 MB) is never memoised. |
| GB-048 | PERF-003 | The data-file build runs about 99k queries and can repeat every 5 minutes. |
| GB-049 | PERF-004 | The warm process uses about 52% of a core; one Overview pre-build took 237 s. |
| GB-050 | PERF-005 | N+1 queries: Overview runs 5,125 statements cold. |
| GB-051 | PERF-006 | One prune chunk deleted 4.4 M rows in a single 16 s write. |
| GB-110 | PERF-008 | Cache race: "OrderedDict mutated" produces a 500. |
| GB-111 – GB-113 | PERF-009 to PERF-011 | Memo churn during backfill; 5 × 4.5 GB backups (about 23 GB); a DB opened every 3 s. |
| GB-184 | SVC-003 + SVC-004 | The Crafting page's call is never memoised (unhashable kwargs); one flips result is stored 3 times. |
| GB-183 | GAP-004 | The in-game crafting section rebuilds the 19 MB crafting result up to 3× per house. |
| GB-188, GB-189, GB-192 | GAP-012, GAP-013, SVC-012 | The budget plan caps silently at 20,000 crafts; memo size estimates can be far off; the cross-AH memo ignores the settings epoch. |

## 8. Top 20 defects to address (re-evaluated by verify with 13/14; money-losing actions and data loss first)

| # | GB | ID(s) | Sev | Why it is here |
|---|---|---|---|---|
| 1 | GB-001 | ENG-001 | Critical | Recommends buying at up to 5.7× the real price on thin history. |
| 2 | GB-002 | ADD-509 | High | One key press can post, cancel or buy something you didn't see. |
| 3 | GB-003 | ADD-511 | High | Buy can take the wrong quantity, up to every unit under the max. |
| 4 | GB-005 | ADD-512 | Medium | A Home deal click buys every listing under the price. |
| 5 | GB-004 | APP-003 / INT-001 | High | Whole-cart loss and silent loss of in-game cart lines. |
| 6 | GB-006 | INT-003 | Medium | Bought counters wiped, so you buy the same line twice. |
| 7 | GB-167 | GAP-001 | Medium | **New.** Re-check shows a false price drop and an inflated profit on cart lines, which invites a buy. |
| 8 | GB-014 | INT-006 / ADD-011 | Medium | The expiry stop rule misses expiries, so another deposit is lost. |
| 9 | GB-017 | ENG-002 | Medium | Low-confidence flips are shown as passing the strategy's own threshold. |
| 10 | GB-007 | DB-001 / APP-002 | High | Unplanned 4.5 GB backups push out good restore points. |
| 11 | GB-011 | EDGE-001 | High | A clock jump deletes all raw listings and silently stops backups. |
| 12 | GB-008 | EDGE-003 | Medium | A failed backup deletes a good one. |
| 13 | GB-012 | DB-003 | Medium | An interrupted re-key loses variant price history. |
| 14 | GB-013 | ADD-002 / INT-004 | Medium | Sales never recorded, so profit and calibration are undercounted. |
| 15 | GB-016 | EDGE-004 / SEC-003 | Medium | One bad record stops all sync. |
| 16 | GB-018 | APP-006 | Medium | Opening Shopping List wipes the in-game list. |
| 17 | GB-170 | SVC-002 (+SVC-011) | Medium | **New.** Ended auctions are shown as active and undercut, which invites needless cancel and repost (deposits), and the listed value is inflated. |
| 18 | GB-019 | PERF-001 | High | Data-file builds get slower with every login, forever. |
| 19 | GB-172 | TEST-Q-001 | High | **New.** CI can never pass and the Windows release gate is blocked, so there is no safety net for any fix above. |
| 20 | GB-173 | VER-001 | High | **New.** The second, independent CI blocker; fix it together with GB-172. |

Moved out of the top 20 (now 21–25): GB-009 (EDGE-002), GB-010 (DB-002), GB-015 (ADD-003, POTENTIAL until C-24), GB-020 (EDGE-005), then GB-168 (advisor grounding) and GB-171 (Scorecard crash). **Re-evaluated after 16: unchanged.** The new GB-193 (LAST-002, dips on 5–6 days of history shown as buying chances) is money-misleading but a signal page with no buy action, limited to a house's 5th–6th day of history. It ranks right after GB-020, before GB-168. GB-194 (shortage watch scope mixing) follows it. The full order is in 10_MASTER_BUG_REGISTER.md; GB-167 … GB-192 are appended after GB-166, and their place relative to the older rows is given by this list.

## 9. Safety advisories until fixes land

1. **Don't use the bound "Next action" key** (GB-002). Press the gold button on the window's action bar instead; it does what it says.
2. **Before every Buy or Confirm, check the quantity on the bar** (GB-003, GB-005):
   - Don't click rows quickly in a row: a refused search silently changes the quantity.
   - Don't start purchases from Home's "Best deals" list. Use the Buy page or the Deals & flips tab, which carry the app's quantity.
3. **Be wary of flips with thin history** (GB-001, GB-017):
   - Treat any flip with ROI above about 300%, or a "provisional" or short-history badge, as unverified.
   - Check the item's chart for one lone high day before buying.
   - The cross-AH page has a suspicious-ROI guard; the flip list does not.
4. **Reload the Cart page before editing it** (GB-004):
   - Do this especially after the app restarted or updated, or after you added items in game.
   - If the cart looks empty when you know it isn't, reload instead of clicking "+ Cart".
   - Avoid editing the cart in two places between saves.
5. **Don't open the Shopping List page in a browser other than the one you built the list in** (GB-018). The Mac app window and Chrome `--app` count as different browsers.
6. **After a session where the game said the app data was missing or too new, check "left to buy" in your cart before buying** (GB-006).
7. **Backups:**
   - Keep free disk space of at least twice the DB size (about 9 GB or more).
   - Check `<db>-backups/` for `*.partial` files and delete them while the app is stopped (GB-009).
   - Avoid restarting or updating the app while a backup or the variant re-key is running (GB-010, GB-012).
   - Before **Compact**, make a manual backup and confirm it finished (GB-023).
   - Keep the computer clock on automatic time (GB-011).
8. **Run only one copy of the app.** Don't use `start-mac.command` or `python -m goldintel.api.server` while the installed app runs (GB-020, GB-022, GB-040, GB-118). Request restores only from the installed app.
9. **After logging in to a full mailbox, open it and Save now before using Post next** (GB-014). Expiries read in that session are otherwise ignored by the "stop after N expiries" rule.
10. **Don't trust these figures:**

    | Figure | Why |
    |---|---|
    | Net worth when one listing dominates an item | Can be inflated up to 100× (GB-027) |
    | Portfolio "Unrealized" | Counts positions without a live price as a full loss (GB-038) |
    | Farming Routes values for items not scanned recently | Uses the plain median (GB-028) |
    | Ages on trust badges of pages served from cache | Frozen at build time (GB-039) |

11. **Mail plan:** sending crafting materials to your own alt fails because of the surname mismatch (GB-031). Type the name yourself.
12. **Remote view:** keep it off on untrusted networks (GB-041, GB-105, GB-106). If other people use the same computer under their own accounts, they can control the app (GB-042).
13. **Update the addon from main** to get the My auctions fixes (§2). Expect the first-open Lua error (GB-046) until it is fixed; it is harmless.
14. **Cart "Re-check prices"** (GB-167): a "moved down" flag or a higher profit on a line marked stale is not a real price drop. Check the item page before buying more.
15. **My auctions** (GB-170): an "undercut" or "active" row from a character you haven't logged in to for a while may be an auction that has already ended. Log that character in and open the AH before cancelling or reposting.
16. **Advisor answers** (GB-168): round gold or silver amounts without "[unverified]" are not guaranteed to come from your data.
17. **Dips and Shortage watch** (GB-193, GB-194):
    - On a house with only 5–6 days of daily prices, a "dip" may be an item that is simply falling. Check its chart for a steady slide before buying.
    - Right after a full addon scan, the shortage watch counts supply twice and misses real shortages.
    - A shortage row marked out of stock may only mean that one Blizzard scope's data is stale.

## 10. Remaining testing gaps

| Gap | Detail |
|---|---|
| **In-client behaviour is unverified** | The mock client can't show it: AH commodity row grouping (C-24, GB-015), duration codes (C-01, GB-034/GB-061), the event order of `/reload` at the AH (GB-033), `GetItemInfoInstant` presence (GB-088), the throttle event (GB-089), the sold chat message (GB-158), the AH `owner` with a surname (IC-2), how SavedVariables write `math.huge` and secret values (C-23, IC-1), the mail server delay (IC-3), clock skew (IC-4), the hardware-event and protected-call rules (C-02, C-03, C-05, C-07), and the new checks from verification: browse `totalQuantity` (V-01, GB-055) and `GetItemStats` rating keys (V-02, GB-169). Lists are in 02 §7/§8.1, 05 §3, 07 App. C and 09 §5. |
| **Your SavedVariables could not be read** | Access was denied. The two account keys (INT-018) remain unexplained. |
| **No representative DB** | `/tmp/dv2.db` holds 2 days of Blizzard data and no characters, recipes, mail or ledger. History-dependent defects were reproduced on crafted inputs, and their prevalence on your data is unknown. The crafting, shuffles, disenchant and upgrades pages were "unable to verify" (03 §3). |
| **Platform limits** | No Docker daemon (GB-053 not built). No macOS (osascript, Keychain, launchd fd limit, WKWebView). No Windows (installer, toast, `os.replace` over an open file); no Windows CI build since the gate (GB-172/173). Real Lua 5.1 only through the CI logs: the addon suite passes there, and the tab harness fails (GB-173). |
| **Not run** | kill -9 during a migration; tmpfs disk-full (e07 needs a privileged mount); git self-update and rollback; LLM providers (no model configured; grounding was tested offline); network sources (Blizzard, data repo, Everloot, auctionhouse.fyi, guide feed, self-update); worker loops, restart and update paths, and the CLI single-instance guard, which no test covers either (11 §2). |
| **Not fully reviewed** | ~~4 source files were only partly read (`market/hours.py`, `market/shrinkage.py`, `market/watch.py`, `data-repo/recipes.py`). 4 helper/tool files were only executed.~~ Closed by 16: all 8 read in full. 117 test files had their assertions scanned, not read line by line. "Inspected" is each agent's own status; verify sampled it with 30 code re-reads. `web/app.js` has no automated test in CI. |
| **Test-suite quality** | The network guard misses attempts from module fixtures, stray threads and child processes (GB-199). The farming fixture fabricates demand (GB-200). The perf DB is not production-shaped (GB-201). Wall-clock assertions outside the `perf` marker (GB-185). Parity and real-data tests never run in CI (GB-187). No regression tests for GB-167/168/169/177/182/183 (TEST-Q-006). Tests that assert defects (GB-057, GB-125, GB-156) must change with the fixes. |
| **Main not tested locally** | The fixes since the snapshot were verified by reading the code. The real CI run at 1ee9d57 shows only the GB-172/173 failures, so their new tests passed there. |

**Is the audit complete?** No, not yet (15 §6.10, §8). After 16 the snapshot's code coverage is complete: 0 files never inspected, 0 partly read, 0 executed only. An independent re-run of 52 reproductions found none contradicted. But verification found a new High defect (GB-173) that needed real CI access, and in-client, platform and real-data behaviour remain unverified.

---

**Not fixed — awaiting approval.** No defect in this report has been fixed by this audit. Tell me which phase or GB items of 12_REMEDIATION_ROADMAP.md to start, and I'll work on them only after your go-ahead.

---

## 11. Remediation (added 2026-11-29 by the independent final verifier; sections 1–10 above are the audit's history)

**What was verified:**
- Main at `5d24ff8`, after every remediation merge and the P4-07 restructuring (`services/`, `workers/`, `update/`).
- Per GB: commit, regression test (run), reproduction (re-run against main), and in-client dependency.
- Full detail is in `17_REMEDIATION_VERIFICATION.md`. The master register (10) gained a "Status after remediation" column.

| Status | Critical | High | Medium | Low | Info | Total |
|---|---|---|---|---|---|---|
| FIXED | 1 | 6 | 45 | 86 | 30 | **168** |
| NEEDS IN-CLIENT CHECK | 0 | 2 | 8 | 15 | 5 | **30** |
| PARTIAL | 0 | 0 | 0 | 1 | 0 | **1** |
| NOT FIXED | 0 | 0 | 0 | 0 | 1 | **1** |
| **Total** | 1 | 8 | 53 | 102 | 36 | **200** (GB-130 retired) |

- **PARTIAL: GB-099 (Low).** `supply_flow_batch`, `deal_alert`, `signal_tag` and `advisor_message` are still append-only. The rest of its scope is done.
- **NOT FIXED: GB-146 (Info).** `Core.lua` still re-labels a newer saved-data schema as its own. The installed addon predates main; **user action:** install it from main.
- **Critical and High:**
  - GB-001, GB-004, GB-007, GB-011, GB-019, GB-172 and GB-173 are fixed at the root cause, following the decisions.
  - GB-002 and GB-003 are fixed in the mock and await in-client checks T-01 and T-02.
- **Gates:**
  - pytest 1426 passed / 2 opt-in skips; luarun 335/335; dashboard JS 20/20;
  - ruff clean; mypy 334 = baseline; API docs and version checks ok.
  - GitHub CI is green on HEAD (run 46230535501: lint, docker, tests 3.11/3.12, parity).
- **Reproductions:** 49 of the 62 Critical/High/Medium defects were re-run, and none reproduces as a defect (GB-021's legacy-format script is the exception, by design). The other 13 have no script or can't run here, and their regression tests pass.
- **Still to do by the user:**
  - 55 game-client checks and 3 platform checks, grouped and ordered by risk in 17 §6;
  - the code-signing certificate (GI-026), the hash lock (GI-101), the signed-update decision (GI-007), the licence (GI-114).
- **Prior audit:** GI-001…GI-115 were re-verified in `docs/audits/ISSUE_STATUS.md`. Still open in code: GI-065 and GI-112.

**Verdict:** the remediation holds. The defects that cost gold or lose data are closed in code and covered by tests. Before relying on the AH automation, run the in-client checks, starting with 17 §6 group 1 (money-moving AH actions).

# 00 — Executive summary: full-system bug hunt of Gold Intel

**Scope:** the WoW: Forever addon (Interface 16001) and the companion app (Python service, dashboard, Mac/Windows packaging, data-repo pipeline).
**Snapshot audited:** `main @ f739b56`, frozen in `/home/claude/bughunt/src`. The audit was read-only and nothing in it was changed.
**Status on main:** checked afterwards against `/home/claude/forever-gold-intelligence` @ `1ee9d57` by reading the code only. No tests were run on main.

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
| AUDIT_PROGRESS | Per-file register |

> **Not fixed — awaiting approval.** This audit found and documented defects. It did not change any source, config, schema, dependency or test. Nothing in 12_REMEDIATION_ROADMAP.md will be done until you explicitly approve it. The only exception is the work already merged to main by the in-flight branches (see "Already fixed on main").

---

## 1. Totals

### Files (AUDIT_PROGRESS.md, 343 rows = every file in the snapshot)

| State after all reports | Files | Notes |
|---|---|---|
| Inspected in full by at least one agent | 160 | Includes 38 config, doc and tooling rows inspected by inventory. |
| Partially read or grep-audited only | 25 | `services.py` (2,931 lines) was never read end to end by any one agent; several agents together covered it. The other 24 are listed in AUDIT_PROGRESS. |
| Test and test-tool files executed, test code not reviewed | 121 | Full pytest and luarun suites (11 §1). |
| Excluded, with a reason | 3 | `crafting/budget.py`: engine ran out of time; covered by audit2 and `test_craft_budget.py`. `sources/blizzard.py`: out of integration's scope; only the joining with addon keys was checked. `web/app.css`: style only. |
| **Not inspected by anyone (gap)** | 34 | 13 empty `__init__.py`; 3 binary assets (`recipes.json.gz`, `icon.png`, `icon.ico`); 18 others (see below). |

The 18 other uninspected files:

| Kind | Files |
|---|---|
| Code | `cartcheck.py` (cart re-check), `markets.py`, `memsize.py`, `models.py`, `trust_rows.py`, `version.py`, `world_maps.py`, `gear/rules.py`, `gear/__init__.py`, `sources/catalog_fetch.py`, `sources/own_sync.py` |
| Tools | `tools/bench_api.py`, `tools/make_sample_db.py` |
| Data | `recipes.meta.json`, `guides/library.json` |
| Docs and config | `addon/GoldIntel/README.md`, `data-repo/README.md`, `data-repo/.gitignore` |

### Suites and checks run on the snapshot (01, 11, plus per-agent runs)

| Check | Result |
|---|---|
| pytest (full suite) | 1063 passed, 1 failed (the flaky test APP-908 / GB-052), 2 skipped. A rerun under coverage: 1064 passed. |
| Python line coverage | 90.0% |
| `tools/luarun.py` (Lua 5.4 with the 5.1 emulation layer) | 232/232 addon tests passed |
| Lua line coverage | ≈92.6% |
| Linters | ruff clean; mypy ratchet 358 = baseline; `lua_lint` 0 problems |
| Dashboard (Playwright smoke, run by companion on a DB copy) | 32/32 routes rendered, 0 console errors |
| Reproductions | Every CONFIRMED-by-repro finding has its script and output under `work/<agent>/` |

### Findings

- **186 raw numbered findings → 166 canonical defects (GB-001 … GB-166).**
  - 14 duplicates were merged as aliases. Each merge was verified against the cited code (10 §1.1).
  - 6 entries were non-defect observations, such as measurements and "no defect found" (10 §4).

| Severity | Count |
|---|---|
| Critical | 1 |
| High | 6 |
| Medium | 45 |
| Low | 88 |
| Info | 26 |

| Classification | Count |
|---|---|
| CONFIRMED | 134 |
| HIGH CONFIDENCE | 10 |
| POTENTIAL | 19 |
| UNVERIFIED | 3 |

CONFIRMED means a reproduction was run, or conclusive code, log or screenshot analysis exists. Each row of 10 says which.

| By area (first listed) | ADD | APP | INT | ENG | DB | SEC | PERF | EDGE |
|---|---|---|---|---|---|---|---|---|
| Canonical defects | 48 | 28 | 17 | 18 | 15 | 12 | 11 | 17 |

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

## 4. Major functional failures (a feature that doesn't do what it says)

| GB | ID | Failure |
|---|---|---|
| GB-002 | ADD-509 | Key binding acts on a hidden page. |
| GB-004 | APP-003 + INT-001 | Cart lines lost. |
| GB-018 | APP-006 | Opening the Shopping List page replaces the in-game shopping list with this browser's copy, often an empty one. |
| GB-016 | EDGE-004 + SEC-003 | One malformed field stops **all** addon → app sync, every cycle; 30 of 73 fuzzed shapes did this. |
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

## 8. Top 20 defects to address (real-world impact on you: money-losing actions and data loss first)

| # | GB | ID(s) | Sev | Why it is here |
|---|---|---|---|---|
| 1 | GB-001 | ENG-001 | Critical | Recommends buying at up to 5.7× the real price on thin history. |
| 2 | GB-002 | ADD-509 | High | One key press can post, cancel or buy something you didn't see. |
| 3 | GB-003 | ADD-511 | High | Buy can take the wrong quantity, up to every unit under the max. |
| 4 | GB-004 | APP-003 / INT-001 | High | Whole-cart loss and silent loss of in-game cart lines. |
| 5 | GB-005 | ADD-512 | Medium | A Home deal click buys every listing under the price. |
| 6 | GB-006 | INT-003 | Medium | Bought counters wiped, so you buy the same line twice. |
| 7 | GB-007 | DB-001 / APP-002 | High | Unplanned 4.5 GB backups push out good restore points. |
| 8 | GB-008 | EDGE-003 | Medium | A failed backup deletes a good one. |
| 9 | GB-009 | EDGE-002 | Medium | Interrupted backups leave 4.5 GB orphans. |
| 10 | GB-010 | DB-002 / APP-007 | Medium | Repeated re-key backups on restarts. |
| 11 | GB-011 | EDGE-001 | High | A clock jump deletes all raw listings and silently stops backups. |
| 12 | GB-012 | DB-003 | Medium | An interrupted re-key loses variant price history. |
| 13 | GB-013 | ADD-002 / INT-004 | Medium | Sales never recorded, so profit and calibration are undercounted. |
| 14 | GB-014 | INT-006 / ADD-011 | Medium | The expiry stop rule misses expiries, so another deposit is lost. |
| 15 | GB-015 | ADD-003 | Medium (POTENTIAL) | Post next can post above a competitor at a shared price. |
| 16 | GB-016 | EDGE-004 / SEC-003 | Medium | One bad record stops all sync. |
| 17 | GB-017 | ENG-002 | Medium | Low-confidence flips are shown as passing the strategy's own threshold. |
| 18 | GB-018 | APP-006 | Medium | Opening Shopping List wipes the in-game list. |
| 19 | GB-019 | PERF-001 | High | Data-file builds get slower with every login, forever. |
| 20 | GB-020 | EDGE-005 | Medium | A restore swapped under a running server (split brain). |

GB-021 to GB-166 follow in 10_MASTER_BUG_REGISTER.md, in the same priority order.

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

## 10. Remaining testing gaps

| Gap | Detail |
|---|---|
| **In-client behaviour is unverified** | The mock client can't show it: AH commodity row grouping (C-24, GB-015), duration codes (C-01, GB-034/GB-061), the event order of `/reload` at the AH (GB-033), `GetItemInfoInstant` presence (GB-088), the throttle event (GB-089), the sold chat message (GB-158), the AH `owner` with a surname (IC-2), how SavedVariables write `math.huge` and secret values (C-23, IC-1), the mail server delay (IC-3), clock skew (IC-4), and the hardware-event and protected-call rules (C-02, C-03, C-05, C-07). Lists are in 02 §7, 05 §3, 07 App. C and 09 §5. |
| **Your SavedVariables could not be read** | Access was denied. The two account keys (INT-018) remain unexplained. |
| **No representative DB** | `/tmp/dv2.db` holds 2 days of Blizzard data and no characters, recipes, mail or ledger. History-dependent defects were reproduced on crafted inputs, and their prevalence on your data is unknown. The crafting, shuffles, disenchant and upgrades pages were "unable to verify" (03 §3). |
| **Platform limits** | No Docker (GB-053 not built). No macOS (osascript, Keychain, launchd fd limit, WKWebView). No Windows (installer, toast, `os.replace` over an open file). Only Lua 5.4 with 5.1 emulation, not CI's real 5.1. |
| **Not run** | kill -9 during a migration; git self-update and rollback; LLM advisor and briefing (no model configured); worker loops, restart and update paths, and the CLI single-instance guard, which no test covers either (11 §2). |
| **Not reviewed** | 121 test files were executed but their assertions were not reviewed. 34 files were not inspected and 25 only partly (§1). `web/app.js` has no automated test in CI. |
| **Main not tested** | The fixes since the snapshot were verified by reading the code only. Their new tests (`test_owned_unit.py`, `test_owned_merge.lua`, `test_uiresize.lua`) were not run in this audit. |

---

**Not fixed — awaiting approval.** No defect in this report has been fixed by this audit. Tell me which phase or GB items of 12_REMEDIATION_ROADMAP.md to start, and I'll work on them only after your go-ahead.

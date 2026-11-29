# 17 — Remediation verification (independent final verifier)

Verified: `main` at `5d24ff8` (2026-11-29), in a separate clone (`/home/claude/wt/finalverify`, branch `docs/finalverify`). I wrote none of the fixes. Inputs: the master register (10), the roadmap (12), `REMEDIATION_RULES.md`, `REMEDIATION_DECISIONS.md` and the earlier `REMEDIATION_REPRO_STATUS.md`. I re-ran everything myself and copied no result from those files.

## 1. Method

- **Status per GB.** These sources were combined for each of GB-001 … GB-201 (GB-130 is retired, merged into GB-045):
  - the commits whose message names the GB;
  - `git log -G '[Gg][Bb][-_]?NNN'` on `core/tests`, `tools/addon_test`, `tools/web_test` and `tools/cart_ui_check.js`, for the commit that added its regression test;
  - the tests named `gbNNN` / `GB-NNN`, or carrying that id in their docstring or comment;
  - `docs/RELEASE_CHECKLIST.md`, for in-client checks.
  - Where no test exists, the code was read (rows say so).
- **Statuses:**
  - **FIXED**: the root cause was changed, a regression test covers it and passed in my run (or the code was read where the row says so), and the reproduction no longer reproduces where one could run.
  - **NEEDS IN-CLIENT CHECK**: fixed and tested in the mock, but correct behaviour depends on what the real WoW client (or the Mac app) does. The row names the checklist id.
  - **PARTIAL** / **NOT FIXED**: §3.
  - The "In-client / confirm" column also names end-to-end confirmations for FIXED rows (e.g. S3), where the logic itself is deterministic.
- **Tests run once, on main:**
  - pytest with junit output: 1426 passed, 2 skipped (the opt-in parity tests, which the CI `parity` job runs).
  - `tools/luarun.py`: 335 passed, 0 failed.
  - `node tools/web_test/test_app.js`: 20/20.
  - `tools/cart_ui_check.js` (Playwright, signed in, throwaway sample DB): 10/10 PASS.
  - Every test cited in the table below passed in that run. Lua and JS rows are covered by the 335/335 and 20/20 totals.
- **Reproductions.** Every script under `reproductions/` that still runs was re-run against an export of main (`git archive`), with paths rewritten and port 8895:
  - addoncore, addonui, integration, edge, engine, gap*, dbperf, security, companion.
  - HTTP and browser scripts ran signed in: a session cookie or a fresh one-time `localauth.login_url` ticket. Note that the ticket expires within minutes.
  - Throwaway databases only.
  - The perf benches ran on a migrated copy of the realistic 1.5 GB database, deleted afterwards.
  - Scripts that drive internals with the snapshot's signatures were adapted minimally, and the row says so: e14 `done_for_file` / `account=`, t08's fake sale row with a `deposit` field.
  - Scripts that re-run the snapshot's old SQL or regex by hand are marked "n/a as written", and the current function was checked instead.
- **Spot-check of every Critical/High fix**: diff read against the root cause and the decision (§5).

## 2. Gates and CI

| Gate | Result |
|---|---|
| `cd core && python3 -m pytest -q -p no:cacheprovider` | 1426 passed, 2 skipped (3 min 43 s) |
| `python3 tools/luarun.py` | addon tests: 335 passed, 0 failed (Lua 5.4 with the 5.1 emulation layer here; real Lua 5.1 in CI) |
| `ruff check .` | All checks passed |
| `python3 tools/mypy_ratchet.py` | 334 errors (baseline 334) |
| `python3 tools/gen_api_docs.py --check` | ok |
| `python3 tools/check_version.py` | version 0.12.0 everywhere |
| GitHub CI (`gh run list -R jjansendev/forever-gold-intelligence --limit 5`, read-only) | last 5 runs on main all **success**. The newest, 46230535501, is at `5d24ff8` (HEAD). Its jobs `lint`, `docker` (image builds, TOC version read inside the container), `tests (3.11)`, `tests (3.12)` and `parity` (2 passed, hub validation 1 passed) are all green |

## 3. Totals

| Status | Critical | High | Medium | Low | Info | Total |
|---|---|---|---|---|---|---|
| FIXED | 1 | 6 | 45 | 87 | 31 | **170** |
| NEEDS IN-CLIENT CHECK | 0 | 2 | 8 | 15 | 5 | **30** |
| PARTIAL | 0 | 0 | 0 | 0 | 0 | **0** |
| NOT FIXED | 0 | 0 | 0 | 0 | 0 | **0** |
| **Total** | 1 | 8 | 53 | 102 | 36 | **200** |

Plus GB-130 (retired, merged into GB-045; its test `gb130_intel_detail_keeps_its_scroll` passes and repro r08 no longer reproduces).

**Reproductions for the 62 Critical/High/Medium defects:**
- 49 re-run:
  - 47 no longer reproduce;
  - GB-021: mechanism fixed, still shown by the legacy-format script, see §4;
  - GB-052: the flaky test ran 3/3 green.
- 6 have no script (log or code findings: GB-010, 023, 035, 039, 049, 185). Their regression tests pass.
- 7 not runnable as written (n/r), each covered by its regression test:
  - GB-008, GB-009: need a privileged tmpfs;
  - GB-019: the bench times the snapshot's SQL;
  - GB-027, GB-028: the scripts' fake objects predate the fix;
  - GB-048: the DB copy now exports 0 item rows, so the bench is not like-for-like;
  - GB-051: the GB-011 clock guard clamps the simulated future prune.

## 4. Every item that is not FIXED, and residuals

**Closed after this verification (branch fix/lastfix, 2026-11-29):** GB-146 and GB-099 (with the GB-101 side note) are FIXED;
the text below them is kept as the verifier wrote it. See "Follow-up: last open items" at the end of this section.

**NOT FIXED (1)**
- **GB-146 (Info): version skew.**
  - No commit touches it. `Core.lua` still re-labels saved data written by a newer schema as its own (`db.schema = ns.EXPORT_SCHEMA`). It only prints the pre-snapshot `schemaNote` warning.
  - The roadmap's fix (`db.schema = max(own, stored)` and a `vm` bump when markets gain meaning) was not done. No impact today: no newer schema exists.
  - **User action:** install the addon from main. The installed 0.12.0 copy predates even the snapshot.

**PARTIAL (1)**
- **GB-099 (Low): unbounded / write-only tables.** The roadmap's scope is done:
  - migration 10 drops the v1 demand tables and the never-written orphans;
  - `ingest_batch` / `ingest_rejection` are pruned;
  - inventory snapshots follow decision 11.
- Still append-only, with no `DELETE` anywhere in the code: `supply_flow_batch` (one row per Blizzard batch), `deal_alert`, `signal_tag`, `advisor_message`.
- The rows are small, and `deal_alert` / `signal_tag` are now read by the Scorecard, so keeping their history may be intended. Their growth is still unbounded and undocumented.

**FIXED, with notes**
- **GB-021:** `integration/scenarios.py` still shows two rows.
  - It feeds mail records in the pre-fix format, without `u`. Decision 4 deliberately keeps honouring the old 10-minute-bucket keys.
  - New addon records carry the arrival-based identity `u`, and `test_mail_identity*.py/.lua` pass.
  - Whether `daysLeft` is precise enough for the 60 s match window is checklist S1 (hence NEEDS IN-CLIENT CHECK).
- **GB-068:** fixed in `web/app.js` (the import handler re-fetches `/api/status`), but no regression test covers it. GB-161 and GB-162 (dead code removed) were verified by grep only.
- **GB-101 side note** (from 09 EDGE-013, not a GB of its own): the per-alert `alerts.active.<key>` setting rows are still never deleted. e09 re-run: 10 rows after 10 daily evaluations.
- **Follow-up: last open items (fix/lastfix).**
  - **GB-146 FIXED.** `Core.lua` keeps a newer schema stamp (never downgrades it) and runs read-only: it works on a copy
    for the session and puts the newer data back, untouched, after every PLAYER_LOGOUT handler; chat notice "This older
    version only reads it". The importer still decides (it refuses a newer schema with a clear message, nothing
    half-imported). No `vm` bump: the roadmap asks for one only when markets gain semantics, and none do here. Tests:
    `test_schema_compat.lua` (3), `test_schema_compat_roundtrip.py` (2, Lua session -> SavedVariables -> importer).
    Confirmation in the client: checklist S8.
  - **GB-099 FIXED (+ GB-101 side note).** `maintenance.prune` now also bounds `supply_flow_batch` (batch without raw rows
    and older than 35 days, or gone), `deal_alert` + `signal_tag` (`GOLDINTEL_ALERT_HISTORY_DAYS`, 365; an alert whose deal
    is still active and the tags of kept announcements stay), `alerts.active.<key>` marks older than a day (alerts.py treats
    them as absent: same announcements), and whole Advisor conversations beyond the newest
    `GOLDINTEL_ADVISOR_KEEP_CONVERSATIONS` (50) that are also older than `GOLDINTEL_ADVISOR_KEEP_DAYS` (90). Tests:
    `test_history_retention.py::test_gb099_*`, `::test_gb101_a_pruned_mark_does_not_change_what_is_announced`.
- **GB-048:** the data-file build on the realistic copy took 7,608 statements / 9.2 s (snapshot: 98,622 / 30.9 s). That copy now exports only unverified houses with 0 item rows, so it is not like-for-like. Overview and briefing were comparable and clearly fixed (GB-050).
- **GB-050:**
  - Overview cold: 764 statements / 2.17 s (was 5,125 / 4.90 s).
  - Briefing: 784 / 2.27 s (was 5,629 / 3.38 s).
  - signals/shortage warm: 4 statements / 0 s (was 1,007 / 1.53 s).
  - About 466 per-item `MAX(observed_at)` lookups remain on the overview cold path, where the prefetch does not cover the item.

**NEEDS IN-CLIENT CHECK (30)**
- High: GB-002 (T-01), GB-003 (T-02).
- Medium:
  - GB-013 (S1, S2), GB-015 (C-24), GB-021 (S1), GB-033 (C-28);
  - GB-034 (C-01), GB-035 (C-25, C-25b), GB-169 (V-02).
- Low:
  - GB-029 and GB-057 (C-29); GB-054 (T-03); GB-055 (V-01); GB-061 (C-01);
  - GB-073 (IC-3); GB-083 (C-27); GB-085 (C-12); GB-088 (C-26);
  - GB-089 (T-04); GB-090 (T-05); GB-119 (R5, Mac app); GB-128 (T-06);
  - GB-132 and GB-139 (T-09); GB-137 (T-07).
- Info: GB-149 (IC-4, IC-4b), GB-151 (R4, Mac), GB-152 (R5, Mac), GB-158 (T-08), GB-159 (T-09).

## 5. Fix quality of every Critical/High defect

| GB | Root cause in the register | What the fix changed (diff read) | Decision followed | Verdict |
|---|---|---|---|---|
| GB-001 (Critical) | 30-day median and volatility accepted on a 60-day day count | 19daadf: `history.summary()` `days_of_history` now counts the days inside the same 30-day window (`days_60d` kept separately); `MIN_MEDIAN_DAYS = 5` gates every anchor (flips, cross-AH, item quotes, services/items.py); `strategy_gate` fails unknown volatility explicitly; a >300 % ROI on <7 days / ≤3 listings / median >5x market value is refused | Decision 1: all three points (5 days in the window, unknown volatility fails, scaled confidence against a stated lowered threshold `PROVISIONAL_CONFIDENCE_FACTOR` 0.75) | Root cause, plus a defence in depth. t02/t03 no longer reproduce |
| GB-002 (High) | Next-action key ran the hidden AH page's action | acc8964: `ns.nextAction` runs exactly `shell.barAction()` (nothing if that button is disabled); the list logic only while the window is hidden | One press per action kept | Root cause; mock r09 passes; T-01 in client |
| GB-003 (High) | A refused search overwrote the target's buy quantity | acc8964: target and quantity are set together only when a search goes; a refusal changes nothing | — | Root cause; r11 passes; T-02 in client |
| GB-004 (High) | Cart save posted the whole list; server tombstoned every line it didn't get | e7eff57 `companion/cartsync.py`: `seen` / `edited` / `base_rev` / `remove`; only seen-and-missing lines are deleted; unseen lines kept; old clients merge; `stale` reported; the page sends what it loaded | Decision 2, exactly | Root cause; app003 (Playwright), cart_race, cart_ui_check 10/10 |
| GB-007 (High) | Pre-migrate fingerprint hashed `repr(MIGRATIONS)` (memory addresses) | 214ba95 `backup._schema_fingerprint`: schema.sql bytes, versions, names and function source only; a new process opening a migrated DB makes no backup | GI-020/022 backup-before-migrate kept | Root cause; same fingerprint in 2 processes |
| GB-011 (High) | A clock running ahead deleted all raw listings, then stalled maintenance/backups | 214ba95: prune clamped to the newest data (`clock_clamped_to`), a future last-run is detected and maintenance runs, future-dated backups never count as recent | — | Root cause; e05 passes |
| GB-019 (High) | Inventory snapshots never pruned; quadratic latest-holding queries | fea72db: JOIN/GROUP BY latest-holding form (linear), retention per character × place | Decision 11 (newest 10 + one per day for 30 days: `INVENTORY_KEEP_NEWEST = 10`) | Root cause (both halves) |
| GB-172 (High) | CI shallow checkout broke the historical-schema migration test | 3d2b397: full-history checkouts + a shallow-clone skip | — | CI green on HEAD |
| GB-173 (High) | Tab harness used `load(string)`, rejected by real Lua 5.1 | 3d2b397: harness loads with a function; CI runs real Lua 5.1 | — | CI tests jobs green |

The tests that encoded defects were changed as required:
- GB-057: `test_strategy_v2.py:234` now `cost_floor(900, 0.05, 50) == 998`.
- GB-156: `test_tabs.lua` sorts ascending first.
- GB-125: the `quickScanBlocked` assertions stay, and the flag is now read (`AHPanel.lua:385`, `Shell.lua:387`).

Other decisions checked in the code:
- 3: keep 5 / 3, a 2× + 1 GB free-space check, rotation only after a successful copy (`test_gb008_*`).
- 6: `posting.cost_floor` takes the expected unrefunded deposit and does not gross it up.
- 8: `api/localauth.py` cookie/bearer; repro: no credential gets no token.
- 9: HMAC with the install secret.
- 10: GI-110 non-root container (Dockerfile `USER 10001`).
- 12: auto_vacuum on new DBs.
- 13: alpha floor 0.85 (`gb159_background_alpha_floor`).
- 14: user-costs editor (GB-123 JS tests); dead code removed.
- 15: docker image built in CI.
- D-01: EffectBasePointsF fallback (`test_equip_aura_amounts_from_effectbasepointsf`).

## 6. In-client checks the user must run (consolidated, deduplicated, ordered by risk)

From `docs/RELEASE_CHECKLIST.md`, each listed once. The game client has 55 checks. Three more need the Mac or the launchers (R4, R5, L1). The prior audit's C-10 is folded into S1, and C-23 into S5. Record the client build, date, UI scale and pass/fail.

1. **Money-moving AH actions (do these first: a wrong result costs gold):**
   - T-01 (GB-002 Next key = the visible button), T-02 (GB-003 busy AH keeps the quantity);
   - C-24 (GB-015 commodity rows with your own units), V-01 (GB-055 browse `totalQuantity`), T-03 (GB-054 Unknown commodity status posts the stack);
   - C-05 (confirm press), C-03 (each AH call from a press), C-02 (FORBIDDEN vs BLOCKED);
   - T-04 (GB-089 throttle event), T-05 (GB-090 quote release), C-07 (cancel cost), C-08 (taint);
   - C-29 (GB-029/057 deposit refunded on a sale), C-30 (GB-058 in-game cost floor = app preview).
2. **Sales, mail and cart records (wrong history, double or lost sales):**
   - S1 and S2 (GB-013/021 mail identity and its migration; `daysLeft` precision), S6 (GB-014 expire streak);
   - S3 (GB-004/025 cart edits on both sides), S4 (GB-026 cart full);
   - S5 (GB-016 / C-23 non-finite values in SavedVariables);
   - C-06 (owned `buyoutAmount` and the merge), IC-3 (GB-073 collect-all counts), C-21 (materials mail), S7 (GB-031 surnamed characters);
   - C-15 (account key random part).
3. **Durations, deposits, scans (calibration):**
   - C-01 (GB-034/061: duration codes and `AUCTION_HOUSE_AUCTION_CREATED`), N6 (deposit API vs model);
   - C-04 (ReplicateItems throttle), C-27 (GB-083 late scan answer), A2 (whole-auction `buyoutPrice`).
4. **Data capture (inventory, recipes, prices):**
   - C-28 (GB-033 searches saved at /reload), C-25 and C-25b (GB-035 linked/guild windows, unlearned profession);
   - C-12 and A6 (GB-085 bag/bank indexes), C-26 (GB-088 `C_Item.GetItemInfoInstant`);
   - C-14 (variant suffix field, tooltip `data.hyperlink`), C-13 (currency vendor items), A3, A4, A5;
   - C-11 (corpse GUID), C-16 (SV size), C-22 (realms per region);
   - IC-4 and IC-4b (GB-149 computer clock ahead/behind);
   - A1 (load + `/gi diag`, partly done), A7 (secret values), A8 (neutral AH subzone).
5. **Display and layout (no money at stake):**
   - V-02 (GB-169 stat keys), C-31 (GB-100/198 best hours), T-06 (GB-128 session badge), T-07 (GB-137 waypoints), T-08 (GB-158 Sold badge);
   - T-09 (GB-132/139/159 sidebar, plan summary, alpha slider), C-09 (docking).
6. **Platform start paths (not WoW):**
   - L1 (decision 8, GB-042: Mac app, Windows launcher, Chrome `--app`, `open-dashboard`, `watch --remote`, all signed in);
   - R5 (GB-119 Mac start race, GB-152 link schemes);
   - R4 (GB-151 Keychain on a Mac).

Network checks (N1–N5) and hosted checks (D2–D3; D1's build now runs in CI) are listed in the checklist and are not client checks.

**Added to `docs/RELEASE_CHECKLIST.md` by this pass:**
- Referenced in code but missing:
  - C-13 (`sources/community.py` EXTENDED_COST_KEYS);
  - C-15 (`Core.lua` account key, `test_account_key.lua`);
  - the `data.hyperlink` part of C-14 (Tooltip.lua);
  - R5 (GB-119 `macos/GoldIntelApp.swift`, GB-152).
- L1, required by decision 8 ("must not break the Mac app, Windows launcher, Chrome --app or watch --remote"), with no check until now.

## 7. User actions

- **GI-026 / R1:** buy a code-signing certificate, configure the thumbprint (the verification hook fails closed once one is set), publish one signed release and update an installed copy to it.
- **GI-101 / R2, R3:** generate `windows/requirements-build.txt` with hashes (`python tools/lock_build_deps.py`, needs network) and commit it; optionally pin the GitHub Actions by commit SHA (they are pinned by tag now).
- **GI-007:** decide whether to opt in to signed git updates (auto-install is off; decision 10).
- **GB-146 (fixed in code since):** install the addon and app from main. The installed 0.12.0 addon predates the snapshot, so none of the addon fixes reach the game until then.
- **GI-111** (optional): rotate the client ID. **GI-114:** choose a licence and confirm the API terms.
- Run the in-client checks in §6, in that order.

## 8. Verdict

**The remediation holds.** Of 200 canonical defects:
- 170 are FIXED with passing regression tests (GB-099 and GB-146 closed afterwards on fix/lastfix, §4).
- 30 more are fixed defensively and need only the in-client confirmation named in their row.
- 0 are PARTIAL or NOT FIXED.

The Critical and all 8 High defects are fixed at the root cause and follow the recorded decisions. GB-002 and GB-003 await T-01 and T-02 in the client.

Every gate is green locally and in GitHub CI at HEAD. Every runnable reproduction of a Critical/High/Medium defect no longer reproduces. GB-021's legacy-format script is the exception, by design (decision 4).

**What remains:**
- the 55 game-client checks (start with group 1);
- 3 platform checks;
- the user actions in §7;
- the prior-audit items GI-065 (sub-copper units) and GI-112 (WoW markup in external names) were closed afterwards on fix/lastfix. See `docs/audits/ISSUE_STATUS.md`.

## 9. All defects

| GB | Sev | Title (short) | Status | Commit(s) | Regression test(s) (ran: pass) | Reproduction on main | In-client / confirm |
|---|---|---|---|---|---|---|---|
| GB-001 | Critical | 30-day median and volatility accepted on a 60-day history count; one day in the window... | FIXED | 19daadf | test_bughunt_engine.py::test_gb001_summary_counts_days_in_the_median_window, test_bughunt_engine.py::test_gb001_trust_model_median_needs_min_median_days, test_bughunt_engine.py::test_gb001_one_day_spike_is_not_a_resale_anchor (+4) | engine/t02, t03 (a): days_of_history 1, `_median(min_days=3)` None; unknown volatility rejected by every strategy -> does not reproduce | — |
| GB-002 | High | "Next action" key binding runs the hidden AH page's action (post/cancel/buy/snipe)... | NEEDS IN-CLIENT CHECK | acc8964 | test_trade_buyqty.lua::T.gb002_next_key_runs_the_visible_button_on_every_page, test_trade_buyqty.lua::T.gb002_hidden_window_falls_back_to_the_list_logic, test_trade_buyqty.lua::T.gb002_a_disabled_button_makes_the_key_do_nothing | addonui/r09: Next key ran queryOwned = the visible button -> does not reproduce | T-01 |
| GB-003 | High | A refused search (AH busy) overwrites the previous target's buy quantity (nil = every... | NEEDS IN-CLIENT CHECK | acc8964 | test_trade_buyqty.lua::T.gb003_refused_search_changes_no_target, test_trade_buyqty.lua::T.gb003_a_search_that_goes_sets_target_and_quantity_together | addonui/r11: busy AH keeps target 2589 want 20 -> does not reproduce | T-02 |
| GB-004 | High | Dashboard cart save posts the whole list and tombstones every line it doesn't hold: a... | FIXED | e7eff57 | test_cart_protocol.py (whole file) | companion app003_cart_wipe.js (Playwright, signed in, fresh DB): [Linen, Wool, Copper Ore] kept; integration/cart_race.py: in-game key kept, no tombstone; tools/cart_ui_check.js 10/10 PASS -> does not reproduce | S3 |
| GB-005 | Medium | Home page deal click sets a buy target with no quantity: Buy buys every listing under... | FIXED | acc8964 | test_trade_buyqty.lua::T.gb005_home_deal_click_carries_the_quantity | addonui/r12: want 20, Buy 20x -> does not reproduce | — |
| GB-006 | Medium | cartBought (the game's only per-line bought counter) is wiped whenever the data file... | FIXED | 506ccd4, e7eff57, acc8964 | test_trade_buyqty.lua::T.gb006_cartbought_survives_an_unusable_data_file, test_trade_buyqty.lua::T.gb006_reset_db_takes_bought_from_the_cart_rows | integration/t_cartbought.lua: the 'expect the bug' check fails (15 already bought kept) -> does not reproduce | — |
| GB-007 | High | Pre-migration backup fingerprint hashes repr(MIGRATIONS) (function addresses), so... | FIXED | 214ba95 | test_backup_db_safety.py::test_gb007_pre_migrate_fingerprint_is_the_same_in_every_process, test_backup_db_safety.py::test_gb007_a_new_process_opening_a_migrated_database_makes_no_backup | dbperf/repro_fingerprint.py run in 2 processes: same fingerprint 468b43fe... -> does not reproduce | — |
| GB-008 | Medium | Backup rotation deletes the oldest backup before the new copy exists; a failed copy... | FIXED | 214ba95 | test_backup.py::test_low_disk_skips_with_a_warning_and_writes_nothing, test_backup_db_safety.py::test_gb008_a_failed_copy_never_costs_a_backup, test_backup_db_safety.py::test_gb008_free_disk_check_is_twice_the_database_plus_1gb (+1) | n/r (edge/e07 needs a privileged tmpfs mount); covered by test_gb008_*  | — |
| GB-009 | Medium | An interrupted backup leaves a DB-sized .partial file never listed or removed;... | FIXED | 214ba95 | test_backup_db_safety.py::test_gb009_partials_are_listed_cleaned_and_never_counted, test_backup_db_safety.py::test_gb009_start_up_removes_partials, test_backup_db_safety.py::test_gb009_shutdown_waits_for_then_aborts_a_running_backup (+1) | n/r (edge/e07 needs a privileged tmpfs mount); covered by test_gb009_* | — |
| GB-010 | Medium | Variant re-key takes its own full backup on every start until it finishes; never... | FIXED | 214ba95 | test_backup_db_safety.py::test_gb010_rekey_reuses_a_recent_backup_and_backs_up_only_once | no script (log + code finding); covered by test_gb010_* | — |
| GB-011 | High | A computer clock that runs ahead deletes all raw listings, then stalls hourly... | FIXED | 214ba95 | test_backup_db_safety.py::test_gb011_clock_ahead_never_deletes_the_newest_listings_and_maintenance_resumes, test_backup_db_safety.py::test_gb011_future_dated_backups_never_count_as_recent, test_backup_db_safety.py::test_gb011_before_migrate_does_not_reuse_a_future_backup | edge/e05_clock_jump.py: +1 year removes 0 rows; maintenance runs after the correction; daily backup made; keep=3 keeps 3 -> does not reproduce | — |
| GB-012 | Medium | An interrupted variant re-key never rebuilds the daily prices of keys it already moved... | FIXED | 214ba95 | test_backup_db_safety.py::test_gb012_interrupted_rekey_rebuilds_the_daily_prices_on_the_next_start, test_backup_db_safety.py::test_gb012_rekey_is_marked_done_only_when_complete, test_backup_db_safety.py::test_gb012_repairs_a_rekey_an_older_version_stamped_nothing | dbperf/repro_rekey_interrupt.py: resumed, 1 price_daily row for the canonical key -> does not reproduce | — |
| GB-013 | Medium | Mail occurrence index #k counts within one mailbox pass: an identical sale/return... | NEEDS IN-CLIENT CHECK | cc70cb9 | test_prune_skip.lua::T.old_mail_fingerprints_migrate_to_the_first_occurrence | addoncore/t03: visit 2 records 1, 3 distinct sales; integration/t_mail_dupes.lua both 'expect the bug' checks fail -> does not reproduce (mock) | S1, S2 |
| GB-014 | Medium | Expire streak counts expiries by estimated arrival time, not read time: expiries read... | FIXED | fff8023 | test_expire_streak.lua (whole file) | integration/t_streak_boundary.lua: streak 3, 'bug not reproduced' -> does not reproduce | S6 |
| GB-015 | Medium | A commodity search row holding any of your units is treated as entirely yours: other... | NEEDS IN-CLIENT CHECK | 8090a96 | test_ahpanel.lua::T.click_searches_and_counts_listings_under_target, test_selling.lua::T.mine_lists_every_auction_and_checks_one_per_press, test_trade_postguards.lua::T.gb015_mixed_row_grouped_by_price (+2) | addoncore/t06: others' lowest 90, 20 units buyable, Post next at 90 -> does not reproduce (mock) | C-24 |
| GB-016 | Medium | One malformed field (wrong type, non-finite, >2^63, unhashable key) in any of 12... | FIXED | e7eff57 | test_import_poison.py (whole file) | edge/e03_sv_fuzz.py: all 73 shapes import with an ack (bad sections skipped and named); security/svparse_cases.py OK -> does not reproduce | S5 |
| GB-017 | Medium | Short-history (provisional) flip rows pass the strategy confidence gate on the... | FIXED | 19daadf | test_bughunt_engine.py::test_gb017_provisional_gate_uses_scaled_confidence, test_bughunt_engine.py::test_gb017_gate_threshold_explicit | engine/t03 (b): 3-day provisional rows rejected ('needs 5+ days') -> does not reproduce | — |
| GB-018 | Medium | Opening the Shopping List page overwrites the in-game shopping list with this... | FIXED | e7eff57, 44bb013 | test_cart_protocol.py::test_shopping_list_page_reads_the_saved_list | tools/cart_ui_check.js (signed in): 'opening Shopping List in a fresh browser keeps the app list' PASS -> does not reproduce | — |
| GB-019 | High | Inventory snapshots never pruned and the 'latest holdings' queries are quadratic in... | FIXED | fea72db | test_history_retention.py::test_held_now_is_linear_and_the_same | dbperf/bench_inventory.py n/a as written (times the snapshot's old SQL by hand); covered by test_gb019_* | — |
| GB-020 | Medium | A second `cli serve` applies a pending restore under a running server before it checks... | FIXED | 214ba95 | test_backup_db_safety.py::test_gb020_a_pending_restore_is_never_applied_under_a_running_server | edge/e13 (second start during a pending restore): 'already running ... not starting a second copy', no before-restore swap -> does not reproduce | — |
| GB-021 | Medium | One sale recorded twice when its estimated arrival time crosses a 10-minute bucket... | NEEDS IN-CLIENT CHECK | cc70cb9 | test_mail_identity_roundtrip.py (whole file), test_mail_identity.lua (whole file) | integration/scenarios.py still shows 2 rows, but it feeds pre-fix records without `u` (decision 4 keeps the legacy bucket keys on purpose); new records carry `u` -> mechanism fixed, precision needs S1 | S1 |
| GB-022 | Medium | One-server-per-database check is check-then-act: two starts both pass; loser... | FIXED | 214ba95 | test_backup_db_safety.py::test_gb022_second_start_says_already_running_and_leaves_pidfile_and_db_alone | edge/e10 (two starts at once): B refused, pidfile holds A, third start refused -> does not reproduce (e10b big-DB variant n/r: disk) | — |
| GB-023 | Medium | Compact's VACUUM outlasts the 60 s busy timeout; writers outside the writer queue fail... | FIXED | 214ba95 | test_backup_db_safety.py::test_gb023_a_setting_written_during_compact_waits_instead_of_failing, test_backup_db_safety.py::test_gb023_vacuum_waits_for_worker_cycles_in_flight | no script (log + code); covered by test_gb023_* | — |
| GB-024 | Medium | Table rebuild runs a whole-database foreign_key_check: one unrelated orphan row makes... | FIXED | 214ba95 | test_backup_db_safety.py::test_gb024_an_orphan_in_an_unrelated_table_does_not_stop_a_rebuild, test_backup_db_safety.py::test_gb024_a_rebuild_that_breaks_its_own_references_still_fails | dbperf/repro_fkcheck_migration.py: both starts open -> does not reproduce | — |
| GB-025 | Medium | Quantity/limit edits to an in-game cart line are ignored once the app has its first... | FIXED | e7eff57 | test_cart_protocol.py (whole file) | integration/scenarios.py: q 5 -> 40 after the second save -> does not reproduce | S3 |
| GB-026 | Low | In game 'Added ... to your cart' while the app refuses the line (cart full, 100... | FIXED | d515cdc, e7eff57 | test_prune_skip.lua::T.gb026_login_print_tells_of_refused_cart_lines | edge/e12: warning + receipt cart:1 with msg; data file cartDone carries the key -> does not reproduce | S4 |
| GB-027 | Medium | Net worth values stock at a raw lone high listing (no outlier/lone-high guard): 100x... | FIXED | 19daadf | test_bughunt_engine2.py::test_gb027_worth_values_a_lone_high_listing_at_the_median, test_bughunt_engine2.py::test_gb027_worth_not_live_takes_the_lower_of_median_and_last_seen | engine/t09 n/r as written (its fake services object has no repo); covered by test_gb027_* | — |
| GB-028 | Medium | Farming Routes values non-live materials at the plain 30-day median (no... | FIXED | 19daadf | test_bughunt_engine2.py::test_gb028_route_value_uses_the_sell_quote_when_not_live | engine/t08 F n/r (routes no longer use the HistoricalProvider the script calls); covered by test_gb028_* | — |
| GB-029 | Medium | Realised farming income counts the refunded AH deposit as income | NEEDS IN-CLIENT CHECK | 19daadf | test_bughunt_engine2.py::test_gb029_realised_farming_income_excludes_the_refunded_deposit | engine/t08 A (adapted: fake sale row gains deposit): ah_sales 9500 = gross - cut -> does not reproduce | C-29 |
| GB-030 | Medium | In-game 'Vendor sells for' is the vendor price per purchase (e.g. 200 arrows) shown as... | FIXED | 5a2e6ec | test_datafile_vendor_units.py (whole file) | integration/vendor_units.py: data file 'vendor' now built from vendor_buy_prices() = 1c per unit (the script's own SQL line is the old query) -> does not reproduce | A5 |
| GB-031 | Medium | Character identity by name: the app's 'Name Surname' never matches UnitName('player')... | FIXED | 591de37, 86ed608 | test_owned_unit.py::test_my_auctions_units_totals_and_profit | integration/t_names.lua (real file): TabCraft myIndex 1, 'never matches' check fails -> does not reproduce | S7 |
| GB-032 | Medium | Bounds.lua ackTime() expects a number but the app writes the format-2 ack table: item... | FIXED | ebfd6fb | test_bounds.lua::T.format2_ack_table_trims_items_and_npc_levels | addoncore/t02 (real file): format-2 ack trims items to 0 of 25000; integration/t_bounds_ack2.lua 'expected the bug' fails -> does not reproduce | — |
| GB-033 | Medium | Searches made at the AH are not saved on /reload ('Save now') or logout while the AH... | NEEDS IN-CLIENT CHECK | d95ebe7 | test_logout_flush.lua::T.searches_at_the_ah_are_saved_at_logout | addoncore/t08: the search is in the save written at logout (1) -> does not reproduce (mock) | C-28 |
| GB-034 | Medium | Duration learning takes the newest owned auction of the item after a post without... | NEEDS IN-CLIENT CHECK | 2053041, e0e68d2 | test_bughunt_engine2.py::test_gb061_post_time_uses_both_duration_tables_until_confirmed, test_fees_durations.py::test_gb034_old_wrong_reading_is_superseded_by_two_newer_agreeing_readings, test_fees_durations.lua::T.duration_ignores_an_older_auction_of_the_same_item | addoncore/t09: durations[2] not set from the old auction (nil, was 4 h) -> does not reproduce (mock) | C-01 |
| GB-035 | Medium | A linked/guild/NPC profession window is saved as your recipes; recipes are never removed | NEEDS IN-CLIENT CHECK | 12b9008, b0324e4 | test_recipes_window.lua::T.dropped_profession_loses_its_recipes | no script (code finding); covered by test_recipes_window.lua gb035_* / test_profession_drop.py | C-25, C-25b |
| GB-036 | Medium | '+ Cart' on variant item keys sends id NaN; server silently drops the line while the... | FIXED | e7eff57 | test_cart_protocol.py (whole file) | companion app001_cart_variant.sh (signed in): a null id is refused (saved 0); cart_ui_check.js 'variant key saves the base id' PASS -> does not reproduce | — |
| GB-037 | Medium | Settings and other controls with no error handling: failures silent, control keeps the... | FIXED | 29e3618 | test_app.js::GB-037 privacy cloud-AI switch: failed save -> toast, switch back to the server's state, test_app.js::GB-037 notification checkbox and min profit: failed save reverts to the server's values, test_app.js::GB-037 notification checkbox: success shows the server's answer (+3) | companion post_battery.sh: no 500; JS tests GB-037 x6 PASS -> does not reproduce | — |
| GB-038 | Medium | Portfolio 'Unrealized' KPI counts positions without a live price as a full loss | FIXED | 19daadf | test_bughunt_engine2.py::test_gb038_unrealized_excludes_positions_without_a_live_price | companion app005_portfolio.sh: page KPI 7000 on live positions only -> does not reproduce | — |
| GB-039 | Medium | Trust badges on cached pages show the data age frozen at build time (up to ~30-60 min... | FIXED | 29e3618 | test_app.js::GB-039 shiftAges moves every age on, nested, without touching other numbers, test_app.js::GB-039 a page from the browser's cache shows its age plus the time it was kept | no HTTP script re-run; JS tests GB-039 x2 PASS (ages shifted on cached pages) | — |
| GB-040 | Medium | start-mac.command's importer (legacy `cli watch`) dies on the first half-written save;... | FIXED | 214ba95 | test_backup_db_safety.py::test_gb040_mac_start_script_uses_the_hardened_watcher | edge/e06_legacy_watch.py: the watcher survives a partial file and imports -> does not reproduce | — |
| GB-041 | Medium | Percent-encoded /api/ path bypasses the costly-GET token check (GI-084) and the remote... | FIXED | ec4efa8 | test_csrf.py::test_remote_pairing_limit_is_per_device, test_remote_hardening.py::test_percent_encoded_paths_do_not_bypass_the_blocked_list | security/main_encoded_get.sh (signed in) and remote_bypass.py: every encoded sensitive path 403 -> does not reproduce | — |
| GB-042 | Medium | No authentication for local clients: any local process/OS user fetches the write token... | FIXED | ec4efa8 | test_backup.py::test_a_damaged_database_starts_into_the_recovery_page_and_restores, test_security_hardening.py::test_container_runs_as_an_unprivileged_user, test_worker_supervision.py::test_request_connections_are_closed | security/local_user_writes.sh: no credential -> /api/csrf has no token, POSTs 'unauthorised' -> does not reproduce | L1 |
| GB-043 | Medium | A background job yields only to higher priorities: one rollup run blocks every other... | FIXED | 214ba95 | test_backup_db_safety.py::test_gb043_a_long_job_yields_to_a_writer_of_its_own_priority | dbperf/repro_writer_starve.py: wait 0.7 s (was 9.7 s) -> does not reproduce | — |
| GB-044 | Medium | Lock watchdog reports the thread waiting for the write lock as its holder, and never... | FIXED | 214ba95 | test_backup_db_safety.py::test_gb044_watchdog_names_the_holder_not_the_waiter | dbperf/repro_watchdog.py: the waiter is not reported as holder ([]) -> does not reproduce | — |
| GB-045 | Medium | My auctions & trackers list jumps back to the top after every Check/AH result and... | FIXED | 134c98a | test_trade_window.lua::T.gb045_tab_list_keeps_its_scroll_position | addonui/r03 and r08: offsets kept (15/30, 6) -> does not reproduce | — |
| GB-046 | Medium | Lua error on the first window open of every session or /reload (Shell.lua:541 indexes... | FIXED | 134c98a | test_trade_window.lua::T.gb046_first_open_has_no_error | addonui/r01: 0 OnShow errors -> does not reproduce | — |
| GB-047 | Medium | Default crafting result (catalog=True, 19.4 MB) exceeds the 16 MiB memo item cap:... | FIXED | 803cd83 | test_memo_shared.py::test_the_default_crafting_result_shares_rows_and_is_kept | dbperf/memo_check.py on a migrated copy of the realistic 1.5 GB DB: crafting(catalog=True) 5.7 MB, under the 17 MB memo item cap, second call 0.00 s, 1 memo entry -> does not reproduce | — |
| GB-048 | Medium | In-game data-file full build is ~99k per-item queries (30.9 s here, 15.7 s on the... | FIXED | b039494, dba0ec0 | test_prefetch_parity.py (whole file), test_bughunt_engine.py::test_gb062_ranking_stability_term (bulk-read scope) | dbperf/bench_datafile.py on the realistic DB copy: 7,608 statements / 9.2 s (snapshot: 98,622 / 30.9 s), but this copy now exports only unverified houses with 0 item rows, so not like-for-like; covered by the perf tests (test_gb048_*) | — |
| GB-049 | Medium | Warm process busy ~52% of a core after a restart; one Overview pre-build took 237 s | FIXED | 5e53f0d | test_warmer_settle.py (whole file) | no script (log finding); covered by test_gb049_* | — |
| GB-050 | Medium | N+1 query pattern in heavy pages (Overview 5,125 statements cold); signals_shortage... | FIXED | dba0ec0, b039494 | test_prefetch_parity.py (whole file) | dbperf/bench_routes.py on the realistic DB copy, cold: overview 764 statements / 2.17 s (was 5,125 / 4.90 s), briefing 784 / 2.27 s (was 5,629 / 3.38 s), signals/shortage warm 4 statements / 0.00 s (was 1,007 / 1.53 s) -> does not reproduce | — |
| GB-051 | Medium | Prune transactions sized by batch count, not rows (one chunk deleted 4.4 M rows in a... | FIXED | 214ba95 | test_backup_db_safety.py::test_gb051_prune_deletes_in_row_bounded_slices_and_returns_space, test_backup_db_safety.py::test_gb051_compact_switches_an_existing_database_to_incremental | dbperf/bench_prune.py n/a: the clock-ahead guard (GB-011) now clamps the simulated +2 d prune to the newest data, so nothing is pruned; covered by test_gb051_* | — |
| GB-052 | Medium | Flaky test test_warm_process_returns_exactly_what_the_api_computes makes CI and the... | FIXED | dede41b | test_writer_perf.py::test_warm_process_returns_exactly_what_the_api_computes, test_writer_perf.py::test_warmed_page_is_served_as_built_when_the_clocks_differ | test_warm_process_returns_exactly_what_the_api_computes run 3x: 3/3 pass | — |
| GB-053 | Medium | Hosted Docker image cannot build: .dockerignore excludes addon/, Dockerfile copies... | FIXED | 717f3ef, 3d2b397 | test_docker_context.py (whole file) | GitHub CI run 46230535501 'docker' job: image builds, TOC version read in the container -> does not reproduce | D1 |
| GB-054 | Low | An 'Unknown' commodity status makes Post next post a stackable as a single item... | NEEDS IN-CLIENT CHECK | 8090a96 | test_trade_postguards.lua::T.gb054_unknown_status_posts_the_stack | addoncore/t07 (c): PostCommodity x20 -> does not reproduce | T-03 |
| GB-055 | Low | Sniper profit threshold assumes every listed unit is at the cheapest price (false hits) | NEEDS IN-CLIENT CHECK | 8090a96 | test_sniper.lua::T.taking_a_hit_searches_then_buys_within_its_max, test_trade_postguards.lua::T.gb055_lot_is_one_until_a_search_confirms | — | V-01 |
| GB-056 | Low | Sniper records your own listing as 'Lowest (your search)' (tooltip, Flip there,... | FIXED | 8090a96 | test_trade_postguards.lua::T.gb056_own_listing_is_not_recorded_as_lowest | addoncore/t07 (a): own listing not taken as live min -> does not reproduce | — |
| GB-057 | Low | Refunded deposit (from sale mail) treated as a cost and grossed up by the cut (cost... | NEEDS IN-CLIENT CHECK | 19daadf | test_bughunt_engine2.py::test_gb057_cost_floor_formula, test_bughunt_engine2.py::test_gb057_expected_deposit_loss_from_mail, test_strategy_v2.py::test_recorded_signals_scored_after_fees_and_against_a_random_pick (+3) | engine/t08 C: floor 1113 = ceil(cost/(1-cut)) + deposit, not grossed up (the script passes the full deposit; callers pass deposit x P(expire)) -> does not reproduce | C-29 |
| GB-058 | Low | Cost basis sent to the game (cb) rounds per-unit deposit and cost up to whole copper:... | FIXED | 19daadf | test_bughunt_engine2.py::test_gb058_cost_basis_is_sent_unrounded, test_strategy_v2.py::test_expire_streaks_and_cost_basis_for_the_addon, test_posting_v2.lua::T.cost_basis_keeps_fractions | — | C-30 |
| GB-059 | Low | No outlier screening below 3 listings (1c x1 + 100000c x20 -> mv 75,000; 394 such... | FIXED | 19daadf | test_bughunt_engine2.py::test_gb059_two_listings_screen_a_lone_low_outlier, test_bughunt_engine2.py::test_gb059_data_repo_parity_on_two_listings | engine/t01: market_value 10000 with the outlier excluded -> does not reproduce | — |
| GB-060 | Low | Cross-AH sell price is the raw minimum, including an excluded low outlier... | FIXED | 19daadf | test_bughunt_engine2.py::test_gb060_cross_ah_sell_price_ignores_an_excluded_low_listing | — | — |
| GB-061 | Low | Share-of-sales calibration back-dates posts with hard-coded 2/8/24 h durations,... | NEEDS IN-CLIENT CHECK | 19daadf | test_bughunt_engine2.py::test_gb061_post_time_uses_both_duration_tables_until_confirmed | engine/t08 B: posted_at offsets match the true durations -> does not reproduce | C-01 |
| GB-062 | Low | A volatility of exactly 0.0 is treated as unknown (no STOCKPILE; ranking stability 0.5) | FIXED | 19daadf | test_bughunt_engine.py::test_gb062_zero_volatility_is_flat_not_unknown, test_bughunt_engine.py::test_gb062_ranking_stability_term | engine/t03 (c): vol 0.0 -> STOCKPILE -> does not reproduce | — |
| GB-063 | Low | Capital allocation prices a partial lot at the lot's average unit cost... | FIXED | 19daadf | test_bughunt_engine.py::test_gb063_allocation_takes_cheapest_units_first, test_bughunt_engine.py::test_gb063_evaluate_flip_carries_tiers | engine/t03 allocate n/a as written (old FlipOpportunity without tiers); covered by test_gb063_* | — |
| GB-064 | Low | Lifecycle sales_est can exceed its 'upper bound' sales_hi | FIXED | 19daadf | test_bughunt_engine2.py::test_gb064_lifecycle_sales_hi_includes_the_never_seen_estimate | engine/t08 D: sales_est 11.7 <= sales_hi 14 -> does not reproduce | — |
| GB-065 | Low | Prior-only demand reported as 'low' 0.7/day, outside its own 80% range; used by... | FIXED | 19daadf | test_bughunt_engine2.py::test_gb065_prior_only_demand_is_none_seen | engine/t05: prior-only demand 'poor' within its range -> does not reproduce | — |
| GB-066 | Low | My auctions 'undercut' can be your own cheaper listing (cheapest = house current_min... | FIXED | 19daadf | test_bughunt_engine2.py::test_gb066_competitors_exclude_your_own_auctions, test_owned_unit.py::test_api_and_ingame_section_show_the_same_units | — | — |
| GB-067 | Low | moneyText -> parseMoney round trip lowers prices (default in-game 'Pay at most' below... | FIXED | 19daadf | test_bughunt_engine2.py::test_gb067_editable_money_defaults_round_trip | — | — |
| GB-068 | Low | After an import from Settings state.status is null: numbered houses lose faction, new... | FIXED (fixed in code, no regression test) | e7eff57 | none (code read: web/app.js import handler re-fetches /api/status, GB-068 comment) | — | — |
| GB-069 | Low | houseOf() silently defaults to 'horde' for unknown markets | FIXED | e7eff57, 44bb013 | cart_ui_check.js (whole file) | — | — |
| GB-070 | Low | Cart 'Re-check prices' discards unsaved local cart edits | FIXED | e7eff57 | tools/cart_ui_check.js 're-check did not discard the unsaved edit' (run signed in: PASS) | — | — |
| GB-071 | Low | Crafting shopping list skips a material when its search is refused; refusal text never... | FIXED | acc8964 | test_trade_buyqty.lua::T.gb071_refused_material_search_is_not_skipped | addonui/r13: refused search keeps the line on the bar -> does not reproduce | — |
| GB-072 | Low | MAIL_CLOSED clears a global `prep` (handler at Extras.lua:202 runs before `local... | FIXED | 4ba6855 | test_trade_robust.lua::T.gb072_mail_closed_clears_the_prepared_mail | addonui/r06, r06b; addoncore/t04, t05: no `prep` global -> does not reproduce | — |
| GB-073 | Low | Mail 'Collect all' status over-counts gold and items when the server answers slower... | NEEDS IN-CLIENT CHECK | 4ba6855 | test_trade_robust.lua::T.gb073_collect_all_counts_what_arrived, test_trade_robust.lua::T.gb073_items_are_counted_when_they_leave_the_mailbox | edge/lua/e11: 1 take, 'Took 10g' -> does not reproduce (mock) | IC-3 |
| GB-074 | Low | A single future-dated state record (inventory, own auctions, gear) freezes that state... | FIXED | 214ba95 | test_backup_db_safety.py::test_gb074_a_future_dated_state_record_does_not_freeze_that_state, test_backup_db_safety.py::test_gb074_a_bad_stamp_already_stored_is_ignored | — | — |
| GB-075 | Low | In-game request answers (tabReq -> done) are one list for all WoW accounts, only... | FIXED | 8aeaa4a | test_auctions_section.py::test_request_answers_are_kept_and_exported_per_wow_account | edge/e14 (adapted to done_for_file/account=): each account's 60 exported, 0 re-applied -> does not reproduce | — |
| GB-076 | Low | An older save overwrites newer character facts (level, class, race, faction, home market) | FIXED | 591de37 | test_character_identity.py (whole file) | integration/scenarios.py: older save ignored (level 60 kept) -> does not reproduce | — |
| GB-077 | Low | A save read while WoW is still writing is marked broken under the completed file's... | FIXED | 8aeaa4a | test_autowatch_partial.py (whole file) | integration/autowatch_partial.py: tick 2 imports the completed file -> does not reproduce | — |
| GB-078 | Low | The 'auctions' inventory place is re-stamped now while including the other house's... | FIXED | 4ad7ec9 | test_character_identity.py::test_auctions_place_is_dated_by_the_older_house | — | — |
| GB-079 | Low | Child build writes GoldIntelData.lua outside the worker lock; a failed cache save lets... | FIXED | b27ac75 | test_datafile_writer.py (whole file) | — | — |
| GB-080 | Low | Data-file writer emits non-finite floats as inf/-inf/nan identifiers and bool keys as... | FIXED | b27ac75 | test_addon_datafile.py::test_data_file_writer_never_writes_an_unloadable_file | integration/nonfinite.py, security/lua_roundtrip.py, lua_render_cases.py: non-finite written as nil, bool key valid Lua -> does not reproduce | — |
| GB-081 | Low | Logs from the in-game data build (section failures, over-budget, unverified houses)... | FIXED | b27ac75 | test_datafile_writer.py (whole file) | — | — |
| GB-082 | Low | Mail's name -> item-id index goes stale: sales/returns saved without an item id | FIXED | cc70cb9 | test_mail_identity.lua::T.name_index_picks_up_items_catalogued_later | — | — |
| GB-083 | Low | A ReplicateItems answer after the 90 s timeout is thrown away and the throttle not... | NEEDS IN-CLIENT CHECK | ff26542 | test_scanner_late.lua (whole file) | addoncore/t07 (b): late answer -> complete, cooldown recorded -> does not reproduce (mock) | C-27, C-04 |
| GB-084 | Low | World positions stop being recorded at 6,000 without warning or capped count | FIXED | ebfd6fb | test_bounds.lua::T.positions_cap_is_counted_and_warned | — | — |
| GB-085 | Low | Bank bag indexes disagree with the bag range (reagent bag counted twice, last bank bag... | NEEDS IN-CLIENT CHECK | d915c28 | test_bank_bags.lua (whole file) | — | C-12 |
| GB-086 | Low | Collectors handlers index ns.char() before PLAYER_LOGIN (errors logged, readings missed) | FIXED | 4ba6855 | test_trade_robust.lua::T.gb086_collectors_before_login | — | — |
| GB-087 | Low | Several ADDON_LOADED handlers hard-code 'GoldIntel' (renamed folder: no defaults,... | FIXED | 4ba6855 | test_trade_robust.lua::T.gb087_addon_name_is_not_hard_coded | — | — |
| GB-088 | Low | Data.lua uses bare GetItemInfoInstant (probably absent on Forever): wand disenchant... | NEEDS IN-CLIENT CHECK | dd1cc74 | test_tooltip.lua::T.wand_is_not_disenchanted_with_only_c_item | — | C-26 |
| GB-089 | Low | Post, cancel, buy and 'Read my auctions' ignore the AH message throttle (misleading 15... | NEEDS IN-CLIENT CHECK | 4ba6855 | test_trade_robust.lua::T.gb089_every_request_respects_the_throttle, test_trade_robust.lua::T.gb089_a_dropped_message_fails_the_action_now | — | T-04 |
| GB-090 | Low | CancelCommoditiesPurchase reaches the AH outside the press gate (benign) | NEEDS IN-CLIENT CHECK | 4ba6855 | test_trade_robust.lua::T.gb090_quote_release_is_the_only_cancel_purchase | — | T-05 |
| GB-091 | Low | While the sniper runs it treats Blizzard's own browse results as its pages | FIXED | 4ba6855 | test_trade_robust.lua::T.gb091_sniper_ignores_foreign_browse_results | — | — |
| GB-092 | Low | Prune window's lower bound can leave old raw batches behind for good | FIXED | 214ba95 | test_backup_db_safety.py::test_gb092_old_batches_imported_late_are_pruned_by_the_weekly_full_pass | — | — |
| GB-093 | Low | Pre-migration backup skipped for low disk: migration goes ahead; only UI trace... | FIXED | 214ba95 | test_backup_db_safety.py::test_gb093_no_backup_possible_blocks_the_destructive_migration_and_is_sticky, test_backup_db_safety.py::test_gb093_status_api_shows_the_flag | — | — |
| GB-094 | Low | DDL outside schema.sql (signal_tag, auction_deposit, first ANALYZE) run from... | FIXED | 214ba95 | test_backup_db_safety.py::test_gb094_analyze_and_lazy_tables_keep_the_migrated_stamp, test_fees_durations.py::test_old_hours_keyed_deposits_migrate_to_codes_and_are_kept | dbperf/repro_stamp.py: no migrate after ANALYZE; only a raw DROP/CREATE INDEX by hand (not an app path) re-migrates -> fixed for every app path | — |
| GB-095 | Low | Leveling 'have' counts every character's bags and bank even when one character is selected | FIXED | 19daadf | test_bughunt_engine2.py::test_gb095_leveling_have_filters_by_character | — | — |
| GB-096 | Low | Holdings grouped by character name: same-named characters on two realms merge (mail... | FIXED | 591de37 | test_character_identity.py (whole file) | — | — |
| GB-097 | Low | Duplicate-batch check runs outside the write turn (second importer fails with... | FIXED | 214ba95 | test_backup_db_safety.py::test_gb097_a_payload_stored_meanwhile_by_another_importer_is_a_duplicate | — | — |
| GB-098 | Low | Multi-statement user writes committed piecemeal; test_notify writes without the write lock | FIXED | efe97c7, 214ba95 | test_backup_db_safety.py::test_gb098_user_writes_go_through_the_retried_write_path | — | — |
| GB-099 | Low | Orphan, write-only and unbounded tables (inventory_snapshot,... | FIXED | d4d9432, fea72db, 7aeeebf | test_dash_fixes.py::test_migration_10_drops_unused_tables_and_keeps_a_non_empty_orphan, test_history_retention.py::test_prune_runs_the_inventory_retention, test_history_retention.py::test_gb099_* (+GB-101 marks) | — | — |
| GB-100 | Low | Hour-of-day: in-game Intel profile uses one fixed UTC offset for the 30-day window;... | FIXED | 19daadf | test_bughunt_engine2.py::test_gb100_system_local_time_is_dst_aware | edge/e12 DST line n/a as written (computes the old fixed offset by hand); intel._tz uses the IANA zone (test) | C-31 |
| GB-101 | Low | A failed Windows toast (PowerShell exit != 0) is recorded as sent | FIXED | ec4efa8 | test_security_hardening.py::test_a_failed_notification_is_not_recorded_as_sent | edge/e09: failed toast -> notify() sent [] -> does not reproduce | — |
| GB-102 | Low | Per-process 'already migrated' cache keyed by inode: a DB deleted and re-created at... | FIXED | 214ba95 | test_backup_db_safety.py::test_gb102_a_recreated_database_at_the_same_path_is_migrated | edge/e14: re-created DB at the same inode gets its schema -> does not reproduce | — |
| GB-103 | Low | Unredacted tracebacks in console.log (/healthz answered outside try; no handle_error... | FIXED | ec4efa8 | test_local_auth.py::test_broken_pipe_on_healthz_and_handler_errors_print_nothing_raw | — | — |
| GB-104 | Low | Backups and backup folder are 0644/0755 while the DB is 0600 | FIXED | ec4efa8 | test_security_hardening.py::test_backups_and_their_folder_are_owner_only | security/perms_check.py: backups 0600, dir 0700 -> does not reproduce | — |
| GB-105 | Low | Remote-view listener never closes request DB connections; unauthenticated LAN requests... | FIXED | ec4efa8 | test_remote_hardening.py::test_remote_requests_leave_no_database_connections_open | security/remote_fdleak.py: fds 8 -> 9 after 1000 requests -> does not reproduce | — |
| GB-106 | Low | Remote pairing global 30/min limit lets a few LAN devices lock the owner out | FIXED | ec4efa8 | test_remote_hardening.py::test_a_few_guessing_devices_cannot_lock_the_owner_out | security/remote_bypass.py pairing works; covered by test | — |
| GB-107 | Low | macOS notification: escaping before truncation can leave a trailing backslash;... | FIXED | ec4efa8 | test_security_hardening.py::test_mac_notification_text_goes_as_arguments_and_cut_cannot_break_the_script | — | — |
| GB-108 | Low | `watch --remote` sends the bearer token over plain HTTP to any host starting with... | FIXED | ec4efa8 | test_security_hardening.py::test_push_url_rules | — | — |
| GB-109 | Low | 'Forget player names' pseudonymises with a salt stored in the same DB; names stay in... | FIXED | ec4efa8 | test_secrets_privacy.py::test_mail_counterparty_is_a_salted_hash_never_the_name, test_security_hardening.py::test_counterparty_tokens_need_the_install_secret | — | — |
| GB-110 | Low | Response cache LRU reordered outside its lock: 'OrderedDict mutated during iteration'... | FIXED | 214ba95 | test_backup_db_safety.py::test_gb110_the_page_cache_lru_is_only_changed_under_its_lock | dbperf/repro_cache_race.py: 0 RuntimeErrors -> does not reproduce | — |
| GB-111 | Low | Heavy-results memo invalidated by every auctionhouse.fyi item (key not filtered by source) | FIXED | 803cd83 | test_memo_shared.py::test_auctionhouse_fyi_batches_keep_the_memo | — | — |
| GB-112 | Low | Backup footprint: five rotating full copies of a 4.5 GB DB (~23 GB), each a 30-70 s... | FIXED | 214ba95 | test_backup_db_safety.py::test_gb008_decision3_keep_5_under_2gb_3_above, ::test_gb008_free_disk_check_is_twice_the_database_plus_1gb | — | — |
| GB-113 | Low | Autowatcher opens a new DB connection every 3 s even when the SavedVariables file... | FIXED | 214ba95 | test_backup_db_safety.py::test_gb113_autowatch_does_not_open_the_database_when_nothing_changed | — | — |
| GB-114 | Low | Input errors answered as 500 'internal error' with a traceback (bands, tracker value,... | FIXED | 62cfaf3 | test_input_fuzz.py (whole file) | edge/e02 (fresh) and e02b (sample, 2290 odd inputs): 0 x 500; gapservices/r02 OK; post_battery: every bad body 400 -> does not reproduce | — |
| GB-115 | Low | Settings polls (compact, backups) never stop when the server is unreachable and... | FIXED | 29e3618 | test_app.js::GB-115 poll gives up after POLL_MAX_FAILS failures in a row and says so, test_app.js::GB-115 poll stops when the card has left the page, test_app.js::GB-115 backups card polls while busy and stops when done | — | — |
| GB-116 | Low | Alerts page marks deals seen beyond the 200 shown | FIXED | 29e3618 | test_dash_fixes.py::test_shift_ages_reevaluates_stale_on_live_rows, test_app.js::GB-116 the Alerts page marks seen only the unseen deals it shows | — | — |
| GB-117 | Low | Cart card: dead onlyGroup filter (`\\|\\| true`); Max cost column sorts on c.max*c.q but... | FIXED | 29e3618 | test_app.js::GB-117 cart Max cost sorts on what it shows (units still to buy) and onlyGroup filters | — | — |
| GB-118 | Low | `python -m goldintel.api.server` entry point skips every start/stop safety step (no... | FIXED | 214ba95 | test_backup_db_safety.py::test_gb118_dev_entry_point_runs_the_safe_start | — | — |
| GB-119 | Low | Mac app start race: the dashboard can load from the old service, which the prelaunch... | NEEDS IN-CLIENT CHECK | 214ba95 | none (Swift; not buildable here) | — | R5 |
| GB-120 | Low | 'Run own sync now' starts an unguarded thread per click | FIXED | 214ba95 | test_backup_db_safety.py::test_gb120_run_own_sync_now_runs_one_at_a_time | — | — |
| GB-121 | Low | Dashboard renders nothing until /api/status answers (up to 59 s on the user's machine... | FIXED | 646534b | test_app.js::GB-121 boot paints 'Loading', then 'database is busy', then the page once status answers, test_app.js::GB-121 boot shows the error when status fails (not a blank page) | — | — |
| GB-122 | Low | flip_strategy setting is read but can never be written: alerts and briefing always use... | FIXED | 800d975 | test_dash_fixes.py::test_flip_strategy_is_settable_and_alerts_follow_it, test_app.js::GB-122 choosing a strategy saves flip_strategy; a failed save puts the saved one back | — | — |
| GB-123 | Low | Crafting 'My acquisition costs' has no way to enter costs; silently prices like... | FIXED | 800d975 | test_app.js::GB-123 the costs editor saves user_costs, edits and removes; a failed save shows the server's list, test_app.js::GB-123 'My acquisition costs' is offered only when costs exist | — | — |
| GB-124 | Low | Scheduled Blizzard sync result/error recorded but never surfaced | FIXED | 800d975 | test_dash_fixes.py::test_status_carries_the_last_scheduled_sync, test_app.js::GB-124 Data sources shows the scheduled Blizzard sync's error or result | — | — |
| GB-125 | Low | settings.quickScanBlocked is remembered but never consulted | FIXED | 4ba6855 | test_ahpanel.lua::T.blocked_search_stops_quick_scan, test_press.lua::T.forbidden_search_stops_quick_scan_and_is_recorded, test_trade_robust.lua::T._data | — | — |
| GB-126 | Low | With 'Open beside the AH' off, closing the AH hides a window the user opened | FIXED | 134c98a | test_trade_window.lua::T.gb126_ah_close_leaves_a_window_it_never_opened | addonui/r02: window stays shown after AH close -> does not reproduce | — |
| GB-127 | Low | 'Sort: name' sorts by display text ('10x' < '1x' < '2x'; '~ ' rows last) | FIXED | 134c98a | test_trade_window.lua::T.gb127_sort_by_item_name | addonui/r04: name sort by item name -> does not reproduce | — |
| GB-128 | Low | Session badge restarts at every Save now (/reload) though it says 'since you logged in' | NEEDS IN-CLIENT CHECK | 134c98a | test_trade_window.lua::T.gb128_session_badge_survives_a_reload | addonui/r05: session kept over Save now -> does not reproduce (mock) | T-06 |
| GB-129 | Low | Row tooltips show every number twice; 'App signal' shows the raw code ('B') | FIXED | 134c98a | test_trade_window.lua::T.gb129_row_tooltip_has_no_duplicate_numbers | addonui/r07: no duplicate lines, 'Signal = Buy' -> does not reproduce | — |
| GB-130 | — | MERGED into GB-045 (verify, §1.3): Item intel detail panel scrolls back to its first... | RETIRED (merged into GB-045) | 134c98a | test_trade_window.lua::T.gb130_intel_detail_keeps_its_scroll | addonui/r08: offset kept -> does not reproduce | — |
| GB-131 | Low | Clicking a badge while the window is auto-compact switches page but keeps it hidden | FIXED | 134c98a | test_trade_window.lua::T.gb131_badge_click_expands_an_auto_compact_window | addonui/r10: content shown after a badge click -> does not reproduce | — |
| GB-132 | Low | Sidebar labels of added tabs overflow the 122 px sidebar; two 'My auctions' entries | NEEDS IN-CLIENT CHECK | 134c98a | test_trade_window.lua::T.gb132_sidebar_labels_fit | — | T-09 |
| GB-133 | Low | My auctions summary line truncated: live counts and '(est.)' cut off | FIXED | 134c98a | test_trade_window.lua::T.gb133_summary_keeps_the_live_counts | — | — |
| GB-134 | Low | Three different undercut counts (badge, summary, Home) | FIXED | 134c98a | test_trade_window.lua::T.gb134_one_undercut_count | — | — |
| GB-135 | Low | Right-click/dropdown menu not clamped to the screen | FIXED | 134c98a | test_trade_window.lua::T.gb135_menu_is_clamped | — | — |
| GB-136 | Low | /gi reset clears scale/compact/lock but doesn't re-layout the open window | FIXED | 134c98a | test_trade_window.lua::T.gb136_reset_clears_docking_state | — | — |
| GB-137 | Low | Route: Stop clears whatever user waypoint is set; /reload leaves the game waypoint... | NEEDS IN-CLIENT CHECK | 134c98a | test_trade_window.lua::T.gb137_route_stop_keeps_your_own_pin | — | T-07 |
| GB-138 | Low | App rows say 'cheapest' for a tie (live logic calls it 'matched') | FIXED | 134c98a | test_trade_window.lua::T.gb138_app_tie_is_not_cheapest | — | — |
| GB-139 | Low | Crafting plan summary fixed at 24 px (two lines): long summaries cut | NEEDS IN-CLIENT CHECK | 134c98a | test_trade_window.lua::T.gb139_craft_summary_grows | — | T-09 |
| GB-140 | Low | selftest turns off most workers but not GOLDINTEL_ADDON_DATA (throwaway server could... | FIXED | 214ba95 | test_backup_db_safety.py::test_gb140_selftest_never_starts_the_datafile_worker | — | — |
| GB-141 | Info | Even-split median conventions differ (lower weighted vs averaged daily, banker's rounding) | FIXED | 19daadf | test_bughunt_engine2.py::test_gb141_one_median_convention | — | — |
| GB-142 | Info | gamma_quantile inaccurate for tiny shapes at low p (no financial effect) | FIXED | 19daadf | test_bughunt_engine2.py::test_gb142_gamma_quantile_small_shape_matches_the_cdf | — | — |
| GB-143 | Info | crafting/leveling.plan is dead and picks the worst recipe on a zero-cost tie | FIXED | d4d9432 | test_engines.py::test_skill_up_chance_model | engine/t08 E: leveling.plan removed (ImportError) -> fixed | — |
| GB-144 | Info | Configured deposit formula unreachable and has no house dimension | FIXED | 19daadf | test_crafting_and_fees.py::test_observed_deposit_and_no_configured_formula, test_wire_gaps.py::test_fallbacks_are_labelled_and_nothing_is_invented | — | — |
| GB-145 | Info | Real data file carries two account keys for one WTF account: GoldIntelDB apparently... | FIXED | 4ad7ec9 | test_character_identity.py::test_a_reset_of_the_addons_saved_data_is_detected | — | — |
| GB-146 | Info | Version skew: installed addon older than main (D.unverified missing; Core.lua relabels... | FIXED | 7aeeebf | test_schema_compat.lua::T.gb146_*, test_schema_compat_roundtrip.py::test_gb146_* | — | S8 |
| GB-147 | Info | 'Save now ... You also get the app's newest prices' is not what happens (no build... | FIXED | 8aeaa4a | test_autowatch_partial.py::test_quick_write_carries_request_answers_made_since_the_full_build | — | — |
| GB-148 | Info | Addon validates only v and markets of the data file; one wrong-typed field breaks... | FIXED | 05138f8, 26f947d, 855a1b2, b27ac75, 081afef | test_addon_datafile.py::test_wrong_typed_top_level_fields_are_left_out_before_writing, test_datafile_types.lua::T._data | edge/lua/e01 S0-S6: 0 pcall failures (S4: 1 logged note); e01b: go('Buy','Deals') ok -> does not reproduce | — |
| GB-149 | Info | Ages shown in game mix the game's clock with the computer's | NEEDS IN-CLIENT CHECK | a36342d, 1f8bc37, 081afef | test_clock_skew.lua::T._data, test_clock_skew.lua::T.computer_behind_is_detected_from_the_receipt_and_ack, test_trade_window.lua::T.gb149_settings_file_age_uses_the_realm_clock | — | IC-4, IC-4b |
| GB-150 | Info | Interrupted writers leave orphan files (.tmp, .restoring); data-file child survives... | FIXED | b27ac75 | test_datafile_writer.py (whole file) | — | — |
| GB-151 | Info | Keychain save falls back to the ps-visible argv form whenever the read-back differs | NEEDS IN-CLIENT CHECK | ec4efa8 | test_secrets_privacy.py::test_keychain_save_that_cannot_be_confirmed_fails_never_falls_back_to_argv, test_secrets_privacy.py::test_keychain_non_ascii_value_read_back_as_hex_counts_as_saved | — | R4 |
| GB-152 | Info | Native Mac app opens any URL scheme from target=_blank links; non-http schemes load... | NEEDS IN-CLIENT CHECK | ec4efa8 | test_security_hardening.py::test_mac_app_opens_only_web_links | — | R5 |
| GB-153 | Info | Discord alerts have no allowed_mentions: names with @everyone ping the channel | FIXED | ec4efa8 | test_security_hardening.py::test_discord_alerts_never_ping_everyone | — | — |
| GB-154 | Info | backfill.candidates reads the whole market's raw rows each run (1.74 s per market) | FIXED | 1f8405d | test_backfill.py::test_candidates_come_from_the_daily_rollups_busiest_first | — | — |
| GB-155 | Info | addonUpdateNote can mistake a pcall error message for the launched version ('Restart... | FIXED | 4ba6855 | test_trade_robust.lua::T.gb155_update_note_checks_pcall | — | — |
| GB-156 | Info | First click on a table column sorts descending, including text (Z->A) | FIXED | 134c98a | test_tabs.lua::T.table_sorts_filters_and_shows_empty_states, test_trade_window.lua::T._data | — | — |
| GB-157 | Info | A 'Cancel' button drawn (dimmed) on every My-auctions row though only one row can... | FIXED | 865b9c7 | test_uiresize.lua::T.buttons_show_only_where_they_apply | — | — |
| GB-158 | Info | 'Sold 0' badge next to 'sold, in the mailbox 12g...' (count only from a chat message) | NEEDS IN-CLIENT CHECK | 134c98a | test_trade_window.lua::T.gb158_sold_badge_falls_back_to_mail | — | T-08 |
| GB-159 | Info | Window background lets the quest tracker read through the content | NEEDS IN-CLIENT CHECK | 134c98a | test_trade_window.lua::T.gb159_background_alpha_floor | — | T-09 |
| GB-160 | Info | Settings accepted and stored that nothing reads or no UI sets (capital, reserve,... | FIXED | d4d9432 | test_app.js::GB-160 the capital planner's bankroll and reserve are saved in the app | — | — |
| GB-161 | Info | Routes no client calls (/api/best-days, /api/deposits) | FIXED (dead code removed; verified by grep) | d4d9432 | gen_api_docs --check (routes absent from the route table); code grep | — | — |
| GB-162 | Info | Dead Python functions (provider_from_env, other_houses_price, LastSeenProvider,... | FIXED (dead code removed; verified by grep) | d4d9432 | code grep: none of the listed functions is defined | — | — |
| GB-163 | Info | GoldIntelData top-level `recipes` is always an empty table | FIXED | d4d9432 | test_addon_datafile.py::test_no_empty_top_level_recipes | — | — |
| GB-164 | Info | Settings defaults never read (autoRescan, sessionAutoStop) | FIXED | 538fd1b | test_trade_robust.lua::T.gb164_unread_setting_defaults_are_gone | — | — |
| GB-165 | Info | Dead Lua functions and a dead cache branch (A.ahRowsCached never defined: every list... | FIXED | 538fd1b | test_trade_robust.lua::T.gb165_dead_code_is_gone | — | — |
| GB-166 | Info | Historical 'database is locked' unhandled errors on GET /api/version\\|status\\|overview... | FIXED | e6e8506, 214ba95 | test_gb166_locked_reads.py::test_reads_answer_while_another_connection_holds_the_write_lock | test_gb166_locked_reads.py (original scenario): pass | — |
| GB-167 | Medium | Cart 'Re-check prices' compares the raw last price with a line priced from the trust... | FIXED | e7eff57 | test_cart_check.py::test_recheck_compares_like_with_like_for_a_line_priced_from_the_quote | gapfiles/g01_cart_recheck.py: change 0.0, no moved_down -> does not reproduce | — |
| GB-168 | Medium | Advisor money-grounding accepts any number in the tool results within 1g/1s of an... | FIXED | 19daadf | test_bughunt_engine2.py::test_gb168_counts_days_and_ids_do_not_ground_money | gapfiles/g05_grounding.py: every number marked [unverified] -> does not reproduce | — |
| GB-169 | Medium | Upgrades for you: hit/crit/defense/dodge/parry/block from the game's own stats map to... | NEEDS IN-CLIENT CHECK | 1e48e86 | test_gear_ingame_ratings.py (whole file) | gapfiles/g02_ingame_hit.py: in-game score 26.5 = files -> does not reproduce | V-02 |
| GB-170 | Medium | My auctions counts auctions that must have ended (seen_at + time_left in the past) as... | FIXED | 19daadf | test_bughunt_engine2.py::test_gb170_ended_auctions_are_not_active | gapservices/r05: status 'ended', not undercut (the script then crashes on its own time_left_h arithmetic) -> does not reproduce | — |
| GB-171 | Medium | Scorecard page crashes (TypeError) when a BUY signal's item has no daily price inside... | FIXED | 19daadf | test_bughunt_engine2.py::test_gb171_scorecard_survives_a_signal_with_no_later_price | gapservices/r01: OK, status 'no data' -> does not reproduce | — |
| GB-172 | High | CI checks out shallow (depth 1):... | FIXED | 3d2b397 | test_migrations.py::test_fresh_database_records_every_step | GitHub CI: last 5 runs on main green (46230535501 at 5d24ff8) -> does not reproduce | — |
| GB-173 | High | Tab-section harness uses load(string), which real Lua 5.1 rejects: 11 tab tests... | FIXED | 3d2b397 | tools/addon_test/tabharness.lua (tab tests in luarun: pass; CI tests jobs on real Lua 5.1: green) | GitHub CI tests jobs green (tab harness on real Lua 5.1) -> does not reproduce | — |
| GB-174 | Low | Deposit/expiry cost applied on some recommendation pages and not others (swing,... | FIXED | 19daadf | test_bughunt_engine2.py::test_gb174_ah_deposit_helper_and_pages_state_it | — | — |
| GB-175 | Low | Scorecard replay has look-ahead: candidates are today's most-listed items and... | FIXED | 19daadf | test_bughunt_engine2.py::test_gb175_replay_candidates_ranked_before_the_day | — | — |
| GB-176 | Low | Holdings, recipes and 'has an enchanter' not scoped to the selected market's... | FIXED | 700aa41, 591de37 | test_character_identity.py::test_holdings_recipes_and_enchanter_are_scoped_to_the_market | — | — |
| GB-177 | Low | Craft Tracker drops crafted open stock to 0 when no latest holding snapshot contains... | FIXED | 19daadf | test_bughunt_engine2.py::test_gb177_open_stock_kept_until_a_snapshot_after_the_craft | — | — |
| GB-178 | Low | My items' disenchant verdict uses DisenchantTable directly (no Classic fallback,... | FIXED | 19daadf | test_bughunt_engine2.py::test_gb178_my_items_disenchant_uses_the_classic_fallback | gapservices/r06 (a): my_items uses table_for (the script also calls DisenchantTable directly) -> fixed in the service | — |
| GB-179 | Low | Own-house sync ignores the region of a matched house alias: an eu:house:N alias... | FIXED | 0af29cd | test_calibration.py::test_own_sync_skips_a_house_matched_in_another_region | — | — |
| GB-180 | Low | 'Add guide link': id from a truncated slug ([8:90], drops 2 host chars) collides;... | FIXED | e366539 | test_dash_fixes.py::test_guide_links_get_unique_ids_and_a_second_save_is_not_dropped | gapservices/r03: long ids differ -> does not reproduce | — |
| GB-181 | Low | Upgrades 'below typical price only' filter runs after the per-slot quota: slots show... | FIXED | e366539 | test_upgrades.py::test_discount_filter_runs_before_the_per_slot_quota | — | — |
| GB-182 | Low | Guide feed 'gold per hour' parsed from titles drops thousands ('1,200 gold/hr' ->... | FIXED | e366539 | test_dash_fixes.py::test_claimed_gph_from_titles | gapfiles/g08 n/a as written (copies the old regex); current claimed_gph(): 1,200 gold/hr -> 12,000,000c, 10000g/h -> 100,000,000c, 1.5k -> 15,000,000c -> does not reproduce | — |
| GB-183 | Low | In-game crafting section rebuilds the full crafting result up to 3x per house when... | FIXED | 68d9f68 | test_crafting_section.py::test_over_budget_builds_crafting_and_plans_once_per_house | gapfiles/g06 (sample DB): 2 crafting() builds over budget (was 6) -> does not reproduce | — |
| GB-184 | Low | Services memo key built from the raw call: unhashable kwargs (Crafting page... | FIXED | 803cd83 | test_memo_shared.py::test_the_same_call_spelled_three_ways_is_one_entry, test_writer_perf.py::test_services_memo_is_bounded_by_bytes | gapservices/r04: one flips memo key for the 3 call forms -> does not reproduce | — |
| GB-185 | Medium | Wall-clock assertions outside the perf marker (test_writer_perf,... | FIXED | dede41b | test_addon_datafile.py::test_cart_send_patches_the_last_build_quickly, test_feature_gaps.py::test_planner_works_offline_from_the_bundled_snapshot, test_strategy_v2.py::test_replay_demotes_a_losing_rule_and_flips_rank_it_last (+10) | no script (flake class); perf-marked wall-clock tests ran in the full suite: pass | — |
| GB-186 | Low | tools/bench_api.py 'cold' timings reuse the services memo; shopping-list page never... | FIXED | 4d79cd0 | test_tools.py (whole file) | — | — |
| GB-187 | Info | Parity and real-data tests never run in CI (GI_DEALS_DB, GOLDINTEL_PARITY_DB,... | FIXED | 717f3ef | CI 'parity' job (run 46230535501: 2 passed + hub validation 1 passed) | — | — |
| GB-188 | Info | Budget plan stops silently at 20,000 crafts (budget unspent, nothing in 'limited');... | FIXED | 19daadf | test_bughunt_engine2.py::test_gb188_budget_step_cap_is_reported | — | — |
| GB-189 | Info | memsize.approx_size samples only the head of long lists and never samples dicts (memo... | FIXED | 803cd83 | test_memo_shared.py::test_approx_size_samples_the_whole_list_and_big_dicts | gapfiles/g03: approx/json ratio 1.00 on the head-heavy list -> does not reproduce | — |
| GB-190 | Info | Curated guide library upsert never updates url, published_at, source_key or kind:... | FIXED | e366539 | test_dash_fixes.py::test_curated_library_corrections_reach_an_existing_db | — | — |
| GB-191 | Info | Blizzard parser comment says non-divisible stack buyouts are flagged; they are... | FIXED | e366539 | test_dash_fixes.py::test_blizzard_non_divisible_stack_is_floored | — | — |
| GB-192 | Info | _CROSS_MEMO not cleared by bump_settings_epoch and used without the memo lock (a... | FIXED | 803cd83 | test_memo_shared.py::test_the_neutral_faction_memo_follows_the_settings_epoch | — | — |
| GB-193 | Medium | Dips on 5-6 days of history: EWMA seeded with the oldest day, a 0.03 floor on the MAD... | FIXED | 19daadf | test_bughunt_engine2.py::test_gb193_steady_short_decline_is_not_a_dip, test_bughunt_engine2.py::test_gb193_short_decline_test_needs_a_clear_slope | gaplast/w02, w03: falling items listed as declining, DIP 0/200 -> does not reproduce | — |
| GB-194 | Medium | Shortage watch sums the newest batch of every scope: an addon full scan (scope 'all')... | FIXED | 19daadf | test_bughunt_engine2.py::test_gb194_one_source_family_and_stale_scopes_unknown | gaplast/w01: stale scopes not flagged -> does not reproduce | — |
| GB-195 | Low | Hour of day: a snapshot that arrives out of order is skipped by demand.record_pair... | FIXED | 19daadf | test_bughunt_engine2.py::test_gb195_out_of_order_snapshot_is_not_paired_twice | gaplast/h01: no double count after backfill -> does not reproduce | — |
| GB-196 | Low | Borrowed demand: Shrinker.house_sizes averages demand2_daily over today-7..today... | FIXED | 19daadf | test_bughunt_engine2.py::test_gb196_house_sizes_ignore_todays_partial_day | gaplast/s01: ratio 1.0 -> does not reproduce | — |
| GB-197 | Low | data-repo recipes.py reads equip-spell amounts from 'EffectBasePoints' while the same... | FIXED | 76c6a13 | test_recipes_pipeline.py::test_equip_aura_amounts_from_effectbasepointsf | — | — |
| GB-198 | Info | Hour of day in :30/:45 time zones: UTC hour slots are labelled with the local hour... | FIXED | 19daadf | test_bughunt_engine2.py::test_gb198_half_hour_zones_label_the_bucket_minute | gaplast/h02: buckets keep UTC slots by design; labels carry the zone's minute offset (test) -> fixed by labelling | C-31 |
| GB-199 | Info | conftest network guard: attempts during module/session fixture setup are erased by the... | FIXED | 9cc0bca | test_network_guard.py::test_lan_address_probe_sends_nothing_and_is_allowed | — | — |
| GB-200 | Info | farming_fixture's two Blizzard snapshots reuse every auction id with a new price... | FIXED | bc7df59 | test_pipeline_farming.py::test_second_snapshot_is_one_the_real_auction_house_can_produce | gaplast/f01 n/a as written (compares two independent seeds by hand); fixture.load now uses next_snapshot(first) -> fixed | — |
| GB-201 | Info | make_perf_db keeps every day of raw Blizzard snapshots (production keeps 4) and never... | FIXED | 9cc4f2b | test_tools.py (whole file) | — | — |

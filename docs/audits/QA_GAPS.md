# Gold Intel: QA gaps

Audited 2026-12-09 at `3870a5f` (0.19.0). What exists is strong: 173 pytest files (1,447 test functions), 83 Lua test
files (510 tests ran), 9 dashboard JS files (111 tests ran), structure guards (import graph, STRICT tables, fee
single source, silent excepts, every route has a case, API docs current), a Playwright smoke job, and a parity job on
a synthetic realistic database. The gaps below are what that net does not catch.

Rule: extend the named existing file where one covers the area; add a file only where none does. Fixtures stay
synthetic and deterministic (`core/tests/conftest.py`; `tools/make_sample_db.py`, `tools/make_perf_db.py`); no
personal data. Finding IDs refer to `GOLD_INTEL_FINDINGS.md`.

## Summary

| ID | Kind | Gap | Extend / add | Finding |
|---|---|---|---|---|
| Q-01 | Unit | Missing value turned into 0 in money paths | add `test_no_silent_zero.py`; extend `test_selling.py`, `test_posting.py`, `test_opportunities.py` | GF-13 |
| Q-02 | Unit | One default share constant | extend `test_fees_durations.py`-style source guard in `test_selling.py` | GF-03 |
| Q-03 | Unit | Deposit basis on every profit row | extend `test_deposits.py`, `test_trust_properties.py` | GF-02 |
| Q-04 | Integration | Flip scan beyond the 400 most-listed items | extend `test_tab_a_flips.py` | GF-01 |
| Q-05 | API contract | Response shapes | add `test_api_shapes.py` + `fixtures/api_shapes.json` | GF-24 |
| Q-06 | API contract | Dashboard tests use the server's real payloads | extend `tools/web_test/load_app.js` | GF-24 |
| Q-07 | API contract | In-game data file sections against a schema | extend `test_ingame_sections.py` | GF-24 |
| Q-08 | Migration | A database written by a newer app | extend `test_migrations.py` | new |
| Q-09 | Migration | Upgrade from a populated database of each released version | extend `test_migrations.py` | C-88 |
| Q-10 | Economic scenario | End-to-end golden scenarios across strategies | extend `test_trust_scenarios.py` | GF-01..05 |
| Q-11 | Economic scenario | Vendor price hotfix | extend `test_vendor_check.py`, `test_crafting_and_fees.py` | GF-12 |
| Q-12 | Economic scenario | Durations other than 2/8/24 h | extend `test_fees_durations.py`, `test_demand_v2.py` | GF-11 |
| Q-13 | Economic scenario | Non-commodity whole-stack cost | extend `test_market_data.py`, `test_cart_check.py` | GF-22 |
| Q-14 | Lua | Real-client behaviours seen in the in-client checks | extend the Lua file named per check | GF-06 |
| Q-15 | Lua | Addon cut table equals `fees.CUT_RATES` | extend `test_fees_durations.py` | GF-26 |
| Q-16 | UI smoke | New columns and bases have a trust badge and a keyboard path | extend `tools/ui_smoke.js`, `tools/web_test/test_desk.js` | roadmap 2.1 |
| Q-17 | UI smoke | Cart flow runs in CI | extend `tools/cart_ui_check.js` + `ci.yml` | checklist T3 |
| Q-18 | Fault injection | Hub outage, partial manifest, stale manifest | extend `test_hub.py`, `test_hub_validation.py` | pipeline |
| Q-19 | Fault injection | Disk full during import and rollup | extend `test_import_atomicity.py` | reliability |
| Q-20 | Fault injection | Kill during a migration | extend `test_db_migrations_17_18.py` | reliability |
| Q-21 | Backup/restore | Restore then import: no duplicate or lost records | extend `test_backup.py` | reliability |
| Q-22 | Backup/restore | Archive restore feeds rollups again | extend `test_db_archive.py` | reliability |
| Q-23 | Performance | Budgets on a real-size database | extend `test_db_perf.py`, the `parity` CI job | GF-08, GF-15 |
| Q-24 | Release | Data repo fetcher equals the app's copy | extend `test_data_repo_parity.py` + `ci.yml` `parity` | GF-09 |
| Q-25 | Release | Python 3.13 and Windows on every pull request | `ci.yml` | GF-16 |
| Q-26 | Release | Docs state the code's numbers | extend `test_docs_current.py` | GF-18 |
| Q-27 | Release | Advisor with a real model | `advisor/eval`, release artefact | GF-21 |
| Q-28 | Release | In-client results recorded | a results table checked for completeness | GF-06 |

## Detail

### Unit
**Q-01 Silent zeros.** Add `core/tests/test_no_silent_zero.py`, modelled on `test_silent_excepts.py`: scan
`core/goldintel` for `or 0` / `or 0.0` on names that are money-typed (`cost`, `deposit`, `profit`, `price`, `unit`,
`gross`, `net`, `copper`) and fail unless the line is in an allow-list with a reason. Behaviour cases: in
`test_selling.py`, `best_post_price(..., cost=None)` returns candidates whose `profit` is `None` (or carries
`cost_unknown`), not revenue; in `test_posting.py`, `cost_floor` with an unknown deposit says so; in
`test_opportunities.py`, a row without `buy_below` has no "≤ 0c" in `plan`.

**Q-02 One share default.** In `core/tests/test_selling.py`: assert `selling.SHARE`, `inventory_health.SHARE`,
`services.opportunities.SHARE` are the same object as, or computed from, `demand.DEFAULT_SHARE`; a regex guard that
no other module assigns `0.25` to a name containing `SHARE`.

**Q-03 Deposit basis.** In `core/tests/test_deposits.py`: for observed, estimated and unknown deposits, a flip row
carries `deposit_basis` and the unknown case's `expected_deposit_loss` is `None`. In `test_trust_properties.py`:
property "profit with a known deposit ≤ profit shown with an unknown one, and the unknown one is flagged".

### Integration
**Q-04 Flip scan.** In `core/tests/test_tab_a_flips.py`: build 401 items; the only profitable flip is the item with
the fewest units listed; assert it is in `flips()["opportunities"]` and that the response's scan summary counts 401.

### API contract
**Q-05 Response shapes.** Add `core/tests/test_api_shapes.py`: for every GET route in `App.routes`, dispatch on the
sample database (reuse `test_routes_all.py`'s fixture and cases) and reduce the JSON to a key → type skeleton (lists
by their first element); compare with `core/tests/fixtures/api_shapes.json`. A removed or retyped key fails; a new
key fails until the fixture is regenerated on purpose (`--update` flag like `tools/mypy_ratchet.py`).

**Q-06 Real payloads in JS tests.** `tools/web_test/load_app.js` `fetchRoutes` takes hand-written JSON. Add a helper
that loads a recorded payload from a fixtures folder produced by the same run as Q-05, and use it in
`tools/web_test/test_desk.js` and `test_app.js` for the Trading Desk and Flipping views: the view renders with no
console error and every row has a trust badge.

**Q-07 Data file schema.** `docs/INGAME_TABS.md` is the prose contract. In `core/tests/test_ingame_sections.py`:
assert each `GoldIntelData.ext.<tab>` section's keys and value types against one table in the test, and that the
Lua side (`tools/addon_test/tabs/`) reads every key the table lists.

### Migration
**Q-08 Newer database, older app.** I found no check for a database whose `schema_migrations` holds a version above
`LATEST_VERSION` (`grep -n "newer\|too new" core/goldintel/db/repository.py`: only an unrelated method). Behaviour is
untested. In `core/tests/test_migrations.py`: insert version `LATEST_VERSION + 1`, open with `SQLiteRepository`;
assert a clear refusal or a read-only start, never a silent write. This matters for the update rollback path
(`update/appupdate.py`: backup → self-test → rollback).

**Q-09 Populated upgrades.** `test_migrations.py` replays every historical `schema.sql` from git; extend it to load
`tools/make_sample_db.py` data at each tagged version's schema, migrate, and compare row counts and three money
totals (ledger net, `price_daily` rows, mail count) before and after.

### Economic scenarios
**Q-10 Golden scenarios.** In `core/tests/test_trust_scenarios.py` (or the opportunity golden file another
workstream is adding, `core/tests/fixtures/opportunity_board_golden.json`): five hand-worked markets, each with the
expected board row to the copper: (a) a thin item with one seller; (b) a crowded commodity with 40 sellers; (c) a
slow item whose expected deposit loss exceeds its margin; (d) a craft with a vendor reagent and a cooldown; (e) a
Neutral ⇄ Faction pair where the 15% cut removes the profit. Each asserts profit, days, confidence and the basis text.

**Q-11 Vendor hotfix.** In `core/tests/test_vendor_check.py`: a vendor buy price last seen 30 days ago with a newer
client reading that differs: the craft's confidence drops and the row is flagged. In `test_crafting_and_fees.py`:
the reagent line carries an age.

**Q-12 Other durations.** In `core/tests/test_fees_durations.py`: with a client table `{1: 2, 2: 4, 3: 24}`,
`durations.hours()` and the expiry model use it. In `test_demand_v2.py`: the same snapshot pair classified under
2/8/24 and 2/4/24 gives different "maybe expired" counts, and the result names its table.

**Q-13 Whole stacks.** In `core/tests/test_market_data.py`: a non-commodity listed 1×20; the cost of 5 units is the
whole stack and says so. In `test_cart_check.py`: the cart line's planned cost matches.

### Lua
**Q-14 Client behaviours.** For each in-client check that fails or shows a variant (`IN_CLIENT_VERIFICATION.md`),
add the observed behaviour to `tools/addon_test/mock_wow.lua` as a switch and a case in the file that owns the
feature: `test_trade_buyqty.lua` (T-01, T-02), `test_ahpanel.lua` (C-24), `test_sniper.lua` (V-01),
`test_trade_postguards.lua` (T-03), `test_fees_durations.lua` (C-01), `test_mail_identity.lua` (S1),
`test_scanner_late.lua` (C-04, C-27).

**Q-15 Cut parity.** `core/tests/test_fees_durations.py` exempts `Data.lua` from its "no other cut constant" scan
(line 84). Add: parse `local CUT = {…}` and `CUT_DEFAULT` from `addon/GoldIntel/Data.lua` and compare with
`fees.kind_cuts()` and `fees.DEFAULT_CUT`.

### UI smoke
**Q-16 New columns.** In `tools/ui_smoke.js`: the board's new columns exist and each row keeps its trust badge. In
`tools/web_test/test_desk.js`: Tab reaches the sort control and Enter sorts.

**Q-17 Cart flow in CI.** `docs/RELEASE_CHECKLIST.md` T3 says `tools/cart_ui_check.js` "stays manual: it has no
sign-in yet". Give it the `AUTH_FILE` sign-in `ui_smoke.js` uses and add it to the `ui-smoke` job.

### Fault injection
**Q-18 Hub faults.** `test_hub.py` has a checksum mismatch case. Add: a manifest listing a snapshot that returns
404 (the rest imports, the status names the gap); a manifest older than the freshness window (status "stale", own
sync takes over: `sources/own_sync.py`); a truncated gzip.

**Q-19 Disk full.** In `core/tests/test_import_atomicity.py`: make the connection raise
`sqlite3.OperationalError("database or disk is full")` in the middle of a scan section and of a rollup; assert the
import transaction rolls back whole, the ack is not written, and the next import succeeds.

**Q-20 Killed migration.** In `core/tests/test_db_migrations_17_18.py`: raise inside step 18 after its first
statement; reopen; assert the step is retried and the pre-migration backup exists.

### Backup and restore
**Q-21 Restore then import.** In `core/tests/test_backup.py`: import file A, back up, import file B, restore,
import B again: mail, ledger and scan counts equal the straight A+B run; the addon ack (`ack_for_addon`) does not
tell the addon to prune records the restored database lacks. (`test_sync_stubs.py` covers the item-stats part.)

**Q-22 Archive restore and rollups.** In `core/tests/test_db_archive.py`: after `archive-restore`, `rollup` for
that day reproduces the `price_daily` row that existed before the prune.

### Performance
**Q-23 Budgets.** In `core/tests/test_db_perf.py`: statement-count guards (not wall-clock) for `Services.flips`
and `market.impact.calibrate` on a `make_perf_db.py` database with 2,500 items: at most N statements, where N is
recorded today. In the `parity` CI job: run `tools/bench_api.py` (after GF-15's fixes) and fail over a threshold
per page.

### Release
**Q-24 Fetcher parity across repos.** In `core/tests/test_data_repo_parity.py`: an opt-in test (environment
variable pointing at a checkout of the data repo's `main`) comparing `fetch.py`, `lifecycle.py`, `recipes.py` byte
for byte; the `parity` job already checks out the data repo's `data` branch and can check out `main` beside it.

**Q-25 Matrix.** `ci.yml`: add `"3.13"` to `matrix.python`; add a `windows-latest` job running
`python -m pytest -q core/tests -m "not perf"` on pull requests (with `pip install tzdata` so `test_hours.py` runs).

**Q-26 Docs.** In `core/tests/test_docs_current.py::test_docs_have_no_known_stale_claims`: add the stale strings
of GF-18 ("export schema 2", "reads 1 and 2", "about 130 routes", "configured model"), and assert every file path
in backticks under `docs/*.md` that ends in `.py`, `.lua` or `.md` exists.

**Q-27 Real-model evaluation.** Keep `python3 -m goldintel.advisor.eval --provider … --json` output per release
under `docs/` or the release assets; a test only checks the report's format.

**Q-28 In-client results.** A table `docs/IN_CLIENT_RESULTS.md` (check id, date, client build, result, note); a
test in `test_docs_current.py` that every id in `IN_CLIENT_VERIFICATION.md`'s release-blocking set has a row.

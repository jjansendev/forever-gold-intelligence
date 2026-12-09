# Gold Intel: the next 2 to 4 weeks

Audited 2026-12-09 at `3870a5f` (0.19.0). Finding IDs: `GOLD_INTEL_FINDINGS.md`; `P-n`: `PERFORMANCE_FINDINGS.md`;
`Q-nn`: `QA_GAPS.md`; `S-n`: `ARCHITECTURE_REFACTORING.md`. Effort: S under a day, M one to three days, L a week or
more. "In flight" = another workstream had it in the working copy on the audit day; the first change listed is then
the check that closes it.

## A. Must do before claiming a solid release

| # | Item | Why it matters | Effort | First concrete change |
|---|---|---|---|---|
| A1 | Run the whole gate on the integrated tree | I ran only a subset; the working copy was briefly unimportable mid-edit (`RELEASE_READINESS.md` F1) | S | No code: `cd core && python3 -m pytest -q -p no:cacheprovider`, `python3 tools/luarun.py`, the nine `tools/web_test/test_*.js`, `ruff check .`, `python3 tools/mypy_ratchet.py`, `python3 tools/gen_api_docs.py --check` |
| A2 | In-client release-blocking set, results recorded | Buying and posting are tested only against a mock (GF-06) | M (two play sessions) | Add `docs/IN_CLIENT_RESULTS.md` (id, date, build, result) and run `IN_CLIENT_VERIFICATION.md` §1 rows 1-18 |
| A3 | Flip scan of every item, with a budget | The 400-item cut hides thin, overlooked items (GF-01); widening it without a budget slows first paint (GF-08) | S (in flight) | `services/flips.py` `flips`: confirm the scan summary; add the 401-item test to `core/tests/test_tab_a_flips.py`; time `/api/flips` cold on a real-size copy |
| A4 | Deposit basis on every profit row | Expected deposit loss is missing where items sell slowest (GF-02) | M (in flight) | `fees.py` `quote`: `expected_deposit_loss` is `None` (not 0) when the deposit is unknown; rows carry `deposit_basis` |
| A5 | One share-of-sales default | Five copies of 0.25; sizing ignores competition (GF-03) | M (in flight) | `market/selling.py`, `inventory_health.py`, `services/opportunities.py`: import the default from `market/demand.py`; add the source guard (Q-02) |
| A6 | Missing values stay missing in money paths | CLAUDE.md rule; eight sites found (GF-13) | M | `market/selling.py` `best_post_price`: with `cost=None` return `profit: None` and a `cost_unknown` flag; then add `core/tests/test_no_silent_zero.py` |
| A7 | Data repo fetcher equals the app's copy | Shared history may be computed by older rules (GF-09) | S | Compare the published `fetch.py` / `lifecycle.py` with `data-repo/`; push; add the cross-repo case to `core/tests/test_data_repo_parity.py` |
| A8 | Correct the stale documents | A release engineer follows them (GF-18) | S | `docs/ARCHITECTURE.md` §3 (export schema 3, 147 routes), `docs/RELEASE_CHECKLIST.md` (T1 counts, N6 wording, C-44/C-45 duplicates, the `AUDIT_MASTER_REPORT.md` reference), `fees.py:21` comment |
| A9 | Remove the stray database from the repository root | A 3 MB SQLite file named `--help` and `--help-backups/` (GF-19) | S | Delete both; `tools/make_sample_db.py`: parse arguments with `argparse` |

## B. High-return modelling and accuracy

| # | Item | Why it matters | Effort | First concrete change |
|---|---|---|---|---|
| B1 | Vendor buy prices with age and basis | A hotfixed vendor price keeps a craft "profitable" at 95% confidence (GF-12) | M | `crafting/valuation.py` vendor provider (line 143): confidence from the price's `observed_at` and source instead of a fixed 0.95 |
| B2 | Undercut pressure in days-to-sell | Days and gold per day are optimistic where sellers re-undercut (GF-04) | L | New function in `market/flow.py`: per item, units posted below the previous cheapest per day, from stored snapshot pairs; then use it in `market/selling.py` `best_post_price` |
| B3 | Time per activity, gold per hour played | Work-heavy strategies rank as high as one-click trades (GF-05) | L (first slice M) | A `time.model` setting (seconds per craft, AH visit, mail batch; labelled assumptions) and `minutes` on board rows in `services/opportunities.py` |
| B4 | Durations confirmed and shown | Every demand and expiry number rests on 2/8/24 h (GF-11) | S after A2 | `market/durations.py` `describe`-style text added to the demand basis; Settings shows the table's source |
| B5 | Whole-stack cost for non-commodities | Depth cost understated for stacked non-commodities (GF-22) | M | `market/analysis.py` depth walk: purchase unit = listing quantity when the item is not a commodity |
| B6 | Overview "Best craft" follows the character | The headline tile can show an uncraftable recipe (GF-23) | S | `services/overview.py:167-172`: rank over known recipes when a character is selected, else label "any recipe" |
| B7 | Limited-stock vendor items as a watch list | Stored and never used (GF-07) | M | `db/app_repo.py` vendor read (line 329): a second reader for `limited=1` rows, shown with "restock not observed" |
| B8 | Golden economic scenarios | Five hand-worked markets pin the numbers through later changes (Q-10) | M | Extend `core/tests/test_trust_scenarios.py` |

## C. Reliability and data pipeline

| # | Item | Why it matters | Effort | First concrete change |
|---|---|---|---|---|
| C1 | Benchmark that matches what users see | Documented timings could not be reproduced (GF-15) | S | `tools/bench_api.py`: page list from `CacheWarmer.seed`, memo on in `--warm`, market from `default_market()` |
| C2 | Impact model cost | 2.9-3.4 s of every cold Flips, Overview and Briefing on real data (P-1, P-2) | M | `market/impact.py` `_calibrate`: candidates from a SQL aggregate before `demand.rates_market`; memo key without the clock hour |
| C3 | Crafting in the warmer | 2-3 s cold with the catalogue (P-3) | S | `workers/warmer.py` `seed`: add `/api/crafting` with the dashboard's default query |
| C4 | CI: Python 3.13 and Windows on pull requests | The hosted image runs 3.13; Windows breaks surface a night late (GF-16) | S | `.github/workflows/ci.yml` `matrix.python`: add `"3.13"`; a `windows-latest` pytest job |
| C5 | Hub fault cases | A missing or stale snapshot should name the gap and hand over to own sync (Q-18); pipeline hardening is in flight | S | Three cases in `core/tests/test_hub.py` |
| C6 | Newer-database guard | No check found for a database written by a newer app (Q-08) | S | Test first in `core/tests/test_migrations.py`; then a refusal in `db/repository.py` `migrate` |
| C7 | Response shape contract | A renamed field breaks the dashboard or addon silently (GF-24) | M | `core/tests/test_api_shapes.py` + a generated fixture |
| C8 | Memory report | 513-650 MB peak on real data; no figure exposed (GF-25) | S | `api/server.py` `perf` handler: add RSS and per-cache estimated bytes |

## D. Nice to have, longer term

| # | Item | Why it matters | Effort | First concrete change |
|---|---|---|---|---|
| D1 | Advisor measured with real models | Grounding quality is unmeasured with a real model (GF-21) | M | Run `python3 -m goldintel.advisor.eval --provider ollama --json`; table in `docs/ADVISOR_EVAL.md` |
| D2 | Forever-specific systems | Black Market vendor, Writs, Waylaid Crates, Merchant's Favor, Camping, Legacy perks are absent (GF-07) | L | Data capture and provenance per system; a guard test that detectors use only verified entries |
| D3 | Safe moves out of the large modules | Lower change risk (GF-14) | S each | S-1: move `App._hours_trust` out of `api/server.py` (used by `companion/ingame/intel.py:141`) |
| D4 | Windows signing, hash-locked build tools | Update integrity (GF-17) | M (maintainer) | `python tools/lock_build_deps.py`; certificate per `docs/WINDOWS.md` |
| D5 | Licence | Reuse and contributions (GF-20) | S (maintainer) | Add `LICENSE` to both repositories |
| D6 | Measured activity times, farming bag model, per-horizon forecast bands | Replace assumptions with measurements (GF-05, RISKS M6, M8) | L | After B3 |

## Suggested order

- **Week 1:** A1, A3-A5 closed with their tests, A6, A7, A8, A9, C1, C4.
- **Week 2:** A2 (client sessions) and its fixes, B1, B4, B6, C2, C3, C6.
- **Week 3:** B2 first slice, B3 first slice, B5, B8, C5, C7.
- **Week 4:** B7, C8, D1, D3; re-run `RELEASE_READINESS.md` end to end and update it.

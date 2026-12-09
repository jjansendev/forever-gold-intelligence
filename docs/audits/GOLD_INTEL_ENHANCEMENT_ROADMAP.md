# Gold Intel: enhancement roadmap

Derived from `GOLD_INTEL_FINDINGS.md` (IDs `GF-nn`), `PERFORMANCE_FINDINGS.md` (`P-n`), `QA_GAPS.md` (`Q-nn`) and
`ARCHITECTURE_REFACTORING.md` (`S-n`). Audited at `3870a5f` (0.19.0), 2026-12-09.

Rules for every item: no invented prices, rates or mechanics; an estimate is labelled with its basis and sample; a
missing value stays `None` with a reason; every change that can move a displayed number ships with a before/after
example and a test. Effort: S under a day, M one to three days, L a week or more.

"In flight" = another workstream had the change in the working copy during the audit. This roadmap does not assume
those changes are finished: each needs the acceptance check named in its finding.

## Phase 0: correctness and reliability (before calling a release solid)

| # | Item | Findings | Effort | Done when |
|---|---|---|---|---|
| 0.1 | Run the release-blocking in-client set and record results in the repo | GF-06, GF-11 | M (play time) | `IN_CLIENT_VERIFICATION.md` §2 rows all have a date, build and result |
| 0.2 | Flip scan over every item, with its scan summary and a time budget | GF-01, GF-08 | S (in flight) | Acceptance of GF-01; cold `/api/flips` within budget on the real-data sample |
| 0.3 | Deposit basis on every profit row: observed, estimated (fit from your own deposits) or unknown | GF-02 | M (in flight) | Acceptance of GF-02; N6 and C-29 run |
| 0.4 | One share-of-sales default, competition-aware when unmeasured | GF-03 | M (in flight) | One constant; `share_basis` on rows |
| 0.5 | Remove silent zeros from money paths; add the source guard | GF-13 | M | `test_no_silent_zero.py` passes with an explicit allow-list |
| 0.6 | Bring the data repo's fetcher in line with the app's copy; guard it in CI | GF-09 | S | CI compares the two repos' three files |
| 0.7 | Vendor buy prices carry age and basis | GF-12 | M | A stale vendor reagent price lowers confidence and is flagged |
| 0.8 | CI on Python 3.13 and Windows for every pull request | GF-16 | S | Green jobs on a PR |
| 0.9 | Fix the stale documentation lines; renumber duplicate checklist IDs | GF-18 | S | `test_docs_current.py` covers the corrected claims |
| 0.10 | Full gate run at integration: pytest, Lua on 5.1, JS, ruff, mypy ratchet, API docs, UI smoke | `RELEASE_READINESS.md` | S | All green on the merged tree |

## Phase 1: gold-making intelligence

| # | Item | Findings | Effort | Notes |
|---|---|---|---|---|
| 1.1 | Undercut pressure per item, from snapshot pairs already stored; expected re-undercut time in days-to-sell and post price | GF-04 | L | Estimate with its sample; validate against the Scorecard's predicted-vs-actual days |
| 1.2 | Time model: minutes per craft, AH visit, mail batch (your settings first, measured later from addon timestamps); gold per hour played on every board row | GF-05 | L | Defaults are labelled assumptions |
| 1.3 | Whole-stack purchase cost for non-commodity items | GF-22 | M | Needs a commodity flag per item |
| 1.4 | Limited-stock vendor recipes: use the `limited` rows already stored, as a watch list with restock unknown until observed | GF-07 | M | No restock timer is assumed; record it from vendor visits |
| 1.5 | Forever systems (Black Market vendor, Writs, Waylaid Crates, Merchant's Favor, Camping, Legacy perks): data capture and provenance first, a detector only for verified entries | GF-07 | L | Knowledge base in flight; guard test on verification status |
| 1.6 | Overview "Best craft" follows the selected character; cooldown crafts valued per cooldown | GF-23 | M | Partly in flight (`crafting/cooldowns.py`) |
| 1.7 | Durations: show the table's source wherever demand is explained; refit calibration once C-01 is recorded | GF-11 | S | After 0.1 |
| 1.8 | House match evidence stored and shown; no recommendations on an unmatched house unless chosen | GF-10 | S | After N2 |
| 1.9 | Slow-decline detection for flips (the mean-reversion assumption catches only trends under −15%) | RISKS M1, tab audit APPB-001 | M | Use the Scorecard replay to choose the threshold |

## Phase 2: UI and workflow

| # | Item | Findings | Effort |
|---|---|---|---|
| 2.1 | Board columns: deposit basis, share basis, minutes, gold per hour played; sort by any | GF-02, GF-03, GF-05 | M |
| 2.2 | "What was scanned" line on Flipping and the board (items evaluated, skipped and why) | GF-01 | S |
| 2.3 | Settings → Verification: the in-client results table (which assumptions are confirmed on this install: durations, deposit refund, house match) | GF-06, GF-10, GF-11 | M |
| 2.4 | Crafting page opens from the warmed cache; a loading state with the data age while it builds | GF-08, P-3 | S |
| 2.5 | Vendor price age shown on crafting reagent lines and Vendor → AH rows | GF-12 | S |
| 2.6 | Keyboard and screen-reader pass on the new columns (the dashboard already uses roles and `aria-label`s in `index.html`) | CLAUDE.md UI integrity | S |

## Phase 3: AI intelligence

| # | Item | Findings | Effort |
|---|---|---|---|
| 3.1 | Run the 40-scenario evaluation with a local and a hosted model; publish the dated table | GF-21 | M |
| 3.2 | Advisor tools expose the new bases (deposit, share, time) so answers can state them; grounding accepts only figures from this turn's tools (unchanged rule) | GF-02, GF-03, GF-05 | M (in flight for tools) |
| 3.3 | Strategy knowledge base entries carry `verification` and source; the advisor says "unverified on Forever" for the rest | GF-07 | M (in flight) |
| 3.4 | Post-release grounding sample: 10 real questions a week, unverified-amount count logged (`advisor/metrics.py`) | GF-21 | S |

## Phase 4: architecture and performance

| # | Item | Findings | Effort |
|---|---|---|---|
| 4.1 | `rates_market` for candidate keys only, or a per-house rate summary written at import | GF-08, P-1 | M |
| 4.2 | Keep the impact model across the hour boundary when the data token is unchanged | P-2 | S |
| 4.3 | Seed Crafting (and the board's inputs) in the page warmer | P-3 | S |
| 4.4 | Benchmark tool: full page list, memo on in `--warm`, thresholds in the `parity` job | GF-15, P-5 | S |
| 4.5 | Memory report on `/api/perf`; analysis cache bounded by bytes | GF-25, P-6 | M |
| 4.6 | Safe moves out of `api/server.py`, `companion/importer.py` (S-1..S-4) | GF-14 | S each |
| 4.7 | Response shape contract for GET routes | GF-24, Q-05 | M |
| 4.8 | `web/app.js` split into ordered script files, no bundler (S-5), only after 4.7 | GF-14 | M |

## Phase 5: advanced features

| # | Item | Findings | Effort |
|---|---|---|---|
| 5.1 | Measured time per activity from addon event timestamps, replacing the user-set model where samples exist | GF-05 | L |
| 5.2 | Bag-capacity and vendor-trip model for farming routes | RISKS M6 | M |
| 5.3 | Per-horizon forecast bands | RISKS M8 | M |
| 5.4 | Windows code signing, hash-locked build tools, actions pinned by SHA | GF-17 | M (maintainer) |
| 5.5 | Licence and API-terms decision for both repositories | GF-20 | S (maintainer) |
| 5.6 | Per-realm markets, once C-22 says whether realms have their own houses | `markets.py` `PER_REALM_SETTING` | M |

## Order and dependencies

```
0.1 (client checks) ──► 1.7, 1.8, 0.3 (deposit formula), 5.6
0.2 (scan all) ──► needs 4.1/4.2 or a budget, else first paint regresses (GF-08)
0.3, 0.4 ──► 1.1 ──► 2.1, 3.2
0.5 (silent zeros) ──► independent; do early, it protects every later change
4.7 (shape contract) ──► 4.8 (app.js split)
1.5 (Forever systems) ──► needs verified data; never ahead of it
```

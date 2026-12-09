# Gold Intel: findings

Audited 2026-12-09 at commit `3870a5f` (0.19.0), read-only. Line numbers are that commit's. "In flight" means another
workstream was changing that code in the shared working copy during the audit; its result was not audited.

How to read this: findings are ordered by value and risk reduction against effort (best first inside each severity).
Severity is about gold decisions and data safety: **Critical** = a wrong number or lost data today with no warning;
**High** = a systematic bias in recommendations, or a release gate; **Medium** = a real weakness with a workaround or
a label; **Low** = hygiene. Effort: S under a day, M one to three days, L a week or more.

**No Critical finding.** Nothing I read or ran showed silent data loss or an unlabelled wrong profit at `3870a5f`.
The earlier audits' Critical and High defects have regression tests (`docs/audits/full-system-bug-hunt/17_REMEDIATION_VERIFICATION.md`);
I did not re-run that whole suite (see `RELEASE_READINESS.md`).

## Summary

| ID | Sev | Title | Effort | Status |
|---|---|---|---|---|
| GF-01 | High | Flip scan covers only the 400 most-listed items | S | in flight |
| GF-02 | High | Deposits are left out of profit unless learned in game | M | in flight |
| GF-03 | High | 25% share of sales, as five separate constants | M | in flight |
| GF-06 | High | Money-moving behaviour unverified in the client; no results record | M (your time) | open |
| GF-08 | High | Heavy pages take 2 to 6 s cold on a real-size database | M | open |
| GF-04 | High | No undercut or queue dynamics in days-to-sell and post price | L | open |
| GF-05 | High | No time cost: nothing outside farming is ranked per hour played | L | open |
| GF-07 | High | Forever-specific systems are absent | L | open (data first) |
| GF-11 | Medium | Listing durations assumed 2/8/24 h; one client record disagreed | S after C-01 | open |
| GF-09 | Medium | Data repo fetcher differs from the app's copy | S | open |
| GF-12 | Medium | Vendor buy prices have no age or doubt check | M | open |
| GF-13 | Medium | Missing values become 0 in several money paths | M | open |
| GF-10 | Medium | Blizzard house mapping provisional without your own scan | S | open (N2) |
| GF-16 | Medium | CI gaps: Python 3.13, Windows and macOS not on every push | S | open |
| GF-17 | Medium | Windows installer unsigned; build tools not hash-locked | M (needs a certificate) | open, maintainer |
| GF-21 | Medium | Advisor never measured with a real model | M | open (N5) |
| GF-15 | Medium | Benchmark tool misses pages and never enables the memo | S | open |
| GF-14 | Medium | Three modules mix unrelated responsibilities | L | open |
| GF-22 | Medium | Depth cost treats every stack as divisible | M | open |
| GF-23 | Medium | Crafting rank ignores skill on Overview and craft time everywhere | M | partly in flight |
| GF-24 | Medium | API responses have no schema contract | M | open |
| GF-25 | Medium | Process memory on a large database is not bounded end to end | M | open |
| GF-18 | Low | Documentation drift | S | open |
| GF-19 | Low | `make_sample_db.py --help` creates a database named `--help` | S | open |
| GF-20 | Low | No licence file | S | open, maintainer |
| GF-26 | Low | Addon keeps its own copy of the cut table | S | open |
| GF-27 | Low | Package data lists only `schema.sql` | S | open |
| GF-28 | Low | Lua tests on a dev machine run on 5.4 emulation | S | open |

---

## High

### GF-01 Flip scan covers only the 400 most-listed items
| | |
|---|---|
| Evidence | `core/goldintel/services/flips.py:348` `flips(..., limit_items: int = 400, ...)`; the candidate query orders by `MAX(units_listed)` and applies `LIMIT ?` (lines 359-365). Callers inherit it: `services/overview.py:177`, the briefing (`services/overview.py:31`), `services/opportunities.py`, `companion/ingame/deals.py`. The real-data sample has 7,573 items (`SELECT count(*) FROM item`, `/tmp/econ` copy) |
| User impact | Items with few units listed (gear, rare materials, recipes) are never evaluated as flips: the most overlooked trades are the ones skipped |
| Risk | Systematic blind spot presented as "the best flips" |
| Remediation | Evaluate every item that can have a current price, with a cheap pre-filter; state what was scanned in the response. **In flight** (working copy: `limit_items=None` = every item, plus a `scan` block). Watch the cost: see GF-08 |
| Dependencies | GF-08 (the scan is the cost centre of Overview, Briefing and Flips) |
| Effort | S |
| Acceptance | A profitable flip on an item ranked below 400 by units appears on `/api/flips`; the response says how many items were scanned and why others were skipped; cold `/api/flips` on the real-data sample stays under an agreed budget |
| Tests | Extend `core/tests/test_tab_a_flips.py`: 401 items, the profitable one has the fewest units. Extend `core/tests/test_e2e_perf.py` with a budget for the full scan |

### GF-02 Deposits are left out of profit unless learned in game
| | |
|---|---|
| Evidence | `core/goldintel/fees.py:79-84` `deposit()` returns `None` without an observation; `fees.py:111` `exp_loss = ceil_copper((dep or 0) * (1 - p))`: an unknown deposit costs 0 in `expected_deposit_loss`, with a note. `services/flips.py:341` note "deposits not included" for disenchant materials. `market/expiry.py` `DepositRisk` uses learned and mail deposits only |
| User impact | Low-margin, slow items look better than they are: the expected deposit loss on expiry is missing exactly where sell-through is weakest. A new user (no learned deposits) has it missing everywhere |
| Risk | Overstated expected profit; ranking favours items that expire |
| Remediation | A labelled estimate fitted from the user's own observed deposits (vendor price × quantity × duration), `None` with a reason when it cannot be fitted; never a guessed formula. **In flight** (`market/deposit_estimate.py`). Confirm the formula in the client (N6, C-29) |
| Dependencies | GF-11 (durations), checklist N6, C-29 |
| Effort | M |
| Acceptance | Every profit row states deposit basis: observed, estimated (with sample count and fit error) or unknown; an unknown deposit is never shown as 0; with no observation the estimate is `None`, not a number |
| Tests | `core/tests/test_deposits.py`, `test_fees_durations.py`: add the three bases; a property test that profit with an unknown deposit is flagged, not reduced by 0 silently |

### GF-03 The 25% share of sales, as five separate constants
| | |
|---|---|
| Evidence | `market/demand.py:37` `DEFAULT_SHARE = 0.25`; `market/selling.py:30` `SHARE = 0.25`; `inventory_health.py:22` `SHARE = 0.25`; `services/opportunities.py:30` `SHARE = 0.25`; and, in the working copy, `opportunity/stops.py:22` `SHARE = 0.25`. Measured share exists (`market/calibration.py:518` `share_basis`) but needs your own sales |
| User impact | Sizing and days-to-sell assume you win a quarter of every market's sales whether one seller or forty compete |
| Risk | Over-sizing in crowded markets, under-sizing in empty ones. Duplicated constants can drift |
| Remediation | One function `demand.default_share(sellers)` used by all five; share from the number of competing sellers when unmeasured, labelled as an estimate. **In flight** (competition-aware share). Remove the copies |
| Dependencies | GF-04 |
| Effort | M |
| Acceptance | `grep -rn "= 0.25" core/goldintel` finds the default in one module; rows state `share_basis` (yours, measured, competition estimate, default) |
| Tests | A source guard like `test_fees_durations.py`'s cut guard: one share constant. Extend `core/tests/test_selling.py`, `test_pipeline_inventory_health.py`, `test_opportunities.py` |

### GF-06 Money-moving behaviour unverified in the client; no results record
| | |
|---|---|
| Evidence | `docs/RELEASE_CHECKLIST.md` lists A1-A8, C-01..C-100, T-01..T-09, V-01/02, IC-3/4, S1-S9, N1-N6, R1-R5, L1, D1-D3 as open; only A1 (partly) and A5 carry a date. No file records client build, date and result per check. IDs C-44 and C-45 are each used for two different checks (lines for "Show the item in Blizzard's AH window" and "Type the item's name…"; "Cart by house" and "Fit to my gold"). 30 fixes are "NEEDS IN-CLIENT CHECK" (`17_REMEDIATION_VERIFICATION.md` §4), two of them High (GB-002 next-action key, GB-003 buy quantity) |
| User impact | Posting, buying and cancelling run on behaviour tested only against a mock (`tools/addon_test/mock_wow.lua`) |
| Risk | A wrong buy quantity or post price costs gold; duplicate or lost sale mail corrupts the ledger and calibration |
| Remediation | Run the ordered list in `IN_CLIENT_VERIFICATION.md`; record results in a table kept in the repo; renumber the duplicate IDs |
| Dependencies | The WoW: Forever client; the user's time |
| Effort | M (about two play sessions for the release-blocking set) |
| Acceptance | Every row of the "release blocked until" set has date, client build and pass/fail; failures have a linked fix or a documented limit |
| Tests | For each failed check, a mock case in the named Lua test file reproducing the real client behaviour |

### GF-08 Heavy pages take 2 to 6 s cold on a real-size database
| | |
|---|---|
| Evidence | Measured at `3870a5f` on a copy of the real shared data (880 MB, 3.70M listings, 837k `demand2_daily` rows, 2,510 catalogue recipes), response cache and memos cleared before each page: `/api/overview` 4.8-5.8 s, `/api/briefing` 5.3-5.8 s, `/api/flips` 3.2-4.7 s, `/api/crafting` 2.2-3.2 s, `/api/signals/flow` 1.5-1.6 s, `/api/items` 1.0-1.5 s (method and commands: `PERFORMANCE_FINDINGS.md`). Profile of `/api/flips`: `market/impact.py:73` `_calibrate` → `market/demand.py:411` `rates_market` 2.9-3.4 s of 6.1 s; `flipping/scorecard.py:268` `replay` 0.7-1.1 s. `docs/ARCHITECTURE.md` §4b states "All pages, cold, total 0.6 s" and Overview 0.16 s on its own synthetic database; not reproduced here. `workers/warmer.py:108-116` `seed` does not include `/api/crafting` |
| User impact | The first open after a start or after new data waits seconds; Crafting waits every time its cache is cold |
| Risk | The flip scan of every item (GF-01) multiplies the same path: at one point during the audit the working copy took 28 to 47 s per page on this database, later 6.9 s for `/api/flips` |
| Remediation | See `PERFORMANCE_FINDINGS.md` P-1..P-5: pass `rates_market` only the candidate keys or read a per-house rate summary written at import; keep the impact model across the hour boundary when no data changed; seed Crafting in the warmer; add the real-size budget to CI |
| Dependencies | GF-01, GF-15 |
| Effort | M |
| Acceptance | On the real-data sample, cold `/api/flips` under 1.5 s and `/api/overview` under 2.5 s at the same accuracy (identical JSON apart from timing fields) |
| Tests | Extend `core/tests/test_db_perf.py` / `test_performance_paths.py` with statement-count guards on `flips` and `impact.calibrate`; `tools/bench_api.py` run in the `parity` job with thresholds |

### GF-04 No undercut or queue dynamics
| | |
|---|---|
| Evidence | `market/selling.py:12-14` docstring: "it assumes listings below you don't expire or get relisted, and that nobody posts under you meanwhile"; `best_post_price` (lines 83-110) computes `days = (ahead + units) / mine` on a frozen book. `services/opportunities.py:47-56` `_days_to_sell` = units ÷ (rate × share), ignoring units ahead. `posting.py:187` undercuts by 1 copper as a rule, with no model of the response |
| User impact | Days to sell and gold per day are optimistic on items where sellers re-undercut within hours |
| Risk | Capital tied up longer than shown; more expiries, so more deposit loss (GF-02) |
| Remediation | Measure undercut pressure per item from data the app already has: `market/flow.py` (units posted below the previous cheapest per snapshot pair) and `market/lifecycle.py`. Add expected re-undercut time to `best_post_price` and the board's `days`; label it an estimate with its sample |
| Dependencies | GF-03, GF-11 |
| Effort | L |
| Acceptance | For an item with a high posting rate below the floor, `days` is longer than the fixed-queue figure and the row names the undercut rate and its sample; the Scorecard's predicted-vs-actual days error does not get worse |
| Tests | New `core/tests/test_undercut_model.py` on a synthetic book; extend `test_selling.py`; a replay check in `test_track_record.py` |

### GF-05 No time cost outside farming
| | |
|---|---|
| Evidence | Gold per hour appears only in `farming/engine.py`, `farming/realized.py`, `farming/route_value.py` (grep `per_hour\|gph` over `core/goldintel`). `services/opportunities.py:29` `MIN_DAYS = 0.25` is the only time term for trades; ranking is `gpd` (profit ÷ days capital is tied up). No craft time, no AH trip, mail or vendor-trip time (`grep time_cost\|craft_time\|cast_ms`: none) |
| User impact | A 200-craft plan and a one-click flip with the same gold per day rank the same; farming cannot be compared with trading on one scale |
| Risk | Recommendations favour work-heavy strategies |
| Remediation | A user-set time model (seconds per craft, per AH visit, per mail batch; defaults labelled as assumptions, never as measured), `minutes` and `gold_per_hour_played` on every board row, and a board sort by it. Measure real values later from addon timestamps (post, craft, mail events already recorded) |
| Dependencies | none for the user-set version |
| Effort | L |
| Acceptance | Every board row has `minutes` with its basis (your setting, measured, default); farming and trading rows sort together by gold per hour played |
| Tests | Extend `test_opportunities.py` (golden rows with time), `test_trust_ui.py` (basis shown) |

### GF-07 Forever-specific systems are absent
| | |
|---|---|
| Evidence | `grep -rniE "black ?market\|craftsman\|waylaid\|merchant'?s favor\|camping\|legacy perk" core/goldintel addon web`: no code match. `vendor_price.limited` exists (`db/schema.sql:176`), is written from Everloot (`sources/community.py:202`) and filtered out wherever vendor prices are read (`db/app_repo.py:329`, `companion/datafile.py:556`, `services/flips.py:606,690`) |
| User impact | Strategies specific to this game version cannot be found or valued; CLAUDE.md asks for Forever to be treated as its own economy |
| Risk | Modelling them from memory of other game versions would invent mechanics |
| Remediation | Per system: (1) capture verified data in the client or from a named source, (2) store it with provenance, (3) only then a detector. Start with limited-stock vendor recipes: the data is already stored. A knowledge base with a verification status per entry is **in flight** (`strategy_kb.py`); it must not feed profit numbers until entries are verified |
| Dependencies | GF-06 (client access), a data source per system |
| Effort | L |
| Acceptance | Each system has an entry stating verified / reported / unknown with its source and date; a detector exists only for verified ones; no price, stock or reward is hard-coded without provenance |
| Tests | A guard test that every knowledge-base entry used by a detector has `verification` = verified and a source; scenario tests per detector |

---

## Medium

### GF-11 Listing durations assumed 2/8/24 h
| | |
|---|---|
| Evidence | `market/durations.py:25` `ASSUMED_HOURS = {1: 2, 2: 8, 3: 24}`; used by `market/expiry.py`, `market/lifecycle.py`, `market/calibration.py`. `docs/audits/full-system-bug-hunt/02a_ADDON_CORE.md:110` quotes a real data file with `h={[1]=2,[2]=4,[3]=24}` (attributed there to a measurement bug, GB-034, since fixed in code; the table itself is still unconfirmed, checklist C-01) |
| User impact | Demand classification (expired vs bought), deposit risk and posting advice all depend on the table |
| Risk | A wrong middle duration shifts every demand estimate |
| Remediation | Run C-01; if the client says otherwise the addon's `durations` record already overrides (`durations.py` "client" source). Show the table's source on Settings and in the demand basis text |
| Dependencies | GF-06 |
| Effort | S after the check |
| Acceptance | `ah.durations.client` holds an "owned" reading for all three codes; pages say "durations: seen in game" |
| Tests | `core/tests/test_fees_durations.py`, `tools/addon_test/test_fees_durations.lua` already cover the override; add the observed table as a fixture |

### GF-09 Data repo fetcher differs from the app's copy
| | |
|---|---|
| Evidence | `cmp /home/claude/gold-intel-database/fetch.py data-repo/fetch.py` and the same for `lifecycle.py`: both differ (`recipes.py` identical). The local data-repo checkout (`main` at `735d8bc`) lacks `_wmed` and `_half_up` (weighted median midpoint, half-up rounding, GB-141), uses `len(priced) >= 3` where the app copy uses `>= 2` (GB-059), and its `sales_hi` omits the never-seen estimate (GB-064). `core/tests/test_data_repo_parity.py:30` compares only `data-repo/lifecycle.py` with `core/goldintel/market/lifecycle.py`, both inside the app repo. Not verified: whether the published `main` on GitHub matches this local checkout |
| User impact | If the published fetcher is the older one, the shared daily history (median, market value, demand bounds) is computed by different rules than the app's own rollups; the two are mixed in `price_daily` |
| Risk | Small systematic differences between hub days and locally rolled-up days; `sales_hi < sales_est` possible in hub rows |
| Remediation | Compare with the published repo; if it is behind, copy `data-repo/*.py` over and push. Add a CI step in the `parity` job that checks out the data repo's `main` and compares the three files byte for byte |
| Dependencies | Push access to the data repo |
| Effort | S |
| Acceptance | The CI comparison passes; one day of hub history recomputed locally from the same snapshots is identical |
| Tests | Extend `core/tests/test_data_repo_parity.py` with an opt-in test (`GOLDINTEL_TEST_DATAREPO_MAIN`) like `test_hub_validation.py::test_real_data_repo_passes_validation` |

### GF-12 Vendor buy prices have no age or doubt check
| | |
|---|---|
| Evidence | `market/vendor_check.py` questions vendor **sell** prices (AH → vendor) only. Vendor **buy** prices feed Vendor → AH flips (`services/flips.py:606`), crafting reagents (`crafting/valuation.py:143`: confidence 0.95, "unlimited vendor supply assumed"; `services/crafting.py:128`: `conf=0.95, age=None`) and the shopping list (`services/auctions.py:234`). The module's own docstring records a catalogue price that was 5× the client's after a hotfix (2026-12-07) |
| User impact | A hotfixed vendor price keeps a craft or Vendor → AH flip looking profitable with 95% confidence and no age |
| Risk | Overstated crafting margins on vendor-reagent recipes |
| Remediation | Carry `observed_at` and source for vendor buy prices; lower confidence with age and for Everloot-only rows; show "vendor price seen N days ago" in the row basis; refresh on vendor visit (the addon already records `GetMerchantItemInfo`) |
| Dependencies | none |
| Effort | M |
| Acceptance | A vendor reagent row carries an age and a basis (client / Everloot); confidence falls with age; a price older than a set window is flagged |
| Tests | Extend `core/tests/test_vendor_check.py` and `test_crafting_and_fees.py` |

### GF-13 Missing values become 0 in several money paths
| | |
|---|---|
| Evidence | 430 `or 0` in `core/goldintel` (`grep -rnE "\bor 0\b"`); most are counts, these touch money: `fees.py:111` unknown deposit → 0 loss; `market/selling.py:101` `profit = (net - (cost or 0)) * units` (unknown cost shown as full profit); `flipping/engine.py:219-241` unknown demand → impact 0 (`imp_pct or 0`); `market/impact.py:113,116` returns `"cost": 0` with `pct: None`; `services/overview.py:153` `total_gold` sums a never-read balance as 0; `services/opportunities.py:116-221` plan text prints `_money(x or 0)` (a missing limit reads "≤ 0c"); `companion/datafile.py:717-718` route `loopYards` / `minutes` 0 when unknown; `posting.py:130` cost floor adds `deposit or 0` |
| User impact | A missing input can read as a real zero; CLAUDE.md: "Never silently substitute missing data with zero" |
| Risk | Overstated profit or a too-low cost floor when the missing value matters |
| Remediation | Triage the money-typed ones: return `None` plus a flag, or keep the 0 only where a flag is already set and shown. Add a source guard with an allow-list so new ones need a reason |
| Dependencies | GF-02 for the deposit cases |
| Effort | M |
| Acceptance | Each listed site either propagates `None` or sets a visible flag; the guard test passes with an explicit allow-list |
| Tests | New `core/tests/test_no_silent_zero.py` modelled on `test_silent_excepts.py`; unit cases in `test_selling.py`, `test_opportunities.py`, `test_posting.py` |

### GF-10 Blizzard house mapping provisional without your own scan
| | |
|---|---|
| Evidence | `markets.py:63-84` `provisional_blizzard_house`: faction from the house name, ruleset `None`. `sources/house_match.py`: a house is matched only with a scan of 200+ listings within 2 h, overlap ≥ 30% and 3× the runner-up. RISKS R2, checklist N2 open |
| User impact | A user who has not scanned sees 15 provisional houses and must know which is theirs; a mismatch means another realm type's prices |
| Risk | Decisions on the wrong house's prices (labelled provisional) |
| Remediation | Run N2 on real data and record the margin; show the match evidence on Settings → Blizzard houses; keep recommendations off unmatched houses unless the user picks one |
| Dependencies | One full in-game scan |
| Effort | S |
| Acceptance | The matched house, overlap and margin are stored with a date; unmatched houses carry the `provisional` flag on every row |
| Tests | `core/tests/test_house_match.py`, `test_unverified_houses.py` (exist); add a recorded real overlap as a fixture |

### GF-16 CI gaps: Python 3.13, Windows and macOS
| | |
|---|---|
| Evidence | `.github/workflows/ci.yml:26` matrix `["3.11", "3.12"]`; `Dockerfile:2` `FROM python:3.13-slim`; the audit machine runs 3.13.18. Windows tests run only in `windows-installer.yml` (nightly cron, tags, manual), not on push or pull request. The `macos` job runs only on manual dispatch (`ci.yml` `if: github.event_name == 'workflow_dispatch'`). On Windows the Lua tests and POSIX-mode tests skip, and `test_hours.py` skips without `tzdata` |
| User impact | A 3.13-only or Windows-only break reaches `main` and is found a night later, or at release |
| Risk | Hosted image runs an interpreter version no test job uses |
| Remediation | Add 3.13 to the matrix; add a Windows `tests` job on pull requests (pytest only); run the macOS job weekly |
| Dependencies | CI minutes |
| Effort | S |
| Acceptance | A pull request shows green jobs for 3.11, 3.12, 3.13 and Windows |
| Tests | The workflow change itself; `core/tests/test_docker_context.py` could assert the Dockerfile's Python is in the CI matrix |

### GF-17 Windows installer unsigned; build tools not hash-locked
| | |
|---|---|
| Evidence | `docs/RISKS.md` R16; `docs/SECURITY.md` "Maintainer actions still open" (GI-026, GI-101, GI-007); `windows/requirements-build.txt` header "NOT GENERATED YET"; `windows-installer.yml:78-86` falls back to unhashed installs with a warning; actions pinned by tag (`actions/checkout@v5`) |
| User impact | SmartScreen warnings; updates verified by sha256 from the same release only |
| Risk | A compromised release or build dependency is not detected by the client |
| Remediation | R1-R3 in the checklist: certificate, `python tools/lock_build_deps.py`, pin actions by SHA |
| Dependencies | A certificate (cost), a networked machine |
| Effort | M |
| Acceptance | One signed release published; an installed copy updates to it; the build installs with `--require-hashes` |
| Tests | `core/tests/test_windows_update_signing.py` (exists) |

### GF-21 Advisor never measured with a real model
| | |
|---|---|
| Evidence | `docs/ADVISOR_EVAL.md`: real-model runs "only on demand, never in tests"; checklist N5 open; `advisor/eval/` offline run uses the rule-based answer and scripted answers |
| User impact | Grounding quality with the model a user actually picks is unknown |
| Risk | Plausible but ungrounded advice; the `[unverified]` marker is the only defence and its false-negative rate with a real model is unmeasured |
| Remediation | Run the 40 scenarios with one local model (Ollama) and one hosted model; record pass rate, hallucination rate and latency in `docs/ADVISOR_EVAL.md`; repeat per release |
| Dependencies | A model; no key is needed for Ollama |
| Effort | M |
| Acceptance | A dated results table per provider; zero unverified amounts on the N5 question set, or the failures listed |
| Tests | `python3 -m goldintel.advisor.eval --provider ollama --json out.json` (exists); keep the JSON as a release artefact |

### GF-15 Benchmark tool misses pages and never enables the memo
| | |
|---|---|
| Evidence | `tools/bench_api.py:28-36` `PAGES` lacks `/api/opportunities`, `/api/disenchant`, `/api/inventory-health`, `/api/signals/*`, `/api/upgrades`, `/api/my-auctions`. `--warm` clears only `app._cache`; `services.MEMO_ENABLED` is switched on only by `serve()` (`services/__init__.py:69`), so the "second visit" numbers recompute everything. Default `--market forever.us.pvp.horde` and `--item 9100010` fit only the synthetic database |
| User impact | Performance claims in `docs/ARCHITECTURE.md` §4b cannot be reproduced as written on real data |
| Risk | Regressions on unlisted pages go unseen |
| Remediation | Take the page list from the warmer's seed plus the dashboard's navigation; enable the memo in `--warm`; default the market to `Services.default_market()`; print database size and row counts with the result |
| Dependencies | none |
| Effort | S |
| Acceptance | One command produces cold and warm numbers for every heavy page on any database |
| Tests | A smoke test in `core/tests/test_performance_paths.py` that `bench_api.PAGES` covers `CacheWarmer.seed`'s paths |

### GF-14 Three modules mix unrelated responsibilities
| | |
|---|---|
| Evidence | `api/server.py` (2,736 lines): the route table, the response cache and warm logic (`_cached`, `_store`, `_refresh_later`), 120 handler methods, cart helpers (`cart_view`, `_fit_capital`, `cart_extra`), the HTTP handler and `serve()`. `companion/importer.py` (1,895): SavedVariables import, the ack protocol, cart merge, and an HTTP push client with a file watcher (`push_export`, `watch`, lines 1821-1895). `web/app.js` (7,040): one global scope. `docs/ARCHITECTURE.md` §3 notes six lazy-import cycles (43 modules) |
| User impact | None directly; change risk and review cost |
| Risk | A handler edit can touch cache semantics; tests reach `app.js` internals by name |
| Remediation | The safe steps in `ARCHITECTURE_REFACTORING.md` (S-1..S-6): move, do not rewrite |
| Dependencies | `test_import_graph.py`, `test_routes_all.py`, `test_memo_shared.py` as nets |
| Effort | L in total; each step S |
| Acceptance | Per step: public names keep working, no new import cycle, the same tests pass unchanged |
| Tests | Existing guards; one new test per moved unit only where none exists |

### GF-22 Depth cost treats every stack as divisible
| | |
|---|---|
| Evidence | RISKS M3; `market/analysis.py`, `market/quote.py` walk the cheapest listings unit by unit |
| User impact | For non-commodity stacks the cost to buy N units is understated (you must buy whole stacks) |
| Risk | Understated buy cost on gear and old-style stacks |
| Remediation | Use the listing's `quantity` as the purchase unit when the item is not a commodity (the addon knows `GetItemCommodityStatus`; Blizzard's API separates `/commodities`) |
| Dependencies | Commodity flag per item in `item` |
| Effort | M |
| Acceptance | For a non-commodity item listed as 1×20 at 1g each, a 5-unit plan costs 20g and says so |
| Tests | Extend `core/tests/test_market_data.py`, `test_cart_check.py` |

### GF-23 Crafting rank ignores skill on Overview and craft time everywhere
| | |
|---|---|
| Evidence | RISKS M5 (`services/overview.py:167-172` ranks `cr["all"]`); cooldowns are used only by the budget plan and levelling (`crafting/budget.py:93-141`, `services/crafting.py:499`); the working copy adds `crafting/cooldowns.py` and `crafting/catalog_scan.py` (**in flight**) |
| User impact | "Best craft" on the first screen can be one the character cannot make |
| Risk | A misleading headline tile |
| Remediation | Rank the Overview tile over known, craftable recipes when a character is selected; otherwise label it "any recipe". Fold cooldown into gold per day (one craft per cooldown) |
| Dependencies | GF-05 for time |
| Effort | M |
| Acceptance | With a character selected, `best_craft.known` is true or the tile says why not |
| Tests | Extend `core/tests/test_crafting_catalog.py`, `test_dash_fixes.py` |

### GF-24 API responses have no schema contract
| | |
|---|---|
| Evidence | `core/tests/test_routes_all.py` docstring: each case "checks the status and a little of the answer"; `docs/API.md` is generated from the route table (`tools/gen_api_docs.py`) and lists paths, not payloads; the addon contract is prose (`docs/INGAME_TABS.md`) with per-section tests |
| User impact | None directly |
| Risk | A renamed field breaks the dashboard or the addon silently; the JS tests use hand-written payloads that can drift from the server's |
| Remediation | Record a key-and-type skeleton per GET route from the sample database and compare in a test (a golden file, regenerated on purpose); feed the JS tests from the same skeletons |
| Dependencies | none |
| Effort | M |
| Acceptance | Removing a field from a response fails one named test |
| Tests | New `core/tests/test_api_shapes.py` + `core/tests/fixtures/api_shapes.json`; extend `tools/web_test/load_app.js` to load fixtures |

### GF-25 Process memory on a large database is not bounded end to end
| | |
|---|---|
| Evidence | Measured: peak RSS 513 MB after building the heavy pages once on the 880 MB real-data copy, 600-650 MB after a second round (`ru_maxrss`; includes the 256 MB memory map and SQLite page cache). Bounded by bytes: response cache 96 MB, services memo 64 MB (`memsize.py`). Bounded by count only: `market/analysis.py:194` `_CACHE_MAX = 20_000` entries; `market/impact.py:67` 64 keys; `services._CROSS_MEMO`; scorecard memos. Not measured: the warm process (`api/warmproc.py`) holds a second copy |
| User impact | On an 8 GB laptop the app plus the warm process can hold over 1 GB |
| Risk | Swap on small machines |
| Remediation | Report RSS and each cache's estimated bytes on `/api/perf`; bound the analysis cache by bytes; measure the warm process |
| Dependencies | none |
| Effort | M |
| Acceptance | `/api/perf` shows RSS and per-cache bytes; a test holds the analysis cache under a byte limit |
| Tests | Extend `core/tests/test_memo_shared.py` or `test_perf_pass.py` |

---

## Low

### GF-18 Documentation drift
| | |
|---|---|
| Evidence | `docs/ARCHITECTURE.md` §3 diagram: "export schema 2; the importer reads 1 and 2" (code: 3 and 1-3); "about 130 routes" (147). `docs/RELEASE_CHECKLIST.md`: T1 counts "1,428 tests … 335 addon tests … 20" (ran here: 510 Lua, 111 JS; 1,447 pytest functions); N6 says "against the configured model", removed by GB-144; duplicate IDs C-44, C-45; "Known limitations" contradicts itself on realised farming sales; both it and `docs/ROADMAP.md` cite `AUDIT_MASTER_REPORT.md`, which is not in the repo. `docs/RISKS.md` R4 "deferred to 2026-11-17" is past. `fees.py:21` names a test file that does not exist (the guard is `test_fees_durations.py`). Windows tests run nightly too, not only at release |
| User impact | A release engineer follows stale instructions |
| Risk | Low |
| Remediation | Fix each line; extend `test_docs_current.py`'s stale-claim list with the schema number and route count |
| Dependencies | none |
| Effort | S |
| Acceptance | Each item corrected; the docs test fails on the old text |
| Tests | Extend `core/tests/test_docs_current.py::test_docs_have_no_known_stale_claims` |

### GF-19 `make_sample_db.py --help` creates a database named `--help`
| | |
|---|---|
| Evidence | `tools/make_sample_db.py:130` `build(sys.argv[1] if len(sys.argv) > 1 else "sample.db")`; a 3 MB SQLite file `--help` and a folder `--help-backups/` sit in the repository root (dated 2026-12-07, untracked) |
| User impact | Clutter; a risk of committing a database by accident |
| Remediation | Use `argparse`; delete the two stray paths (I did not: read-only) |
| Dependencies | none |
| Effort | S |
| Acceptance | `python3 tools/make_sample_db.py --help` prints usage and writes nothing |
| Tests | One case in `core/tests/test_tools.py` |
| Risk | Low |

### GF-20 No licence file
| | |
|---|---|
| Evidence | No `LICENSE*` in the repository root; `docs/audits/ISSUE_STATUS.md` GI-114 "USER ACTION" |
| User impact | Others cannot legally reuse or contribute; Blizzard API terms unconfirmed for redistribution of snapshots |
| Risk | Legal, low for personal use |
| Remediation | The maintainer chooses a licence for both repos and confirms the API terms |
| Dependencies | maintainer decision |
| Effort | S |
| Acceptance | `LICENSE` present in both repos; README states it |
| Tests | none |

### GF-26 Addon keeps its own copy of the cut table
| | |
|---|---|
| Evidence | `addon/GoldIntel/Data.lua:501-502` `CUT = { neutral = 0.15, horde = 0.05, alliance = 0.05 }`, used only when `GoldIntelData.fees` is absent (by design, GI-061) |
| User impact | None today |
| Risk | If the rates change, an addon without an app file keeps the old ones |
| Remediation | Keep; add the parity assertion if missing |
| Dependencies | none |
| Effort | S |
| Acceptance | A test fails when `fees.CUT_RATES` and the Lua table differ |
| Tests | `core/tests/test_fees_durations.py` (check it parses `Data.lua`; extend if not) |

### GF-27 Package data lists only `schema.sql`
| | |
|---|---|
| Evidence | `core/pyproject.toml` `[tool.setuptools.package-data]` has `"goldintel.db" = ["schema.sql"]` only; the package also reads `data/recipes.json.gz`, `data/event_playbook.json`, `guides/library.json`. The Windows build uses `--collect-data goldintel` (`windows-installer.yml:99`), so it is unaffected. Not verified: a `pip install` of the core |
| User impact | A wheel install would miss data files |
| Risk | Low (no supported install path uses a wheel) |
| Remediation | Add the three globs |
| Dependencies | none |
| Effort | S |
| Acceptance | A built wheel contains the data files |
| Tests | One case in `core/tests/test_version.py` or `test_docker_context.py` listing package data |

### GF-28 Lua tests on a dev machine run on 5.4 emulation
| | |
|---|---|
| Evidence | `tools/luarun.py` prefers liblua 5.1, falls back to 5.4 with `tools/addon_test/compat51.lua`; the audit machine has only liblua 5.4; CI installs 5.1 (`ci.yml:42-44`) and runs both |
| User impact | None |
| Risk | A 5.1-only syntax error is caught in CI, not locally (GB-173 was this class) |
| Remediation | Document `apt install liblua5.1-0` in `docs/CONTRIBUTING.md`; `tools/luarun.py` prints which Lua ran (it does in CI) |
| Dependencies | none |
| Effort | S |
| Acceptance | The runner's last line names the Lua version |
| Tests | none |

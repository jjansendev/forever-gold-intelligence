# Gold Intel: release readiness

Audited 2026-12-09, version 0.19.0. Two trees were looked at: commit `3870a5f` (the last commit) and the shared
working copy, which other workstreams were editing while I worked. Each result says which.

**Verdict: beta for personal use, as `docs/RELEASE_CHECKLIST.md` already says. Not ready to be called a solid
release:** the in-client verification of money-moving actions is unrecorded, the full test suite was not run on the
tree that will be released, and four High modelling gaps are open or in flight (`GOLD_INTEL_FINDINGS.md`).

Statuses: **passed** = I ran it and it passed; **failed** = I ran it and it did not meet its claim; **unverified** =
not run by me (reason given). A document's claim is never counted as passed.

## 1. Checks I ran

All from `/home/claude/forever-gold-intelligence` unless a path is given; `PYTHONDONTWRITEBYTECODE=1`. Machine:
2 CPUs, Python 3.13.18, Node 22.23.5, liblua 5.4 only (no Lua 5.1), shared with other agents (load 0.7-1.8).

| # | Check | Command | Tree | Result |
|---|---|---|---|---|
| 1 | Lint | `ruff check . --no-cache` (ruff 0.16.9) | working copy, 14:07 UTC | passed: "All checks passed!" |
| 2 | Type ratchet | `python3 tools/mypy_ratchet.py` | working copy | passed: "mypy: 318 errors (baseline 318)" |
| 3 | One version | `python3 tools/check_version.py` | working copy | passed: "version 0.19.0 everywhere" |
| 4 | API reference current | `python3 tools/gen_api_docs.py --check` | working copy | passed: exit code 0 |
| 5 | Lua structural lint | `python3 tools/lua_lint.py` | working copy | passed: "116 file(s), 0 with problems" |
| 6 | Addon Lua tests | `python3 tools/luarun.py` | working copy | passed: "addon tests: 510 passed, 0 failed" (Lua 5.4 with the 5.1 emulation layer; 25 s) |
| 7 | Dashboard JS tests | `node tools/web_test/test_<name>.js` for the 9 files | working copy | passed: 40 + 4 + 19 + 8 + 6 + 3 + 4 + 20 + 7 = 111 of 111 |
| 8 | Structural pytest subset | `cd core && python3 -m pytest -q -p no:cacheprovider tests/test_import_graph.py tests/test_db_strict.py tests/test_migrations.py tests/test_csrf.py tests/test_fees_durations.py tests/test_docs_current.py tests/test_version.py tests/test_local_auth.py` | working copy, 14:08 UTC | passed: "84 passed in 36.09s" |
| 9 | Hot query plans on real data | `plans.plan_check(conn)` on a copy of `/tmp/econ/econ.db` and of `/tmp/audit/perf.db` | `3870a5f` | passed: 34 hot queries, 0 with a full scan of a big table, on both |
| 10 | Cold page timings | `tools/bench_api.py` and a wrapper around `App.dispatch` (see `PERFORMANCE_FINDINGS.md`) | `3870a5f` | measured; see "failed" row F2 |

## 2. Failed checks

| # | Check | What happened | Finding |
|---|---|---|---|
| F1 | Working copy importable throughout | At 14:12 UTC `from goldintel.api.server import App` raised `ImportError: cannot import name 'INJECTION_REMOVED' from 'goldintel.advisor.grounding'`, and `market/expiry.py` logged "deposit formula fit failed: cannot import name 'deposit_estimate'". Both were mid-edit states of other workstreams and had cleared by 14:20. Not a defect of `3870a5f` | Run the whole suite on the integrated tree (step 0.10 of the roadmap) |
| F2 | "All pages, cold, total 0.6 s", Overview 0.16 s (`docs/ARCHITECTURE.md` §4b) | Not reproduced. At `3870a5f` on the 364 MB synthetic copy: Overview 2.6 s, Neutral ⇄ Faction 2.0 s, Briefing 0.9 s, Flips 0.7 s. On the 880 MB real-data copy: Overview 4.8-5.8 s, Briefing 5.3-5.8 s, Flips 3.2-4.7 s, Crafting 2.2-3.2 s. Different databases and a shared machine; the documented figure still cannot be claimed today | GF-08 |
| F3 | Guard test named in code exists | `core/goldintel/fees.py:21` names `tests/test_fees_single_source.py`; `pytest tests/test_fees_single_source.py` → "file or directory not found". The guard itself exists in `core/tests/test_fees_durations.py` and passed in check 8 | GF-18 |
| F4 | Data repo fetcher equals the app's copy | `cmp` of `fetch.py` and `lifecycle.py` between `/home/claude/gold-intel-database` (`main`, `735d8bc`) and `data-repo/`: both differ | GF-09 |

## 3. Unverified checks

| Check | Why not | Who can |
|---|---|---|
| Full `pytest core/tests` (1,447 test functions at `3870a5f`) | Brief: about 6 minutes on a machine shared by six agents; the tree was changing | Lead, at integration |
| Timing tests (`-m perf`) | Same | Lead |
| Lua tests on real Lua 5.1 | No liblua 5.1 on this machine; CI installs it | CI |
| UI smoke (`tools/ui_smoke.js`), `tools/cart_ui_check.js` | Needs Playwright and Chromium (not installed; no package network) | CI job `ui-smoke` |
| Docker image build | No Docker engine | CI job `docker` |
| Windows build, tests, installer, self-test | No Windows | `windows-installer.yml` |
| macOS suite and `swiftc -typecheck` | No Mac | CI job `macos` (manual) |
| Everything under "Open" in `docs/RELEASE_CHECKLIST.md` (client, network, Mac, hosted) | Needs the WoW client, credentials or a platform | `IN_CLIENT_VERIFICATION.md` |
| Parity tests on the published data branch | Needs the `data` branch checkout | CI job `parity` |

## 4. By category

### Functional integrity
| Item | Status | Basis |
|---|---|---|
| Structure guards (import graph, STRICT tables, migrations, fee single source, docs, version) | passed | check 8 |
| Addon logic against the WoW mock | passed | check 6 |
| Dashboard unit behaviour | passed | check 7 |
| Every API route has a test case | unverified (not run) | `core/tests/test_routes_all.py` exists |
| End-to-end addon → app → API | unverified (not run) | `core/tests/test_e2e_perf.py` exists |
| Behaviour in the real client | unverified | GF-06 |

### Numerical correctness
| Item | Status | Basis |
|---|---|---|
| One AH cut table, 5% / 15% | passed (guard ran) | `test_fees_durations.py` in check 8; `fees.py` `CUT_RATES` read |
| Hand-worked calculation examples (checklist T4) | unverified (not run) | `test_crafting_and_fees.py`, `test_engine_logic.py` exist |
| Deposit in profit | open | GF-02 (in flight) |
| Flip coverage | open | GF-01 (in flight) |
| Share of sales | open | GF-03 (in flight) |
| Missing value → 0 in money paths | open | GF-13 |
| Durations table | unverified in client | GF-11 |
| Shared history computed by the same rules as local rollups | failed (F4), remote not verified | GF-09 |

### Security
Read = I read the code named. None of the security tests were run by me except `test_csrf.py` and
`test_local_auth.py` (check 8, passed).

| Item | Status | Basis |
|---|---|---|
| Local API authentication | passed (tests ran) | `api/localauth.py`: install secret, one-time login link, cookie `HttpOnly; SameSite=Strict` (line 190-191), constant-time compare (line 137); `test_local_auth.py` |
| CSRF and Origin rules | passed (tests ran) | `api/httpguard.py`; `test_csrf.py` |
| Remote deployment authentication | read | `api/server.py` `serve()`: a non-local bind exits without `GOLDINTEL_API_TOKEN` or with one shorter than `MIN_TOKEN_LEN`; bearer compare in `httpguard.py:60`. Tests not run. Hosted checks D2, D3 open |
| Remote LAN view | read | `api/remote.py`: 8-digit PIN, 10-minute expiry, hashed, `compare_digest`; plain HTTP by design. `test_remote_hardening.py` not run |
| Input validation | read | `api/inputs.py`; body caps `MAX_JSON_BODY` 16 MiB and 128 MiB for the two raw import routes (`httpguard.py:31-34`, `server.py:66`); SavedVariables parser is a whitelist data parser (`companion/svparser.py`). `test_input_fuzz.py`, `test_import_poison.py` not run |
| HTTP protections | read | `httpguard.SECURITY_HEADERS`: `nosniff`, CSP `default-src 'self'` with `frame-ancestors 'none'`, `X-Frame-Options: DENY`, `Referrer-Policy`; a connection-slot limit in `make_handler` (`server.py:2540`). Note: CSP allows `style-src 'unsafe-inline'` |
| Secret storage | doc + read | `secrets_store.py` (Keychain through stdin, or `settings.env` 600). Mac Keychain behaviour unverified (R4) |
| Logging | doc | `logsetup.py` masks key names listed at line 30. `test_logging_setup.py` not run |
| Backup and restore | read | `backup.py`: keep 5 (3 for big databases), status file, restore request; pre-migration backup. Backups are plain SQLite copies, not encrypted; folder 700, files 600 (doc: SECURITY.md GB-104). `test_backup.py`, `test_backup_db_safety.py` not run |
| AI provider credentials | read | `advisor/providers.py`: keys from the environment only (`ANTHROPIC_API_KEY`, `OPENAI_API_KEY`); Ollama local by default. What the advisor sends to a provider: `docs/PRIVACY.md` (doc) |
| Export and privacy | doc | `privacy.py`, `docs/PRIVACY.md`: shared sales are opt-in; other players' names pseudonymised with a key outside the database. `test_secrets_privacy.py` not run |
| Update integrity | open | Windows installer unsigned, sha256 only; build tools not hash-locked; actions pinned by tag (GF-17) |
| Shared data trust | read | `sources/hub.py`: raw.githubusercontent.com only, sha256 per payload; `hub_validate.py` value checks. Integrity, not authenticity |

### Performance
| Item | Status | Basis |
|---|---|---|
| Hot query plans | passed | check 9 |
| Cold first paint, real-size database | failed against the documented figure | F2, GF-08 |
| Cached revisit | measured | Overview 4 ms from the services memo on the real-data copy (`PERFORMANCE_FINDINGS.md`) |
| Addon frame cost | measured in the mock only | `tools/luarun.py` output: "full scan 60000 rows: 1037 ms CPU (17.3 us/row), 123 frames"; real client unverified (C-100) |
| Memory | measured, no limit defined | peak RSS 513-650 MB on the real-data copy (GF-25) |

### Compatibility
| Item | Status | Basis |
|---|---|---|
| Python 3.11, 3.12 | unverified by me; CI matrix | `.github/workflows/ci.yml:26` |
| Python 3.13 | partly passed | every check above ran on 3.13.18; not in the CI matrix although `Dockerfile:2` uses `python:3.13-slim` (GF-16) |
| Windows | unverified | tests run in `windows-installer.yml` only (nightly, tags, manual); Lua and POSIX-mode tests skip there |
| macOS | unverified | CI job is manual; R4, R5 open |
| WoW: Forever client interface | read | `addon/GoldIntel/GoldIntel.toc`: `## Interface: 16001`; live load partly checked on 2026-11-24 (doc: checklist A1) |
| Lua 5.1 | unverified here | CI runs real 5.1; local run was 5.4 emulation (GF-28) |
| TOC load order | read | `Core.lua` first, `Press.lua`, `Diagnostics.lua`, `GoldIntelData.lua`, `Data.lua` … tabs last; `tools/addon_test/test_loadtime.lua`, `test_new_files_missing.lua` passed inside check 6 |
| Schema migrations | passed (subset) | `test_migrations.py`, `test_db_strict.py` in check 8; opening a migration-16 database with `3870a5f` migrated it and served pages (copy of `/tmp/audit/perf.db`). Real 0.17.2 database upgrade unverified (C-88) |
| Addon export formats 1-3 | read | `importer.py:63`; `test_schema_compat_roundtrip.py` not run |

## 5. Critical risks

1. **Unverified client behaviour on actions that spend gold** (GF-06): next-action key, buy quantity on a busy AH,
   commodity rows holding your own units, post confirmation.
2. **In-flight changes to numbers** (GF-01, GF-02, GF-03): each alters displayed profit and ranking; they need the
   before/after examples the brief asks for, and the full suite on the merged tree.
3. **First paint after the flip scan is widened** (GF-08): the working copy's `/api/flips` measured 6.9 s cold on the
   real-data copy at 14:20 UTC (3.2-4.7 s at `3870a5f`), and 28-47 s per page in an earlier mid-edit state.
4. **Assumed durations and deposit refund** (GF-11, GF-02) under every demand and expiry number.
5. **Unsigned Windows updates** (GF-17).

## 6. Recommended next steps

1. Integrate, then run the whole gate once: `cd core && python3 -m pytest -q -p no:cacheprovider`, `python3 tools/luarun.py`,
   the nine JS files, `ruff check .`, `python3 tools/mypy_ratchet.py`, `python3 tools/gen_api_docs.py --check`,
   `python3 tools/check_version.py`, and CI for Lua 5.1, UI smoke, Docker.
2. Re-measure cold `/api/flips`, `/api/overview`, `/api/crafting` on a real-size copy after integration (commands in
   `PERFORMANCE_FINDINGS.md`) and set a budget.
3. Run the "release blocked until" set of `IN_CLIENT_VERIFICATION.md` and commit the results.
4. Compare the published data repo's `fetch.py` and `lifecycle.py` with `data-repo/` (GF-09).
5. Fix the stale lines in `docs/ARCHITECTURE.md`, `docs/RELEASE_CHECKLIST.md`, `docs/RISKS.md`, `fees.py` (GF-18).
6. Delete the stray `--help` database and `--help-backups/` folder from the repository root (GF-19).

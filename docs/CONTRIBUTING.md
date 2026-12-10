# Contributing

## Ground rules
1. **No invented game data.** Every recipe, price, drop rate or coordinate needs a source and a verification tier. Test fixtures use synthetic item IDs ≥ 9,000,000 and names starting with "Test" or "Sample".
2. **No silent fallbacks.** A missing value is `None`/`null` plus a reason. It is never `0` or an old value presented as current.
3. **Copper integers** for money. **Unix ms UTC** for time.
4. **Keep the core stdlib-only.** Optional integrations live behind environment flags.
5. **Never copy code** from TSM, Auctionator, Gold Capped or gold-forever (all-rights-reserved). Credit Everloot (CC BY-SA 4.0) wherever its data is shown.

## Workflow
What CI runs on every push and pull request (`.github/workflows/ci.yml`), from the repo root:
```bash
python3 -m pytest -q core/tests                 # unit, integration, e2e, perf budget
python3 tools/luarun.py                         # the addon's Lua tests (needs liblua 5.4)
ruff check .                                    # rule set F (ruff.toml); must stay clean
python3 tools/mypy_ratchet.py                   # fails only on type errors not in core/mypy-baseline.txt
python3 tools/check_version.py                  # one version everywhere (the addon TOC)
python3 tools/gen_api_docs.py --check           # docs/API.md lists every route
```
After fixing type errors, shrink the baseline with `python3 tools/mypy_ratchet.py --update` (never grow it to make a
change pass). After adding or changing a route, run `python3 tools/gen_api_docs.py`. To release a new version, change the
TOC's `## Version:` line and run `python3 tools/check_version.py --write`.

Also useful:
```bash
python3 tools/lua_lint.py addon/GoldIntel/*.lua  # structural Lua check
python3 tools/make_sample_db.py /tmp/s.db && (cd core && python3 -m goldintel.cli --db /tmp/s.db serve &)
BASE=http://127.0.0.1:8765 AUTH_FILE=/tmp/local-auth.key node tools/ui_smoke.js   # needs Playwright; AUTH_FILE = local-auth.key beside the database
```

### Dashboard checks (contrast, responsive layout, accessibility)
Three permanent checks guard the design system (`docs/audits/UI_DESIGN_SYSTEM.md`). Each exits 1 when a failure is new
or larger than the recorded baseline in `tools/ui_baseline.json` (one section per script), so a change can never make
things worse unnoticed. The baseline is empty today: every failure is a regression.
```bash
python3 tools/ui_contrast.py        # token contrast from web/app.css (+ the addon's mirrored values); no browser needed
                                    # also runs under pytest (core/tests/test_ui_checks.py)
export BASE=http://127.0.0.1:8765 AUTH_FILE=/tmp/local-auth.key PLAYWRIGHT_PATH=$(npm root -g)/playwright   # [CHROME=/usr/bin/google-chrome]
node tools/ui_responsive.js         # every route at 1440/1024/768/390: page overflow, top bar off-screen, strip overlap,
                                    # sidebar scroll at 1440x900 (WIDTHS=, ROUTES=, SHOTS=<dir> for screenshots)
node tools/ui_a11y.js               # every route at 1440: rendered-text contrast, unnamed controls and tables, skip link,
                                    # focus after navigation, info-dot text on focus, side-panel role (VERBOSE=1 for detail)
```
Both browser checks need a running server with a sample database (`tools/make_sample_db.py`; `ITEM=<id>` names an item
that exists in it, default 9000001). If you fix a failure, lower the baseline with `--record` and review the diff of
`tools/ui_baseline.json`; never record a baseline to make a regression pass.

## Adding a data source
Write a parser in `ingest/parsers.py` that returns a `ParsedBatch` and never touches the database. Register it in `PARSERS`, give the source a reliability in `models.SOURCE_RELIABILITY` and a freshness window in `market/history.STALE_AFTER_MS`, then add recorded-response tests in `tests/test_sources.py`.

## Schema changes
New tables and indexes: `CREATE ... IF NOT EXISTS` in `db/schema.sql`; new columns: `ADDED_COLUMNS` in `db/repository.py`.
Anything that rewrites data or rebuilds a table is a numbered step in `MIGRATIONS` (the database is backed up first, the step
runs in one transaction). Leave `SCHEMA_VERSION` (the baseline, 6) alone, bump `MIGRATE_REV` when `migrate()` changes in a
way those lists don't show, and document the change in `DATABASE.md`.

# Contributing

## Ground rules
1. **No invented game data.** Every recipe, price, drop rate or coordinate needs a source and a verification tier. Test fixtures use synthetic item IDs ≥ 9,000,000 and names starting with "Test" or "Sample".
2. **No silent fallbacks.** A missing value is `None`/`null` plus a reason. It is never `0` or an old value presented as current.
3. **Copper integers** for money. **Unix ms UTC** for time.
4. **Keep the core stdlib-only.** Optional integrations live behind environment flags.
5. **Never copy code** from TSM, Auctionator, Gold Capped or gold-forever (all-rights-reserved). Credit Everloot (CC BY-SA 4.0) wherever its data is shown.

## Workflow
```bash
cd core && python3 -m pytest -q                       # unit, integration, e2e, perf budget
python3 ../tools/lua_lint.py ../addon/GoldIntel/*.lua  # structural Lua check
python3 ../tools/make_sample_db.py /tmp/s.db && python3 -m goldintel.cli --db /tmp/s.db serve &
BASE=http://127.0.0.1:8765 node ../tools/ui_smoke.js   # needs Playwright
```

## Adding a data source
Write a parser in `ingest/parsers.py` that returns a `ParsedBatch` and never touches the database. Register it in `PARSERS`, give the source a reliability in `models.SOURCE_RELIABILITY` and a freshness window in `market/history.STALE_AFTER_MS`, then add recorded-response tests in `tests/test_sources.py`.

## Schema changes
Edit `db/schema.sql` with `CREATE TABLE IF NOT EXISTS`, bump `SCHEMA_VERSION`, and document the change in `DATABASE.md`.

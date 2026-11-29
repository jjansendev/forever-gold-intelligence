# 14 — Gap files and test-suite quality

Agent: **gapfiles**. Target: `/home/claude/bughunt/src` (snapshot of main @ f739b56, read-only). Work dir and
reproduction scripts: `/home/claude/bughunt/work/gapfiles/`. Port 8872 was reserved but no server was needed:
every reproduction calls the modules or `App.dispatch` in-process.

Scope: every file that AUDIT_PROGRESS.md listed as "pending — GAP", "partially / only partly read", "only
grep-audited" or "excluded only", **except `core/goldintel/services.py`** (another agent has it). Then a review of the
assertions of the whole test suite: 90 Python test files and 38 Lua files under `tools/addon_test`.

Known issues are cited by their GB id from `10_MASTER_BUG_REGISTER.md` and are not reported again.

## Summary

- **Findings:** 15 GAP findings (0 Critical, 0 High, 3 Medium, 8 Low, 4 Info) and 7 TEST-Q findings (1 High, 1 Medium,
  2 Low, 3 Info).
- **Top findings:**
  1. **TEST-Q-001 (High).** CI checks out the repo shallow (depth 1). On a shallow clone
     `test_every_historical_schema_migrates_to_the_current_shape` is not skipped, and it fails with `assert 1 >= 30`.
     The "Tests" job, and the Windows release gate that reuses it, should therefore be red on every run. I reproduced
     this on a local depth-1 clone. Real GitHub run history was not checked (no network allowed).
  2. **GAP-001 (Medium).** A cart line saved while its item isn't live is priced at the trust model's `max(median,
     last seen)`. Re-check then compares against the raw last price. With no new data, the line is flagged
     `moved_down` and its `profit_now` is inflated.
  3. **GAP-003 (Medium).** The advisor's money-grounding check counts any number in the tool results as evidence.
     "1g" is "verified" by any number from 1 to 19,999 (a count, `days_of_history` 30, an item id), and "5s" by any
     number from 401 to 599. Invented round amounts therefore pass without the `[unverified]` mark.
  4. **GAP-002 (Medium, POTENTIAL).** Upgrades-for-you maps the game's hit, crit, defense, dodge, parry and block
     ratings to `*_rating` keys, and no stat weight has those keys. When an item is scored from the game's own stats
     (the preferred source), those stats count for nothing. The same item scored from the client files gets them,
     so the "upgrade" rows are skewed.
  5. **GAP-004 (Low).** When the in-game crafting section is over its size budget, it rebuilds the full
     19 MB `Services.crafting(catalog=True)` up to 3× per house. That is 6 calls for 2 houses (measured). It
     amplifies GB-047 and GB-048.
  6. **TEST-Q-002 / TEST-Q-003.** Two tests lock in known defects: `test_strategy_v2.py:227` (GB-057) and
     `tools/addon_test/test_tabs.lua:142` (GB-156).
- **Exclusions re-checked:**
  - `sources/blizzard.py`: the exclusion reason ("companion/security scope") didn't hold, because no one had read it.
    It is now inspected (GAP-008 touches it).
  - `crafting/budget.py`: the exclusion reason ("covered by audit2 and tests") didn't hold. It is now inspected
    (GAP-012).
  - `web/app.css`: the exclusion holds (style only). I still ran a selector cross-check against `app.js` and
    `index.html`: every class the JS emits has a rule, or is built dynamically (`q0..q5`, `t-*`, `sev-*`), except
    `table-box`, which has no rule (harmless). No finding.
- **Binary and data assets:** all are valid and referenced.
  - `recipes.json.gz`: the sha256 of the decompressed file equals `recipes.meta.json`. It passes
    `hub_validate.check_recipes`, and it imports into a fresh DB in 0.26 s (2,510 recipes, 19,403 catalogue items).
    Script `g09_bundled.py`.
  - `macos/icon.png`: a 1024×1024 RGBA PNG, used by `macos/install.command:163-164`.
  - `windows/icon.ico`: 7 sizes, used by `installer.iss:22` and the PyInstaller `--icon`.
  - `guides/library.json`: valid; 9 sources and 10 guides; every guide's source exists; the ids are unique.
- **Empty `__init__.py`:** 11 files are 0 bytes (core, advisor, api, companion, crafting, db, farming, flipping,
  guides, ingest, ledger, market, sources). `gear/__init__.py` holds only a docstring. None has side effects.
  `companion/ingame/__init__.py` (9 KB) is the section framework, already inspected by integration.

## Findings

### GAP-001 · Cart re-check flags a line priced from a non-live quote as "moved down" with no new data, and inflates its profit
- **Severity:** Medium. **Classification:** CONFIRMED (repro run, real `cartcheck` functions with a stubbed price
  source).
- **Location:** `core/goldintel/cartcheck.py:109-114` (`fill_prices`), `:170-183` (`recheck`); `market/quote.py:271-286`.
- **Reproduction:** `python3 work/gapfiles/g01_cart_recheck.py` →
  `saved price: 10000 basis: median` then
  `recheck (same data, same instant): now=None last=8000 change=-0.2 flags=['stale', 'moved_down'] buy_now=10000 profit_now=4750`.
- **Expected:** re-checking against unchanged data reports no move.
- **Actual:**
  - `fill_prices` stores the trust model's buy price for an item that isn't live: `max(median, last seen)`, here the
    10,000c median.
  - `recheck` compares `p["value"] or p["last"]` (the raw 8,000c last price) with that stored price. Result: a −20 %
    change, a `moved_down` flag, and a `profit_now` 2,000c/unit higher than planned.
  - The same check's `buy_now` field (from the quote) still says 10,000.
- **Impact:** every cart line priced while not live, whose median exceeds its last price, shows a false price drop
  and an inflated expected profit on "Re-check prices". That is a money-misleading display (GI-002 territory).
- **Suggested fix:** in `recheck`, compare like with like: use the quote's `buy` value (`q.value`) when the line was
  priced from it (`basis`), or store the raw value alongside.

### GAP-002 · Upgrades for you: hit, crit, defense, dodge, parry and block from the game's own stats are never scored
- **Severity:** Medium. **Classification:** POTENTIAL.
  - The key mapping and the scoring gap are CONFIRMED by repro.
  - Whether Forever's `GetItemStats` reports these stats as `ITEM_MOD_*_RATING_SHORT` is UNVERIFIED (new in-client
    check below).
- **Location:** `core/goldintel/gear/rules.py:159-167` (`INGAME_STAT` → `hit_rating`, `crit_rating`, `def_rating`);
  `gear/itemstats.py:188-191`; `gear/upgrades.py:59-63`. The weights at `rules.py:174-205` use `hit`, `crit`, `def`,
  `dodge`, `parry`, `block`.
- **Reproduction:** `python3 work/gapfiles/g02_ingame_hit.py`, a Warrior/Arms item with 10 Str and +1 hit:
  - client files: score 26.5 (`hit` 15 points);
  - game stats: score 11.5, `unscored: ['hit_rating']`;
  - Protection with defense: `unscored: ['def_rating']`.
- **Expected:** an item scores the same whichever source its stats come from.
- **Actual:** the in-game source, which is preferred whenever the addon has read the item (`upgrades.py:257,354`),
  drops these stats. A worn item with +hit or +defense scores too low, so AH items look like bigger upgrades than
  they are, and the reverse for candidates.
- **Impact:** a wrong "upgrade per gold" ranking that leads to gear purchases.
- **Suggested fix:** map the in-game rating keys to the weight keys the client-file path uses (Classic ratings are
  percentages), or add weights for the `_rating` keys.
- **In-client check (new):** `/dump C_Item.GetItemStats(link)` on an item with "Improves your chance to hit by 1%"
  and one with "+N Defense". Record the keys and values.

### GAP-003 · Advisor grounding treats any small number in the tool results as proof of a round amount
- **Severity:** Medium. **Classification:** CONFIRMED (repro run).
- **Location:** `core/goldintel/advisor/advisor.py:228-251` (`_numbers`, `_matches`); used by `render_amounts`
  (:276-294), `prune_unverified` and `_enforce_grounding`.
- **Reproduction:** `python3 work/gapfiles/g05_grounding.py`.
  - Tool results: `{"evaluated": 412, "days_of_history": 30, "limit": 5, "item_id": 14047}`, with no money at all.
  - Text: "Buy Runecloth at 1g and sell at 2g for 1g profit each. Thorium is 5s cheaper. Expect 15g a day."
  - Output: only `15g` is marked `[unverified]`. `1g`, `2g` and `5s` pass. Output saved in `g05_grounding.out`.
- **Expected:** an amount is grounded only by a money value it rounds from.
- **Actual:**
  - `_matches` accepts a whole-gold amount if any number in the results is within 10,000c of it, and a whole-silver
    amount if any number is within 100c.
  - `_numbers` collects every int and float in the results: counts, days, limits, item ids, confidences.
  - So "1g" is grounded by any number 1..19,999, "2g" by 10,001..29,999 (most Classic item ids), and "5s" by
    401..599.
- **Impact:** the main safeguard against made-up prices in LLM answers ("Use ONLY numbers ...", the `[unverified]`
  mark, suggestion pruning) passes invented round prices, which are the most common kind.
- **Suggested fix:** collect only money-typed fields (copper-valued keys), and apply the rounding slack only
  relative to the value itself (e.g. ≤ 0.5 % or the display rounding of that value).

### GAP-004 · In-game crafting section rebuilds the full crafting result up to 3× per house when over budget
- **Severity:** Low. **Classification:** CONFIRMED (repro run on the synthetic sample DB).
- **Location:** `core/goldintel/companion/ingame/crafting.py:112-113` (`_crafts` calls
  `svc.crafting(market_id, catalog=True)`), `:281-291` (budget loop: `_crafts` again for each smaller `PER_PROFESSION`,
  `_plans` again).
- **Reproduction:** `python3 work/gapfiles/g06_craft_rebuilds.py` →
  - `within budget: crafting() calls = 2` (2 houses);
  - `over budget: crafting() calls = 6 [186.0, 219.7, 190.1, 188.7, 213.4, 186.8] ms each`.
- **Expected:** one crafting build per house per data-file build. The size cut only re-slices rows already computed.
- **Actual:**
  - `Services.crafting(catalog=True)` (19.4 MB) is never memoised (GB-047), so every retry recomputes it in full.
  - PERF-002 measured 2.37 s per call on the real-size DB. That gives about 7 s per house per over-budget build, on
    top of GB-048's data-file cost, and the planner (`svc.leveling`) is also run twice.
- **Impact:** a longer in-game data-file build (GB-048) on accounts with many recipes, which are exactly the ones over
  budget.
- **Suggested fix:** call `svc.crafting` once per house in `build()` and pass the result to `_crafts(…, per)`.
  Re-slice the plans instead of recomputing them.

### GAP-005 · Craft Tracker drops crafted open stock when no latest holding snapshot contains the item, whenever that snapshot was taken
- **Severity:** Low. **Classification:** CONFIRMED (code analysis).
- **Location:** `core/goldintel/crafting/tracker.py:186-191`; feeds `inventory_health.py:123-128` ("aged stock").
- **Expected (docstring :11-13):** open stock is "capped at what your characters still hold once the addon has
  recorded that after the craft".
- **Actual:**
  - `if h is None or h["at"] > newest: qty = min(qty, h["qty"] if h else 0)` sets qty to 0 whenever the item is in no
    latest per-place snapshot.
  - That includes the case where every latest snapshot predates the craft. Example: the craft is logged, but no
    bag/bank snapshot has been taken since.
  - The crafted units disappear from "open stock", "open_cost", "expected profit" and Inventory health's aged list.
- **Suggested fix:** cap only when a snapshot newer than the craft exists, i.e. compare against the newest snapshot
  time overall, not the item's (absent) entry.

### GAP-006 · Upgrades: "below typical price only" filter runs after the per-slot quota, so slots show fewer rows than they could
- **Severity:** Low. **Classification:** CONFIRMED (code analysis).
- **Location:** `core/goldintel/gear/upgrades.py:462-479`.
- **Actual:**
  - `per_slot[slot] += 1` and the `MAX_PER_SLOT` (15) cut happen before the `discount_only` check, so rows the
    filter then removes still use up the slot's quota.
  - With the filter on, a slot whose 15 best rows by gain per gold aren't discounted shows nothing, even if
    discounted upgrades exist further down.
  - `excluded["not below its typical price"]` also under-counts.
- **Suggested fix:** apply the discount filter before counting toward `per_slot`.

### GAP-007 · Guide feed: "gold per hour" claims parsed from titles drop thousands
- **Severity:** Low. **Classification:** CONFIRMED (repro run).
- **Location:** `core/goldintel/guides/service.py:155`.
- **Reproduction:** `python3 work/gapfiles/g08_guides.py`:
  - "1,200 gold/hr" → 2,000,000c (200g);
  - "10000g/h" → 0;
  - "1.5k gold an hour" → none;
  - "300 gold per hour" → 300g (correct).
- **Impact:** the guide list stores and shows wrong "creator's claim" figures (not used in money calculations).
- **Suggested fix:** anchor the number (`(?<![\d,.])`), accept thousands separators and `k`, and skip implausible
  values.

### GAP-008 · Own-house sync ignores the region of a matched house
- **Severity:** Low. **Classification:** POTENTIAL (code analysis; only when a character's region ≠
  `GOLDINTEL_REGION`, default `us`).
- **Location:**
  - `core/goldintel/sources/own_sync.py:56-65` (`house_ids` takes every verified alias of the market, any region
    prefix);
  - `:119-123` (`house_market(repo, client.region, hid, "")`, `client.house_raw(rid, hid, …)`);
  - `api/server.py:2512` (client region from the environment);
  - `sources/blizzard.py:107-118`.
- **Actual:** for an `eu:house:N` alias, the US API's house N is downloaded. The alias `us:house:N` isn't verified,
  so the data goes to a new provisional `forever.us.house-N` market. `decide()` still sees the EU market as stale and
  fetches again every hour.
- **Suggested fix:** keep the alias region in `house_ids`, and use a client for that region (or skip the house with a
  reason).

### GAP-009 · Scorecard replay has look-ahead in its candidate set and its demand gate
- **Severity:** Low. **Classification:** HIGH CONFIDENCE (code analysis).
- **Location:** `core/goldintel/flipping/scorecard.py:254-256`, `:264-268`, `:323-324`.
- **Actual:**
  - The replayed items are the most-listed items of the last 30 days. That is chosen with today's knowledge, so it
    has survivorship bias over a 120-day replay.
  - `demand_known=key in sold` is true if the item has any demand row in the whole replay window, including days
    after the signal day. The docstring claims "on each day a rule only sees the days before it".
- **Impact:** the replay verdicts that demote a rule (hide it on the Flipping page, suppress its alerts) can rest on
  future information.
- **Suggested fix:** pass `demand_known` from `sold` days before `d`, and pick candidates per replay day, or say in
  the notes that they are today's candidates.

### GAP-010 · `POST /api/cart/recheck` writes outside the user-write path
- **Severity:** Low. **Classification:** CONFIRMED (code analysis).
- **Location:** `core/goldintel/api/server.py:1749-1751` (`s.repo.set_setting("cart.check", res); s.repo.commit()`).
  Compare `save_cart` at :1702-1716 (`self._user_write(...)`).
- **Actual:** the re-check result is written directly, not through `_user_write`, so it isn't retried while the DB
  is busy. A lock error answers 500, and the write competes with the writer queue (GB-043). This is a further instance
  of GB-098.
- **Suggested fix:** wrap the write in `self._user_write(s, …, "cart check")`.

### GAP-011 · `tools/bench_api.py` "cold" timings reuse the services memo; one page is never timed
- **Severity:** Low (tooling). **Classification:** CONFIRMED (repro run).
- **Location:** `tools/bench_api.py:56` (clears only `app._cache`), `:26` (`/api/shopping-list&items=`).
- **Reproduction:**
  - `python3 work/gapfiles/g04_bench_check.py sample.db` (sample DB built with `tools/make_sample_db.py`):
    `/api/flips` takes 122.5 ms, then 2.0 ms after `_cache.clear()`. The `services._MEMO` heavy-result memo
    survives.
  - `bench_api.py sample.db`: the shopping-list row is `ERROR items=recipeId:count,... is required` (0 ms).
- **Impact:** benchmark numbers for pages after the first are warm, not cold as documented, and they understate page
  cost. The perf reports used their own scripts (08: `bench_routes.py`), so no published figure is affected.
- **Suggested fix:** call `services.bump_settings_epoch()` (or set `MEMO_ENABLED[0] = False`) per page, and give the
  shopping-list page a real `items=` value.

### GAP-012 · Budget plan stops silently at 20,000 crafts and costs O(steps × recipes × reagents)
- **Severity:** Info. **Classification:** CONFIRMED (repro run, synthetic vendor-material recipes).
- **Location:** `core/goldintel/crafting/budget.py:163` (`while steps < 20_000`).
- **Reproduction:** `python3 work/gapfiles/g07_budget_perf.py`. A 5,000g budget gives `crafts planned 20000` with
  most of the budget unspent and nothing in `limited`. It takes 0.99 s with 50 recipes and 4.58 s with 200, inside
  `GET /api/crafting?budget=…`.
- **Suggested fix:** report "stopped at the planning limit" in `limited`, and add crafts in batches when the best
  line's marginal gain is constant.

### GAP-013 · `memsize.approx_size` samples the head of long lists
- **Severity:** Info. **Classification:** CONFIRMED (repro run).
- **Location:** `core/goldintel/memsize.py:12-14`.
- **Reproduction:** `python3 work/gapfiles/g03_memsize.py`.
  - 70 small rows then 10 large ones: approx 1,282 B vs 1,000,651 B of JSON. `o[::n//32][:32]` covers only the first
    ~64 of 80 items.
  - Escaped strings: ratio 0.30. A dict of 20k rows: ratio 1.53, 74 ms (dicts are never sampled).
- **Impact:** the memo's byte bound (GB-047) can under- or over-count. It is harmless for the homogeneous row lists
  seen in practice.
- **Suggested fix:** sample evenly (`random.sample` or stride over the whole list), and sample large dicts too.

### GAP-014 · Curated guide library: corrected URLs, dates or source never reach an existing database
- **Severity:** Info. **Classification:** CONFIRMED (code analysis).
- **Location:** `core/goldintel/guides/service.py:79-91`. `ON CONFLICT(guide_id) DO UPDATE` updates title, category,
  levels, status, claim, summary and details, but not `url`, `published_at`, `source_key` or `kind`.
- **Suggested fix:** add those columns to the update list.

### GAP-015 · Blizzard parser comment says non-divisible stack buyouts are flagged; they're silently floored
- **Severity:** Info. **Classification:** CONFIRMED (code analysis).
- **Location:** `core/goldintel/ingest/parsers.py:84-89`: both branches do `buyout // qty`, with no note or rejection.
  The data repo does the same (`data-repo/fetch.py:200-201`), so the two stay in parity.
- **Suggested fix:** fix the comment, or record a per-batch count of floored rows.

## Test quality (TEST-Q)

Method:
- Static scan of every Python test function (`work/gapfiles/t01_scan_tests.py` → `t01_scan_tests.out`): asserts,
  skip/xfail, wall clock, sleeps and monkeypatching. 823 test functions in 90 files.
- Scan of 38 Lua files (`t02_lua_scan.py` → `t02_lua_scan.out`).
- Then the tests of every file in my scope were read, plus targeted greps for assertions that encode a GB defect.
- No test asserts a constant, uses `or True`, or is `xfail`.
- Two tests have no explicit assert by design: a fuzz test that passes by not raising, and the data-repo validator,
  which raises.

### TEST-Q-001 · CI's shallow checkout makes the historical-migration test fail on every run
- **Severity:** High (CI and release gate). **Classification:** HIGH CONFIDENCE. Reproduced on a local depth-1 clone;
  the real GitHub Actions history was not checked.
- **Location:**
  - `core/tests/test_migrations.py:46-63`. The skip condition is "no git output", but a shallow clone returns 1
    commit, so the test runs and hits `assert len(commits) >= 30`.
  - `.github/workflows/ci.yml:33` (`actions/checkout@v5`, no `fetch-depth`, default 1).
  - The `windows-installer.yml` `tests` job reuses `ci.yml` (:23-25), and its build job also checks out shallow
    before `pytest` (:52, :85-87).
- **Reproduction:** `git clone --depth 1 file:///home/claude/forever-gold-intelligence shallow` (main 1ee9d57; the
  test and `ci.yml` are byte-identical to the snapshot), then
  `cd shallow/core && python3 -m pytest tests/test_migrations.py -k historical` →
  `AssertionError: assert 1 >= 30 … FAILED`. The clone was deleted afterwards.
- **Impact:**
  - "Tests / tests" can't go green, and the Windows build `needs: [tests]`, so no release can build.
  - Either CI is permanently red, which hides real failures such as GB-052, or someone is bypassing it.
- **Suggested fix:** `fetch-depth: 0` on the test checkouts, or skip when `git rev-parse --is-shallow-repository` is
  true.

### TEST-Q-002 · `test_strategy_v2.py:227` locks in GB-057
- **Severity:** Low. **Classification:** CONFIRMED (code reading).
- `assert posting.cost_floor(900, 0.05, 50) == 1000` asserts `ceil((cost + deposit) / (1 − cut))`. This is the
  refunded deposit counted as a cost and grossed up by the cut, which GB-057 reports as wrong.
- The test at :228-229 then requires a "hold" on that basis.
- A fix to GB-057 must change these assertions. List them in the GB-057 remediation.

### TEST-Q-003 · `tools/addon_test/test_tabs.lua:142` locks in GB-156
- **Severity:** Low. **Classification:** CONFIRMED.
- `expectEq(names(), "Silk Cloth,Linen Cloth,Iron Ore", "by name, descending first")` requires the first click on a
  text column to sort Z→A, which is GB-156. The fix must update this expectation.

### TEST-Q-004 · Wall-clock assertions outside the `perf` marker (flake risk, cf. GB-052)
- **Severity:** Medium. **Classification:** POTENTIAL. No flake reproduced: 3 runs of 5 of these tests with 4
  CPU-burning processes on 2 vCPU all passed.
- **Location:** the pyproject marker says timing tests are `perf`, but only 5 are marked
  (`test_e2e_perf.py`, `test_performance_paths.py`). These are unmarked:
  - `test_writer_perf.py:173` (`< 0.5 s`), `:337`, `:412` (`< 2 s`), `:434` (`< 10 s`), `:635` (`0.65 ≤ t < 1.5`),
    `:651` (`0.45 ≤ t < 2`);
  - `test_worker_supervision.py:206`, `:434` (`< 1.0 s`);
  - `test_strategy_v2.py:185` (`< 20 s`);
  - `test_feature_gaps.py:225` (`< BUNDLED_WAIT_S + 2`).
  - Plus sleep-based coordination in `test_app_update.py`, `test_backup.py`, `test_shutdown.py`,
    `test_worker_supervision.py` (5 tests) and `test_writer_perf.py` (7 tests).
- **Impact:** the same class as GB-052. On a loaded runner they can fail at random, and they cannot be deselected
  with `-m "not perf"`.
- **Suggested fix:** mark them `perf`, or replace the time bounds with event or ordering assertions.

### TEST-Q-005 · Parity and real-data tests never run in CI; GB-052's test never runs on Windows
- **Severity:** Info. **Classification:** CONFIRMED.
- Skipped without local data or environment, which is always the case in CI:
  - `test_deals_section.py:380` (`GI_DEALS_DB`);
  - `test_intel_section.py:255` (`GOLDINTEL_PARITY_DB`);
  - `test_hub_validation.py:257` (`/tmp/gidata`).
- `test_writer_perf.py:709` is POSIX-only, so the Windows build job never runs the warm-process test.
- These are the only end-to-end parity checks against realistic data.

### TEST-Q-006 · No coverage for the defects found here
- **Severity:** Info.
- `test_cart_check.py` only uses live prices (GAP-001).
- `test_api_advisor.py:169-176` has no negative grounding case where an unrelated small number should not ground an
  amount (GAP-003).
- `test_upgrades.py` and `test_item_link_stats.py` cover only primary stats (GAP-002).
- `test_craft_tracker.py:40` always records a holding snapshot after the craft (GAP-005).
- `test_crafting_section.py:184-189` patches `PER_PROFESSION` but doesn't count rebuilds (GAP-004).
- `test_guides.py` doesn't cover the claim regex (GAP-007).

### TEST-Q-007 · Tests assert a setting that nothing reads
- **Severity:** Info.
- `test_ahpanel.lua:98` and `test_press.lua:162` assert that `settings.quickScanBlocked` is set.
- GB-125: no code consults it. The tests pass while the behaviour they imply (the quick scan staying blocked) doesn't
  exist.

## Per-file inspection register — source files

| File | Status | Tests / repros | Findings |
|---|---|---|---|
| `addon/GoldIntel/README.md` | inspected (commands vs Core.lua/Options.lua slash handlers, error cap 50, 0.35 s mail step) | — | none (consistent with code) |
| `core/goldintel/__init__.py` + 10 other empty `__init__.py` (advisor, api, companion, crafting, db, farming, flipping, guides, ingest, ledger, market, sources) | inspected (0 bytes, no side effects) | `find -name __init__.py -exec wc -c` | — |
| `core/goldintel/gear/__init__.py` | inspected (docstring only) | — | — |
| `core/goldintel/advisor/advisor.py` | inspected (all 643 lines) | g05_grounding.py | GAP-003 |
| `core/goldintel/cartcheck.py` | inspected (all) | g01_cart_recheck.py | GAP-001; GAP-010 (caller) |
| `core/goldintel/companion/ingame/crafting.py` | inspected (all) | g06_craft_rebuilds.py; compared `_mats`/HEADROOM with app.js craftEntries | GAP-004 |
| `core/goldintel/companion/ingame/deals.py` | inspected (all); `cross_cart_max` checked against app.js:1745-1750 | — | none |
| `core/goldintel/crafting/budget.py` | inspected (all; exclusion reason did not hold) | g07_budget_perf.py | GAP-012 |
| `core/goldintel/crafting/tracker.py` | inspected (all) | — | GAP-005 |
| `core/goldintel/data/recipes.json.gz` | inspected (decompressed, sha256 vs meta, validated, imported) | g09_bundled.py | none |
| `core/goldintel/data/recipes.meta.json` | inspected | g09_bundled.py | none |
| `core/goldintel/events.py` | inspected (all; DMF/weekly occurrence dates checked: Nov 9 / Dec 7 2026, Sunday = weekday 6) | — | none |
| `core/goldintel/flipping/scorecard.py` | inspected (all) | — | GAP-009 |
| `core/goldintel/gear/itemstats.py` | inspected (all; link key parity with Gear.lua `ns.itemStatKey`) | g02_ingame_hit.py | GAP-002 |
| `core/goldintel/gear/rules.py` | inspected (all; Classic proficiency, weapon, shield, relic and dual-wield tables checked) | g02_ingame_hit.py | GAP-002 |
| `core/goldintel/gear/upgrades.py` | inspected (all) | — | GAP-002, GAP-006 |
| `core/goldintel/guides/library.json` | inspected (valid, referential integrity) | g08_guides.py | none |
| `core/goldintel/guides/service.py` | inspected (all) | g08_guides.py | GAP-007, GAP-014 |
| `core/goldintel/ingest/parsers.py` | inspected (all; validation in ingest/service.py:26-39 confirmed) | — | GAP-015 |
| `core/goldintel/inventory_health.py` | inspected (all) | — | GAP-005 (consumer); GB-019 (known) |
| `core/goldintel/market/flow.py` | inspected (all) | — | none |
| `core/goldintel/market/forecast.py` | inspected (all; Kalman predict/update algebra checked) | — | none |
| `core/goldintel/market/history_match.py` | inspected (all) | — | none |
| `core/goldintel/market/hours.py` | partially (import fold 1-140 read in full; profile/stats section skimmed: tz handling, permutation seeds) | — | none |
| `core/goldintel/market/shrinkage.py` | partially (fits, `price`, `_combine`, `_shape_from_lo` read; demand blend skimmed) | real-DB market list (copy of dv2, deleted) | none |
| `core/goldintel/market/watch.py` | partially (shortage watch read; dips section skimmed) | — | none |
| `core/goldintel/markets.py` | inspected (all) | — | none |
| `core/goldintel/memsize.py` | inspected (all) | g03_memsize.py | GAP-013 |
| `core/goldintel/models.py` | inspected (all) | — | none |
| `core/goldintel/services.py` | **excluded** (assigned to another agent) | — | — |
| `core/goldintel/sources/blizzard.py` | inspected (all; exclusion reason did not hold) | — | GAP-008 |
| `core/goldintel/sources/catalog_fetch.py` | inspected (all) | g09_bundled.py | none |
| `core/goldintel/sources/everloot_sync.py` | inspected (all; request budget 1+11+8 = 20/h) | — | none |
| `core/goldintel/sources/hub_validate.py` | inspected (all) | g09_bundled.py (check_recipes on the bundled file) | none |
| `core/goldintel/sources/own_sync.py` | inspected (all) | — | GAP-008 |
| `core/goldintel/sources/questdb.py` | inspected (all; questKeys 4/5/6/8/10/21/24 checked against QuestieDB layout from memory, UNVERIFIED) | — | none |
| `core/goldintel/trust_rows.py` | inspected (all) | — | none |
| `core/goldintel/version.py` | inspected (all) | — | none |
| `core/goldintel/world_maps.py` | inspected (all; 47 Classic uiMapIDs checked) | — | none |
| `data-repo/.gitignore` | inspected | — | none |
| `data-repo/README.md` | inspected | — | none |
| `data-repo/fetch.py` | inspected (variant/stats parity with core, run, update_history) | parity test exists (test_data_repo_parity.py) | GAP-015 (parity note) |
| `data-repo/recipes.py` | partially (gear-stats section 200-260; its output, the bundled file, validated) | g09_bundled.py | none |
| `macos/icon.png` | inspected (PNG 1024², referenced by install.command:163) | `file` | none |
| `macos/uninstall.command` | inspected (all; label/plist/app paths match install.command) | — | none |
| `tools/bench_api.py` | inspected (all) | ran against sample.db; g04_bench_check.py | GAP-011 |
| `tools/make_sample_db.py` | inspected (all) | ran: built `work/gapfiles/sample.db` (3.1 MB) | none |
| `web/app.css` | inspected (exclusion holds; selector cross-check) | inline script | none |
| `windows/icon.ico` | inspected (7 sizes; referenced by installer.iss:22 and PyInstaller `--icon`) | `file` | none |
| `windows/installer.iss` | inspected (all) | — | none |

## Per-file register — test files

Counts from the static scans. "skimmed (assertions)" means the file's test functions were scanned and their
assertions read where the scan or my scope pointed to them.

| Test file | Status | tests | no-assert | skip/xfail | wall-clock/sleep | mocks | Findings / notes |
|---|---|---|---|---|---|---|---|
| `core/tests/test_ack_protocol.py` | skimmed (assertions) | 7 | 0 | 1 | 0/0 | 0 | Lua round trip skipif no liblua 5.4 (CI installs it) |
| `core/tests/test_addon_datafile.py` | skimmed (assertions) | 9 | 0 | 0 | 0/0 | 0 | — |
| `core/tests/test_addon_lua.py` | skimmed (assertions) | 8 | 0 | 0 | 0/0 | 0 | — |
| `core/tests/test_addon_scan_merge.py` | skimmed (assertions) | 3 | 0 | 0 | 0/0 | 0 | — |
| `core/tests/test_api_advisor.py` | skimmed (assertions) | 26 | 0 | 0 | 0/0 | 1 | TEST-Q-006: no negative grounding case (GAP-003) |
| `core/tests/test_app_update.py` | skimmed (assertions) | 20 | 0 | 0 | 1/1 | 6 | — |
| `core/tests/test_auction_mail.py` | skimmed (assertions) | 3 | 0 | 0 | 0/0 | 0 | — |
| `core/tests/test_auctions_section.py` | skimmed (assertions) | 8 | 0 | 0 | 0/0 | 1 | — |
| `core/tests/test_backfill.py` | skimmed (assertions) | 6 | 0 | 0 | 0/0 | 0 | — |
| `core/tests/test_backup.py` | skimmed (assertions) | 13 | 0 | 0 | 2/1 | 5 | — |
| `core/tests/test_bootstrap.py` | skimmed (assertions) | 5 | 0 | 0 | 0/0 | 0 | — |
| `core/tests/test_calibration.py` | skimmed (assertions) | 11 | 0 | 0 | 0/0 | 1 | — |
| `core/tests/test_cart_check.py` | skimmed (assertions) | 4 | 0 | 0 | 0/0 | 0 | TEST-Q-006: only live prices; GAP-001 (non-live) not covered |
| `core/tests/test_companion_ledger.py` | skimmed (assertions) | 16 | 1 | 0 | 0/0 | 0 | fuzz test asserts by not raising (acceptable) |
| `core/tests/test_craft_budget.py` | skimmed (assertions) | 11 | 0 | 0 | 0/0 | 1 | — |
| `core/tests/test_craft_tracker.py` | skimmed (assertions) | 3 | 0 | 0 | 0/0 | 0 | TEST-Q-006: holding snapshot always after the craft (GAP-005 untested) |
| `core/tests/test_crafting_and_fees.py` | skimmed (assertions) | 13 | 0 | 0 | 0/0 | 0 | — |
| `core/tests/test_crafting_catalog.py` | skimmed (assertions) | 5 | 0 | 0 | 0/0 | 2 | — |
| `core/tests/test_crafting_section.py` | skimmed (assertions) | 6 | 0 | 0 | 0/0 | 1 | budget path tested (PER_PROFESSION patched), rebuild count not (GAP-004) |
| `core/tests/test_cross_ah.py` | skimmed (assertions) | 16 | 0 | 0 | 0/0 | 1 | — |
| `core/tests/test_csrf.py` | skimmed (assertions) | 15 | 0 | 0 | 0/0 | 1 | — |
| `core/tests/test_data_repo_parity.py` | skimmed (assertions) | 4 | 0 | 0 | 0/0 | 0 | — |
| `core/tests/test_datafile_ages.py` | skimmed (assertions) | 3 | 0 | 0 | 0/0 | 0 | — |
| `core/tests/test_datafile_shared_lists.py` | skimmed (assertions) | 2 | 0 | 0 | 0/0 | 1 | — |
| `core/tests/test_deals_section.py` | skimmed (assertions) | 14 | 0 | 1 | 0/0 | 1 | TEST-Q-005: realistic-DB parity test needs GI_DEALS_DB (never in CI) |
| `core/tests/test_demand_v2.py` | skimmed (assertions) | 7 | 0 | 0 | 0/0 | 0 | — |
| `core/tests/test_deposits.py` | skimmed (assertions) | 3 | 0 | 0 | 0/0 | 0 | — |
| `core/tests/test_docs_current.py` | skimmed (assertions) | 4 | 0 | 0 | 0/0 | 0 | — |
| `core/tests/test_e2e_perf.py` | skimmed (assertions) | 4 | 0 | 0 | 1/0 | 1 | marked perf |
| `core/tests/test_engine_logic.py` | skimmed (assertions) | 19 | 0 | 0 | 0/0 | 0 | — |
| `core/tests/test_engines.py` | skimmed (assertions) | 17 | 0 | 0 | 0/0 | 0 | — |
| `core/tests/test_events.py` | skimmed (assertions) | 7 | 0 | 0 | 0/0 | 1 | — |
| `core/tests/test_feature_gaps.py` | skimmed (assertions) | 13 | 0 | 0 | 1/0 | 2 | TEST-Q-004 (l.225 BUNDLED_WAIT_S+2) |
| `core/tests/test_fees_durations.py` | skimmed (assertions) | 14 | 0 | 0 | 0/0 | 0 | — |
| `core/tests/test_flip_tracker.py` | skimmed (assertions) | 6 | 0 | 0 | 0/0 | 1 | — |
| `core/tests/test_forecast.py` | skimmed (assertions) | 8 | 0 | 0 | 0/0 | 0 | — |
| `core/tests/test_guides.py` | skimmed (assertions) | 5 | 0 | 0 | 1/0 | 1 | TEST-Q-006: claim regex (GAP-007) untested |
| `core/tests/test_history_match.py` | skimmed (assertions) | 5 | 0 | 0 | 0/0 | 0 | — |
| `core/tests/test_hours.py` | skimmed (assertions) | 16 | 0 | 0 | 0/0 | 1 | — |
| `core/tests/test_house_match.py` | skimmed (assertions) | 3 | 0 | 0 | 0/0 | 0 | — |
| `core/tests/test_hub.py` | skimmed (assertions) | 12 | 0 | 0 | 0/0 | 1 | — |
| `core/tests/test_hub_history.py` | skimmed (assertions) | 5 | 0 | 0 | 0/0 | 0 | — |
| `core/tests/test_hub_validation.py` | skimmed (assertions) | 15 | 1 | 1 | 0/0 | 3 | TEST-Q-005: real data-repo test needs /tmp/gidata (never in CI); no explicit assert (validator raises) |
| `core/tests/test_import_atomicity.py` | skimmed (assertions) | 10 | 0 | 0 | 1/0 | 5 | — |
| `core/tests/test_import_identity.py` | skimmed (assertions) | 12 | 0 | 0 | 0/0 | 0 | — |
| `core/tests/test_ingame_sections.py` | skimmed (assertions) | 14 | 0 | 0 | 0/0 | 3 | — |
| `core/tests/test_ingame_trust_export.py` | skimmed (assertions) | 11 | 0 | 1 | 0/0 | 0 | Lua step skipif no liblua 5.4 |
| `core/tests/test_intel_section.py` | skimmed (assertions) | 8 | 0 | 1 | 0/0 | 3 | TEST-Q-005: parity test needs GOLDINTEL_PARITY_DB (never in CI) |
| `core/tests/test_item_link_stats.py` | skimmed (assertions) | 4 | 0 | 0 | 0/0 | 2 | TEST-Q-006: only primary stats |
| `core/tests/test_level_guide.py` | skimmed (assertions) | 9 | 0 | 0 | 0/0 | 0 | — |
| `core/tests/test_live.py` | skimmed (assertions) | 5 | 0 | 0 | 3/0 | 1 | — |
| `core/tests/test_logging_setup.py` | skimmed (assertions) | 5 | 0 | 1 | 0/0 | 0 | POSIX-only test |
| `core/tests/test_market_data.py` | skimmed (assertions) | 24 | 0 | 0 | 0/0 | 0 | — |
| `core/tests/test_migrations.py` | skimmed (assertions) | 8 | 0 | 1 | 0/0 | 1 | TEST-Q-001: historical-schema test fails on a shallow clone (CI) |
| `core/tests/test_network_guard.py` | skimmed (assertions) | 5 | 0 | 0 | 0/0 | 0 | — |
| `core/tests/test_ollama.py` | skimmed (assertions) | 8 | 0 | 0 | 0/0 | 1 | — |
| `core/tests/test_parity_features.py` | skimmed (assertions) | 12 | 0 | 0 | 3/0 | 1 | — |
| `core/tests/test_performance_paths.py` | skimmed (assertions) | 16 | 0 | 0 | 0/0 | 6 | marked perf (4) |
| `core/tests/test_pipeline_alerts.py` | skimmed (assertions) | 5 | 0 | 0 | 0/0 | 1 | — |
| `core/tests/test_pipeline_farming.py` | skimmed (assertions) | 5 | 0 | 0 | 0/0 | 1 | — |
| `core/tests/test_pipeline_inventory_health.py` | skimmed (assertions) | 2 | 0 | 0 | 0/0 | 1 | — |
| `core/tests/test_pipeline_sync_index.py` | skimmed (assertions) | 8 | 0 | 0 | 0/0 | 0 | — |
| `core/tests/test_planner_made_items.py` | skimmed (assertions) | 18 | 0 | 0 | 0/0 | 2 | — |
| `core/tests/test_posting.py` | skimmed (assertions) | 6 | 0 | 0 | 0/0 | 2 | — |
| `core/tests/test_recipes_pipeline.py` | skimmed (assertions) | 6 | 0 | 0 | 0/0 | 0 | — |
| `core/tests/test_remote_hardening.py` | skimmed (assertions) | 6 | 0 | 0 | 0/0 | 4 | — |
| `core/tests/test_retention_integrity.py` | skimmed (assertions) | 7 | 0 | 0 | 0/0 | 0 | — |
| `core/tests/test_route_map.py` | skimmed (assertions) | 4 | 0 | 0 | 0/0 | 1 | — |
| `core/tests/test_routes_all.py` | skimmed (assertions) | 6 | 0 | 0 | 0/0 | 1 | — |
| `core/tests/test_secrets_privacy.py` | skimmed (assertions) | 8 | 0 | 0 | 0/0 | 2 | — |
| `core/tests/test_shuffles.py` | skimmed (assertions) | 7 | 0 | 0 | 0/0 | 0 | — |
| `core/tests/test_shutdown.py` | skimmed (assertions) | 2 | 0 | 0 | 0/1 | 0 | — |
| `core/tests/test_signals.py` | skimmed (assertions) | 15 | 0 | 1 | 0/0 | 1 | skip if fixture builder not importable |
| `core/tests/test_silent_excepts.py` | skimmed (assertions) | 2 | 0 | 0 | 0/0 | 0 | — |
| `core/tests/test_sources.py` | skimmed (assertions) | 13 | 0 | 0 | 0/0 | 0 | — |
| `core/tests/test_strategies_can_fire.py` | skimmed (assertions) | 4 | 0 | 0 | 0/0 | 0 | — |
| `core/tests/test_strategy_v2.py` | skimmed (assertions) | 13 | 0 | 0 | 1/0 | 1 | TEST-Q-002 (locks in GB-057, l.227); TEST-Q-004 (unmarked 20 s budget, l.185) |
| `core/tests/test_trust_properties.py` | skimmed (assertions) | 6 | 0 | 0 | 0/0 | 0 | — |
| `core/tests/test_trust_scenarios.py` | skimmed (assertions) | 14 | 0 | 0 | 0/0 | 0 | — |
| `core/tests/test_trust_ui.py` | skimmed (assertions) | 8 | 0 | 0 | 1/0 | 0 | — |
| `core/tests/test_unverified_houses.py` | skimmed (assertions) | 3 | 0 | 0 | 2/0 | 0 | — |
| `core/tests/test_upgrades.py` | skimmed (assertions) | 14 | 0 | 1 | 0/0 | 3 | TEST-Q-006: no rating-stat case (GAP-002); Lua round trip skipped without liblua 5.4 |
| `core/tests/test_version.py` | skimmed (assertions) | 4 | 0 | 0 | 0/0 | 2 | — |
| `core/tests/test_windows_launcher.py` | skimmed (assertions) | 6 | 0 | 0 | 0/0 | 1 | — |
| `core/tests/test_windows_update_signing.py` | skimmed (assertions) | 4 | 0 | 0 | 0/0 | 1 | — |
| `core/tests/test_wire_gaps.py` | skimmed (assertions) | 12 | 0 | 0 | 0/0 | 2 | — |
| `core/tests/test_worker_loops.py` | skimmed (assertions) | 13 | 0 | 0 | 2/0 | 10 | — |
| `core/tests/test_worker_supervision.py` | skimmed (assertions) | 21 | 0 | 1 | 4/5 | 9 | TEST-Q-004 (l.206,434); /proc skip |
| `core/tests/test_worth.py` | skimmed (assertions) | 2 | 0 | 0 | 0/0 | 1 | — |
| `core/tests/test_writer_perf.py` | skimmed (assertions) | 34 | 0 | 1 | 7/7 | 9 | TEST-Q-004 (unmarked wall-clock asserts l.173,337,412,434,635,651); GB-052 test skipped on Windows (TEST-Q-005) |

| Lua test file (tools/addon_test) | Status | test functions | expect calls | Findings / notes |
|---|---|---|---|---|
| `compat51.lua` | skimmed | 0 | 0 | helper (no tests) |
| `mock_wow.lua` | skimmed | 0 | 0 | helper: mock client (GetTime/os.time from MOCK clock) |
| `run.lua` | skimmed | 0 | 2 | runner |
| `tabharness.lua` | skimmed | 0 | 0 | helper |
| `tabs/TabDemo.lua` | skimmed | 0 | 0 | demo tab used by tab tests |
| `test_account_key.lua` | skimmed | 2 | 4 | — |
| `test_ahpanel.lua` | skimmed | 11 | 43 | TEST-Q-007: asserts settings.quickScanBlocked is written (GB-125: never read) |
| `test_bounds.lua` | skimmed | 6 | 21 | — |
| `test_cart_sync.lua` | skimmed | 1 | 3 | — |
| `test_confirm.lua` | skimmed | 10 | 50 | — |
| `test_core.lua` | skimmed | 2 | 4 | — |
| `test_events_merge.lua` | skimmed | 5 | 19 | — |
| `test_features.lua` | skimmed | 12 | 50 | — |
| `test_fees_durations.lua` | skimmed | 7 | 32 | — |
| `test_gear.lua` | skimmed | 3 | 17 | — |
| `test_ingame_trust.lua` | skimmed | 12 | 40 | — |
| `test_ingame_trust_legacy.lua` | skimmed | 5 | 12 | — |
| `test_intel.lua` | skimmed | 6 | 44 | — |
| `test_itemstats.lua` | skimmed | 6 | 39 | — |
| `test_loadtime.lua` | skimmed | 6 | 18 | — |
| `test_perf.lua` | skimmed | 3 | 8 | — |
| `test_posting_v2.lua` | skimmed | 7 | 27 | — |
| `test_press.lua` | skimmed | 7 | 30 | TEST-Q-007: same as test_ahpanel (l.162) |
| `test_prune_skip.lua` | skimmed | 11 | 35 | — |
| `test_route.lua` | skimmed | 13 | 47 | — |
| `test_selling.lua` | skimmed | 11 | 70 | — |
| `test_shell.lua` | skimmed | 11 | 59 | — |
| `test_smallfix.lua` | skimmed | 12 | 35 | — |
| `test_sniper.lua` | skimmed | 11 | 49 | — |
| `test_tab_auctions.lua` | skimmed | 8 | 53 | — |
| `test_tabcraft.lua` | skimmed | 7 | 42 | — |
| `test_tabdeals.lua` | skimmed | 9 | 44 | — |
| `test_tabs.lua` | skimmed | 10 | 56 | TEST-Q-003: l.142 locks in GB-156 (first click sorts descending) |
| `test_tooltip.lua` | skimmed | 10 | 42 | — |
| `test_unverified_house.lua` | skimmed | 2 | 6 | — |
| `test_usual_price.lua` | skimmed | 3 | 9 | — |
| `test_variant_tooltip.lua` | skimmed | 2 | 7 | — |
| `test_zz_export.lua` | skimmed | 1 | 0 | fixture producer: asserted by the Python importer test |

## Housekeeping
- One bytecode cache file in the snapshot was rewritten by Python when a repro script imported it without `-B`: `src/core/goldintel/crafting/__pycache__/budget.cpython-313.pyc` (a cache, not source; no `.py`, config or test file was touched; all other runs used `-B`).
- The one database copy (`dv2copy.db`, used only to list markets) was deleted; `work/gapfiles/sample.db` (3 MB, synthetic) remains.

## Notes for the main session (memory)
Nothing new about the user worth remembering was learned in this task.

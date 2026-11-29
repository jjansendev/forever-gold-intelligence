# 13 — Coverage gap: `core/goldintel/services.py` end to end

Agent: gapservices. Snapshot: `/home/claude/bughunt/src` (main @ f739b56, read-only, not modified). Work dir: `/home/claude/bughunt/work/gapservices/` (port 8871 reserved; no server needed, all reproductions call `Services` / `App.compute_get` in-process).

Scope: all 2,931 lines of `src/core/goldintel/services.py`, read function by function. For every public method the callers were traced in `api/server.py` (route + input validation), `advisor/advisor.py` (tools), `companion/datafile.py` and `companion/ingame/*` (in-game data file), `alerts.py`. Checked against BRIEF_FULL_SYSTEM §3 categories and the focus list: memoisation keys and mutation, market and kind resolution, character names, units, time windows, defaults that hide missing data, and settings that are read but not honoured.

The register's 166 GB defects are not re-reported here. They are referenced by GB id.

Reproductions: synthetic DBs from `tools/make_sample_db.build` (the fixture `core/tests/test_parity_features.py` uses), helper `work/gapservices/common.py`. The sample DBs were deleted after the runs.

**Totals: 12 new findings (SVC-001 … SVC-012): 0 Critical, 0 High, 2 Medium, 8 Low, 2 Info.** 8 CONFIRMED by a reproduction I ran, 2 CONFIRMED by code analysis, 1 POTENTIAL, 1 UNVERIFIED.

---

## Findings

### SVC-001 — Scorecard page crashes (TypeError) when a BUY signal's item has no daily price after the signal day
- **Severity:** Medium. **Classification:** CONFIRMED (reproduction run).
- **Location:** `core/goldintel/services.py:2764-2778` (crash at 2774); route `api/server.py:208` (`GET /api/scorecard`).
- **Reproduction:** `python3 work/gapservices/r01_scorecard_crash.py`. The script adds a `buy_signal` deal_alert 20 days old and removes the item's `price_daily` rows after the signal day. Output:
  ```
  File ".../services.py", line 2774, in scorecard
      best = later["hi"] * (1 - cut) / entry - 1
  TypeError: unsupported operand type(s) for *: 'NoneType' and 'float'
  ```
- **Expected:** the signal is listed as "no data", and the rest of the scorecard renders.
- **Actual:**
  - The query's aggregate `MAX(market_value) hi` over `day > d0 AND day <= d0+h` is NULL when there are no rows in that window.
  - The `at_h` sub-select uses `day <= d0+h`, so it still finds the signal-day (or an earlier) price.
  - The guard at 2770 checks only `at_h`, so `hi=None` is multiplied and the whole call fails.
  - Even without the crash, `at_h` from on or before the signal day would score the signal on pre-signal data.
- **Evidence:** the traceback above; code at 2765-2774.
- **Impact:**
  - One thinly traded item that stops appearing for a week after a BUY signal makes `/api/scorecard` fail for every signal, every time (500), until that alert ages out of the 500-row window.
  - BUY signals are exactly the thin, dipping items where this happens.
- **Suggested fix:** require both `hi` and an `at_h` from a day > d0 (restrict the sub-select to `day > d0`); otherwise mark the signal "no data".

### SVC-002 — My auctions counts auctions that must have ended as active (summary, undercut count, listed value, in-game section)
- **Severity:** Medium. **Classification:** CONFIRMED (reproduction run).
- **Location:**
  - `services.py:562-632`: status at 592, undercut at 593, totals at 624-629.
  - Consumers: `companion/ingame/auctions.py:100-108` (in-game summary `active/undercut/lv/ep/dc`) and `web/app.js:3439`.
  - The contrast is `alerts.py:117-130`, which skips the same rows (`ends < now or now - seen_at > MAX_AUCTION_MS`).
- **Reproduction:** `python3 work/gapservices/r05_my_auctions_ended.py`. It inserts an own auction last seen 5 days ago with 2 h left. Output:
  ```
  row status: active time_left_h: 2.0 seen h ago: 120 undercut: True
  summary active: 1 undercut: 1 listed_value: 1536
  alerts.py treats it as ended: True
  ```
- **Expected:** auctions past `seen_at + time_left` (or more than 48 h old) are shown as ended or unknown, and are left out of the active, undercut and value totals, as `alerts.py` already does.
- **Actual:** an alt's rows stay "active" (and "undercut") until that character saves again. They are counted in `active`, `undercut`, `listed_value`, `expected_profit` and `deposit_cost`, and they go to the game's My auctions summary.
- **Impact:**
  - Inflated listed value and expected profit on the dashboard and in game.
  - Undercut badges for auctions that no longer exist, inviting cancel and repost attempts.
  - The KNOWN-IN-FLIGHT doubled-rows work is a different mechanism (merge); this is NEW.
- **Suggested fix:** compute `ends = seen_at + time_left_s*1000` (capped at 48 h) in `my_auctions` and give such rows a status `ended?`, excluded from the totals (one rule shared with alerts.py).

### SVC-003 — The Crafting page's call is never memoised: `@_shared` falls back on unhashable kwargs
- **Severity:** Low (performance). **Classification:** CONFIRMED (reproduction run).
- **Location:** `services.py:96-103` (`hash(key)` → `TypeError` → compute without memo); caller `api/server.py:709-722`, which passes `user_costs={...}` (dict) and `exclude={...}` / `prefer={...}` (sets).
- **Reproduction:** `python3 work/gapservices/r04_memo_keys.py`. With `MEMO_ENABLED` on:
  ```
  crafting (page call) #1 ... memo entries=0
  crafting (page call) #2 (same args) ... memo entries=0
  crafting (hashable args) #1 ... memo entries=1
  ```
- **Expected:** the Crafting page's result is shared like the other heavy builders (the comment at services.py:64-68).
- **Actual:**
  - Every `/api/crafting` miss of the server's response cache rebuilds the whole ranking.
  - `cross_ah` from `/api/cross-ah` also always bypasses `_shared` (its `plan_filter` dict), but its inner `_CROSS_MEMO` covers the expensive part.
  - This is independent of GB-047 (16 MiB item cap): the page call is excluded even when the result is small.
- **Impact:** CPU and latency on the heaviest page. Together with GB-047, crafting is effectively never memoised: page, in-game build (`catalog=True`) and Overview (`catalog=False`) each build their own.
- **Suggested fix:** normalise the arguments before keying (`frozenset` for sets, `tuple(sorted(d.items()))` for dicts), or key on the canonical, already-validated query.

### SVC-004 — Memo keys depend on how callers spell the arguments: one flips result is computed and stored three times
- **Severity:** Low (performance). **Classification:** CONFIRMED (reproduction run).
- **Location:** `services.py:99` (`args, tuple(sorted(kwargs.items()))` with no binding to the signature).
- **Callers:**
  - `companion/datafile.py:378`: `flips(m)`
  - `services.py:2848`, `companion/ingame/deals.py:136`, `alerts.py:62`: `flips(m, "balanced")`
  - `api/server.py:656`: `flips(m, st, short_history=None)`
- **Reproduction:** `r04_memo_keys.py`, output `flips keys: [((m,), ()), ((m, 'balanced'), ()), ((m, 'balanced'), (('short_history', None),))]`. That is 3 entries for identical results. `search_items` has the same pattern (`(m, "", 100)` from the API vs `(m,)` + `limit=300/200` from briefing and overview).
- **Expected:** one key per distinct result.
- **Actual:** each spelling misses and rebuilds a heavy result (flips ran ~22 s cold per the module comment), and each takes a slot of the 48-entry / 64 MiB memo.
- **Impact:** the in-game data build, Overview and the Flipping page each pay for their own flips build after every new batch.
- **Suggested fix:** bind with `inspect.signature(fn).bind(...).apply_defaults()` and key on the bound arguments.

### SVC-005 — "Add guide link": ids from a truncated slug collide; the second link is silently dropped and the first one returned as if saved
- **Severity:** Low. **Classification:** CONFIRMED (reproduction run).
- **Location:** `services.py:1414-1427`. The id is built at 1420: `re.sub(r"[^a-z0-9]+","-",url.lower())[8:90]`. The insert at 1423 is `INSERT OR IGNORE`; the return at 1427 is whatever row has that id. Route: `api/server.py:1357-1363`.
- **Reproduction:** `python3 work/gapservices/r03_guide_link_ids.py`:
  ```
  ids: web:rum-example-com-t-gold-guide-page-1 | ...page-2
  long ids equal: True returned title for part 2: Part 1 part-1
  x_y vs x-y: web:com-x-y web:com-x-y -> x_y
  ```
- **Actual:**
  - `[8:]` was meant to drop `https://`, but after the slug that prefix is only 6 characters (`https-`), so 2 characters of the host are cut off.
  - Everything past character 90 is ignored, and punctuation differences collapse.
  - A second link (forum page 2, part 2 of a series, `_` vs `-`) is ignored with no error, and the response shows the other guide.
  - A link equal to a curated guide's id keeps the curated row's state (it is not set to "saved").
- **Impact:** user-saved guides silently missing; the UI shows a success.
- **Suggested fix:** use a hash of the full normalised URL for the id, and report "already saved" when the row exists.

### SVC-006 — `GET /api/item-names` (autocomplete) answers 500 for unicode digits and for long digit strings
- **Severity:** Low. **Classification:** CONFIRMED (reproduction run, through `App.compute_get`).
- **Location:** `services.py:357, 364, 374`. `q.isdigit()` is true for `'²'` and `'١٢'`, but `int('²')` raises `ValueError`. 30 digits overflow the SQLite integer bind.
- **Reproduction:** `python3 work/gapservices/r02_item_names_digits.py`:
  ```
  HTTP '²' unhandled -> ValueError invalid literal for int() with base 10: '²'
  HTTP '999999999999999999999999999999' unhandled -> OverflowError Python int too large to convert to SQLite INTEGER
  ```
  (`'١٢'` happens to convert and returns [].)
- **Impact:** a 500 with a traceback in the log while typing in the item search box. This is the same family as GB-114, on an endpoint GB-114 does not list.
- **Suggested fix:** use `q.isascii() and q.isdigit() and len(q) <= 10` for the id branch.

### SVC-007 — My items' disenchant verdict has no Classic-table fallback (unlike the item page and the Disenchant finder)
- **Severity:** Low. **Classification:** CONFIRMED (reproduction run).
- **Location:** `services.py:2694-2696, 2707` (`DisenchantTable(self.repo)` directly) vs `disenchant_value` / `disenchant_finder` / `item_detail` using `table_for` (`market/disenchant.py:130-134`: Everloot bands combined with `ClassicDisenchantTable`).
- **Reproduction:** `python3 work/gapservices/r06_misc.py`:
  ```
  disenchant_band rows: 0
  my_items table truthy: False | table_for (finder/item page): ClassicDisenchantTable
  Classic value for a green ilvl25 armour: True | my_items table value: None
  ```
- **Actual:**
  - Without Everloot band data, My items (and the briefing's `best_total`) never proposes "disenchant", and `enchanter` is reported False even with an Enchanting character.
  - With Everloot data, bands Everloot doesn't cover get no value. The item page values the same items.
- **Impact:** inconsistent verdicts between pages; best_total understated.
- **Suggested fix:** use `table_for(self.repo)` in `my_items`.

### SVC-008 — Deposit and expiry cost applied on some recommendation pages and not others
- **Severity:** Low. **Classification:** CONFIRMED (code analysis).
- **Location:**
  - Included via `DepositRisk` + `apply_deposit_risk`: `flips` (812-826), `_cross_finish` (1731-1747), `_shuffle_deposits` (965-999), `my_auctions` (619-623), crafting budget (1911).
  - Omitted:
    - `swing`: profit at 496; rows say "pay the AH cut" only.
    - `disenchant_finder`: materials are resold on the AH (686-687), but their deposits are not counted.
    - `vendor_flips`: profit_per_unit/day at 1199-1201.
    - `shopping_list`: expected_profit at 1384.
- **Expected:** the same cost basis on every "expected profit" figure, or a visible note where deposits are excluded.
- **Actual:** these four pages overstate profit by the expected lost deposits. Their notes don't say deposits are excluded (swing's `rules`, vendor_flips' `notes`).
- **Impact:** ranking pages are not comparable; marginal rows on these pages lose money on expiries. This is in the GI-109 family (deposits "mostly excluded and this is stated"). It is now unstated on these pages, while the others include it.
- **Suggested fix:** apply `DepositRisk.assess` to the AH-sold leg on these four pages, or add the explicit "deposits not included" note.

### SVC-009 — Holdings, recipes and "has an enchanter" are not scoped to the selected market's realm or faction
- **Severity:** Low. **Classification:** POTENTIAL (only matters with characters on more than one realm or faction; no such data was available).
- **Location:**
  - crafting budget `held`/`held_by` when no character is selected: 1896-1904
  - `item_detail` `held_units`: 725-728
  - `my_items`: 2677-2682 (all characters, valued at one house)
  - `shuffles` and `shopping_list` recipe owners: 844-850, 1270-1274
  - `has_enchanter`: 525-527
  - `_leveling_made_values` account Enchanting: 2434-2436
- **Actual:**
  - Materials in bags of characters on another realm, or of the other faction, count as "held", so the plan buys fewer than needed.
  - Recipes known only there are planned as craftable.
  - Disenchant credit is given when the only enchanter is elsewhere.
- **Impact:** the plan under-buys; shuffles and crafts are proposed that can't be done on this house. Related to GB-095 (leveling, per character) and GB-096 (grouping by name); this is the realm/faction dimension, NEW.
- **Suggested fix:** filter characters by `home_market_id` / realm and faction matching the selected market (or label rows "on another realm").

### SVC-010 — `capital_plan` (POST /api/capital-plan) accepts any strategy; an unknown one raises KeyError (500)
- **Severity:** Low. **Classification:** CONFIRMED (reproduction run at the service level; the HTTP status per GB-114's mapping was not run).
- **Location:** `api/server.py:671` passes `d.get("strategy", "balanced")` unchecked. It reaches `services.py:1818` → `flips` → `STRATEGIES[strategy]` at 757. A list or dict value also bypasses the memo, then raises TypeError.
- **Reproduction:** `r06_misc.py`: `capital_plan('yolo') -> KeyError 'yolo'`.
- **Expected:** 400 "unknown strategy", as `/api/flips` (server.py:648-650) and `/api/capital-rank` (676-677) do.
- **Impact:** a 500 with a traceback for a bad request. This is the same family as GB-114, NEW endpoint.
- **Suggested fix:** validate `strategy in STRATEGIES` in `App.capital_plan`.

### SVC-011 — My auctions "Time left" is the value at the last save, shown as current
- **Severity:** Info. **Classification:** CONFIRMED (code analysis).
- **Location:** `services.py:603` (`time_left_h = time_left_s/3600`, as of `seen_at`); `web/app.js:3457` renders `r.time_left_h + " h"`.
- **Actual:** an auction seen 20 h ago with 24 h left shows "24 h". `alerts.py:128` correctly adds it to `seen_at`.
- **Suggested fix:** return the remaining time (`time_left_s - (now - seen_at)/1000`, floored at 0), or label it "at last save".

### SVC-012 — `_CROSS_MEMO` is not cleared by `bump_settings_epoch` and is used without the memo lock
- **Severity:** Info. **Classification:** UNVERIFIED (I did not find a setting that changes `_cross_evaluate`'s output; the risk is for future settings).
- **Location:** `services.py:60, 1599-1606` (key: path, market, roi, capital, limit, data_token, 5-minute slot; no `SETTINGS_EPOCH`); `bump_settings_epoch` at 84-88 clears only `_MEMO`.
- **Impact:** an evaluation-affecting setting saved by the user would be ignored for up to 5 minutes. Concurrent `clear()` and `get` from two request threads is a benign race in CPython.
- **Suggested fix:** include `SETTINGS_EPOCH[0]` in `memo_key`, or clear `_CROSS_MEMO` in `bump_settings_epoch`.

---

## Existing ids re-checked against services.py

| Id | Verdict | Evidence in services.py |
|---|---|---|
| GI-107 (deep-copy of memo results) | **STILL-OPEN** (perf part). Mutation safety is correct: hit returns `deepcopy` (109), miss returns `out` and stores a `deepcopy` (116), so callers mutating results (overview, capital_plan, briefing) can't corrupt the memo. The CPU cost GI-107 asks to remove is still there: two deep copies per computed result, one per hit. `_CROSS_MEMO` does the same (1602, 1606). | 105-118, 1597-1606 |
| GB-047 | Re-confirmed: `size > _MEMO_ITEM_MAX_BYTES` returns without storing (113-114). SVC-003 adds that the page call is excluded regardless of size. | 80, 111-114 |
| GB-111 | Re-confirmed: the `_shared` key uses `MAX(batch_id)` over all `ingest_batch` incl. ahfyi (97-98). `api/server.py:366` `_fingerprint` and `market/analysis.data_token` (169) both exclude ahfyi, so only the services memo is thrown away per ahfyi item. | 97-100 |
| GB-043 | Re-confirmed: one `background("rollups")` job for the whole loop, handing off only at 0.25 s slices (193-205). | 191-205 |
| GB-050 | Re-confirmed (services side): `search_items` runs `analyse_item` + `current_listings` per row (265-268); `vendor_flips` runs `cleared()` + `cheapest_listing_age_h` per vendor item (1165, 1184); `signals_shortage` isn't `@_shared` (2030). | as listed |
| GB-095 | Re-confirmed: leveling `held` query has no character filter, though it runs only `if character_id` (2300-2307). | 2300-2309 |
| GB-096 | Re-confirmed: budget `held_by` keyed by `c.name`, grouped `BY s.item_id, c.name` (1896-1904). | 1896-1904 |
| GB-031 (services part) | Re-confirmed: `crafters`/`crafter`/`send_to` use `character.name` (the stored full name) (1915-1928). `crafter[c["name"]]` is keyed by recipe name, so two recipes with the same name share a crafter (minor, same lines). | 1914-1929 |
| GB-035 | Re-confirmed consequence: `r["known"] = rid in known_any or rid in mine` (1884), and `mine` = every recipe the addon captured, so a recipe captured from a linked window is "known" and can enter the budget plan (1906). | 1874-1884, 1905-1906 |
| GB-038 | Re-confirmed (services side): `open_cost` includes positions without a live price while `open_value_live` excludes them (2563-2565). The note says so; the KPI arithmetic is in app.js. | 2563-2577 |
| GB-066 | Re-confirmed: `cheapest = a.current_min` incl. own auctions (588, 593); `units_ahead` also counts your own cheaper listings (591). | 588-593 |
| GB-122 | Re-confirmed: briefing reads `flip_strategy` (2596). | 2596 |
| GB-123 | Re-confirmed: `method == "user"` uses `UserCostProvider(user_costs or {})` (1842); nothing on the page writes `user_costs`. | 1841-1842 |
| GB-001 | Location `services.py:400` re-confirmed: `item_houses` sells at `hist_median_30d` first (400); the median acceptance itself is in history.py. | 400 |
| GB-160 | Precision note, not wrong: of the listed settings, `default_market` *is* read (`services.default_market`, 134-137; validated on save at `api/server.py:1127`). It belongs only in the "no UI sets it" half of that title. | 134-146 |

No GB finding touching services.py was found to be wrong.

Checked and **not** defects (so nobody re-reports them):
- `guide_check` using `a.market_value or a.hist_median_30d` is safe: `market_value` is None when not live (`history.live_price` returns `None if stale`).
- `vendor_buy_prices` (used by shopping_list/shuffles/leveling/crafting) is already per unit (`app_repo.py:228`, ceil of price/unit_qty). The GB-030 unit bug is in the in-game path only.
- `weekday_profile` weekday mapping `(day+3)%7` is correct (epoch day 0 = Thursday).
- `sales()` `where.replace(...)` aliasing is correct.
- `world()` drops the first parameter correctly for the maps query.
- `farm_route` with empty refs is guarded by the routes (server.py:929, 904).
- World coordinates are 0-100 (`importer.py:592`), so `round(x)` cells are about 1 %.
- `refresh_rollups` uses integer day division.

---

## Per-function inspection table

All rows: inspected = full read plus caller trace. "—" = no finding.

| Function | Lines | Callers traced | Findings |
|---|---|---|---|
| `_passes` | 44-57 | `_cross_finish` | — |
| module memo state, `bump_settings_epoch` | 60-88 | server.py:456, 2107; importer.py:323; warmproc.py:58 | SVC-012; GI-107 |
| `_shared` | 91-124 | search_items/flips/cross_ah/crafting/farming | SVC-003, SVC-004; GB-047, GB-111, GI-107 |
| `Services.__init__` | 130-131 | — | — |
| `default_market` | 134-146 | server.py:347 etc. | — (GB-160 note) |
| `house_type` | 148-150 | many | — (unknown → max cut, conservative) |
| `names` | 152-161 | many | — |
| `item_meta` | 163-164 | item_detail | — |
| `refresh_rollups` | 167-208 | datafile, jobs | GB-043 |
| `status` | 211-250 | /api/status | — |
| `search_items` | 253-277 | server.py:114; advisor:82; briefing; overview | SVC-004; GB-050 |
| `weekday_profile` | 279-317 | /api/best-days; item_detail | — |
| `sales` | 319-351 | /api/sales; ingame auctions; item_detail | — |
| `item_names` | 354-377 | /api/item-names | SVC-006 |
| `item_houses` | 379-422 | item_detail | GB-001 (loc.) |
| `price_forecast` | 425-435 | swing; item_detail | — |
| `swing` | 437-522 | /api/swing | SVC-008 |
| `has_enchanter` | 525-527 | disenchant_finder; my_items | SVC-009 |
| `unit_price`, `buy_quote`, `sell_quote` | 529-546 | DE paths; advisor | — |
| `disenchant_value` | 548-560 | item_detail; my_items; datafile | — |
| `my_auctions` | 562-632 | /api/my-auctions; ingame auctions; alerts | SVC-002, SVC-011; GB-066; KNOWN-IN-FLIGHT (unit price) |
| `disenchant_finder` | 634-707 | /api/disenchant | SVC-008 |
| `item_detail` | 709-748 | /api/items/<key>; advisor | SVC-009 (held); GB-019 |
| `flips` | 751-836 | server.py:656; datafile:378; deals:136; alerts:62; advisor:98; overview; briefing; capital | SVC-004; GB-001/017 (engine) |
| `shuffles` | 839-963 | /api/shuffles | SVC-009 |
| `_shuffle_deposits` | 965-999 | shuffles | — |
| `guides` | 1002-1028 | /api/guides; advisor | — |
| `guide_check` | 1030-1071 | /api/guides/check | — |
| `cleared` | 1073-1125 | vendor_flips | — |
| `cheapest_listing_age_h` | 1127-1135 | vendor_flips | — |
| `vendor_flips` | 1137-1209 | vendor_flips_both | SVC-008; GB-050 |
| `vendor_flips_both` | 1211-1257 | /api/vendor-flips; briefing; datafile:415 | — |
| `shopping_list` | 1259-1392 | /api/shopping-list; ingame:472 | SVC-008, SVC-009 |
| `set_guide_state` | 1394-1412 | POST guide state | — |
| `add_guide_link` | 1414-1427 | POST guide link | SVC-005 |
| `_valuer` | 1430-1433 | world; farm_route | — |
| `world` | 1435-1492 | /api/world | — |
| `farm_route` | 1494-1545 | /api/farming/route; set_active_route; ingame:528 | — |
| `active_route`, `set_active_route` | 1547-1566 | /api/farming/route/active | — |
| `house_pairs`, `last_scan` | 1569-1582 | cross | — |
| `cross_ah` | 1584-1610 | server.py:138; datafile:405; deals:144; advisor:121; overview; capital_rank | SVC-003 (bypass), SVC-012 |
| `no_pair_reason` | 1612-1627 | cross_ah | — |
| `_cross_evaluate` | 1629-1687 | cross_ah | — |
| `_cross_candidates` | 1689-1723 | `_cross_evaluate` | — |
| `_cross_finish` | 1725-1814 | cross_ah | — (variant cart lines never match: GB-036 family) |
| `capital_plan` | 1816-1825 | POST /api/capital-plan | SVC-010 |
| `_providers` | 1828-1847 | crafting | GB-123 |
| `crafting` | 1849-1957 | server.py:711; datafile:431; ingame crafting:113; advisor:103; overview | SVC-003, SVC-009; GB-031, GB-035, GB-047, GB-096 |
| `_catalog_recipes` | 1959-1986 | crafting | — |
| `_shrink_and_impact` | 1988-2012 | crafting | — |
| `_signal_trust`, `signals_shortage`, `signals_flow`, `signals_dips`, `item_signals` | 2017-2090 | /api/signals/*, /api/items/<key>/signals | GB-050 (shortage not memoised) |
| `leveling` | 2096-2346 | /api/leveling; ingame:226 | GB-095 |
| `_leveling_demand_cap` | 2348-2415 | leveling | — |
| `_leveling_made_values` | 2417-2484 | leveling | SVC-009 |
| `_iname` | 2486-2487 | leveling | — |
| `farming` | 2490-2516 | /api/farming; advisor:114; guide_check; farm_route; overview | — |
| `ledger` | 2519-2533 | /api/ledger; overview | — |
| `characters` | 2535-2547 | /api/characters | — |
| `portfolio` | 2549-2577 | /api/portfolio | GB-038 |
| `briefing` | 2581-2673 | /api/briefing | GB-122 |
| `my_items` | 2675-2743 | /api/my-items; briefing | SVC-007, SVC-009 |
| `scorecard` | 2745-2791 | /api/scorecard | SVC-001 |
| `scorecard_rules` | 2793-2796 | /api/scorecard rules | — (body in flipping/scorecard.py, outside scope) |
| `capital_rank` | 2798-2820 | /api/capital-rank | — |
| `overview` | 2822-2862 | /api/overview | SVC-004 (keys); GB-050 |
| `upcoming_events` | 2864-2873 | overview | — |
| `calibration`, `refresh_calibration`, `item_sales`, `own_sync_status` | 2876-2890 | thin wrappers | — |
| `_copy_trust`, `_trust_rows`, `_deposit_risk`, `_potential` | 2893-2931 | internal | — |

## Appendix — files and scripts

| File | Status | Findings |
|---|---|---|
| `src/core/goldintel/services.py` | inspected (all 2,931 lines) | SVC-001 … SVC-012 |
| `api/server.py` (routes calling services) | partially (call sites and validation only) | SVC-003, SVC-006, SVC-010 |
| `alerts.py:115-140`, `companion/ingame/auctions.py:80-110`, `advisor/advisor.py:60-135`, `market/analysis.py:160-262`, `market/disenchant.py:22-134`, `db/app_repo.py:219-231`, `api/warmproc.py:40-70` | partially (as needed for tracing) | supporting evidence |

Reproduction scripts in `/home/claude/bughunt/work/gapservices/`:
- `common.py`: helper
- `r01_scorecard_crash.py`: SVC-001
- `r02_item_names_digits.py`: SVC-006
- `r03_guide_link_ids.py`: SVC-005
- `r04_memo_keys.py`: SVC-003, SVC-004
- `r05_my_auctions_ended.py`: SVC-002
- `r06_misc.py`: SVC-007, SVC-010

All were run; their outputs are quoted above.

# Economic calculation audit

Audited 2026-12-09 on the working copy after 0.20.0 (`a3d4c9f`). Scope: the modules that turn prices into a
profit, a ranking or a days-to-sell figure: `fees.py`, `market/selling.py`, `market/expiry.py`, `market/impact.py`,
`crafting/profit.py`, `crafting/valuation.py`, `crafting/ranking.py`, `crafting/shuffle.py`, `worth.py`,
`flipping/engine.py`, `flipping/crossah.py`, `disenchanting/outcome.py`, `farming/engine.py`,
`farming/route_value.py`; read-only: `market/stats.py`, `market/owned.py`, `market/flow.py`, `flipping/tracker.py`.

Every case below is reproducible: the test named in "Repro" builds the input and asserts the output
(`cd core && python3 -m pytest -q -p no:cacheprovider tests/test_economic_scenarios.py tests/test_no_silent_zero.py
tests/test_undercut_model.py`). All fixtures are synthetic. Nothing here guarantees a profit: every figure is an
estimate with a stated basis.

## 1. What is verified and what is assumed

| Mechanic | Status | Where it enters |
|---|---|---|
| AH cut 5% faction / 15% neutral | **verified** in the client 2026-11-13 (`fees.CUT_RATES`, one table) | every net figure |
| Cut rounding | assumed: rounded **up** (conservative) | `fees.ah_cut` |
| Stackables sell per unit | verified (brief); own auctions resolved by `market/owned.resolve` | unit prices, books |
| Listing lengths 2 / 8 / 24 h | **assumed** (`market/durations.py`; one client record disagreed, GF-11) | chance to sell per listing, deposit risk |
| Deposit formula | **not confirmed**. Used only as learned in game, from sale mail, or as a fitted estimate | `expiry.DepositRisk`, `fees.quote` |
| Deposit refunded on sale | assumed (stated on each quote) | `fees.quote` |
| Disenchant yields | Everloot's player reports, else a **Classic-era table**: not verified for Forever; only "your rates" are observed | `disenchanting/outcome.py`, `crafting/shuffle.py` |
| Skill-up chance model | unverified (`crafting/leveling.SkillBands`); not a money path audited here | levelling planner |
| Expected craft yield | recipe's `qty_expected` if verified, else the midpoint of min-max, flagged | `models.Output.expected` |
| Your share of sales | measured from your auctions, else assumed from competing listings (max 25%, min 2%) | days to sell, sizing |
| Market impact `k` | calibrated from listing depth, else default 0.3 (labelled) | flips, cross-house, craft budget |
| Undercut inflow | observed between snapshots, an estimate (see EC-04) | new, opt-in |

No retail-WoW rule (regional commodities, 48 h listings, crafting orders, quality tiers) is used by these modules.

## 2. Findings

Severity: **High** = a wrong or unlabelled money number; **Medium** = a labelled weakness or a bias in ranking;
**OK** = checked and acceptable. "Fixed" means fixed in this change with a regression test.

### EC-01 Unknown deposit reported as an expected loss of 0 (High, fixed)
- Where: `fees.quote`, `exp_loss = ceil_copper((dep or 0) * (1 - p))`; summed into `CraftResult.expected_deposit_loss`.
- Input: `fees.quote(10_000, house_type="faction", model=FeeModel(), sell_probability=0.5)` (no deposit known).
- Output before: `expected_deposit_loss == 0`. After: `None`, `deposit_known False`, caveat `deposit_excluded`.
- Why wrong: 0 reads as "listing is free"; the true value is unknown. Decision: **None**, because only
  `crafting/profit.py` reads the field. The profit number is unchanged: an unknown deposit is still excluded
  (it cannot be subtracted), and the row now says so in a structured field as well as in `assumptions`.
- Repro: `test_no_silent_zero.py::test_unknown_deposit_has_no_expected_loss_and_is_flagged`,
  `::test_craft_with_unknown_deposit_keeps_profit_but_not_a_zero_deposit`.

### EC-02 Unknown cost shown as full profit in the post-price card (High, fixed)
- Where: `market/selling.best_post_price`, `profit = (net - (cost or 0)) * units`.
- Input: `best_post_price([Listing(420,2,1), Listing(500,30,3), Listing(900,5,1)], 1, 6.3, 0.05, market_value=433)`.
- Output before: `best.profit == 398`, `per_day == 627` (that is the revenue). After: `profit None`,
  `per_day None`, `revenue 398`, `revenue_per_day 627`, `cost_known False`, caveat `cost_unknown`. Same price chosen.
- The only caller (`services/items._post_price`) never passes a cost, so the Item page's card was affected.
- A cost of 0 (farmed) is still a real zero. A best price that loses money now carries `no_profitable_price`.
- Repro: `test_no_silent_zero.py::test_unknown_cost_is_never_shown_as_full_profit`.

### EC-03 Sale likelihood assumed 100% with only a note string (Medium, fixed)
- Where: `crafting/profit.calculate` -> `fees.quote(sell_probability=None)`.
- Input: any craft without a `sell_probability`. Output: profit unchanged (e.g. 850c), now with
  `sell_probability None`, `sell_probability_known False`, `profit_basis "if_sold"`, caveat
  `sale_likelihood_unknown` ("sale likelihood unknown: profit shown is if it sells"); also in `Ranked.to_dict`.
- Note: even with a known probability `fees.quote` scales only the deposit loss, never the revenue; pages apply
  sell-through afterwards (`expiry.apply`). `profit_basis` states that.
- Repro: `test_economic_scenarios.py::test_unknown_sale_likelihood_is_a_structured_caveat_not_a_silent_100_percent`.

### EC-04 No undercut or queue dynamics in days to sell (High, model added, opt-in)
- Where: `selling.best_post_price`, `expiry.days_to_sell`, `flipping.engine.evaluate_flip`, `crossah.demand_marker`.
- Data available: `supply_flow_daily.new_low_units` = units newly posted below the previous snapshot's cheapest
  price, per item, house and day, with `pairs` and `span_ms` (observed).
- Model: `V' = V - min(u, 0.9 V)`; `days = cheaper / V' + yours / (share x V')`. Never shorter than before.
  Used only with >= 6 snapshot pairs over >= 12 h, newest row at most 1 day old; otherwise numbers are unchanged
  and the result carries `days_basis "fixed_queue"` + caveat `undercut_unmodelled` with the data needed.
- Real data (house-113, days 20795-20796, 11 pairs over 16 h; sales = the low end quoted in ECONOMICS_CHANGES):

  | Item | Sales/day | u/day (observed) | 2,000 units at 2% share: before | after |
  |---|---|---|---|---|
  | Runecloth | 92,495 | 14,001 | 1.08 d | 1.27 d |
  | Linen Cloth | 53,288 | 8,774 | 1.88 d | 2.25 d |
  | Mageweave Cloth | 44,058 | 25,318 | 2.27 d | 5.34 d |

- **Limit found, not hidden:** `u` is not a bound. It misses postings bought between snapshots and counts a seller
  who cancels and reposts lower each time (sellers are not identifiable). On house-113, of 27,123 item keys with a
  usable pressure, 6,520 show none, 2,650 are partially adjusted and **16,183 hit the 90% cap** against a rough
  sales proxy (`demand2_daily.sales_est` over the same days): mostly thin items where one new cheaper listing a
  day exceeds sales. For those the model says "a passive listing may never sell", which is plausible but
  unvalidated. Therefore the adjustment is **opt-in** (`undercut=`), default numbers are unchanged, and it should
  be compared with the Scorecard's predicted-vs-actual days before it drives a ranking.
- Data that would make it sound: per snapshot pair, new cheaper units split into relists and fresh supply (needs
  seller identity, which Blizzard's data lacks), or your own auctions' observed queue position over time.
- Repro: `test_undercut_model.py` (liquid, thin, no-sale, stale, no flow data, own-purchase exclusion, bounds).

### EC-05 Unknown market impact shown as cost 0 (Medium, flagged)
- Where: `impact.line` returns `cost 0` with `pct None`; `FlipOpportunity.impact_cost 0`; `crossah.spending_plan`.
- Input: `impact.line(1000, 10, {"k": 0.3, "source": "default"}, None, 3)`. Output: `pct None, cost 0`, now
  also `known False`, `cost_estimate None`. Flips carry caveat `impact_unmodelled`; plan rows `impact_known`.
- `cost` stays 0 because callers I do not own subtract it (`crafting/budget.py`); see section 4.
- Repro: `test_no_silent_zero.py::test_unknown_impact_is_not_reported_as_no_impact`.

### EC-06 Unpriced farming loot valued at 0 (High for routes, fixed)
- Where: `farming/route_value.ItemValuer.value` -> `unit 0`, multiplied into `expected_value`.
- Input: two drops at 50%, one priced 100c x2, one with no AH and no vendor price.
- Output before: second row `unit_value 0, expected_value 0.0`, no count on the route. After: `unit_value None`,
  `expected_value None`, `priced False`; visit and route carry `unpriced_items`, `unpriced_count`,
  `value_complete False` and a note; totals unchanged (they never included it) but are labelled a lower bound.
- Sessions (`farming/engine.session_gph`): an item with neither price is now listed in `unvalued_items`
  (`value_complete False`). The headline is exposed as `gph_theoretical` with `gph_label`/`gph_basis`; the old
  `gph_net_estimated` is kept with the same number.
- Repro: `test_no_silent_zero.py::test_route_item_without_a_price_is_excluded_and_counted_not_zero`,
  `test_economic_scenarios.py::test_session_gold_per_hour_is_labelled_theoretical_and_unvalued_loot_is_counted`.

### EC-07 Disenchant and shuffle: unpriced material silently dropped; basis not on the row (Medium, fixed)
- Materials **are** valued net of the cut: `outcome.net_unit = unit x (1 - cut)`; shuffle `sell = price x (1 - cut)`.
- `de_outcome({}, table(10: 2.0, 11: 0.5), price 10 -> 1000, 11 -> None, cut=0.05)`: `net 1900`. Before: only
  `unpriced [11]` and `priced_share`. After: also `complete False`, `incomplete_reason`, per-row `priced`,
  and `yield_basis` on the outcome and every row ("typical rates ... not verified for WoW: Forever").
- Shuffle: a disenchant material with no way to sell was skipped. Rows now carry `unpriced_materials`,
  `profit_is_lower_bound`, `disenchant_basis`, `value_basis`, `cut`.
- Repro: `test_no_silent_zero.py::test_disenchant_material_without_a_price_makes_the_outcome_incomplete`,
  `test_economic_scenarios.py::test_shuffle_values_materials_after_the_cut_and_labels_the_disenchant_basis`.

### EC-08 No cost of capital on long holds (Medium, exposed)
- Where: `flipping/engine` (`long_term` has no days limit; sized on 30 days of demand).
- No market interest rate exists in the game, so none is assumed. `realised_capital_rate(flips)` computes the
  user's own return per copper-day from the flip tracker's realised flips (>= 10, positive overall);
  `opportunity_cost(capital, days, rate)` = capital x rate x days. `FlipOpportunity.opportunity_cost` is `None`
  with the reason unless a caller passes `capital_rate`; it is reported beside the profit, never subtracted.
- Example: 15,600c for 13.8 days at a realised 5% a day = 10,764c against an expected profit of 9,100c.
- Repro: `test_economic_scenarios.py::test_opportunity_cost_uses_only_your_own_realised_return_never_a_default`.

### EC-09 Net worth sums unread gold as 0 (Low, flagged)
- `worth.value_inventory`: account `gold` adds 0 for a character never read. `gold_known` existed; now also
  `gold_unknown`, `net_worth_complete`, `net_worth_basis` ("a lower bound: ...").

### Checked and acceptable

| Area | Check | Result |
|---|---|---|
| Gross vs net | `CraftResult.gross_revenue`, `ah_cut`, `net_revenue`, `profit` are separate; flips: `gross - cut - cost` | OK (`test_liquid_market...`) |
| Cut | `ceil(price x rate)`; unknown house uses 15% | OK (`test_neutral_house_takes_15_percent_rounded_up`) |
| Cut on a batch | crafts take one cut on the batch total; per-unit sales round each sale up, so the real cut can be up to 1c per sale higher | acceptable, sub-copper per unit |
| Deposit loss | deposit x (1 - p); expected expiries `sum (1-p)^k`, capped by posting rules | OK (`test_deposit_loss...`, `test_thin_market...`) |
| Unit prices | `owned.resolve`: commodity buyout is per unit, item buyout is the stack, unknown kind stays None | OK (`test_commodities_are_priced_per_unit_everywhere`) |
| Reagent cost | missing price -> incomplete, profit None | OK (`test_crafting_chain_with_a_missing_input...`) |
| Craft output | `makes_qty` multiplies revenue and cost correctly; midpoint yield flagged; no proc model | OK; procs: none assumed |
| Depth | flips walk real listings cheapest first (`_take_cheapest`, `_tiers`); stacks treated as divisible | GF-22 stands for non-commodities |
| Volatility | unknown volatility fails every strategy cap (never 0); `_risk` counts unknown as 0.5 (high) | OK, conservative |
| Outliers | a 1c and a 999g listing change market value by <= 1c; flips resell at the 30-day median | OK (`test_a_1c_and_a_999g_listing...`) |
| Stale data | a flip needs a live price; alerts fire on live prices only | OK (`test_stale_prices_never_make_a_flip`) |
| Negative profit | flips with profit <= 0 are rejected; shuffles need profit > 0 and min ROI; losing crafts show a negative number | OK (`test_negative_profit...`) |
| Capital sizing | `allocate` walks price tiers, caps per item, never exceeds listed units | OK (`test_low_capital...`) |
| Realised vs estimated | flips: `flipping/tracker.py` (mail); farming: `farming/realized.py`; estimates never overwrite them | OK |
| Risk adjustment | `allocate` ranks by ROI x {low 1.0, medium 0.7, high 0.4}; crafting score weights | **assumed constants**, ranking only, no money figure; should be labelled in the UI |
| Sell-through default | `expected_value` values unsold units at the vendor price, 0 when unknown | conservative, reported as `salvage_unit` |
| `expiry.assess` | `cost 0, known False` when the deposit or chance is unknown | labelled (`known`, `basis`); left unchanged because a byte-for-byte fixture pins it |

## 3. Silent-zero triage (GF-13)

`core/tests/test_no_silent_zero.py` scans the 14 modules for `or 0` / `.get(k, 0)` on money-typed lines. Every hit
is in its allow-list with a class and a reason; a new one fails the test, and so does a stale entry.

| Class | Count | Examples |
|---|---|---|
| (i) legitimately zero | 28 | unit counts, accumulators, branches guarded by `if impact and v` |
| (ii) unknown that must stay None: fixed | 5 sites | EC-01, EC-02, EC-06 (two), EC-07 |
| (iii) unknown with a labelled default | 9 | salvage 0, unknown impact (flagged), unread gold (flagged), unknown vendor price in a session |

## 4. Fixes needed in files outside this audit's ownership

| File / function | Problem | Exact fix |
|---|---|---|
| `services/items.py` `_post_price` | never passes `cost`; no undercut | pass `cost=` (the item's average buy cost from the flip tracker or `None`), and `undercut=undercut_pressure(self.repo, market_id, item_key, self.clock())`; show `days_basis` and `caveats` |
| `web/app.js` "Best price to post" card | text says "Assumes nobody posts under you" unconditionally; would show `profit` | read `post_price.days_basis` / `caveats`; show revenue when `cost_known` is false |
| `services/flips.py` (flip scan) | fixed queue | pass `undercut=True` and `capital_rate=realised_capital_rate(track(self)["flips"])` to `evaluate_flip` **after** validating EC-04 against the Scorecard. Checked on `tools/make_sample_db.py`: its one flip (2 units, 7.0 days, 8c) is unchanged with `undercut=True`, because the measured inflow is the flip's own bargain units, which are excluded |
| `services/opportunities.py` `_days_to_sell` | `units / (rate x share)`, ignores units ahead and undercutting | use `expiry.days_to_sell_detail(units, cheaper, rate, share, undercut)` and copy `days_basis` to the row |
| `services/opportunities.py:116-221` (per GF-13, not re-read) | `_money(x or 0)` prints "<= 0c" for a missing limit | `"unknown" if x is None else _money(x)` |
| `posting.py:130` cost floor (per GF-13, not re-read) | `deposit or 0` | keep the floor but add `deposit_known: False` to the result when the deposit is None |
| `crafting/budget.py` `_impact_line` | subtracts `impact.line()["cost"]` (0 when unknown) | show `known False` as "impact not estimated"; do not label the line "after impact" |
| `services/overview.py:153` (per GF-13, not re-read) | `total_gold` sums a never-read balance as 0 | use `worth`'s `gold_unknown` / `net_worth_complete` and label the tile "at least" |
| `companion/datafile.py:717-718` (per GF-13, not re-read) | route `loopYards` / `minutes` 0 when unknown | write `nil` (omit the key) and let the addon show "unknown" |
| `services/farming.py`, farming UI | headline uses `gph_net_estimated` / `gold_per_hour` | label with `gph_label`; show `unpriced_count`; render `unit_value None` as "no price" |
| Disenchant UI (`web/app.js:2725-2734`) | "counted as 0" wording | use `complete` / `incomplete_reason` ("not counted: a lower bound") and show `yield_basis.label` |
| `crafting/valuation.VendorProvider` (GF-12) | confidence 0.95 and no age for vendor buy prices | carry `observed_at` and lower confidence with age (owned here, not changed: it changes ranking numbers and needs the vendor-price source work) |

## 5. Not verified

- The deposit rule, listing lengths and cut rounding in the client (GF-02, GF-11).
- Whether undercut-adjusted days predict real days better than the fixed queue (needs the user's own auctions).
- Disenchant yields on Forever beyond the user's own recorded disenchants.
- The full test suite (not run here: shared machine); only the subsets listed in ECONOMICS_CHANGES.md section 3.

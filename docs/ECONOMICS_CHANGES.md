# Unreleased: whole-house reads per house (perf pass 3)

## No number changes

Flipping, Crafting, Neutral ⇄ Faction, item search, Farming, vendor flips, the price alerts and the scorecard's
recorded signals now read what a whole-house build needs per house in a few bulk statements instead of one query
per item (docs/audits/PERFORMANCE_FINDINGS.md §7). **No price, profit, estimate, confidence, ranking or label
changes**: the same rows are read and the same arithmetic is done on them.

Evidence: `core/tests/test_house_context_equivalence.py` runs every one of those builders on the synthetic sample
database with the per-house context on and off and asserts deep equality of the Python results;
`core/tests/fixtures/opportunity_board_golden.json` is unchanged (its tests pass); on the real-data copy of
`/tmp/econ/econ.db` the JSON of 17 pages x 2 houses (Overview, Flipping x3, Crafting, crafting catalogue,
Neutral ⇄ Faction, item search x2, Farming, vendor flips, Opportunities fresh and Best actions, alerts, briefing,
shortage, flow) hashed the same before and after (frozen clock, cold, no kept results).

One ordering was made explicit rather than left to the query plan: an item's sold-units evidence
(`services/items.cleared`, used by vendor flips) now orders its Blizzard rows by observation time **then row id**.
Rows observed at the same moment came in that order already (the index's order); the change only pins it.

# 0.26.0

## Third-party sales figures (TSM via Umbral Market, TSM region file): opt-in, off by default

Nothing changes unless you turn a source on (`external_sales.umbral`, `external_sales.tsm`; both off by default):
no request is made, no table is read, every number, label and ranking is what it was (the golden board and the demand
tests run with the sources off; `test_default_off_makes_no_request_and_changes_no_number`). With a source on and
`demand.external` not off (its default), these change, all labelled (docs/EXTERNAL_SALES.md):

- **Demand, per-house figure present** (rules as revised by the 0.26.0 independent review; docs/EXTERNAL_SALES.md
  "How the figures enter the numbers"):
  - a figure under 0.05 a day ("TSM users recorded no sales") is evidence only: no number changes, caveat
    `external_none_recorded`; an item with no own estimate stays unknown. Before the review (synthetic): 2 h of
    snapshots, 4.0 a day (0.6-21.1) → 0.0 a day (0-0); an item with no snapshot pair → 0.0 a day, sell-through 0.
    Now: 4.0 (0.6-21.1) unchanged; the other stays unknown.
  - own range and figure 5x or more apart: flagged (`external_disagrees`, marker `flag_house`), never overridden.
    A week of 8-hourly snapshots measuring 48.2 a day (42.5-54.6), labelled poor for its spacing, against a figure of
    2.0: before the review 2.0 a day; now 48.2 unchanged and flagged. 21 h of hourly snapshots with no sale against
    12.0: before 3.6 a day (1.3-6.3) still marked prior-only; now unchanged (no sale seen) and flagged.
  - own estimate missing, prior-only, or with a sampling range ratio above 3: the figure is the rate (`method`
    `external_house`, label poor, assumed 0.5x-2x range, never below the sales seen for certain). 2 h of snapshots,
    4.0 a day (0.6-21.1, ratio 25.3), sizing 0.6 → 3.0 a day (1.5-6.0), sizing 1.5. An item with no snapshot pair now
    has an estimate (2.0 a day, 1.0-4.0) where it had none: such items can now appear in lists that need a sales
    rate, with the poor label and the `external_house` caveat. A prior-only estimate the figure does not contradict
    (21 h, no sale, upper guide 0.3, figure 0.6) → 0.6 a day (0.3-1.2), prior-only cleared, "no sale seen in 21 h".
  - otherwise (a measured estimate with a usable range, any label): a weak prior worth 6 h of snapshots. A week of
    hourly snapshots: 19.8 (17.2-22.6) → 19.1 (16.6-21.8) against a figure of 6; 14 h of hourly snapshots: 14.8
    (8.8-23.2) → 10.9 (6.6-17.0) against 2; the 8-hourly week: 48.2 (42.5-54.6) → 47.4 (42.0-53.4) against 40 (before
    the review: replaced by 40). Labels do not change; the range ratio (and the `wide_range` caveat) stay Gold
    Intel's own. Sizing, days to sell, sell-through and the profit a day built on them move with the new low end /
    middle.
  - every estimate the figure changed is floored at your own sold units a day at that house (sale mails over the
    14-day window, `own_floor`): 2 h of snapshots with 70 sold by you in the last 7 days and a figure of 3.0 → 5.0 a
    day (5.0-6.0), sizing 5.0 (before the review: 3.0, sizing 1.5).
- **Region figures** change no number: an own estimate 5x or more away from TSM's region sold per day gets the caveat
  `external_disagrees`. A substituted estimate is no longer compared with the region figure.
- **Sell-through / expected deposit cost:** where demand is unknown (no formula possible) and you have under 10 own
  auctions of the item with an outcome, TSM's region sale rate is the chance to sell per listing (`external_region`):
  "not estimated" → e.g. p 0.5, 87.5% sold over 3 listings. Next to a formula result it is only attached
  (`p_external`). Your own measured sell-through always wins.
- Your own measured sales stay authoritative (the own-sales floor inside the layer; the shared-sales floor after it).
- **Not changed:** the impact model's fast ranking (`rates_market`), prices and market values, and the **in-game data
  file**: it is now built entirely with the figures off (`external_read.own_only`), so its rates, days, sell-through,
  "no demand evidence" marks and Home-list rankings are Gold Intel's own even with a source on (before the review the
  in-game intel / deals / crafting rates and the Home list could reflect the figures).
- **Bias check:** the zero cases are counted (`zeros`) and a smoothed ratio (own + 0.1) / (external + 0.1) keeps them;
  the verdict rests on it (`ratio_basis`).
- **Credits:** advisor answers carry top-level `credits`; the item payload carries them when its "At every house"
  rows or its own estimate were shaped by the figures; so do swing trades, content-event plans and playbooks, guide
  checks, inventory health, shuffles (sell lines and route nodes) and My sales' "estimated sales here", with the row
  marker; `/api/external-sales/status` serves the keyed `credits` {umbral, tsm} (and `credits_table` per marker kind,
  incl. the new `flag_house`) for the bare-list item search. No number changes from these markers.

# 0.25.0

## Post price ranked after each price's own expected deposit loss

The Best price to post used to choose a price before the deposit and only then (0.24.1) take the expected deposit
cost off that one price. Each candidate now carries its own expected deposit cost (deposit x expected expiries
before a sale, which grow with the units listed below it), and the candidates are ranked on profit per day after
it (`ranked_on`, `deposit_ranking`). Two guards: when every price loses money after the deposit, the smallest
total loss wins (not the smallest loss a day); and the deposit risk never raises the price, because a one-off
cost spread over more days only looks smaller per day (a dearer pick keeps the before-deposit price and says so).
The never-raise guard only compares with prices that still make money after their own deposit, so it never swaps
to a price that loses once its deposit is counted, and "no profitable price" is said only when none is (0.25.0
review H1). When the deposit or the chance to sell is unknown for any candidate, the ranking is the old one and
says why.
Example (synthetic: 5 units, cost 400c, learned deposit 100c a unit): before 1299c, after 999c (expected
deposit cost 707c at 999c, 1500c at 1299c). On the real database no deposit is learned yet, so nothing changes.

## Weekly patterns, missed deals, data health, undercut validation (new, read-only)

New evidence pages; no existing number changes. Weekly patterns need 3+ weeks per bucket and beat a shuffle test
(p <= 0.01) after the AH cut; with 14 days of history they say "not enough weeks". Missed deals are estimates at
the prices then, with lifetimes as upper bounds at snapshot resolution; a buy alert's announced market value is
not used as the deal's price limit (it stretched lifetimes). Hour-of-week patterns are always labelled estimates,
and every pattern notes that its spread is measured on the weeks it was chosen from. Data health reports the jump
and break checks as unknown when the house has no daily prices yet or only days-old ones. The undercut model stays off until the
validation's decision rule is met on your realised postings (docs/UNDERCUT_VALIDATION.md).

## Scorecard replay scored the data repo's Blizzard days as an unknown source

`price_daily` rows filled from the data repo carry the source `repo:blizzard_api` (sources/hub.REPO_SOURCE).
The replay's confidence (`flipping/scorecard.replay_confidence`) looked that name up in SOURCE_RELIABILITY,
did not find it, and used the unknown-source value 0.3 instead of 0.95. Every replayed price came out Low, and
the balanced, commodity and conservative rules rejected them on confidence: on the real database the replay
produced 0 signals at both houses. The name is now read as the Blizzard data it is. Live quotes were not
affected (snapshot batches keep the source `blizzard_api`). **Effect:** Scorecard replay rows, verdicts and
demotions can change, because those rules now see the replay's prices at their real confidence.

## Confidence calibration (new, measured; adjustment opt-in)

Scorecard → *Does confidence predict results?* (GET /api/confidence-calibration; docs/CONFIDENCE_CALIBRATION.md):
per confidence level, the number of signals, hit rate and mean net return with a 90% by-day interval, from the
replay and from your realised cart trades, kept separate, plus ordering tests and a verdict. The confidence a row
showed is now kept with each cart prediction (`trade_prediction.conf`, migration 21; never 0 when unknown).
`opp.calibrate` (default off) lowers conf_effective to the hit rate your own trades delivered per level, once
each level has 20 realised outcomes; it never raises a confidence. No live number changes while it is off.

## One build for the board and Best actions; Best actions ranks on the confidence now

The board, Best actions, the layered board and the advisor now read one build (`build_id`). Before ranking, the
layer sets each row's `conf` to its aged value (`conf_effective`), so a build served up to 1 h after it was made
ranks on today's confidence, as one built now would. Example (sample data, build served 50 min later): a craft
built at confidence 0.731 is ranked at 0.654. Board figures are unchanged (golden fixture unchanged).

# 0.24.1

## The item page's Post side now carries the deposit

**Before:** the order ticket's Post side and the Best price to post card always said the deposit was "unknown, not
included", because the post-price result (`services/items._post_price`) had no deposit at all.

**Now:** the result has a `deposit` block (`services/items._post_deposit`): the deposit for posting what you hold at
your posting rules' listing length (`amount`, copper or null), its `basis` (`learned` in game, `mail` from your sale
mail, `estimate` from the community-reported formula only where it fits your own learned deposits, or null), the
listing length, and the **expected deposit cost** with its basis. All of it comes from `market/expiry.DepositRisk`, the
same source the Flips, Crafting and Desk rows use (learned via `market/deposits.learned` / `deposit_for`, then sale
mail, then `deposit_estimate.estimate`).

**Counted once:** `market/selling.best_post_price` contains no deposit (its profit is (price × (1 − cut) − cost) ×
units), so nothing was double counted. What is taken off is not the deposit itself (it comes back on a sale, assumed
for Forever) but the expected deposit cost: deposit × expected expiries before a sale (chance to sell per listing from
your own auction outcomes, else the demand formula; capped by your posting rules' stop). It is put in new keys on the
best price: `profit_after_deposit`, `per_day_after_deposit`, `revenue_after_deposit`, `revenue_per_day_after_deposit`.
`profit`, `revenue`, `per_day` and every candidate stay as before (the price is still chosen before the deposit).
When the deposit is unknown, or the chance to sell cannot be estimated, no after-deposit key is added and nothing is
taken off: never a 0 for an unknown.

**Displayed numbers that change:** only for items with a known deposit and a chance-to-sell estimate. Example
(synthetic, test `core/tests/test_post_deposit.py`): 3 units, cost 300c, learned deposit 70c for 10 at 8 h (assumed
length) → 21c for 3; best price 4s 99c, profit 5s 22c before; expected deposit cost 62c (2.95 expected expiries); the
ticket's Profit now reads 4s 60c, profit a day 1s 64c → 1s 45c. For items without a learned deposit (every item in a
database without addon deposits) nothing changes.

**Not verified:** the deposit refund on sale and the 2/8/24 h listing lengths are assumptions (market/durations.py);
the reported deposit formula is not confirmed by Blizzard.

---

# Economics changes (2026-12-09)

Two assumptions made net profit and days-to-sell look better than they are. Both are now more cautious.
Neither change can make a number more optimistic than it was. Everything below is an estimate with its basis
stated; no profit shown by Gold Intel is guaranteed.

How to read the labels used here:

| Label | Meaning |
|---|---|
| verified | checked in the game client |
| observed | read from Blizzard's auction data or from your own addon data |
| calculated | arithmetic on observed values |
| assumed / estimated | a modelling choice or an unconfirmed rule, labelled wherever it is used |

---

## 1. Estimated deposit where none was learned

### What the number was

A deposit was counted only when the addon had learned it in game for that item, house and listing length
(`market/deposits.py`), or when it was on your sale mail for the item (`market/expiry.DepositRisk`). For every
other item the expected deposit cost was left out and the row said "deposit excluded". That overstates the
profit of items you have never posted, most of all gear with a high vendor price.

### What it is now

The order is unchanged, with one new last step:

1. learned in game (unchanged)
2. your sale mail (unchanged)
3. **new:** an estimate from the community-reported formula, but only if all of these hold:
   - the formula **fits your own learned deposits** for that kind of house (faction or neutral, judged
     separately),
   - that listing length was itself among the deposits checked (each length has its own reported rate),
   - the item's vendor price was **confirmed by your WoW client** (not a catalogue value).
4. otherwise: no cost, "deposit excluded", exactly as before.

A row using step 3 carries `deposit_source: "estimated"`, `deposit_estimated: true`, a `deposit_fit` summary and
a `deposit_basis` that starts with `estimated (formula fitted to N of your deposits)`. All existing keys are kept.

### The candidate formula: reported, NOT confirmed

Reported by two community guides (accessed 2026-12-09; Blizzard has not published a formula for Forever):

- https://epiccarry.com/blogs/wow-forever-auction-house-deposit/
- https://conquestcapped.com/guides/wow-forever/wow-forever-auction-house/

> deposit per unit posted = 5% / 20% / 60% of the item's vendor sell price for a 2 h / 8 h / 24 h listing at a
> faction house; five times that at the neutral (Blackwater) house; at least 1 copper.

Not known, and handled conservatively: the rounding (rounded up), whether the 1 copper minimum is per unit or
per posting (per posting; deposits that small are not used as evidence), and whether any rate was hotfixed. The
2/8/24 h listing lengths are themselves assumed until the client confirms them (`market/durations.py`); the fit
tests the formula together with that table, so a wrong table shows up as "does not fit".

### The fit (`market/deposit_estimate.fit`)

For every learned deposit of an item with a client-confirmed vendor price, the ratio observed / formula is
computed. Per kind of house the app reports the number of deposits and distinct items, the median ratio, the
range, and the share of deposits within 10%.

| Verdict | Condition |
|---|---|
| fits | at least 8 distinct items with at least 4 different vendor prices, median ratio within 5% of 1, at least 80% of deposits within 10% |
| does not fit | enough items, but the numbers disagree |
| unverified | too few deposits to say |

Why these thresholds:

- **8 items, 4 vendor prices:** one item cannot test a rule of the form "x% of the vendor price". Eight items
  with different vendor prices test the proportionality itself.
- **5% on the median:** the reported rates differ from each other by 3x to 4x and from the neutral house by 5x,
  so a wrong rate or house factor misses by far more than 5%.
- **80% within 10%:** tolerates a few odd deposits (a vendor price hotfixed since the client read it) without
  accepting a formula that is wrong for a whole group of items.
- **Deposits under 20 copper are ignored:** 1 copper of rounding moves them by 5% or more.
- **3 items per listing length:** a fit on 8 h deposits says nothing about the 24 h rate.

### Evidence

- The formula: the two guides above. Status: reported, unverified.
- The fit: your own learned deposits (observed). Until there are enough, nothing changes.
- The real market database used for section 2 has no addon data, so it has no learned deposits and no
  client-confirmed vendor prices: on it the verdict is "unverified" and every row is unchanged. The example
  below is therefore **synthetic**.

### Worked example (synthetic values)

An item never posted, client-confirmed vendor price 20s (2,000c), 3 units, 8 h listing at a faction house.
Demand low end 2 a day, share 25%, nothing cheaper: chance to sell per listing 5.55%, stop after 3 expiries,
so 2.68 expected expiries before a sale.

| | Before | After, no fit | After, formula fits 8 of your deposits |
|---|---|---|---|
| Deposit | not known | not known | 12s (20% x 2,000c x 3), estimated |
| Expected deposit cost | not counted | not counted | about 32s (12s x 2.68) |
| Row label | deposit excluded | deposit excluded | estimated (formula fitted to 8 of your deposits) |
| Expected profit of a 50s row | 50s | 50s | about 18s |

"After, no fit" is byte-for-byte the old output: `tests/test_deposit_estimate.py` compares it with output
captured from the code before the change (`tests/fixtures/deposit_estimate_pre_change.json`).

---

## 2. Competition-aware default share of sales

### What the number was

Until your own sales measured it, you were assumed to win a flat **25%** of a house's sales of an item
(`market/demand.DEFAULT_SHARE`). Days to sell, order sizing, stock cover and the chance to sell per listing all
use that share.

### What it is now

A measured share (from your own auctions, `market/calibration.py`) always wins and is unchanged. Only the
unmeasured default changed:

```
share = min(25%, 1 / (competing listings + 1)), never below 2%
```

- **competing listings** is the item's listing count at the house on its newest daily row within the last 3
  days (`price_daily.listings`: the mean number of listings per snapshot that day). An older or missing count is
  "unknown" and keeps 25%.
- With 0 to 3 listings the result is still 25%. From 4 listings it falls; from 49 listings it is at the floor.
- **Floor 2%:** the lowest share the app accepts as a *measured* share (`calibration.SHARE_CLAMP`). Listings
  over-count sellers, so an equal split per listing on a house with thousands of listings would give a fraction
  of a percent, lower than any measurement could report.

The estimate says which case applies in `share_basis`:

| `source` | `label` |
|---|---|
| `yours` | measured |
| `listings` | assumed from N competing listings |
| `default` | default 25% |

### Why

Forever has one house per region, ruleset and faction, with hundreds of thousands of auctions. One seller among
hundreds of listings of a crowded commodity will rarely win a quarter of its sales.

### Limits of the evidence (please read)

- **Sellers are not identifiable in Blizzard's auction data.** Listings are a proxy for competitors. One seller
  can hold many listings (this overstates competition), and your own listings are counted as well, because they
  cannot be told apart.
- "An equal split between listings" is an **assumption**, not a measurement. Buyers take the cheapest first, and
  the queue model already puts cheaper stock ahead of you; applying a small share on top is deliberately
  cautious and may be too cautious for a seller who always undercuts.
- The 2% floor may still be optimistic for an item with thousands of listings.
- The only real fix is your own data: after 10 auctions with a known outcome and 24 h listed, your measured
  share replaces the assumption for that item and house.

### Real data: market `forever.us.house-113` (US Horde house)

Observed data: 14 days of hourly Blizzard snapshots (days 20782 to 20795). Sales a day is the app's own
estimate (low end of its 80% range); listing counts are from day 20795. Days to sell = units / (sales a day x
share), with nothing listed cheaper (cheaper stock adds the same wait before and after).

| Item | Sales/day (low end, estimated) | Listings (observed) | Share before | Share after | Units posted | Days to sell before | Days to sell after |
|---|---|---|---|---|---|---|---|
| Runecloth | 92,495 | 420 | 25% | 2% | 2,000 | 0.09 | 1.08 |
| Linen Cloth | 53,288 | 240 | 25% | 2% | 2,000 | 0.15 | 1.88 |
| Mageweave Cloth | 44,058 | 412 | 25% | 2% | 2,000 | 0.18 | 2.27 |
| Blight (thin) | 2.0 | 8 | 25% | 11.1% | 1 | 2.0 | 4.5 |

For comparison, a thin item with few listings is unchanged: Red Dragonscale Leggings, 1.5 sales a day, 3
listings, share 25% before and after, 2.7 days for one unit.

What this means in units: with Linen Cloth the old default assumed you could sell about 13,300 a day; the new
one assumes about 1,070. For the three cloths the wait is 12.5 times longer; it is still short for ordinary
quantities, but sizing no longer suggests thousands of units a day.

Across the whole house: of 5,953 items with a demand estimate, 5,025 now get a share below 25%, and 1,203 of
those are at the 2% floor. 928 keep 25%.

### Worked example

Posting 2,000 Linen Cloth, nothing cheaper:

- Before: 2,000 / (53,288 x 0.25) = 0.15 days.
- After: 240 listings, so share = max(2%, 1/241 = 0.41%) = 2%; 2,000 / (53,288 x 0.02) = 1.88 days.

One Blight: before 1 / (2.0 x 0.25) = 2.0 days; after share = 1/9 = 11.1%, 1 / (2.0 x 0.111) = 4.5 days.

---

## Where the new numbers appear

They flow through the dict that `demand.estimate` / `demand.estimate_market` return (`share`, `share_basis`),
so every page that reads `demand.share(estimate)` gets the new share without a code change: flips, Neutral ⇄
Faction, crafting, My Items, your auctions, vendor flips, stock-up plans, inventory health, the in-game data
file, the deposit-risk chance to sell.

Pages that use their own flat 25% constant instead of the estimate's share are **not** changed by this work
(listed in the completion report for follow-up).

## Tests

- `core/tests/test_deposit_estimate.py`: no learned deposits (unchanged, byte-for-byte), deposits that fit,
  deposits that do not, too few, neutral house, unverified vendor price, unchecked listing length.
- `core/tests/test_share_competition.py`: 0 / 3 / 50 / 5,000 listings, measured share overrides, unknown and
  stale listings, liquid versus thin market, no sale seen, never more optimistic than before.

---

# Economic integrity pass (2026-12-09, after 0.20.0)

Full findings with reproducible cases: `docs/audits/ECONOMIC_CALCULATION_AUDIT.md`. The rule for this pass: no
profit, ranking or days figure changes unless it was wrong; unknown values stop reading as 0; everything new is
an additive field. Nothing here guarantees a profit.

## 1. Numbers that changed

| Where | Example | Before | After | Why |
|---|---|---|---|---|
| `fees.quote(...).expected_deposit_loss`, deposit unknown | 100s sale, 50% chance to sell, no deposit known | `0` | `None` (+ `deposit_known False`, caveat `deposit_excluded`) | an unknown deposit is not a free listing |
| `CraftResult.expected_deposit_loss` and each `OutputLine`'s, deposit unknown | any craft sold on the AH without a learned deposit | `0` | `None` | same; **profit unchanged** (the deposit was and is excluded, and the row says so) |
| `OutputLine.expected_deposit_loss` of an unpriced output | product with no price | `0` | `None` | unknown, not zero |
| `selling.best_post_price` candidates when `cost` is not given | 1 unit, book 420c x2 / 500c x30 / 900c x5, 6.3 sold a day, cut 5% | `profit 398`, `per_day 627` | `profit None`, `per_day None`, `revenue 398`, `revenue_per_day 627`, `cost_known False` | the revenue was shown as profit. Same price chosen (419c), same days (0.63) |
| `route_value.visit_value` row of an item with no AH and no vendor price | drop 50% x1 | `unit_value 0`, `expected_value 0.0`, `used True` | `unit_value None`, `expected_value None`, `used False`, `priced False` | unknown, not worth 0. Totals unchanged (it never added anything); now labelled a lower bound with `unpriced_items` |

No flip, cross-house, craft, shuffle, disenchant or farming **profit, ROI, ranking or days** changed by default.

## 2. New fields (additive)

- **Sale likelihood** (`crafting/profit.py`, `crafting/ranking.py`): `profit_basis: "if_sold"`,
  `sell_probability` (None = unknown), `sell_probability_known`, `deposit_known`, `caveats` (codes
  `sale_likelihood_unknown`, `deposit_excluded`), `incomplete_reason`. `fees.FeeQuote`: `sell_probability`,
  `deposit_known`, `caveats`.
- **Undercut pressure** (`market/selling.py`: `undercut_pressure`, `undercut_pressure_many`, `undercut_rate`;
  `market/expiry.py`: `days_to_sell(..., undercut_per_day=None)`, `days_to_sell_detail`). Results carry
  `days_basis` (`fixed_queue` or `undercut_adjusted`) and `caveats` (`undercut_unmodelled` with the data needed,
  `undercut_saturated`). `best_post_price(..., undercut=None)`, `evaluate_flip(..., undercut=None)` and
  `crossah.demand_marker(..., undercut=None)` accept it. **Opt-in**: without the argument every number is the
  0.20.0 number.

  Formula (an estimate; the listing lengths and "new cheaper stock stays cheaper" are assumptions):
  `V' = V - min(u, 0.9 V)`, `days = cheaper / V' + yours / (share x V')`, where `u` = units a day newly posted
  below the cheapest price (`supply_flow_daily.new_low_units`, observed; needs 6 snapshot pairs over 12 h, newest
  at most a day old). A flip's own bargain units are taken out of `u` first.

  Worked example (real house-113 data, 2,000 units at the 2% share): Runecloth 1.08 -> 1.27 days;
  Linen Cloth 1.88 -> 2.25; Mageweave Cloth 2.27 -> 5.34. Thin market (synthetic): 2 sold a day, 3 a day posted
  below the floor, 1 unit at 25% share: 2.0 -> 20 days, flagged `undercut_saturated` (a lower bound).
  Known limit: on house-113 most thin items hit the cap (16,183 of 27,123 keys with a usable pressure), so this
  is a pessimistic case to validate against your own auctions before it ranks anything.
- **Cost of capital** (`flipping/engine.py`): `realised_capital_rate(flips)` (your own profit per copper-day, from
  10+ realised flips with a positive total), `opportunity_cost(capital, days, rate)`;
  `FlipOpportunity.opportunity_cost` (None with the reason unless a rate is passed), `opportunity_cost_basis`,
  `profit_after_opportunity_cost`. Never subtracted from the profit shown; no default rate exists.
  Example: 15,600c tied up 13.8 days at a realised 5% a day = 10,764c, against an expected profit of 9,100c.
- **Market impact unknown** (`market/impact.line`): `known`, `cost_estimate` (None when unknown);
  `FlipOpportunity.caveats` gets `impact_unmodelled`; cross-house plan rows get `impact_known`.
- **Farming** (`farming/engine.py`, `farming/route_value.py`): `gph_theoretical`, `gph_label`, `gph_basis`,
  `sell_through_assumed`, `unvalued_items`, `value_complete`; zone rows `median_gph_theoretical`,
  `sessions_incomplete_value`; routes `unpriced_items`, `unpriced_count`, `value_complete`. Old keys keep
  their numbers.
- **Disenchant and shuffle**: outcome `complete`, `incomplete_reason`, `yield_basis` (also per material row,
  with `priced`), `value_basis`; shuffle rows `value_basis`, `cut`, `disenchant_basis`, `unpriced_materials`,
  `profit_is_lower_bound`. Materials were already valued after the AH cut (confirmed by test).
- **Net worth** (`worth.py`): `gold_unknown`, `net_worth_complete`, `net_worth_basis`.

## 3. Tests

- `core/tests/test_no_silent_zero.py`: source guard with an allow-list (28 legitimate zeros, 9 labelled
  defaults, each with its reason) plus behaviour cases for every fixed site.
- `core/tests/test_undercut_model.py`: liquid market with heavy undercutting, thin market, no sale, stale flow,
  no flow data (numbers unchanged), bounds, a flip's own purchase.
- `core/tests/test_economic_scenarios.py`: liquid, thin, no sale, stale prices, a 1c and a 999g listing,
  deposit losses, negative profit, low and large capital, a craft with a missing input, the neutral 15% cut,
  per-unit commodity pricing, cost of capital, theoretical gold per hour, shuffle and disenchant after the cut.

# 0.22.0

## Wiring follow-ups (agent W, 2026-12-09)

The fixes the economic audit (`docs/audits/ECONOMIC_CALCULATION_AUDIT.md` section 4) and the demand audit
(`docs/DEMAND_MODEL.md` section 9) left for files they did not own. Real-data numbers: a copy of the throwaway
database built from the public data repo (`forever.us.house-113` and `-116`, 14 days, no addon data).

| # | Where | Before | After | Example |
|---|---|---|---|---|
| 1 | Item page "Best price to post" (`services/items._post_price`) | never passed your cost: the card showed revenue only (EC-02) | passes your unit cost: the open lots you hold (Flip / Crafting tracker, `posting.cost_basis`), else the cost you entered (`user_costs`), else none; rounded up to whole copper; `cost_source` says which. `undercut=None` explicitly (the model is opt-in, unvalidated) | listings 420x2, 500x30, 900x5, rate 6.3/day, 5% cut, cost 300c: before `profit None`, `revenue 398`; after `profit 98` per unit at the same price 419c (419 x 0.95 - 300) |
| 2 | Trust model (`market/quote.TrustModel._score`) | the thin factor (x0.5) only from the snapshot's `thin_market` flag (under 3 listings or 5 units) | also when the order-book proxy says `few_price_points` (under 3 distinct prices) and the flag did not; never twice; `parts.thin_by` says which. `thin_vs_sales` does NOT trigger it (see below). Churn: no change, the lowered label already flows in | house-113, 600 busiest items: 20 changed, all down, 0 up. Light Shot (2 prices, 159,487 units) sell confidence 0.948 -> 0.474; Silken Thread (2 prices) 0.929 -> 0.465; Rough Dynamite (1 price) 0.569 -> 0.284 |
| 3 | Flips (`flipping/engine.evaluate_flip`) | resale capped at today's value only on a -15% 14/30-day trend | also when a `slow_decline` verdict (market/watch, passed by the caller) says declining; `needs_slow_decline(a)` says which rows need one | synthetic: median 1000c, live 700c, trends -8%/-11%, slow decline -1%/day: resale 1000c -> 700c. Real data (verdict computed for every row that needs one): house-113 1,072 reads, 5 declining, rows per strategy unchanged (1/18/106/16/37/0); house-116 592 reads, 2 declining, unchanged (1/1/30/1/17/0). Not yet wired in `services/flips.py` (another owner) |
| 4 | Budget plan (`crafting/budget._impact_line`) | unknown impact: `cost 0` | `cost None`, `taken_off 0`, `label "impact not estimated"`; lines carry `impact_known`; plan carries `impact_unknown_lines`, `impact_complete`. Profit numbers unchanged (nothing was ever subtracted) | Widget with no sales rate: before `impact.cost 0`; after `impact.cost None`, `impact_complete False` |
| 5 | Shuffles (`crafting/shuffle.demand_summary`) | own `DEMAND_SHARE = 0.25`; the summary's `share` always 0.25 | per product: its own `share` (demand.share: measured / competing listings / default), `demand.DEFAULT_SHARE` only when none was passed; the summary's `share`/`share_basis` are the bottleneck's; `None` when demand is unknown or vendor-only | product A 100/day at 5% (19 listings), 2 per input; B 100/day, no share: inputs/day 2.5 (unchanged), `share` 0.25 -> 0.05 with its basis |
| 6 | Vendor buy prices (`crafting/valuation.VendorProvider`, shopping list in `services/crafting`) | confidence 0.95, no age, label "vendor price" | client (addon) <= 30 days: 0.95 with its age; older: 0.85 + flag `vendor_price_old`; catalogue (Everloot, data repo, game-data fallback): 0.75, label "catalogue vendor price (may be outdated after hotfixes)", flag `vendor_catalog`. ASSUMED weights | real data, Tailoring 1-150 plan (house-113): Fine Thread, Coarse Thread, Blue Dye lines 0.95 -> 0.75 with the catalogue label; costs unchanged (127,388c). A craft whose weakest leg was a catalogue vendor reagent: recipe confidence 0.95 -> 0.75 (ranking score x0.79); profit unchanged |
| 7a | Posting preview (`posting.price`) | floor `ceil(cost/(1-cut) + (deposit or 0))`, unknown deposit unsaid | same floor; result carries `deposit_known False` and `floor_basis` when the cost floor applied without a known deposit | cost 900c, 5% cut, cheapest 950c: unknown deposit -> post 950c + `deposit_known False`; known 50c -> hold (floor 998c) |
| 7b | Overview "Total gold" (`services/overview.overview`) | `sum(copper or 0)`; no reading at all = 0; `gold_observed_at` 0 | known balances only; `None` when none read; `total_gold_complete`, `gold_unknown`, `total_gold_basis` ("at least: gold not yet read on N character(s)") | two characters, one read 12,345c: before 12,345 (unlabelled); after 12,345 + "at least ... 1 character(s)"; none read: 0 -> `None` |
| 8 | Farming (`services/farming`) | sessions had `gph_label`/`value_complete`/`unvalued_items` but no `unpriced_count`; zones had no `value_complete`/`unvalued_items`; a route's `your_sessions_here` had neither | sessions: `unpriced_count` (items with no AH AND no vendor price); zones and `your_sessions_here`: `gph_label`, `gph_basis`, `value_complete`, `unvalued_items`, `unpriced_count`; session `gph.theoretical_value_complete`. No number changed | additive |
| 9 | Crafting page budget lines | the recipe's `sell_probability`, `caveats` were not on plan lines | plan lines carry `sell_probability`, `sell_probability_known`, `caveats` and `recipe_profit_basis` unchanged; `profit_basis` is the recipe's while the line's sell-through is not estimated, else `after_expected_sell_through`. Ranking rows already carried them (no change) | additive |

Why `thin_vs_sales` does not lower confidence: on house-113 it fires on the deepest commodities (Runecloth 0.15,
Linen Cloth 0.23, Dreamfoil 0.22 days of sales listed) because the sales estimate includes cancellations; it
would have halved them (Runecloth 0.933 -> 0.466) below thin, churn-suspect gear (Persuader 0.414).

Tests: `core/tests/test_wiring_followups.py`.

# 0.24.0

## Item order ticket: default buy limit (review fix M4)

The item page's ticket used to pre-fill the buy limit with `market_value || hist_median_30d`, which can sit
above both the cheapest listing and break-even, so the default could be a guaranteed loss. The default is now
`buyLimitDefault`: the lower of the cheapest ask and break-even, `ceil(sell_quote x (1 - AH cut)) - 1`, the
same rule as the ledger's "+ Cart". With only one of the two known it uses that one and says so; with neither
the field stays empty with a reason (no number is invented). Add to cart is the primary button only when the
scan is live and the expected profit is above 0; otherwise it is a plain button with the reason beside it.
Example (test item: ask 6s 35c, sell quote 10s, 5% cut): before 8s 55c (median), after 6s 35c (ask, under
break-even 9s 49c). No ranking or stored figure changed.

## Missing confidence in the addon data file (review fix L1)

A board row without a confidence was exported as `cf = 0` and shown in game as "Low 0%". It is now left out,
and the addon shows "Unrated". A real 0.0 is still exported as 0.

## One confidence per opportunity row (Trading Desk overhaul, slice 1)

### What was wrong

The Opportunities board is stored (`opportunity_snapshot`) and served again while the data is unchanged
(`data_key`). A row's `conf` is the strategy page's confidence at the moment the board was built, and that
confidence falls as the data ages (`market/quote.age_factor`). With no new scan the stored board kept its
build-time figure for days, while Best actions (built at request time) gated on the confidence now. On the
sample database 67.9 h after its last scan, the same row read:

| surface | before | after |
|---|---|---|
| board "Conf." column (GET /api/opportunities, stored build) | Sample Healing Potion conf **0.733, "High"**, profit 24s 16c | conf 0.025, `conf_effective` **0.025**, badge "Low · 3 days old · stale", profit 2s 69c (the build of now) |
| Best actions "Not recommended" (GET /api/opportunities/best) | confidence 0.03 (minimum 0.40), prices 67.9 h old | unchanged: confidence 0.03, prices 67.9 h old |
| in-game Home list (`markets.<kind>.opp[].cf`) | 73% | 3%, plus `st = 1` and `ag` (minutes): the game shows "stale" |
| advisor `get_opportunities` | conf 0.733 | conf 0.025 (the same figure), `stale: true` |

### What it is now

1. **The stored board is served only while it is under an hour old** (`services/opportunities.stored_current`,
   `STORE_MAX_AGE_MS`) and no price-window limit was crossed since the build (the source's live window from
   `market/history.STALE_AFTER_MS`, and the 12 h `NEWEST_SCAN_MAX_MS`); otherwise it is built again (and stored).
   The board, the in-game file and the advisor all read it through `opportunities.board_for`.
2. **Every served row carries `conf_effective`, `conf_basis` and `stale`** (`opportunities.freshen`, added when
   the board is served, never stored): `conf_effective` = `conf` x the age decay from the build to now
   (`age_factor(age now) / age_factor(age at build)`, capped at 1, so it never rises above `conf`);
   `conf_basis` = {built, decay, age_s, age_at_build_s, observed_at, observed_from (row | house), source,
   stale, note}; `stale` = the data is older than 12 h (the eligibility gate `fresh`). The data time is the
   row's own (`opp.observed_at`) where the layer ran, else the newest scan of the house(s) it buys and sells at.
   On a board built now the decay is 1 and `conf_effective == conf`: Best actions' rows are unchanged.
3. Every surface displays and filters on `conf_effective`: the board's Trust column and confidence filter, Best
   actions, the in-game file (`cf`), the advisor (`conf` / `confidence`). The trust badge never reads "High"
   for stale data: the word is "Stale", the figure stays in the tooltip.

Within the hour the aging matches the live figure: sample data, board built 5 min after the scan and served
50 min later: built 0.731, `conf_effective` 0.654, live build 0.654.

### What did not change

- `build()` is byte-identical: `core/tests/fixtures/opportunity_board_golden.json` is not regenerated (the new
  fields are added at serve time, never stored), so `conf` keeps its meaning (the page's figure at the build).
- The ranking: Best actions still gates and scores on the confidence of a build at request time; the board's
  order is unchanged (gold per day of the build).
- No price, profit or fee changes. A board served after more than an hour with unchanged data is rebuilt, so
  its profits are the pages' figures now (for stale data usually lower: last-seen and median prices), not the
  figures of the earlier build.

Tests: `core/tests/test_one_confidence.py` (no surface shows a confidence above the live, stale-adjusted one:
board rows within the hour and after 68 h, Best actions, the in-game file, the advisor; window crossing forces a
rebuild), `core/tests/test_opportunities.py` (the stored body never holds the served fields),
`tools/addon_test/test_opportunities.lua` (a stale row says "stale" with its age in game).

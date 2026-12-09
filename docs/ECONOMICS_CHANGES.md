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

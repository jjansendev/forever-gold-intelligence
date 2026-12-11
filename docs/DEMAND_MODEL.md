# Demand model: audit and changes (2026-12)

How Gold Intel estimates "units sold a day", what each step assumes, what real data shows, and what changed in
this round. Everything here is an ESTIMATE: Blizzard's auction data has no sales and no sellers.

Real-data checks used a throwaway copy of the public shared data, house `forever.us.house-113`: daily demand rows
for days 20784-20795 and 12 hourly raw snapshots per scope (11 pairs: ten 1 h apart, one 6 h apart). It has no
addon data, so everything about your own auctions (calibration) is tested on synthetic fixtures only.

## 1. Current method

| Step | Where | What it does |
|---|---|---|
| Pairing | `market/demand.py record_pair`, `market/lifecycle.py classify_pair` | Each complete Blizzard snapshot is compared once with the previous one of the same house and scope (at most 12 h apart; over 2 h = "rough"). |
| Classes | `lifecycle.py` | Per item: `partial` (units bought out of a stack still listed: certain), `early` (auction gone before its time-left bucket could run out: bought or cancelled), `cancels` (commodity gone while a cheaper unit stayed: certain cancel), `ambiguous` (gone, could have expired). |
| Weights | `lifecycle.py` | `sales_est` = partial + early x 0.8 (near the floor) or 0.3 (20%+ above it) + ambiguous x the same weight x the chance it was removed rather than expired + an estimate of listings posted and bought between snapshots. Commodities: removals below a partly bought stack count fully ("buy frontier"). |
| Storage | `demand2_daily` | Per item, day and source: `own` (this computer's pairs, with your measured weights once there are enough) or `repo` (the shared data's pairs, default weights). The source covering more of the day is used. |
| Rate | `demand.py from_rows` | Gamma-Poisson filter over up to 14 days (half-life about 4 days, rough days count half, weak prior), 80% range, label good / rough / poor from hours covered, snapshot spacing and range width. |
| Read-time layers | `demand.py _finish` | Third-party sales (0.26.0, opt-in, off by default; docs/EXTERNAL_SALES.md: a per-house TSM figure under 0.05/day is evidence only (`external_none_recorded`); 5x+ from the own range is flagged, never used; it is the rate only for a missing, prior-only or wide (range ratio > 3) own estimate, else a 6 h prior that keeps the own range ratio; floored at your own sale mails (`own_floor`); region figures only flag own estimates; never in the in-game file), shared-sales floor (raises to what sharing players certainly sold), **churn check (new, lowers)**, share of sales (measured, else assumed), **calibration report (new)**, **confidence report (new)**. |
| Supply flow | `market/flow.py` | New postings vs removals per item and day (`supply_flow_daily`), from the same pairs. |
| Your outcomes | `market/calibration.py` | Your auctions linked to snapshot classes and to sale / expiry / cancel mail: fitted weights (20+ labelled auctions per band) and your share (10+ auctions, 24+ h listed). |
| Sell-through | `market/expiry.py` (not changed) | Uses your measured sold / (sold + expired) for an item once 10 auctions are behind it, else a queue formula on the estimate's low end. |

## 2. Assumptions, the evidence in code, and what real data shows

| # | Assumption | In code | Real data (house-113) |
|---|---|---|---|
| A1 | An auction gone early was sold with chance 0.8 near the floor, 0.3 above it | `lifecycle.W_NEAR / W_HIGH`; replaced by fitted weights for `own` pairs | Not checkable without sale mail. The copy has none. |
| A2 | Commodity buyers take the cheapest unit (proven cancel, buy frontier) | `lifecycle.classify_pair` | Unverified on Forever (RISKS M11). 14,576 commodity auctions (614,961 units) were classed as proven cancels in the 11 pairs. |
| A3 | Durations are 2 / 8 / 24 h, so "under 2 h left" may have expired | `lifecycle.BUCKET_H`, `durations.py` | 69% of the single-unit auctions that left were `ambiguous` (136,719 of 197,293 over nine 1 h pairs); 49% of commodity auctions that left. The gear estimate rests mostly on the weighted guess for this class. |
| A4 | A removal is a sale or a cancel; a cancel followed by a relist is not separated | none before this round | See section 3: not separable by matching. |
| A5 | Listings stand in for sellers | `demand.assumed_share`, `analysis.book_proxies` | Not checkable: no seller in the data. |
| A6 | A price below its 14-day average returns to it unless the 30-day trend is -15% or worse | `watch.dips` | See section 5. |

## 3. Cancels versus sales: what was tried, what the data supports

**Hypothesis:** a listing that disappears while a new listing of the same item and quantity appears at a slightly
lower price in the same or the next snapshot is a cancel-and-relist.

**Test:** for every auction that left in a 1 h pair, look for a new auction (id above the earlier snapshot's
highest) of the same item and quantity (commodities: within 10%) priced at 90-100% of the old price, matched one
to one. Placebo: the same match against the new postings of the pairs 3 and 4 hours earlier and later, which
cannot be relists of that auction.

| Class (auctions listed of the item) | Events | Matched, same snapshot | Placebo | Excess |
|---|---|---|---|---|
| Gear, left early, near floor, 1-3 listed | 18,710 | 4.8% | 7.6% | -2.8 pts |
| Gear, left early, near floor, 4-10 | 11,317 | 14.1% | 13.1% | +1.1 |
| Gear, left early, near floor, 11-50 | 16,805 | 24.2% | 18.5% | +5.7 |
| Gear, left early, near floor, 50+ | 26,493 | 30.1% | 19.5% | +10.6 |
| Gear, ambiguous, near floor, 1-3 | 28,929 | 13.1% | 12.0% | +1.2 |
| Gear, ambiguous, near floor, 4-10 | 18,729 | 28.7% | 23.7% | +5.1 |
| Gear, ambiguous, near floor, 50+ | 41,410 | 52.1% | 32.8% | +19.3 |
| Commodity, left early, near floor, 50+ | 88,620 | 21.3% | 18.0% | +3.4 |
| Commodity, ambiguous, near floor, 50+ | 60,240 | 40.8% | 27.6% | +13.1 |

**Reading:** a matching new listing exists almost as often by coincidence as at the time of the removal. For thin
items (the gear the question was about) the excess is within about 5 points of zero. Two reasons the placebo is
itself not trustworthy: prices drift over 3 hours (the placebo matches less, overstating the excess), and a seller
who relists every hour makes the placebo match too (understating it). So the match rate is **not a reliable
measure of the relist share in either direction**, per item or per class. No estimate is lowered on this basis.

What the raw timelines do show (Lionheart Helm, item 12640): 3-4 listings with under 2 h left vanish every hour
and 3-4 new ones appear within a few gold of the old price, hour after hour, while the listed count stays between 8 and 12.
The estimate reads that as 22.6 sales a day of a 550 g epic. It cannot be proven either way from the feed.

**What was implemented instead (the task's fallback):**

- `demand.churn_check` / `apply_churn`: a stated plausibility rule. Single-unit auctions only (units per buy = 1,
  nothing ever bought out of a stack: the proxy for non-commodity items), estimated sales of 2+ a day
  (`CHURN_MIN_RATE`) that are at least 2x the units usually listed (`CHURN_TURNOVER`; the listed units are the
  mean of `price_daily.units_listed` over the window), and, where supply flow is recorded, at least 50% of the
  removed auctions replaced by new postings (`CHURN_MIN_REPLACED`; a book that drained cannot be relists). Unknown
  listed units = not judged (never read as zero).
- A suspect estimate keeps `units_per_day`, `lo80`, `hi80`. Its `label` drops one step (good -> rough -> poor,
  the old one in `label_before_caveats`), `sales_adj` = min(units_per_day, 2 x listed units), `sales_adj_lo` =
  the low end scaled by the same factor, never below the shared-sales floor, and `sizing_per_day` is lowered to
  `sales_adj_lo`. The cap is an **assumed ceiling**, not a measurement, and the text says so.
- `relist_share` is always `None`: it cannot be measured. `relist_share_max` (where supply flow exists) is the
  upper bound replaced removals / removals (`flow.replaced_share`). On the real data its median is 1.0 for every
  turnover band, so it only ever exonerates (a draining book), it does not convict.
- `demand.relist_evidence(snapshots)`: the matching above as a pure function for diagnostics. It returns an upper
  bound and is not used to change any estimate.

**What cannot be derived from stored data:** the per-pair (same-hour) replacement of a removed listing (only daily
sums are kept in `supply_flow_daily`), the price and time-left of the replacing listing, and whether a listing was
seen in only one snapshot. Raw snapshots are kept for hours to days only; nothing new is stored.

**Proposed `lifecycle.py` changes (not made: the file is shared byte for byte with the data repo):**

1. Use a listing's first-seen snapshot: an auction first seen at snapshot i (posted after snapshot i-1) and gone
   at i+1 cannot have expired if the shortest duration is at least the two gaps together. 8% of the ambiguous gear
   removals and 48% of the early ones were seen in a single snapshot. That needs the pair before, so three
   snapshots per classification.
2. Gear: an auction that left while a strictly cheaper auction of the identical item key stayed is probably a
   cancel (8% of early gear removals: 5,070 of 60,574). Weight it like `W_HIGH`, or count it in `cancels`.
3. Store per-pair `replaced` units (removed auctions matched by a new one of the same quantity) in the daily row,
   so the upper bound above is per hour, not per day.

## 4. Thin markets and single-price books

`analysis.book_proxies(listings, sales_per_day)` reads the newest snapshot's prices and units and returns
`price_points`, `price_point_concentration` (share of units at the most-stocked price), `single_price_wall` (that
price holds 50%+ of the units, 5+ units, and a day or more of estimated sales when the rate is known),
`cover_days`, `thin_vs_sales` (under half a day of estimated sales listed), `few_price_points` (under 3 prices)
and `thin_market` (either of the last two). `book_flags` turns them into item flags with those codes. The
existing `thin_market` flag (fewer than 3 listings or 5 units) is unchanged, so no confidence score changes.
The sales rate used is the cautious one (`sizing_per_day`).

Sellers are not in the data. One seller posting 30 auctions at one price and 30 sellers matching each other look
identical; the flag text says "proxy".

## 5. Slow declines

`watch.slow_decline(points)`: over the last 8-14 daily values before the newest day, declining when the Theil-Sen
slope (median of all pairwise slopes of the log value) is -0.4% a day or worse, 60%+ of day-to-day moves are down,
and the later day is the lower one in 70%+ of day pairs. Under 8 days: no verdict. The -15%/30-day rule is kept
and named first when both hold. A V-shaped dip, a one-day step and flat noise fail one of the three tests
(`core/tests/test_slow_decline.py`).

Real data: the Dips list is unchanged (17 dips, 94 declining, 126 structural breaks before and after). With 13
days of history, every item the new rule catches was already caught by the -15% rule. The synthetic case it adds:
two flat weeks then -1% a day for 10 days fits a 30-day line of about -11%, which passed as a dip before.

## 6. Calibration on your own outcomes

Before: fitted weights were used only when this computer paired the snapshots (`own` rows). Days taken from the
shared data (`repo` rows) kept the default weights even after yours were measured. The measured share and the
measured sell-through (`expiry.py`) were already preferred wherever they existed.

Now: `calibration.factors` gives, per band, the weight in use, the default and the labelled auctions behind it.
Once the near-floor weight is measured (20+ labelled auctions) **and is lower than the default**, shared-data days
of a single-unit item are scaled by measured / default at read time (`demand._calibrate_rows`). Never upward, and
never for stackables (their bought-out and frontier units do not carry the weight). Every estimate carries
`calibrated` (true only when a measured weight or your measured share is in the number) and `calibration` with the
sample counts and minimums. With no outcomes the factor is exactly 1.0 and nothing changes
(`test_no_outcomes_means_no_change_at_all`; on the real copy all 107,672 estimates of the house have the same
`units_per_day`, `lo80`, `hi80` and `share` as before).

## 7. Confidence report

Every estimate (also the scan-churn upper bound and "unavailable") now carries, besides the existing keys:
`trust` (the label), `range80`, `basis`, `coverage_hours`, `trust_why`, `caveats` ([{code, text}]) and
`calibrated`. Caveat codes: `includes_cancels`, `prior_only`, `coverage`, `mostly_ambiguous`, `wide_range`,
`churn_suspect`, `shared_floor`, `calibration`, `share_assumed`, `upper_bound`, `unknown`.
`demand.explain(estimate)` returns one sentence for the UI and the advisor.

## 8. Before and after on real data (house-113)

Only churn-suspect estimates changed: of 107,672 estimates, 12,705 could be judged, 2,291 are suspect; 1,677
labels dropped a step (614 were already poor) and 1,790 sizing rates were lowered (median to 0.8x).
`units_per_day`, `lo80`, `hi80` and `share` are identical for every item.

| Item | Sales/day (80% range) | Label before -> after | Sizing/day before -> after | `sales_adj` | Listed | New caveats |
|---|---|---|---|---|---|---|
| Dreamfoil (13463) | 20,852 (20,494-22,968) | good -> good | 20,493.6 -> 20,493.6 | 20,852.4 | not judged (stackable) | includes_cancels |
| Greater Eternal Essence (16203) | 3,397 (3,281-4,044) | good -> good | 3,280.7 -> 3,280.7 | 3,396.8 | not judged | includes_cancels, mostly_ambiguous |
| Black Lotus (13468) | 828 (800-1,340) | good -> good | 799.6 -> 799.6 | 828.2 | not judged | includes_cancels, mostly_ambiguous |
| Lionheart Helm (12640), churn | 22.6 (19.7-41.8) | good -> rough | 19.7 -> 9.9 | 11.4 | 5.7 (turnover 3.96x/day, 100% replaced) | churn_suspect, mostly_ambiguous |
| Persuader (22384), churn | 10.5 (8.5-21.2) | good -> rough | 8.5 -> 4.2 | 5.2 | 2.6 (3.97x, 93% replaced) | churn_suspect, mostly_ambiguous |
| Gloves of Spell Mastery (14146), thin: 1.5 listed | 6.5 (4.9-8.6) | good -> rough | 4.9 -> 2.3 | 3.0 | 1.5 (4.21x, 100% replaced) | churn_suspect |

`explain` for Lionheart Helm: "about 23 a day (80% range 20-42), rough: relisting suspected, more likely 11 a day
or fewer; includes cancellations".

Book proxies on the newest snapshot: Dreamfoil 27 price points, 15% at the top price, 0.22 days of sales listed
(`thin_vs_sales`); Black Lotus 60 price points, 11%, 1.1 days (no flag); Gloves of Spell Mastery 3 price points,
4 units (existing `thin_market` only). No single-price wall among the six.

## 9. What remains

- The middle estimate for gear is unchanged and still leans high wherever sellers relist; the churn cap is an
  assumption.
- Commodity estimates are untouched: a commodity relisted below the floor still counts as bought.
- 69% of gear removals are in the ambiguous class; the fix belongs in `lifecycle.py` (section 3).
- The flipping engine's resale price does not read `slow_decline`; `market/quote.py` does not read the new book
  flags or `churn_suspect` directly (it sees the lowered demand label).
- Calibration was not validated on real outcomes (none in the copy).

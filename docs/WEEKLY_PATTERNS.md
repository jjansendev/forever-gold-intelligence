# Weekly price patterns

Does an item recur cheaper on some days or hours of the week and dearer on others? Examples: prices rise
before raid nights or the weekend, or there is a weekday dip worth buying into. This feature looks for
such rhythms per item and house. It reports one only when the rhythm beats noise, and it states the
spread after the AH cut.

Code: `core/goldintel/market/patterns.py` (method) and `core/goldintel/services/patterns.py` (payloads).
Tests: `core/tests/test_weekly_patterns.py`.

## Data

| View | Source | How much is kept |
|---|---|---|
| Day of week | `price_daily.market_value` (one value per UTC day) | months, on the houses you trade on |
| Hour of week | `price_hourly` (one value per UTC hour from complete Blizzard snapshots; market/hours.py) | the last 31 days, so at most 4 whole weeks |

Hours of the week are grouped into blocks of `block_hours` hours (6 by default, giving 28 buckets) in
the time zone you choose. Days of the week are UTC days, because `price_daily` is per UTC day.
Third-party daily history (`external_daily`) is not used.

## Method

1. **Baseline.** Each value is compared with the median of the item's values in the 7 days centred on
   it: 3 days either side for daily data, 84 hours either side for hourly data. A centred 7-day window
   holds every weekday once, so a trend over the month or a one-off crash does not show up as a weekday
   effect. The deviation is `value / baseline - 1`.
   - A daily value needs 5 or more days in its window, with at least 1 on each side.
   - An hourly value needs 24 or more hours in its window, with at least 8 on each side.
2. **Week as the unit of evidence.** For each bucket and calendar week, the median deviation that week
   is taken. Forty hours of one Tuesday count as one observation, not forty.
3. **Bucket level.** A bucket's level is the median over weeks. A bucket counts only when **3 or more
   weeks** (`MIN_WEEKS`) stand behind it.
4. **Candidate.** The candidate pattern is to buy in the lowest eligible bucket and sell in the highest.
   - `spread = (1 + high) / (1 + low) - 1`
   - `net after cut = (1 + high) x (1 - cut) / (1 + low) - 1`
5. **Noise test (permutation).** The bucket labels are shuffled within each week, 199 times. The
   observed best-to-worst range must beat the shuffled ranges with p <= 0.01. The shuffles repeat the
   "pick the extremes" step, so the test accounts for choosing the best and worst bucket after looking.
6. **Interval (by-week bootstrap).** Whole weeks are resampled with replacement, 400 times. The spread
   and the net after cut of the two chosen buckets are recomputed each time, which gives a 90% interval.
   This interval is conditional on the chosen pair: it measures the size of the effect, while the
   permutation test decides whether there is one.
7. **When a pattern is reported.** A pattern is reported when p <= 0.01, the spread is at least 2%, and
   the 90% interval of the spread is above 0.
8. **Evidence class.**
   - `observed pattern`: both buckets rest on 4 or more weeks.
   - `estimate`: one of the buckets rests on exactly 3 weeks.
   - Confidence is `min(0.85, w / (w + 3))`, where w is the weeks behind the pair.

## Fees

A buy-low / sell-high trade within the week pays the AH cut on the sale. That is 5% on faction houses
and 15% on neutral houses, read from `fees.cut_rate`, the single source for cut rates. So every pattern
states both the gross spread and the **net after cut**, with its own interval.

- The house list shows only patterns whose 90% interval of the net is above 0. Patterns that do not
  survive the cut are counted in `unprofitable_after_cut`.
- The **deposit is not included**. It depends on the item's vendor price and the listing duration, and
  Forever's deposit formula is not confirmed. The payload carries `deposit: null` with that reason.
- Copper estimates (`typical`) are the median of the last 7 daily values times each bucket's level. They
  are estimates, not quotes.

## Limits

- **History is the main limit.** With fewer than 3 weeks per bucket, the result is
  `status: "not_enough_weeks"` and nothing is invented. The house list then returns at once without
  per-item work.
- **The hourly view can never reach many weeks.** `price_hourly` keeps 31 days, and the edges lose 3.5
  days to the centred baseline. Hour-of-week patterns can therefore be at most an estimate, or an
  observed pattern on 4 weeks.
- **Multiple testing.** A house list tests up to 300 items, each in two views. At p <= 0.01, about 1 in
  100 tests passes by chance. The payload reports `permutation_tested` and `expected_false_positives`
  so the page can say so. The bootstrap interval and the 2% minimum cut such false hits further, but do
  not remove them.
- **Day of week uses UTC days.** A raid-night effect that straddles UTC midnight is split across two
  days. The hour-of-week view, in your own zone, is the one to read for evening effects.
- **Past rhythms can stop.** A patch, a new farm or a change to raid resets can end a pattern. Nothing
  here guarantees a profit.

## Real-data check (December 2026 sample database, two US houses)

| | House A (faction, 5% cut) | House B (neutral, 15% cut) |
|---|---|---|
| Daily history | 14 days (2.0 weeks) | 14 days |
| Hourly history | 2 UTC days | 2 UTC days |
| House list | `not_enough_weeks`, 0 items tested, no patterns | the same |
| Busiest items' weekday buckets | 1-2 weeks each | the same |

The house list took under 0.6 s per house to say so. For the three most-listed items of each house:

- Weekday buckets had 1-2 weeks each (`[2, 1, 1, 2, 2, 2, 2]`), which is "not enough weeks".
- Hour-of-week buckets had 0 weeks, because there is not yet a full centred 7-day window of hourly data.

This is the correct answer on this data. The feature starts reporting day-of-week patterns once a house
has about 4 weeks of daily history (3 or more weeks behind every weekday after the edge days), and
hour-of-week patterns after about 4 to 5 weeks of hourly snapshots.

## Payloads

- `item_weekly_profile(svc, market_id, item_key, weeks=12, block_hours=6, tz_name=None, tz_offset=None)`.
  Returns these fields:
  - `status`: `ok`, `no_pattern`, `not_enough_weeks` or `no_data`.
  - `history`, `day_of_week` and `hour_of_week`: per-bucket `rel`/`weeks`, the verdict, `p` and the
    pattern.
  - `patterns`, `best`, `cut`, `data_as_of`, `age`, `note` and `caveat`.
- `house_weekly_patterns(svc, market_id, weeks=12, top=20, candidates=300, ...)`. Returns these fields:
  - `status`, `history` and `patterns`.
  - Each pattern row has: `item_key`, `name`, `view`, `buy_window`, `sell_window`, `spread`,
    `spread_ci90`, `net_after_cut`, `net_ci90`, `weeks`, `hold_days`, `evidence`, `conf`, `age`,
    `flags` and `typical`.
  - The counts `tested`, `permutation_tested`, `significant`, `unprofitable_after_cut` and
    `expected_false_positives`.

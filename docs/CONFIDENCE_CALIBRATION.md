# Confidence calibration: does confidence predict results?

Every recommendation carries a confidence (`conf`, and `conf_effective` once aged to now). It comes from the trust
model in `market/quote.py`: source reliability × snapshot sample × listing depth × age × history depth × demand trust ×
spread. The dashboard turns it into a word: **High** is 0.70 or more, **Medium** is 0.40 or more, and **Low** is
anything below that. Stale rows keep their word, but their colour is capped at amber. Until now nothing checked
whether High rows actually do better than Low ones. This page explains how that check works, gives its first results
on real data, and lists its limits.

Code: `core/goldintel/services/calibration.py`. API: `GET /api/confidence-calibration?market=&days=` (horizon
1–30, default 7). UI: Scorecard page, panel **Does confidence predict results?**. Tests: `core/tests/test_confidence_calibration.py`,
`tools/web_test/test_confidence_calibration.js`.

> The route is `/api/confidence-calibration`, not `/api/calibration`. `GET /api/calibration` already exists: it serves
> the sale-weight calibration in `market/calibration.py`, shown under Settings → Costs.

## Two kinds of evidence, never mixed

| | Replay | Realised |
|---|---|---|
| Label | "replay: rough check at daily market value" | "your realised trades (cart predictions matched to sale mail)" |
| Signals | Each signal a rule would have raised on a past day, from the Scorecard's walk-forward replay (`flipping/scorecard.replay`). Several rules firing on the same item and day count as **one** signal. | Each cart prediction (`trade_prediction`) that has an outcome. The outcome comes from purchase and sale mail matched first in, first out, as in `services/track_record.outcomes`. |
| Confidence | `replay_confidence`: the trust-model score the live engine would have given that day's price, from that day's snapshots, depth, history, volatility and demand trust. | The confidence the cart line carried when it was added, stored since migration 21 (see below). |
| Outcome | Net return = market value `horizon` days later × (1 − AH cut) ÷ the price on the signal day − 1. No deposit is included, because the replay cannot know it. Values are clipped to [−95%, +300%]. | Hit = realised profit > 0. Net return = realised profit ÷ (buy price × units sold). Delivered = realised ÷ predicted profit. |
| Minimum for a verdict | 20 signals per bucket (`scorecard.MIN_SIGNALS`) | 20 outcomes per bucket (`calibration.MIN_REALISED`) |

The **predicted chance of profit** stays null in both columns, and the response says why. Neither source records a
probability: the replayed rules give only a confidence, and a cart prediction records an expected profit. For realised
trades, the closest available measure is *delivered* (realised ÷ predicted).

## Method

1. **Buckets.** Signals go into High, Medium and Low. They also go into 0.1-wide bins, which are shown only when at
   least 3 bins have the minimum count. Each bucket reports n, wins, hit rate, mean net return with a 90% interval, the
   mean excess over a random pick (replay only), the mean confidence and the number of distinct days.
2. **Intervals.** A by-day block bootstrap: 400 resamples of whole days with a fixed seed, so the result is
   deterministic. It uses the same method as the Scorecard (`scorecard.block_bootstrap_ci`). Signals on the same day
   share one market, so an interval per signal would be too narrow. An interval needs at least 5 values and 2 distinct
   days. Below that it is `null`, never 0.
3. **Ordering test.** Pairwise differences (High − Medium, Medium − Low, High − Low) on hit rate and on mean net return,
   each with its own by-day block-bootstrap 90% interval (`_diff_ci`). The summary per metric is one of:
   - `yes`: every adjacent step is clearly up.
   - `in_order`: the steps are up by point estimate, but the intervals overlap.
   - `no`: an adjacent step is clearly down.
   - `unclear`
   - `not_enough`
4. **Verdict per bucket.** `verdicts()` is a pure function:
   - **not enough data**: the bucket has fewer than the minimum signals, no other bucket has the minimum to compare
     with, or it is out of order by point estimate but every interval includes zero. The reason says which.
   - **overconfident**: the bucket did *clearly* worse than a *less* confident bucket on hit rate or mean net return,
     meaning the whole 90% interval of the difference is below zero.
   - **underconfident**: the bucket did clearly better than a *more* confident bucket.
   - **well ordered**: otherwise. Every comparison is in the expected direction on both metrics. The reason says
     whether the separation is clear or the intervals overlap.

## Opt-in adjustment (off by default)

Nothing here changes a live ranking. `mapping()` and `apply_board()` provide an adjustment behind the setting
`opp.calibrate`, which defaults to off. It works like this:

- It uses **realised** outcomes only, never the replay.
- A bucket gets a factor only when it has at least 20 outcomes.
- An isotonic fit (pool-adjacent-violators, weighted by n) makes realised hit rates non-increasing from High to Low.
- factor = min(1, fitted hit rate ÷ the bucket's mean confidence). A bucket is scaled **down** to what it delivered and
  is **never scaled up**. This treats a bucket's mean confidence as the chance of profit it claims. That is an
  assumption, and it is stated here.
- Every adjusted row keeps `conf_uncalibrated` and gets
  `calibration: {applied, bucket, factor, n, hit_rate, basis: "realised trades", note}`. The board gets `calibration`
  with the number of rows adjusted. Applying it twice is safe: it does not scale a row a second time.

`apply_board()` is not wired into the board yet. The call site belongs to `services/opportunities.py`, which is outside
this change: see "Wiring".

## Recording the confidence of cart lines (migration 21)

Migration 21 is additive: it adds `trade_prediction.conf REAL` and `trade_prediction.conf_basis TEXT`, both nullable.
`track_record.record` → `conf_of(line)` stores, in order of preference:

1. `rconf`: the recommendation's own `conf_effective` as the page showed it, when the page sends it. `cartcheck.clean_extra`
   accepts it if it is between 0 and 1. The dashboard's `Cart.put` does not send it yet: see "Wiring".
2. `conf`: the buy-price quote confidence the cart priced the line with (`cartcheck.fill_prices`). This applies only to
   AH lines the server priced, meaning lines where the page sent no price.
3. Otherwise **NULL**, never 0. These lines are counted as `without_conf` and left out of every bucket.

## Results on real data (econ.db, 2026-12-11)

These are results on a throwaway copy of the public data repository's import: two US houses (house-113 Horde with a 5%
cut, house-116 neutral with a 15% cut), daily prices for days 20782–20795 (14 days), and no addon data. The copy had
`market.provisional` set to 0. The clock was day 20795, 23:00.

**Realised:** no cart predictions and no mail exist in this database, so there are 0 outcomes. Verdict: *not enough
data* for every bucket.

**Replay as shipped:** **0 signals** at both houses, for horizons 1, 3 and 7 days, so every bucket is *not enough
data*. There are two reasons:

- **Short history.** With 14 days, a 7-day horizon leaves about 4 signal days. The weekly candidate pool, ranked from
  the 30 days before each block, is empty for the first block. Most rules need 7–30 days of history.
- **Low replay confidence (a finding).** On these daily rows `replay_confidence` is 0.145–0.287 (median 0.227) at
  house-113 and 0.047–0.284 (median 0.172) at house-116. Every replayed signal is therefore Low, and the confidence
  gates of `balanced` (0.4), `commodity` (0.55) and `conservative` (0.6) reject them. Gate counts at house-113 with a
  1-day horizon: rare 1,733, aggressive 1,462, balanced 1,036 and commodity 825 rejections on confidence. The cause is
  that `price_daily.sources` for data-repo rows is `"repo:blizzard_api"`. That source is not in
  `models.SOURCE_RELIABILITY`, so `quote.score` falls back to reliability 0.3. The live engine scores the same
  Blizzard snapshots at 0.95. As a result, the replay judges rules at a much lower confidence than they would show live.

**What-if (a hypothesis, not shipped behaviour).** This scores `"repo:blizzard_api"` as `"blizzard_api"` (0.95), in
scratch code only. Signals are one per item and day. Net return is after the cut. Ranges are 90% by-day intervals.

| House, horizon | High: n / hit / mean | Medium: n / hit / mean (90%) | Low: n / hit / mean |
|---|---|---|---|
| 113, 1 d | 3 / 67% / +2.5% | 25 / 72% / +30.8% (+19.2% to +43.1%) | 0 |
| 113, 2 d | 2 / 100% / +20.8% | 23 / 87% / +21.8% (+17.1% to +26.3%) | 0 |
| 113, 3 d | 1 / 0% / −1.0% | 19 / 95% / +32.7% (+23.2% to +43.7%) | 0 |
| 116, 1 d | 1 / 100% / +27.1% | 29 / 52% / +14.7% (+0.6% to +34.0%) | 1 / 100% / +25.4% |
| 116, 2 d | 1 / 100% / +22.4% | 22 / 64% / +40.2% (+16.2% to +77.3%) | 1 / 0% / −26.9% |
| 116, 3 d | 1 / 100% / +13.1% | 20 / 65% / +24.8% (+15.8% to +39.1%) | 1 / 0% / −34.1% |
| 116, 7 d | 0 | 4 / 100% / +196% | 0 |

Even with the fix, only Medium reaches 20 signals, so no ordering verdict is possible: every bucket is *not enough
data*. Within Medium at house-113 (1 d), the 0.5–0.6 bin (n=10, +40.9%) did better than 0.6–0.7 (n=15, +24.1%), but
the intervals overlap and both bins are below the minimum. These returns come from 4–8 signal days in one fortnight.
They say nothing about profit in general: the replay buys at the daily market value, not at real listings.

**Verdict on econ.db: not enough data.** There is no evidence either way that High does better than Low.

## Limits

- **Selection by the gates.** The flip rules fire only above their own minimum confidence (0.25–0.6). Low replay signals
  therefore come mostly from `rare`, `aggressive` and `long_term` (0.25–0.3) and from `below_long_run_median` (no
  gate). A difference between buckets is partly a difference between rules.
- **Confidence is not a probability.** It rates the data behind a price, not the chance of profit. A "well ordered"
  table means more trusted rows did better *here*. It does not mean that any row will make money.
- **Replay outcomes are rough.** They use daily market values, include no deposit, and cannot see the manipulation
  flag. The item mix differs between buckets: High tends to be deep, liquid items.
- **Realised outcomes are account-wide**, matched by item and house within 14 days of the add. Their confidence is the
  buy-quote confidence unless the page sends `rconf`.
- **Many comparisons.** 3 pairs × 2 metrics × 2 sources means some apparent separations are chance.

## What would change the verdict

- **30+ days of daily history at a house** gives every rule its history and fills the replay. The replay looks back up
  to 120 days.
- **Fixing the replay's source reliability** for `"repo:blizzard_api"` lets High and Medium replay signals exist. This
  changes Scorecard numbers (see the report).
- **20+ resolved cart trades per bucket with a recorded confidence**, best with `rconf` sent by the pages. This makes
  realised verdicts possible and is the only evidence the opt-in adjustment uses.
- **A clear inversion** decides a bucket: a High bucket whose 90% interval of the difference against Low or Medium lies
  wholly below zero is *overconfident*. That would argue for reweighting the trust model, not only rescaling it.

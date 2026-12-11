# Undercut model validation (EC-04)

The undercut model (`market/selling.undercut_rate`, GF-04) slows the predicted days to sell when new, cheaper
stock keeps arriving below your price. It is **opt-in and off**: `services/items._post_price` passes
`undercut=None`. This page describes how the model is checked against what really happened to your auctions, and
the rule for switching it on. The validation **never switches anything on**.

Code: `core/goldintel/market/undercut_validation.py` (`validate`, `collect`, `compare`, `predict`).
CLI: `python3 tools/undercut_validate.py <copy-of-db> [--market M] [--json]`, or `--synthetic [undercut|fixed]`
to exercise the code path on invented postings. Run it on a copy: opening a database may migrate it.

## What counts as a realised posting

| Source | Posting time | Outcome |
|---|---|---|
| `own_auction_track` (addon 0.10.7+, exact auction ids) | `first_seen` | sold / expired / cancelled from your mail, or sold seen by the addon |
| `own_auction_hist_match`, status `matched` only | `snap_first_at` | from the mail |

Cancelled auctions say nothing about selling: counted, not used.

## Predictions, as of the posting time

- Sales a day **V**: `demand.estimate(..., now=posted_at)`, its low end (`sizing_per_day`, as the post-price card).
- Share **s**: `demand.share(estimate)`. A measured share is read from `demand_share` as it is today (a small
  look-ahead; stated).
- Units ahead **C**: the units listed below your unit price in the newest snapshot at most 3 h before the posting,
  your own auction excluded by id. No such snapshot: not comparable.
- Undercut **u**: `selling.undercut_pressure(..., now=posted_at)`. Not measurable then (too few snapshot pairs,
  stale): not comparable. Comparable postings are exactly those where both models can be evaluated, so the two
  are always compared on the same postings.
- Listing length **T**: the addon's `first_time_left_s`, else the posting rules' duration (assumed 2/8/24 h).

Fixed queue: `days = C/V + Q/(sV)`; undercut: `C/(V-u) + Q/(s(V-u))` (u capped at 90% of V, never shorter).
P(expire) for each: `1 - E[min(Q, X)]/Q`, `X ~ Poisson(s x max(0, V' x T - C))`.
Actual days (sold only): outcome time minus posting time, less the ~65 min sale-mail delay when the outcome came
from mail. Expired postings are censored for days and used only for the expiry score.

## Comparison and intervals

- Days: per sold posting, `|pred_fixed - actual| - |pred_undercut - actual|` (positive = the undercut model is closer);
  MAE of each is shown.
- Expiry: Brier score of P(expire) against expired (1) / sold (0), as an improvement (fixed minus undercut).
- The actual expiry rate gets a 90% Wilson interval; the improvements get 90% percentile intervals from a
  **block bootstrap over ISO weeks** (2000 resamples, fixed seed): postings in one week share market moves.
- The model has no parameter fitted on this data, so every week is a held-out test; per-week improvements are listed.

## Decision rule

Switching the model on is supported only if **all** hold:

1. at least 4 weeks and 30 sold comparable postings (otherwise `insufficient`, no verdict);
2. the days-to-sell error improvement's 90% interval lies entirely above 0;
3. more than half of the weeks improve;
4. the expiry Brier improvement's 90% interval is not entirely below 0 (it must not make expiries worse).

`supported` means the lead may decide to switch it on; the function itself changes nothing.

## Results

- Real sample (`econ.db`, houses 113 and 116, Dec 2026): **no realised postings** (no addon data, no auction mail).
  Status `no_realised_postings`; nothing to validate. The decision stays: off.
- Synthetic check of the code path (invented postings, 6 weeks x 20): when the actual days follow the undercut
  model the rule says `supported` (days MAE 0.74 -> 0.38, improvement interval [0.25, 0.47]); when they follow
  the fixed queue it says `not_supported` (improvement interval [-0.91, -0.60]). These numbers describe the test
  generator, not the market.

To get evidence: post with the addon (0.10.7+) so auctions are tracked with ids, keep the Blizzard snapshots
hourly (supply flow needs 6 snapshot pairs over 12 h for `u`), and re-run after 4+ weeks.

# Sales-rate fusion (shadow model)

Code: `core/goldintel/market/fusion.py`. Tests: `core/tests/test_fusion.py`. Backtest and real-data shadow run:
`tools/fusion_backtest.py`.

**Status: SHADOW.** The model is computed beside the current demand model (`market/demand.py`, docs/DEMAND_MODEL.md)
and changes no live number. Only the shadow wiring (`services/fusion_shadow.py`) imports it
(`test_fusion_changes_no_live_number`); `tests/test_fusion_shadow.py` checks that every page with a demand rate and the
in-game data file are the same with it on. It may replace the current estimate only under the switch rule below. Every
number it gives is an **estimate**, never a guarantee.

**Where it shows (shadow wiring).**

- `GET /api/demand/fused?market=&days=14&limit=` (days 7-30, limit 1-5000; unknown market 404): current vs fused per
  item, the house sentences, the switch rule's verdict, the TSM credits when TSM figures were used. Never computed in
  the request: the background pre-build (cache warmer, `workers/prebuild.run(fusion=...)`, in its child process when
  the app runs one; a thread of its own when the warmer is off) builds it and keeps it in `opportunity_snapshot`
  (key `fusion_shadow|{days, market_id}`), keyed on the demand data stamp (UTC day, newest paired snapshot, newest
  demand row, sale mails, shared sales) and the external stamp (last TSM import, house area). The route serves the kept
  run with its age (`stale` and `rebuilding` once the key moved on), `{status: "building"}` while none is kept, or
  `{status: "error"}`. At most 5,000 items (top by estimated sales) are fused per market. The house area is read only
  with a source on and never inside `own_only()`.
- Scorecard → **Sales-rate fusion (shadow)**: the panel of that payload (building, empty, insufficient, stale and error
  states).
- Setting `demand.fusion_shadow` (default off; Settings → Sync & sharing, the card under External sales data): the item
  page's `analysis.demand` and the item signals' `demand` carry a separate `fused` {units_per_day, lo80, hi80, label,
  label_ranking, weights, constraints, notes, shadow: true} from the kept 14-day run, added to a copy after everything
  else is built. Nothing reads it.
- The switch rule shown is `stay_shadow`: the held-out evaluation on your own weekly sales is not run in the app.

## Why

Gold Intel has several imperfect views of one quantity, "units of this item sold a day at this house":

- the listing inference, which over-counts because cancels and relists look like sales;
- TSM's per-house figure (via Umbral), which under-counts because only TSM users are in the sample;
- your own sale mail, which is a fact but covers only your share;
- the shared-sales floor (sales that sharing players certainly made).

The current model uses the inference and layers the others on as rules (substitute, a 6 h prior, floors). The fusion
model puts all of them in one state-space filter. Each source gets its own noise and its own **learned bias**, and
the result says how much each source contributed.

## Model (per item and house, one step a day, log scale)

State:

```
x_t   = log true units sold a day         x_t = x_{t-1} + w_t,   w_t ~ N(0, q_x)
b_inf = log over-count of the inference   house-level, slow drift (sd 1%/day), prior N(0, 0.7^2)
b_tsm = log share TSM users record        house-level, slow drift, prior N(0, 2.0^2)
ls    = log of your market share          only with an INDEPENDENT share measurement; prior N(log s, sd^2)
```

**Process noise q_x.** The current filter discounts evidence by `DECAY` = 0.85 a day (half-life about 4 days). At
steady state that is a local-level Kalman filter with gain K = 1 − 0.85 = 0.15. For q/R = r the steady gain solves
K² = r(1 − K), so r = K²/(1 − K) = 0.0265. Per item, q_x = 0.0265 × (median inference variance R of the item),
clamped to 0.002–0.08. So a single-source item has the *same memory* as the current model whatever its volume, and
the shadow comparison is like for like (`test_process_noise_maps_the_current_half_life`).

**Biases are shared per house.** Each item's bias is b_house + u_item, with u_item ~ N(0, τ²) (τ_inf = 0.3,
τ_tsm = 0.5). Learning is two-stage:

1. **House stage.** Each item runs with a flat x prior and biases held constant over the window. Its bias posterior
   divided by its prior is a Gaussian message (precision L, information e). With the item spread T = diag(τ²), the
   message on the house biases has precision H = (I + LT)⁻¹L and information (I + LT)⁻¹e. This needs no inverse of
   L, which is singular when only the inference/TSM ratio is learnable. The messages are summed with the house prior.
   Only items with an independent share anchor, or with both the inference and TSM, take part.
2. **Item stage.** Each item is filtered with bias prior N(house mean, house covariance + T), keeping the
   cross-covariance between the biases.

Why two stages rather than one joint state over all items of a house: a joint state is thousands of dimensions, while
two stages need at most a 4×4 state per item. Every step is explainable (a house posterior, then an item filter), and
the backtest shows the biases are recovered.

The weak prior ("about 1 a day, a factor of 25 either way") is put on the inference's own scale (x + b_inf), as the
current model's prior is on its counts. A prior on x itself never washes out while b_inf is unknown: it read a
steady 180 a day as 116.

## Sensors

| Sensor | Observation | Noise | Bias |
|---|---|---|---|
| (a) Listing inference (`demand2_daily`, the row `demand.daily` picks) | count c = sales_est / s buys (s = units per buy pooled over the window, as in the current model) in exposure span_d / s; log link: c ~ Poisson(exposure · e^(x+b_inf)) with overdispersion | working response y(z) = z + (c − μ)/μ, variance (1/μ + 0.04 + 0.25·ambiguous share + 0.10·rough share + 0.10·uncovered part of the day) × (1/w), where μ = **predicted** count and w = 1 − 0.5·rough share (rough days count half, as now) | b_inf, expected > 0 |
| (b) TSM via Umbral, house `sold_per_day` | count = figure × W in exposure W (W = 7 days, **ASSUMED**: TSM does not state its window) | as above with model term 0.09; variance × W because daily figures overlap and one window's sales would otherwise count W times | b_tsm, expected < 0 |
| (c) TSM region | **excluded**: its scale (a per-realm average or a region total) is not stated, and it mixes other houses. Diagnostic ratio only (`excluded[].ratio_fused_to_region`); never a house rate (`test_region_figures_never_set_a_house_rate`) | | |
| (d) Own sale mail | always a lower bound (below). As a measurement only with an **independent** share: own ~ Poisson(exposure · e^(x+ls)) | as (a), model term 0.02 | none (the anchor) |
| (e) Shared-sales floor (`community_sales`) | lower bound | | none |
| Inference certain sales (`sales_lo`: bought out of a stack) | lower bound on the rate over the covered span | | none |

**The update.** The linearisation point is the fixed point z* = m + v/(v + R(z*))·(y(z*) − m), found by bisection.
That is the iterated-EKF / GLM working response, but it always converges. Plain Gauss-Newton steps diverged on a
real row of 34 stack buys in 11 h (rate ~1e40); `test_first_count_far_from_the_prior_is_finite` covers that row.
The variance comes from the predicted count: weighting by the observed count (1/(c + 0.5)) biased thin items upward
in the backtest.

**Calibration share is not an anchor.** `calibration.demand_share` is measured *against the inference estimate*
(share = sold / (estimate × hours listed / 24)), so own / share is the inference again. It is used only as a lower
bound, and the item says so in `excluded` (`test_calibration_share_is_not_used_as_a_measurement`). An independent
share would be, for example, hours when your auctions were the only ones of the item listed (then market = yours);
that is not computed yet.

## Constraints (lower bounds)

Own sales, the shared floor and certain sales are **inequality constraints, not Gaussian measurements**:

- **In the filter:** a hard truncation (moment matching of a Gaussian times a near-step likelihood of width 0.05 on
  the log scale) at the one-sided 95% lower confidence limit of the rate given the count, the Gamma(u) 5% quantile.
  The limit is on the *rate* because a realised count can exceed its rate. A bound more than 2 sd below the state
  is skipped. Re-applying moment matching to a satisfied bound every day trims the far tail each time and ratchets
  the mean up.
- **On the output:** the reported middle and low end are clamped at the window floors (window total / days, as
  `demand._own_sales` and `_with_shared_floor` count). This is the guarantee that your own sales are never undercut
  (`test_own_sales_are_never_undercut`).
- **Never pooled into the house biases.** A one-sided constraint only pushes a bias one way. In the backtest a handful
  of certain-sales bounds turned a true 1.8× over-count into a learned 0.8×.

Each item reports its constraints: `code`, `per_day`, `applied`, `binding_days`, `max_shift_sd`, `clamped`.

## Zeros and low counts

- **A TSM zero** (figure < 0.05 a day, `demand.EXTERNAL_ZERO`) means "TSM users recorded none". It is never log(0).
  It is a censored observation: P(TSM saw none) = exp(−rate_tsm·W), approximated by a probit with midpoint
  log(ln 2 / W) and width 1.15 (the slope of exp(−W·e^z) at its midpoint). It is applied at most once per window.
  It is robust: the likelihood is ε + (1 − ε)·Φ(·) with ε = 0.3 (no TSM user lists the item here). A zero that
  strongly conflicts with the inference is discounted instead of forcing the rate down. Without ε a busy item read
  at 50 a day fell to 10; with it, 49.9 → 48.8 (`test_tsm_zero_never_collapses_the_estimate`). A TSM zero alone
  leaves a wide estimate.
- **An inference zero** is a proper Poisson observation with variance 1/μ, which is weak when μ is small.
- **Thin items stay wide and busy items converge.** Fourteen days of zero counts gives 0.05 a day (0.01–0.24), poor.
  300 a day gives a good ranking label (`test_thin_items_stay_wide_busy_items_converge`).

## Identifiability

The inference sees x + b_inf and TSM sees x + b_tsm. Without an anchor only their **difference** is learnable (from
items with both), and the absolute level rests on the priors. The report says so:

- the house text reads "not learned: no own sales with a known share here; the prior stands (…)";
- the item `notes` read "biases not learned: no own sales here; the range includes the inference's unknown
  over-count";
- the intervals stay wide: the inference bias prior alone spans 0.41–2.45× at 80%, so `label` is rough or poor.

`label_ranking` is judged on the inference's own scale (x + b_inf). It says how well items are located *against
each other* at this house, which can be good while the level is unknown.

## What the user gets (per item)

`units_per_day`, `lo80`, `hi80` (80% interval), `label` (hi/lo ≤ 2.5 good, ≤ 6 rough, else poor), `label_ranking`,
`weights`, `sensors`, `biases`, `constraints`, `excluded`, `notes`, `evidence_class` "estimate" and `shadow`: true.

- `weights` is the share of the posterior precision of x each source gave: `prior`, `inference`, `tsm_house`,
  `own_share`, `own_floor`, `shared_floor`, `certain`, `tsm_zero`, decayed through time as the state forgets.
- `biases` holds the item's factors.

Per house (`describe_biases`): `inf` and `tsm`, each with factor, 80% range, learned flag and a sentence such as
"TSM sees about 26% of sales at this house (80% range 23%-29%)" or "the listing inference over-counts about 1.6x
(80% range 1.4-1.7x)". There is also `inf_over_tsm`, the ratio learnable without anchors.

## Evaluation

`python3 tools/fusion_backtest.py` simulates three houses with different biases:

- inference over-counts of 1.3, 1.8 and 2.5×, and TSM shares of 0.15, 0.3 and 0.6;
- 120 items per house over 70 days;
- a random-walk rate with step changes of 0.4× or 2.5×;
- partial-day coverage;
- a TSM 7-day average of a Poisson-thinned sample (zeros included);
- own sales as a binomial share, with an independently measured share (noise sd 0.15);
- shared floors.

House biases are learned on days 0–27 and evaluated on days 28–69. "Current" is `demand.from_rows` on the same rows.

Results (seed 1; MAE of log rate; coverage of the 80% interval):

| Scenario | MAE fused / current / TSM-only / own÷share-only | Coverage fused / current | Bias learned (true → learned) |
|---|---|---|---|
| 25% anchored, TSM on 70% | 0.255 / 0.639 / 1.160 / 0.385 | 0.86 / 0.28 | inf 1.8 → 1.57, 1.3 → 1.39, 2.5 → 2.38; TSM 0.3 → 0.27, 0.15 → 0.17, 0.6 → 0.57 |
| no anchors, TSM on 70% | 0.485 / 0.619 / 1.180 / – | 0.90 / 0.28 | not learned (prior stands; text says so) |
| inference only (like the real copies) | 0.616 / 0.619 / – / – | 0.84 / 0.28 | not learned |
| thin items (0.2–3 a day), 25% anchored | 0.311 / 0.666 / 0.988 / 0.624 | 0.89 / 0.49 | learned, within 10–20% |

Step changes: the median number of days until the estimate has moved 75% of the step is 8–9 for fused and 6–7 for
current. The fused model is a little slower.

The current model's poor coverage is the over-count it ignores, not noise. With only the inference, fused matches its
accuracy and reports an honest range.

## Shadow-mode plan

1. Compute fused beside the current estimate, read-only (hooks below), and show it on the Scorecard only.
2. Once you have own sale mail at a house: the house biases become learnable. Watch the house sentences and the
   item-level `weights`.
3. Run the switch rule each week on held-out weeks of your own sales.

## Switch rule (written into the backtest output)

The fused model may replace the current one **only** when both hold on **held-out weeks of your own realised sales**:

1. Its MAE (|log((predicted + 0.5)/(realised + 0.5))| per item-week) is lower than the current model's, with a 95%
   block-bootstrap interval of the gain (blocks = held-out weeks or house-weeks, at least 4) excluding 0.
2. Its 80% interval coverage of the realised weekly own sales is within 0.7–0.9.

Each model predicts your next week as share × its rate × 7. The share is calibrated by each model on your previous 14
days of sales, which is what the app does. `fusion.switch_rule` implements this. In the synthetic backtest the rule
says **stay_shadow**: own-sales prediction is no better (gain 95% interval −0.007..+0.005), because a per-model share
absorbs the current model's level bias, and the fused coverage was 0.91. The real decision needs your own sale mail.

## Real data (2026-12-11, read only)

- `/tmp/perf/ui.db` copy (8 items):
  - Only the inference sensor is present: no `external_sales` table, and no `auction_mail` or `community_sales`
    rows.
  - Median fused/current is 1.15, and all current points are inside the fused 80% range.
  - Item 9000007: a final 2-hour window with about 4 stack buys moves current from 16 to 36 a day and fused to 62
    (both poor).
- `econ.db`, house-113 (top 3,000 items, opened `mode=ro&immutable=1`, not copied):
  - Inference only; fused/current median 1.08 (10–90%: 0.98–1.25).
  - 99.6% of current points are inside the fused 80% range.
  - Median hi/lo is 2.7 (current) vs 7.7 (fused), the unknown over-count.
  - 459 items had a certain-sales bound binding.
  - The +8% splits into about +7% from the filter form and +2% from the bounds.
- `econ.db`, house-116 (all 40,831 items): fused/current median 1.85, driven by items with under 3 units removed in
  14 days. For those the current middle is the Gamma median at shape < 1, far below the mean, while fused is a
  lognormal median. Items with 30+ removed: 1.11.

## Limits

- TSM's window (7 days) is assumed. TSM's daily figures are smoothed averages, so the TSM sensor lags.
- No real anchor exists yet: calibration share is circular, and an independent share needs "only seller" hours.
- Biases are learned as constant over the window, and per-item deviations are Gaussian. A single wildly conflicting
  TSM figure still moves the level: 200 a day with TSM saying 1 a day for 14 days gives 108 (43–273), weights
  inference 0.81 and TSM 0.12.
- Anchored items' data are used in both stages, so they are slightly over-confident.
- Partial-day windows assume uniform sales within the day; the time-of-day pattern is a variance term only.
- Pure Python: the whole of house-116 (40,831 items, reads included) took about 10 s: a background job, not a page request.

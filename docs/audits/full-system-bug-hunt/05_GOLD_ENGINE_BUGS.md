# 05 — Gold engine: mathematical and functional defect register

Agent: `engine` · Snapshot: `/home/claude/bughunt/src` (main @ f739b56, read-only) · Date: 2026-11-28
Scripts and outputs: `/home/claude/bughunt/work/engine/` (`tNN_*.py` → `tNN.out`). Run each with
`PYTHONDONTWRITEBYTECODE=1 python3 -I <script>`.

A database copy (`/tmp/dv2.db` → `work/engine/dv2copy.db`) was used read-only for t06 and t07, then deleted.
It holds only 2 days of `price_daily` (days 20782-20783) and Blizzard data only. It has no auction mail,
no deposits and no own-auction tracking. So the history-dependent defects (ENG-001, ENG-002) were reproduced on
crafted inputs, and their real-world prevalence could not be measured.

Existing engine tests all pass: 10 files, 124 tests (`test_engine_logic`, `test_engines`, `test_crafting_and_fees`,
`test_fees_durations`, `test_deposits`, `test_demand_v2`, `test_posting`, `test_cross_ah`, `test_flip_tracker`,
`test_signals`). None of the defects below is covered by them.

> ID note: the prior audit (`/home/claude/audit2/engine.md`) also used ENG-001..024. Those are cited here as
> "audit2 ENG-0xx". The IDs in this file are new.

## Summary

| Severity | Count | IDs |
|---|---|---|
| Critical | 1 | ENG-001 |
| High | 0 | |
| Medium | 4 | ENG-002, ENG-003, ENG-004, ENG-005 |
| Low | 8 | ENG-006, ENG-007, ENG-008, ENG-009, ENG-010, ENG-011, ENG-017, ENG-018 |
| Info | 5 | ENG-012, ENG-013, ENG-014, ENG-015, ENG-016 |

There are 18 findings in all:
- 13 new defects;
- 3 informational notes;
- 2 still open from audit2 (ENG-017 = audit2 ENG-016; ENG-018 = audit2 ENG-024).

There is one KNOWN-IN-FLIGHT reference, and ENG-016 is a POTENTIAL defect next to it.

**Top findings**

1. **ENG-001 (Critical).** The 30-day median passes the "N days of history" guards on a 60-day count.
   - One day inside the 30-day window can become the resale anchor, and its volatility is then None, which passes every strategy gate.
   - Reproduced: a one-day 900c print over 100c history makes "rare" recommend buying 200 units at up to 570c, for a "profit" of 147,750c at 635% ROI.
2. **ENG-002 (Medium).** In short-history mode, rows pass the strategy's confidence minimum on the *unscaled* confidence.
   - A balanced flip with row confidence 0.193 (minimum 0.4) is recommended.
3. **ENG-003 (Medium).** Realised farming income counts the refunded AH deposit as income: 10,100c instead of 9,500c in the repro.
   - The flip and craft trackers on the same mail give 9,500c.
4. **ENG-004 (Medium).** Net worth values stock at a raw lone high listing: 20 units at 10,000,000c instead of about 100,000c.
5. **ENG-005 (Medium).** Farming Routes values non-live materials at the plain 30-day median (1,000c) instead of the sell quote (400c, falling).

**Verified correct (independent reference implementations):**
- AH cut constants (5% faction, 15% neutral) are identical in the app and the addon.
- Cut rounding: the app's `gross − ceil(gross·r)` equals the addon's `floor(gross·(1−r))` for every gross value from 1 to 2,000,000c. Zero mismatches; both also equal the exact rational ceiling.
- Snapshot market value matched an independent implementation on 3,000 random snapshots, with zero mismatches.
- The crafting profit, ROI and break-even matched.
- The Poisson sell-through E[min(Q,X)]/Q is correct to 5e-14.
- Expected expiries matched a 200k-run simulation.
- `max_units_within` matched brute force on 5,000 cases.
- Kelly matched a numeric argmax of E[log wealth].
- Wilson–Hilferty error is under 0.25% where it is used (a ≥ 3).
- Confidence is monotone in age.

---

## 1. Formula inventory

✓ = verified correct (method in the last column). ✗ = defect (see the register). ~ = correct as a formula, but with a modelling caveat noted.

### Market data (`core/goldintel/market/`)

| # | Location | Formula | Status | How verified |
|---|---|---|---|---|
| F1 | stats.py:25-39 `weighted_quantile` | first value whose cumulative weight ≥ q·W | ✓ / ~ | t01: returns the **lower** median on an even split ([10,20] → 10): ENG-012 |
| F2 | stats.py:53-71 `split_outliers` | modified z on log price, `z = 0.6745(x−med)/max(MAD,0.05)`, cut ±3.5; when MAD≈0, a 10× band | ✓ | t01 reference implementation, 3,000 cases |
| F3 | stats.py:55-56 | fewer than 3 listings: no screening | ✗ | t01: 1c×1 + 100000c×20 → mv 75,000 (audit2 ENG-016 STILL-OPEN → ENG-017) |
| F4 | stats.py:90-128 `snapshot_stats` | mv = quantity-weighted mean of the cheapest `ceil(0.15·units)` kept units, rounded | ✓ | t01: 0/3000 mismatches vs reference |
| F5 | stats.py:122 | `min_unit = min(all priced)`, low outliers included | ~ / ✗ | t01, t06: 135 live items whose min is an excluded ≤1/10 outlier; used as the cross-AH sell candidate → ENG-018 |
| F6 | stats.py:135-138 `volatility` | pstdev of daily log returns, needs ≥2 returns | ✓ (None semantics ✗ in ENG-001) | read |
| F7 | stats.py:149-161 `trend` | OLS slope of ln(v) on day; `pct = e^(slope·days) − 1` | ✓ | read |
| F8 | history.py:46-51 `confidence` | rel × min(1, 0.5+0.125·n) × (0.5 if thin) × age | ✓ | read |
| F9 | history.py:100-139 `live_price` | current if age ≤ the source window, or the newest scan ≤ 12 h; stale if a newer complete scan lacks the item | ✓ | read |
| F10 | history.py:165-214 `rollup_day` | day mv = median of snapshot mvs; min = min; units = mean | ✓ / ~ | t07: stored rows come from the data repo with more snapshots than the raw rows (by design, GI-056), so they can't be re-derived. Not a defect. `statistics.median` + `round()` = banker's rounding (ENG-012) |
| F11 | history.py:236-243 `summary` | `median_30d` over the 30-day window, but `days_of_history = len(60-day series)` | ✗ | t02: 1 day in the window, 6 days counted → ENG-001 |
| F12 | quote.py:58-68 `age_factor` | 1 − 0.25·age/w within the window; then max(0.05, 0.75·w/age) | ✓ | t02: monotone |
| F13 | quote.py:71-94 `score` | rel × sample × depth × age × hist × demand × spread × basis × flag penalties | ✓ | t02 |
| F14 | quote.py:222-223 `_median` | uses the median when `days_of_history ≥ min_days` | ✗ | t02 → ENG-001 |
| F15 | quote.py:251-300 `_buy` | live raw value; stale → max(median, last seen) | ✓ | read |
| F16 | quote.py:302-350 `_sell` | live (median if raw ≥ 5×median); stale → min(median, last seen) | ✓ | read; t08-F |
| F17 | quote.py:381-404 `walk` | cheapest-first cost of ceil(qty) over live listings | ✓ | read |
| F18 | analysis.py:82-98 `depth_costs` | cheapest-first N units | ~ | audit2 ENG-024 (stacks treated as divisible) |
| F19 | analysis.py:117-150 `_scan_churn` | removed units / span days (upper bound) | ✓ | read |
| F20 | analysis.py:204-211 lone-high | ≤2 listings (or <25% of usual units) and mv ≥ 5×median → median | ✓ | read |
| F21 | lifecycle.py:60-72 `_p_removed_early` | P(removed before expiring), uniform remaining time | ✓ | read |
| F22 | lifecycle.py:130-145 removal rate | λ = removed / Σ(qty × exposure), exposure g/2 if gone | ✓ | read |
| F23 | lifecycle.py:175-190 never-seen | `n_inv = qty(1/surv − 1)`, `surv = (1−e^(−λg))/(λg)` | ✓ formula / ✗ label | t08-D: `sales_est` (11.7) > "upper bound" `sales_hi` (10) → ENG-010 |
| F24 | lifecycle.py (whole file) vs data-repo/lifecycle.py | byte-identical copy | ✓ | `diff`: identical |
| F25 | demand.py:315-335 `_posterior` | Gamma-Poisson with 0.85/day discount, prior (0.1, 0.1), rough pairs half weight | ✓ / ~ | t05, t08-G → ENG-011 |
| F26 | demand.py:355-397 `from_rows` | mean = s·a/b; lo/hi = s·Gamma⁻¹(a, 0.1/0.9)/b | ~ | t08-G: mean outside its own 80% range (ENG-011) |
| F27 | demand.py:209-250 `gamma_quantile` | Newton inside a bisection bracket | ~ | t05: wrong for a ≤ 0.01 at low p (x ≈ 1e-13): ENG-013, no financial effect |
| F28 | demand.py:298-304 `_gamma_q` | Wilson–Hilferty for a ≥ 3 | ✓ | t04: ≤0.25% error |
| F29 | expiry.py:46-63 `expected_sold_fraction` | E[min(Q,X)]/Q = Σ_{k<Q} P(X>k)/Q | ✓ | t04: max error 5e-14 |
| F30 | expiry.py:66-74 `expected_expiries` | Σ_{k=1..R}(1−p)^k = f(1−f^R)/p | ✓ | t04: simulation |
| F31 | expiry.py:77-83 `days_to_sell` | C/V + n/(V·share) | ✓ | read |
| F32 | expiry.py:86-99 `max_units_within` | n ≤ (VH − A − pool)·s/(1−s) | ✓ | t04: brute force, 5,000 cases |
| F33 | expiry.py:102-108 `sold_share_relists` | 1 − (1−p)^L | ✓ | read |
| F34 | expiry.py:111-121 `expected_value` | rev·f + salvage·units·(1−f) | ✓ | t04 |
| F35 | expiry.py:181-216 `DepositRisk.deposit` | learned → mail median per unit × qty (ceil) → formula | ✓ | read |
| F36 | expiry.py:233-258 `p_sell` | measured s/(s+e) (n ≥ 10), else Poisson with λ = share·max(0, V_low·T − C) | ✓ / ~ | sizes on the low end, while `sell_through` uses the middle (documented) |
| F37 | deposits.py:90-128 `learned` / `deposit_for` | per_unit = deposit/qty of the best observation; ceil(per_unit·qty) | ✓ | read |
| F38 | durations.py:215-293 | table: configured > client > assumed 2/8/24 h | ✓ | read |
| F39 | calibration.py:43, 332-337 `_post_time` | hard-coded 2/8/24 h | ✗ | t08-B → ENG-006 |
| F40 | calibration.py:257-264 `fit_band` | Beta posterior with a PRIOR_K=10 pseudo-count | ✓ | read |
| F41 | calibration.py:378-400 `compute_shares` | share = sold / (est·listed_h/24), clamped to 0.02..0.9 | ✓ / depends on F39 | read |
| F42 | impact.py:29-34 `discount` | k·sqrt(Q/(V·D)), cap 0.5 | ✓ | read; calibration consistent with D=1 |
| F43 | impact.py:43-62 `average_premium` | mean of the cheapest Q units / floor − 1 | ✓ | read |
| F44 | disenchant.py:47-66 `value` | Σ per·unit over priced mats; priced_share | ✓ | read |
| F45 | watch.py:225-245 dip z-score | z = (ln v − EWMA)/MAD(returns) | ~ | level deviation scaled by return noise (modelling note, ENG-016 section) |

### Fees and money

| # | Location | Formula | Status | How verified |
|---|---|---|---|---|
| F46 | fees.py:20-34 | cut faction 0.05 / neutral 0.15; unknown → 0.15 | ✓ | t01; matches the addon Data.lua:333-344 (`CUT`, `CUT_DEFAULT`) |
| F47 | fees.py:75-84 `ah_cut` | ceil(gross·r − 1e-9) | ✓ | t01: equals the exact rational ceil for 1..300,000 |
| F48 | fees.py:87-100 `deposit` | max(min, ceil(vendor·qty·rate[dur])) | ~ | unreachable: no DepositRule is ever built (ENG-015) |
| F49 | fees.py:103-128 `quote` | net_if_sold = gross − cut; loss = dep·(1−p); p None → 1 (stated) | ✓ | t01 |
| F50 | money.py:45-47 `ceil_copper` | ceil(x − 1e-9) | ✓ | t01 |

### Crafting

| # | Location | Formula | Status | How verified |
|---|---|---|---|---|
| F51 | profit.py:126-135 | material = Σ unit·qty·crafts; missing → incomplete (never 0) | ✓ | t04 |
| F52 | profit.py:139-171 | gross = round(unit·q); ah_net = gross − cut − dep_loss; vendor when vendor·q ≥ ah_net | ✓ | t04: vendor_sell is the vendor *sell* price (correct) |
| F53 | profit.py:177-185 | profit = net − material; margin = profit/gross; ROI = profit/material (None at 0) | ✓ | t04 |
| F54 | profit.py:194-204 `_break_even` | ceil((material + dep_loss − others)/(q(1−r))) | ✓ | t04: profit at be = +1, at be−1 = −11 |
| F55 | valuation.py:395-446 `CraftedCost` | Σ reagent·qty / expected yield, cheapest recipe | ✓ | read |
| F56 | valuation.py:385-392 `Cheapest` | min by value | ✓ | read |
| F57 | ranking.py:111 | days = yield·crafts/(sizing·share) | ✓ | read (audit2 ENG-020 fixed) |
| F58 | ranking.py:124-132 score | wp·p/maxp + wr·min(roi,3)/3 + wl·liq + wv·(1 − min(vol or 0.5, 1)) | ✗ | t03-c: vol 0.0 → treated as 0.5 (ENG-008) |
| F59 | ranking.py:184-220 `_deposit_risk` | profit −= expected sell-through loss + expected deposit cost | ✓ | read (no double count: profit.py loss is 0 when p is None) |
| F60 | leveling.py:27-33 `chance` | (grey−s)/(grey−yellow), 1 below yellow | ✓ | read |
| F61 | leveling.py:83-95 `plan` | min cost/p, strict-first tie | ✗ (dead code) | t08-E → ENG-014 |
| F62 | levelguide.py:105-246 `route` | min (cost/p, crafts) per point; learn fees via choose_learnables | ✓ | read |
| F63 | madecredit.py:50-117 | DE each = Σ per·unit·(1−cut) (or full when kept); pick ah ≥ vendor | ✓ | read |
| F64 | plancredit.py:39-45 | f·ah + (1−f)·vendor | ✓ | read |
| F65 | shuffle.py:72-162 | out = max(sell·(1−cut), vendor, DE, craft−co-reagents); acquire = min(ah, vendor, craft/yield) | ✓ | read |
| F66 | shuffle.py:166-185 | ROI = (out − buy)/(buy + co-spend) | ✓ | read |
| F67 | safeguards.py | 5×, 1.25× and 300% checks; shrink factor | ✓ | read |

### Flipping and capital

| # | Location | Formula | Status | How verified |
|---|---|---|---|---|
| F68 | engine.py:141-146 | buy_below = floor(median·(1−cut)/(1+min_roi)) | ✓ formula / ✗ inputs | t03 → ENG-001 |
| F69 | engine.py:104 gate | volatility None passes | ✗ | t03-a → ENG-001 |
| F70 | engine.py:133-135 | provisional conf = conf·days/min_days, but the gate uses unscaled conf | ✗ | t03-b → ENG-002 |
| F71 | engine.py:163-178 | days = (A+pool−n)/V + n/(V·s); cap via max_units_within | ✓ | t04 |
| F72 | engine.py:200-205 | profit = round(resale·n·(1−imp)) − ceil(cut) − cost; ROI = profit/cost | ✓ | t03 |
| F73 | engine.py:269 | STOCKPILE needs `(vol or 1) < 0.3` | ✗ | t03-c → ENG-008 |
| F74 | engine.py:301-333 `allocate` | units = budget // avg lot cost; profit pro-rata | ✗ (conservative) | t03 → ENG-009 |
| F75 | crossah.py:112-125 | sell = min(dest current_min, dest median) | ✗ | → ENG-018 (audit2 ENG-024) |
| F76 | crossah.py:138-149 | cap = share·max(0, V·3 − ahead) | ✓ | read (matches F32 with pool = 0) |
| F77 | crossah.py:311-347 `plan_capital` | greedy by (net−unit)/unit, per-item cap | ✓ | read |
| F78 | capital.py:69-73 `kelly` | f* = p/a − (1−p)/b | ✓ | t04: numeric argmax |
| F79 | capital.py:33-40 `wilson_lower` | Wilson lower bound | ✓ | t04 |
| F80 | capital.py:75-78 `per_gold_day` | profit/(capital·max(0.5, days)) | ✓ | read |
| F81 | tracker.py:25-32 `_proceeds` | gross − cut, else net − deposit | ✓ | t08-A |
| F82 | tracker.py:39-92 `match` | FIFO, other houses first | ✓ | read |
| F83 | scorecard.py:195-196 | ret = vh(1−cut)/entry − 1 − deposit/entry (deposit from SALE mail) | ✗ | → ENG-007 |

### Farming, ledger, posting, worth

| # | Location | Formula | Status | How verified |
|---|---|---|---|---|
| F84 | farming/engine.py:60-115 `session_gph` | net = coin + vendored + (AH − cut)·st − consumables; /hours | ✓ | read |
| F85 | realized.py:34-39, 105 | AH sales = mail **net** (includes the refunded deposit) | ✗ | t08-A → ENG-003 |
| F86 | route_value.py:91-116 | unit = max(int(v·(1−cut)), vendor); v = live **or plain median** | ✗ | t08-F → ENG-005 |
| F87 | route_value.py:118-148 | EV/visit = Σ rate·qty·unit (+ coin) | ✓ | read (audit2 ENG-012 fixed) |
| F88 | ledger.py:166-191 | income/expense over non-duplicate, non-transfer rows | ✓ | read |
| F89 | posting.py:116-122 / Selling.lua:150-156 | floor = ceil((cost + deposit)/(1−cut)) | ✗ | t08-C → ENG-007 |
| F90 | posting.py:140-175 vs Selling.lua:158-202 | min/normal/max %, match/undercut 1c, floors | ✓ parity | read line by line: same branches, the same floor/truncation (`int` vs `math.floor` on positive values) |
| F91 | worth.py:15-28 | live raw snapshot value, else the 30-day median (no min-days), else vendor | ✗ | t09 → ENG-004 |

### Addon duplicates of the maths

| # | Location | Formula | Status | How verified |
|---|---|---|---|---|
| F92 | Data.lua:335-344 `D.cutRate` | the same table as the app (app file overrides it), unknown → 0.15 | ✓ | t01 |
| F93 | Data.lua:668-680 `ns.ownedAuctionPrice` | commodity: raw per unit, total = raw·qty; item: floor(raw/qty) | ✓ addon | the app side's double division is KNOWN-IN-FLIGHT |
| F94 | Deposits.lua:61-158 | quotes via CalculateCommodity/ItemDeposit; "paid" = money drop within 5 s | ✓ / UNVERIFIED | needs C-01 / in-client checks |
| F95 | Deposits.lua:212 | owned duration = ceil(secs/3600) | ✓ | read; the app's import rounds (durations.py:363) |
| F96 | Sniper.lua:37-79 | max = floor(net/(1+roi)); resale needs price ≤ value·(1−pct) | ✓ | read; same as the app buy_below |
| F97 | Selling.lua:592-606 `buyPlan` | partial commodity cost = r.cost·qty/under | ~ | conservative overestimate (Info, no ID) |

---

## 2. Defect register

### ENG-001 — 30-day median and volatility accepted on a 60-day history count; one day in the window becomes the resale anchor
- **Severity:** Critical. It is a money-losing buy recommendation.
- **Classification:** CONFIRMED (reproduction run on crafted inputs). Prevalence couldn't be measured: the DB copy has 2 days of history.
- **Location:**
  - `core/goldintel/market/history.py:236-243`: `days_of_history = len(series)` over 60 days, while `median_30d` and `volatility_30d` use `vals30` only.
  - `market/quote.py:222-223`: `_median` trusts the median on `days_of_history ≥ min_days`.
  - `flipping/engine.py:130-141`: the history guard and `resale = a.hist_median_30d`.
  - `flipping/engine.py:104`: `volatility is not None and …`, so None passes.
  - Also consumed by `services.py:400` (item houses: "flip there") and by the crafting median method.
- **Current formula:** guard = (60-day count of days with a value) ≥ N; anchor = median of the values in the last 30 days (possibly 1 value); volatility = None with fewer than 3 values in 30 days, which passes every `max_volatility`.
- **Expected formula:**
  - guard = `len(vals30)` ≥ N (the days the median actually rests on);
  - the label "N-day median" should use the same count;
  - a strategy with `max_volatility` should reject (or treat as unknown and penalise) a None volatility, because it has fewer than 3 points.
- **Example input:**
  - 10 daily values of ~100c, 31-60 days ago;
  - one day at 900c, 2 days ago;
  - live listings 110c×50, 115c×50, 120c×100;
  - demand: sizing 30/day;
  - analysis confidence 0.5;
  - faction house.
- **Current output** (`work/engine/t03_flips.py` → `t03.out`):
  - `balanced`: BUY 3 at ≤712c, resale 900, profit 2,235c, ROI 677%.
  - `aggressive`: BUY 73 at ≤777c, profit 54,270c, ROI 666%.
  - `rare`: BUY 200 at ≤570c, cost 23,250c, "profit" 147,750c, ROI 635%.
  - t02 shows the root cause: `days_of_history 6, median_30d 900`, and `TrustModel._median(min_days=3) → 900` with one value in the window.
- **Expected output:** rejected: "needs 7+ days of history (have 1)" / "volatility unknown".
- **Financial impact:** the buyer pays up to 5.7× the established price for up to 200 units. Resale at 900c is unsupported. The real loss is roughly cost − (sale at about 100c after the cut).
  - The flip engine has no SUSPECT_ROI guard (cross-AH has one at 300%), so 600%+ returns are shown as-is.
  - The item page "flip there" (services.py:400) and the crafting "historical" price use the same median.
- **Reproduction:** `python3 -I work/engine/t02_history_quote.py`; `python3 -I work/engine/t03_flips.py` (section a).
- **Suggested fix:** return `days_30d = len(vals30)` from `summary()` and use it for every min-days guard and label. Treat `volatility_30d is None` as a gate failure for strategies with a volatility limit (or require ≥3 points in 30 days).

### ENG-002 — Short-history ("provisional") rows pass the confidence gate on the unscaled confidence
- **Severity:** Medium · **Classification:** CONFIRMED (reproduction run).
- **Location:** `core/goldintel/flipping/engine.py:132-135`. The provisional `conf` is computed, then `strategy_gate(..., confidence=a.confidence, ...)` is called.
- **Current formula:** gate on `a.confidence`; the row carries `conf = a.confidence × days/min_days`.
- **Expected formula:** gate on the scaled `conf`, the value the row reports and the docstring promises ("at reduced confidence").
- **Example input:** balanced (minimum 0.4), short-history mode, 3 days of history, analysis confidence 0.45.
- **Current output:** accepted, row confidence 0.193 (`t03.out` section b).
- **Expected output:** rejected: "confidence 0.19 < 0.4".
- **Financial impact:** recommendations below the strategy's own trust threshold. The UI shows a 0.19 row in a list whose rule is ≥0.4. The Scorecard replay uses the same gate (GI-048), so it won't flag it.
- **Reproduction:** `work/engine/t03_flips.py` (b).
- **Suggested fix:** pass `conf` to `strategy_gate`, or state explicitly that short-history mode lowers the threshold.

### ENG-003 — Realised farming income includes the refunded AH deposit
- **Severity:** Medium · **Classification:** CONFIRMED (reproduction run).
- **Location:** `core/goldintel/farming/realized.py:34-39` (`_sale_net` prefers `net`) and `:105`.
  - The `net` field is the sale mail's money: `GetInboxInvoiceInfo` money = gross − cut + deposit (addon `Mail.lua:67-72`; importer `companion/importer.py:1103-1106`).
- **Current formula:** AH sales = Σ mail net = gross − cut + deposit.
- **Expected formula:** gross − cut, as `flipping/tracker._proceeds` does (tracker.py:25-32). The deposit was paid from your gold at posting and only came back.
- **Example input:** 20 units sold, gross 10,000c, cut 500c, deposit 600c, mail money 10,100c, 1-hour session.
- **Current output:** `ah_sales 10100`, `realized_gph 10100`.
- **Expected output:** 9,500 / 9,500 (`t08.out` A). The trackers give 9,500 on the same mail.
- **Financial impact:** realised GPH and zone rankings are overstated by every deposit refunded. That is about 6% here (a 600c deposit on a 10,000c sale), and more for cheap, high-vendor-price items. Farming Routes and the Farming page then disagree with the flip and craft trackers.
- **Reproduction:** `work/engine/t08_misc.py` (A).
- **Suggested fix:** use `gross − cut` when both are known, else `net − deposit` (reuse `_proceeds`).

### ENG-004 — Net worth values stock at a raw lone high listing (no outlier or lone-high guard)
- **Severity:** Medium · **Classification:** CONFIRMED (reproduction run).
- **Location:**
  - `core/goldintel/worth.py:17-20` uses `live_price().value`, the snapshot market value before `analyse_item`'s lone-high substitution (analysis.py:204-211).
  - `:21-27`: median path with no minimum days.
  - `:44`: the row's trust fields come from `sell_price`, which *does* use the median.
- **Current formula:** unit = live snapshot mv (one listing at 50g → 50g).
- **Expected formula:** unit = `TrustModel.sell_price` value. With a live listing ≥5× the median, that is the median; when stale, min(median, last seen).
- **Example input:** one live listing at 500,000c; 30-day median 5,000c (20 days); 20 held.
- **Current output:** stock 10,000,000c (`t09.out`).
- **Expected output:** 100,000c.
- **Financial impact:** net worth (and "by basis" totals) can be inflated 100× by one listing. The value column also contradicts its own trust badge (median basis).
- **Reproduction:** `work/engine/t09_worth.py`.
- **Suggested fix:** take the value from `TrustModel.sell_price` (the same quote the trust fields already use).

### ENG-005 — Farming Routes values non-live materials at the plain 30-day median (no falling or last-seen guard)
- **Severity:** Medium · **Classification:** CONFIRMED (reproduction run).
- **Location:**
  - `core/goldintel/farming/route_value.py:98`: `self.cur.price(item_id) or self.hist.price(item_id)`.
  - `HistoricalProvider` → `TrustModel.median_price` (quote.py:352-378) returns the median value even when it flags `falling`.
- **Current formula:** not live → value = median_30d.
- **Expected formula:** the sell side's rule (`SellQuoteProvider`, quote.py:323-340): min(median, last seen ≤14 d), flagged stale.
- **Example input:** not live; last seen 400c; 30-day median 1,000c (20 days).
- **Current output:** 1,000c (`historical_median_30d`).
- **Expected output:** 400c (`last_seen`), as `SellQuoteProvider` returns (`t08.out` F).
- **Financial impact:**
  - Route gold per hour is overstated 2.5× for that material in a falling market whenever the house wasn't scanned in the last 6-12 h. Farming routes are usually valued between scans.
  - This breaks GI-002's "sell = lower of the two" rule on one page.
- **Reproduction:** `work/engine/t08_misc.py` (F).
- **Suggested fix:** use `SellQuoteProvider` (allow_stale) instead of `CurrentMarketProvider or HistoricalProvider`.

### ENG-006 — Share-of-sales calibration back-dates posts with hard-coded 2/8/24 h durations
- **Severity:** Low · **Classification:** POTENTIAL. It is wrong only if the Forever durations aren't 2/8/24 h; that is the open in-client check C-01 (GI-015).
- **Location:** `core/goldintel/market/calibration.py:43` (`DURATIONS_S`) and `:332-337` (`_post_time`). This ignores the one duration table (`market/durations.py`, configured or client-seen hours) that GI-015 introduced.
- **Current formula:** post = first_seen + (time_left − smallest of {2, 8, 24 h} ≥ time_left).
- **Expected formula:** use `durations.table(repo)["hours"]` (configured, client or assumed).
- **Example input:** 48 h listing seen with 40 h left; 12 h listing seen with 11 h left.
- **Current output:** posted 16 h *after* it was first seen; posted 13 h before.
- **Expected output:** 8 h before; 1 h before (`t08.out` B).
- **Financial impact:** wrong `listed_h` gives a wrong measured share of sales (calibration.py:383-389). That feeds sizing, days to sell and the sell-through/deposit estimates for every flip and craft of that item.
- **Reproduction:** `work/engine/t08_misc.py` (B).
- **Suggested fix:** read the hours from the durations table, and fall back to first_seen when time_left exceeds the longest duration.

### ENG-007 — A refunded deposit (taken from sale mail) is treated as a cost and grossed up by the cut
- **Severity:** Low · **Classification:** CONFIRMED (code analysis + reproduction of the formula).
- **Location:**
  - `core/goldintel/posting.py:116-122` (`cost_floor`), with the deposit from `flipping/scorecard._deposits` (scorecard.py:144-150).
  - `_deposits` is the per-unit deposit on **sale** mails, i.e. deposits that were refunded. See `posting.py:255-257`.
  - Addon duplicate: `addon/GoldIntel/Selling.lua:150-156`.
  - Scorecard returns: `flipping/scorecard.py:195-196` (`− dep_frac`).
- **Current formula:** floor = ceil((cost + deposit)/(1 − cut)); scorecard return −= deposit/entry.
- **Expected formula:**
  - If it sells, the deposit is refunded, so break-even is ceil(cost/(1 − cut)).
  - If deposits lost to expiries are meant to be recovered, add them un-grossed: ceil(cost/(1−cut)) + expected deposit loss. The expected cost is expiry.py `DepositRisk.assess`.
- **Example input:** cost 1,000c, deposit 60c, cut 5%.
- **Current output:** 1,116c.
- **Expected output:** 1,053c (or 1,113c if a lost deposit is intended) (`t08.out` C).
- **Financial impact:**
  - The addon holds items it could sell profitably ("cheapest is under your buy cost + fees: hold").
  - The Scorecard understates realised returns by the deposit share on every signal.
  - Small per item; systematic.
- **Reproduction:** `work/engine/t08_misc.py` (C).
- **Suggested fix:** leave the refunded deposit out of the cost floor and the scorecard return, or replace it with the expected deposit cost from `DepositRisk`.

### ENG-008 — A volatility of exactly 0.0 is treated as unknown
- **Severity:** Low · **Classification:** CONFIRMED (reproduction run).
- **Location:** `core/goldintel/flipping/engine.py:269` (`(a.volatility_30d or 1) < 0.3`); `crafting/ranking.py:130` (`r.volatility or 0.5`).
- **Current formula:** 0.0 → 1 (STOCKPILE blocked); 0.0 → 0.5 (ranking).
- **Expected formula:** `1 if v is None else v` and `0.5 if v is None else v`.
- **Example input:** 20 days of history, mv 150, median 200, volatility 0.0.
- **Current output:** signal WATCH (0.01 gives STOCKPILE); the ranking stability term is 0.5 (0.01 gives 0.99) (`t03.out` c).
- **Expected output:** STOCKPILE; 1.0.
- **Financial impact:** the most stable items (vendor-pegged or flat-priced) lose their stability bonus, and never get the stockpile signal.
- **Reproduction:** `work/engine/t03_flips.py` (c).
- **Suggested fix:** use `is None` checks.

### ENG-009 — Capital allocation prices a partial lot at the lot's average unit cost
- **Severity:** Low (conservative) · **Classification:** CONFIRMED (reproduction run).
- **Location:** `core/goldintel/flipping/engine.py:321-326`.
- **Current formula:** units = budget // (lot cost / lot units); cost = avg·units; profit pro-rata.
- **Expected formula:** walk the lot cheapest first (as `_take_cheapest` and crossah `tiers` do); cost and profit from the units actually taken.
- **Example input:** lot of 50 units at 50c + 50 at 150c (average 100c); per-item budget 2,500c.
- **Current output:** 25 units for 2,500c (`t03.out`).
- **Expected output:** 50 units for 2,500c. The cheapest units also carry the most profit.
- **Financial impact:** the Capital plan under-allocates and understates profit. It does not overspend.
- **Reproduction:** `work/engine/t03_flips.py` (allocate).
- **Suggested fix:** carry the per-tier listings (as `CrossFlip.tiers` does) and allocate tier by tier.

### ENG-010 — Lifecycle `sales_est` can exceed the "upper bound" `sales_hi`
- **Severity:** Low · **Classification:** CONFIRMED (synthetic reproduction).
  - Not observed in the DB copy: 0 of 620,648 `demand2_daily` rows. The never-seen estimate only applies to pairs ≤3 h apart, and the copy's pairs are further apart.
- **Location:** `core/goldintel/market/lifecycle.py:175-192`. `est += invisible`, but `sales_hi = partial + early + amb_units` leaves the never-seen units out. Byte-identical in `data-repo/lifecycle.py`.
- **Current formula:** sales_hi = partial + early + ambiguous.
- **Expected formula:** sales_hi ≥ sales_est. Add the invisible estimate (or its cap) to sales_hi, or stop calling sales_hi an upper bound.
- **Example input:** one listing (10, LONG) gone and one new listing (10) between snapshots 1 h apart.
- **Current output:** sales_est 11.7, sales_hi 10 (`t08.out` D).
- **Expected output:** sales_hi ≥ 11.7.
- **Financial impact:** `turnover_per_day` (demand.py:389) can read below `units_per_day`, and the `hi80` widening (demand.py:366-368) uses an understated hi rate. These are display and range effects.
- **Reproduction:** `work/engine/t08_misc.py` (D).
- **Suggested fix:** include `invisible` in `sales_hi` (both copies).

### ENG-011 — Prior-only demand is reported as "low" demand of 0.7/day, outside its own 80% range
- **Severity:** Low · **Classification:** CONFIRMED (reproduction run).
- **Location:**
  - `core/goldintel/market/demand.py:315-335`: the prior a = b = 0.1 means about 1 buy a day.
  - `:355-397`: mean = s·a/b; the range comes from Gamma quantiles with shape a ≪ 1.
  - `:405` (`level`).
  - `market/expiry.py:300` (sell_through uses `units_per_day`).
- **Current formula:** with no sales seen in 1 h of pairs, mean = 0.1/(0.1 + 1/24) = 0.7/day. lo80 = 0 and hi80 = 1.9 (fresh), falling to 0.0 at 13 days. level = "low".
- **Expected formula:** an item with zero observed sales should report "none seen", or at least a mean inside [lo80, hi80]. Sell-through should not rest on a prior-only rate.
- **Example input:** one pair, 1 h, zero sales; row 0, 7 or 13 days old.
- **Current output:** 0.7/day, lo 0.0, hi 1.9 / 0.5 / 0.0, level "low" (`t08.out` G).
- **Expected output:** level "none seen"; units_per_day ≤ hi80.
- **Financial impact:**
  - Flips are protected: they gate on `sizing` = lo80 = 0.
  - But the crafting and cross-AH sell-through "middle estimate" (expiry.py:300) and the demand marker treat a never-sold item as selling 0.7/day. Expected profit stays above the "all unsold" value.
- **Reproduction:** `work/engine/t08_misc.py` (G); `t05_gamma.py`.
- **Suggested fix:** report a "prior only" label when Σ sales_est = 0, and use the posterior median or lo80 for expectations when shape < 1.

### ENG-012 — Even-split median conventions differ (lower weighted median vs averaged daily median)
- **Severity:** Info · **Classification:** CONFIRMED (reproduction run).
- **Location:**
  - `market/stats.py:25-43`: the lower median ([10, 20] → 10).
  - `market/history.py:196, 240`: `statistics.median` averages, then `round()` (banker's: 101.5 → 102, 102.5 → 102).
- **Impact:** a snapshot median can sit up to half a price gap below the conventional median. The daily median rounds half to even. Copper-level only.
- **Reproduction:** `t01.out`, `t02.out`.
- **Suggested fix:** pick one convention (interpolated median, round half up) and document it.

### ENG-013 — `gamma_quantile` is inaccurate for tiny shapes at low p
- **Severity:** Info · **Classification:** CONFIRMED (reproduction run).
- **Location:** `market/demand.py:209-250`. The bracket expansion floors at `hi = 1` and bisection stops at 1e-12, so it returns about 4.5e-13 where P = 0.97 instead of 0.1. `_gamma_quantile_bisect` has the same limit, so the test that compares the two can't catch it.
- **Impact:** lo80 is about 0 either way. No financial effect.
- **Reproduction:** `t05.out`.
- **Suggested fix:** for a < 1 use the closed-form small-x start (already computed) and accept it when P is within tolerance; test against the CDF, not the bisection.

### ENG-014 — `crafting/leveling.plan` is dead and picks the worst recipe on a zero-cost tie
- **Severity:** Info · **Classification:** CONFIRMED (reproduction run).
- **Location:** `crafting/leveling.py:83-95`. The strict `<` keeps the first of the tied recipes. The app only uses `SkillBands` from this module; `levelguide.route` breaks ties on crafts.
- **Impact:** none in the app. A caller would get 51 crafts (204 materials) for one point (`t08.out` E).
- **Suggested fix:** remove `plan()` or make it tie-break on expected crafts.

### ENG-015 — The configured deposit formula is unreachable and has no house dimension
- **Severity:** Info · **Classification:** CONFIRMED (code analysis). No `DepositRule(` and no `deposit_rule=` exists anywhere (grep); `services.py:27 FEES = FeeModel()`.
- **Location:** `fees.py:47-61, 87-100`; `market/expiry.py:203-214`.
- **Impact:**
  - The documented "configured formula" fallback can never apply, so items without a learned or mail deposit always have "deposit excluded".
  - If it were enabled, `rate_by_duration_h` has no faction vs neutral rate. In Classic, deposits differ by house; on Forever that is UNVERIFIED.
- **Suggested fix:** either expose the setting with a per-house rate, or remove the dead path and its docs.

### ENG-016 — "Undercut" on My auctions can be your own cheaper listing (POTENTIAL, near the known in-flight issue)
- **Severity:** Info / Low · **Classification:** POTENTIAL (code analysis; not run).
- **Location:** `core/goldintel/services.py:587-593`. `cheapest = a.current_min` comes from the house scan, which includes your own auctions; `undercut = cheapest < unit`.
- **Impact:** with two of your auctions of the same item at different prices, the dearer one is flagged "undercut" by your own listing, and the addon may suggest cancel/repost.
- **KNOWN-IN-FLIGHT, not re-reported:** the owned-auction unit price divided by quantity twice (in the app) and the doubled rows.
- **Suggested fix:** exclude your own auction ids (`bz:<auction_id>`) when computing the cheapest competitor.
- **Modelling note (watch.py:232-245, no defect ID):** the dip z-score divides a *level* deviation from the EWMA by the MAD of *daily returns*. For a trending or random-walk price this overstates |z|, so more "dips" are flagged.

### ENG-017 — STILL-OPEN audit2 ENG-016: no outlier screening below 3 listings
- **Severity:** Low · **Classification:** CONFIRMED (reproduction run + real-data prevalence).
- **Location:** `market/stats.py:55-56`.
- **Current output:** 1c×1 + 100000c×20 → market value 75,000. With a third listing, the 1c is excluded and mv = 100,000 (`t01.out`).
- **DB copy:** 34,106 items in the latest full scans have exactly two listing rows. 394 of them have one listing ≥10× below the other (`t06.out`, examples included).
- **Expected:** apply the 10× rule with 2 listings, or fall back to the median (audit2 fix).
- **Impact:** a wrong current market value for thin items. Lone-high is guarded, lone-low is not: the buy side quotes a 75%-blended price nobody can buy at.
- **Reproduction:** `t01_stats_fees.py`, `t06_realdata_stats.py`.

### ENG-018 — STILL-OPEN audit2 ENG-024: the cross-AH sell price is the raw minimum, including an excluded low outlier
- **Severity:** Low · **Classification:** CONFIRMED (code + real-data prevalence).
- **Location:** `flipping/crossah.py:119-125` (`sell.current_min` = `SnapshotStats.min_unit`, stats.py:122, taken before outlier removal).
- **DB copy:** 135 live items whose raw minimum is an excluded low outlier at ≤1/10 of their market value (`t06.out`).
- **Impact:** conservative. A junk 1c listing at the destination kills a real flip (sell = 1c). The same raw min feeds `tracker.py:153 cheapest_now` and the in-game "min".
- **Suggested fix:** use the minimum of the *kept* listings for "the price you must match".

---

## 3. In-client checks needed (UNVERIFIED items this register depends on)
- C-01 duration codes → hours. ENG-006 depends on it (and so do the expiry and deposit models).
- Whether the deposit is refunded on a sale on Forever (fees.py:126 states it is unverified). ENG-003 and ENG-007 assume classic and modern behaviour: refunded, with the mail money = gross − cut + deposit. The addon `Mail.lua` reads `deposit` from `GetInboxInvoiceInfo`, which supports this.
- Deposit differences between the neutral and faction houses (ENG-015).
- `C_AuctionHouse` browse `minPrice` units for non-commodity items, used by the Sniper (Sniper.lua:100, `r.minPrice`).

## 4. Reproduction scripts (all run; outputs saved next to them)

| Script | Output | Covers |
|---|---|---|
| work/engine/t01_stats_fees.py | t01.out | F1-F5, F46-F50; ENG-012, ENG-017; addon/app cut parity |
| work/engine/t02_history_quote.py | t02.out | F11-F14; ENG-001 root cause; ENG-012 |
| work/engine/t03_flips.py | t03.out | ENG-001, ENG-002, ENG-008, ENG-009 |
| work/engine/t04_profit_expiry_math.py | t04.out | F29-F34, F51-F54, F78-F79, F28 (all ✓) |
| work/engine/t05_gamma.py | t05.out | ENG-011, ENG-013 |
| work/engine/t06_realdata_stats.py | t06.out | ENG-017, ENG-018 prevalence (DB copy) |
| work/engine/t07_rollup_check.py | t07.out | F10 (inconclusive: hub rows carry more snapshots than raw, by design) |
| work/engine/t08_misc.py | t08.out | ENG-003, ENG-005, ENG-006, ENG-007, ENG-010, ENG-011, ENG-014 |
| work/engine/t09_worth.py | t09.out | ENG-004 |

Note: the first import check (`python3 -c "import goldintel"`) ran before `PYTHONDONTWRITEBYTECODE` was set. It may have written `.pyc` files under `src/core/goldintel/__pycache__` (build artefacts only; no source changed). Every later run used `PYTHONDONTWRITEBYTECODE=1`, and pytest ran with `-p no:cacheprovider`.

## Appendix — per-file inspection register

| File | Status | Findings |
|---|---|---|
| core/goldintel/fees.py | inspected, tested (t01) | ENG-015 |
| core/goldintel/money.py | inspected, tested | — |
| market/stats.py | inspected, tested (t01, t06) | ENG-012, ENG-017, ENG-018 |
| market/history.py | inspected, tested (t02, t07) | ENG-001, ENG-012 |
| market/quote.py | inspected, tested (t02, t08) | ENG-001 |
| market/analysis.py | inspected | (ENG-001 consumer) |
| market/demand.py | inspected, tested (t05, t08) | ENG-011, ENG-013 |
| market/lifecycle.py + data-repo/lifecycle.py | inspected, diffed (identical), tested (t08) | ENG-010 |
| market/expiry.py | inspected, tested (t04) | — (✓) |
| market/calibration.py | inspected, tested (t08) | ENG-006 |
| market/deposits.py | inspected | — |
| market/durations.py | inspected | — |
| market/impact.py | inspected | — |
| market/disenchant.py | inspected | — |
| market/hours.py | partially (arithmetic lines and sampling) | — |
| market/watch.py | partially (dip/z-score and typical supply) | modelling note under ENG-016 |
| market/forecast.py, flow.py, shrinkage.py, history_match.py | partially (formula lines only) | — |
| crafting/profit.py | inspected, tested (t04) | — (✓) |
| crafting/valuation.py | inspected, tested (t08) | ENG-005 (HistoricalProvider use) |
| crafting/ranking.py | inspected | ENG-008 |
| crafting/safeguards.py | inspected | — |
| crafting/leveling.py | inspected, tested (t08) | ENG-014 |
| crafting/levelguide.py | inspected (route, choose_learnables) | — |
| crafting/plancredit.py, madecredit.py | inspected | — |
| crafting/shuffle.py | inspected | — |
| crafting/tracker.py | partially (cost basis, proceeds) | — |
| crafting/budget.py | excluded (time; covered by audit2 and existing tests test_craft_budget.py) | — |
| flipping/engine.py | inspected, tested (t03) | ENG-001, ENG-002, ENG-008, ENG-009 |
| flipping/crossah.py | inspected | ENG-018 |
| flipping/capital.py | inspected, tested (t04) | — (✓) |
| flipping/tracker.py | inspected, tested (t08) | — (✓) |
| flipping/scorecard.py | partially (returns, deposits, baseline) | ENG-007 |
| farming/engine.py | inspected | — |
| farming/realized.py | inspected, tested (t08) | ENG-003 |
| farming/route_value.py | inspected, tested (t08) | ENG-005 |
| ledger/ledger.py | inspected (categories, summary, auction-sale relabel) | — |
| gear/upgrades.py | partially (price, discount, per-gold) | — |
| posting.py | inspected, tested (t08) | ENG-007 |
| worth.py | inspected, tested (t09) | ENG-004 |
| services.py | partially (flips, crafting providers, item_houses, disenchant flips, shuffles, my-auctions valuation) | ENG-001 (consumer), ENG-016 |
| addon/GoldIntel/Data.lua | partially (cutRate, resale, verdict, disenchant, drops, ownedAuctionPrice) | parity ✓; KNOWN-IN-FLIGHT referenced |
| addon/GoldIntel/Deposits.lua | inspected | UNVERIFIED in-client items |
| addon/GoldIntel/Selling.lua | partially (sellPrice, costFloor, buyPlan) | ENG-007 |
| addon/GoldIntel/Sniper.lua, Tooltip.lua | partially (profit maths) | — |

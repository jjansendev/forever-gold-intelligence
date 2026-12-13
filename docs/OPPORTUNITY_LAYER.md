# The opportunity layer

**Question it answers.** "What is the best gold-making action I can take right now, given my market data,
capital, professions, inventory, time and risk tolerance?"

**What it is not.** A new engine. Flipping, Neutral ⇄ Faction, Crafting, Disenchanting, Vendor Flips, Swing and
Shuffles keep computing their own rows; the Opportunities board (`services/opportunities.py`) keeps reducing
them to cost, expected net profit, days, gold per day, confidence and a worst likely profit. The layer sits on
top of those rows and adds four things: one schema, hard eligibility gates, a score in gold, and computed stop
conditions. Every figure is an estimate; nothing here guarantees a profit.

## Architecture

```
strategy pages (unchanged)          services/opportunities.py                 goldintel/opportunity/ (pure)
  flips, cross_ah, crafting,   -->  build(): one board row per trade     -->  schema.py       from_board_row
  disenchant_finder,                 + the page's evidence (_ev, only          eligibility.py  check (gates)
  vendor_flips_both, swing,            when the layer is asked for)            score.py        score_row, explain
  shuffles                           apply_layer(): context + prefs            stops.py        compute
                                     best_actions(): top eligible rows         __init__.py     evaluate, resolve_prefs
```

* `goldintel/opportunity/` imports no service and reads no database. It takes board rows, the evidence each
  strategy page gave for its row, the player's context and the preferences. That keeps the import graph free
  of new cycles and makes every rule testable on synthetic rows.
* `services/opportunities.py` gathers what the package needs: the evidence (from the same upstream row the
  board row is built from), liquid gold (`flipping/capital.bankroll`: the latest gold snapshot of each
  character), which houses the characters reach (`Services.characters_at`), their levels, recipe
  requirements (the `recipe` table), the house cut (`fees.cut_rate`), the track record
  (`services/track_record.factors`) and the preferences (`repo.get_setting`).
* **No new tables.** Preferences are ordinary `user_setting` rows. The stored board (`opportunity_snapshot`)
  also keeps, under `_full`, every row with the layer's evidence and the crafts that need a recipe: the layer runs
  on that stored build when asked for (see "One build per refresh" below) and is cached by the API's response
  cache like the board.
* **The default board is untouched.** `build(svc, market_id)` with no new argument returns exactly what it
  returned before (`tests/test_opportunity_scenarios.py::test_default_board_output_is_unchanged` compares
  it with a golden file captured from the code before the layer existed). The stored snapshot, the in-game
  data file and the advisor's `get_opportunities` tool therefore see the same board as before.

## One build per refresh (0.25, perf pass 2)

The board and Best actions used to come from two builds: the board from the stored snapshot (served while under an
hour old), Best actions built at request time. When the two differed (new data in between, the hour boundary), board
rows Best actions never saw were marked "not checked". Now there is one build per house and refresh:

* `current_build(svc, market_id, now, store=True, force=False)` is the only place a board is built for serving.
  It returns the stored build while it is current (`stored_current`: the same `data_key`, under
  `STORE_MAX_AGE_MS` = 1 h, no live-window or 12 h limit of the house's newest scan crossed since the build) **and**
  built from the same inputs (`input_stamp`, `services/prebuilt.input_stamp`: your settings and the count / newest
  row of the tables your own data lives in), else builds once, stores it (one IMMEDIATE transaction; a current
  build another process stored meanwhile wins, so both processes serve the same build) and returns it. One build
  at a time per house in a process. A caller that never stores (Best actions, the advisor) keeps its build in the
  process, and the next storing caller stores that same build.
* The stored body is the plain board (exactly `build(svc, m)`: the golden board is unchanged), plus `built_at`,
  `data_key`, `build_id` (a digest of house, data key, input stamp and build time), `input_stamp` and `_full`.
  `load()` and every served board leave `_full` and `input_stamp` out.
* `board_for` (dashboard, in-game file, advisor), `best_actions` and `layered_board` (`GET /api/opportunities` with
  layer parameters) all read `current_build`; the layer runs on the build's own rows (`_from_build`, the same
  `_layer_tail` that `build(layer=True)` uses). Every payload carries the build's `build_id`, `data_key` and
  `built_at`, so the dashboard can see they are one build (`tests/test_prebuild.py::
  test_the_board_and_best_actions_always_share_one_build`, whichever is asked first).
* What is applied when served, never stored: your preferences, gold, characters and time model (the layer runs on
  every call); `conf_effective`, `conf_basis` and `stale` (freshen ages every row from the build to now); the
  `fresh` gate (the observation time against now). Before the layer runs on a kept build, each row's `conf` is set
  to its aged figure (`conf_effective`; `conf_basis.built` keeps the build's), so the confidence gate and the
  score's data quality use the confidence now, as a build now would. Example (synthetic sample, a build served 50
  minutes later): a craft built at confidence 0.731 is ranked at 0.654, score 520 copper a day, the same as a build
  at that moment (520); before this, Best actions was always built at request time. The worst likely profit (`p10`)
  keeps the build's figure (here 455c against 452c built now, at most an hour old).
* After new data the background pre-build (`workers/prebuild.py`, run by the cache warmer once the data settled)
  builds and stores it, so the first visit reads it.
* Compatibility: a board stored before 0.25 (no `_full`) is still served to readers that never store
  (`board_for(..., store=False)`) while current; the dashboard and the in-game file build a full one.

## Whole-house reads per house (perf pass 3)

A board build analyses every item of the house through Flipping, Crafting, Neutral ⇄ Faction and the other sources.
Those loops now read what they need per house in a few bulk statements (`market/prefetch.py` scopes: every distinct
observation time of every key since the start of yesterday, the newest snapshot's listings, 60 days of daily rows,
14 days of demand rows, the scan churn read once per full scan; `services/flips.busiest_keys`; `demand.rates_market`
in pages), instead of one query per item. A scope lives for one call and reads the data as it is then: nothing is
kept between builds, so a build after new data never sees old rows. The board's rows, numbers and order are
unchanged (`tests/test_house_context_equivalence.py`; the golden board is unchanged). On the real-data copy a fresh
board build (`/api/opportunities?fresh=1`, house-113, 5,947 keys) went from 7,277 to about 600 SQL statements; its
time is now mostly Python work (docs/audits/PERFORMANCE_FINDINGS.md §7).

## The schema (`opportunity/schema.py`)

One `Opportunity` per board row, returned on the row as `opp`:

| Field | Meaning | Source |
|---|---|---|
| `strategy`, `label`, `id` | flip, cross, craft, disenchant, vendor_ah, ah_vendor, swing, shuffle | board row |
| `items` | the item chain: buy → (make) → sell, with houses | board row + evidence |
| `buy_cost`, `capital_required` | copper tied up | board `cost` |
| `revenue_gross` | what buyers pay if every unit sells at the expected price | page (unit price × units) |
| `revenue_net` | cost + profit | board |
| `profit` | expected net profit (after cut, known deposits, impact, expected unsold units) | board `profit` |
| `roi`, `days`, `days_note` | return, days until the gold is back | board |
| `sale_likelihood` | expected share of the units that sell | the page's sell-through |
| `liquidity` | sales a day with the 80% range and its trust label | the page's demand estimate |
| `volatility`, `p10` | 30-day price swings; the worst likely profit | board (`worst_case`) |
| `age_s`, `observed_at`, `source`, `basis`, `flags` | data freshness | trust model fields of the row |
| `confidence`, `confidence_parts` | the row's confidence and its factors | `market/quote.score` parts |
| `inventory` | what must be held or bought first (crafts: the reagents) | page |
| `requirement` | profession, recipe, whether known, required level/skill | page + `recipe` table |
| `gold_per_hour`, `active_minutes` | ONLY with a time basis | `timing.active_minutes` from your own timed records (`docs/TIME_MODEL.md`); `calculation.time` has the steps and samples |
| `evidence`, `calculation` | where the numbers come from; the numbers as given | page + board |
| `action` | the one-line plan | board `plan` |
| `rank_reason` | why it is where it is | scoring pass |
| `stops` | the stop conditions | `opportunity/stops.py` |
| `unknown` | `{field: reason}` for every optional field that is None | adapter |

**Unknown is None plus a reason, never 0.** `Opportunity.validate()` (run by `to_dict()`) raises when an
optional field is None without an entry in `unknown`. Examples: a flip row carries a liquidity label but no
sales-a-day figure (`liquidity.units_per_day` is None, with `range_note`); the Disenchant page gives no
sell-through for the materials (`sale_likelihood: None`, reason given); a swing row's `prob_profit` is the
chance of a profit, not of a sale, so it is kept under `calculation` and not passed off as a sell-through;
`gold_per_hour` is None, with the time model's reason, on every row whose steps your records do not time.
`calculation.days_basis` (and the row's `days_basis`, layer only) says what the days rest on: `fixed_queue` /
`undercut_adjusted` (market/expiry.days_to_sell_detail; the board's own days go through it with no cheaper stock
and no undercut flow, the same numbers as before), `page` (the strategy page's own days), `horizon` (capped at
the page's horizon), `vendor`, `assumed` (1 day).

`from_board_row(row, ev, now)` has one adapter per board kind (`schema.ADAPTERS`). Nothing is recomputed.

## Eligibility (`opportunity/eligibility.py`): gates, not weights

Checked before scoring. Each gate passes, fails with a reason, or is **not applied** with a reason.

| Gate | Fails when | Not applied when |
|---|---|---|
| `profit` | expected profit ≤ 0 | never |
| `risk_adjusted` | the certainty equivalent (below) ≤ 0 at the user's risk setting | no worst likely figure |
| `capital` | cost > liquid gold | no gold snapshot and no `capital` given |
| `trade_share` | cost > `max_trade_share` × gold (says how many units would fit) | gold unknown |
| `access_buy`, `access_sell` | no character can trade at that house | no character recorded |
| `recipe` | craft whose recipe no character that can sell here knows | no per-character recipe data |
| `level` | required level above the highest character level at the house | the data has no required level, or levels unknown |
| `days` | days until the gold is back > `max_days` | never (a default exists) |
| `confidence` | confidence < `min_conf` | never |
| `fresh` | prices older than 12 h (`market/history.NEWEST_SCAN_MAX_MS`), or flagged `stale` | no observation time on the row |

A failing row is returned with `eligibility.reasons` and listed under the board's `ineligible`; it is never
scored into the ranking and never silently dropped. Craft rows with an unknown recipe go to `needs_recipe`
(with `score_if_learned`), apart from the board rows.

## The score (`opportunity/score.py`): gold, not points

```
EV    = expected net profit, exactly as the board has it
CE    = EV − λ × (EV − P10)                 certainty equivalent
Score = CE / max(T, T_min) × q
```

* **λ** is the risk aversion: `bold` 0.25, `balanced` 0.5 (default), `cautious` 1.0. Cautious ranks on the
  worst likely profit itself.
* **T** depends on the objective:
  * `gold_per_day` (default): days until the gold is back, floor 0.25 d (the board's `MIN_DAYS`). Score in
    copper a day.
  * `capital`: days × gold tied up / 1,000. Score in gold a day per 1,000 gold tied up; with λ = 0 and q = 1
    it is the board's `gpd_k`.
  * `time`: hours of the player's own time, **only when the row has them**: `timing.active_minutes`, measured
    from the player's own timed actions (`docs/TIME_MODEL.md`), floor 1 minute. Score in copper an hour. A row
    whose steps are not timed is unranked with the time model's reason (`no time model for this row: ...`), and
    `unranked_reasons` counts them.
* **q ≤ 1** is the data quality: the row's confidence × the share of its predictions the strategy delivered
  (`track_record.factors`, already capped at 1). A strategy without a track record is not scaled, and
  `score_parts.delivered_basis` says so.
* A CE ≤ 0 is not multiplied by q (a doubtful loss is not a smaller loss) and fails the `risk_adjusted` gate.

**Why there are no other weights.** Liquidity and competition already set the days and the expected unsold
units inside EV; volatility sets P10; freshness, sample size and history depth set the confidence. Adding
them again as weighted terms would count each twice, and the weights would be arbitrary. The only free
parameters are the user's two preferences (risk and objective).

**Displayed precision.** `score` is rounded to 2 significant figures: it is an estimate built from estimates.
`score_parts.raw` is the unrounded value used for sorting only.

**Breakdown.** `score_parts` carries every term: `ev`, `p10`, `lambda`, `risk_haircut`, `ce` (copper), `t`
with `t_unit` and `t_basis`, `conf`, `delivered`, `q`, `raw`, `score`, `unit`, and `unranked` (the reason when
a term is unknown). `opp.rank_reason` is one line naming the two terms that most set the row's place,
measured against the typical (median) ranked row. The score in it is in gold / silver / copper
(`money.format_copper`, 2 significant figures: "#1: 18s a day", "#1: 1g 20s an hour of your time"); the
capital objective's score is a ratio and stays a number.

**Opportunity cost.** `opportunity_cost.value` = the row's score less the best other ranked score that the
same gold could fund (an alternative that costs no more). Negative: that gold has a better use
(`alternative` names it). None with a reason when nothing else fits in that gold.

### Worked example (synthetic numbers from `core/tests/opportunity_fixture.py`)

A flip: buy 20 at 10s, relist at 15s; cost 2g, expected net profit 80s, back in 2 days, confidence 0.70, worst
likely profit 14s 3c (the board's `worst_case` with its 10% a day).

| Term | Balanced (λ 0.5) | Cautious (λ 1.0) |
|---|---|---|
| EV | 8,000c | 8,000c |
| risk haircut λ × (EV − P10) | 0.5 × 6,597 = 3,298c | 6,597c |
| CE | 4,702c | 1,403c |
| T | 2 days | 2 days |
| q | 0.70 (no track record yet) | 0.70 |
| Score | 4,702 / 2 × 0.70 = 1,646 → **1,600 copper a day** | 1,403 / 2 × 0.70 = 491 → **490** |

Beside it, a craft (3 a day, 36s profit, back in 1 day, confidence 0.65, steady price so P10 is 18s 56c)
scores (3,600 − 872) / 1 × 0.65 → **1,800**. By plain gold per day the flip leads (4,000 against 3,600); by
score the craft does, because less of it is at risk.

Bold against cautious (`test_bold_and_cautious_rank_a_risky_and_a_safe_trade_opposite_ways`): a lot expecting
4g with a worst likely of ~50s, and one expecting 60s with a worst likely of ~22s. Bold: 9,700 against 4,300
(the risky lot first). Cautious: 1,500 against 1,800 (the safe lot first). The expected profits never changed;
only the share of the downside that is taken off did.

## Stop conditions (`opportunity/stops.py`)

Computed from the row's own numbers; each is `{value, basis, ...}` or None with the reason in
`stops.unknown`.

| Stop | Formula | Unknown when |
|---|---|---|
| `max_buy` | (cost + profit) / units: the highest price per unit (per craft, per run) with EV ≥ 0 | no quantity |
| `min_sell` | (cost + known deposit loss) / (units for sale × share sold × (1 − cut)), cut from `fees.cut_rate` | several products (disenchant, shuffle); cut unknown |
| `expires` | observation time + 12 h (`NEWEST_SCAN_MAX_MS`); also the source's own limit (`STALE_AFTER_MS`) | no observation time |
| `queue` | sales a day × `max_days` − (units already cheaper + your units / your share): how many more undercutting units fit | no count of cheaper listings; vendor; swing; the page's days disagree with the simple queue model by more than 25% |

`min_sell` counts unsold units at nothing and leaves out a deposit that is not known (it says so in `notes`),
so the real minimum is at or above it. The deposit formula is not confirmed for Forever; only a learned
deposit is ever included.

## Preferences

Read with `repo.get_setting(key, None)`; an explicit argument wins over the setting, which wins over the
default. A bad stored value falls back to the default and is named in `prefs.notes`; a bad argument raises
`ValueError` (the API should answer 400).

| Key | Values | Default |
|---|---|---|
| `opp.risk` | `bold`, `balanced`, `cautious` | `balanced` |
| `opp.objective` | `gold_per_day`, `capital`, `time` | `gold_per_day` |
| `opp.max_trade_share` | number in (0, 1] | `0.25` |
| `opp.max_days` | number in (0, 365] | from the risk setting: bold 14, balanced 7, cautious 3 |
| `opp.min_conf` | number in [0, 1] | from the risk setting: bold 0.3, balanced 0.4, cautious 0.6 |

The risk setting's limits are those of the Flipping strategies of the same temper (`aggressive`, `balanced`,
`conservative` in `flipping/engine.STRATEGIES`); a test keeps them in step. Writing these keys is the
settings route's work (the generic `user_setting` write); this layer only reads them.

## Python API

```python
from goldintel.services import opportunities as opp

opp.build(svc, market_id)                                   # the board, exactly as before
opp.build(svc, market_id, objective=None, risk=None, capital=None, rank="gpd", eligible_only=False,
          max_trade_share=None, max_days=None, min_conf=None, layer=None)
opp.best_actions(svc, market_id, n=5, **prefs)              # objective, risk, capital, max_trade_share, ...
opp.current_build(svc, market_id, now=None, store=True, force=False)   # the house's one build (see above)
opp.board_for(svc, market_id, now=None, store=True, force=False)       # its plain board, freshened (served)
opp.layered_board(svc, market_id, rank="gpd", eligible_only=False, now=None, **prefs)  # the layer on that build
opp.preferences(repo, **given)                              # the preferences in force, with their basis
```

Any optional argument (or `layer=True`) turns the layer on. Then each row gains `opp`, `eligibility`, `score`,
`score_parts`, `stops`, `opportunity_cost` (and `score_rank` when ranked), and the board gains `prefs`,
`capital` (`copper`, `basis`, `observed_at`, `per_trade_cap`), `ranked`, `unranked` (ids), `ineligible`
(`id, kind, label, page, name, cost, profit, failed, reasons`), `unranked_reasons` (`[{reason, n}]`, most
first), `needs_recipe` (full rows), `score_unit`, `time_model` (the measured seconds per action, their samples
and bases), `layer_notes`, `rank`. Rows also gain `days_basis`. No existing key changes value. `rank="gpd"` keeps the board's order; `rank="score"` puts ranked rows
first (best first), then unranked, then ineligible. `eligible_only=True` leaves ineligible rows out of `rows`
(they stay in `ineligible`).

`best_actions` returns `actions` (the top n ranked rows, each with `funding`: whether it still fits the known
gold after the actions above it), `eligible`, `unranked`, `unranked_reasons`, `ineligible`, `needs_recipe`, `prefs`, `capital`,
`score_unit`, `empty_reason` (why there is no action, when there is none), `notes`, and the build it ranked:
`build_id`, `data_key`, `built_at`, `from_store`.

## HTTP API

`GET /api/opportunities`: optional query parameters. Without any of them: the board of the current build
(`board_for`), `annotate_pooled`; `fresh=1` builds anew (`board_for(..., force=True)`) and Best actions follows that
build. With any of them: `layered_board` (the layer on the same build). Every answer carries `build_id`.

| Parameter | Values |
|---|---|
| `rank` | `gpd` (default), `score` |
| `objective` | `gold_per_day`, `capital`, `time` |
| `risk` | `bold`, `balanced`, `cautious` |
| `capital` | money (`250g`) or copper; overrides the gold snapshots |
| `eligible` | `1`: leave ineligible rows out of `rows` |
| `max_trade_share`, `max_days`, `min_conf` | numbers (see Preferences) |
| `layer` | `1`: add the layer with the stored preferences |

`GET /api/opportunities/best`: `market`, `n` (1-50, default 5) and the same preference parameters.

```python
# App.__init__ route table, next to /api/opportunities
r("GET", r"/api/opportunities/best", self.opportunities_best)

OPP_PREFS = ("rank", "objective", "risk", "capital", "eligible", "max_trade_share", "max_days", "min_conf", "layer")

def _opp_prefs(self, q) -> dict:
    """The opportunity layer's query parameters (docs/OPPORTUNITY_LAYER.md)."""
    from ..opportunity import score
    out = {"objective": choice(q.get("objective"), "objective", score.OBJECTIVES),
           "risk": choice(q.get("risk"), "risk", tuple(score.RISK)),
           "capital": as_money(q.get("capital"), "capital"),
           "max_trade_share": as_float(q.get("max_trade_share"), "max_trade_share", lo=0.0001, hi=1),
           "max_days": as_float(q.get("max_days"), "max_days", lo=0.01, hi=365),
           "min_conf": as_float(q.get("min_conf"), "min_conf", lo=0, hi=1)}
    return {k: v for k, v in out.items() if v is not None}

def opportunities(self, s, q, b):
    from ..services import opportunities as opp
    m = self.market(s, q, True)
    now = s.clock()
    if any(q.get(k) not in (None, "") for k in self.OPP_PREFS):            # the layer on the board's own build
        board = opp.layered_board(s, m, rank=choice(q.get("rank"), "rank", ("gpd", "score"), default="gpd"),
                                  eligible_only=q.get("eligible") == "1", now=now, **self._opp_prefs(q))
        return opp.annotate_pooled(s.repo, board, now)
    board = opp.board_for(s, m, now, force=q.get("fresh") == "1")
    return opp.annotate_pooled(s.repo, board, now)

def opportunities_best(self, s, q, b):
    """The best actions now (services/opportunities.best_actions): top eligible rows by score, explained."""
    from ..services import opportunities as opp
    return opp.best_actions(s, self.market(s, q, True), _int(q, "n", 5) or 5, **self._opp_prefs(q))
```

Also needed there: a case for the new route in `tests/test_routes_all.py`
(`("GET", "/api/opportunities/best", M, None, 200, lambda r, e: isinstance(r["actions"], list) and "prefs" in r)`),
`python3 tools/gen_api_docs.py` for `docs/API.md`, and the five `opp.*` keys in whatever allow-list the settings
route keeps. Both routes already match the response cache's `CACHEABLE` pattern (`opportunities(/|$)`), whose
key includes the query, and a settings write or new addon data (gold, characters) clears it.

## Dashboard integration (not made here)

* **Best action panel** (Trading Desk): `GET /api/opportunities/best?market=…&n=5`. Show `actions[0]` as the
  answer, with `opp.action`, `score` + `score_unit`, `opp.rank_reason`, confidence and data age. When
  `actions` is empty show `empty_reason`.
* **Score drill-down** (row click): a five-line table from `score_parts`: expected profit, minus risk
  haircut (λ and the worst likely profit), equals CE; divided by T (`t_basis`); times data quality
  (`conf` × `delivered`, with `delivered_basis`). Then `opportunity_cost`.
* **Stop conditions**: four lines from `stops` ("walk away if you would pay more than …", "… sell under …",
  "rescan after …", "… more units undercut you"); for a None stop show `stops.unknown[name]` in muted text.
* **Ineligible list**: a collapsed section "Not for you right now (N)" from `ineligible`, each row with its
  `reasons`; a second one "Needs a recipe (N)" from `needs_recipe` with `score_if_learned`.
* **Not applied gates**: when `capital.copper` is null show `capital.basis` once above the list (the capital
  gates were not checked), with a field to enter gold (the `capital` parameter).
* **Preferences**: two selects (risk, objective) and the share / days inputs, saved to the `opp.*` settings;
  show `prefs.notes` when a stored value was not valid.
* **Unknown fields**: render None as "unknown" with `opp.unknown[field]` as the tooltip, never as 0.
* Keep the existing sort (`gpd`) as the default; `rank=score` is an added sort option.
* **One build** (0.25): the board and Best actions carry the same `build_id` whenever both come from the same data.
  A board row Best actions did not list is then one it evaluated and left out (ineligible, unranked, or below the
  top n), never an unchecked row. Only when the ids differ (one of the two requests failed, or new data landed
  between them) say so once ("Best actions is from another build: refresh") instead of marking rows.

## Addon integration (evaluated, not made)

Today the in-game data file (`companion/datafile.opportunity_rows`) reads the stored board's first 30 rows in
gold-per-day order and the Home tab's session walks them. That path is unchanged by this work.

Options, in order of cost:

1. **Order and filter the exported rows by the layer** (app-side only): build with `rank="score",
   eligible_only=True` in `opportunity_rows` and add two compact keys, `sc` (score) and `wy` (rank reason).
   The addon then shows trades this character can actually do, best first. Caveat: the data file is written
   per house, not per character, and the layer's gold is the account total; a row that fits the account may
   not fit the character at the mailbox. The export must say so, or carry `cost` so the addon can compare
   with `GetMoney()` itself (read-only, no protected call).
2. **Stop conditions in game**: add `mb` (max buy) and `ms` (min sell) per row. The buy limit the addon
   already has (`b`) is the page's own limit, which is below `max_buy`; `ms` is new information at the
   moment of posting. Display only.
3. **Freshness**: export `expires` so the Home list greys out a row once the scan behind it is older than
   12 h, instead of acting on it.
4. **Best actions in game** (display only): per row `sc` (score), `wy` (rank reason, already in g/s/c), `am`
   (active minutes, or absent when unknown) and the board's `unranked_reasons` as one line ("N not ranked: ...").
   The data file is per house, so the time model's figures (per account) are the same for every character.

Constraints that stay as they are: no unattended auction-house action; every buy, post or cancel is one
hardware press by the player; the addon only displays and pre-fills. Nothing in the layer needs a protected
call. The size of the data file grows by roughly 40 bytes a row for option 1 and 2 together (30 rows a house).

## Known limits

* **Time model.** `objective="time"` ranks only rows whose every step your records time (`docs/TIME_MODEL.md`):
  flips, swings, crafts, disenchants, and Neutral ⇄ Faction once a trip is timed. Vendor flips and shuffles stay
  unranked (their press counts are not on the row). Without timed records nothing is ranked by time.
* **Whole-lot rows.** A row is the page's full quantity. When it exceeds the per-trade share the gate fails
  and says how many units would fit, but the profit is not rescaled (impact and price tiers are not linear):
  the strategy's page sizes a smaller lot.
* **P10 on a vendor sale.** `AH → vendor` rows get the board's default 10%-a-day worst case although a vendor
  price does not move. That is the board's existing figure, kept as is; it makes those rows score a little
  low under `cautious`.
* **Disenchant and shuffle rows** have no single sale price, sell-through or queue, so `min_sell`, `queue`
  and `sale_likelihood` are unknown for them, with reasons.
* **Flip rows** carry a liquidity label, not a sales rate; their queue headroom uses the rate implied by the
  page's own days to sell and the pages' default 25% share (stated in the stop's `note`).
* The stored build keeps the layer's evidence (`_full`), so the layer runs on it without building again. A change
  to a table outside `input_stamp`'s list, or an UPDATE that keeps a table's row count and newest row (a
  recalculated calibration without new data), is picked up at the next data change or within the hour
  (`STORE_MAX_AGE_MS`), as the stored board always was.

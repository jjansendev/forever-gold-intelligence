# External sales data (TradeSkillMaster, via Umbral Market and TSM's public files)

Opt-in, off by default. When you turn a source on, Gold Intel downloads TradeSkillMaster's **measured** sales figures
and uses them, labelled, beside its own inference. Code: `core/goldintel/sources/external_sales.py` (downloads),
`sources/external_read.py` (what the estimates read), `sources/external_sales_view.py` (item view, bias check),
`market/demand.py` (`EXTERNAL_*`, `_with_external`), `market/expiry.py` (`external_sale_rate`). Tests:
`core/tests/test_external_sales.py`.

## Why

Blizzard's auction API lists what is for sale, never what sold. Gold Intel infers "units sold a day" from listings
that disappear between hourly snapshots, and that cannot separate a sale from a cancel or an expiry: 69% of the
single-unit removals on a real house are ambiguous (docs/DEMAND_MODEL.md). TSM's figures come from the sales its
users' addons recorded, so they are sales, not removals. They are a **sample** (only TSM users, and only what their
addon saw), not a census of the market.

## Where market prices come from (`market.source`)

Set it with `python -m goldintel.cli market-source <blizzard|umbral|foreverah>`, then restart Gold Intel.

- **blizzard** (default): Gold Intel's own Blizzard snapshots, and the shared data repo.
- **umbral**: Umbral Market's hourly house summary. If Umbral stops delivering for 3 hours, Blizzard and the data
  repo resume as a fallback.
- **foreverah**: Forever AH (https://forever-ah.com/api/) only. Every house you follow, once an hour: its market list
  (about 15 requests per house, one a second, as its page asks) is the price snapshot, a three-level book modelled
  from its lowest, 10th-percentile and median prices and its unit and auction counts. Its deals and movers feed the
  Forever AH views. The past 62 days of **hourly** history are fetched per item (Forever AH has no whole-house
  history) for your watchlist, cart, the reagents and outputs of your known recipes, and the current top
  opportunities, at most once a day each, plus any item whose Forever AH tab you open. There is **no fallback**:
  when Forever AH stops delivering, prices show their age and Data health turns red with the reason. Sales speed
  keeps TradeSkillMaster's recorded sales relayed by Umbral Market. Credit: "Auction data from Forever AH ·
  Blizzard Battle.net API", in the app and in game.



| | Umbral Market (primary) | TSM public data (fallback) |
|---|---|---|
| What | TSM's figures per Blizzard **house**, republished by Umbral with permission to reuse | TSM's **region** file (`/forever/us/region/items.csv`, `/forever/eu/...`) |
| Setting | `external_sales.umbral` (off) | `external_sales.tsm` (off); `tsm.realm_slug` (empty = region only) |
| Requests | `GET /api/forever/v1/houses?region=us` (at most every 5 min, so a new scan is noticed within about 5 minutes), then `GET /items?region&set&faction` for each house you trade on as soon as the index says Umbral has newer data, but **at most once an hour per house** (the terms; a failed request still counts) | the region file at most **once a day**, with `If-None-Match` / `If-Modified-Since` when the server sent an ETag / Last-Modified; the realm file only when you set `tsm.realm_slug` (the Forever slug is not known; Gold Intel never tries slugs) |
| Fields stored | `sold_per_day` (house), `sale_rate` and `avg_sale` (TSM **region** values that Umbral carries), `mkt` as `market_value` (house) | `soldPerDay`, `saleRate`, `avgSalePrice`, `marketValue`, `historical` (all region) |
| Time | the house's `scanned` time from `/houses` (else `updated`); the items payload has none | `updatedAt` (one value per file) |
| Credit shown | "Data by Umbral Market" → https://umbralmarket.com/forever, and "Pricing data from TradeSkillMaster" → https://tradeskillmaster.com (the figures are TSM's) | "Pricing data from TradeSkillMaster" → https://tradeskillmaster.com |
| Terms (2026-12-11) | free incl. commercial; visible link wherever its data appears; item names link to its item page (`item_url`); a User-Agent naming the tool; one request per house an hour, whole-house calls; never sold or re-published as our own feed; 200 req/min/IP/endpoint, 429 with Retry-After | commercial use allowed; credit with a link where shown; no selling or bulk re-publishing; as-is, may stop at any time |

Every request sends `User-Agent: GoldIntel/<version> (+https://github.com/jjansendev/forever-gold-intelligence)`.
A 429 stops all requests to that source until its `Retry-After` has passed (at least a minute).

House matching: a market is matched to Umbral by **region and Blizzard house id** only: its Blizzard alias
(`market_alias` `us:house:113`, verified first) or a house market id (`forever.us.house-113`). Umbral's ruleset
letters (A PvP, B Normal, D RP, E RP-PvP, C no auctions) are used to build the request, never to guess which of your
markets a house is. A market without a known Blizzard house gets no per-house figures. Houses fetched: your
characters' houses; with no characters yet, the house markets with daily prices in the last 3 days.

## Field meanings and limits

- **sold_per_day**: units a day TSM users recorded selling, averaged over TSM's own window (TSM does not state the
  window in these files). A sample: sellers without TSM are missing, so on a house where few people use TSM it
  reads low; where one heavy TSM seller dominates an item it reflects that seller. Umbral's is per house; TSM's
  region file is a region figure (whether it is a per-realm average or a region total is not stated in the file:
  Gold Intel only compares it with a wide threshold, never uses it as a house's rate).
- **sale_rate**: share of TSM users' auctions of the item that sold (0..1). Region-wide, over all prices those
  users posted at, so it says nothing about your price position.
- **avg_sale**: average price per unit TSM users sold at (region). Stored and shown; not used in any calculation.
- **market_value / historical**: TSM's (or Umbral's, for `mkt`) price figures. Stored and shown; Gold Intel's own
  prices are not replaced.
- Variants: only base items are stored. Umbral rows with a suffix (`sfx`) and ids with several suffix-less rows that
  are not plainly the base item are skipped and counted; TSM ids written as item strings (with `:`) are skipped.
  Gold Intel never folds a variant into its base item (DATABASE.md conventions).
- Validation before anything is stored: the document's shape and the required fields / columns (by name, never by
  position), item ids positive integers, numbers finite and in range (`sale_rate` 0..1, copper 0..1e12,
  `sold_per_day` 0..1e7). A structural problem, or more than 10% bad rows, refuses the **whole** file; fewer bad
  rows are counted (`report.bad`, with examples) and the rest stored. Missing values stay `NULL`, never 0.

## Storage, retention, and where it never goes

Table `external_sales` (migration 22, STRICT): one row per source, scope (`house` / `region` / `realm`), area
(`us:house:113`, `us`, `us:realm:<slug>`), item and UTC day of the source's update; the newest download of a day
replaces the earlier one. Kept 35 days (like the other dailies) so trends and the bias check have history.
Download state: settings `xsales.state`, `xsales.failures` (last 20); the source's own attribution text:
`attribution.umbral` / `attribution.tsm`.

The figures **stay on your computer**. They are never uploaded to the shared-sales collector, never written to the
shared data repo, and never written to the in-game data file. `test_external_sales_never_reach_anything_published`
fails if the shared-sales upload, the data repo or the trust export starts reading the table.

The in-game data file is built **entirely with the figures off** (0.26.0 review H4): `companion/datafile.build` runs
inside `sources/external_read.own_only()`, a per-thread switch under which every source reads as off, so every
demand rate, days to sell, sell-through, "no demand evidence" (`th`) mark, ranking and Home-list row in the file
(intel `d` / `dl` / `dq`, deals `dd` / `sd`, crafting `d`, the cross rows, the Opportunities rows) is Gold Intel's
own inference. Results memoised while the figures were on are never reused inside the build: the services memo,
the Neutral ⇄ Faction memo, the item-analysis cache and the kept / stored builds (`services/prebuilt.input_stamp`,
`opportunities.current_build`, which also never stores the file's own-only board) carry the switch in their keys.
The guard is a behaviour test (`test_external_sales_review.py`): with figures stored and both sources on, the file
equals the file built with them off, also after the dashboard's lists were memoised with the figures on. The
in-game Home list therefore no longer reflects the external evidence even when the dashboard's board does.

## How the figures enter the numbers (only with a source on and `demand.external` not off)

`demand.external` defaults to on once a source is on (turning a source on is enough); set it to false to see the
figures without letting them change anything. With every source off, no request is made and **no number changes**
(the golden board and every demand test run with sources off).

Demand (`market/demand.py`, read time, before the shared-sales floor, churn and share layers). The rules below
are the 0.26.0 review's (H1-H3, M1, M6); a per-house figure is checked in this order:

1. Every estimate with a figure carries `external` `{figures: [{source, source_label, scope, sold_per_day,
   sale_rate, avg_sale, market_value, age_h, updated_at, field_scope}], credits: [{text, url}]}`. Figures older than
   3 days are not attached.
2. **A per-house figure under `EXTERNAL_ZERO` = 0.05 a day means "TSM users recorded no sales"**: evidence only. It
   is never the rate, never creates an estimate (an item with no own estimate stays unknown), and is never a prior
   (it would drag a measured estimate toward 0). The estimate keeps its own numbers and gets `external_zero` and the
   caveat `external_none_recorded`. Why 0.05: under one recorded sale in 20 days, and TSM's figure is a sample that
   misses every seller without TSM, so a near-zero says "too few TSM sellers", not "no demand". A missing (NULL)
   figure is no figure.
3. **Own range and figure 5x or more apart** (`EXTERNAL_DISAGREE`: the figure at or above 5x the own 80% high end, or
   at or below a fifth of its low end, a prior-only estimate's upper guide included): flagged, never overridden.
   The numbers stay Gold Intel's own; `external_house_check` {house_sold_per_day, own_range, ratio, side, text};
   caveat `external_disagrees`; row marker `demand_external` `flag_house`.
4. **Own estimate missing, prior-only (no sale seen), or with a sampling range ratio (q90/q10) above
   `EXTERNAL_SUBSTITUTE_RATIO` = 3:** the figure is the rate. `method` `external_house`, label **poor** (lower trust
   than anything Gold Intel measured), `units_per_day` = the figure, never below the sales Gold Intel saw for certain
   (`certain_per_day`); the 80% range is **assumed** 0.5x-2x the figure (`EXTERNAL_RANGE`; TSM publishes no range);
   sizing uses its low end; `prior_only` is cleared and the reason says what the own estimate was ("no sale seen in
   21 h of snapshots", "poor with a wide range (25.27x)", "missing"). The own numbers are kept in `before_external`;
   caveat `external_house`; `basis` "external: TSM via Umbral (house) ...". Why 3: past the 2.5 a "good" label
   allows, i.e. a range too wide to place the middle; a narrower range is measured evidence whatever label the
   snapshot spacing gave it (a week of 8-hourly snapshots is "poor" by spacing yet measures 48 a day within 42-55).
5. **Otherwise** (a measured estimate with a usable range, any label): a weak prior in the Gamma-Poisson filter worth
   `EXTERNAL_PRIOR_DAYS` = 0.25 day (6 h) of snapshot evidence at the external rate, added as of today.
   Why 0.25: it is half of the least coverage a rough label needs (12 h a week) and a sixth of a good one (36 h), so
   the prior can never carry as much weight as the evidence that earned the label; `external_use.weight` reports
   its actual share (about 5% for a week of hourly snapshots, about 30% for 14 hours). Label and method unchanged;
   caveat `external_prior`; old numbers in `before_external`. `range_ratio` stays the **own** sampling ratio (the
   blended one is `external_use.range_ratio`), so the `wide_range` caveat is judged on Gold Intel's own evidence and
   never removed by the prior. A prior-only estimate never gets the prior (rule 3 or 4 applies).
6. **Your own sales floor it (`own_floor`):** every estimate the figure changed (rules 4 and 5, and estimates created
   from a figure) is raised to your own sold units a day of the item at this house: `auction_mail` sales (kind
   `sale`, this market), over the estimate's window (the last 14 days), divided by the window's days (as the
   shared-sales floor counts). `units_per_day`, `lo80`, `sizing_per_day` (and `hi80` if needed) are never below it;
   `own_floor` {per_day, units, days, raised}; caveat `own_floor`. Never lowers anything; with every source off the
   mails are not read here (no number changes).
7. **Region figures** (TSM region file) never set a house's rate. They only flag an own estimate: `external_check`
   with the ratio own / region and `flag` when it is 5x or more either way; caveat `external_disagrees`; marker
   `flag`. A substituted (`external_house`) estimate is not checked: it is TSM's own per-house figure, and comparing
   it with TSM's region figure would only measure how the house differs from the region (M6). Whether the region
   `soldPerDay` is a region total or a per-realm average is not stated in TSM's file, so the 5x threshold may fire
   for every item of a multi-realm region; watch the flag rate (the share of estimates with `external_disagrees`)
   once the source is on.
8. The shared-sales floor (sales other Gold Intel users certainly made) is applied after this layer and raises any
   estimate below it; churn, share and calibration layers run as before.
9. `rates_market` (the impact model's fast ranking path) is unchanged: it ranks on Gold Intel's own inference.

Sell-through and expected deposit cost (`market/expiry.py`): the queue formula is used when you have fewer than 10
own auctions of the item with an outcome. With a source on, TSM's **region** `sale_rate` (TSM's own file first,
else the region value on Umbral's row):
- is attached next to a formula result as `p_external` (the formula's p does not change);
- becomes the chance to sell per listing (`p_source` / `source` `external_region`) only where demand is unknown,
  so no formula can run; sell-through over L listings is then 1 - (1 - sale_rate)^L.
Once your own auctions measure p (10+ outcomes), it is used and the external rate is ignored.

### Worked examples (synthetic, tests/test_external_sales.py)

| Item | Gold Intel own | Figure | With the source on |
|---|---|---|---|
| a week of hourly snapshots (good, range ratio 1.31) | 19.8 a day (17.2-22.6), sizing 17.2 | Umbral house 6.0 | 19.1 a day (16.6-21.8), sizing 16.6; prior weight 5.2% |
| 14 h of hourly snapshots, 10 seen (rough, ratio 2.44) | 14.8 a day (8.8-23.2), sizing 8.8 | Umbral house 2.0 | 10.9 a day (6.6-17.0), sizing 6.6; prior weight 30.1%; range ratio stays 2.44 |
| a week of snapshots 8 h apart (poor by spacing, ratio 1.28) | 48.2 a day (42.5-54.6), sizing 42.5 | Umbral house 40.0 | 47.4 a day (42.0-53.4), sizing 42.0; prior weight 9.8% (before 0.26.0 review: replaced by the figure) |
| the same | 48.2 a day (42.5-54.6) | Umbral house 2.0 | unchanged; `external_disagrees` (figure 21x below the own low end), marker `flag_house` (before: 2.0 a day) |
| 2 h of snapshots (poor, ratio 25.3) | 4.0 a day (0.6-21.1), sizing 0.6 | Umbral house 3.0 | 3.0 a day (assumed 1.5-6.0), sizing 1.5, `external_house` |
| the same, you sold 70 at this house in the last 7 days | 4.0 a day (0.6-21.1) | Umbral house 3.0 | 5.0 a day (5.0-6.0), sizing 5.0: floored at your own 70 / 14 days (`own_floor`; before: 3.0, sizing 1.5) |
| the same | 4.0 a day (0.6-21.1) | Umbral house 0.0 | unchanged; caveat `external_none_recorded` (before: 0.0 a day, range 0-0) |
| 21 h of hourly snapshots, no sale (prior-only, upper guide 0.3) | no sale seen (0.0-0.3) | Umbral house 12.0 | unchanged, still prior-only; `external_disagrees`, `flag_house` (before: 3.6 a day (1.3-6.3) still marked prior-only) |
| the same | no sale seen (0.0-0.3) | Umbral house 0.6 | 0.6 a day (assumed 0.3-1.2), `external_house`, prior-only cleared, "no sale seen in 21 h" in the reason |
| no snapshot pair | none | Umbral house 2.0 | 2.0 a day (assumed 1.0-4.0), `external_house`, poor |
| no snapshot pair | none | Umbral house 0.0 | none (unknown; before: 0.0 a day, sell-through 0) |
| good, 39.7 a day | 39.7 (36.0-43.7) | TSM region 4.0 | unchanged; flagged 9.9x the region figure |
| demand unknown | p not estimated | TSM region sale rate 0.5 | p 0.5 per listing (`external_region`); 87.5% sells over 3 listings |

## The bias check (`GET /api/external-sales/check?market=`)

Per house: Gold Intel's **own** estimate (external off) against TSM's per-house sold per day. Two views (0.26.0
review M5; `ratio_basis` in the payload says which is which):

- `stats`: own / external across items where both are above 0 (items with no own sale seen, a TSM figure under
  0.05 a day, a 0 own rate, or variants are left out and counted in `skipped`);
- `stats_smoothed`: (own + 0.1) / (external + 0.1) across every item with an own estimate, zeros included (no sale
  seen counts as 0). Leaving the zeros out biased the median down: an item Gold Intel sees selling that TSM users
  never recorded is a very large ratio. The zero cases are also counted: `zeros` {gi_pos_tsm_zero, both_zero,
  gi_zero_tsm_pos}.

Each reports, overall and per trust label, the median ratio, its 25-75% band, the share of items over 2x and under
0.5x and n (`stats` also the Spearman rank correlation); the verdict rests on `stats_smoothed` and only from 30
items.

Reading it: a median well above 1 means the removal inference reads more "sales" than TSM users record (cancels and
relists counted as sales, or TSM's sample missing non-TSM sellers); well below 1 means it misses sales (bought between
snapshots). Spearman near 1 means both order items alike, so rankings are usable even when the level is off. TSM's
figure is a sample, not the truth: a gap is a question about both numbers. The check has not been run on real data
(this build was made without network access to either source); run it once both are on.

## Turning it on

Settings → Sync & sharing → External sales data (TSM): tick "Umbral Market: TSM sales per house, hourly" and/or
"TradeSkillMaster: region sales, daily". The same card has the TSM realm slug field and, once a source is on, "Use as
demand evidence" (`demand.external`); Settings → Data's "Data sources" card points there. Downloads start within a minute on
the background worker (never in a page request, never on the import thread) and repeat hourly (Umbral) / daily
(TSM). `GOLDINTEL_EXTERNAL_SALES=0` in settings.env stops the worker altogether. API: `POST /api/settings`
`{"external_sales.umbral": true}`, `{"external_sales.tsm": true}`, `{"tsm.realm_slug": "<slug>"}`,
`{"demand.external": false}`. Status: `GET /api/external-sales/status`; Data health shows the `external_sales` block
(off / healthy / degraded / failing with reasons), apart from the data repo's own status.

## Where the credit shows (and the "ext" mark)

The provider terms need a visible credit wherever their figures appear. Every list payload whose rows show a demand
rate marks a row whose rate TSM's figures shaped (market/demand.py `external_kind` / `external_keys`), with two keys
added only then (with the sources off no payload gains a key; the golden board is byte-equal):

- `demand_method`: the estimate's method (`external_house`, or `lifecycle_v2` for a blended or flagged own estimate);
- `demand_external`: `house` (TSM's per-house figure IS the rate), `prior` (blended in as the weak prior),
  `flag_house` (Gold Intel's own number, 5x+ away from TSM's per-house figure) or `flag` (Gold Intel's own number,
  5x+ away from TSM's region figure). A "TSM users recorded no sales" caveat changes no number and sets no marker.

and, once at the payload's top level, `credits` [{text, url}] (Umbral's figures are TSM's: both credits for `house` /
`prior` / `flag_house`; "Pricing data from TradeSkillMaster" for `flag`). The kind-to-credit table is
`sources/external_read.KIND_SOURCE`. For pages whose payload cannot carry credits, `GET /api/external-sales/status`
serves the keyed table `credits` `{umbral: {text, url}, tsm: {text, url}}` (both providers, whatever is on; the list
of the sources that are on is `credits_enabled`, which Data health's `external_sales.credits` shows) and
`credits_table` `{sources: {...}, by_kind: {house: [...], prior: [...], flag_house: [...], flag: [...]}}`. The dashboard shows a small "ext" mark beside such a rate
(its meaning in the tooltip and the accessible name) and the credits once per page or table as visible links.

| Payload | Rows marked | Credits |
|---|---|---|
| `/api/crafting` (and its budget plan lines) | `all` and the named lists | top level |
| `/api/crafting/catalog` | `can_craft.rows`, `needs_recipe.rows` | top level, for the page's rows |
| `/api/crafting/cooldowns` | `rows` | top level |
| `/api/signals/gaps`, `/shortage`, `/dips`, `/demand-jumps` | `items` (and `unconfirmed`, `declining`) | top level |
| `/api/cross-ah` | each `sell_demand` / `buy_demand` marker, which also carries `external_use`, `before_external`, `external_check` and the caveat codes | top level |
| `/api/vendor-flips` | `vendor_to_ah` | top level |
| `/api/opportunities`, `/api/opportunities/best` | board rows from an external page row (cross, craft, vendor) | top level |
| `/api/alts` | `idle_stock` / `mats_to_alt` rows, `wrong_house` rows' `demand` | top level |
| `/api/items/<key>/signals` | `demand` | `demand.external.credits` |
| `/api/item-tip/<key>` | the item | top level |
| `/api/items` (search) | rows | none in the payload (a bare list, kept for its callers): the page takes the texts from `/api/external-sales/status` `credits` (keyed) for the rows' kinds |
| `/api/items/<key>` | "At every house" rows (`houses`) and the item's own estimate | top level, when one of them is external |
| `/api/swing` | `opportunities` | top level |
| content events: `/api/events/<id>/plan` (one-off and recurring) and `/api/events/<id>/playbook` | `items` | top level |
| `/api/guides/check` | `items` (and its `vendor_flips.vendor_to_ah`) | top level |
| `/api/inventory-health` | `items` (`sizing_per_day`) | top level |
| `/api/shuffles` | each `sells[]` line and every AH sell / buy node of `route` | top level |
| `/api/item-sales` (My sales, "estimated sales here") | the payload itself (`demand_external`, `demand_method`) | top level |
| advisor tool results | any row or `demand` with `demand_external` | `credits` plus `external_note` ("figures from TradeSkillMaster via Umbral Market; credit them if quoted") |
| advisor answers (`POST /api/advisor/ask` and its stream's result) | the answer | top level `credits` [{text, url}]: every credit of the tool results that carried figures, rule-based and model answers alike; payload, not model text, so the grounding repair never removes it; also kept with the stored message (`credits` in its meta) |

The bias check's `largest_gaps` rows carry the item's `name` (None when unknown), and the item view's `own_estimate` /
`estimate_in_use` briefs carry their `caveats` ({code, text}) and `demand_external`. Session plan, briefing and missed
deals show no demand rate (gold a day and days only) and are unchanged.

## Limits

- Both hosts were unreachable from the build machine; parsing is tested on TSM's real sample rows and synthetic Umbral
  payloads in the documented shape. A real field Umbral sends differently (for example `sfx` for plain items) shows up
  as skipped or bad rows in `xsales.state`.
- TSM's averaging window and whether the region `soldPerDay` is per realm or total are not documented in the files;
  the region flag rate should be watched (rule 7).
- The 0.05 a day "no recorded sales" threshold, the range ratio 3 for substitution and the own-sales floor over the
  14-day window are stated choices, not fits.
- Downloads make one attempt per request (`retries=0`, 0.26.0 review M4): a 429 sets `blocked_until` (at least a
  minute, or `Retry-After`), any failure is recorded, and the worker's hourly cadence is the retry, so a house is
  never asked twice within an hour.
- An import drops results memoised in this process and the API's page cache through the `workers.MEMO_CHANGED` /
  `workers.CACHE_CHANGED` registries (H7/M3); a page built from the old figures is not served after an import.
- The 0.5x-2x range of a substituted estimate and the 6 h prior weight are stated assumptions, not fits; the bias
  check is how to revisit them.

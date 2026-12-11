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

## Sources

| | Umbral Market (primary) | TSM public data (fallback) |
|---|---|---|
| What | TSM's figures per Blizzard **house**, republished by Umbral with permission to reuse | TSM's **region** file (`/forever/us/region/items.csv`, `/forever/eu/...`) |
| Setting | `external_sales.umbral` (off) | `external_sales.tsm` (off); `tsm.realm_slug` (empty = region only) |
| Requests | `GET /api/forever/v1/houses?region=us` (at most every 10 min), then `GET /items?region&set&faction` for each house you trade on, **at most once an hour per house**, and only when the index says Umbral has newer data | the region file at most **once a day**, with `If-None-Match` / `If-Modified-Since` when the server sent an ETag / Last-Modified; the realm file only when you set `tsm.realm_slug` (the Forever slug is not known; Gold Intel never tries slugs) |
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
shared data repo, and never written to the in-game data file (`companion/datafile.py` asks for Gold Intel's own
estimates only, `external=False`). `test_external_sales_never_reach_anything_published` fails if any of those code
paths starts reading the table. The in-game Home list comes from the stored Opportunities board, which ranks with
the dashboard's estimates: with a source on, those rankings can reflect the external evidence, but no TSM or Umbral
figure is written to the file.

## How the figures enter the numbers (only with a source on and `demand.external` not off)

`demand.external` defaults to on once a source is on (turning a source on is enough); set it to false to see the
figures without letting them change anything. With every source off, no request is made and **no number changes**
(the golden board and every demand test run with sources off).

Demand (`market/demand.py`, read time, before the shared-sales floor, churn and share layers):

1. Every estimate with a figure carries `external` `{figures: [{source, source_label, scope, sold_per_day,
   sale_rate, avg_sale, market_value, age_h, updated_at, field_scope}], credits: [{text, url}]}`. Figures older than
   3 days are not attached.
2. **Own estimate missing or labelled poor, per-house figure present:** the figure is the rate. `method`
   `external_house`, label stays **poor** (lower trust than anything Gold Intel measured), `units_per_day` = the
   figure, never below the sales Gold Intel saw for certain (`certain_per_day`); the 80% range is **assumed**
   0.5x-2x the figure (`EXTERNAL_RANGE`; TSM publishes no range); sizing uses its low end. The own numbers are kept in
   `before_external`; caveat `external_house`; `basis` "external: TSM via Umbral (house) ...".
3. **Own estimate good or rough, per-house figure present:** a weak prior in the Gamma-Poisson filter worth
   `EXTERNAL_PRIOR_DAYS` = 0.25 day (6 h) of snapshot evidence at the external rate, added as of today.
   Why 0.25: it is half of the least coverage a rough label needs (12 h a week) and a sixth of a good one (36 h), so
   the prior can never carry as much weight as the evidence that earned the label; `external_use.weight` reports
   its actual share (about 5% for a week of hourly snapshots, about 30% for 14 hours). Label and method unchanged;
   caveat `external_prior`; old numbers in `before_external`.
4. **Region figures** (TSM region file) never set a house's rate. They only flag: `external_check` with the ratio
   own / region and `flag` when it is 5x or more either way (`EXTERNAL_DISAGREE`); caveat `external_disagrees`.
5. Your own measured sales stay authoritative: the shared-sales floor (sales other Gold Intel users certainly made)
   is applied after this layer and raises any estimate below it; churn, share and calibration layers run as before.
6. `rates_market` (the impact model's fast ranking path) is unchanged: it ranks on Gold Intel's own inference.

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
| a week of hourly snapshots (good) | 19.8 a day (17.2-22.6), sizing 17.2 | Umbral house 6.0 | 19.1 a day (16.6-21.8), sizing 16.6; prior weight 5.2% |
| 14 h of snapshots (rough) | 17.6 a day (11.2-26.8), sizing 11.2 | Umbral house 2.0 | 13.1 a day (8.4-19.8), sizing 8.4; prior weight 28.8% |
| 2 h of snapshots (poor) | 4.0 a day (0.6-21.1), sizing 0.6 | Umbral house 3.0 | 3.0 a day (assumed 1.5-6.0), sizing 1.5, `external_house` |
| no snapshot pair | none | Umbral house 2.0 | 2.0 a day (assumed 1.0-4.0), `external_house`, poor |
| good, 39.7 a day | 39.7 (36.0-43.7) | TSM region 4.0 | unchanged; flagged 9.9x the region figure |
| demand unknown | p not estimated | TSM region sale rate 0.5 | p 0.5 per listing (`external_region`); 87.5% sells over 3 listings |

## The bias check (`GET /api/external-sales/check?market=`)

Per house: Gold Intel's **own** estimate (external off) against TSM's per-house sold per day, across items that have
both (items with no own sale seen, a 0 on either side, or variants are left out and counted). It reports, overall and
per trust label, the median of own / external, its 25-75% band, the share of items over 2x and under 0.5x, the
Spearman rank correlation and n; a verdict only from 30 items.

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
- `demand_external`: `house` (TSM's per-house figure IS the rate), `prior` (blended in as the weak prior) or `flag`
  (Gold Intel's own number, 5x+ away from TSM's region figure).

and, once at the payload's top level, `credits` [{text, url}] (Umbral's figures are TSM's: both credits for `house` /
`prior`; "Pricing data from TradeSkillMaster" for `flag`). The dashboard shows a small "ext" mark beside such a rate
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
| `/api/items` (search), the item's other-houses rows | rows | none: the search answer is a bare list (no top level); the dashboard shows no rate from it |
| advisor tool results | any row or `demand` with `demand_external` | `credits` plus `external_note` ("figures from TradeSkillMaster via Umbral Market; credit them if quoted") |

The bias check's `largest_gaps` rows carry the item's `name` (None when unknown), and the item view's `own_estimate` /
`estimate_in_use` briefs carry their `caveats` ({code, text}) and `demand_external`. Session plan, briefing and missed
deals show no demand rate (gold a day and days only) and are unchanged.

## Limits

- Both hosts were unreachable from the build machine; parsing is tested on TSM's real sample rows and synthetic Umbral
  payloads in the documented shape. A real field Umbral sends differently (for example `sfx` for plain items) shows up
  as skipped or bad rows in `xsales.state`.
- TSM's averaging window and whether the region `soldPerDay` is per realm or total are not documented in the files.
- The 0.5x-2x range of a substituted estimate and the 6 h prior weight are stated assumptions, not fits; the bias
  check is how to revisit them.

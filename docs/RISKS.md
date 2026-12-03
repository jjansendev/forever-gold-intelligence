# Risks and open questions (updated 2026-11-29)

| ID | Risk | Status / mitigation |
|---|---|---|
| R1 | The Blizzard Forever auction API is undocumented and has already changed (trailing-slash behaviour) | Tolerant parser, per-row rejections, recorded-response tests. ⏳ live check N1 |
| R2 | The Blizzard house ID → ruleset/faction mapping is unknown (15 houses, identical across rulesets) | Houses are stored as **provisional** markets and never merged. ⏳ N2 |
| R3 | No licensed recipe dataset | **Resolved:** recipes come from the addon's `GetRecipeSchematic` capture (confirmed). ⏳ A3 |
| R4 | Deposit formula unpublished; minimum deposit 1s→1c (deferred to 2026-11-17) | Excluded by default with a stated assumption; observed (learned/mail) deposit supported; no configured formula (GB-144). ⏳ N6 |
| R5 | Secret values could block addon data | Diagnostics plus `issecretvalue` guards on every read; loot comes from bag deltas, not chat. ⏳ A7 |
| R6 | `ReplicateItems` throttle and buyout semantics on Forever | 15-minute self-throttle; whole-auction buyout divided by count. ⏳ A2 |
| R7 | 43% of auctioned items are missing from Forever static data | Fallback: addon item catalogue → Retail static API (flagged `unverified`) → data-quality issue |
| R8 | Demand not observable | Upper-bound estimate, labelled everywhere |
| R9 | Mainline `GetProfessions` lacks First Aid | `GetSkillLineInfo` fallback; diagnostics report availability. ⏳ A4 |
| R10 | auctionhouse.fyi terms not stated | Manual or limited reads only; check before scheduling. ⏳ N3 |
| R11 | api.wowgoldfarms.com has no API docs | Excluded |
| R12 | gold-forever/addon is all-rights-reserved | No code reused |
| R13 | The build environment has no WoW client or package network | Stdlib core; the addon's Lua tests run against a WoW API mock (`tools/luarun.py`, Lua 5.4 while the client is 5.1); in-client and live checks listed as release gates |
| R16 | Windows installers are not code-signed yet | Updates are checked against the published sha256; Authenticode verification is built in and turns on with the certificate thumbprint (`docs/WINDOWS.md`) |
| R14 | Non-English clients: profession and zone names | The importer warns on unknown profession names; neutral-AH detection needs localisation (A8) |
| R15 | The classic skill-up formula may not match Forever | Planner labels it; thresholds are never guessed |

## Modelling assumptions (GI-108)
The numbers the app shows rest on these assumptions. They are stated here so you can judge a recommendation; none
of them is checked by the app at the time it recommends, except where noted.

| ID | Assumption | Where | What it means for you |
|---|---|---|---|
| M1 | **Mean reversion.** A flip's resale price is the 30-day median of the cheapest asks; the engine assumes the price returns to it within the hold time. | `flipping/engine.py` (ENG-021) | A falling market (a patch, a new source of the item) can keep prices below the median for good. When the 14- or 30-day trend is below −15% the resale is today's market value instead of the median, and every row meets its strategy's minimum return after market impact, sell-through and deposits (TAB-APPB-001/002); a slower decline is not caught. Only the Scorecard (Flips → Scorecard) checks afterwards how often it held. |
| M2 | **Asks, not sales.** Every market value is computed from listings (what sellers ask), never from cleared prices; the 'left the AH' signal estimates sales from listings that disappeared between snapshots (cancellations look the same). | `market/stats.py`, `market/demand.py` | Demand is an upper bound (R8); a thin item's value can be one seller's opinion (labelled 'thin'). |
| M3 | **Divisible depth.** The cost to buy N units walks the cheapest listings unit by unit, as if every stack could be split. | `market/analysis.py`, `market/quote.py` (ENG-024) | Right for commodities; for non-commodity stacks you must buy the whole stack, so a large-stack depth cost is understated. |
| M4 | **Unknown quantity is 1.** A mail or listing without a readable quantity is imported as 1 unit. | `companion/importer.py` (ENG-022) | The unit cost of such a record is the whole amount. Rare: the addon sends a quantity on every current record. |
| M5 | **Overview 'Best crafting' ignores skill.** It ranks every recipe the app knows, not only those a character can craft at its current skill. | `services/overview.py` (ENG-023) | Open Crafting with a character selected for a skill-aware list. |
| M6 | **No bag-capacity or vendor-trip model** in farming routes: gold per hour assumes you never stop to empty bags. | `farming/` (ENG-024) | Long routes with many grey items are overstated. |
| M7 | **Exchangeable hours.** The hour-of-day test (best hour to post) compares hours as if they were interchangeable samples. | `market/hours.py` (ENG-024) | A weekly event that falls on one hour can look like a daily pattern. |
| M8 | **One forecast width.** The forecast's uncertainty band is calibrated on the 3-day backtest and applied to every horizon. | `market/forecast.py` (ENG-024) | The band of a 7-day forecast is narrower than its real error. |
| M9 | **Gear per-slot cap before the discount filter.** At most 15 rows per slot are picked before 'discount only' is applied. | `gear/upgrades.py` (ENG-024) | With the filter on, a slot can show fewer than 15 rows. |
| M10 | **Sub-copper prices.** Prices under 1c a unit are kept as fractions inside the app (GI-065), but the in-game data file and the game itself work in whole copper: the addon shows such an item at 1c. | `market/stats.py`, `companion/datafile.py` | An in-game post or quote of a very cheap item is rounded up to 1c a unit; the dashboard shows the fractional value. |
| M11 | **Commodity buyers take the cheapest unit first.** Lifecycle 'proven cancel' and the buy frontier assume it (UNVERIFIED on Forever). | `market/lifecycle.py` | Listed in the in-client checklist. |

Already handled (kept here for the record): the vendor-flip minimum return (GI-045), theoretical values labelled
(GI-013), quantities capped by demand (GI-046), a 1c junk listing no longer sets the cross-AH sell price (GB-060),
an Unknown-status stack is posted whole (GB-054).

## Answered by you
- Region/ruleset: **US PvP** (default ruleset `pvp`, ahfyi markets `forever.pvp.{alliance,horde}.us`).
- Third-party data: **OK** (Everloot attribution shown).
- Distribution: **personal use only** (localhost by default).
- Battle.net credentials: **not answered.** The client reads `BLIZZARD_CLIENT_ID/SECRET` when you have them.

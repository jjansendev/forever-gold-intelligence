# User guide

## Daily loop
1. Play with the addon enabled. At the AH, click **Start scan** at most once per 15 minutes. Open your profession windows after learning recipes.
2. Keep `goldintel watch` running, or import `GoldIntel.lua` from **Settings → Import data** after logging out.
3. Optionally run `sync-blizzard` hourly to get every house without visiting the AH.
4. Open the dashboard at `http://127.0.0.1:8765/`.

## Where the history comes from
Flipping, signals and trends compare today's prices with each item's own daily history. Strategies need 3–30 days of it, depending on the strategy. History comes from:
- **Your scans:** one data point per day you scan. This always wins for any day.
- **auctionhouse.fyi:** up to 7 days of daily history and the latest price, fetched automatically in the background for items seen in your markets (Settings shows progress). Their docs don't define their `low`/`last` fields; the app uses `last` and labels such days on item pages.
- **Blizzard API (optional credentials):** hourly snapshots of every house, which also enable demand estimates.

When a tool shows nothing, the Flipping page lists why (e.g. "needs 7+ days of history").

## Reading the numbers
- **Demand** is never observed directly. With Blizzard API data it counts listings removed early (sold or cancelled). Without it, it compares your full scans of the same house taken within 48 hours: listings that disappeared were sold, cancelled, expired or relisted. Both are upper bounds.
- **Current** prices exist only while data is fresh (Blizzard ≤ 2 h, addon or auctionhouse.fyi ≤ 6 h). Older prices show as **n/a**, never as stale numbers.
- **Market value** is the average of the cheapest 15% of units after removing abnormal listings. One 1-copper listing can't move it.
- **Confidence (0–1)** combines source, number of snapshots, market depth and age. Hover it for the formula.
- **Demand/day*** is an *estimate*. It counts listings that disappeared early between Blizzard snapshots, which includes cancellations, so treat it as an upper bound.
- **Observed vs estimated:** farming "coin looted" is observed. "Item value" and "net GPH" assume your loot sells at today's market value.
- **Profits are never guarantees.** Every profit row lists its assumptions. The main ones are the deposit (unknown for Forever, so excluded) and the sell-through rate.

## Sections
| Section | What to use it for |
|---|---|
| Overview | Account gold, net profit, best current farm, craft and flip, alerts, biggest movers |
| Auction House | Search items, then click through for history, listings, raw observations, signal, watch or alert |
| Market Intelligence | All BUY/SELL/HOLD/STOCKPILE/AVOID/WATCH signals with the rule behind each one; your watchlist and alerts |
| Flipping | Opportunities per strategy, filters for profit/ROI/risk/confidence, and the capital planner (reserve protected, 25% per-item cap) |
| Neutral ⇄ Faction | Items to buy at the Neutral house and sell at your faction house, or the reverse, after the 15%/5% cuts. Needs a recent scan of both houses; the buy side must be under 6 hours old. Quantities are capped at what the other house can absorb. Demand markers show how fast the item moves at the house you sell to (and buy from): high/medium/low/none seen/unknown, units per day (an upper bound) and days to sell your quantity; hover for how it was measured |
| Crafting Profits | Ranked crafts for current, 30-day or your own reagent costs; click a row for the full calculation |
| Profession Planner | Cheapest expected route to a target skill. Enter verified skill thresholds for recipes that lack them |
| Profession Shuffles | Multi-step chains you can actually run: buy on the AH or from a vendor, craft with recipes your characters know, disenchant (when one of them has Enchanting; Everloot's per-band disenchant averages), sell on the AH or to a vendor. Up to 4 steps; each row shows the route, professions needed, profit per run and per batch, what you end up selling, a demand marker (how many inputs per day the markets can absorb, the bottleneck product, and days to sell your batch; filterable), and every step's numbers on click |
| Farming Rankings | Zones ranked by your recorded sessions; per-session observed vs estimated GPH |
| Farming Routes | Pick a map, tick mobs and nodes, get a loop through their recorded spots. Positions come from Everloot (downloaded in the background, hourly, resumable) and from your own looting (addon 0.4.0+). Loop length in yards when the map size is known. Each mob/node shows what it drops and its value per kill/gather; a planned route shows the materials per loop, minutes per loop and an estimated gold per hour (enter speed and seconds per gather/kill), next to your own recorded sessions in that zone as a reality check. Filter by character (mob level ±3, editable) and to only mobs/nodes with drop data |
| Gold Ledger | Income, expenses, categories, balances per character, manual adjustments |
| Investment Portfolio | Positions you're holding, with live value (stale prices show no value) |
| Characters | Each character's gold, professions, recipes, inventory, 30-day net |
| Gold Guides | Gold-making guides from WoW Forever creators: a curated starter library (our own summaries, creator's gold/hour claims labelled as claims, exploit farms flagged) plus new videos from YouTube channels you follow (checked every few hours via their public feeds; optional YouTube API key adds a YouTube-wide search). **Check with my data** prices a guide's items in your market, links its zones to Farming Routes, compares claims with your recorded sessions, and for vendor-flip guides lists vendor items that beat your AH right now. Save, mark tried (with your real g/h), take notes, hide |
| AI Advisor | Ask questions; answers use only your data. Invented amounts trigger a rewrite, and suggestions that still rely on them are removed |
| Settings | Ruleset, imports, data sources and freshness, addon diagnostics, data-quality issues |

## Turning on the AI model
Set `GOLDINTEL_LLM_PROVIDER=anthropic` with `ANTHROPIC_API_KEY` (or `openai` with `OPENAI_API_KEY`), then restart `serve`. Without that, the advisor answers in rule-based mode from the same data.

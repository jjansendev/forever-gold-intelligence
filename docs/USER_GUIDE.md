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
- **Blizzard API:** hourly snapshots of every house, which also enable demand estimates. Comes from the shared data repo (no keys; Settings → Shared data repo) or from your own Blizzard keys.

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
| Overview | A market briefing (latest scan, BUY signals, best flip, unusually cheap items, what your items are worth; **Write with AI** rewords it with amounts checked against your data), account gold, net profit, best current farm, craft and flip, alerts, biggest movers |
| Alerts | Deals found in the background every few minutes: BUY signals, your price alerts, and vendor items cheaper than the AH. Each one is announced once (sidebar badge, Mac notification, and Discord if a webhook is set in Settings), then stays listed until it no longer applies. Turn kinds on or off in Settings → Notifications; **Test** sends a sample |
| Auction House | Search items (with the cost of buying 20), then click through for history, **your sales** of it (addon 0.7.0+), **cost by quantity** (5/20/100 units from the current listings), **best days** to buy/sell (weekday averages vs the 90-day mean), listings, raw observations, signal, watch or alert |
| Market Intelligence | All BUY/SELL/HOLD/STOCKPILE/AVOID/WATCH signals with the rule behind each one; your watchlist and alerts |
| Signal Scorecard | How BUY signals turned out: for each past signal, the price after 7 days vs the price when it fired. A record of what happened, not a promise about the next one |
| Flipping | Opportunities per strategy, filters for profit/ROI/risk/confidence, and the capital planner (reserve protected, 25% per-item cap) |
| Neutral ⇄ Faction | Items to buy at the Neutral house and sell at your faction house, or the reverse, after the 15%/5% cuts. Needs a recent scan of both houses; the buy side must be under 6 hours old. Quantities are capped at what the other house can absorb. Enter your **capital** (or click **All my gold**) and each row shows what that much gold actually buys from the cheapest listings (e.g. `24 / 30` = you can afford 24 of the 30 worth buying); a **spending plan** splits it across rows, buying the units that return the most per gold first, optionally capped per item (**Max per item %**). Demand markers show how fast the item moves at the house you sell to (and buy from): high/medium/low/none seen/unknown, units per day (an upper bound) and days to sell your quantity; hover for how it was measured. **Items → Quest items only** keeps items quests ask you to bring (QuestieDB's Forever quest data, downloaded weekly); **wanted on the selling side** keeps only those that quests of the faction you sell to (or either faction) ask for. The **Quest** column shows how many quests, by faction and level; click a row for the quests and how many each needs. Forever may have changed some Era quests. **+ Cart** on a row collects what you'll buy. With **Plan from: My cart** (the default), entering a capital builds the spending plan from your cart's Neutral ⇄ Faction items only, up to the quantity set in the cart; **Set cart to this plan** then sets each item's quantity and price limit to the plan (**Plan from: All flips** picks from every row instead, with **Add whole plan to cart**); the same button is on Flipping, Swing Trades, Content Events, Crafting Profits (materials for the number of crafts in the toolbar), Profession Shuffles (everything a batch buys), Vendor Flips and item pages. The **Cart** page groups it all by why you're buying (Neutral ⇄ Faction, Resale flip, Crafting materials, Shuffle, ...); edit quantities there, then **Send to game**. After `/gi save`, the Gold Intel AH panel's **Shopping** tab lists each cart item under the same group headings, at the house you buy it at (vendor materials as reminders), with the price limit and how many are left: click a row and press **Buy** (it never pays above the limit). What you buy counts down, and the app shows it after your next save |
| Craft Tracker | What your crafts cost and made. The addon (0.10.1+) logs every craft of a recipe it knows (Create All is one batch). Materials are costed at what you paid on the AH (oldest purchases first), parts you crafted yourself at their own cost, otherwise the cheaper of vendor and the 30-day median at the time; a material with no price leaves the cost blank, never guessed. Sales of what you crafted (auction mail) give realised profit; **By recipe** totals each recipe; **Unsold stock** shows what you still hold and where it's worth most |
| Vendor Flips | Both directions: vendor items listed below the AH price (buy from the NPC, sell on the AH), and AH listings below the vendor sell price (buy on the AH, sell to any vendor). Limited-stock vendor items are labelled |
| Crafting Profits | Ranked crafts for current, 30-day or your own reagent costs; click a row for the full calculation |
| Profession Planner | Cheapest expected route to a target skill. Enter verified skill thresholds for recipes that lack them |
| Profession Shuffles | Multi-step chains you can actually run: buy on the AH or from a vendor, craft with recipes your characters know, disenchant (when one of them has Enchanting; Everloot's per-band disenchant averages), sell on the AH or to a vendor. Up to 4 steps; each row shows the route, professions needed, profit per run and per batch, what you end up selling, a demand marker (how many inputs per day the markets can absorb, the bottleneck product, and days to sell your batch; filterable), and every step's numbers on click |
| Shopping List | Pick recipes and how many times to craft them. You get one combined buy list (AH or vendor, whichever is cheaper; AH totals walk the actual listings, so buying 100 costs what 100 really cost), optional crafting of intermediates your characters know, and the expected profit. The list also appears in game, in the Gold Intel panel at the AH |
| Farming Rankings | Zones ranked by your recorded sessions; per-session observed vs estimated GPH |
| Farming Routes | Pick a map, tick mobs and nodes, get a loop through their recorded spots. Positions come from Everloot (downloaded in the background, hourly, resumable) and from your own looting (addon 0.4.0+). Loop length in yards when the map size is known. Each mob/node shows what it drops and its value per kill/gather; a planned route shows the materials per loop, minutes per loop and an estimated gold per hour (enter speed and seconds per gather/kill), next to your own recorded sessions in that zone as a reality check. Filter by character (mob level ±3, editable) and to only mobs/nodes with drop data. **Show in game** sends the route to the addon: numbered stops on WoW's own world map and a waypoint arrow to each stop in turn (addon 0.8.0+) |
| Gold Ledger | Income, expenses, categories, balances per character, manual adjustments, and **Auction sales** from your mail (addon 0.7.0+): units sold, average price, what you received after the AH cut, sell-through (sold vs expired) per item |
| Investment Portfolio | Positions you're holding, with live value (stale prices show no value) |
| My Items | Everything you own across bags, bank and your active auctions (addon 0.6.0+), valued at current prices, with the 7-day change |
| Characters | Each character's gold, professions, recipes, inventory, 30-day net |
| Gold Guides | Gold-making guides from WoW Forever creators: a curated starter library (our own summaries, creator's gold/hour claims labelled as claims, exploit farms flagged) plus new videos from YouTube channels you follow (checked every few hours via their public feeds; optional YouTube API key adds a YouTube-wide search). **Check with my data** prices a guide's items in your market, links its zones to Farming Routes, compares claims with your recorded sessions, and for vendor-flip guides lists vendor items that beat your AH right now. Save, mark tried (with your real g/h), take notes, hide |
| AI Advisor | Ask questions; answers use only your data. Invented amounts trigger a rewrite, and suggestions that still rely on them are removed |
| Settings | Shared data repo status, **In-game data** (when GoldIntelData.lua, the prices the addon shows, was last written), keys, notifications (Mac + Discord), **remote view** (read-only dashboard for your phone or another computer on your home network, paired with a 6-digit PIN; macOS asks once to allow incoming connections), **streamer mode** (blurs gold amounts and character names), ruleset, imports, data sources and freshness, addon diagnostics, data-quality issues |

## Tables
Every table has **Export CSV** under it.

## Turning on the AI model
Set `GOLDINTEL_LLM_PROVIDER=anthropic` with `ANTHROPIC_API_KEY` (or `openai` with `OPENAI_API_KEY`), then restart `serve`. Without that, the advisor answers in rule-based mode from the same data.

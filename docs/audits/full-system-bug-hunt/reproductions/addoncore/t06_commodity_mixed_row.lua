-- AHPanel summarise: a commodity search row that holds your units AND other sellers' units at the same
-- price is treated as entirely yours (Mainline groups commodity results by unit price: quantity,
-- numOwnerItems = how many of them are yours).
local ns = boot()
MOCK.items[2589] = { name = "Linen Cloth", sell = 13, stack = 20 }
fire("AUCTION_HOUSE_SHOW")
press(function() ns.ah.search(2589, 100) end)          -- buy target: up to 100c each
-- 1 row at 90c: 40 units, 20 of them yours, 20 another seller's; then 105c x 50 (others)
MOCK.commodity[2589] = { { unitPrice = 90, quantity = 40, numOwnerItems = 20, containsOwnerItem = true },
                         { unitPrice = 105, quantity = 50 } }
fire("COMMODITY_SEARCH_RESULTS_UPDATED", 2589)
local r = ns.ah.results[2589]
p("others' lowest (A.others):", ns.ah.others[2589], "(expected 90: another seller lists 20 at 90c)")
p("units buyable at/under 100c (r.under):", r.under, "(expected 20: the other seller's 20 at 90c)")
p("my lowest (A.mine):", ns.ah.mine[2589])
local und = ns.ah.undercuts or {}
p("undercut/matched rows:", #und, "(expected 1 tie at 90c)")
local sp = ns.sellPrice(2589, ns.lowestOther(2589))
p("Post next would post at:", sp.price, sp.why, "(a competitor already sits at 90c)")

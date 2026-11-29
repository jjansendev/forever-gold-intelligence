-- ADD-512: a deal clicked on Home sets the buy target without the app's quantity: Buy then buys every unit under the price
dofile("/home/claude/bughunt/work/addonui/common.lua")
GoldIntelData = baseData()
local ns = boot(); items(ns)
GoldIntelDB.settings.ui = { guideDone = true }
fire("AUCTION_HOUSE_SHOW")
ns.shell.go("Home")
local L = ns.shell.page("Home").deals
local r = L.rows[1]
out("Home deal row:", r.data.left, "(the app says buy 20)")
r._scripts.OnClick(r, "LeftButton")
MOCK.commodity[2589] = { { itemID = 2589, unitPrice = 90, quantity = 500, numOwnerItems = 0, timeLeftSeconds = 7200 } }
fire("COMMODITY_SEARCH_RESULTS_UPDATED", 2589)
local p = ns.buyPlan()
out("target want:", tostring(ns.ah.target.want), "| Buy would buy:", p and (p.qty .. "x for " .. ns.money(p.cost)):gsub("|c%x%x%x%x%x%x%x%x", ""):gsub("|r", "") or "nothing")

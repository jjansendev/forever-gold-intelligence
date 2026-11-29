-- ADD-511: a row click / "Search the Auction House" whose search is refused (AH busy, one per press) still writes
-- that row's quantity into the PREVIOUS item's buy target: the next Buy buys a different quantity of the old item
dofile("/home/claude/bughunt/work/addonui/common.lua")
GoldIntelData = baseData()
GoldIntelData.markets.horde.vendorFlips = { { id = 6000, n = "Green Bracers", c = 100, s = 5000, p = 4900 } }
local ns = boot(); items(ns)
GoldIntelDB.settings.ui = { guideDone = true }
fire("AUCTION_HOUSE_SHOW")
ns.shell.go("Buy")
local L = ns.shell.page("Buy").list
local function clickRow(id)
  for i, d in ipairs(L.data) do if d.id == id then L.offset = i - 1 end end
  L:Refresh()
  local r = L.rows[1]; r._scripts.OnClick(r, "LeftButton")
end
clickRow(2589)                                   -- Linen Cloth deal: buy <= 1s, want 20
out("searched:", table.concat(MOCK.calls, ","), "| target:", ns.ah.target.id, "want", ns.ah.target.want)
MOCK.commodity[2589] = { { itemID = 2589, unitPrice = 90, quantity = 50, numOwnerItems = 0, timeLeftSeconds = 7200 } }
fire("COMMODITY_SEARCH_RESULTS_UPDATED", 2589)
local p = ns.buyPlan(); out("Buy would buy:", p and (p.qty .. "x " .. p.id) or "nothing")
C_AuctionHouse.IsThrottledMessageSystemReady = function() return false end      -- the AH's throttle: busy
clickRow(2772)                                   -- Iron Ore deal (want 10): the search is refused
out("Iron Ore click: target is still", ns.ah.target.id, "want now", tostring(ns.ah.target.want), "| bar status:", ns.sell.message)
p = ns.buyPlan(); out("Buy would buy:", p and (p.qty .. "x " .. p.id) or "nothing")
-- the right-click menu on a row with no quantity (a Vendor list row)
ns.shell.go("Buy", 3)
local vf; for _, d in ipairs(ns.ahRows("Vendor")) do if d.id == 6000 then vf = d end end
local m = ns.shell.rowMenu("Vendor", vf)
for i, it in ipairs(m.items) do if it.text == "Search the Auction House" then m.rows[i]._scripts.OnClick(m.rows[i]) end end
out("menu Search on a row without a quantity: target", ns.ah.target.id, "want", tostring(ns.ah.target.want))
p = ns.buyPlan(); out("Buy would buy:", p and (p.qty .. "x " .. p.id .. " for " .. p.cost .. "c") or "nothing", "(every unit under the max)")

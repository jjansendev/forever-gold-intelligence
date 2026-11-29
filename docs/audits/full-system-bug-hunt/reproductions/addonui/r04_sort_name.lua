-- ADD-504: "Sort: name" sorts by the row's display text, so the "Nx " quantity prefix and the "~ " flag decide the order
dofile("/home/claude/bughunt/work/addonui/common.lua")
GoldIntelData = baseData()
local ns = boot(); items(ns)
GoldIntelDB.settings.ui = { guideDone = true, sort = { Sell = "name" } }
local rows = { { id = 4306, left = "2x Silk Cloth" }, { id = 2589, left = "10x Linen Cloth" }, { id = 2772, left = "3x Iron Ore" }, { id = 6000, left = "1x Green Bracers" } }
local s = ns.shell.filterRows("Sell", rows)
local t = {} for i, r in ipairs(s) do t[i] = r.left end
out("Sell, Sort: name ->", table.concat(t, " | "))
local d = { { id = 2772, left = "Iron Ore" }, { id = 2589, left = "~ Linen Cloth" }, { id = 4306, left = "Silk Cloth" }, { id = 6000, left = "~ Green Bracers" } }
GoldIntelDB.settings.ui.sort.Deals = "name"
s = ns.shell.filterRows("Deals", d)
t = {} for i, r in ipairs(s) do t[i] = r.left end
out("Deals, Sort: name ->", table.concat(t, " | "))

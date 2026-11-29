-- ADD-516: Crafting > Shopping list: a refused "Search: X" press still moves the bar on to the next material
dofile("/home/claude/bughunt/work/addonui/common.lua")
GoldIntelData = baseData()
GoldIntelData.v, GoldIntelData.vm = 2, 1
GoldIntelData.ext = { v = 1, crafting = { v = 1, t = MOCK.time - 60, chars = { { n = "Tester" } }, houses = { horde = { rows = {}, rc = 1 } },
  plans = { { id = "p1", ch = 1, pr = "Tailoring", s0 = 1, s1 = 75, h = "horde", legs = { rows = {} },
    shop = { rows = { { item = 2589, n = "Linen Cloth", q = 40, b = 40, h = 0, u = 110, c = 4400, src = "a" },
                      { item = 4306, n = "Silk Cloth", q = 10, b = 10, h = 0, u = 300, c = 3000, src = "a" } } } } } } }
local ns = boot(); items(ns)
GoldIntelDB.settings.ui = { guideDone = true, tabCraft = { view = 3 } }
fire("AUCTION_HOUSE_SHOW")
ns.shell.go("TabCraft")
local bar = GoldIntelFrame.bar
out("bar:", bar.main:GetText())
C_AuctionHouse.IsThrottledMessageSystemReady = function() return false end
bar.main._scripts.OnClick(bar.main)
out("pressed while the AH is busy: searches sent =", #MOCK.calls, "| bar now:", bar.main:GetText())
ns.shell.refresh(); out("after refresh, bar:", bar.main:GetText(), "(Linen Cloth was never searched)")

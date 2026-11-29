-- ADD-510: clicking a badge while the window is compact because it couldn't dock switches page but keeps the page hidden
dofile("/home/claude/bughunt/work/addonui/common.lua")
GoldIntelData = baseData()
local ns = boot(); items(ns)
GoldIntelDB.settings.ui = { guideDone = true }
AuctionHouseFrame.GetLeft = function() return 10 end
AuctionHouseFrame.GetRight = function() return 90 end      -- UIParent:GetWidth() is 100 in the mock: no room either side
fire("AUCTION_HOUSE_SHOW")
out("docked:", tostring(ns.shell.docked), "autoCompact:", tostring(ns.shell.autoCompact), "content shown:", GoldIntelFrame.content:IsShown())
GoldIntelFrame.badges.under._scripts.OnClick(GoldIntelFrame.badges.under)
out("after clicking a badge: page =", ns.shell.current(), " content shown:", GoldIntelFrame.content:IsShown())

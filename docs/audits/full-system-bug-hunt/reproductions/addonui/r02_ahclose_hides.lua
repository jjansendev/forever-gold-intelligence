-- ADD-502: with "Open the Gold Intel window beside the Auction House" OFF, closing the AH hides a window you opened yourself
dofile("/home/claude/bughunt/work/addonui/common.lua")
GoldIntelData = baseData()
local ns = boot(); items(ns)
GoldIntelDB.settings.ui = { guideDone = true }
GoldIntelDB.settings.ahPanel = false
ns.toggleUI("Farm")
out("window open on Farm before the AH:", GoldIntelFrame:IsShown(), ns.shell.current())
fire("AUCTION_HOUSE_SHOW")
out("AH open (panel option off): shown =", GoldIntelFrame:IsShown(), "page =", ns.shell.current())
fire("AUCTION_HOUSE_CLOSED")
out("AH closed: window shown =", GoldIntelFrame:IsShown(), " (expected true: the user opened it, the AH never touched it)")

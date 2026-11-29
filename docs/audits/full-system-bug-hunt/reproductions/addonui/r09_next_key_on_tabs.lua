-- ADD-509: the "Next action" key binding ignores the page on screen when it is an added tab (My auctions & trackers,
-- Deals & flips, Crafting, Item intel) or Home/Scan/Farm: it runs the last AH list page's action instead
dofile("/home/claude/bughunt/work/addonui/common.lua")
GoldIntelData = baseData()
GoldIntelData.v, GoldIntelData.vm = 2, 1
GoldIntelData.ext = { v = 1, auctions = { v = 1, t = MOCK.time - 60, mine = { rows = {} }, sum = {} } }
local ns = boot(); items(ns)
GoldIntelDB.settings.ui = { guideDone = true }
local calls = {}
for _, f in ipairs({ "postNext", "cancelNext", "buyNext", "searchNext", "sniperNext", "checkNext", "queryOwned" }) do
  local orig = ns[f]; ns[f] = function(...) calls[#calls + 1] = f; return true end
end
fire("AUCTION_HOUSE_SHOW")
ns.shell.go("Sell")                 -- used the Sell page this visit (S().ahPage = "Sell")
ns.shell.go("TabAuctions")          -- now on My auctions & trackers
local bar = GoldIntelFrame.bar
out("page on screen:", ns.shell.current(), "| action bar main button:", bar.main:GetText())
GoldIntel_NextAction()              -- the bound key
out("Next action key ran:", table.concat(calls, ","))
calls = {}
bar.main._scripts.OnClick(bar.main)
out("the button itself ran:", table.concat(calls, ","))

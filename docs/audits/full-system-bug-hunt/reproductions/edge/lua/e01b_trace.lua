reset()
local ns = boot(nil)
GoldIntelDB.settings.ui = { guideDone = true }
ns.toggleUI()
local ok, e = xpcall(function() ns.shell.go("Buy", "Deals") end, debug.traceback)
out("go Buy/Deals:", ok, e)
reset()
ns = boot(nil)
GoldIntelDB.settings.ui = { guideDone = true }
local ok2, e2 = xpcall(function() fire("AUCTION_HOUSE_SHOW"); advance(2) end, debug.traceback)
out("AH show only:", ok2, e2)
for _, x in ipairs(errs()) do out("  ", x) end

-- Searches made at the AH are stored only when the AH closes (or a quick scan ends). "Save now"
-- (a /reload) or logging out at the AH fires PLAYER_LOGOUT; nothing flushes them there.
local ns = boot()
MOCK.items[2589] = { name = "Linen Cloth", sell = 13, stack = 20 }
fire("AUCTION_HOUSE_SHOW")
press(function() ns.ah.search(2589) end)
MOCK.commodity[2589] = { { unitPrice = 90, quantity = 40 }, { unitPrice = 105, quantity = 50 } }
fire("COMMODITY_SEARCH_RESULTS_UPDATED", 2589)
p("search answered; stored scans now:", #GoldIntelDB.scans)
fire("PLAYER_LOGOUT")                        -- what WoW fires before writing SavedVariables on /reload or logout
local n = 0 for _, sc in ipairs(GoldIntelDB.scans) do if sc.mode == "search" then n = n + 1 end end
p("search scans in the save written at logout:", n, "(the search above is lost unless AUCTION_HOUSE_CLOSED fired first)")

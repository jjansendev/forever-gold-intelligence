-- (a) Sniper: a browse row whose cheapest listing is YOUR OWN becomes "Lowest (your search)" for the item.
local ns = boot()
local D = ns.data
MOCK.items[2589] = { name = "Linen Cloth", sell = 13, stack = 20 }
GoldIntelDB.settings.tooltip = true
fire("AUCTION_HOUSE_SHOW")
ns.sniper.running = true; ns.sniper.state = "waiting"
MOCK.browse = { { itemKey = { itemID = 2589 }, minPrice = 77, totalQuantity = 20, containsOwnerItem = true } }
MOCK.browseShown = 1
fire("AUCTION_HOUSE_BROWSE_RESULTS_UPDATED")
local e = D.item(2589) or {}
p("(a) live min after browse of my own listing:", e.min, "minLive", e.minLive, "(77c is my own auction)")

-- (b) Scanner: a ReplicateItems answer that arrives after the 90 s timeout is ignored and the throttle isn't recorded
GoldIntelDB.account.lastReplicateT = nil
MOCK.replicate = { { name = "Linen Cloth", count = 20, buyout = 400, itemID = 2589, owner = "Bob" } }
ns.features.auctionScan = true
press(function() ns.startScan() end)
p("(b) state after press:", ns.scan.state)
advance(95)
p("(b) after 95 s:", ns.scan.state, ns.scan.message)
fire("REPLICATE_ITEM_LIST_UPDATE")
p("(b) late answer -> state", ns.scan.state, "| stored scans", #GoldIntelDB.scans, "| last stored status", GoldIntelDB.scans[#GoldIntelDB.scans].status,
  "| entries", #GoldIntelDB.scans[#GoldIntelDB.scans].entries, "| cooldown recorded:", ns.scanCooldown())

-- (c) Selling.isCommodity: GetItemCommodityStatus = Unknown (0, item not loaded) -> treated as a plain item -> PostItem qty 1
local real = C_AuctionHouse.GetItemCommodityStatus
C_AuctionHouse.GetItemCommodityStatus = function() return 0 end
MOCK.bags[0] = { [1] = { itemID = 2589, stackCount = 20, quality = 1 } }
ns.ah.others[2589] = 30; ns.ah.browseAt[2589] = ns.now()
press(function() ns.postNext() end)
for _, c in ipairs(MOCK.calls) do if c:find("^Post") then p("(c) call:", c, "(a stack-of-20 commodity posted as PostItem x1)") end end
C_AuctionHouse.GetItemCommodityStatus = real

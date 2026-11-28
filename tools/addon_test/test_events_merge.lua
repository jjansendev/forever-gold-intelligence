-- Merged scan rows, event-driven window refresh, learned AH deposits.
local T = {}

function T.identical_listings_are_merged_with_a_count(ns)
  MOCK.items[2589] = { name = "Linen Cloth", sell = 13 }
  local same = { itemID = 2589, name = "Linen Cloth", count = 20, buyout = 2000, owner = "Someone" }
  MOCK.replicate = { same, same, { itemID = 2589, name = "Linen Cloth", count = 20, buyout = 2000, owner = "Other" },
                     { itemID = 2589, name = "Linen Cloth", count = 5, buyout = 600, owner = "Tester" } }
  fire("AUCTION_HOUSE_SHOW")
  GoldIntelDB.settings.autoScan = false
  press(ns.startScan)
  fire("REPLICATE_ITEM_LIST_UPDATE")
  advance(5)
  local sc = GoldIntelDB.scans[#GoldIntelDB.scans]
  expect(sc and sc.status == "complete", "scan complete")
  expectEq(#sc.entries, 2, "distinct rows")
  expectEq(sc.count, 4, "listings")
  expectEq(sc.merged, 1, "format marker")
  expect(sc.entries[1]:match(",3$"), "count on the repeated row: " .. sc.entries[1])
  expectEq(select(2, sc.entries[2]:gsub(",", ",")), 6, "no count field on a single listing")
  expect(sc.seen == nil and sc.mult == nil, "work tables not saved")
end

function T.list_pages_refresh_on_events_not_every_second(ns)
  local Sh = ns.shell
  fire("AUCTION_HOUSE_SHOW")
  ns.toggleUI("Sell")
  advance(3)                                          -- let opening the window and the AH settle
  local function n() return (ns.perf["Gold Intel window refresh"] or { n = 0 }).n end
  local n0 = n()
  for _ = 1, 5 do Sh.tick(); advance(1) end             -- five seconds of ticks: badges only
  expectEq(n(), n0, "no full refresh from the tick within the fallback window")
  for _ = 1, 6 do fire("BAG_UPDATE", 0) end           -- a burst of bag events
  fire("PLAYER_MONEY")
  advance(0.5)
  expectEq(n(), n0 + 1, "one debounced refresh for the burst")
  for _ = 1, Sh.FALLBACK + 1 do Sh.tick(); advance(1) end
  expect(n() >= n0 + 2, "safety-net refresh after the fallback interval")
  local reg = table.concat(Sh.eventsRegistered, " ")
  expect(reg:find("BAG_UPDATE") and reg:find("MAIL_INBOX_UPDATE") and reg:find("OWNED_AUCTIONS_UPDATED"), reg)
end

function T.clock_pages_still_tick(ns)
  ns.toggleUI("Home")
  advance(1)
  local n0 = ns.perf["Gold Intel window refresh"].n
  ns.shell.tick()
  expectEq(ns.perf["Gold Intel window refresh"].n, n0 + 1, "Home shows a running clock")
end

local function bags()
  MOCK.items[2589] = { name = "Linen Cloth", sell = 13, stack = 20 }
  MOCK.items[6000] = { name = "Green Bracers", sell = 400, stack = 1, classID = 4 }
  MOCK.bags[0] = { [1] = { itemID = 2589, stackCount = 20, quality = 1 }, [2] = { itemID = 6000, stackCount = 1, quality = 2 } }
end

function T.deposits_are_quoted_at_the_ah_and_charged_on_post(ns)
  bags()
  C_AuctionHouse.CalculateCommodityDeposit = function(id, dur, qty) return 3 * qty * dur end
  C_AuctionHouse.CalculateItemDeposit = function(loc, dur, qty) return 60 * dur end
  fire("AUCTION_HOUSE_SHOW")
  advance(5)
  local d = GoldIntelDB.deposits or {}
  expectEq(d["2589:20:2:horde"] and d["2589:20:2:horde"]:match("^(%d+),quote,"), "120", "linen 20 x 24 h quoted")
  expectEq(d["6000:1:3:horde"] and d["6000:1:3:horde"]:match("^(%d+),quote,"), "180", "bracers 48 h quoted")
  -- a post: the quote again, and the money the game took right after it
  MOCK.money = 100000
  C_AuctionHouse.PostCommodity({ bag = 0, slot = 1, itemID = 2589 }, 1, 10, 150)
  MOCK.money = 100000 - 33
  fire("PLAYER_MONEY")
  expectEq(d["2589:10:1:horde"]:match("^(%d+),paid,"), "33", "what was charged wins the key")
  -- money that moves long after a post isn't a deposit
  C_AuctionHouse.PostItem({ bag = 0, slot = 2, itemID = 6000 }, 2, 1, nil, 5000)
  advance(10)
  MOCK.money = MOCK.money - 500
  fire("PLAYER_MONEY")
  expectEq(d["6000:1:2:horde"]:match("^%d+,(%a+),"), "post", "late money change ignored")
end

function T.deposits_without_the_api_do_nothing(ns)
  bags()
  C_AuctionHouse.CalculateCommodityDeposit, C_AuctionHouse.CalculateItemDeposit = nil, nil
  fire("AUCTION_HOUSE_SHOW")
  advance(5)
  expectEq(ns.quoteBagDeposits(), 0, "nothing to quote with")
  expect(next(GoldIntelDB.deposits or {}) == nil, "nothing stored")
  MOCK.money = 1000
  C_AuctionHouse.PostCommodity({ bag = 0, slot = 1, itemID = 2589 }, 2, 20, 150)
  MOCK.money = 940
  fire("PLAYER_MONEY")
  expectEq(GoldIntelDB.deposits["2589:20:2:horde"]:match("^(%d+),paid,"), "60", "the charge is still learned")
end

return T

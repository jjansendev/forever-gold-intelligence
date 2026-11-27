-- Merged scan rows, event-driven window refresh, learned AH deposits.
local T = {}

function T.identical_listings_are_merged_with_a_count(ns)
  MOCK.items[2589] = { name = "Linen Cloth", sell = 13 }
  local same = { itemID = 2589, name = "Linen Cloth", count = 20, buyout = 2000, owner = "Someone" }
  MOCK.replicate = { same, same, { itemID = 2589, name = "Linen Cloth", count = 20, buyout = 2000, owner = "Other" },
                     { itemID = 2589, name = "Linen Cloth", count = 5, buyout = 600, owner = "Tester" } }
  fire("AUCTION_HOUSE_SHOW")
  GoldIntelDB.settings.autoScan = false
  ns.startScan()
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

return T

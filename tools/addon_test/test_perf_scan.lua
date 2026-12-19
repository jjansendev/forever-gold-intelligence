-- Speed of the in-game checks that replaced the full scan (performance pass): Auctionator's prices for every
-- auction you have at the house (ns.checkWithAuctionator, run when the AH opens and after Auctionator's scan).
-- The full scan these tests used to time is gone (2026-12-13, "Auctionator only").
local T = {}

function T.auctionator_check_over_many_auctions(ns)
  local N = 400
  local owned = {}
  for i = 1, N do
    local id = 3000 + i
    MOCK.items[id] = { name = "I" .. id, sell = 10 }
    owned[i] = { auctionID = i, itemKey = { itemID = id }, quantity = 5, buyoutAmount = 500 + i, status = 0 }
  end
  local calls = 0
  Auctionator = { API = { v1 = {
    GetAuctionPriceByItemID = function(_, id) calls = calls + 1; return (id % 2 == 0) and 50 or 1000000 end } } }
  fire("AUCTION_HOUSE_SHOW")
  -- SPEC-2 A4 changed this test: lowest prices are the ones kept from browse results (the API price has no house)
  local rows = {}
  for i = 1, N do
    rows[i] = { itemKey = { itemID = 3000 + i, itemLevel = 5, itemSuffix = 0, battlePetSpeciesID = 0 },
                minPrice = ((3000 + i) % 2 == 0) and 50 or 1000000, totalQuantity = 3 }
  end
  C_AuctionHouse.SendBrowseQuery({ searchString = "" })        -- changed with the review fixes: rows count after a query
  fire("AUCTION_HOUSE_BROWSE_RESULTS_ADDED", rows)
  MOCK.owned = owned
  fire("OWNED_AUCTIONS_UPDATED")
  local t0 = os.clock()
  local n = ns.checkWithAuctionator()
  local ms = (os.clock() - t0) * 1000
  Auctionator = nil
  print(string.format("  perf: Auctionator check %d auctions: %.1f ms CPU", N, ms))
  expectEq(n, N / 2, "the even half under (50c is below any of mine)")
  expectEq(calls, 0, "Auctionator's price API is not asked")
  expect(ms < 200, string.format("%.1f ms (target < 200)", ms))
end

-- A full scan is ~8,800 browse rows (C-106: 8,274 added in 18 events, the first page 500). Cost of taking them all.
function T.recording_a_full_scan_is_cheap(ns)
  Auctionator = { API = { v1 = { GetAuctionPriceByItemID = function() end } } }
  fire("AUCTION_HOUSE_SHOW")
  C_AuctionHouse.SendBrowseQuery({ searchString = "" })
  local total, worst, t0all = 0, 0, os.clock()
  for page = 1, 18 do
    local rows = {}
    for i = 1, 500 do
      local id = 10000 + (page - 1) * 500 + i
      rows[i] = { itemKey = { itemID = id, itemLevel = 5, itemSuffix = 0, battlePetSpeciesID = 0 }, minPrice = 100 + i, totalQuantity = 4 }
    end
    local t0 = os.clock()
    fire("AUCTION_HOUSE_BROWSE_RESULTS_ADDED", rows)
    worst = math.max(worst, (os.clock() - t0) * 1000)
  end
  total = (os.clock() - t0all) * 1000
  Auctionator = nil
  print(string.format("  perf: recording 9,000 browse rows: %.1f ms total, worst page %.1f ms CPU", total, worst))
  expectEq(GoldIntelDB.atr.horde.n, 9000)
  expect(worst < 50, string.format("worst page %.1f ms (target < 50)", worst))
end

return T

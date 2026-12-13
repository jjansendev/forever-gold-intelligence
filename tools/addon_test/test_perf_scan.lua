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
  MOCK.owned = owned
  fire("OWNED_AUCTIONS_UPDATED")
  local t0 = os.clock()
  local n = ns.checkWithAuctionator()
  local ms = (os.clock() - t0) * 1000
  Auctionator = nil
  print(string.format("  perf: Auctionator check %d auctions: %.1f ms CPU", N, ms))
  expectEq(n, N / 2, "the even half under (50c is below any of mine)")
  expectEq(calls, N, "one price lookup per item")
  expect(ms < 200, string.format("%.1f ms (target < 200)", ms))
end

return T

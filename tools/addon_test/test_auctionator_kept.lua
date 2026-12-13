-- Auctionator's scan kept for the app (Auctionator.lua): after Auctionator's database updates, its price for every
-- item Gold Intel knows (scanned today only) is kept per house kind in GoldIntelDB.atr; tooltips and profession
-- profits use it where it is newer than the app's prices. Auctionator's own save file is never read.
local T = {}

function T._data()
  return { v = 2, vm = 1, t = 1000, fees = { cut = { alliance = 0.05, horde = 0.05, neutral = 0.15 }, default = 0.15 },
           markets = { horde = { t = MOCK.time - 4 * 3600, cur = 1, items = { [2589] = "120,100,40,130,", [2996] = "900,850,6,950," } } } }
end

local function line(lines, label)
  for _, l in ipairs(lines) do if l[1] and l[1]:find(label, 1, true) then return l end end
end

local function mockAuctionator(prices, ages)
  local cb
  Auctionator = { API = { v1 = {
    GetAuctionPriceByItemID = function(_, id) return prices[id] end,
    GetAuctionAgeByItemID = function(_, id) return (ages or {})[id] or 0 end,
    RegisterForDBUpdate = function(_, fn) cb = fn end } } }
  return function() cb() end
end

function T.a_scan_is_kept_for_the_items_gold_intel_knows(ns)
  GoldIntelDB.items[4306] = { name = "Silk Cloth" }
  local scanned = mockAuctionator({ [2589] = 95, [2996] = 800, [4306] = 700, [9999] = 5 }, { [4306] = 3 })
  expect(ns.auctionatorRegister(), "registered")
  fire("AUCTION_HOUSE_SHOW")
  local at = ns.now()
  scanned(); advance(2)
  local k = GoldIntelDB.atr.horde
  Auctionator = nil
  expect(k and k.p[2589] == 95 and k.p[2996] == 800, "today's prices kept")
  expect(k.p[4306] == nil, "an older Auctionator price is not today's scan")
  expect(k.p[9999] == nil, "an item Gold Intel doesn't know isn't asked for")
  expectEq(k.n, 2)
  expectEq(k.t, at, "stamped with the scan's time")
end

function T.newer_than_the_apps_prices_wins_in_tooltips_and_professions(ns)
  GoldIntelDB.atr = { horde = { t = ns.now() - 600, n = 2, p = { [2589] = 95, [2996] = 800 } } }
  local lines = ns.tooltipLines(2589, 1)
  local l = line(lines, "Your Auctionator scan")
  expect(l and l[2]:find(ns.money(95), 1, true), l and l[2] or "no line")
  local net = line(lines, "Net if sold here")
  expect(net[2]:find(ns.money(math.floor(95 * 0.95)), 1, true) and net[2]:find("your Auctionator scan", 1, true), net[2])
  -- the recipe uses it too
  local c = ns.char(); c.recipes = { [2963] = { reagents = { { 2589, 2 } }, out = 2996, qmin = 1, qmax = 1 } }
  local b = ns.recipeBreakdown(2963, "horde")
  expect(b.lines[1].unit == 95 and b.lines[1].src == "your Auctionator scan" and b.value == 800, "breakdown from the scan")
  -- the app's prices newer than the scan: the scan steps back
  GoldIntelDB.atr.horde.t = ns.now() - 5 * 3600
  expect(line(ns.tooltipLines(2589, 1), "Your Auctionator scan") == nil, "older scan not shown over the app")
  expectEq(ns.recipeBreakdown(2963, "horde").lines[1].src, "AH")
end

function T.kept_per_house_kind(ns)
  GoldIntelDB.atr = { neutral = { t = ns.now(), n = 1, p = { [2589] = 50 } } }
  expect(ns.auctionatorNewer(2589, "horde") == nil, "a Neutral scan doesn't price the Horde house")
  expectEq(ns.auctionatorNewer(2589, "neutral"), 50)
end

return T

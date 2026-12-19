-- Auctionator's scan kept for the app (Auctionator.lua): the browse results the game shares are kept per house kind in
-- GoldIntelDB.atr, each item with its own time; tooltips and profession profits use it where it is newer than the
-- app's prices. Auctionator's own save file is never read.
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

-- SPEC-2 changed this test: the scan is no longer re-read through Auctionator's price API after its callback
-- (that API has no house and no per-item time); the browse results the game shares are kept instead.
function T.a_scan_is_kept_from_the_browse_results_it_sends(ns)
  local scanned = mockAuctionator({ [2589] = 95, [2996] = 800, [4306] = 700, [9999] = 5 }, { [4306] = 3 })
  expect(ns.auctionatorRegister(), "registered")
  fire("AUCTION_HOUSE_SHOW")
  local at = ns.now()
  local function row(id, p) return { itemKey = { itemID = id, itemLevel = 5, itemSuffix = 0, battlePetSpeciesID = 0 }, minPrice = p, totalQuantity = 3 } end
  C_AuctionHouse.SendBrowseQuery({ searchString = "" })        -- changed with the review fixes: rows count after a query
  fire("AUCTION_HOUSE_BROWSE_RESULTS_ADDED", { row(2589, 95), row(2996, 800), row(9999, 5) })
  scanned(); advance(2)
  local k = GoldIntelDB.atr.horde
  Auctionator = nil
  expect(k and k.p[2589] == 95 and k.p[2996] == 800 and k.p[9999] == 5, "the rows seen are kept")
  expect(k.p[4306] == nil, "an item the scan did not send is not read from Auctionator's price API")
  expectEq(k.n, 3)
  expectEq(k.t, at, "stamped with the observation's time")
  expectEq(k.ts[2589], at, "each item has its own time")
end

function T.newer_than_the_apps_prices_wins_in_tooltips_and_professions(ns)
  local t0 = ns.now() - 600
  GoldIntelDB.atr = { horde = { t = t0, n = 2, p = { [2589] = 95, [2996] = 800 }, ts = { [2589] = t0, [2996] = t0 } } }
  local lines = ns.tooltipLines(2589, 1)
  local l = line(lines, "Your Auctionator scan")
  expect(l and l[2]:find(ns.money(95), 1, true), l and l[2] or "no line")
  local net = line(lines, "Net if sold here")
  expect(net[2]:find(ns.money(math.floor(95 * 0.95)), 1, true) and net[2]:find("your Auctionator scan", 1, true), net[2])
  -- the recipe uses it too
  local c = ns.char(); c.recipes = { [2963] = { reagents = { { 2589, 2 } }, out = 2996, qmin = 1, qmax = 1 } }
  local b = ns.recipeBreakdown(2963, "horde")
  expect(b.lines[1].unit == 95 and b.lines[1].src:find("your Auctionator scan, ", 1, true) == 1 and b.value == 800, "breakdown from the scan")
  -- the app's prices newer than the scan: the scan steps back
  GoldIntelDB.atr.horde.t = ns.now() - 5 * 3600
  for id in pairs(GoldIntelDB.atr.horde.ts) do GoldIntelDB.atr.horde.ts[id] = ns.now() - 5 * 3600 end
  expect(line(ns.tooltipLines(2589, 1), "Your Auctionator scan") == nil, "older scan not shown over the app")
  -- changed in round 2: the app's price names its age in the label ("AH, 4 h ago")
  expectEq(ns.recipeBreakdown(2963, "horde").lines[1].src:find("^AH, ") ~= nil, true)
end

function T.kept_per_house_kind(ns)
  GoldIntelDB.atr = { neutral = { t = ns.now(), n = 1, p = { [2589] = 50 }, ts = { [2589] = ns.now() } } }
  expect(ns.auctionatorNewer(2589, "horde") == nil, "a Neutral scan doesn't price the Horde house")
  expectEq(ns.auctionatorNewer(2589, "neutral"), 50)
end

return T

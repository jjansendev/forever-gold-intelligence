-- Tooltips when the app's file has no current price: Auctionator's price, and the lowest other seller of a search
-- at this AH this visit (anyone's search: Auctionator's cancel scan searches each item you have listed). Undercuts
-- those outside searches find are announced, once per item per visit. /gi price says why a tooltip shows what it shows.
local T = {}

local function line(lines, label)
  for _, l in ipairs(lines) do if l[1] and l[1]:find(label, 1, true) then return l end end
end

local function kept(ns, id, price, ageSec, kind)
  GoldIntelDB.atr = GoldIntelDB.atr or {}
  GoldIntelDB.atr[kind or "horde"] = { t = ns.now() - ageSec, n = 1, p = { [id] = price }, ts = { [id] = ns.now() - ageSec } }
end

function T.no_app_file_still_shows_auctionators_price(ns)
  GoldIntelData = nil
  kept(ns, 2589, 150, 86400)                     -- SPEC-2 A4: the record kept for this house, with its own age
  local lines = ns.tooltipLines(2589, 1)
  expect(line(lines, "Auctionator price") and line(lines, "Auctionator price")[2]:find(ns.money(150), 1, true), "Auctionator's price without the app's file")
  expect(lines[1].header and lines[1][2]:find("Auctionator scan 24 h ago", 1, true), lines[1][2])
  -- changed with the review fixes: 24 h is over the 12 h a price may decide anything: shown with its age, no net
  expect(line(lines, "Net if sold here") == nil, "no net from a price over 12 h old")
  kept(ns, 2589, 150, 3600)
  expect(line(ns.tooltipLines(2589, 1), "Net if sold here"), "net after the cut from a price 1 h old")
  GoldIntelDB.atr = nil
  expectEq(#ns.tooltipLines(2589, 1), 0, "nothing known: nothing shown")
  -- the live API price has no house: never shown as a price of this one
  Auctionator = { API = { v1 = { GetAuctionPriceByItemID = function() return 150 end, GetAuctionAgeByItemID = function() return 0 end } } }
  local none = #ns.tooltipLines(2589, 1)
  Auctionator = nil
  expectEq(none, 0, "no kept record: the live API price is not shown")
end

function T._data()
  return { v = 2, vm = 1, t = 1000, markets = { horde = { t = 1000, cur = 1, items = { [2772] = ",,,," } } } }
end

function T.an_app_row_without_a_price_gets_the_fallback(ns)
  kept(ns, 2772, 480, 600)
  local lines = ns.tooltipLines(2772, 1)
  expect(line(lines, "Auctionator price"), "fallback under the app's header")
  local headers = 0
  for _, l in ipairs(lines) do if l.header then headers = headers + 1 end end
  expectEq(headers, 1, "one header")
end

function T.a_search_by_anyone_feeds_the_tooltip_and_undercuts(ns)
  MOCK.items[2589] = { name = "Linen Cloth", sell = 13 }
  fire("AUCTION_HOUSE_SHOW")
  -- another addon's search (Auctionator's cancel scan): commodity results with one of yours at 100c, others at 90c
  MOCK.commodity[2589] = { { unitPrice = 90, quantity = 10 }, { unitPrice = 100, quantity = 5, numOwnerItems = 5 } }
  fire("COMMODITY_SEARCH_RESULTS_UPDATED", 2589)
  local lines = ns.tooltipLines(2589, 1)
  local l = line(lines, "Lowest (search here)")
  expect(l and l[2]:find(ns.money(90), 1, true), l and l[2] or "no search line")
  expectEq(#ns.ah.undercuts, 1)
  advance(4)
  expect(contains(MOCK.printed, "Undercut on 1 item"), "announced after the scan")
  -- the same item again this visit: not announced twice
  MOCK.printed = {}
  fire("COMMODITY_SEARCH_RESULTS_UPDATED", 2589); advance(4)
  expect(not contains(MOCK.printed, "Undercut on"), "once per visit")
end

function T.gi_price_explains(ns)
  local out = ns.debugPrice("2772")
  local all = table.concat(out, "\n")
  expect(all:find("App price: market value none", 1, true) and all:find("Auctionator: not loaded", 1, true), all)
  GoldIntelData = nil
  all = table.concat(ns.debugPrice("|cffffffff|Hitem:2589::::::::|h[Linen]|h|r"), "\n")
  expect(all:find("App file: not loaded", 1, true), all)
  expect(ns.debugPrice("nothing") == nil, "usage printed")
end

return T

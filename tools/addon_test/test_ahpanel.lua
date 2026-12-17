local T = {}

function T._data()
  return { v = 1, t = MOCK.time, vendor = {},
    markets = {
      horde = { t = MOCK.time - 600, items = { [2589] = "120,110,40,130,B", [2772] = "500,480,10,520,H" },
                deals = { { id = 2589, n = "Linen Cloth", b = 100, u = 20, s = 130, p = 400 } },
                cross = { { id = 2772, n = "Iron Ore", from = "n", b = 300, s = 500, u = 10, p = 1200 },
                          { id = 2589, n = "Linen Cloth", from = "h", b = 90, s = 200, u = 5, p = 300 } },
                toVendor = { { id = 4306, n = "Silk Cloth", b = 50, s = 60, u = 3 } },
                vendorFlips = { { id = 2320, n = "Coarse Thread", v = "Vendor X", c = 10, s = 40, p = 25 } },
                shopping = { { id = 2840, q = 12, max = 70, src = "AH" }, { id = 2320, q = 4, max = 10, src = "vendor" } },
                watch = { 3575 }, recipes = {} },
      neutral = { t = MOCK.time - 3600, items = { [2772] = "520,510,5,540," }, deals = {}, watch = {} },
    } }
end

local function openAH() MOCK.items[2589] = { name = "Linen Cloth", sell = 13 }; fire("AUCTION_HOUSE_SHOW") end

function T.rows_per_tab_at_faction_and_neutral_house(ns)
  openAH()
  expectEq(#ns.ahRows("Deals"), 1)
  local flips = ns.ahRows("Flips")
  expectEq(#flips, 1, "only flips you buy here")
  expect(flips[1].left == "Linen Cloth" and flips[1].right:find("Neutral"), "buy here, sell at Neutral")
  expectEq(#ns.ahRows("Vendor"), 2)
  expectEq(#ns.ahRows("Shopping"), 2)
  fire("AUCTION_HOUSE_CLOSED")
  MOCK.subzone = "Gadgetzan"
  fire("AUCTION_HOUSE_SHOW")
  flips = ns.ahRows("Flips")
  expect(#flips == 1 and flips[1].left == "Iron Ore" and flips[1].right:find("Horde"), "at Neutral: buy here, sell at Horde")
end

function T.click_searches_and_counts_listings_under_target(ns)
  openAH()
  press(ns.ah.search, 2589, 100)
  expect(contains(MOCK.calls, "SendSearchQuery 2589"), "searched")
  MOCK.commodity[2589] = { { unitPrice = 95, quantity = 10 }, { unitPrice = 100, quantity = 5 },
                           { unitPrice = 105, quantity = 50 }, { unitPrice = 90, quantity = 3, numOwnerItems = 3 } }   -- all 3 yours (GB-015)
  fire("COMMODITY_SEARCH_RESULTS_UPDATED", 2589)
  local r = ns.ah.results[2589]
  expectEq(r.under, 15, "units at or under 100c, not counting your own")
  expectEq(r.cost, 10 * 95 + 5 * 100)
  expectEq(r.lowest, 90)
  expectEq(ns.data.item(2589).min, 95, "session price = cheapest other seller")
  expectEq(#ns.ah.undercuts, 0, "yours (90) is the cheapest")
end

function T.searches_are_saved_as_partial_scan_on_close(ns)
  openAH()
  MOCK.commodity[2589] = { { unitPrice = 95, quantity = 10 } }
  fire("COMMODITY_SEARCH_RESULTS_UPDATED", 2589)
  local before = #GoldIntelDB.scans
  fire("AUCTION_HOUSE_CLOSED")
  local sc = GoldIntelDB.scans[#GoldIntelDB.scans]
  expectEq(#GoldIntelDB.scans, before + 1)
  expect(sc.mode == "search" and sc.status == "partial" and sc.entries[1] == "2589,10,950,0,,,", tostring(sc.entries[1]))
end

function T.quick_scan_walks_the_list_and_saves(ns)
  openAH()
  local items = ns.ah.quickList()
  expect(#items >= 3, "watch + shopping + deals + flips: " .. #items)
  press(ns.ah.quickStart)
  local function searches() local n = 0; for _, c in ipairs(MOCK.calls) do if c:find("^SendSearchQuery") then n = n + 1 end end; return n end
  for i, id in ipairs(items) do
    expectEq(MOCK.lastSearch, id, "searching in order")
    expectEq(searches(), i, "one search per press")
    MOCK.commodity[id] = { { unitPrice = 77, quantity = 2 } }
    fire("COMMODITY_SEARCH_RESULTS_UPDATED", id)
    advance(10)
    expectEq(searches(), i, "an answer doesn't send the next search: the next press does")
    if i < #items then press(ns.ah.quickNext) end
  end
  expect(ns.ah.quick == nil, "finished")
  local sc = GoldIntelDB.scans[#GoldIntelDB.scans]
  expectEq(sc.items, #items, "one partial scan with every item")
  expect(contains(MOCK.printed, "Quick scan done"), "told the player")
end

function T.quick_scan_skips_items_without_answer(ns)
  openAH()
  press(ns.ah.quickStart)
  local n = #ns.ah.quick.items
  for i = 1, n do
    advance(4.1)
    if i < n then expect(ns.ah.quick.waiting == nil, "no answer: counted as missed"); press(ns.ah.quickNext) end
  end
  expect(ns.ah.quick == nil, "pressed through the list")
  expect(contains(MOCK.printed, "without an answer"), "says how many never answered")
end

function T.blocked_search_stops_quick_scan(ns)
  openAH()
  press(ns.ah.quickStart)
  fire("ADDON_ACTION_BLOCKED", "GoldIntel", "SendSearchQuery()")
  expect(ns.ah.quick == nil and GoldIntelDB.settings.quickScanBlocked, "stopped and remembered")
  expect(contains(MOCK.printed, "doesn't let addons search"), "explained")
  -- GB-125: the remembered flag is consulted: Quick scan isn't tried again until a search goes through
  local sent = ns.press.sent
  press(ns.ah.quickStart)
  expectEq(ns.press.sent, sent, "no search sent while blocked")
  expect(ns.ah.quick == nil and contains(MOCK.printed, "Quick scan is off"), "says why")
  press(ns.ah.search, 2589, 100)                               -- a row's search goes through: offered again
  expect(not GoldIntelDB.settings.quickScanBlocked, "cleared by a search that went")
end

function T.undercuts_from_auctionators_scan(ns)
  MOCK.items[2589] = { name = "Linen Cloth", sell = 13 }
  MOCK.items[2772] = { name = "Iron Ore", sell = 50 }
  local prices, cb = { [2589] = 90, [2772] = 50 }, nil
  Auctionator = { API = { v1 = {
    GetAuctionPriceByItemID = function(_, id) return prices[id] end,
    GetAuctionAgeByItemID = function() return 0 end,
    RegisterForDBUpdate = function(_, fn) cb = fn end } } }
  expect(ns.auctionatorRegister(), "registered for Auctionator's updates")
  fire("AUCTION_HOUSE_SHOW")
  -- mine: linen 100c a unit (under: 90c), ore 50c a unit (Auctionator's lowest IS mine: not flagged)
  MOCK.owned = { { auctionID = 1, itemKey = { itemID = 2589 }, quantity = 10, buyoutAmount = 1000, status = 0 },
                 { auctionID = 2, itemKey = { itemID = 2772 }, quantity = 1, buyoutAmount = 50, status = 0 } }
  fire("OWNED_AUCTIONS_UPDATED"); advance(2)
  -- SPEC-2 A4 changed this test: the lowest prices come from the browse results Auctionator's scan sends (kept per
  -- house with a time), not from its price API, which has no house
  local function rows(p)
    local out = {}
    for id, price in pairs(p) do
      out[#out + 1] = { itemKey = { itemID = id, itemLevel = 5, itemSuffix = 0, battlePetSpeciesID = 0 }, minPrice = price, totalQuantity = 5 }
    end
    return out
  end
  C_AuctionHouse.SendBrowseQuery({ searchString = "" })        -- changed with the review fixes: rows count after a query
  fire("AUCTION_HOUSE_BROWSE_RESULTS_ADDED", rows(prices))
  cb(); advance(2)
  expectEq(#ns.ah.undercuts, 1)
  expect(ns.ah.undercuts[1].id == 2589 and ns.ah.undercuts[1].lowest == 90, "undercut on linen")
  expect(contains(MOCK.printed, "undercut on 1 item"), "warned")
  -- Auctionator's next scan: linen is back above mine; ore now under
  MOCK.printed = {}
  prices[2772] = 40
  C_AuctionHouse.SendBrowseQuery({ searchString = "" })
  fire("AUCTION_HOUSE_BROWSE_RESULTS_ADDED", rows({ [2772] = 40 }))
  cb()
  local ids = {}
  for _, u in ipairs(ns.ah.undercuts) do ids[u.id] = u.lowest end
  expectEq(ids[2772], 40, "ore undercut after Auctionator's update")
  Auctionator = nil
  for _, c in ipairs(MOCK.calls) do expect(c ~= "ReplicateItems", "no full scan of our own") end
end

function T.without_auctionator_nothing_runs(ns)
  Auctionator = nil
  fire("AUCTION_HOUSE_SHOW")
  expect(ns.checkWithAuctionator() == nil and not ns.hasAuctionator(), "nothing without Auctionator")
  Auctionator = { API = { v1 = { GetAuctionPriceByItemID = function() error("boom") end } } }
  expectEq(ns.data.auctionator(2589), nil, "an error in Auctionator is not ours")
  Auctionator = nil
end

function T.matched_price_counts_as_undercut(ns)
  local u = ns.computeUndercuts({ [1] = 100, [2] = 100, [3] = 100 }, { [1] = 90, [2] = 100, [3] = 110 })
  expectEq(#u, 2)
  expect(u[1].id == 1 and not u[1].tie, "undercut first")
  expect(u[2].id == 2 and u[2].tie, "matched price flagged as a tie")
end

function T.post_price_suggestions(ns)
  openAH()
  local s = ns.postPrice(2589)
  expectEq(s.price, 110, "matches the cheapest (110)")
  GoldIntelDB.settings.undercut1c = true
  expectEq(ns.postPrice(2589).price, 109, "1c under when asked")
  GoldIntelDB.settings.undercut1c = false
  MOCK.commodity[2589] = { { unitPrice = 50, quantity = 10 } }      -- dump far below the median 130
  fire("COMMODITY_SEARCH_RESULTS_UPDATED", 2589)
  s = ns.postPrice(2589)
  expect(s.price >= 91 and s.warn, "won't follow a dump below 70% of the median: " .. s.price)
  local h = ns.postPrice(2772)
  expect(h.warn and h.warn:find("Hold"), "signal noted")
  expect(ns.postPrice(999999) == nil, "unknown item: no suggestion")
end

function T.post_helper_fills_blizzard_price(ns)
  openAH()
  local sell = { PriceInput = MockObj.new("Frame") }
  ns.showPostHelper(sell, 2589)
  GoldIntelPostHelper.use:Click()
  expectEq(sell.PriceInput:GetAmount(), 110)
end

function T.sell_frame_hook_shows_helper(ns)
  local sf = { PriceInput = MockObj.new("Frame"), _loc = nil }
  function sf:SetItem(loc) self._loc = loc end
  function sf:GetItem() return self._loc end
  AuctionHouseFrame.CommoditiesSellFrame = sf
  openAH()
  sf:SetItem({ itemID = 2589 })
  advance(0.5)
  expect(GoldIntelPostHelper and GoldIntelPostHelper:IsShown(), "helper shown")
  expect(GoldIntelPostHelper.price:GetText():find("each"), "suggested price shown")
  expect(GoldIntelPostHelper.text:GetText():find("cheapest"), "reason shown")
  GoldIntelPostHelper.use:Click()
  expectEq(sf.PriceInput:GetAmount(), 110)
end

return T

-- Bug hunt remediation (addontrade), roadmap 1.9 posting / sniping money guards:
--   GB-015 a commodity row holding your units and other sellers' (either client grouping)
--   GB-054 an Unknown commodity status doesn't post a stack as one item
--   GB-055 the sniper's lot is 1 unit until a search confirms more at the price
--   GB-056 the sniper never records your own listing as the item's live lowest
local T = {}

function T._data()
  return { v = 1, t = MOCK.time, vendor = {},
    markets = { horde = { t = MOCK.time - 600, items = { [2589] = "100,95,40,100,", [2772] = "1200,1100,40,1300," }, deals = {}, shopping = {}, watch = {}, recipes = {} } } }
end

local function setup(ns)
  MOCK.items[2589] = { name = "Linen Cloth", sell = 13, stack = 20 }
  MOCK.items[2772] = { name = "Iron Ore", sell = 50, stack = 20 }
  ns.catalogItem(2589); ns.catalogItem(2772)
  fire("AUCTION_HOUSE_SHOW")
end

local function searched(ns, rows)
  press(function() ns.ah.search(2589, 100) end)
  MOCK.commodity[2589] = rows
  fire("COMMODITY_SEARCH_RESULTS_UPDATED", 2589)
  return ns.ah.results[2589]
end

local function checkMixed(ns, label)
  local r = ns.ah.results[2589]
  expectEq(ns.ah.others[2589], 90, label .. ": another seller lists at 90c")
  expectEq(r.under, 20, label .. ": the other seller's 20 at 90c are buyable")
  expectEq(r.cost, 20 * 90, label)
  expectEq(ns.ah.mine[2589], 90, label)
  expect(#ns.ah.undercuts == 1 and ns.ah.undercuts[1].tie, label .. ": a tie at your price")
  local sp = ns.sellPrice(2589, ns.lowestOther(2589))
  expect(sp.price and sp.price <= 90, label .. ": Post next doesn't post above the competitor (" .. tostring(sp.price) .. ")")
end

-- GB-015 (t06): one row per price, numOwnerItems = your units among them (Mainline grouping)
function T.gb015_mixed_row_grouped_by_price(ns)
  setup(ns)
  searched(ns, { { unitPrice = 90, quantity = 40, numOwnerItems = 20, containsOwnerItem = true }, { unitPrice = 105, quantity = 50 } })
  checkMixed(ns, "grouped")
  expectEq(ns.ah.mixedRows, 1, "the grouping is recorded for /gi diag (C-24)")
end

-- the other possible grouping: one row per seller at the same price
function T.gb015_mixed_price_one_row_per_seller(ns)
  setup(ns)
  searched(ns, { { unitPrice = 90, quantity = 20, numOwnerItems = 20, containsOwnerItem = true },
                 { unitPrice = 90, quantity = 20, numOwnerItems = 0 }, { unitPrice = 105, quantity = 50 } })
  checkMixed(ns, "per seller")
end

function T.gb015_a_row_marked_yours_without_a_count_is_all_yours(ns)
  setup(ns)
  local r = searched(ns, { { unitPrice = 90, quantity = 40, containsOwnerItem = true }, { unitPrice = 105, quantity = 50 } })
  expectEq(ns.ah.others[2589], 105, "never buys or undercuts from a row it can't split")
  expectEq(r.under, 0)
end

-- GB-054 (t07 c): Unknown status (item not loaded) -> the catalogue decides: a stack of 20 posts as a commodity
function T.gb054_unknown_status_posts_the_stack(ns)
  setup(ns)
  C_AuctionHouse.GetItemCommodityStatus = function() return 0 end
  MOCK.bags[0] = { [1] = { itemID = 2589, stackCount = 20, quality = 1 } }
  ns.ah.others[2589] = 90; ns.ah.browseAt[2589] = ns.now()
  press(function() ns.postNext() end)
  local post
  for _, c in ipairs(MOCK.calls) do if c:find("^Post") then post = c end end
  expect(post and post:find("^PostCommodity") and post:find(" 20 "), "posted as a commodity stack of 20: " .. tostring(post))
end

-- GB-056 (t07 a): a browse row whose cheapest listing is yours is not the market's lowest
function T.gb056_own_listing_is_not_recorded_as_lowest(ns)
  setup(ns)
  GoldIntelDB.settings.tooltip = true
  ns.sniper.running = true; ns.sniper.state = "waiting"
  MOCK.browse = { { itemKey = { itemID = 2589 }, minPrice = 77, totalQuantity = 20, containsOwnerItem = true } }
  MOCK.browseShown = 1
  fire("AUCTION_HOUSE_BROWSE_RESULTS_UPDATED")
  local e = ns.data.item(2589) or {}
  expect(not (e.minLive and e.min == 77), "your own 77c isn't 'Lowest (your search)': " .. tostring(e.min))
  -- your own listing is dearer (100c): the 77c minimum is someone else's, recorded
  ns.ah.mine[2589] = 100
  ns.sniper.running = true; ns.sniper.state = "waiting"
  fire("AUCTION_HOUSE_BROWSE_RESULTS_UPDATED")
  e = ns.data.item(2589) or {}
  expect(e.minLive and e.min == 77, "another seller's cheaper listing still counts")
end

-- GB-055: one cheap unit among many listed doesn't pass the per-hit minimum profit on its own
function T.gb055_lot_is_one_until_a_search_confirms(ns)
  setup(ns)
  GoldIntelDB.settings.sniperMinProfit = 5000        -- 50s a hit; one unit at 600 makes ~540
  expectEq(ns.sniperLot(2772, 600), 1, "no search: one unit")
  ns.sniper.running = true; ns.sniper.state = "waiting"
  MOCK.browse = { { itemKey = { itemID = 2772 }, minPrice = 600, totalQuantity = 1000 } }
  MOCK.browseShown = 1
  fire("AUCTION_HOUSE_BROWSE_RESULTS_UPDATED")
  expectEq(#ns.sniper.hits, 0, "totalQuantity (every price) isn't the lot")
  -- a search shows 30 units at or under 600c: now the lot is known
  ns.ah.results[2772] = { id = 2772, t = ns.now(), others = { { unit = 600, qty = 12 }, { unit = 590, qty = 18 }, { unit = 1200, qty = 900 } } }
  expectEq(ns.sniperLot(2772, 600), 30)
  ns.sniper.running = true; ns.sniper.state = "waiting"
  fire("AUCTION_HOUSE_BROWSE_RESULTS_UPDATED")
  expect(#ns.sniper.hits == 1 and ns.sniper.hits[1].lot == 30, "a hit with the confirmed lot")
  advance(301)
  expectEq(ns.sniperLot(2772, 600), 1, "an old search doesn't confirm")
end

return T

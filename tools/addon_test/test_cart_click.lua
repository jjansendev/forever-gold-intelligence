-- The cart-row click bug (2026-11-29, "clicking the in-game cart doesn't search the AH"): a click on a
-- Cart row must send exactly one SendSearchQuery whatever the client's throttle API does, and a click
-- that is refused must say why where you are looking (chat line, row flash and tooltip, /gi diag).
-- Root cause: ns.ahReady trusted C_AuctionHouse.IsThrottledMessageSystemReady() == false for good; a
-- client where it reads false and AUCTION_HOUSE_THROTTLED_SYSTEM_READY never comes refused every click
-- as "busy", and the refusal only reached the action bar's status line.
local T = {}

function T._data()
  return { v = 2, t = MOCK.time, vendor = {},
    markets = { horde = { t = MOCK.time - 600, items = { [2589] = "120,110,40,130,B" }, deals = {}, cross = {}, toVendor = {},
                          vendorFlips = {}, shopping = {}, watch = {}, recipes = {} } },
    cart = { { k = "c1", id = 2589, q = 20, max = 100, at = "horde", to = "neutral", s = 200, g = "cross" },
             { k = "c2", id = 7777, q = 3, max = 5000, at = "horde", to = "", s = 9000, g = "flip" },
             { k = "c3", id = 2772, q = 5, max = 300, at = "neutral", to = "horde", s = 500, g = "cross" } } }
end

local function searches()
  local n = 0
  for _, c in ipairs(MOCK.calls) do if c:find("^SendSearchQuery") then n = n + 1 end end
  return n
end

local function openCart(ns)
  MOCK.items[2589] = { name = "Linen Cloth", sell = 13 }
  MOCK.items[7777] = { name = "Odd Trinket", sell = 1, stack = 1 }
  GoldIntelDB.settings.ui = { guideDone = true }
  fire("AUCTION_HOUSE_SHOW")
  ns.shell.go("Cart")
  local p = ns.shell.page("Cart")
  p.list:SetHeight(600)
  p.list:Refresh()
  return p
end

-- the row button on screen for an item (the real ui.list row, clicked as the game would)
local function rowFor(p, id)
  for _, r in ipairs(p.list.rows) do if r.data and r.data.id == id and r:IsShown() then return r end end
  error("no row on screen for " .. tostring(id))
end
local function click(p, id) local r = rowFor(p, id); r:Click(); return r end

function T.click_sends_one_search_when_the_throttle_api_is_absent(ns)
  C_AuctionHouse.IsThrottledMessageSystemReady = nil
  local p = openCart(ns)
  click(p, 2589)
  expectEq(searches(), 1, "one search")
  expect(contains(MOCK.calls, "SendSearchQuery 2589"), "for the row's item")
  expect(ns.ah.target.id == 2589 and ns.ah.target.max == 100 and ns.ah.target.want == 20, "target = the cart line")
end

function T.click_sends_one_search_when_the_api_reads_false_and_ready_never_comes(ns)
  C_AuctionHouse.IsThrottledMessageSystemReady = function() return false end   -- at load, and for good
  local p = openCart(ns)
  click(p, 2589)
  expectEq(searches(), 1, "not refused for good: one search")
  expectEq(ns.throttle.overridden, 1, "the 'not ready' was let through and counted")
  MOCK.commodity[2589] = { { unitPrice = 90, quantity = 50 } }
  fire("COMMODITY_SEARCH_RESULTS_UPDATED", 2589)
  advance(5)
  click(p, 7777)
  expectEq(searches(), 2, "and the next click too, minutes later or not")
end

function T.click_sends_one_search_when_the_api_reads_true(ns)
  local p = openCart(ns)
  click(p, 2589)
  expectEq(searches(), 1)
  expectEq(ns.throttle.overridden, 0)
  expectEq(ns.press.refused, 0, "nothing refused")
end

function T.uncached_item_still_searches_and_asks_the_client_to_load_it(ns)
  local loads = {}
  C_Item.IsItemDataCachedByID = function(id) return id ~= 7777 end
  C_Item.RequestLoadItemDataByID = function(id) loads[#loads + 1] = id end
  local make = C_AuctionHouse.MakeItemKey
  C_AuctionHouse.MakeItemKey = function(id) if id == 7777 then return nil end return make(id) end
  local p = openCart(ns)
  click(p, 7777)
  expectEq(searches(), 1, "searched with the plain key")
  expect(contains(MOCK.calls, "SendSearchQuery 7777"), "for the item")
  expect(#loads == 1 and loads[1] == 7777, "the client was asked to load the item")
  expectEq(ns.ah.keyFallback, 1)
end

function T.second_click_while_a_search_is_in_flight_says_why_then_works(ns)
  local p = openCart(ns)
  click(p, 2589)
  expectEq(searches(), 1)
  -- the client's throttle now reads busy until the answer comes
  C_AuctionHouse.IsThrottledMessageSystemReady = function() return false end
  local printed = #MOCK.printed
  local row = click(p, 7777)
  expectEq(searches(), 1, "refused: no second search on its way")
  expectEq(ns.press.lastRefusal.why, "search in flight")
  expectEq(ns.press.lastRefusal.id, 7777, "the refusal names the item")
  expect(ns.ah.target.id == 2589, "the target stays the first item (GB-003)")
  -- said where you look: chat, the row (flash + tooltip line) and the action bar
  local said = false
  for i = printed + 1, #MOCK.printed do if MOCK.printed[i]:find("Odd Trinket: not searched") and MOCK.printed[i]:find("hasn't answered") then said = true end end
  expect(said, "a chat line says why")
  expect(row.flash:IsShown(), "the row flashes")
  advance(2)
  expect(not row.flash:IsShown(), "briefly")
  ns.shell.refresh()
  local tipped = false
  for _, t in ipairs(rowFor(p, 7777).data.tip or {}) do if t:find("Not searched") then tipped = true end end
  expect(tipped, "the row's tooltip says why")
  expect(ns.sell.message:find("hasn't answered"), "the bar too: " .. tostring(ns.sell.message))
  -- the answer comes: the next click goes (one search)
  MOCK.commodity[2589] = { { unitPrice = 90, quantity = 50 } }
  fire("COMMODITY_SEARCH_RESULTS_UPDATED", 2589)
  click(p, 7777)
  expectEq(searches(), 2, "works after the response")
  expectEq(ns.ah.target.id, 7777)
end

function T.no_answer_never_blocks_for_good(ns)
  local p = openCart(ns)
  C_AuctionHouse.IsThrottledMessageSystemReady = function() return false end
  fire("AUCTION_HOUSE_THROTTLED_MESSAGE_SENT")              -- a message the client never answers
  click(p, 2589)
  expectEq(searches(), 0, "refused while it is in flight")
  expectEq(ns.press.lastRefusal.why, "busy")
  advance(6)
  click(p, 2589)
  expectEq(searches(), 1, "a few seconds later it goes")
end

function T.a_dropped_message_holds_briefly(ns)
  local p = openCart(ns)
  fire("AUCTION_HOUSE_THROTTLED_MESSAGE_DROPPED")
  click(p, 2589)
  expectEq(searches(), 0)
  expectEq(ns.press.lastRefusal.why, "dropped")
  advance(2)
  click(p, 2589)
  expectEq(searches(), 1)
end

function T.search_box_option_and_buy_for_the_rows_quantity(ns)
  AuctionHouseFrame.SearchBar = { SearchBox = { SetText = function(_, t) MOCK.searchBoxText = t end } }
  GoldIntelDB.settings.blizzSearchText = true
  GoldIntelDB.cartBought = { c1 = 5 }
  local p = openCart(ns)
  click(p, 2589)
  expectEq(MOCK.searchBoxText, "Linen Cloth", "typed into Blizzard's search box")
  expectEq(ns.ah.target.want, 15, "the row's quantity left to buy")
  MOCK.commodity[2589] = { { unitPrice = 90, quantity = 50 } }
  fire("COMMODITY_SEARCH_RESULTS_UPDATED", 2589)
  local plan = ns.buyPlan()
  expect(plan and plan.qty == 15 and plan.id == 2589, "Buy buys 15")
  expectEq(ns.ah.nextLabel("Shopping"), "Buy 15x", "the button says exactly how many")
  -- a refused click types the name too (it is no AH request)
  C_AuctionHouse.IsThrottledMessageSystemReady = function() return false end
  fire("AUCTION_HOUSE_THROTTLED_MESSAGE_SENT")
  click(p, 7777)
  expectEq(MOCK.searchBoxText, "Odd Trinket")
end

function T.other_house_rows_stay_visible_under_the_to_buy_here_chip(ns)
  local p = openCart(ns)
  GoldIntelDB.settings.ui.filters.Shopping = { here = true }
  local rows = ns.shell.filterRows("Shopping", ns.ahRows("Shopping"))
  local ids = {}
  for _, r in ipairs(rows) do if not r.header then ids[#ids + 1] = r.id end end
  expectEq(#ids, 2, "the two lines bought here: " .. table.concat(ids, ","))
  expect(p ~= nil)
end

function T.ah_closed_click_says_open_it(ns)
  local p = openCart(ns)
  fire("AUCTION_HOUSE_CLOSED")
  ns.shell.go("Cart")
  p.list:Refresh()
  AuctionHouseFrame:Hide()
  rowFor(p, 2589):Click()
  expectEq(searches(), 0)
  expectEq(ns.press.lastRefusal.why, "ah closed")
  expect(contains(MOCK.printed, "Open the Auction House first"), "said in chat")
end

function T.diag_ends_with_press_throttle_and_last_refusal(ns)
  local p = openCart(ns)
  click(p, 2589)
  C_AuctionHouse.IsThrottledMessageSystemReady = function() return false end
  click(p, 7777)                                              -- refused: in flight
  local n = #MOCK.printed
  SlashCmdList.GOLDINTEL("diag")
  local out = {}
  for i = n + 1, #MOCK.printed do out[#out + 1] = MOCK.printed[i] end
  -- last: the last search and what it got (the 2026-11-29 cartgame fix: "I can't see it come up")
  expect(out[#out]:find("last search: Linen Cloth %(item 2589%)") and out[#out]:find("waiting for the answer"), out[#out])
  local last = out[#out - 1]
  expect(last:find("last refusal: SendSearchQuery, why: search in flight") and last:find("item 7777"), last)
  expect(out[#out - 2]:find("last AH request: SendSearchQuery"), out[#out - 2])
  expect(out[#out - 3]:find("AH throttle API: present, now false"), out[#out - 3])
  expect(out[#out - 4]:find("presses: %d+, AH requests sent: 1, refused: 1"), out[#out - 4])
end

return T

-- One hardware press, one Auction House request (GI-016, GI-034, GI-071, GI-072; P1-06).
-- Every flow is driven through the real entry points (buttons, rows, key bindings, slash) and the
-- AH calls the mock records are counted.
local T = {}

function T._data()
  return { v = 1, t = MOCK.time, vendor = {},
    markets = {
      horde = { t = MOCK.time - 600, items = { [2589] = "120,110,40,130,", [2772] = "500,480,10,520,", [6000] = "5000,4800,2,5200," },
                deals = { { id = 2589, n = "Linen Cloth", b = 100, u = 20, s = 130, p = 400 } },
                shopping = {}, watch = { 2772, 6000 }, recipes = {} },
    } }
end

-- every AH request the mock saw
local AH = { "ReplicateItems", "SendSearchQuery", "SendBrowseQuery", "RequestMoreBrowseResults", "QueryOwnedAuctions",
             "PostItem", "PostCommodity", "ConfirmPost", "CancelAuction", "PlaceBid", "StartCommoditiesPurchase",
             "ConfirmCommoditiesPurchase", "StartSearch" }
local function ahCalls()
  local n = 0
  for _, c in ipairs(MOCK.calls) do
    for _, p in ipairs(AH) do if c:sub(1, #p) == p then n = n + 1; break end end
  end
  return n
end

local function setup()
  MOCK.items[2589] = { name = "Linen Cloth", sell = 13, stack = 20 }
  MOCK.items[2772] = { name = "Iron Ore", sell = 50, stack = 20 }
  MOCK.items[6000] = { name = "Green Bracers", sell = 400, stack = 1, classID = 4 }
  for id, i in pairs(MOCK.items) do GoldIntelDB.items[id] = { name = i.name, sell = i.sell, stack = i.stack } end
  MOCK.bags[0] = { [1] = { itemID = 2589, stackCount = 20, quality = 1 }, [2] = { itemID = 6000, stackCount = 1, quality = 2 } }
  -- Blizzard's AH search bar, to prove Gold Intel no longer drives it
  AuctionHouseFrame.SearchBar = { SearchBox = { SetText = function(_, t) MOCK.searchBoxText = t end },
                                  StartSearch = function() table.insert(MOCK.calls, "StartSearch") end }
  AuctionHouseFrame.SetDisplayMode = function() table.insert(MOCK.calls, "SetDisplayMode") end
end

function T.idling_at_the_ah_makes_no_requests(ns)
  setup()
  GoldIntelDB.settings.autoScan = true                  -- the reminder only
  GoldIntelDB.account.lastReplicateT = 0
  MOCK.browse = { { itemKey = { itemID = 2589 }, minPrice = 50, totalQuantity = 3 }, { itemKey = { itemID = 2772 }, minPrice = 40, totalQuantity = 3 },
                  { itemKey = { itemID = 6000 }, minPrice = 300, totalQuantity = 1 } }
  fire("AUCTION_HOUSE_SHOW")
  advance(5)
  expectEq(ahCalls(), 0, "opening the AH sends nothing (no auto-scan, no owned-auctions query)")
  -- start the sniper and a quick scan (one press each), then let results arrive and idle 20 minutes
  press(ns.sniperStart)
  fire("AUCTION_HOUSE_BROWSE_RESULTS_UPDATED")
  press(ns.ah.quickStart)
  MOCK.commodity[2772] = { { unitPrice = 400, quantity = 2 } }
  fire("COMMODITY_SEARCH_RESULTS_UPDATED", 2772)
  local afterPresses = ahCalls()
  expectEq(afterPresses, 2, "two presses, two requests")
  advance(20 * 60)
  fire("AUCTION_HOUSE_BROWSE_RESULTS_ADDED")
  fire("AUCTION_HOUSE_BROWSE_FAILURE")
  advance(60)
  expectEq(ahCalls(), afterPresses, "idling at the AH makes 0 requests (sniper, quick scan, rescans)")
  expect(ns.press.refused == 0 or ns.press.lastRefusal.why == "no press", "nothing even tried with a press")
end

function T.every_flow_is_one_request_per_press(ns)
  setup()
  GoldIntelDB.account.lastReplicateT = 0
  fire("AUCTION_HOUSE_SHOW")
  ns.shell.go("Buy", 1)
  local function one(what, fn, ...)
    local before, id = ahCalls(), ns.press.id
    fn(...)
    expectEq(ahCalls() - before, 1, what .. ": one request")
    expectEq(ns.press.perPress[ns.press.id], 1, what .. ": counted once for this press")
    expect(ns.press.id == id + 1, what .. ": was a press")
  end
  one("scan button", function() GoldIntelAHScanButton:Click() end)
  fire("REPLICATE_ITEM_LIST_UPDATE"); advance(1)
  one("search next (key)", GoldIntel_SearchNext)
  one("row click", function()
    local list = ns.shell.page and ns.shell.page().list
    if list and list.rows and list.rows[1] then list.rows[1]:Click() else press(ns.ah.search, 2589, 100) end
  end)
  MOCK.commodity[2589] = { { unitPrice = 95, quantity = 10 } }
  fire("COMMODITY_SEARCH_RESULTS_UPDATED", 2589)
  one("buy (quote)", GoldIntel_BuyNext)
  fire("COMMODITY_PRICE_UPDATED", 95, 950)
  one("buy (confirm)", GoldIntel_BuyNext)
  fire("COMMODITY_PURCHASE_SUCCEEDED")
  ns.shell.go("Sell")
  one("post next: search first", GoldIntel_PostNext)
  MOCK.itemResults[6000] = { { auctionID = 77, buyoutAmount = 4900, quantity = 1 } }
  fire("ITEM_SEARCH_RESULTS_UPDATED", { itemID = 6000 })
  one("post next: post", GoldIntel_PostNext)
  fire("AUCTION_HOUSE_AUCTION_CREATED", 1)
  ns.shell.go("Auctions")
  one("my auctions: read the list", GoldIntel_CancelNext)
  expect(contains(MOCK.calls, "QueryOwnedAuctions"), "asked on the press")
  MOCK.owned = { { auctionID = 501, itemKey = { itemID = 2589 }, quantity = 20, buyoutAmount = 150, status = 0 } }
  fire("OWNED_AUCTIONS_UPDATED")
  one("cancel next (linen was searched: 95c < yours)", GoldIntel_CancelNext)
  expect(contains(MOCK.calls, "CancelAuction 501"), "cancelled")
  fire("AUCTION_CANCELED", 501)
  one("quick scan (slash)", function() SlashCmdList.GOLDINTEL("quick") end)
  one("quick scan next (bar)", function() ns.shell.go("Buy", 1); local bar = GoldIntelFrame.bar; bar.alt:Click() end)
  one("sniper (key)", GoldIntel_SniperToggle)
  MOCK.browse = { { itemKey = { itemID = 3575 }, minPrice = 5, totalQuantity = 1 }, { itemKey = { itemID = 3576 }, minPrice = 5, totalQuantity = 1 },
                  { itemKey = { itemID = 3577 }, minPrice = 5, totalQuantity = 1 } }
  MOCK.browseShown = 2
  fire("AUCTION_HOUSE_BROWSE_RESULTS_UPDATED")
  ns.shell.go("Snipe")
  one("sniper next page", GoldIntel_NextAction)
  for p, n in pairs(ns.press.perPress) do expect(n <= 1, "press " .. p .. " sent " .. n) end
end

function T.a_press_sends_one_request_never_two(ns)
  setup()
  fire("AUCTION_HOUSE_SHOW")
  press(function()
    expect(ns.ah.search(2589, 100), "the first goes")
    local ok, why = ns.ah.search(2772, 400)
    expect(not ok and why == "one per press", "the second is refused: " .. tostring(why))
  end)
  local n = 0
  for _, c in ipairs(MOCK.calls) do if c:find("^SendSearchQuery") then n = n + 1 end end
  expectEq(n, 1)
  expect(ns.sell.message:find("One Auction House request per press"), ns.sell.message)
  local ok, why = ns.ah.search(2772)
  expect(not ok and why == "no press", "outside a press: refused")
end

function T.search_is_one_query_and_leaves_blizzards_ah_alone(ns)
  setup()
  fire("AUCTION_HOUSE_SHOW")
  press(ns.ah.search, 2589, 100)
  expect(contains(MOCK.calls, "SendSearchQuery 2589"), "the addon's item query")
  expect(not contains(MOCK.calls, "StartSearch") and not contains(MOCK.calls, "SetDisplayMode"), "Blizzard's AH frame untouched (GI-071)")
  expect(MOCK.searchBoxText == nil, "search box untouched by default")
  GoldIntelDB.settings.blizzSearchText = true
  press(ns.ah.search, 2772)
  expectEq(MOCK.searchBoxText, "Iron Ore", "opt-in: only the text is typed in")
  expect(not contains(MOCK.calls, "StartSearch"), "still no second query")
end

function T.throttle_busy_waits_for_the_next_press(ns)
  setup()
  fire("AUCTION_HOUSE_SHOW")
  -- busy = the API reads "not ready" while a message is in flight (a throttle SENT without its answer);
  -- a "not ready" with nothing in flight is advisory only (cart-row fix, test_cart_click.lua)
  C_AuctionHouse.IsThrottledMessageSystemReady = function() return false end
  fire("AUCTION_HOUSE_THROTTLED_MESSAGE_SENT")
  press(ns.ah.search, 2589, 100)
  expect(not contains(MOCK.calls, "SendSearchQuery 2589"), "not sent while the AH is busy")
  expect(ns.sell.message:find("busy"), ns.sell.message)
  expectEq(ns.press.sent, 0, "the press's request wasn't spent")
  C_AuctionHouse.IsThrottledMessageSystemReady = function() return true end
  press(ns.ah.search, 2589, 100)
  expect(contains(MOCK.calls, "SendSearchQuery 2589"), "the next press sends it")
end

function T.forbidden_search_stops_quick_scan_and_is_recorded(ns)
  setup()
  fire("AUCTION_HOUSE_SHOW")
  MOCK.forbid.SendSearchQuery = true
  press(ns.ah.quickStart)
  expect(ns.ah.quick == nil and GoldIntelDB.settings.quickScanBlocked, "quick scan stopped")
  -- GB-125: and not offered again: the next Quick scan press sends nothing
  local before = #MOCK.calls
  press(ns.ah.quickStart)
  expectEq(#MOCK.calls, before, "blocked: no new search")
  local b = GoldIntelDB.diagnostics.blocked
  expect(b and b[1].event == "ADDON_ACTION_FORBIDDEN" and b[1].fn:find("SendSearchQuery") and b[1].press, "recorded, during a press")
  expect(contains(MOCK.printed, "doesn't let addons search"), "explained")
end

function T.press_errors_still_reach_the_game_and_reset(ns)
  local ok = pcall(press, function() error("boom") end)
  expect(not ok, "the error propagates")
  expectEq(ns.press.depth, 0, "press state reset")
  expect(not ns.canRequest(), "no request outside a press afterwards")
end

return T

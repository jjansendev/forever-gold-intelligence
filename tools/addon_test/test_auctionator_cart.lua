-- SPEC-2 A7 (acceptance 4): "To Auctionator" turns this house's cart lines into the shopping list "Gold Intel".
-- MOCK Auctionator: a small stand-in that keeps lists, logs every call and writes search strings in the format its
-- source documents (name in quotes, then fields split by ";", maxPrice in gold, quantity last). The real API is
-- confirmed in the client (docs/RELEASE_CHECKLIST.md).
local T = {}

function T._data()
  return { v = 2, t = MOCK.time, vendor = {},
    markets = { horde = { t = MOCK.time - 600, items = {}, deals = {}, cross = {}, toVendor = {}, vendorFlips = {}, shopping = {},
                          watch = {}, recipes = {} } },
    cart = {
      { k = "c1", id = 2589, q = 20, max = 100, at = "horde", to = "neutral", s = 200, g = "cross" },
      { k = "c2", id = 2589, q = 5, max = 100, at = "horde", to = "neutral", s = 200, g = "cross" },      -- same item and limit: merged
      { k = "c3", id = 2589, q = 4, max = 90, at = "horde", to = "neutral", s = 200, g = "cross" },       -- another limit: its own line
      { k = "c4", id = 7777, q = 3, max = 123457, at = "horde", to = "", s = 9000, g = "flip" },          -- 12g 34s 57c
      { k = "c5", id = 2772, q = 5, max = 300, at = "neutral", to = "horde", s = 500, g = "cross" },      -- the other house
      { k = "c6", id = 4306, q = 2, max = 150, at = "horde", to = "", s = 1, g = "flip" },                -- bought already
    } }
end

local function cart(ns, extra)
  for _, c in ipairs(extra or {}) do c.at = c.at or "horde"; c.g = c.g or "flip"; table.insert(GoldIntelData.cart, c) end
end

local function items()
  MOCK.items[2589] = { name = "Linen Cloth", sell = 13 }
  MOCK.items[7777] = { name = "Odd Trinket", sell = 1, stack = 1 }
  MOCK.items[2772] = { name = "Iron Ore", sell = 50 }
  MOCK.items[4306] = { name = "Silk Cloth", sell = 150 }
end

-- a stand-in Auctionator.API.v1; returns the state it keeps
local function mockAuctionator(opts)
  opts = opts or {}
  local st = { lists = { ["Mine"] = { "\"Mithril Bar\";;;;;;;;;;;#;;" }, ["Gold Intel"] = opts.old }, calls = {} }
  local function log(f, ...) st.calls[#st.calls + 1] = f .. ":" .. tostring((...)) end
  local v1 = {}
  function v1.ConvertToSearchString(id, t)
    log("ConvertToSearchString", id)
    if type(t) ~= "table" or type(t.searchString) ~= "string" then error("Contact the maintainer of " .. tostring(id) .. " to resolve this problem. Details: Usage") end
    if opts.refuseName and t.searchString == opts.refuseName then error("Contact the maintainer of " .. id .. " to resolve this problem. Details: nope") end
    return table.concat({ t.isExact and ('"' .. t.searchString .. '"') or t.searchString, t.categoryKey or "", "", "", "", "", "", "",
      "", tostring(t.maxPrice and t.maxPrice / 10000 or ""), "", tostring(t.tier or "#"), "", tostring(t.quantity or "") }, ";")
  end
  function v1.ConvertFromSearchString(id, s)
    log("ConvertFromSearchString", id)
    local f = {}
    for part in (s .. ";"):gmatch("([^;]*);") do f[#f + 1] = part end
    local q = f[1]
    return { searchString = (q:gsub('^"(.*)"$', "%1")), isExact = q:match('^".*"$') ~= nil, categoryKey = f[2],
             maxPrice = (tonumber(f[10]) or 0) * 10000 ~= 0 and (tonumber(f[10]) or 0) * 10000 or nil, quantity = tonumber(f[14]) }
  end
  function v1.GetShoppingListItems(id, name)
    log("GetShoppingListItems", name)
    if not st.lists[name] then error("List does not exist: " .. name) end
    return st.lists[name]
  end
  function v1.CreateShoppingList(id, name, strings)
    log("CreateShoppingList", name)
    if opts.createFails then error("Contact the maintainer of GoldIntel to resolve this problem. Details: boom") end
    local copy = {}
    for i, s in ipairs(strings) do copy[i] = opts.tamper and opts.tamper(i, s) or s end
    st.lists[name] = copy
  end
  function v1.DeleteShoppingListItem(id, name, str)
    log("DeleteShoppingListItem", name)
    local l = st.lists[name] or error("List does not exist: " .. name)
    for i, s in ipairs(l) do if s == str then table.remove(l, i); return end end
    error("Item does not exist: " .. tostring(str))
  end
  function v1.AlterShoppingListItem(id, name, old, new)
    log("AlterShoppingListItem", name)
    local l = st.lists[name] or error("List does not exist: " .. name)
    for i, s in ipairs(l) do if s == old then l[i] = new; return end end
    error("Item does not exist: " .. tostring(old))
  end
  v1.GetAuctionPriceByItemID = function() end
  v1.GetAuctionAgeByItemID = function() end
  v1.RegisterForDBUpdate = function() end
  for _, f in ipairs(opts.without or {}) do v1[f] = nil end
  Auctionator = { API = { v1 = v1 } }
  return st
end

local function tab(shown, visible)
  AuctionatorShoppingFrame = { IsShown = function() return shown end, IsVisible = function() return visible end }
end

local function guard(fn)
  return function(ns)
    local ok, e = pcall(function() items(); fn(ns) end)
    Auctionator, AuctionatorShoppingFrame = nil, nil
    if not ok then error(e, 0) end
  end
end

local function open(ns)
  GoldIntelDB.settings.ui = { guideDone = true }
  GoldIntelDB.cartBought = { c6 = 2 }                           -- Silk Cloth is bought already
  fire("AUCTION_HOUSE_SHOW")
  expectEq(ns.currentKindForTest and ns.currentKindForTest() or ns.data.currentKind(), "horde", "the Horde house is open")
end

local function searches()
  local n = 0
  for _, c in ipairs(MOCK.calls) do if c:find("^SendSearchQuery") or c:find("Browse") then n = n + 1 end end
  return n
end
local function said(pat) return contains(MOCK.printed, pat) end
local function lastSaid() return MOCK.printed[#MOCK.printed] or "" end

-- ── what is sent ────────────────────────────────────────────────────────────

T.sends_this_houses_lines_with_exact_name_quantity_left_and_limit = guard(function(ns)
  local st = mockAuctionator(); tab(false, false); open(ns)
  GoldIntelDB.cartBought = { c1 = 5, c6 = 2 }                    -- 15 + 5 of Linen Cloth left; Silk is done
  expect(ns.atrCartSend() == true, "sent: " .. lastSaid())
  local l = st.lists["Gold Intel"]
  expectEq(#l, 3, "Linen at 100 (merged), Linen at 90, the trinket; not the neutral line, not the bought one")
  expectEq(l[1], '"Linen Cloth";;;;;;;;;0.01;;#;;20', "exact name, limit 100c = 0.01g, 15 + 5 left")
  expectEq(l[2], '"Linen Cloth";;;;;;;;;0.009;;#;;4', "another limit stays its own line")
  expectEq(l[3], '"Odd Trinket";;;;;;;;;12.3457;;#;;3', "12g 34s 57c to the copper")
  expect(said('Sent 3 items to Auctionator\'s shopping list "Gold Intel"'), lastSaid())
  expect(said("searches when you open the list"), "tells the player when it searches")
end)

T.a_limit_is_exact_to_the_copper_for_awkward_amounts = guard(function(ns)
  local st = mockAuctionator(); tab(false, false); open(ns)
  local amounts = { 1, 7, 33, 99, 101, 12345, 70001, 123457, 3333333, 99999999, 1234567891, 4999999999 }
  GoldIntelData.cart = {}
  for i, c in ipairs(amounts) do
    MOCK.items[9000 + i] = { name = "Test Item " .. i }
    table.insert(GoldIntelData.cart, { k = "x" .. i, id = 9000 + i, q = i, max = c, at = "horde", g = "flip" })
  end
  expect(ns.atrCartSend() == true, "every limit round-trips: " .. lastSaid())
  expectEq(#st.lists["Gold Intel"], #amounts)
  expect(not said("doesn't match"), "no mismatch reported")
  for i, c in ipairs(amounts) do
    local t = Auctionator.API.v1.ConvertFromSearchString("t", st.lists["Gold Intel"][i])
    expectEq(math.floor(t.maxPrice + 0.5), c, "limit " .. c)
    expectEq(t.quantity, i)
  end
end)

T.equal_item_and_limit_merge_but_different_limits_stay_apart = guard(function(ns)
  local st = mockAuctionator(); tab(false, false); open(ns)
  expect(ns.atrCartSend())
  local l = st.lists["Gold Intel"]
  local linen = 0
  for _, s in ipairs(l) do if s:find('^"Linen Cloth"') then linen = linen + 1 end end
  expectEq(linen, 2, "two Linen lines: limit 100 (20 = 15 + 5... 20 + 5) and limit 90")
  expectEq(l[1], '"Linen Cloth";;;;;;;;;0.01;;#;;25', "20 + 5 at the same limit")
end)

-- ── lines that are left out, and said ───────────────────────────────────────

T.gear_variants_are_left_out_not_searched_by_the_plain_name = guard(function(ns)
  cart(ns, { { k = "v1", id = 5001, q = 1, max = 500, v = "sfx:-7", sx = -7 }, { k = "v2", id = 5002, q = 1, max = 500, v = "bz:12" } })
  MOCK.items[5001] = { name = "Cloak" }; MOCK.items[5002] = { name = "Ring" }
  local st = mockAuctionator(); tab(false, false); open(ns)
  expect(ns.atrCartSend(), lastSaid())
  for _, s in ipairs(st.lists["Gold Intel"]) do expect(not s:find("Cloak") and not s:find("Ring"), "no variant line: " .. s) end
  expect(said("Left out: Cloak, Ring"), lastSaid())
  expect(said("one gear variant"), lastSaid())
end)

T.unloaded_names_and_names_the_api_cannot_carry_are_left_out = guard(function(ns)
  cart(ns, { { k = "u1", id = 5003, q = 1, max = 500 }, { k = "u2", id = 5004, q = 1, max = 500 }, { k = "u3", id = 5005, q = 1, max = 500 },
             { k = "u4", id = 5006, q = 1, max = 500 }, { k = "u5", id = 5007, q = 1, max = 500 } })
  MOCK.items[5003] = { name = "Never Seen", uncached = true }
  MOCK.items[5004] = { name = "Semi;colon" }
  MOCK.items[5005] = { name = 'Quote"d' }
  MOCK.items[5006] = { name = "Caret^Name" }
  MOCK.items[5007] = { name = "Fine Name" }
  local st = mockAuctionator(); tab(false, false); open(ns)
  expect(ns.atrCartSend(), lastSaid())
  local all = table.concat(st.lists["Gold Intel"], "\n")
  expect(all:find("Fine Name") and not all:find("Never") and not all:find("Semi") and not all:find("Quote") and not all:find("Caret"), all)
  expect(said("name not loaded yet"), lastSaid())
  expect(said("name Auctionator can't search for"), lastSaid())
  expectEq(#st.lists["Gold Intel"], 4, "Linen x2, trinket, Fine Name")
end)

T.a_line_without_a_limit_is_left_out_and_no_limit_is_invented = guard(function(ns)
  cart(ns, { { k = "n1", id = 5008, q = 4, max = 0 } })
  MOCK.items[5008] = { name = "No Limit Item" }
  local st = mockAuctionator(); tab(false, false); open(ns)
  expect(ns.atrCartSend(), lastSaid())
  for _, s in ipairs(st.lists["Gold Intel"]) do expect(not s:find("No Limit"), s) end
  expect(said("No Limit Item %(no price limit%)"), lastSaid())
end)

T.two_cart_items_with_one_name_are_left_out_because_one_exact_search_matches_both = guard(function(ns)
  cart(ns, { { k = "t1", id = 5009, q = 1, max = 500 }, { k = "t2", id = 5010, q = 1, max = 500 } })
  MOCK.items[5009] = { name = "Twin" }; MOCK.items[5010] = { name = "Twin" }
  local st = mockAuctionator(); tab(false, false); open(ns)
  expect(ns.atrCartSend(), lastSaid())
  for _, s in ipairs(st.lists["Gold Intel"]) do expect(not s:find("Twin"), s) end
  expect(said("another cart item has the same name"), lastSaid())
end)

T.a_line_the_api_refuses_is_left_out_and_the_rest_goes = guard(function(ns)
  local st = mockAuctionator({ refuseName = "Odd Trinket" }); tab(false, false); open(ns)
  expect(ns.atrCartSend(), lastSaid())
  expectEq(#st.lists["Gold Intel"], 2)
  expect(said("Odd Trinket %(Auctionator refused it%)"), lastSaid())
end)

-- ── no auction house request, no other list ─────────────────────────────────

T.no_auction_house_request_is_made_and_the_presses_request_stays_free = guard(function(ns)
  mockAuctionator(); tab(false, false); open(ns)
  local before, sent = searches(), ns.press.sent
  local stillFree
  press(function()
    expect(ns.atrCartSend() == true, lastSaid())
    stillFree = ns.canRequest()
    local ok = ns.ahRequest("test", function() end)
    expect(ok == true, "the press can still send its one request after the list was sent")
  end)
  expectEq(ns.press.sent, sent + 1, "only the test's own request counted")
  expect(stillFree, "the press's token was not consumed")
  -- outside a press, the same send makes no request either
  local s2 = ns.press.sent
  expect(ns.atrCartSend() == true)
  expectEq(ns.press.sent, s2, "ahRequest never called")
  expectEq(searches(), before, "no search, browse or query call at all")
end)

T.only_gold_intel_is_ever_named_other_lists_stay_as_they_were = guard(function(ns)
  local st = mockAuctionator({ old = { "old line" } }); tab(false, false); open(ns)
  local mine = { st.lists["Mine"][1] }
  local mineRef = st.lists["Mine"]
  expect(ns.atrCartSend())
  expect(st.lists["Mine"] == mineRef and #mineRef == #mine and mineRef[1] == mine[1], "the other list is the same table, same lines")
  for _, c in ipairs(st.calls) do
    if c:find("^CreateShoppingList") or c:find("^GetShoppingListItems") then expect(c:find(":Gold Intel$"), "only Gold Intel: " .. c) end
  end
  expect(st.lists["Gold Intel"][1] ~= "old line", "the Gold Intel list was replaced by the cart")
  expect(said("replaced the earlier one"), lastSaid())
end)

T.nothing_to_send_leaves_an_existing_gold_intel_list_alone = guard(function(ns)
  local st = mockAuctionator({ old = { "keep me" } }); tab(false, false); open(ns)
  GoldIntelDB.cartBought = { c1 = 20, c2 = 5, c3 = 4, c4 = 3, c6 = 2 }
  expect(ns.atrCartSend() == false)
  expectEq(st.lists["Gold Intel"][1], "keep me", "untouched")
  for _, c in ipairs(st.calls) do expect(not c:find("^CreateShoppingList"), "no create call") end
  expect(said("Nothing to send") and said("left as it was"), lastSaid())
end)

T.nothing_to_send_when_every_line_is_left_out_says_why = guard(function(ns)
  local st = mockAuctionator({ old = { "keep me" } }); tab(false, false); open(ns)
  GoldIntelData.cart = { { k = "v1", id = 5001, q = 1, max = 500, v = "sfx:-7", sx = -7, at = "horde", g = "flip" } }
  MOCK.items[5001] = { name = "Cloak" }
  expect(ns.atrCartSend() == false)
  expectEq(st.lists["Gold Intel"][1], "keep me")
  expect(said("Cloak"), lastSaid())
end)

-- ── when it refuses ─────────────────────────────────────────────────────────

T.refused_while_the_shopping_tab_is_shown_or_visible = guard(function(ns)
  local st = mockAuctionator({ old = { "keep me" } }); open(ns)
  for _, case in ipairs({ { true, false }, { false, true }, { true, true } }) do
    tab(case[1], case[2])
    expect(ns.atrCartSend() == false, "refused")
    expect(said("Shopping tab is open"), lastSaid())
  end
  expectEq(st.lists["Gold Intel"][1], "keep me", "nothing created or changed")
  for _, c in ipairs(st.calls) do expect(not c:find("^CreateShoppingList"), "no create call") end
  tab(false, false)
  expect(ns.atrCartSend() == true, "hidden: sent")
end)

T.refused_when_the_frame_cannot_be_found_while_the_ah_is_open = guard(function(ns)
  local st = mockAuctionator({ old = { "keep me" } }); open(ns)
  AuctionatorShoppingFrame = nil
  expect(ns.atrCartSend() == false)
  expect(said("can't tell whether Auctionator's Shopping tab is open"), lastSaid())
  AuctionatorShoppingFrame = {}                                -- a frame that can't be asked
  expect(ns.atrCartSend() == false)
  expectEq(st.lists["Gold Intel"][1], "keep me")
end)

T.refused_without_an_open_auction_house = guard(function(ns)
  local st = mockAuctionator(); tab(false, false)
  GoldIntelDB.settings.ui = { guideDone = true }
  expect(ns.atrCartSend() == false)
  expect(said("Open the Auction House first"), lastSaid())
  expect(st.lists["Gold Intel"] == nil)
end)

T.without_auctionator_or_with_part_of_its_api_nothing_errors = guard(function(ns)
  Auctionator = nil
  expect(not ns.atrCartAvailable(), "no Auctionator: no button")
  expect(ns.atrCartSend() == false and said("aren't available"), lastSaid())
  mockAuctionator({ without = { "GetShoppingListItems" } })
  expect(not ns.atrCartAvailable(), "a missing function: no button")
  expect(ns.atrCartSend() == false)
  mockAuctionator()
  expect(ns.atrCartAvailable(), "all four there")
end)

-- ── read back ───────────────────────────────────────────────────────────────

T.a_list_that_comes_back_different_is_never_called_a_success = guard(function(ns)
  local st = mockAuctionator({ tamper = function(i, s) if i == 3 then return (s:gsub("12.3457", "12.3456")) end return s end })
  tab(false, false); open(ns)
  expect(ns.atrCartSend() == false, "not a success")
  expect(said("doesn't match the cart") and said("Odd Trinket"), lastSaid())
  expect(not said("^.-Sent %d"), "never says Sent")
  expect(contains(MOCK.printed, "Check it in Auctionator"), lastSaid())
end)

T.a_list_with_a_line_missing_or_extra_is_reported = guard(function(ns)
  local cut = mockAuctionator({ tamper = function(i, s) return s end }); tab(false, false); open(ns)
  local create = Auctionator.API.v1.CreateShoppingList
  Auctionator.API.v1.CreateShoppingList = function(id, name, strings)
    create(id, name, strings)
    table.remove(cut.lists[name], 1); table.insert(cut.lists[name], '"Surprise";;;;;;;;;;;#;;1')
  end
  expect(ns.atrCartSend() == false)
  expect(said("Linen Cloth") and said("1 unexpected line"), lastSaid())
end)

T.an_error_from_create_is_reported_not_swallowed = guard(function(ns)
  mockAuctionator({ createFails = true }); tab(false, false); open(ns)
  expect(ns.atrCartSend() == false)
  expect(said("Auctionator refused the list") and said("boom"), lastSaid())
  expect(not said("Sent %d"), "no success claim")
end)

-- ── the button ──────────────────────────────────────────────────────────────

T.the_cart_page_shows_the_button_only_when_the_list_api_exists = guard(function(ns)
  tab(false, false); open(ns)
  ns.shell.go("Cart"); ns.shell.refresh()
  local p = ns.shell.page("Cart")
  expect(p.atr ~= nil and not p.atr:IsShown(), "no Auctionator: hidden")
  mockAuctionator({ without = { "CreateShoppingList" } }); ns.shell.refresh()
  expect(not p.atr:IsShown(), "part of the API: hidden")
  local st = mockAuctionator(); ns.shell.refresh()
  expect(p.atr:IsShown(), "shown")
  expect(p.atr.tip and p.atr.tip:find("Gold Intel"), "says what it does")
  local before = searches()
  p.atr:Click()
  expect(st.lists["Gold Intel"] and #st.lists["Gold Intel"] == 3, "one click made the list")
  expectEq(searches(), before, "and sent no request")
  ns.shell.go("Buy"); ns.shell.refresh()
  expect(ns.shell.page("Buy").atr == nil, "only the Cart page has it")
end)

-- ── review fixes: what the player must know before buying (items 7 and 8) ──────────────────────────────

T.success_says_which_house_and_warns_about_the_limit_and_the_cart = guard(function(ns)
  mockAuctionator(); tab(false, false); open(ns)
  expect(ns.atrCartSend() == true, lastSaid())
  expect(said("Horde"), "which house the list is for")
  expect(said("cheapest unit"), "the limit is for the cheapest unit only")
  expect(said("check the total"), "check the total before buying")
  expect(said("taken off the Gold Intel cart and off this list"), "units bought come off the cart and the list")
  expect(not said("lower the cart"), "no need to lower the cart by hand")
end)

T.nothing_to_send_with_an_old_list_warns_it_still_holds_old_lines = guard(function(ns)
  mockAuctionator({ old = { "keep me" } }); tab(false, false); open(ns)
  GoldIntelDB.cartBought = { c1 = 20, c2 = 5, c3 = 4, c4 = 3, c6 = 2 }
  expect(ns.atrCartSend() == false)
  expect(said("earlier lines") and said("don't buy from it"), lastSaid())
end)

T.the_button_tip_carries_the_same_warnings = guard(function(ns)
  mockAuctionator({ without = { "AlterShoppingListItem" } })
  expect(ns.atrCartTip and ns.atrCartTip():find("cheapest unit", 1, true) and ns.atrCartTip():find("not taken off", 1, true), "tip")
  mockAuctionator()
  expect(ns.atrCartTip():find("taken off the cart and the list", 1, true), ns.atrCartTip())
end)

-- ── purchases check lines off the list ─────────────────────────────────────────────────────────────────

-- what Auctionator's own buy dialog does for a commodity: confirm, then the game says it went through
local function auctionatorBuys(id, qty)
  C_AuctionHouse.ConfirmCommoditiesPurchase(id, qty)
  fire("COMMODITY_PURCHASE_SUCCEEDED")
end

T.a_purchase_in_auctionator_lowers_its_line_then_takes_it_off = guard(function(ns)
  local st = mockAuctionator(); tab(false, false); open(ns)
  expect(ns.atrCartSend() == true, lastSaid())
  tab(true, true)                                                   -- buying from the Shopping tab
  local before = searches()
  auctionatorBuys(2589, 5)
  expectEq(GoldIntelDB.cartBought.c1, 5, "counted toward the cart")
  local l = st.lists["Gold Intel"]
  expectEq(l[1], '"Linen Cloth";;;;;;;;;0.01;;#;;20', "25 - 5 left at limit 100")
  expectEq(l[2], '"Linen Cloth";;;;;;;;;0.009;;#;;4', "the other limit's line is untouched")
  expect(said("Linen Cloth now 20 left"), lastSaid())
  expect(ns.sell.message:find("outside Gold Intel"), ns.sell.message)
  auctionatorBuys(2589, 20)
  expectEq(#st.lists["Gold Intel"], 2, "the line at 100 is done: off the list")
  expect(not st.lists["Gold Intel"][1]:find("0.01;", 1, true), st.lists["Gold Intel"][1])
  expect(said("Linen Cloth is bought, taken off the list"), lastSaid())
  expectEq(searches(), before, "editing the list sent no AH request")
  expect(st.lists["Mine"][1] == "\"Mithril Bar\";;;;;;;;;;;#;;", "other lists are never touched")
end)

T.without_auctionators_edit_functions_the_list_stays_and_the_cart_still_counts = guard(function(ns)
  local st = mockAuctionator({ without = { "DeleteShoppingListItem" } }); tab(false, false); open(ns)
  expect(ns.atrCartSend() == true, lastSaid())
  expect(said("not taken off"), "says the list won't follow")
  local copy = {}
  for i, s in ipairs(st.lists["Gold Intel"]) do copy[i] = s end
  auctionatorBuys(2589, 5)
  expectEq(GoldIntelDB.cartBought.c1, 5, "the cart still counts it")
  for i, s in ipairs(copy) do expectEq(st.lists["Gold Intel"][i], s) end
end)

T.a_purchase_at_another_house_or_not_confirmed_leaves_the_list_alone = guard(function(ns)
  local st = mockAuctionator(); tab(false, false); open(ns)
  expect(ns.atrCartSend() == true, lastSaid())
  local first = st.lists["Gold Intel"][1]
  fire("COMMODITY_PURCHASE_SUCCEEDED")                               -- no confirm seen: nothing known
  C_AuctionHouse.ConfirmCommoditiesPurchase(2589, 5)
  fire("COMMODITY_PURCHASE_FAILED")                                  -- it didn't go through
  fire("COMMODITY_PURCHASE_SUCCEEDED")
  expect((GoldIntelDB.cartBought.c1 or 0) == 0, "nothing counted")
  expectEq(st.lists["Gold Intel"][1], first)
  GoldIntelDB.atrCartKind = "alliance"                               -- the list was made at another house
  expectEq(ns.atrCart.noteBought(2589), nil, "not edited from another house")
  expectEq(st.lists["Gold Intel"][1], first)
end)

T.an_item_is_left_out_when_the_catalog_has_another_id_with_the_same_name = guard(function(ns)
  MOCK.items[5020] = { name = "Linen Cloth" }                    -- another ID with the cart item's name
  GoldIntelDB.items[5020] = { name = "Linen Cloth" }
  local st = mockAuctionator(); tab(false, false); open(ns)
  expect(ns.atrCartSend(), lastSaid())
  for _, s in ipairs(st.lists["Gold Intel"]) do expect(not s:find("Linen Cloth", 1, true), s) end
  expect(said("same name"), lastSaid())
end)

return T

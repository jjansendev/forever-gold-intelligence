-- Bug hunt remediation (addontrade), roadmap 1.2 / 1.3 / 1.5:
--   GB-002 the Next action key runs exactly the visible action bar button's action
--   GB-003 a refused search changes no buy target and keeps its message
--   GB-005 a Home deal click carries the app's quantity
--   GB-071 the crafting shopping list doesn't skip a material whose search was refused
--   GB-006 cartBought survives a session without a usable data file
local T = {}

function T._data()
  return { v = 2, vm = 1, t = MOCK.time, vendor = {}, app = "http://127.0.0.1:9999",
    markets = { horde = { t = MOCK.time - 600,
      items = { [2589] = "120,110,40,130,B", [2772] = "500,480,10,520,", [6000] = "5000,4800,2,5200,", [4306] = "300,290,5,310," },
      deals = { { id = 2589, n = "Linen Cloth", b = 100, u = 20, s = 130, p = 400 }, { id = 2772, n = "Iron Ore", b = 300, u = 10, s = 600, p = 250000 } },
      cross = {}, toVendor = {}, vendorFlips = { { id = 6000, n = "Green Bracers", c = 100, s = 5000, p = 4900 } },
      shopping = {}, watch = { 2772 }, recipes = {} } },
    cart = { { k = "cA", id = 2772, q = 20, max = 150, at = "horde", to = "", s = 0, g = "item" } },
    ext = { v = 1,
      auctions = { v = 1, t = MOCK.time - 60, mine = { rows = {} }, sum = {} },
      crafting = { v = 1, t = MOCK.time - 60, chars = { { n = "Tester" } }, houses = { horde = { rows = {}, rc = 1 } },
        plans = { { id = "p1", ch = 1, pr = "Tailoring", s0 = 1, s1 = 75, h = "horde", legs = { rows = {} },
          shop = { rows = { { item = 2589, n = "Linen Cloth", q = 40, b = 40, h = 0, u = 110, c = 4400, src = "a" },
                            { item = 4306, n = "Silk Cloth", q = 10, b = 10, h = 0, u = 300, c = 3000, src = "a" } } } } } } } }
end

local function items(ns)
  MOCK.items[2589] = { name = "Linen Cloth", sell = 13, stack = 20, classID = 7 }
  MOCK.items[2772] = { name = "Iron Ore", sell = 50, stack = 20, classID = 7 }
  MOCK.items[6000] = { name = "Green Bracers", sell = 400, stack = 1, classID = 4 }
  MOCK.items[4306] = { name = "Silk Cloth", sell = 150, stack = 20, classID = 7 }
  for _, id in ipairs({ 2589, 2772, 6000, 4306 }) do ns.catalogItem(id) end
  GoldIntelDB.settings.ui = { guideDone = true }
end

local function spy(ns)
  local calls = {}
  for _, f in ipairs({ "postNext", "cancelNext", "buyNext", "searchNext", "sniperNext", "checkNext", "queryOwned", "askSave",
                       "startSession", "stopSession", "startScan" }) do
    ns[f] = function() calls[#calls + 1] = f; return true end
  end
  return calls
end

local function clickRow(ns, page, id)
  local L = ns.shell.page(page).list
  for i, d in ipairs(L.data) do if d.id == id then L.offset = i - 1 end end
  L:Refresh()
  local r = L.rows[1]
  r._scripts.OnClick(r, "LeftButton")
end

-- the AH busy: "not ready" while a message is in flight (a "not ready" alone is advisory: test_cart_click.lua)
local function busy() C_AuctionHouse.IsThrottledMessageSystemReady = function() return false end; fire("AUCTION_HOUSE_THROTTLED_MESSAGE_SENT") end

-- GB-002 (r09): on every page the key runs what the main button on screen runs
function T.gb002_next_key_runs_the_visible_button_on_every_page(ns)
  items(ns)
  local calls = spy(ns)
  fire("AUCTION_HOUSE_SHOW")
  ns.shell.go("Sell")                                  -- the last AH list page used (S().ahPage = "Sell")
  local bar = GoldIntelFrame.bar
  for _, key in ipairs(ns.shell.navKeys()) do
    ns.shell.go(key)
    for k in pairs(calls) do calls[k] = nil end
    GoldIntel_NextAction()
    local byKey = table.concat(calls, ",")
    for k in pairs(calls) do calls[k] = nil end
    if bar.main.enabled then ns.pressed(bar.main._scripts.OnClick)(bar.main) end
    local byButton = table.concat(calls, ",")
    expectEq(byKey, byButton, "page " .. key .. " (button '" .. tostring(bar.main:GetText()) .. "')")
  end
  ns.shell.go("TabAuctions")
  for k in pairs(calls) do calls[k] = nil end
  GoldIntel_NextAction()
  expect(not contains(calls, "postNext"), "My auctions & trackers after Sell: the key never posts (" .. table.concat(calls, ",") .. ")")
end

function T.gb002_hidden_window_falls_back_to_the_list_logic(ns)
  items(ns)
  local calls = spy(ns)
  fire("AUCTION_HOUSE_SHOW")
  ns.shell.go("Sell")
  GoldIntelFrame:Hide()
  GoldIntel_NextAction()
  expectEq(table.concat(calls, ","), "postNext", "window hidden: the last AH list's action")
end

function T.gb002_a_disabled_button_makes_the_key_do_nothing(ns)
  items(ns)
  local calls = spy(ns)
  ns.toggleUI("Buy")                                   -- the AH is closed: the Buy list's main button is disabled
  expect(GoldIntelFrame.bar.main.enabled == false, "disabled away from the AH")
  GoldIntel_NextAction()
  expectEq(#calls, 0, "the key does nothing either")
end

-- GB-003 (r11): a refused row click keeps the previous target, its quantity and the refusal message
function T.gb003_refused_search_changes_no_target(ns)
  items(ns)
  fire("AUCTION_HOUSE_SHOW")
  ns.shell.go("Buy", 1)
  clickRow(ns, "Buy", 2589)
  expect(ns.ah.target.id == 2589 and ns.ah.target.want == 20, "Linen Cloth, want 20")
  MOCK.commodity[2589] = { { itemID = 2589, unitPrice = 90, quantity = 50, numOwnerItems = 0, timeLeftSeconds = 7200 } }
  fire("COMMODITY_SEARCH_RESULTS_UPDATED", 2589)
  expectEq(ns.buyPlan().qty, 20)
  busy()
  clickRow(ns, "Buy", 2772)                            -- Iron Ore, want 10: refused
  expect(ns.ah.target.id == 2589 and ns.ah.target.want == 20, "target unchanged: want " .. tostring(ns.ah.target.want))
  expectEq(ns.buyPlan().qty, 20, "Buy still buys the first item's quantity")
  expect(ns.sell.message and ns.sell.message:find("busy"), "the refusal stays on the bar: " .. tostring(ns.sell.message))
  -- the right-click menu's Search on a row with no quantity, refused: nothing changes either
  ns.shell.go("Buy", 3)
  local vf
  for _, d in ipairs(ns.ahRows("Vendor")) do if d.id == 6000 then vf = d end end
  local m = ns.shell.rowMenu("Vendor", vf)
  for i, it in ipairs(m.items) do if it.text == "Search the Auction House" then m.rows[i]._scripts.OnClick(m.rows[i]) end end
  expect(ns.ah.target.id == 2589 and ns.ah.target.want == 20, "menu search refused: want " .. tostring(ns.ah.target.want))
  expectEq(ns.buyPlan().qty, 20)
end

function T.gb003_a_search_that_goes_sets_target_and_quantity_together(ns)
  items(ns)
  fire("AUCTION_HOUSE_SHOW")
  ns.shell.go("Buy", 1)
  clickRow(ns, "Buy", 2772)
  expect(ns.ah.target.id == 2772 and ns.ah.target.want == 10 and ns.ah.target.max == 300, "Iron Ore, want 10, max 300")
end

-- GB-005 (r12): a Home deal click buys the app's quantity, not every unit under the price
function T.gb005_home_deal_click_carries_the_quantity(ns)
  items(ns)
  fire("AUCTION_HOUSE_SHOW")
  ns.shell.go("Home")
  local L = ns.shell.page("Home").deals
  local r = L.rows[1]
  expect(r.data.id == 2589, "the Linen Cloth deal")
  r._scripts.OnClick(r, "LeftButton")
  MOCK.commodity[2589] = { { itemID = 2589, unitPrice = 90, quantity = 500, numOwnerItems = 0, timeLeftSeconds = 7200 } }
  fire("COMMODITY_SEARCH_RESULTS_UPDATED", 2589)
  expectEq(ns.ah.target.want, 20, "the app's quantity")
  expectEq(ns.buyPlan().qty, 20, "Buy buys 20, not 500")
end

-- GB-071 (r13): a refused "Search: X" press leaves X as the next material and shows why
function T.gb071_refused_material_search_is_not_skipped(ns)
  items(ns)
  GoldIntelDB.settings.ui.tabCraft = { view = 3 }
  fire("AUCTION_HOUSE_SHOW")
  ns.shell.go("TabCraft")
  local bar = GoldIntelFrame.bar
  expectEq(bar.main:GetText(), "Search: Linen Cloth")
  busy()
  ns.pressed(bar.main._scripts.OnClick)(bar.main)
  ns.shell.refresh()
  expectEq(bar.main:GetText(), "Search: Linen Cloth", "still the material that was never searched")
  expect(bar.status:GetText():find("busy"), "the refusal shows on the tab: " .. tostring(bar.status:GetText()))
  C_AuctionHouse.IsThrottledMessageSystemReady = function() return true end
  ns.pressed(bar.main._scripts.OnClick)(bar.main)
  expect(contains(MOCK.calls, "SendSearchQuery 2589"), "searched now")
  expectEq(ns.ah.target.want, 40, "with what's left to buy")
  ns.shell.refresh()
  expectEq(bar.main:GetText(), "Search: Silk Cloth", "then the next one")
end

-- GB-006 (t_cartbought): a session with an unusable data file keeps every bought counter
function T.gb006_cartbought_survives_an_unusable_data_file(ns)
  GoldIntelDB.cartBought = { cA = 15 }
  expectEq(ns.cartLeft(GoldIntelData.cart[1]), 5)
  local good = GoldIntelData
  for _, bad in ipairs({ { v = 3, t = MOCK.time, markets = {}, cart = {} }, false, { v = 1 } }) do
    GoldIntelData = bad or nil                         -- a newer format / missing (the placeholder) / malformed
    fire("PLAYER_LOGIN")
    expectEq(GoldIntelDB.cartBought.cA, 15, "kept with data file " .. tostring(bad and bad.v))
  end
  GoldIntelData = good
  fire("PLAYER_LOGIN")
  expectEq(ns.cartLeft(GoldIntelData.cart[1]), 5, "5 left, not 20")
  good.cart[1].bought = 18                             -- the app's count, when the file carries one: the larger wins
  fire("PLAYER_LOGIN")
  expectEq(GoldIntelDB.cartBought.cA, 18)
  good.cart = nil                                      -- a usable file without the line: the app deleted it
  fire("PLAYER_LOGIN")
  expectEq(GoldIntelDB.cartBought.cA, nil, "pruned only against a usable file")
end

-- GB-006 remainder: a fully reset saved-data (no cartBought) still takes 'bought' from the app's cart rows
function T.gb006_reset_db_takes_bought_from_the_cart_rows(ns)
  GoldIntelDB.cartBought = nil
  GoldIntelData.cart[1].bought = 12
  fire("PLAYER_LOGIN")
  expectEq(GoldIntelDB.cartBought and GoldIntelDB.cartBought.cA, 12, "reconciled from the row")
  expectEq(ns.cartLeft(GoldIntelData.cart[1]), 8, "8 left of 20, not 20")
  GoldIntelData.cart[1].bought = nil
end

return T

-- Clear cart / Remove from cart in game (user request 2026-12-02). The app's lines come from the data file
-- (read-only here): removing one records its key in GoldIntelDB.cartGone, so it stays hidden after /reload,
-- and the save tells the app, which removes exactly those keys (core/tests/test_cart_clear.py). Lines added
-- here go from cartAdd. A key is forgotten once the app's data file lists it in cartDone.
local T = {}

function T._data()
  return { v = 2, t = MOCK.time, vendor = {},
    markets = { horde = { t = MOCK.time - 600, items = { [2589] = "120,110,40,130,B" }, deals = {}, cross = {}, toVendor = {},
                          vendorFlips = {}, shopping = {}, watch = {}, recipes = {} } },
    cart = { { k = "c1", id = 2589, q = 20, max = 100, at = "horde", to = "neutral", s = 200, g = "cross" },
             { k = "c2", id = 7777, q = 3, max = 5000, at = "horde", to = "", s = 9000, g = "flip" },
             { k = "c3", id = 2772, q = 5, max = 300, at = "neutral", to = "horde", s = 500, g = "cross" } } }
end

local function keys(ns)
  local t = {}
  for _, c in ipairs(ns.cartList()) do t[#t + 1] = c.k end
  table.sort(t)
  return table.concat(t, ",")
end

local function setup(ns)
  MOCK.items[2589] = { name = "Linen Cloth", sell = 13 }
  MOCK.items[7777] = { name = "Odd Trinket", sell = 1, stack = 1 }
  MOCK.items[2772] = { name = "Iron Ore", sell = 50 }
  MOCK.items[4306] = { name = "Silk Cloth", sell = 150 }
  GoldIntelDB.settings.ui = { guideDone = true }
end

-- what a /reload does: the saved tables stay, the addon loads again with the same data file
local function reload()
  local db, data = GoldIntelDB, GoldIntelData
  local ns = {}
  GoldIntelDB, GoldIntelData = db, data
  for line in io.lines(ADDON_DIR .. "/GoldIntel.toc") do
    line = line:gsub("\r", "")
    if line ~= "" and not line:match("^#") then assert(loadfile(ADDON_DIR .. "/" .. line))("GoldIntel", ns) end
  end
  fire("ADDON_LOADED", "GoldIntel")
  fire("PLAYER_LOGIN")
  return ns
end

function T.summary_counts_lines_and_gold_left_to_spend(ns)
  setup(ns)
  GoldIntelDB.cartBought = { c1 = 5 }
  local n, gold = ns.cartSummary()
  expectEq(n, 3)
  expectEq(gold, 100 * 15 + 5000 * 3 + 300 * 5, "each line's limit x what's left to buy")
end

function T.clear_asks_first_and_shows_lines_and_gold(ns)
  setup(ns)
  ns.cartAddLocal(4306, 2, 700)
  local n, gold = ns.cartSummary()
  expectEq(n, 4)
  ns.cartClearAsk()
  local box = GoldIntelConfirm
  expect(box and box:IsShown(), "our own confirm window (not StaticPopup)")
  local text = box.text:GetText()
  expect(text:find("4 lines"), text)
  expect(text:find(ns.money(gold), 1, true), "the gold: " .. text)
  expectEq(keys(ns), "c1,c2,c3," .. GoldIntelDB.cartAdd[1].k, "nothing removed before you confirm")
  box.no:Click()
  expect(not box:IsShown())
  expectEq(#ns.cartList(), 4, "Cancel keeps everything")
  ns.cartClearAsk()
  box.yes:Click()
  expectEq(#ns.cartList(), 0, "cleared")
  expectEq(#GoldIntelDB.cartAdd, 0, "the in-game addition is gone")
  for _, k in ipairs({ "c1", "c2", "c3" }) do expect(GoldIntelDB.cartGone[k], "app line " .. k .. " remembered as removed") end
  expect(contains(MOCK.printed, "Cart cleared: 4 lines"), "said in chat")
end

function T.cleared_lines_stay_hidden_after_reload(ns)
  setup(ns)
  ns.cartClear()
  expectEq(#ns.cartList(), 0)
  local ns2 = reload()
  expectEq(#ns2.cartList(), 0, "the data file still has them; they stay hidden")
  expectEq(#ns2.cartHere("horde"), 0)
end

function T.app_lines_added_after_the_clear_show(ns)
  setup(ns)
  ns.cartClear()
  -- the app's next data file: the cleared keys tombstoned (cartDone), a line added in the app meanwhile
  GoldIntelData.cart = { { k = "cNew", id = 4306, q = 2, max = 700, at = "horde", to = "", s = 900, g = "flip" } }
  GoldIntelData.cartDone = { "c1", "c2", "c3" }
  local ns2 = reload()
  expectEq(keys(ns2), "cNew", "the app's new line shows")
  expectEq(next(GoldIntelDB.cartGone), nil, "the app removed them too: forgotten here")
end

function T.keys_are_kept_until_the_app_confirms(ns)
  setup(ns)
  ns.cartClear()
  -- a data file built before the app read the save: still has the lines, no cartDone
  local ns2 = reload()
  expect(GoldIntelDB.cartGone.c1 and GoldIntelDB.cartGone.c3, "kept until the app confirms")
  expectEq(#ns2.cartList(), 0)
  -- 60 days later (the app never ran): dropped
  MOCK.time = MOCK.time + 61 * 86400
  reload()
  expectEq(next(GoldIntelDB.cartGone), nil, "old keys don't pile up")
end

function T.remove_one_line_from_the_row_menu(ns)
  setup(ns)
  fire("AUCTION_HOUSE_SHOW")
  ns.shell.go("Cart")
  local p = ns.shell.page("Cart")
  p.list:SetHeight(600)
  p.list:Refresh()
  local row
  for _, r in ipairs(p.list.rows) do if r.data and r.data.id == 7777 and r:IsShown() then row = r end end
  expect(row and row.data.k == "c2", "the row knows its cart line")
  row:GetScript("OnClick")(row, "RightButton")
  local m = GoldIntelMenu
  local item
  for _, it in ipairs(m.items) do if it.text == "Remove from cart" then item = it end end
  expect(item, "Remove from cart in the menu")
  item.onClick()
  expectEq(keys(ns), "c1,c3", "only that line")
  expect(GoldIntelDB.cartGone.c2)
  -- a non-cart row has no Remove item
  ns.shell.go("Buy")
  ns.shell.page("Buy").list:SetRows({ { id = 2589, left = "Linen Cloth" } })
  local r1 = ns.shell.page("Buy").list.rows[1]
  r1:GetScript("OnClick")(r1, "RightButton")
  for _, it in ipairs(GoldIntelMenu.items) do expect(it.text ~= "Remove from cart", "not on a deal row") end
end

function T.bought_lines_can_be_removed_too(ns)
  setup(ns)
  GoldIntelDB.cartBought = { c2 = 3 }
  fire("AUCTION_HOUSE_SHOW")
  ns.shell.go("Cart")
  local p = ns.shell.page("Cart")
  p.list:SetHeight(600)
  p.list:Refresh()
  local k
  for _, r in ipairs(p.list.rows) do if r.data and r.data.id == 7777 then k = r.data.k end end
  expectEq(k, "c2", "a bought line keeps its key")
end

function T.clear_cart_chip_on_the_cart_page(ns)
  setup(ns)
  fire("AUCTION_HOUSE_SHOW")
  ns.shell.go("Cart")
  ns.shell.refresh()
  local p = ns.shell.page("Cart")
  local chip
  for _, c in ipairs(p.chips) do if c.label:GetText() == "Clear cart" then chip = c end end
  expect(chip and chip:IsShown(), "a Clear cart button on the Cart page")
  chip:Click()
  expect(GoldIntelConfirm:IsShown(), "asks first")
  GoldIntelConfirm.yes:Click()
  expectEq(#ns.cartList(), 0)
  ns.shell.refresh()
  expect(not chip:IsShown(), "hidden when the cart is empty")
end

function T.slash_cart_clear(ns)
  setup(ns)
  SlashCmdList.GOLDINTEL("cart clear")
  expect(GoldIntelConfirm:IsShown(), "/gi cart clear asks first")
  GoldIntelConfirm.yes:Click()
  expectEq(#ns.cartList(), 0)
  SlashCmdList.GOLDINTEL("cart clear")
  expect(contains(MOCK.printed, "already empty"), "an empty cart says so")
end

function T.re_adding_the_same_item_right_after_a_clear_gets_a_new_key(ns)
  setup(ns)
  local c = ns.cartAddLocal(4306, 2, 700)
  ns.cartRemove({ c.k })
  local c2 = ns.cartAddLocal(4306, 2, 700)
  expect(c2.k ~= c.k, "a different key")
  expectEq(#ns.cartList(), 4, "the new addition shows")
end

function T.damaged_cartGone_is_repaired(ns)
  GoldIntelDB.cartGone = "junk"
  local ns2 = reload()
  expect(type(GoldIntelDB.cartGone) ~= "string", "not a string any more")
  expectEq(#ns2.cartList(), 3)
end

return T

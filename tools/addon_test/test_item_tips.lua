-- Item tooltips in Gold Intel's own windows (user request 2026-12-02: "items display tooltips ... in game"):
-- hovering an item row in any list (Style.lua ui.list: Buy, Cart, Sell, My auctions, Snipe, Scan, Farm,
-- Route, profession panel...) or table (Tabs.lua: Deals, Crafting, Trackers, Item intel) shows the game's
-- own item tooltip (SetHyperlink with the row's variant link, else SetItemByID) with Gold Intel's price
-- lines (Tooltip.lua's item post-call) and the row's own details below. Not yet loaded: the client is asked
-- to load it and the tooltip fills again when it arrives. Shift: the comparison tooltips where the client has them.
local T = {}

function T._data()
  return { v = 2, t = MOCK.time, vendor = {},
    markets = { horde = { t = MOCK.time - 600, items = { [2589] = "120,110,40,130,B", [7777] = "9000,8800,10,9100" },
                          deals = { { id = 2589, n = "Linen Cloth", b = 80, u = 20, s = 120, p = 400 } }, cross = {}, toVendor = {},
                          vendorFlips = {}, shopping = {}, watch = {}, recipes = {} } },
    cart = { { k = "c1", id = 2589, q = 20, max = 100, at = "horde", to = "neutral", s = 200, g = "cross", w = "cheap here" },
             { k = "c2", id = 7777, q = 3, max = 5000, at = "horde", to = "", s = 9000, g = "flip" } } }
end

local function strip(s) return (tostring(s or ""):gsub("|c%x%x%x%x%x%x%x%x", ""):gsub("|r", ""):gsub("|T.-|t", "")) end
local function tipText() local t = {}; for _, l in ipairs(GameTooltip._lines or {}) do t[#t + 1] = strip(l) end; return table.concat(t, "\n") end

local function openCart(ns)
  MOCK.items[2589] = { name = "Linen Cloth", sell = 13 }
  MOCK.items[7777] = { name = "Odd Trinket", sell = 1, stack = 1, equipLoc = "INVTYPE_TRINKET" }
  GoldIntelDB.settings.ui = { guideDone = true }
  fire("AUCTION_HOUSE_SHOW")
  ns.shell.go("Cart")
  local p = ns.shell.page("Cart")
  p.list:SetHeight(600)
  p.list:Refresh()
  return p
end
local function rowFor(list, id)
  for _, r in ipairs(list.rows) do if r.data and r.data.id == id and r:IsShown() then return r end end
  error("no row for " .. tostring(id))
end
local function hover(r) r:GetScript("OnEnter")(r) end

function T.list_row_shows_the_items_own_tooltip_with_gold_intel_lines_and_the_rows_details(ns)
  local p = openCart(ns)
  local r = rowFor(p.list, 2589)
  hover(r)
  expectEq(GameTooltip._item, 2589, "the game's own item tooltip (SetItemByID)")
  expect(GameTooltip:IsOwned(r), "owned by the row")
  local t = tipText()
  expect(t:find("^Linen Cloth"), "the item's own first line: " .. t)
  expect(t:find("Gold Intel"), "Gold Intel's price lines from the item post-call: " .. t)
  expect(t:find("Market value"), t)
  -- the row's details below: quantity, price limit, why it's listed, what a click does
  expect(t:find("20x Linen Cloth"), "the quantity: " .. t)
  expect(t:find("<= ") and t:find("Neutral"), "the price limit and where it sells: " .. t)
  expect(t:find("cheap here"), "why it's listed: " .. t)
  expect(t:find("Click: search the AH"), "the click hint: " .. t)
  expect(GameTooltip:IsShown(), "shown")
  r:GetScript("OnLeave")(r)
  expect(not GameTooltip:IsShown(), "hidden on leave")
  expect((MOCK.shoppingHidden or 0) > 0, "comparison tooltips hidden too")
end

function T.click_still_does_what_it_did(ns)
  local p = openCart(ns)
  local r = rowFor(p.list, 2589)
  hover(r)
  r:Click()
  local n = 0
  for _, c in ipairs(MOCK.calls) do if c:find("^SendSearchQuery") then n = n + 1 end end
  expectEq(n, 1, "one search per click, as before")
end

function T.header_rows_have_no_item_tooltip(ns)
  local p = openCart(ns)
  for _, r in ipairs(p.list.rows) do
    if r.data and r.data.header and r:IsShown() then
      hover(r)
      expectEq(GameTooltip._item, nil, "no item for a header")
      expect(tipText():find(strip(r.data.left), 1, true), "its title")
      return
    end
  end
  error("no header row")
end

function T.variant_link_is_used_when_the_row_has_one(ns)
  MOCK.items[9000004] = { name = "Raider Shortsword", quality = 2 }
  MOCK.suffixNames = { ["1203"] = "of the Tiger" }
  GoldIntelData.markets.horde.items[9000004] = "100000,100000,1,100000"
  GoldIntelData.markets.horde.vars = { [9000004] = { [1203] = "90000,90000,1,0" } }
  local L = ns.ui.list(UIParent, 24, {})
  L:SetHeight(200)
  local link = "|cff1eff00|Hitem:9000004:0:0:0:0:0:1203:0|h[Raider Shortsword of the Tiger]|h|r"
  L:SetRows({ { id = 9000004, link = link, left = "Raider Shortsword of the Tiger", right = "post 9g" } })
  hover(L.rows[1])
  expectEq(GameTooltip._link, link, "SetHyperlink with the row's link")
  local t = tipText()
  expect(t:find("Raider Shortsword of the Tiger"), "the suffix shows: " .. t)
  expect(t:find("This variant"), "Gold Intel's variant line: " .. t)
end

function T.uncached_item_asks_to_load_then_fills_again_when_it_arrives(ns)
  local loads = {}
  C_Item.RequestLoadItemDataByID = function(id) loads[#loads + 1] = id end
  C_Item.IsItemDataCachedByID = function(id) return not (MOCK.items[id] and MOCK.items[id].uncached) end
  local p = openCart(ns)
  MOCK.items[7777].uncached = true
  local r = rowFor(p.list, 7777)
  hover(r)
  expect(#loads == 1 and loads[1] == 7777, "the client was asked to load it once")
  local t = tipText()
  expect(t:find("Retrieving item information"), t)
  expect(t:find("Loading the item"), t)
  local sets = MOCK.tipSets
  -- another item's data arrives: nothing happens
  fire("GET_ITEM_INFO_RECEIVED", 2589, true)
  expectEq(MOCK.tipSets, sets, "not this tooltip's item")
  MOCK.items[7777].uncached = nil
  fire("GET_ITEM_INFO_RECEIVED", 7777, true)
  expectEq(MOCK.tipSets, sets + 1, "filled again")
  t = tipText()
  expect(t:find("^Odd Trinket"), "now with the item: " .. t)
  expect(not t:find("Loading the item"), t)
  expect(t:find("3x Odd Trinket"), "the row's lines are still there: " .. t)
  expectEq(#loads, 1, "no second request")
  -- the newer event too (ITEM_DATA_LOAD_RESULT) is fine, and a tooltip taken by someone else is left alone
  GameTooltip:SetOwner(UIParent)
  fire("ITEM_DATA_LOAD_RESULT", 7777, true)
  expectEq(MOCK.tipSets, sets + 1, "not ours any more: untouched")
  expect(not ns.itemTipState.owner, "and it stopped listening")
end

function T.an_item_that_never_loads_is_asked_for_once(ns)
  local loads = 0
  C_Item.RequestLoadItemDataByID = function() loads = loads + 1 end
  C_Item.IsItemDataCachedByID = function() return false end
  local p = openCart(ns)
  local r = rowFor(p.list, 2589)
  hover(r)
  fire("ITEM_DATA_LOAD_RESULT", 2589, false)
  fire("GET_ITEM_INFO_RECEIVED", 2589, false)
  expectEq(loads, 1, "one request per hover, never a loop")
end

function T.shift_shows_the_comparison_where_the_client_has_it(ns)
  local p = openCart(ns)
  local r = rowFor(p.list, 7777)
  MOCK.shift = true
  hover(r)
  expectEq(MOCK.compared, 1, "GameTooltip_ShowCompareItem")
  expectEq(MOCK.comparedItem, 7777)
  -- Shift released while hovering: filled again without the comparison
  MOCK.shift = false
  local sets = MOCK.tipSets
  fire("MODIFIER_STATE_CHANGED", "LSHIFT", 0)
  expectEq(MOCK.tipSets, sets + 1, "refilled on Shift")
  expectEq(MOCK.compared, 1, "no comparison without Shift")
  fire("MODIFIER_STATE_CHANGED", "LCTRL", 1)
  expectEq(MOCK.tipSets, sets + 1, "other keys: nothing")
  -- a client without the comparison call: no error
  GameTooltip_ShowCompareItem = nil
  MOCK.shift = true
  hover(r)
  expectEq(GameTooltip._item, 7777)
  MOCK.shift = false
end

function T.events_are_listened_to_only_while_a_tooltip_is_up(ns)
  local p = openCart(ns)
  local r = rowFor(p.list, 2589)
  hover(r)
  expect(ns.itemTipState.owner == r, "state while shown")
  r:GetScript("OnLeave")(r)
  expectEq(ns.itemTipState.owner, nil, "dropped on leave")
  local sets = MOCK.tipSets
  fire("MODIFIER_STATE_CHANGED", "LSHIFT", 1)
  expectEq(MOCK.tipSets, sets, "no work after the tooltip is gone")
end

function T.table_row_shows_the_item_tooltip_and_its_lines(ns)
  MOCK.items[2589] = { name = "Linen Cloth", sell = 13 }
  GoldIntelDB.settings.ui = { guideDone = true }
  local tb = ns.tabs.table(UIParent, { columns = { ns.tabs.col.item(), ns.tabs.col.money("p", "Profit") }, hint = "Click: open" })
  tb:SetSize(600, 300)
  tb:SetRows({ { id = "r1", item = 2589, n = "Linen Cloth", p = 400, cf = 30, fl = "Mt2", ag = 30, vd = "?" } }, { t = MOCK.time })
  local line = tb.lines[1]
  line:GetScript("OnEnter")(line)
  expectEq(GameTooltip._item, 2589, "the item's own tooltip")
  local t = tipText()
  expect(t:find("^Linen Cloth"), t)
  expect(t:find("Gold Intel"), "price lines: " .. t)
  expect(t:find("Confidence"), "the trust badge: " .. t)
  expect(t:find("Click: open"), t)
  line:GetScript("OnLeave")(line)
  expect(not GameTooltip:IsShown())
end

function T.client_without_item_tooltips_falls_back_to_the_name(ns)
  MOCK.missingApi = { SetItemByID = true, SetHyperlink = true }
  local p = openCart(ns)
  local r = rowFor(p.list, 2589)
  hover(r)
  local t = tipText()
  expect(t:find("20x Linen Cloth"), "the row's own text: " .. t)
  MOCK.missingApi = nil
end

function T.a_failing_item_call_still_shows_the_row(ns)
  MOCK.tipFails = true
  local p = openCart(ns)
  local r = rowFor(p.list, 2589)
  hover(r)
  expect(tipText():find("20x Linen Cloth"), tipText())
  expect(GameTooltip:IsShown())
  MOCK.tipFails = nil
end

function T.lines_never_pass_tables_or_functions_to_the_tooltip(ns)
  -- the mock's AddLine / AddDoubleLine raise like the client for anything but a string or a number
  local L = ns.ui.list(UIParent, 24, { hint = function() end })
  L:SetHeight(200)
  MOCK.items[2589] = { name = "Linen Cloth" }
  L:SetRows({ { id = 2589, left = "Linen", right = 5, card = { { "A", function() end }, { {}, 3 } }, tip = { "ok", {} } } })
  hover(L.rows[1])
  local t = tipText()
  expect(t:find("ok"), t)
  expect(t:find("A = "), t)
end

function T.no_per_frame_work(ns)
  local p = openCart(ns)
  hover(rowFor(p.list, 2589))
  local tt = GameTooltip
  expect(not tt:GetScript("OnUpdate"), "the tooltip gets no OnUpdate")
  for _, r in ipairs(p.list.rows) do expect(not r:GetScript("OnUpdate"), "no row OnUpdate") end
end

return T

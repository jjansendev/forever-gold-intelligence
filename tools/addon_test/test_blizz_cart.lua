-- Blizzard's AH window follows the cart (2026-12-04 request: "click the item and have the Blizzard AH window
-- populate with that item and the quantity I'm trying to buy", "see exactly how much I'm trying to buy so I
-- don't accidentally overbuy"). A cart row click opens the item in Blizzard's window (its search is the
-- press's one request), fills Blizzard's quantity box with what the line still needs (capped at what's
-- listed under the limit), shows a strip under Blizzard's window (left to buy, limit, over-quantity and
-- over-limit warnings), and purchases made with Blizzard's own Buy button count toward the cart line.
local T = {}

function T._data() dofile(TEST_DIR .. "/fixtures/cart_houses_data.lua"); return GoldIntelData end

-- Blizzard's commodity buy frame as the retail UI has it (AuctionHouseFrame.CommoditiesBuyFrame.BuyDisplay)
local function blizzFrames()
  local selected
  AuctionHouseFrame.SelectBrowseResult = function(_, res) selected = res.itemKey; table.insert(MOCK.calls, "SelectBrowseResult") end
  local c = CreateFrame("Frame")
  local qty = 1
  local input = CreateFrame("Frame")
  input.SetQuantity = function(_, n) qty = n end
  input.GetQuantity = function() return qty end
  local box = CreateFrame("EditBox")
  input.InputBox = box
  c.BuyDisplay = { QuantityInput = input, BuyButton = CreateFrame("Button") }
  c.GetItemID = function() return selected and selected.itemID end
  AuctionHouseFrame.CommoditiesBuyFrame = c
  return {
    qty = function() return qty end,
    setQty = function(n) qty = n end,
    buy = c.BuyDisplay.BuyButton,
    selected = function() return selected end,
  }
end

local function openCart(ns)
  MOCK.faction = "Alliance"
  MOCK.zone, MOCK.subzone = "Tanaris", "Gadgetzan"                -- the Neutral AH: line cN1 (Iron Ore, 5 at <= 300)
  MOCK.items[2772] = { name = "Iron Ore", sell = 50 }
  MOCK.items[2589] = { name = "Linen Cloth", sell = 13 }
  GoldIntelDB.settings.ui = { guideDone = true }
  GoldIntelDB.settings.blizzShow = true
  fire("AUCTION_HOUSE_SHOW")
  ns.shell.go("Cart")
  local p = ns.shell.page("Cart")
  p.list:SetHeight(900)
  p.list:Refresh()
  return p
end
local function rowFor(p, id)
  for _, r in ipairs(p.list.rows) do if r.data and r.data.id == id and r:IsShown() then return r end end
  error("no row on screen for " .. tostring(id))
end
local function searches()
  local n = 0
  for _, c in ipairs(MOCK.calls) do if c:find("^SendSearchQuery") or c == "SelectBrowseResult" then n = n + 1 end end
  return n
end

function T.cart_click_opens_the_item_in_blizzards_window_with_the_quantity_left(ns)
  local bz = blizzFrames()
  local p = openCart(ns)
  rowFor(p, 2772):Click()
  expect(bz.selected() and bz.selected().itemID == 2772, "Blizzard's window opened Iron Ore")
  expectEq(searches(), 1, "one request for the press: Blizzard's search")
  MOCK.commodity[2772] = { { unitPrice = 250, quantity = 40 } }
  fire("COMMODITY_SEARCH_RESULTS_UPDATED", 2772)
  expectEq(bz.qty(), 5, "Blizzard's quantity = the 5 the line still needs")
  local strip = ns.ah.bz.strip()
  expect(strip and strip:IsShown(), "the strip shows under Blizzard's window")
  expect(strip.line1:GetText():find("buy .-5.- more Iron Ore %(0 of 5 bought%)"), strip.line1:GetText())
  expect(strip.line2:GetText():find("Blizzard's quantity is 5"), strip.line2:GetText())
  expectEq(ns.ah.nextLabel("Shopping"), "Buy 5x", "Gold Intel's Buy says exactly how many")
end

function T.quantity_is_capped_at_what_is_listed_under_the_limit(ns)
  local bz = blizzFrames()
  local p = openCart(ns)
  rowFor(p, 2772):Click()
  MOCK.commodity[2772] = { { unitPrice = 250, quantity = 2 }, { unitPrice = 900, quantity = 30 } }
  fire("COMMODITY_SEARCH_RESULTS_UPDATED", 2772)
  expectEq(bz.qty(), 2, "only 2 at or under 300")
  expect(ns.ah.bz.strip().line2:GetText():find("Only 2 listed at or under your limit"), ns.ah.bz.strip().line2:GetText())
end

function T.strip_warns_when_blizzards_quantity_is_more_than_the_cart_needs(ns)
  local bz = blizzFrames()
  local p = openCart(ns)
  rowFor(p, 2772):Click()
  MOCK.commodity[2772] = { { unitPrice = 250, quantity = 40 } }
  fire("COMMODITY_SEARCH_RESULTS_UPDATED", 2772)
  bz.setQty(12)                                                   -- typed into Blizzard's box
  ns.ah.bz.refresh()
  expect(ns.ah.bz.strip().line2:GetText():find("Blizzard's quantity is 12: 7 more than your cart needs"), ns.ah.bz.strip().line2:GetText())
end

function T.strip_warns_when_the_cheapest_is_over_the_limit(ns)
  blizzFrames()
  local p = openCart(ns)
  rowFor(p, 2772):Click()
  MOCK.commodity[2772] = { { unitPrice = 450, quantity = 40 } }
  fire("COMMODITY_SEARCH_RESULTS_UPDATED", 2772)
  expect(ns.ah.bz.strip().line2:GetText():find("over your limit"), ns.ah.bz.strip().line2:GetText())
end

function T.buying_with_blizzards_button_counts_toward_the_cart(ns)
  local bz = blizzFrames()
  local p = openCart(ns)
  rowFor(p, 2772):Click()
  MOCK.commodity[2772] = { { unitPrice = 250, quantity = 40 } }
  fire("COMMODITY_SEARCH_RESULTS_UPDATED", 2772)
  bz.setQty(3)
  bz.buy:Click()                                                  -- Blizzard's Buy Now (Blizzard's code buys)
  fire("COMMODITY_PURCHASE_SUCCEEDED")
  expectEq(GoldIntelDB.cartBought.cN1, 3, "3 counted toward the line")
  expect(ns.sell.message:find("Bought 3x Iron Ore in Blizzard's window: counted toward your cart %(2 left%)"), ns.sell.message)
  expect(ns.ah.bz.strip().line1:GetText():find("buy .-2.- more"), ns.ah.bz.strip().line1:GetText())
  -- the rest, then the line is done and the strip says anything more is over
  bz.setQty(2)
  bz.buy:Click()
  fire("COMMODITY_PURCHASE_SUCCEEDED")
  expectEq(GoldIntelDB.cartBought.cN1, 5)
  expect(ns.ah.bz.strip().line1:GetText():find("Anything more is over your cart"), ns.ah.bz.strip().line1:GetText())
end

function T.a_blizzard_purchase_with_no_buy_press_or_not_in_the_cart_isnt_counted(ns)
  local bz = blizzFrames()
  local p = openCart(ns)
  rowFor(p, 2772):Click()
  fire("COMMODITY_PURCHASE_SUCCEEDED")                             -- no Blizzard Buy press seen (TAB-GAMEA-010)
  expect((GoldIntelDB.cartBought or {}).cN1 == nil, "not counted")
  -- Blizzard's window on an item that isn't in this house's cart
  AuctionHouseFrame.CommoditiesBuyFrame.GetItemID = function() return 2589 end
  bz.setQty(4)
  bz.buy:Click()
  fire("COMMODITY_PURCHASE_SUCCEEDED")
  expect((GoldIntelDB.cartBought or {}).cA1 == nil, "Linen's line is bought at the Alliance AH, not here: not counted")
end

function T.gear_bought_in_blizzards_window_counts_by_auction(ns)
  blizzFrames()
  local p = openCart(ns)
  rowFor(p, 2772):Click()
  -- Blizzard's window searched the item; its listings arrive through the same event
  local key = { itemID = 2772, itemLevel = 0, itemSuffix = 0, battlePetSpeciesID = 0 }
  ns.sell.itemListings[2772] = { { auctionID = 991, buyout = 500, qty = 2, key = key } }
  fire("AUCTION_HOUSE_PURCHASE_COMPLETED", 991)
  expectEq(GoldIntelDB.cartBought.cN1, 2, "the auction's 2 counted")
  fire("AUCTION_HOUSE_PURCHASE_COMPLETED", 991)
  expectEq(GoldIntelDB.cartBought.cN1, 2, "not twice")
end

function T.no_strip_for_a_search_that_isnt_a_cart_line(ns)
  blizzFrames()
  openCart(ns)
  press(ns.ah.search, 2772, 300)                                  -- a Deals row: no cart key
  ns.ah.bz.refresh()
  local s = ns.ah.bz.strip()
  expect(not s or not s:IsShown(), "no strip")
end

function T.a_client_without_the_quantity_box_still_opens_the_item(ns)
  local bz = blizzFrames()
  AuctionHouseFrame.CommoditiesBuyFrame.BuyDisplay = nil
  MOCK.missingApi = { SetQuantitySelected = true }               -- the mock frame answers every method otherwise
  local p = openCart(ns)
  rowFor(p, 2772):Click()
  MOCK.commodity[2772] = { { unitPrice = 250, quantity = 40 } }
  fire("COMMODITY_SEARCH_RESULTS_UPDATED", 2772)
  expect(bz.selected(), "opened")
  expect(ns.ah.bz.strip():IsShown(), "the strip still says what to buy")
  expect(ns.ah.bz.diagLine():find("quantity box wasn't found"), ns.ah.bz.diagLine())
end

return T

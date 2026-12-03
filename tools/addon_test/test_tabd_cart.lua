-- Batch D of the tab audit, AH pages: the Cart page's header and empty state after Clear cart
-- (TAB-GAMEA-008) and one "Start sniper" button while the sniper is off (TAB-GAMEA-009).
local T = {}

function T._data()
  return { v = 2, t = MOCK.time, vendor = {},
    markets = { horde = { t = MOCK.time - 600, items = { [2589] = "120,110,40,130,B" }, deals = {}, cross = {}, toVendor = {},
                          vendorFlips = {}, shopping = {}, watch = {}, recipes = {} } },
    cart = { { k = "c1", id = 2589, q = 20, max = 100, at = "horde", to = "neutral", s = 200, g = "cross" },
             { k = "c2", id = 2772, q = 5, max = 300, at = "horde", to = "", s = 500, g = "flip" } } }
end

local function strip(s) return (tostring(s or ""):gsub("|c%x%x%x%x%x%x%x%x", ""):gsub("|r", "")) end

function T.cart_page_after_clear_says_empty_and_what_was_removed(ns)
  MOCK.items[2589] = { name = "Linen Cloth", sell = 13 }
  MOCK.items[2772] = { name = "Iron Ore", sell = 50 }
  GoldIntelDB.settings.ui = { guideDone = true }
  fire("AUCTION_HOUSE_SHOW")
  ns.shell.go("Cart")
  ns.cartClearAsk()
  GoldIntelConfirm.yes:Click()
  ns.shell.refresh()
  local p = ns.shell.page("Cart")
  local hint = strip(p.hint:GetText())
  expect(hint:find("2 removed here"), hint)
  expect(p.list.emptyText ~= "Nothing matches the search or filters.", "not the filters' message: " .. tostring(p.list.emptyText))
end

function T.snipe_page_has_one_start_button_while_off(ns)
  GoldIntelDB.settings.ui = { guideDone = true }
  fire("AUCTION_HOUSE_SHOW")
  ns.shell.go("Snipe")
  ns.shell.refresh()
  local bar = GoldIntelFrame.bar
  expect(bar.main:GetText():find("Start sniper"), bar.main:GetText())
  expect(not bar.alt:IsShown(), "no second Start sniper beside it")
end

return T

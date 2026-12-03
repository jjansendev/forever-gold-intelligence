-- Money-moving regressions from the tab audit (batch A): buy limits and posting prices taken from the right
-- house and the right rule.
local T = {}

function T._data()
  return { v = 2, t = MOCK.time, vendor = {},
    markets = {
      horde = { t = MOCK.time - 600, items = { [2589] = "500,480,40,500" },
                deals = { { id = 2589, n = "Linen Cloth", b = 400, u = 20, s = 500, p = 1500 } },
                cross = {}, toVendor = {}, vendorFlips = {}, watch = {}, recipes = {},
                shopping = { { id = 2840, q = 12, max = 700, src = "AH" } } },
      neutral = { t = MOCK.time - 600, items = { [2589] = "150,140,40,150" }, deals = {}, cross = {}, toVendor = {},
                  vendorFlips = {}, watch = {}, recipes = {},
                  shopping = { { id = 2840, q = 12, max = 90, src = "AH" } } },
    } }
end

local function strip(s) return (tostring(s or ""):gsub("|c%x%x%x%x%x%x%x%x", ""):gsub("|r", "")) end

local function atNeutral()
  MOCK.items[2589] = { name = "Linen Cloth", sell = 13, stack = 20 }
  MOCK.items[2840] = { name = "Copper Bar", sell = 10, stack = 20 }
  MOCK.subzone = "Gadgetzan"
  fire("AUCTION_HOUSE_SHOW"); advance(0.5)
end

-- TAB-GAMEA-001: at the Neutral AH, Home's deals and the shopping list are the Neutral house's
function T.home_deals_are_the_house_you_stand_at(ns)
  GoldIntelDB.settings.ui = { guideDone = true }
  atNeutral()
  expectEq(ns.data.currentKind(), "neutral")
  ns.shell.go("Home"); advance(0.3)
  local h = ns.shell.page("Home"); h.deals:SetHeight(600); h.deals:Refresh()
  local n = 0
  for _, r in ipairs(h.deals.rows) do if r:IsShown() and r.data then n = n + 1 end end
  expectEq(n, 0, "the Horde deal (buy <= 4s) is not offered at the Neutral AH")
  -- back at the faction house it is
  fire("AUCTION_HOUSE_CLOSED"); MOCK.subzone = "Orgrimmar"; fire("AUCTION_HOUSE_SHOW"); advance(0.5)
  expectEq(ns.data.currentKind(), "horde")
  ns.shell.go("Buy"); advance(0.3); ns.shell.go("Home"); advance(0.3)
  h = ns.shell.page("Home"); h.deals:SetHeight(600); h.deals:Refresh()
  n = 0
  for _, r in ipairs(h.deals.rows) do if r:IsShown() and r.data then n = n + 1 end end
  expectEq(n, 1, "the Horde deal at the Horde AH")
end

function T.shopping_list_limits_are_this_houses(ns)
  atNeutral()
  local rows = ns.ahRows("Shopping")
  local found
  for _, r in ipairs(rows) do if r.id == 2840 then found = r end end
  expect(found, "the shopping row")
  expectEq(found.max, 90, "the Neutral house's limit, not the Horde one (700)")
  local q = ns.ah.quickList and ns.ah.quickList() or nil
  if q then expect(#q >= 1 and q[1] == 2840, "quick scan takes this house's shopping list") end
end

-- TAB-GAMEA-002: after a search that found no other seller, the helper never matches the app's old lowest listing
function T.post_helper_after_an_empty_search_agrees_with_the_sell_page(ns)
  MOCK.items[2589] = { name = "Linen Cloth", sell = 13, stack = 20 }
  fire("AUCTION_HOUSE_SHOW"); advance(0.5)
  local before = ns.postPrice(2589)
  expectEq(before.price, 480, "not searched yet: the app's lowest listing (480)")
  expect(before.why:find("not searched this visit"), before.why)
  press(ns.ah.search, 2589)
  MOCK.commodity[2589] = {}
  fire("COMMODITY_SEARCH_RESULTS_UPDATED", 2589); advance(0.3)
  local after = ns.postPrice(2589)
  local sell = ns.sellPrice(2589, ns.postLowest(2589))
  expectEq(after.price, sell.price, "the Sell page's price")
  expect(after.price ~= 480, "not the app's stale 480")
  expect(not after.why:find("not searched"), after.why)
end

-- TAB-GAMEA-003: "Price 1c under the cheapest" applies while no Posting Rules are saved in the app
function T.undercut_option_applies_until_rules_are_saved(ns)
  GoldIntelData.post = { d = { min = 70, normal = 100, max = 300, mode = "match", below = "hold" }, c = {}, i = {} }
  GoldIntelDB.settings.undercut1c = true
  expectEq(ns.ruleFor(2589).mode, "undercut", "no rules saved: the game's option")
  GoldIntelData.post.i = { [2589] = { mode = "match" } }
  expectEq(ns.ruleFor(2589).mode, "match", "an item rule still wins")
  GoldIntelData.post = { d = { mode = "match" }, c = {}, i = {}, set = true }
  expectEq(ns.ruleFor(2589).mode, "match", "rules saved in the app take over")
  GoldIntelDB.settings.undercut1c = false
  GoldIntelData.post = { d = { mode = "match" }, c = {}, i = {} }
  expectEq(ns.ruleFor(2589).mode, "match", "option off: match")
end

return T

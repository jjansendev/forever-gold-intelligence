-- "Fit to my gold" on the Cart page (CartFit.lua): the cart divided by your gold minus the app's reserve
-- (or a typed amount), a view only; Buy / Next buy the allocated N while it's on. The math itself is
-- checked against the app's cartalloc.py on shared cases (core/tests/test_cartalloc.py).
local T = {}

function T._data()
  return { v = 2, t = MOCK.time, vendor = {}, cap = { reserve = 5000 },
    markets = { horde = { t = MOCK.time - 600, items = { [2589] = "120,110,40,130,B" }, deals = {}, cross = {}, toVendor = {},
                          vendorFlips = {}, shopping = {}, watch = {}, recipes = {} } },
    -- p: expected profit per unit (the app's figure). Ratios: linen 50/100 = .5, ore 100/1000 = .1, trinket none
    cart = { { k = "c1", id = 2589, q = 20, max = 100, at = "horde", to = "neutral", s = 200, g = "cross", p = 50 },
             { k = "c2", id = 2772, q = 5, max = 1000, at = "horde", to = "", s = 1500, g = "flip", p = 100 },
             { k = "c3", id = 7777, q = 3, max = 500, at = "horde", to = "", g = "item" },
             { k = "c4", id = 4306, q = 9, max = 10, at = "neutral", to = "horde", s = 50, g = "cross", p = 30 } } }
end

local function setup(ns, money)
  MOCK.money = money
  MOCK.items[2589] = { name = "Linen Cloth", sell = 13 }
  MOCK.items[2772] = { name = "Iron Ore", sell = 50 }
  MOCK.items[7777] = { name = "Odd Trinket", sell = 1, stack = 1 }
  GoldIntelDB.settings.ui = { guideDone = true }
  fire("AUCTION_HOUSE_SHOW")
end
local function rowsById(ns)
  local by = {}
  for _, r in ipairs(ns.ahRows("Shopping")) do if r.id and r.cart then by[r.id] = r end end
  return by
end

function T.pure_allocation_edge_cases(ns)
  local A = ns.cartAllocate
  local r = A({ { k = "a", q = 5, max = 100, p = 50 } }, 0, "best")
  expect(r.lines[1].n == 0 and r.lines[1].state == "none" and r.spent == 0, "capital 0")
  r = A({ { k = "a", q = 5, max = 100, p = 50 }, { k = "b", q = 2, max = 10 } }, 10 ^ 9, "prop")
  expect(r.lines[1].n == 5 and r.lines[2].n == 2 and r.spent == 520, "capital over the total: everything")
  r = A({ { k = "big", q = 1, max = 1000000, p = 500000 }, { k = "s", q = 10, max = 100, p = 20 } }, 5000, "best")
  expect(r.lines[1].n == 0 and r.lines[2].n == 10, "a huge line that doesn't fit is skipped")
  r = A({ { k = "a", q = 5, max = 100, p = 50 }, { k = "b", q = 5, max = 200, p = 100 }, { k = "c", q = 5, max = 100, p = 10 } }, 1000)
  expect(r.lines[1].n == 5 and r.lines[2].n == 2 and r.lines[3].n == 1 and r.mode == "best", "ties in cart order; best by default")
  r = A({ { k = "a", q = 3, max = 0, p = 10 }, { k = "b", q = 4, max = 50 }, { k = "c", q = 2, max = 100, p = 30 } }, 250, "best")
  expect(r.lines[1].state == "no price" and r.lines[2].n == 1 and r.lines[3].n == 2, "missing price; no estimate last")
end

function T.off_by_default_full_quantities(ns)
  setup(ns, 10000)
  local by = rowsById(ns)
  expectEq(by[2589].want, 20)
  expectEq(by[2772].want, 5)
  expect(not by[2589].left:find("buy %d+ of"), by[2589].left)
end

function T.best_return_first_with_gold_minus_reserve(ns)
  setup(ns, 15000)                 -- 1g 50s, reserve 50s: 10000 to spend
  ns.cartFitToggle()
  local by = rowsById(ns)
  -- linen first (ratio .5): 20 x 100 = 2000; ore (.1): 5 x 1000 = 5000; 3000 left: trinket (no estimate) 3 x 500 = 1500
  expectEq(by[2589].want, 20)
  expectEq(by[2772].want, 5)
  expectEq(by[7777].want, 3)
  MOCK.money = 9000                -- 4000 to spend
  by = rowsById(ns)
  expectEq(by[2589].want, 20, "2000")
  expectEq(by[2772].want, 2, "2 of 5 ore: 2000")
  expectEq(by[7777].want, 0, "nothing left for the trinket")
  expect(by[2772].left:find("buy 2 of 5"), by[2772].left)
  expect(by[7777].right == "doesn't fit" and by[7777].note:find("Doesn't fit"), by[7777].right)
  local head = ns.ahRows("Shopping")[1]
  expect(head.pin and head.left:find("Best return first") and head.right:find("of"), tostring(head.left) .. " / " .. tostring(head.right))
  expect(by[4306] == nil or by[4306].want == nil, "the Neutral line isn't allocated here")
end

function T.proportional_and_off_restores(ns)
  setup(ns, 9000)                  -- 4000; total 2000 + 5000 + 1500 = 8500: f = 8/17
  ns.cartFitToggle()
  ns.cartFitCycleMode()
  expectEq(ns.cartFitMode(), "prop")
  local by = rowsById(ns)
  expectEq(by[2589].want, math.floor(20 * 4000 / 8500))   -- 9
  expectEq(by[2772].want, math.floor(5 * 4000 / 8500))    -- 2
  expectEq(by[7777].want, math.floor(3 * 4000 / 8500))    -- 1
  ns.cartFitToggle()
  by = rowsById(ns)
  expect(by[2589].want == 20 and by[2772].want == 5 and by[7777].want == 3, "off: full quantities again")
end

function T.buy_stops_at_the_allocated_n_and_bought_counts_apply(ns)
  setup(ns, 9000)
  GoldIntelDB.cartBought = { c1 = 15 }             -- 5 linen left: 500; ore 3500 -> 3 of 5
  ns.cartFitToggle()
  local by = rowsById(ns)
  expectEq(by[2589].want, 5, "the remaining 5")
  expectEq(by[2772].want, 3)
  press(ns.ah.search, 2772, by[2772].max, by[2772].want)
  MOCK.commodity[2772] = { { unitPrice = 900, quantity = 50 } }
  fire("COMMODITY_SEARCH_RESULTS_UPDATED", 2772)
  local plan = ns.buyPlan()
  expect(plan and plan.qty == 3, "Buy buys the allocated 3, not 5: " .. tostring(plan and plan.qty))
  expectEq(select(2, ns.ah.targetFor(2772)), 3, "Search next / Buy use it too")
end

function T.typed_gold_less_what_you_spent_since(ns)
  setup(ns, 100000)
  ns.cartFitToggle()
  ns.cartFitSetOverride("0.5g")                    -- not money: back to your gold
  expectEq(ns.cartFitSettings().override, nil)
  ns.cartFitSetOverride("1")                       -- a bare number is gold
  expectEq(select(1, ns.cartCapital()), 10000)
  expectEq(select(2, ns.cartCapital()), "typed")
  MOCK.money = 97000                               -- spent 3000 since
  expectEq(ns.cartCapital(), 7000)
  ns.cartFitSetOverride("")
  expectEq(ns.cartCapital(), 97000 - 5000, "empty: your gold minus the reserve")
end

function T.cart_page_chips_and_gold_box(ns)
  setup(ns, 9000)
  ns.shell.go("Cart")
  local p = ns.shell.page("Cart")
  local fitChip
  for _, c in ipairs(p.chips) do if c.label:GetText() == "Fit to my gold" then fitChip = c end end
  expect(fitChip, "the option is on the Cart page")
  fitChip:Click()
  expect(ns.cartFitOn(), "turned on")
  expect(p.goldBox and p.goldBox:IsShown(), "the gold box shows")
  local modeChip
  for _, c in ipairs(p.chips) do if c.label:GetText() == "Best return first" and c:IsShown() then modeChip = c end end
  expect(modeChip, "mode chip")
  modeChip:Click()
  expectEq(ns.cartFitMode(), "prop")
  p.goldBox.edit:SetText("2g")
  p.goldBox.edit:GetScript("OnTextChanged")(p.goldBox.edit)
  expectEq(ns.cartFitSettings().override, 20000)
  -- the "To buy here" filter keeps the summary row
  GoldIntelDB.settings.ui.filters.Shopping = { here = true }
  local rows = ns.shell.filterRows("Shopping", ns.ahRows("Shopping"))
  expect(rows[1].pin, "summary row stays on top")
  fitChip:Click()
  expect(not ns.cartFitOn() and not p.goldBox:IsShown(), "off: box hidden")
end

function T.reserve_defaults_to_zero_without_the_data_file_field(ns)
  GoldIntelData.cap = nil
  setup(ns, 9000)
  expectEq(ns.cartReserve(), 0)
  GoldIntelData.cap = { reserve = "lots" }
  expectEq(ns.cartReserve(), 0, "a wrong type reads as 0")
end

return T

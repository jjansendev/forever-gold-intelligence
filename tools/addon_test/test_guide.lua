-- #12: the guided session: the app's board, one trade at a time, through the cart.
local T = {}

function T._data()
  dofile(TEST_DIR .. "/fixtures/cart_houses_data.lua")
  local d = GoldIntelData
  d.markets.horde.opp = {
    { k = "c", id = 9100002, n = "Sample Healing Potion", pl = "Craft 4x", p = 2416, g = 2522, dy = 1, w = 2167, cf = 73, at = "h", to = "h" },
    { k = "f", id = 9000003, n = "Sample Vial", pl = "Buy 7 at <= 14c, relist at ~18c", p = 28, g = 9, dy = 3, w = 5, cf = 73, at = "h", to = "h", q = 7, b = 14 },
    { k = "x", id = 9000005, n = "Sample Herb", pl = "Buy 4 (Neutral)", p = 627, g = 247, dy = 2.5, w = 150, cf = 37, at = "n", to = "h", q = 4, b = 342 },
    { k = "s", id = 9000004, n = "Sample Ore", pl = "Buy 3 at <= 50c", p = 60, g = 6, dy = 10, w = 1, cf = 60, at = "h", to = "h", q = 3, b = 50 },
  }
  return d
end

local function horde()
  MOCK.faction = "Horde"
  MOCK.zone, MOCK.subzone = "Orgrimmar", "Valley of Strength"
  GoldIntelDB.settings.ui = { guideDone = true }
end

local function searches(before)
  local n = 0
  for i = before + 1, #MOCK.calls do if MOCK.calls[i]:find("^SendSearchQuery") then n = n + 1 end end
  return n
end

function T.the_plan_is_the_boards_trades_you_can_start_here_in_order(ns)
  horde()
  local plan = ns.guidePlan("horde")
  expectEq(#plan, 2, "no craft, no Neutral buy")
  expectEq(plan[1].id, 9000003); expectEq(plan[1].q, 7); expectEq(plan[1].b, 14)
  expectEq(plan[2].id, 9000004)
end

function T.a_session_fills_the_cart_and_each_press_searches_the_next_step(ns)
  horde()
  MOCK.items[9000003] = { name = "Sample Vial", sell = 1 }
  MOCK.items[9000004] = { name = "Sample Ore", sell = 1 }
  local g = ns.guideStart("horde")
  expectEq(#g.steps, 2)
  expect(ns.cartLineFor(9000003, "horde"), "in the cart")
  fire("AUCTION_HOUSE_SHOW")
  local before = #MOCK.calls
  press(function() ns.searchNext() end)
  expectEq(searches(before), 1, "one search per press")
  expectEq(ns.ah.target.id, 9000003)
  expectEq(ns.ah.target.want, 7)
  -- bought out: the next press goes to step 2
  ns.cartNoteBought(9000003, 7)
  local st, i = ns.guideCurrent()
  expectEq(st.id, 9000004); expectEq(i, 2)
  before = #MOCK.calls
  press(function() ns.searchNext() end)
  expectEq(ns.ah.target.id, 9000004)
  expectEq(ns.ah.target.want, 3)
  local pr = ns.guideProgress()
  expectEq(pr.done, 1); expectEq(pr.units, 7); expectEq(pr.profit, 28)
  -- skip the last one: the session is done; the next press ends it with a summary
  expect(ns.guideSkip())
  MOCK.printed = {}
  press(function() ns.searchNext() end)
  expect(GoldIntelDB.guide == nil, "ended")
  expect(table.concat(MOCK.printed, " "):find("Session ended: 2 of 2"), table.concat(MOCK.printed, " "))
end

function T.an_item_already_in_the_cart_keeps_its_line(ns)
  horde()
  ns.cartAddLocal(9000003, 2, 10, "horde")
  ns.guideStart("horde")
  local c = ns.cartLineFor(9000003, "horde")
  expectEq(c.q, 2); expectEq(c.max, 10)
  local st = ns.guideCurrent()
  expectEq(st.k, c.k)
end

function T.home_offers_the_session_and_shows_its_progress(ns)
  horde()
  ns.shell.go("Home")
  local p = ns.shell.page("Home")
  ns.homePages.Home.refresh(p)
  expect(p.guideBtn:IsShown(), "offered when the board has trades here")
  expectEq(p.guideBtn:GetText(), "Start session")
  p.guideBtn:GetScript("OnClick")()
  ns.homePages.Home.refresh(p)
  expect(p.dealsTitle:GetText():find("SESSION 1/2"), p.dealsTitle:GetText())
  expectEq(p.guideBtn:GetText(), "Stop session")
  expect(p.skipBtn:IsShown())
  p.guideBtn:GetScript("OnClick")()
  expect(GoldIntelDB.guide == nil)
end

function T.another_house_leaves_search_next_as_it_was(ns)
  horde()
  ns.guideStart("horde")
  expect(ns.guideCurrent() ~= nil)
  GoldIntelDB.guide.kind = "neutral"                 -- a session started at the Neutral house
  expect(ns.guideCurrent() == nil, "not run at another house")
  fire("AUCTION_HOUSE_SHOW")
  MOCK.items[9000003] = { name = "Sample Vial", sell = 1 }
  press(function() ns.searchNext() end)
  expect(GoldIntelDB.guide ~= nil, "Search next here leaves the other house's session alone")
end

return T

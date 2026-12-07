-- The app's Opportunities board on the in-game Home tab (datafile opportunity_rows -> markets[kind].opp).
local T = {}

function T._data()
  dofile(TEST_DIR .. "/fixtures/cart_houses_data.lua")
  local d = GoldIntelData
  d.markets.horde.opp = {
    { k = "c", id = 9100002, n = "Sample Healing Potion", pl = "Craft 4x Sample Healing Potion", p = 2416, g = 2522, dy = 1, w = 2167, cf = 73, at = "h", to = "h" },
    { k = "x", id = 9000005, n = "Sample Herb", pl = "Buy 4 at <= 3s 42c (Neutral), sell at ~4s 15c (Horde)", p = 627, g = 247, dy = 2.5, w = 150, cf = 37, at = "n", to = "h", q = 4, b = 342 },
    { k = "f", id = 9000003, n = "Sample Vial", pl = "Buy 7 at <= 14c, relist at ~18c", p = 22, g = 3, dy = 6.9, w = -26, cf = 73, at = "h", to = "h", q = 7, b = 14 },
  }
  return d
end

local function home(ns)
  MOCK.faction = "Horde"
  MOCK.zone, MOCK.subzone = "Orgrimmar", "Valley of Strength"
  GoldIntelDB.settings.ui = { guideDone = true }
  ns.shell.go("Home")
  local p = ns.shell.page("Home")
  p.deals:SetHeight(600)
  ns.homePages.Home.refresh(p)
  return p
end

function T.home_lists_the_boards_trades_you_can_start_here_first(ns)
  local p = home(ns)
  local rows = p.deals.data
  expectEq(#rows, 3)
  expect(rows[1].left:find("Craft") and rows[1].left:find("Sample Healing Potion"), rows[1].left)
  expect(rows[2].left:find("Flip"), "the Horde flip is next: you can start it here " .. rows[2].left)
  expect(rows[3].left:find("buy at Neutral"), "the Neutral buy comes last, labelled " .. rows[3].left)
  expect(rows[1].right:find("/day"), rows[1].right)
  expect(rows[2].right:find("risky"), "a negative worst-likely profit is flagged")
  expect(p.dealsTitle:GetText():find("BEST TRADES HERE"), p.dealsTitle:GetText())
end

function T.a_click_searches_a_trade_you_can_start_here_with_its_quantity(ns)
  local p = home(ns)
  MOCK.items[9000003] = { name = "Sample Vial", sell = 1 }
  fire("AUCTION_HOUSE_SHOW")
  local before = #MOCK.calls
  press(function() p.deals.data[2].onClick() end)
  local searched = false
  for i = before + 1, #MOCK.calls do if MOCK.calls[i]:find("^SendSearchQuery") then searched = true end end
  expect(searched, "one search")
  expectEq(ns.ah.target.id, 9000003)
  expectEq(ns.ah.target.want, 7)
  -- a craft row just says its plan
  MOCK.printed = {}
  press(function() p.deals.data[1].onClick() end)
  expect(table.concat(MOCK.printed, " "):find("Craft 4x"), table.concat(MOCK.printed, " "))
end

function T.without_a_board_home_shows_the_flip_deals_as_before(ns)
  GoldIntelData.markets.horde.opp = nil
  local p = home(ns)
  expect(p.dealsTitle:GetText():find("BEST DEALS"), p.dealsTitle:GetText())
end

return T

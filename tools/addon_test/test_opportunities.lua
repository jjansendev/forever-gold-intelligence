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

function T.best_post_price_from_the_last_search(ns)
  MOCK.faction = "Horde"
  MOCK.zone, MOCK.subzone = "Orgrimmar", "Valley of Strength"
  expect(ns.bestPostPrice(9000005, 1, "horde") == nil, "no search this visit: nothing")
  ns.ah.listingsSeen = { [9000005] = { { unit = 420, qty = 2 }, { unit = 500, qty = 30 }, { unit = 300, qty = 5, mine = true } } }
  local b = ns.bestPostPrice(9000005, 1, "horde")                -- sells ~6.3/day (low end): a quarter is yours
  expectEq(b.price, 419, "1c under the cheapest other seller sells first")
  expectEq(b.ahead, 0)
  -- 40 to post: under 7 days only below the 500s; the most gold per day
  local b2 = ns.bestPostPrice(9000005, 8, "horde")
  expect(b2 and b2.days <= 7, "within a week")
end

-- 0.24.0: the board row's confidence is the app's conf_effective (aged to the file's time); a stale row (st = 1) says
-- "stale" with its age instead of a bare percentage, in the list and in the detail card
function T.a_stale_board_row_says_stale_with_its_age_never_a_bare_percent(ns)
  GoldIntelData.markets.horde.opp[1].st = 1
  GoldIntelData.markets.horde.opp[1].ag = 4074
  GoldIntelData.markets.horde.opp[1].cf = 3
  local p = home(ns)
  local row = p.deals.data[1]
  expect(row.cells.conf:find("stale"), row.cells.conf)
  expect(not row.cells.conf:find("3%%"), "no bare percent on a stale row: " .. row.cells.conf)
  local card = row.card[#row.card][2]
  expectEq(card, "3% (stale, 2 d old)")
  expectEq(ns.oppConfText({ cf = 73 }), "73%")
  expectEq(ns.oppConfText({ cf = 40, st = 1, ag = 125 }), "40% (stale, 2 h old)")
end

return T

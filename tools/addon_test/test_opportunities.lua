-- The app's Opportunities board on the in-game Home tab (datafile opportunity_rows -> markets[kind].opp).
local T = {}
local function strip(s) return (tostring(s or ""):gsub("|c%x%x%x%x%x%x%x%x", ""):gsub("|r", "")) end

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
  -- L3: not in board order, and the title says so; each row keeps its board rank (the Neutral buy is #2, shown last)
  expect(p.dealsTitle:GetText():find("start here first", 1, true) and p.dealsTitle:GetText():find("board rank", 1, true),
         p.dealsTitle:GetText())
  expectEq(rows[3].rank, 2)
  expect(strip(rows[3].left):find("^2 "), rows[3].left)
  expect(strip(rows[2].left):find("^3 "), rows[2].left)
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
  expectEq(strip(row.cells.conf), "Low", "the short cell keeps its word")
  expect(row.cells.conf:find(ns.ui.hex(ns.ui.C.bad), 1, true) == 1, "a stale Low stays red: " .. row.cells.conf)
  expect(not row.cells.conf:find("3%%"), "no bare percent in the cell: " .. row.cells.conf)
  expect(row.stale == true, "the stale row gets the amber edge")
  local card = row.card[#row.card][2]
  expect(card:find("^Low 3%% · stale %d+ d old$"), card)
  expectEq(ns.oppConfText({ cf = 73 }), "High 73%")
  expect(ns.oppConfText({ cf = 40, st = 1, ag = 125 }):find("^Medium 40%% · stale %d+ h ago$"), ns.oppConfText({ cf = 40, st = 1, ag = 125 }))
  expect(ns.oppConfText({ st = 1, ag = 125 }):find("^Unrated · stale %d+ h ago$"), ns.oppConfText({ st = 1, ag = 125 }))
end

-- Overhaul slice 4: the Home board is the dashboard's board. Each row carries the board's recommendation id (ri), its
-- board rank (its place in the list, or rk), the Trading Desk's "Best actions now" place (ba) and the limits it fails
-- (nx); the columns are Buy <=, Expected, Worst, Per day, Days and the confidence chip, every P&L figure signed.
local function slice4(ns)
  local opp = GoldIntelData.markets.horde.opp
  opp[1].ri, opp[1].ba = "craft:9100002:forever.us.pvp.horde>forever.us.pvp.horde", 1
  opp[2].ri, opp[2].nx = "cross:9000005:forever.us.pvp.neutral>forever.us.pvp.horde", "cf"
  opp[3].ri = "flip:9000003:forever.us.pvp.horde>forever.us.pvp.horde"
  opp[4] = { k = "f", id = 9000007, ri = "flip:9000007:forever.us.pvp.horde>forever.us.pvp.horde", n = "Sample Cloth",
             pl = "Buy 3", p = 40, g = 6, dy = 7, w = 2, cf = 80, at = "h", to = "h", q = 3, b = 50, ba = 2, rk = 41 }
  return home(ns)
end

function T.board_rows_carry_rank_best_actions_limits_and_the_apps_id(ns)
  local p = slice4(ns)
  local rows = p.deals.data
  expectEq(#rows, 4)
  local by = {}
  for _, r in ipairs(rows) do by[r.ri] = r end
  local craft = by["craft:9100002:forever.us.pvp.horde>forever.us.pvp.horde"]
  expect(craft and craft.rank == 1 and craft.best == 1, "board rank 1, best action 1")
  expect(strip(craft.left):find("^1 Best 1 Craft  Sample Healing Potion"), strip(craft.left))
  expect(craft.left:find(ns.ui.hex(ns.ui.C.intel) .. "Craft", 1, true), "the strategy tag in the intel colour")
  expect(craft.left:find(ns.ui.hex(ns.ui.C.gold) .. "Best 1", 1, true), "the best action in gold")
  local cross = by["cross:9000005:forever.us.pvp.neutral>forever.us.pvp.horde"]
  expectEq(cross.rank, 2)
  expect(cross.left:find("outside your limits", 1, true) and cross.limits:find("confidence below your minimum", 1, true)
    and cross.limits:find("prices are stale", 1, true), tostring(cross.limits))
  local tip = table.concat(cross.tip, " ")
  expect(tip:find("Outside your limits: confidence below your minimum; prices are stale", 1, true), tip)
  expect(tip:find("App id: cross:9000005:", 1, true), "the app's id in the tooltip: " .. tip)
  local appended = by["flip:9000007:forever.us.pvp.horde>forever.us.pvp.horde"]
  expect(appended.rank == 41 and appended.best == 2, "a best action below the first rows keeps its board rank (rk)")
end

function T.board_cells_are_signed_estimates_with_a_worst_likely_column(ns)
  local C = ns.ui.C
  local p = slice4(ns)
  local flip
  for _, r in ipairs(p.deals.data) do if r.ri and r.ri:find("^flip:9000003") then flip = r end end
  expectEq(flip.cells.worst[1], ns.ui.hex(C.bad) .. "-26c|r", "a loss: minus sign and the loss colour")
  expectEq(flip.cells.profit[1], ns.ui.hex(C.good) .. "+22c|r")
  expectEq(strip(flip.cells.buy[1]), "14c")
  expectEq(strip(flip.cells.conf), "High")
  -- a missing figure is "n/a", never a made-up 0
  GoldIntelData.markets.horde.opp[3].w = nil
  ns.homePages.Home.refresh(p)
  for _, r in ipairs(p.deals.data) do if r.ri and r.ri:find("^flip:9000003") then flip = r end end
  expectEq(strip(flip.cells.worst), "n/a")
  local labels = {}
  for _, c in ipairs(ns.shell.BOARD_COLUMNS) do labels[#labels + 1] = c.label end
  expectEq(table.concat(labels, ","), "Buy <=,Expected,Worst,Per day,Days,Conf")
  expect(p.dealsTitle:GetText():find("estimates", 1, true), p.dealsTitle:GetText())
end

function T.stale_board_rows_get_the_amber_edge_and_best_rows_the_gold_one(ns)
  local C = ns.ui.C
  GoldIntelData.markets.horde.opp[1].ba = 1
  GoldIntelData.markets.horde.opp[3].st, GoldIntelData.markets.horde.opp[3].ag = 1, 3 * 1440
  local p = home(ns)
  local seen = {}
  for _, line in ipairs(p.deals.rows) do
    if line:IsShown() and line.data then seen[line.data.left] = { shown = line.edge:IsShown(), stale = line.data.stale, edge = line.data.edge } end
  end
  local n = 0
  for left, e in pairs(seen) do
    if left:find("Sample Vial", 1, true) then n = n + 1; expect(e.shown and e.stale, "stale: amber edge") end
    if left:find("Healing Potion", 1, true) then n = n + 1; expect(e.shown and e.edge == C.gold, "best action: gold edge") end
    if left:find("Sample Herb", 1, true) then n = n + 1; expect(not e.shown, "a plain row: no edge") end
  end
  expectEq(n, 3)
end

return T

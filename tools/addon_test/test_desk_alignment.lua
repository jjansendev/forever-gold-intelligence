-- Overhaul slice 4: the in-game window aligned with the dashboard's trading desk. The Deals tab's Board view (the app's
-- Opportunities board: same rows, ids and order as Home and the Trading Desk), stale rows marked in every table, the
-- dashboard's confidence words and age wording, signed P&L, the intel colour, one row height, and unknown export keys.
local T = {}

local NOW = 1795600000
local function strip(s) return (tostring(s or ""):gsub("|c%x%x%x%x%x%x%x%x", ""):gsub("|r", "")) end

local function board()
  return {
    { k = "c", id = 9100002, ri = "craft:9100002:m.horde>m.horde", n = "Healing Potion", pl = "Craft 4x", p = 2416, g = 2522, dy = 1,
      w = 2167, cf = 73, at = "h", to = "h", ag = 10, ba = 1 },
    { k = "x", id = 4306, ri = "cross:4306:m.neutral>m.horde", n = "Silk Cloth", pl = "Buy 4 (Neutral)", p = 627, g = 247, dy = 2.5,
      w = 150, cf = 37, at = "n", to = "h", q = 4, b = 342, ag = 10, nx = "c" },
    { k = "f", id = 2589, ri = "flip:2589:m.horde>m.horde", n = "Linen Cloth", pl = "Buy 7 at <= 14c", p = 22, g = 3, dy = 6.9,
      w = -26, cf = 73, at = "h", to = "h", q = 7, b = 14, ag = 3000, st = 1, zz = "a key from a newer app" },
  }
end

function T._data()
  return { v = 2, vm = 1, t = NOW, vendor = {}, app = "http://127.0.0.1:9999",
    markets = { horde = { t = NOW - 600, cur = 1, items = {}, deals = {}, cross = {}, toVendor = {}, vendorFlips = {},
                          shopping = {}, watch = {}, recipes = {}, opp = board() } },
    ext = { v = 1, deals = { v = 1, t = NOW - 5 * 60, houses = { horde = { flips = { rows = {
      { id = "flip:2589", item = 2589, n = "Linen Cloth", b = 90, u = 20, c = 1800, s = 140, p = 700, r = 0.389, cf = 72, fl = "", ag = 10 },
      { id = "flip:2772", item = 2772, n = "Iron Ore", b = 900, u = 5, c = 4500, s = 1400, p = -1900, r = -0.42, cf = 40, fl = "Mt2", ag = 900 },
    } } } } } } }
end

local function items()
  MOCK.items[2589] = { name = "Linen Cloth", sell = 13, stack = 20, classID = 7 }
  MOCK.items[2772] = { name = "Iron Ore", sell = 50, stack = 20, classID = 7 }
  MOCK.items[4306] = { name = "Silk Cloth", sell = 150, stack = 20, classID = 7 }
end

local function open(ns, view)
  items()
  MOCK.faction = "Horde"
  MOCK.zone, MOCK.subzone = "Orgrimmar", "Valley of Strength"
  GoldIntelDB.settings.ui = { guideDone = true }
  ns.toggleUI("TabDeals")
  ns.shell.settings().dealsView = view
  local pg = ns.shell.page("TabDeals")
  for _, tb in ipairs(pg.tables) do tb.body.GetHeight = function() return 10 * ns.ui.ROW_H end end
  ns.shell.refresh()
  for _, tb in ipairs(pg.tables) do if tb:IsShown() then return pg, tb end end
end

function T.the_deals_board_view_is_the_apps_board_in_its_order(ns)
  local pg, tb = open(ns, "board")
  local s = tb:Snapshot()
  expectEq(table.concat(s.header, ","), "Item,#,Strategy,Expected,Worst,Per day,Days,Conf")
  expectEq(#s.rows, 3)
  expectEq(s.rows[1][1], "Healing Potion")
  expectEq(s.rows[1][2], "1")
  expectEq(s.rows[1][3], "Best 1 Craft", "the Desk's best action, then the strategy tag")
  expectEq(s.rows[3][2], "3", "sorted by board rank")
  expect(s.stale[3] and not s.stale[1], "the stale row (st = 1) is marked, the others are not")
  expect(s.rows[3][8]:find("^Stale"), "a stale row's chip says Stale: " .. s.rows[3][8])
  expect(s.rows[1][8]:find("^High · "), s.rows[1][8])
  expect(s.rows[2][8]:find("^Low · "), s.rows[2][8])
  local ids = {}
  for _, r in ipairs(tb.view) do ids[#ids + 1] = r.ri end
  expectEq(table.concat(ids, " "), "craft:9100002:m.horde>m.horde cross:4306:m.neutral>m.horde flip:2589:m.horde>m.horde",
           "the same ids as the dashboard, in its order")
  -- the cells draw the estimates signed; Worst shows the loss with its minus sign
  local line
  for _, l in ipairs(tb.lines) do if l.data and l.data.ri and l.data.ri:find("^flip:2589") then line = l end end
  expect(line and line.edge:IsShown(), "the stale row's amber edge")
  local col = {}
  for _, c in ipairs(tb.cols) do col[c.key] = c end
  expectEq(col.w.draw(line.data), ns.ui.hex(ns.ui.C.bad) .. "-26c|r", "Worst: a loss with its minus sign")
  expectEq(col.p.draw(line.data), ns.ui.hex(ns.ui.C.good) .. "+22c|r", "Expected: signed")
  line.data.w = nil
  expectEq(col.w.text(line.data), "n/a", "a missing figure is n/a, never 0")
  line.data.w = -26
  expect(pg.viewBar.buttons[5].label:GetText() == "Board", "the fifth view")
end

function T.board_view_search_is_one_press_one_request_and_cart_is_none(ns)
  fire("AUCTION_HOUSE_SHOW")
  local _, tb = open(ns, "board")
  local flip, cross, craft
  for _, l in ipairs(tb.lines) do
    if l.data and l.data.ri then
      if l.data.ri:find("^flip") then flip = l elseif l.data.ri:find("^cross") then cross = l else craft = l end
    end
  end
  expect(not craft.buttons[2]:IsShown() and not craft.buttons[1]:IsShown(), "a craft: nothing to add or search")
  expect(not cross.buttons[2]:IsShown(), "bought at Neutral: no Search at the Horde house")
  local n0 = #MOCK.calls
  flip.buttons[2]:Click()
  expectEq(#MOCK.calls - n0, 1, "Search: one request")
  expect(MOCK.calls[#MOCK.calls]:find("^SendSearchQuery 2589"), MOCK.calls[#MOCK.calls])
  expect(ns.ah.target.id == 2589 and ns.ah.target.max == 14 and ns.ah.target.want == 7, "the board row's limit and quantity")
  n0 = #MOCK.calls
  cross.buttons[1]:Click()                                           -- Cart (not a press)
  flip:GetScript("OnClick")(flip, "LeftButton")                      -- a row click
  expectEq(#MOCK.calls - n0, 0, "Cart and a row click send nothing")
  local c = GoldIntelDB.cartAdd[#GoldIntelDB.cartAdd]
  expect(c and c.id == 4306 and c.at == "neutral" and c.q == 4 and c.max == 342, "cart line for the house it is bought at")
end

function T.board_view_without_a_board_says_so(ns)
  GoldIntelData.markets.horde.opp = nil
  local _, tb = open(ns, "board")
  local s = tb:Snapshot()
  expectEq(#s.rows, 0)
  expect(s.empty and s.empty:find("no Opportunities board", 1, true), tostring(s.empty))
end

function T.stale_rows_in_any_tab_table_get_the_amber_edge(ns)
  local _, tb = open(ns, "flips")
  local s = tb:Snapshot()
  -- Iron Ore: ag 900 min = 15 h (+ the section's 5 min): past the 12 h; Linen Cloth: 15 min
  local byName = {}
  for i, r in ipairs(s.rows) do byName[r[1]] = s.stale[i] end
  expect(byName["Iron Ore"] == true and byName["Linen Cloth"] == false, "stale marks")
  for _, l in ipairs(tb.lines) do
    if l.data then expectEq(l.edge:IsShown(), l.data.n == "Iron Ore", l.data.n .. ": edge only on the stale row") end
  end
  -- the trust cell: the whole badge says Stale; its short form too
  local iron
  for _, r in ipairs(tb.view) do if r.n == "Iron Ore" then iron = r end end
  local badge = strip((ns.tabs.badge(iron, tb.sec)))
  expect(badge:find("^Stale 40%% · median"), badge)
  expect(strip(ns.tabs.badgeShort(iron, tb.sec)):find("^Stale %d+h$"), strip(ns.tabs.badgeShort(iron, tb.sec)))
  -- a loss in the profit column keeps its sign (the column's drawing, whatever the mock window's width)
  local profit
  for _, c in ipairs(tb.cols) do if c.key == "p" then profit = c end end
  local drawn = profit.draw(iron)
  expectEq(drawn, ns.ui.hex(ns.ui.C.bad) .. "-19s|r", "the loss drawn with its minus sign")
end

function T.confidence_words_and_ages_match_the_dashboard(ns)
  local ui = ns.ui
  expectEq((ui.confLevel(0.7)), "High")
  expectEq((ui.confLevel(0.69)), "Medium")
  expectEq((ui.confLevel(0.4)), "Medium")
  expectEq((ui.confLevel(0.39)), "Low")
  expectEq((ui.confLevel(nil)), "Unrated")
  expectEq((ui.confLevel(0.95, true)), "Stale", "stale data never reads High")
  local _, col = ui.confLevel(0.95, true)
  expect(col == ui.C.warn, "Stale is amber")
  expectEq(ui.ageWords(30), "just now")
  expectEq(ui.ageWords(23 * 60), "23 min ago")
  expectEq(ui.ageWords(5 * 3600), "5 h ago")
  expectEq(ui.ageWords(3 * 86400), "3 d old")
  local _, plain = ui.confChip(0.8, 3 * 86400)
  expectEq(plain, "Stale · 3 d old", "past 12 h: stale by its age")
  _, plain = ui.confChip(0.8, 600)
  expectEq(plain, "High · 10 min ago")
  _, plain = ui.confChip(0.5, 600, false, true)
  expectEq(plain, "Med")
  _, plain = ui.confChip(0.5, 2 * 86400, true, true)
  expectEq(plain, "Stale 2d")
end

function T.pnl_is_signed_and_missing_is_na_never_zero(ns)
  local ui, C = ns.ui, ns.ui.C
  expectEq(ui.pnl(120), ui.hex(C.good) .. "+1s 20c|r")
  expectEq(ui.pnl(-45), ui.hex(C.bad) .. "-45c|r")
  expectEq(strip(ui.pnl(nil)), "n/a")
  expectEq(strip(ns.signedOr(nil)), "n/a")
end

function T.palette_has_the_intel_colour_and_one_row_height(ns)
  local ui = ns.ui
  expectEq(ui.hex(ui.C.intel), "|cff55c8f2", "the dashboard's --intel")
  expectEq(ui.ROW_H, 24)
  local _, tb = open(ns, "flips")
  expectEq(tb.lines[1]:GetHeight(), ui.ROW_H, "tab tables use the shared row height")
  ns.shell.go("Home")
  expectEq(ns.shell.page("Home").deals.rows[1]:GetHeight(), ui.ROW_H, "the Home board too")
end

function T.unknown_export_keys_are_ignored(ns)
  -- a row from a newer app (zz) renders like any other: an older addon reads only the keys it knows
  local rows = ns.homeOppRows(GoldIntelData.markets.horde.opp, "horde")
  expectEq(#rows, 3)
  for _, r in ipairs(rows) do expect(not tostring(r.left):find("newer app", 1, true), "unknown key not shown") end
end

function T.the_stale_banner_uses_the_dashboards_wording(ns)
  GoldIntelData.ext.deals.t = NOW - 3 * 86400
  open(ns, "flips")
  local h = ns.shell.page("TabDeals").header
  expect(h.stale and h.banner:IsShown(), "stale banner")
  expectEq(h.banner:GetText(), "Stale · 3 d old: let the app update, then Save now (/reload).")
end

return T

-- Deals & flips tab (TabDeals.lua, P5-03) and the core-list row ages after a quick write.
local T = {}

local NOW = 1795600000

local function rows()
  return {
    flips = { rows = {
      { id = "flip:2589", item = 2589, n = "Linen Cloth", b = 90, u = 20, c = 1800, s = 140, ct = 140, p = 700, r = 0.389, cf = 72, fl = "", ag = 10 },
      { id = "flip:2772", item = 2772, n = "Iron Ore", b = 900, u = 5, c = 4500, s = 1400, ct = 350, p = 1900, r = 0.42, cf = 40, fl = "Mt2", ag = 30, vd = "?" },
    }, total = 9 },
    cross = { rows = {
      { id = "cross:4306:neutral>horde", item = 4306, n = "Silk Cloth", at = "neutral", to = "horde", b = 300, cm = 260, u = 10,
        c = 2500, s = 500, ct = 250, p = 2200, r = 0.88, dm = "m", cf = 50, fl = "", ag = 20 },
      { id = "cross:2589:horde>neutral", item = 2589, n = "Linen Cloth", at = "horde", to = "neutral", b = 100, cm = 95, u = 40,
        c = 3600, s = 200, ct = 1200, p = 3000, r = 3.5, cf = 45, fl = "", ag = 20 },
    } },
    tovendor = { rows = { { id = "vendor:2772", item = 2772, n = "Iron Ore", u = 3, ch = 40, b = 45, vs = 50, c = 130, p = 20, r = 0.15, cf = 80, fl = "", ag = 5 } } },
    fromvendor = { rows = {}, err = 1 },
  }
end

local function data(ext)
  return { v = 2, vm = 1, t = NOW, vendor = {}, app = "http://127.0.0.1:9999",
    markets = { horde = { t = NOW - 600, cur = 1, items = {}, deals = {}, cross = {}, toVendor = {}, vendorFlips = {},
                          shopping = {}, watch = {}, recipes = {} } },
    ext = ext }
end

function T._data()
  return data({ v = 1, deals = { v = 1, t = NOW - 5 * 60, st = "balanced",
                                 ev = { horde = { n = "Raids unlock", d = 7, s = { "Dreamfoil", "Elemental Fire" } } },   -- eventplaybook.py
                                 houses = { horde = rows(), neutral = { flips = { rows = {} }, cross = rows().cross } } } })
end

local function items()
  MOCK.items[2589] = { name = "Linen Cloth", sell = 13, stack = 20, classID = 7 }
  MOCK.items[2772] = { name = "Iron Ore", sell = 50, stack = 20, classID = 7 }
  MOCK.items[4306] = { name = "Silk Cloth", sell = 150, stack = 20, classID = 7 }
end
local function strip(s) return (tostring(s or ""):gsub("|c%x%x%x%x%x%x%x%x", ""):gsub("|r", "")) end

local function open(ns, view)
  items()
  GoldIntelDB.settings.ui = { guideDone = true }
  ns.toggleUI("TabDeals")
  ns.shell.settings().dealsView = view
  local pg = ns.shell.page("TabDeals")
  for _, tb in ipairs(pg.tables) do tb.body.GetHeight = function() return 220 end end      -- 10 rows of 22 px
  ns.shell.refresh()
  return pg
end
local function shownTable(pg)
  for i, tb in ipairs(pg.tables) do if tb:IsShown() then return tb, i end end
end

function T.registered_in_the_sidebar_before_settings(ns)
  local keys = table.concat(ns.shell.navKeys(), ",")
  expect(keys:find("TabDeals", 1, true) and keys:find("TabDeals", 1, true) < keys:find("More", 1, true), keys)
  expectEq(ns.tabs.registered.TabDeals.ext, "deals")
end

function T.flips_sorted_by_profit_with_the_trust_badge_and_top_n_of_m(ns)
  local pg = open(ns, "flips")
  local snap = ns.tabs.snapshot("TabDeals")
  expectEq(snap.state, "ok")
  expect(snap.header:find("5 min old · top 2 of 9 · Horde", 1, true), snap.header)
  local tb, i = shownTable(pg)
  expectEq(i, 1, "the Flips list")
  local s = tb:Snapshot()
  expectEq(s.rows[1][1], "Iron Ore", "profit, high first")
  expectEq(strip(s.rows[1][2]), "9s", "Buy <=")
  expectEq(s.rows[1][5], "42%", "ROI")
  expect(strip(s.rows[1][6]):find("^Medium 40%% · median 35m"), strip(s.rows[1][6]))     -- ag 30 + the section's 5 min
  expectEq(s.actions[1] .. "," .. s.actions[2], "Cart,Search")
end

function T.upcoming_raid_line_in_the_header_for_its_house(ns)
  open(ns, "flips")
  local snap = ns.tabs.snapshot("TabDeals")
  expect(snap.header:find("Upcoming: Raids unlock in 7 days - stock: Dreamfoil, Elemental Fire (estimate)", 1, true), snap.header)
  ns.shell.settings().dealsHouse = "neutral"
  ns.shell.refresh()
  snap = ns.tabs.snapshot("TabDeals")
  expect(not snap.header:find("Upcoming", 1, true), "no event line for a house without one: " .. snap.header)
  ns.shell.settings().dealsHouse = nil
end

function T.cross_route_check_colour_and_house_switch(ns)
  local pg = open(ns, "cross")
  local tb = shownTable(pg)
  local s = tb:Snapshot()
  expectEq(s.rows[1][1], "Linen Cloth")
  expectEq(s.rows[1][2], "H > N")
  expectEq(s.rows[2][2], "N > H")
  -- the house chip: Horde (here) -> Neutral
  expectEq(pg.houseChip.label:GetText(), "Horde (here)")
  pg.houseChip:Click()
  expectEq(pg.houseChip.label:GetText(), "Neutral")
  expect(ns.tabs.snapshot("TabDeals").header:find("Neutral", 1, true), "header names the house")
  ns.shell.settings().dealsView = "flips"
  ns.shell.refresh()
  expectEq(shownTable(pg):Snapshot().empty, "No flips at this house with the app's current data (the app's Flipping page says why items were skipped).")
  pg.houseChip:Click()
  expectEq(pg.houseChip.label:GetText(), "Horde (here)", "back to the house you're at")
end

function T.a_list_the_app_failed_says_so(ns)
  local pg = open(ns, "fromvendor")
  local s = shownTable(pg):Snapshot()
  expectEq(s.empty, "The app couldn't build this list (the app's log has the details).")
  expectEq(s.actions[1], "App")
  expectEq(#s.actions, 1, "no AH action for vendor stock")
end

function T.search_is_one_request_per_press_cart_and_row_click_none(ns)
  fire("AUCTION_HOUSE_SHOW")
  local pg = open(ns, "flips")
  local tb = shownTable(pg)
  local line = tb.lines[1]
  local n0 = #MOCK.calls
  line.buttons[2]:Click()
  expectEq(#MOCK.calls - n0, 1, "Search: one request")
  expect(MOCK.calls[#MOCK.calls]:find("^SendSearchQuery 2772"), MOCK.calls[#MOCK.calls])
  expect(ns.ah.target.id == 2772 and ns.ah.target.max == 900 and ns.ah.target.want == 5, "target = the row's limit and units")
  -- a second request inside the same press is refused (the gate)
  local twice = ns.pressed(function() line.buttons[2]:GetScript("OnClick")(line.buttons[2]); return ns.ahRequest("x", function() end) end)
  n0 = #MOCK.calls
  expectEq(twice(), false, "one request per press")
  expectEq(#MOCK.calls - n0, 1)
  n0 = #MOCK.calls
  line.buttons[1]:Click()                                           -- Cart
  line:GetScript("OnClick")(line, "LeftButton")                     -- row click: the app link
  expectEq(#MOCK.calls - n0, 0, "Cart and a row click send nothing")
  local c = GoldIntelDB.cartAdd[1]
  expect(c.id == 2772 and c.q == 5 and c.max == 900 and c.at == "horde" and c.g == "flip" and c.to == "horde" and c.s == 1400, "cart entry")
end

function T.cross_bought_at_the_other_house(ns)
  fire("AUCTION_HOUSE_SHOW")
  local pg = open(ns, "cross")
  local tb = shownTable(pg)
  local line = tb.lines[2]                                          -- Silk Cloth: buy at Neutral
  expectEq(line.data.at, "neutral")
  expect(not line.buttons[2].enabled, "Search only at the house you buy at")
  local n0 = #MOCK.calls
  line.buttons[2]:Click()
  expectEq(#MOCK.calls, n0, "disabled: nothing sent")
  line.buttons[1]:Click()
  local c = GoldIntelDB.cartAdd[1]
  expect(c.id == 4306 and c.at == "neutral" and c.to == "horde" and c.max == 260 and c.q == 10 and c.g == "cross", "cart for the Neutral house")
  line.buttons[1]:Click()
  expectEq(#GoldIntelDB.cartAdd, 1, "adding again updates the entry")
  -- the row bought here: Search works
  line = tb.lines[1]
  n0 = #MOCK.calls
  line.buttons[2]:Click()
  expectEq(#MOCK.calls - n0, 1)
  expectEq(ns.ah.target.max, 95, "the app's cart limit, not the break-even")
end

function T.closed_ah_disables_search(ns)
  local pg = open(ns, "flips")
  local line = shownTable(pg).lines[1]
  expect(not line.buttons[2].enabled, "no AH open")
  local snap = ns.tabs.snapshot("TabDeals")
  expectEq(snap.bar.main, "Save now")
  expect(snap.bar.status:find("Open the Auction House", 1, true), snap.bar.status)
end

function T.section_states(ns)
  GoldIntelData = data({ v = 1 })
  open(ns, "flips")
  expectEq(ns.tabs.snapshot("TabDeals").state, "missing")
  GoldIntelData = data({ v = 1, deals = { v = 2, t = NOW, houses = {} } })
  ns.shell.refresh()
  expectEq(ns.tabs.snapshot("TabDeals").state, "version")
  GoldIntelData = data({ v = 1, deals = { v = 1, t = NOW, err = "build failed" } })
  ns.shell.refresh()
  expectEq(ns.tabs.snapshot("TabDeals").state, "error")
  -- 7 h old: the stale banner (6 h for deals), the rows stay
  GoldIntelData = T._data()
  GoldIntelData.ext.deals.t = NOW - 7 * 3600
  ns.shell.refresh()
  local snap = ns.tabs.snapshot("TabDeals")
  expect(snap.stale and #snap.tables[1].rows == 2, "stale but shown")
end

-- The quick write (cart sent) moves GoldIntelData.t on and keeps the price lists from the last full
-- build: a core row dated by `ob` keeps its real age; one without (an older app) counts from the file.
function T.core_rows_keep_their_age_after_a_quick_write(ns)
  GoldIntelData = data({ v = 1 })
  GoldIntelData.t = MOCK.time                          -- just rewritten by a quick write
  local built = MOCK.time - 3600                       -- the full build an hour ago
  local row = { id = 2589, cf = 70, fl = "", ag = 10, ob = built - 600 }
  local t = ns.data.rowTrust(row, "horde")
  expectEq(t.age, 3600 + 600, "dated by its observation time")
  local old = { id = 2589, cf = 70, fl = "", ag = 10 }
  expectEq(ns.data.rowTrust(old, "horde").age, 600, "an older file: ag from the file's t")
end

return T

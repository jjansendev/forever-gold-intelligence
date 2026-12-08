-- Bug hunt remediation (addontrade), roadmap 6.1: the window and its lists
-- (GB-045/130, 046, 126, 127, 128, 129, 131, 132, 133, 134, 135, 136, 137, 138, 139, 158, 159; GB-156 is in test_tabs)
local T = {}

function T._data()
  local rows = {}
  for i = 1, 40 do
    rows[i] = { id = "a:1:" .. i, item = 2589, n = "Item " .. string.format("%02d", i), ch = "Alt", h = "horde", aid = 1000 + i,
                q = 1, u = 100 + i, st = "a", seen = MOCK.time - 3600 }
  end
  rows[41] = { id = "a:1:41", item = 2772, n = "Iron Ore", ch = "Alt", h = "horde", aid = 2000, q = 1, u = 500, cn = 500, st = "a", seen = MOCK.time - 3600 }
  rows[42] = { id = "a:1:42", item = 4306, n = "Silk Cloth", ch = "Alt", h = "horde", aid = 2001, q = 1, u = 300, cn = 310, st = "a", seen = MOCK.time - 3600 }
  return { v = 2, vm = 1, t = MOCK.time, vendor = {}, app = "http://127.0.0.1:9999",
    markets = { horde = { t = MOCK.time - 600,
      items = { [2589] = "120,110,40,130,B", [2772] = "500,480,10,520,", [6000] = "5000,4800,2,5200,", [4306] = "300,290,5,310," },
      deals = { { id = 2589, n = "Linen Cloth", b = 100, u = 20, s = 130, p = 400 }, { id = 2772, n = "Iron Ore", b = 300, u = 10, s = 600, p = 250000 } },
      cross = {}, toVendor = {}, vendorFlips = {}, shopping = {}, watch = {}, recipes = {} } },
    ext = { v = 1,
      auctions = { v = 1, t = MOCK.time - 60, mine = { rows = rows, total = 42 },
                   sum = { active = 42, undercut = 3, lv = 90000, sw = 1710, ep = 40000 } },
      intel = { v = 1, t = MOCK.time - 60, houses = { horde = { rows = {
        { item = 2589, n = "Linen Cloth", w = "c", s = 130, b = 100, mv = 120, mn = 110, md = 115, t7 = 0.05, t30 = 0.1, d = 40, vs = 13, cf = 80, fl = "" },
        { item = 2772, n = "Iron Ore", w = "c", s = 600, b = 300, mv = 500, mn = 480, md = 490, t7 = 0.05, t30 = 0.1, d = 10, vs = 50, cf = 80, fl = "" } },
        total = 2 } } },
      crafting = { v = 1, t = MOCK.time - 60, chars = { { n = "Tester" } }, houses = { horde = { rows = {}, rc = 1 } },
        plans = { { id = "p1", ch = 1, pr = "Tailoring", s0 = 1, s1 = 75, h = "horde", legs = { rows = {} },
          shop = { rows = { { item = 2589, n = "Linen Cloth", q = 40, b = 40, h = 0, u = 110, c = 4400, src = "a" } } } } } } } }
end

local function items(ns)
  MOCK.items[2589] = { name = "Linen Cloth", sell = 13, stack = 20, classID = 7 }
  MOCK.items[2772] = { name = "Iron Ore", sell = 50, stack = 20, classID = 7 }
  MOCK.items[6000] = { name = "Green Bracers", sell = 400, stack = 1, classID = 4 }
  MOCK.items[4306] = { name = "Silk Cloth", sell = 150, stack = 20, classID = 7 }
  for _, id in ipairs({ 2589, 2772, 6000, 4306 }) do ns.catalogItem(id) end
  GoldIntelDB.settings.ui = { guideDone = true }
end
local function strip(s) return (tostring(s):gsub("|c%x%x%x%x%x%x%x%x", ""):gsub("|r", "")) end

-- GB-045 (r03): the list keeps its scroll position through live changes and the minute's tick
function T.gb045_tab_list_keeps_its_scroll_position(ns)
  items(ns)
  ns.toggleUI("TabAuctions")
  local tb = ns.shell.page("TabAuctions").views.list[1]
  tb:Scroll(-5)
  local at = tb.offset
  expect(at > 0, "scrolled")
  ns.ah.gen = (ns.ah.gen or 0) + 1                  -- any AH result / Check press
  ns.shell.refresh()
  expectEq(tb.offset, at, "after an AH result")
  advance(61)                                       -- the memo key holds floor(now / 60)
  ns.shell.refresh()
  expectEq(tb.offset, at, "a minute later")
  tb:ResetScroll()
  expectEq(tb.offset, 0, "the caller can still go to the top")
end

-- GB-130 (r08): the Item intel detail panel keeps its scroll for the same item, starts at the top for another
function T.gb130_intel_detail_keeps_its_scroll(ns)
  items(ns)
  ns.toggleUI("TabIntel")
  local pg = ns.shell.page("TabIntel")
  pg.detail:Scroll(-2)
  local at = pg.detail.offset
  expect(at > 0, "scrolled the detail")
  ns.shell.refresh()
  expectEq(pg.detail.offset, at, "a refresh keeps it")
  pg.want = (pg.cur and pg.cur.item == 2589) and 2772 or 2589
  ns.shell.refresh()
  expectEq(pg.detail.offset, 0, "another item starts at its top")
end

-- GB-046 (r01): the first Show of a session runs refresh before a page is picked: no error
function T.gb046_first_open_has_no_error(ns)
  local errs = {}
  local show = MockObj.Show
  MockObj.Show = function(self)
    local was = self._shown
    self._shown = true
    if not was and self._scripts.OnShow then
      local ok, err = pcall(self._scripts.OnShow, self)
      if not ok then errs[#errs + 1] = tostring(err) end
    end
  end
  GoldIntelDB.settings.ui = { guideDone = true }
  ns.shell.build()
  GoldIntelFrame._shown = false
  ns.toggleUI()
  MockObj.Show = show
  expectEq(#errs, 0, table.concat(errs, "; "))
  expectEq(ns.shell.current(), "Home")
end

-- GB-126 (r02): with 'Open beside the AH' off, closing the AH leaves your window alone
function T.gb126_ah_close_leaves_a_window_it_never_opened(ns)
  items(ns)
  GoldIntelDB.settings.ahPanel = false
  ns.toggleUI("Farm")
  fire("AUCTION_HOUSE_SHOW")
  fire("AUCTION_HOUSE_CLOSED")
  expect(GoldIntelFrame:IsShown(), "still open")
  expectEq(ns.shell.current(), "Farm")
  GoldIntelDB.settings.ahPanel = true                -- on: the AH opens it and closing hides it again (unchanged)
  GoldIntelFrame:Hide()
  fire("AUCTION_HOUSE_SHOW")
  expect(GoldIntelFrame:IsShown(), "opened beside the AH")
  fire("AUCTION_HOUSE_CLOSED")
  expect(not GoldIntelFrame:IsShown(), "closed with it")
end

-- GB-127 (r04): Sort: name is by the item's name
function T.gb127_sort_by_item_name(ns)
  items(ns)
  GoldIntelDB.settings.ui.sort = { Sell = "name", Deals = "name" }
  local function order(name, rows)
    local t = {}
    for i, r in ipairs(ns.shell.filterRows(name, rows)) do t[i] = r.id end
    return table.concat(t, ",")
  end
  expectEq(order("Sell", { { id = 4306, left = "2x Silk Cloth" }, { id = 2589, left = "10x Linen Cloth" },
                           { id = 2772, left = "3x Iron Ore" }, { id = 6000, left = "1x Green Bracers" } }), "6000,2772,2589,4306")
  expectEq(order("Deals", { { id = 2772, left = "Iron Ore" }, { id = 2589, left = "~ Linen Cloth" },
                            { id = 4306, left = "Silk Cloth" }, { id = 6000, left = "~ Green Bracers" } }), "6000,2772,2589,4306")
end

-- GB-128 (r05): the Session badge counts from the login, through a /reload
function T.gb128_session_badge_survives_a_reload(ns)
  items(ns)
  MOCK.money = 1000000 + 196523
  ns.toggleUI("Home")
  local before = strip(GoldIntelFrame.badges.session.label:GetText())
  expect(before:find("19g"), before)
  fire("PLAYER_LOGIN")                                -- /reload fires it again
  fire("PLAYER_ENTERING_WORLD", false, true)          -- isInitialLogin, isReloadingUi
  ns.shell.refresh()
  expectEq(strip(GoldIntelFrame.badges.session.label:GetText()), before, "unchanged by the reload")
  fire("PLAYER_ENTERING_WORLD", true, false)          -- a real login: starts again
  ns.shell.refresh()
  expect(strip(GoldIntelFrame.badges.session.label:GetText()):find("Session %+0c"), GoldIntelFrame.badges.session.label:GetText())
end

-- GB-129 (r07): the row card has no number the item tooltip already shows; the signal is a word
function T.gb129_row_tooltip_has_no_duplicate_numbers(ns)
  items(ns)
  GoldIntelDB.settings.tooltip = true
  local rows = ns.ahRows("Deals")
  ns.toggleUI("Buy")
  local card = ns.shell.page("Buy").list.data[1].card or {}
  for _, l in ipairs(card) do
    expect(l[1] ~= "Market value" and l[1] ~= "Lowest listed" and l[1] ~= "App signal", "already in the item tooltip: " .. l[1])
  end
  GoldIntelDB.settings.tooltip = false               -- no Gold Intel item lines: the card has them, the signal spelt out
  ns.shell.refresh()
  local sig
  for _, l in ipairs(ns.shell.page("Buy").list.data[1].card or {}) do if l[1] == "App signal" then sig = l[2] end end
  expectEq(sig, "Buy", "not the raw code 'B'")
  expect(#rows > 0)
end

-- GB-131 (r10): a badge click while compact for this AH visit shows the page it switched to
function T.gb131_badge_click_expands_an_auto_compact_window(ns)
  items(ns)
  ns.shell.dockSide = function() return nil, 1 end           -- no room either side: compact for this visit
  fire("AUCTION_HOUSE_SHOW")
  expect(ns.shell.autoCompact and not GoldIntelFrame.content:IsShown(), "compact for this visit")
  GoldIntelFrame.badges.under._scripts.OnClick(GoldIntelFrame.badges.under)
  expectEq(ns.shell.current(), "Auctions")
  expect(GoldIntelFrame.content:IsShown(), "the page shows")
end

-- GB-132: sidebar labels stay inside the sidebar; the app's auctions tab isn't a second 'My auctions'
function T.gb132_sidebar_labels_fit(ns)
  items(ns)
  ns.toggleUI("Home")
  local count = 0
  for _, b in ipairs(GoldIntelFrame.nav.buttons) do
    local t = b.label:GetText()
    if t:find("^My auctions") then count = count + 1 end
    expect(b.label._points and b.label._points.RIGHT, t .. ": anchored to the sidebar's right edge")
    expect(b.label:GetWordWrap() == false, t .. ": one line")
    expect(#t * MOCK.charW <= 122 - 36 - 4, t .. " fits the sidebar")
  end
  expectEq(count, 1, "one 'My auctions'")
end

-- GB-133: the live counts survive a narrow window (they come right after the app's counts)
function T.gb133_summary_keeps_the_live_counts(ns)
  items(ns)
  fire("AUCTION_HOUSE_SHOW")
  MOCK.owned = { { auctionID = 501, itemKey = { itemID = 2589 }, quantity = 20, buyoutAmount = 150, status = 0 } }
  fire("OWNED_AUCTIONS_UPDATED")
  ns.shell.go("TabAuctions")
  local sum = ns.shell.page("TabAuctions").sum
  local full = strip(sum:GetText())
  local parts = {}
  for p in (full .. " · "):gmatch("(.-) · ") do parts[#parts + 1] = p end
  expect(parts[2] and parts[2]:find("^live here"), full)
  expect(full:find("expected profit %(est%.%)"), "the estimate is marked next to its label: " .. full)
end

-- GB-134: one undercut count for the badge and Home
function T.gb134_one_undercut_count(ns)
  items(ns)
  fire("AUCTION_HOUSE_SHOW")
  MOCK.owned = { { auctionID = 501, itemKey = { itemID = 2589 }, quantity = 20, buyoutAmount = 150, status = 0 },
                 { auctionID = 502, itemKey = { itemID = 2772 }, quantity = 5, buyoutAmount = 500, status = 0 } }
  fire("OWNED_AUCTIONS_UPDATED")
  press(function() ns.ah.search(2589) end)
  MOCK.commodity[2589] = { { unitPrice = 140, quantity = 10 } }
  fire("COMMODITY_SEARCH_RESULTS_UPDATED", 2589)
  press(function() ns.ah.search(2772) end)
  MOCK.commodity[2772] = { { unitPrice = 500, quantity = 10, numOwnerItems = 5 } }     -- 5 yours, 5 another's at 500
  fire("COMMODITY_SEARCH_RESULTS_UPDATED", 2772)
  local u, m = ns.undercutCount()
  expect(u == 1 and m == 1, "1 undercut, 1 matched: " .. u .. ", " .. m)
  ns.toggleUI("Home")
  expectEq(strip(GoldIntelFrame.badges.under.label:GetText()), "Undercut 2")
  local home = ns.shell.page("Home").tile.undercut
  local txt = strip(home.value and home.value:GetText() or home.big and home.big:GetText() or "")
  expect(txt == "" or txt:find("^2 items"), "Home says the same: " .. txt)
end

-- GB-135: the menu stays on screen
function T.gb135_menu_is_clamped(ns)
  MockObj.SetClampedToScreen = function(self, v) self._clamped = v end
  items(ns)
  ns.ui.menu(nil, { { text = "A" } }, "Title")
  expect(GoldIntelMenu._clamped == true, "clamped to the screen")
end

-- GB-136: /gi reset also undoes the docking's compact-for-this-visit and its scale
function T.gb136_reset_clears_docking_state(ns)
  items(ns)
  ns.shell.build()
  ns.shell.autoCompact, ns.shell.dockScale = true, 0.8
  ns.resetUI()
  expect(not ns.shell.autoCompact and ns.shell.dockScale == nil, "reset")
end

-- GB-137: Stop clears only the waypoint the route set
function T.gb137_route_stop_keeps_your_own_pin(ns)
  local point, cleared = nil, 0
  C_Map = C_Map or {}
  UiMapPoint = { CreateFromCoordinates = function(map, x, y) return { uiMapID = map, position = { x = x, y = y } } end }
  C_Map.SetUserWaypoint = function(p) point = p end
  C_Map.GetUserWaypoint = function() return point end
  C_Map.ClearUserWaypoint = function() point = nil; cleared = cleared + 1 end
  ns.route.get = function() return { map = 1411, zone = "Durotar", name = "", stops = { { 50, 50 }, { 60, 60 } } } end
  ns.route.start()
  expect(point and point.uiMapID == 1411, "the route set the arrow")
  point = { uiMapID = 1411, position = { x = 0.2, y = 0.3 } }      -- you placed your own pin since
  ns.route.stop()
  expectEq(cleared, 0, "your pin stays")
  ns.route.start()
  ns.route.stop()
  expectEq(cleared, 1, "the route's own waypoint is cleared")
  ns.route.start()
  fire("PLAYER_LOGIN")                                 -- (a /reload: the route isn't running in the new UI)
  ns.route.active = false
  fire("PLAYER_LOGIN")
  expectEq(cleared, 2, "a leftover route waypoint goes at login")
  ns.route.stop()
end

-- GB-138: an app row at the market's cheapest price says it may be a tie
function T.gb138_app_tie_is_not_cheapest(ns)
  items(ns)
  ns.toggleUI("TabAuctions")
  local snap = ns.tabs.snapshot("TabAuctions")
  local by = {}
  for _, r in ipairs(snap.tables[1].rows) do by[strip(r[1])] = strip(r[4]) end
  expectEq(by["Iron Ore"], "lowest/tie", "cn == u")
  expectEq(by["Silk Cloth"], "cheapest", "cn above yours")
end

-- GB-139: the crafting summary grows and the tables move under it
function T.gb139_craft_summary_grows(ns)
  items(ns)
  GoldIntelDB.settings.ui.tabCraft = { view = 3 }
  ns.toggleUI("TabCraft")
  local pg = ns.shell.page("TabCraft")
  pg.summary.GetStringHeight = function() return 46 end
  ns.shell.refresh()
  local p = pg.shop._points and pg.shop._points.TOPLEFT
  expect(p and p[3] == -76, "the shopping list starts under a 4-line summary: " .. tostring(p and p[3]))
end

-- GB-158: no chat 'sold' message seen today: the badge counts the sales read from mail today
function T.gb158_sold_badge_falls_back_to_mail(ns)
  items(ns)
  local c = ns.char()
  c.sales = { { t = ns.now() - 60, net = 1200, qty = 1, id = 2589 }, { t = ns.now() - 3 * 86400, net = 900, qty = 1, id = 2589 } }
  local n, gold, src = ns.soldToday()
  expect(n == 1 and gold == 1200 and src == "mail", n .. " " .. gold .. " " .. tostring(src))
  ns.toggleUI("Home")
  expect(strip(GoldIntelFrame.badges.sold.label:GetText()):find("^Sold 1"), GoldIntelFrame.badges.sold.label:GetText())
end

-- GB-159: the background never goes under 85% (a value saved by an older version is clamped)
function T.gb159_background_alpha_floor(ns)
  items(ns)
  GoldIntelDB.settings.ui.alpha = 0.5
  ns.toggleUI("Home")
  expectEq(ns.shell.alpha(), 0.85)
  GoldIntelDB.settings.ui.alpha = 0.9
  expectEq(ns.shell.alpha(), 0.9)
end

-- GB-149 remainder: Settings shows the data file's age on the realm's clock, with the clock note
function T.gb149_settings_file_age_uses_the_realm_clock(ns)
  items(ns)
  GoldIntelData.t = ns.now() + 3600                  -- written by a computer whose clock is an hour ahead
  ns.data.skew = 3600
  ns.toggleUI("More")
  local t = strip(ns.shell.page("More").info:GetText())
  expect(t:find("written by the app 0s ago") or t:find("written by the app just now") or t:find("written by the app 0"), t)
  expect(t:find("clock is about"), t)
end

return T

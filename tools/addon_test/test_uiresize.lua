-- Readable tables and resizable, scalable windows (Tabs.lua layout, Windows.lua, Bounds.lua keepOnScreen):
--   tables  no two cells or header labels overlap at any width, the header has the cells' geometry,
--           columns drop by priority when narrow (their values move to the row tooltip), cut values are
--           in the tooltip, money falls back to a short form instead of being cut mid-value, buttons only
--           where they apply
--   windows size and scale per window, clamped, saved and restored, kept on screen, docked size kept apart
-- The mock measures text at MOCK.charW (6) px per visible character.
local T = {}

local function strip(s) return (tostring(s or ""):gsub("|c%x%x%x%x%x%x%x%x", ""):gsub("|r", "")) end
-- nothing the window or a page did went wrong (errors are logged, not raised)
local function noErrors()
  local e = GoldIntelDB.errors or {}
  expect(#e == 0, #e > 0 and (tostring(e[1].where) .. ": " .. tostring(e[1].err)) or "")
end

-- ── data for the My auctions tab (the screenshot's case) ───────────────────
local function sec()
  local t = MOCK.time - 1800
  return { v = 1, t = t,
    mine = { rows = {
      { id = "a:1", item = 6359, n = "Aquadynamic Fish Attractor", ch = "Tester", h = "horde", aid = 1, q = 326, u = 1, st = "a",
        seen = t - 3600, cn = 1, ep = -134023, cf = 80, fl = "" },
      { id = "a:2", item = 11754, n = "Black Diamond", ch = "Tester", h = "horde", aid = 2, q = 79, u = 1, st = "a", seen = t - 3600,
        ep = -6159 },
      { id = "a:3", item = 2320, n = "Coarse Thread", ch = "Tester", h = "horde", aid = 3, q = 62, u = 1, st = "a", seen = t - 3600,
        ep = -675, uc = 1, ub = 3898 },
    }, total = 3 },
    sum = { active = 38, undercut = 8, lv = 54827, sw = 123548, ep = -330300 },
    sales = { rows = {} }, stot = {}, hist = { rows = {} }, track = { rows = {} }, tsum = {}, watch = { rows = {} } }
end

function T._data()
  return { v = 2, vm = 1, t = MOCK.time, vendor = {}, app = "http://127.0.0.1:9999",
    markets = { horde = { id = "forever.us.pvp.horde", t = MOCK.time - 600, cur = 1, items = {},
                          deals = {}, cross = {}, toVendor = {}, vendorFlips = {}, shopping = {}, watch = {}, recipes = {} } },
    ext = { v = 1, auctions = sec() } }
end

local function setup()
  MOCK.items[6359] = { name = "Aquadynamic Fish Attractor", sell = 5, stack = 20 }
  MOCK.items[11754] = { name = "Black Diamond", sell = 500, stack = 20 }
  MOCK.items[2320] = { name = "Coarse Thread", sell = 3, stack = 20 }
  GoldIntelDB.settings.ui = { guideDone = true }
end

local function mineTable(ns)
  ns.toggleUI("TabAuctions")
  local tb = ns.shell.page("TabAuctions").views.list[1]
  tb.body:SetHeight(22 * 3)                         -- three rows on screen
  return tb
end

-- every visible region of a row (header or line): { x, w } per column index, in the row's coordinates
local function geometry(cells)
  local g = {}
  for j, c in ipairs(cells) do
    if c:IsShown() then
      local p = c._point
      expectEq(p[1], "LEFT", "cells are placed by their left edge")
      g[j] = { x = p[4], w = c:GetWidth() }
    end
  end
  return g
end

local function checkLayout(tb, width, label)
  local L = tb.colLayout
  local lineW = width - 6
  local hg = geometry((function() local t = {}; for i, b in ipairs(tb.headCells) do t[i] = b end; return t end)())
  for i, line in ipairs(tb.lines) do
    if line:IsShown() then
      local cg = geometry(line.cells)
      -- header aligned with the cells: same columns, same left edge and width
      for j in pairs(cg) do
        expect(hg[j], label .. ": column " .. j .. " has a header label")
        expectEq(hg[j].x, cg[j].x, label .. ": header x = cell x (col " .. j .. ")")
        expectEq(hg[j].w, cg[j].w, label .. ": header w = cell w (col " .. j .. ")")
      end
      for j in pairs(hg) do expect(cg[j], label .. ": a header label without cells (col " .. j .. ")") end
      -- no overlap, left to right, every cell has an explicit width
      local prevRight = (tb.opts.item ~= false) and 22 or 4
      for j = 1, #line.cells do
        if cg[j] then
          expect(cg[j].w > 0, label .. ": a width")
          expect(cg[j].x >= prevRight, string.format("%s: column %d starts at %d, the one before ends at %d", label, j, cg[j].x, prevRight))
          prevRight = cg[j].x + cg[j].w
          expect(not line.cells[j]:GetWordWrap(), label .. ": no word wrap")
        end
      end
      -- clear of the buttons the row shows (anchored from the right)
      for _, b in ipairs(line.buttons) do
        if b:IsShown() then
          local left = lineW + b._point[4] - b:GetWidth()
          expect(left >= prevRight, string.format("%s row %d: button at %d overlaps a cell ending at %d", label, i, left, prevRight))
        end
      end
      expect(prevRight <= lineW, label .. ": inside the row")
    end
  end
  return L
end

function T.table_cells_and_header_never_overlap_and_stay_aligned(ns)
  setup()
  local tb = mineTable(ns)
  for _, w in ipairs({ 260, 330, 420, 556, 700, 1000, 1400 }) do
    tb:SetWidth(w)
    advance(0.2)                                    -- the throttled reflow
    checkLayout(tb, w, "width " .. w)
  end
  noErrors()
end

function T.columns_drop_by_priority_and_move_to_the_tooltip(ns)
  setup()
  local tb = mineTable(ns)
  tb:SetWidth(1000)
  advance(0.2)
  expectEq(table.concat(tb:Snapshot().columns, ","), "Item,Qty,Each,Status,Profit,Source", "wide: every column")
  tb:SetWidth(380)
  advance(0.2)
  local cols = table.concat(tb:Snapshot().columns, ",")
  expect(not cols:find("Source") and cols:find("Item") and cols:find("Qty"), "narrow: Source (lowest priority) goes first: " .. cols)
  tb:SetWidth(300)
  advance(0.2)
  cols = table.concat(tb:Snapshot().columns, ",")
  expect(not cols:find("Profit") and not cols:find("Source") and cols:find("Status"), "narrower: then Profit: " .. cols)
  -- what a dropped column held is in the row's tooltip
  tb.showTip(tb.lines[1])
  local seen = {}
  for _, l in ipairs(tb.tipLines) do if type(l) == "table" then seen[l[1]] = strip(l[2]) end end
  expect(seen.Profit and seen.Source, "Profit and Source in the tooltip")
  -- the pure layout: priorities, never the flexible column
  local L = ns.tabs.layoutColumns({ { key = "n" }, { key = "a", width = 50, prio = 10 }, { key = "b", width = 50, prio = 90 },
                                    { key = "c", width = 50, prio = 50 } }, 90 + 50 + 6)
  expect(L.shown[1] and L.shown[3] and not L.shown[2] and not L.shown[4], "keeps the flexible column and the highest prio")
  L = ns.tabs.layoutColumns({ { key = "n" }, { key = "a", width = 50 } }, 20)
  expect(L.shown[1] and L.w[1] >= 8, "a table narrower than its flexible column squeezes it, never drops it")
end

function T.cut_values_go_to_the_tooltip_and_money_shortens_instead(ns)
  setup()
  local tb = mineTable(ns)
  tb:SetWidth(556)                                  -- the default window: 556 px of page
  advance(0.2)
  checkLayout(tb, 556, "556")
  -- find the row with the -13g 40s 23c profit
  local line
  for _, r in ipairs(tb.lines) do if r.data and r.data.id == "a:1" then line = r end end
  expect(line, "the fish row is on screen")
  local j = 5
  expectEq(tb.cols[j].label, "Profit")
  local shown = strip(line.cells[j]:GetText())
  expect(shown == "-13.4g" or shown == "-13g 40s 23c", "money is whole or short, never cut mid-value: " .. shown)
  if shown == "-13.4g" then expectEq(strip(line.full[j]), "-13g 40s 23c", "the whole value kept for the tooltip") end
  -- at a narrow width the long name is cut and the value list in the tooltip has the money
  tb:SetWidth(330)
  advance(0.2)
  for _, r in ipairs(tb.lines) do if r.data and r.data.id == "a:1" then line = r end end
  tb.showTip(line)
  local found
  for _, l in ipairs(tb.tipLines) do if type(l) == "table" and l[1] == "Profit" then found = strip(l[2]) end end
  expectEq(found, "-13g 40s 23c", "the full profit in the tooltip")
  -- short money
  local S = ns.tabs.moneyShort
  expectEq(strip(S(134023)), "13.4g")
  expectEq(strip(S(-134023)), "-13.4g")
  expectEq(strip(S(-6159)), "-62s")
  expectEq(strip(S(59)), "59c")
  expectEq(strip(S(50000)), "5g")
  expectEq(strip(S(9960)), "1g", "99s 60c rounds to 1g, not 100s")
  expectEq(strip(S(1234567)), "123g")
  expectEq(S(134023, true), "13.4g", "plain: no colour codes")
end

function T.buttons_show_only_where_they_apply(ns)
  setup()
  local probe = CreateFrame("Frame", nil, UIParent)
  probe.tables = {}
  local tb = ns.tabs.table(probe, { oneAction = true, columns = { ns.tabs.col.item(), ns.tabs.col.number("q", "Qty") },
    actions = {
      { label = "Cancel", kind = "mark", width = 50, run = function() end, enabled = function(r) return r.cancel == true end },
      { label = "Check", kind = "mark", width = 46, run = function() end, enabled = function() return MOCK.ahOpenForTest == true end },
    } })
  tb:SetWidth(500)
  tb.body:SetHeight(3 * ns.ui.ROW_H)
  MOCK.items[2589] = { name = "Linen Cloth", sell = 13, stack = 20 }
  tb:SetRows({ { item = 2589, n = "Linen Cloth", q = 1 }, { item = 2589, n = "Linen Cloth", q = 2, cancel = true }, { item = 2589, n = "Linen Cloth", q = 3 } })
  -- AH closed: no Check anywhere, Cancel on its one row only; no greyed-out buttons
  expect(not tb.lines[1].buttons[1]:IsShown() and not tb.lines[1].buttons[2]:IsShown(), "row 1: nothing to press")
  expect(tb.lines[2].buttons[1]:IsShown(), "row 2: Cancel")
  expect(not tb.lines[3].buttons[1]:IsShown(), "row 3: no Cancel")
  MOCK.ahOpenForTest = true
  tb:Refresh()
  expect(tb.lines[1].buttons[2]:IsShown() and not tb.lines[1].buttons[1]:IsShown(), "row 1: Check")
  expect(tb.lines[2].buttons[1]:IsShown() and not tb.lines[2].buttons[2]:IsShown(), "row 2: Cancel takes the one slot")
  -- no button in view: the columns get the room
  MOCK.ahOpenForTest = false
  tb:SetRows({ { item = 2589, n = "Linen Cloth", q = 1 } })
  local wide = tb.colLayout.w[1]
  MOCK.ahOpenForTest = true
  tb:Refresh()
  expect(tb.colLayout.w[1] < wide, "a button in view takes room from the flexible column")
  checkLayout(tb, 500, "probe")
end

function T.summary_line_drops_whole_parts_and_hovers_the_rest(ns)
  setup()
  ns.toggleUI("TabAuctions")
  local pg = ns.shell.page("TabAuctions")
  pg.sum:SetWidth(300)
  ns.shell.refresh()
  local full = strip(pg.sum:GetText())
  local shown = strip(pg.sum.text:GetText())
  expect(full:find("expected profit"), "the whole summary is kept: " .. full)
  expect(pg.sum:IsCut() and #shown < #full and shown:find(" %.%.%.$"), "shortened: " .. shown)
  expect(#MOCK.visibleText(pg.sum.text:GetText()) * MOCK.charW <= 300, "fits")
  -- never half a part (a money value cut in two)
  local body = shown:gsub(" %.%.%.$", "")
  expectEq(full:sub(1, #body), body, "a prefix of whole parts")
  expect(full:sub(#body + 1, #body + #" · ") == " · ", "cut at a separator")
  pg.sum:GetScript("OnEnter")(pg.sum)
  expect(GameTooltip._lines and strip(GameTooltip._lines[1]) == full, "the whole line on hover")
  -- wide enough: the whole line, no hover
  pg.sum:SetWidth(2000)
  expect(not pg.sum:IsCut() and strip(pg.sum.text:GetText()) == full, "fits whole")
  -- the page header shortens the same way
  pg.header:SetWidth(120)
  ns.shell.refresh()
  expect(pg.header.text.cut and #MOCK.visibleText(pg.header.text:GetText()) * MOCK.charW <= 120, pg.header.text:GetText())
  noErrors()
end

-- ── windows ────────────────────────────────────────────────────────────────
local function rec(name) return GoldIntelDB.settings.windows.frames[name] end

function T.main_window_resize_is_saved_restored_and_clamped(ns)
  setup()
  ns.toggleUI("Home")
  local win = GoldIntelFrame
  local W = ns.windows
  expect(win:IsResizable() and win.grip, "resizable, with a grip")
  expectEq(win:GetWidth(), 700)
  expect(win._resizeBounds and win._resizeBounds[1] == 600 and win._resizeBounds[2] == ns.shell.minHeight(), "SetResizeBounds used")
  win.grip:GetScript("OnMouseDown")(win.grip, "LeftButton")
  expect(MOCK.sizing == win, "the grip sizes the window")
  win:SetSize(900, 640)
  advance(0.2)
  win.grip:GetScript("OnMouseUp")(win.grip, "LeftButton")
  expect(MOCK.sizing == nil, "stopped")
  expect(rec("GoldIntelFrame").w == 900 and rec("GoldIntelFrame").h == 640, "saved")
  -- too small / too big: clamped to the bounds and the screen
  win.grip:GetScript("OnMouseDown")(win.grip, "LeftButton")
  win:SetSize(100, 50)
  win.grip:GetScript("OnMouseUp")(win.grip, "LeftButton")
  expect(rec("GoldIntelFrame").w == 600 and rec("GoldIntelFrame").h == ns.shell.minHeight(), "the minimum size")
  win.grip:GetScript("OnMouseDown")(win.grip, "LeftButton")
  win:SetSize(5000, 5000)
  win.grip:GetScript("OnMouseUp")(win.grip, "LeftButton")
  expect(rec("GoldIntelFrame").w == 1600 and rec("GoldIntelFrame").h == 1080, "the maximum (1600 wide, the screen's 1080 high)")
  -- compact: no resizing (only the badges and the bar show)
  GoldIntelDB.settings.ui.compact = true
  ns.shell.layout()
  expect(not win.grip:IsShown(), "no grip while compact")
  GoldIntelDB.settings.ui.compact = nil
  ns.shell.layout()
  -- the sidebar follows the height
  win.grip:GetScript("OnMouseDown")(win.grip, "LeftButton")
  win:SetSize(700, ns.shell.minHeight())
  win.grip:GetScript("OnMouseUp")(win.grip, "LeftButton")
  expect(ns.shell.navStep >= 18 and ns.shell.navStep * #ns.shell.navKeys() <= ns.shell.minHeight() - 153 + 1, "rows fit: " .. ns.shell.navStep)
  W.reset("GoldIntelFrame")
  expect(rec("GoldIntelFrame") == nil and win:GetWidth() == 700 and win:GetHeight() == 500 and win:GetScale() == 1, "reset")
  noErrors()
end

function T.saved_size_and_scale_come_back_after_a_reload(ns)
  setup()
  GoldIntelDB.settings.windows = { v = 1, frames = { GoldIntelFrame = { w = 880, h = 620, scale = 1.2 },
                                                     GoldIntelSavePrompt = { w = 500, h = 150, scale = 0.8 } } }
  ns.toggleUI("Home")
  expect(GoldIntelFrame:GetWidth() == 880 and GoldIntelFrame:GetHeight() == 620, "size restored")
  expectEq(GoldIntelFrame:GetScale(), 1.2, "scale restored")
  ns.askSave()
  expect(GoldIntelSavePrompt:GetWidth() == 500 and GoldIntelSavePrompt:GetScale() == 0.8, "every window: the save prompt too")
end

function T.scale_is_clamped_saved_and_ctrl_wheel_scales(ns)
  setup()
  ns.toggleUI("Home")
  local W = ns.windows
  expectEq(W.setScale("GoldIntelFrame", 5), 1.5, "max")
  expectEq(W.setScale("GoldIntelFrame", 0.1), 0.6, "min")
  expectEq(W.setScale("GoldIntelFrame", 1.13), 1.15, "steps of 0.05")
  expectEq(GoldIntelFrame:GetScale(), 1.15)
  expectEq(rec("GoldIntelFrame").scale, 1.15, "saved")
  expectEq(GoldIntelDB.settings.ui.scale, 1.15, "and where older versions read it")
  local hd = GoldIntelFrame.header
  hd:GetScript("OnMouseWheel")(hd, 1)
  expectEq(W.scale("GoldIntelFrame"), 1.15, "no Ctrl: no change")
  MOCK.ctrl = true
  hd:GetScript("OnMouseWheel")(hd, 1)
  expectEq(W.scale("GoldIntelFrame"), 1.2, "Ctrl + wheel up")
  hd:GetScript("OnMouseWheel")(hd, -1)
  hd:GetScript("OnMouseWheel")(hd, -1)
  expectEq(W.scale("GoldIntelFrame"), 1.1, "Ctrl + wheel down")
  MOCK.ctrl = false
  -- a window not built yet keeps its scale for later
  expectEq(W.setScale("GoldIntelRouteTracker", 0.7), 0.7)
  ns.showTracker()
  expectEq(GoldIntelRouteTracker:GetScale(), 0.7, "applied when it is built")
  -- the Settings row drives the same
  ns.toggleUI("More")
  local row = ns.shell.page("More").windowsRow
  expect(row and row.sel == "GoldIntelFrame", "Settings: the main window first")
  row.select("GoldIntelRouteTracker")
  row.slider.slider:GetScript("OnValueChanged")(row.slider.slider, 1.3)
  expectEq(GoldIntelRouteTracker:GetScale(), 1.3, "the slider scales the picked window")
  row.reset:Click()
  expectEq(GoldIntelRouteTracker:GetScale(), 1, "Reset window")
  -- /gi reset: every window
  W.setScale("GoldIntelFrame", 1.4)
  ns.resetUI()
  expect(W.scale("GoldIntelFrame") == 1 and next(GoldIntelDB.settings.windows.frames) == nil, "all reset")
  noErrors()
end

function T.windows_stay_on_screen_after_a_resize_or_scale(ns)
  setup()
  GoldIntelDB.settings.pos = { GoldIntelFrame = { "TOPLEFT", "TOPLEFT", 1500, -100 } }
  ns.toggleUI("Home")
  local win = GoldIntelFrame
  expect(win:GetRight() > 1920, "starts half off screen")
  ns.windows.setScale("GoldIntelFrame", 1.3)
  local s = win:GetScale()
  expect(win:GetLeft() * s >= 0 and win:GetRight() * s <= 1920 + 0.5, string.format("on screen: %.1f .. %.1f", win:GetLeft() * s, win:GetRight() * s))
  expect(win:GetTop() * s <= 1080 + 0.5 and win:GetBottom() * s >= -0.5, "top and bottom")
  local p = GoldIntelDB.settings.pos.GoldIntelFrame
  expect(p[1] == "TOPLEFT" and p[2] == "BOTTOMLEFT", "the new position is remembered")
  -- after a resize too
  win.grip:GetScript("OnMouseDown")(win.grip, "LeftButton")
  win:SetSize(1400, 700)
  win.grip:GetScript("OnMouseUp")(win.grip, "LeftButton")
  s = win:GetScale()
  expect(win:GetLeft() * s >= -0.5 and win:GetRight() * s <= 1920 + 0.5, "on screen after a resize")
  -- the pure rule: top-left wins when bigger than the screen
  local dx, dy = ns.bounds.fitRect(-50, 2000, 1200, 100, 1920, 1080)
  expect(dx == 50 and dy == -120, "left and top edges visible: " .. dx .. ", " .. dy)
end

function T.older_clients_get_min_max_resize(ns)
  setup()
  MOCK.missingApi = { SetResizeBounds = true }
  ns.askSave()
  local f = GoldIntelSavePrompt
  expect(f._resizeBounds == nil and f._minResize and f._minResize[1] == 300 and f._maxResize[1] == 720, "SetMinResize / SetMaxResize")
  MOCK.missingApi = nil
end

function T.docked_resize_keeps_your_own_size_and_scale_is_the_upper_bound(ns)
  setup()
  ns.shell.build()
  AuctionHouseFrame.GetLeft = function() return 10 end
  AuctionHouseFrame.GetRight = function() return 810 end
  UIParent.GetWidth = function() return 1920 end
  ns.windows.setScale("GoldIntelFrame", 1.2)
  fire("AUCTION_HOUSE_SHOW")
  expectEq(ns.shell.docked, "right")
  expectEq(GoldIntelFrame:GetScale(), 1.2, "room enough: your scale")
  local win = GoldIntelFrame
  win.grip:GetScript("OnMouseDown")(win.grip, "LeftButton")
  win:SetSize(820, 560)
  win.grip:GetScript("OnMouseUp")(win.grip, "LeftButton")
  local r = rec("GoldIntelFrame")
  expect(r.dw == 820 and r.dh == 560 and r.w == nil, "resizing at the AH: the docked size, not yours")
  fire("AUCTION_HOUSE_CLOSED")
  expect(win:GetWidth() == 700 and win:GetHeight() == 500, "your own size after the AH")
  UIParent.GetWidth = function() return 1500 end     -- (1500 - 810 - 8) / 820 = 0.83: fits at 0.83, not at 1.2
  fire("AUCTION_HOUSE_SHOW")
  expect(ns.shell.dockScale and ns.shell.dockScale < 1.2, "tight: scaled to fit, below your scale")
  expect(win:GetScale() <= 1.2, "your scale is the upper bound")
  fire("AUCTION_HOUSE_CLOSED")
  expectEq(win:GetScale(), 1.2, "and yours again after")
  noErrors()
end

function T.background_is_opaque_by_default_and_old_translucent_settings_are_migrated(ns)
  setup()
  ns.toggleUI("Home")
  expectEq(GoldIntelFrame.bgTex._color[4], 1, "opaque")
  GoldIntelDB.settings.windows = nil
  GoldIntelDB.settings.ui.alpha, GoldIntelDB.settings.ui.scale = 0.6, 1.25
  local db = ns.windows.db()
  expectEq(db.v, 1)
  expectEq(db.frames.GoldIntelFrame.scale, 1.25, "the old main window scale carried over")
  expect(GoldIntelDB.settings.ui.alpha == nil and GoldIntelDB.settings.ui.alphaWas == 0.6, "opaque again, the old value kept")
  GoldIntelDB.settings.ui.alpha = 0.8                -- chosen after the migration: kept
  ns.windows.db()
  expectEq(GoldIntelDB.settings.ui.alpha, 0.8, "migrates once")
end

function T.resizing_reflows_throttled(ns)
  setup()
  local tb = mineTable(ns)
  local n = 0
  local orig = tb.Refresh
  tb.Refresh = function(self) n = n + 1; return orig(self) end
  for w = 400, 600, 20 do tb:SetWidth(w) end
  expectEq(n, 0, "nothing heavy in OnSizeChanged")
  advance(0.2)
  expectEq(n, 1, "one reflow for the burst")
  checkLayout(tb, 600, "after the burst")
  -- the main window: one relayout of the sidebar and badges per burst too
  local calls = 0
  local spec = GoldIntelFrame.giWindow
  local onResize = spec.onResize
  spec.onResize = function(...) calls = calls + 1; return onResize(...) end
  for h = 420, 700, 40 do GoldIntelFrame:SetHeight(h) end
  advance(0.2)
  expectEq(calls, 1, "throttled")
  noErrors()
end

function T.badges_that_dont_fit_are_hidden(ns)
  setup()
  ns.toggleUI("Home")
  local strip_ = GoldIntelFrame.badgeStrip
  local B = GoldIntelFrame.badges
  -- the strip under the header (session, sold, listed, undercut, cart); gold, data age and sync are in the header line
  strip_:SetWidth(2000)
  ns.shell.refresh()
  local wide = 0
  for _, k in ipairs(ns.shell.STRIP) do if B[k]:IsShown() then wide = wide + 1 end end
  strip_:SetWidth(150)
  ns.shell.fitBadges()
  local narrow, used = 0, 0
  for _, k in ipairs(ns.shell.STRIP) do if B[k]:IsShown() then narrow = narrow + 1; used = used + B[k]:GetWidth() + 4 end end
  expect(narrow < wide and used <= 150, string.format("%d of %d badges, %d px", narrow, wide, used))
  expect(B.session:IsShown(), "the first one stays")
  expect(B.gold:IsShown() and B.data:IsShown() and B.sync:IsShown(), "the header's gold, data age and sync don't depend on the strip")
  noErrors()
end

return T

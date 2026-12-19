-- The "trading desk" look (R6): the palette, the header line, Home's house lines, number columns with
-- signed profit, the in-window detail panel (one press per AH action) and the tabs' active state.
local T = {}

local NOW = 1795600000

function T._data()
  return { v = 2, vm = 1, t = NOW, vendor = {}, app = "http://127.0.0.1:9999",
    markets = {
      horde = { t = NOW - 600, cur = 1,
                items = { [2589] = "120,110,40,130,B", [2772] = "500,480,10,520,", [4306] = "300,290,5,310," },
                deals = { { id = 2589, n = "Linen Cloth", b = 100, u = 20, s = 130, p = 400, cf = 72, fl = "", ag = 10 },
                          { id = 2772, n = "Iron Ore", b = 300, u = 10, s = 310, p = -250, cf = 30, fl = "Mt2", ag = 30, vd = "?" } },
                opp = {
                  { k = "c", id = 9100002, n = "Healing Potion", pl = "Craft 4x Healing Potion", p = 2416, g = 2522, dy = 1, w = 2167, cf = 73, at = "h", to = "h" },
                  { k = "f", id = 2589, n = "Linen Cloth", pl = "Buy 7 at <= 14c, relist at ~18c", p = 22, g = 3, dy = 6.9, w = -26, cf = 73, at = "h", to = "h", q = 7, b = 14 },
                  { k = "x", id = 4306, n = "Silk Cloth", pl = "Buy 4 at <= 3s 42c (Neutral), sell at ~4s 15c (Horde)", p = 627, g = 247, dy = 2.5, w = 150, cf = 37, at = "n", to = "h", q = 4, b = 342 },
                },
                cross = {}, toVendor = { { id = 4306, n = "Silk Cloth", b = 100, s = 150, u = 3 } },
                vendorFlips = { { id = 2772, n = "Iron Ore", v = "Any trade vendor", c = 200, s = 500, p = 250 } },
                shopping = {}, watch = { 2589 }, recipes = {} },
      neutral = { t = NOW - 20 * 3600, cur = 0, items = {}, deals = {}, cross = {}, toVendor = {}, vendorFlips = {},
                  shopping = {}, watch = {}, recipes = {} },
    } }
end

local function strip(s) return (tostring(s or ""):gsub("|c%x%x%x%x%x%x%x%x", ""):gsub("|r", "")) end
local function items(ns)
  MOCK.items[2589] = { name = "Linen Cloth", sell = 13, stack = 20, classID = 7 }
  MOCK.items[2772] = { name = "Iron Ore", sell = 50, stack = 20, classID = 7 }
  MOCK.items[4306] = { name = "Silk Cloth", sell = 150, stack = 20, classID = 7 }
  for _, id in ipairs({ 2589, 2772, 4306 }) do ns.catalogItem(id) end
end
local function searches()
  local n = 0
  for _, c in ipairs(MOCK.calls) do if tostring(c):find("^SendSearchQuery") then n = n + 1 end end
  return n
end
local function open(ns, page, sub)
  items(ns)
  MOCK.faction = "Horde"
  MOCK.zone, MOCK.subzone = "Orgrimmar", "Valley of Strength"
  GoldIntelDB.settings.ui = { guideDone = true }
  ns.toggleUI(page or "Home")
  if sub then ns.shell.go(page, sub) end
  local p = ns.shell.page(page or "Home")
  local list = p.deals or p.list
  if list then list:SetWidth(550); list:SetHeight(400); list:Refresh() end
  ns.shell.refresh()
  return p
end
local function same(c, hex)
  local r, g, b = tonumber(hex:sub(1, 2), 16) / 255, tonumber(hex:sub(3, 4), 16) / 255, tonumber(hex:sub(5, 6), 16) / 255
  return math.abs(c[1] - r) < 1e-6 and math.abs(c[2] - g) < 1e-6 and math.abs(c[3] - b) < 1e-6
end

-- ── 1. palette ─────────────────────────────────────────────────────────────
function T.palette_is_the_apps_tokens(ns)
  local C = ns.ui.C
  -- the classic, game-inspired palette (0.28): warm dark stone, parchment text and the game's own gold (FFD100)
  local want = { bg = "0E0A06", header = "18110A", panel = "1D160E", raised = "2A2015", border = "4B3B24", text = "F4EBD8",
                 muted = "C8B99A", dim = "A89A7C", gold = "FFD100", good = "47D16C", bad = "FF6F61", warn = "F0923E", info = "6FB8F5",
                 -- the same values as web/app.css (tools/ui_contrast.py checks the pair list too): line = --border,
                 -- btn = --raised, btnHover = --raised-2
                 line = "4B3B24", btn = "2A2015", btnHover = "37291A" }
  for k, hex in pairs(want) do
    expect(C[k] and same(C[k], hex), "ui.C." .. k .. " is #" .. hex)
    expectEq(C[k][4], 1, k .. " is opaque")
  end
  expectEq(ns.ui.hex(C.gold), "|cffffd100")
  expectEq(ns.ui.hex(C.good), "|cff47d16c")
  -- the trust badge and chat lines use the same palette
  expectEq(ns.data.BADGE_GOOD, ns.ui.hex(C.good))
  expectEq(ns.data.BADGE_WARN, ns.ui.hex(C.warn))
  expectEq(ns.data.BADGE_BAD, ns.ui.hex(C.bad))
  expectEq(ns.col("warn"), ns.ui.hex(C.warn))
  MOCK.printed = {}
  ns.print("hello")
  expect(table.concat(MOCK.printed, " "):find("Gold Intel", 1, true), "the chat prefix")
end

function T.window_border_is_neutral_and_gold_marks_the_active_page(ns)
  local C = ns.ui.C
  open(ns, "Home")
  local f = GoldIntelFrame
  -- the classic frame: a black outer edge with the bronze trim one pixel inside it; never the bright gold
  expectEq(#f.edges, 4, "four border edges")
  for _, t in ipairs(f.edges) do
    expect(same(t._color, "000000") and t._color[4] == 1, "the outer edge is black")
  end
  expectEq(#f.trim, 4, "four trim edges")
  for _, t in ipairs(f.trim) do
    expect(same(t._color, "8A6A2E") and t._color[4] == 1, "the trim is the bronze trim colour")
  end
  expect(not same(C.trim, "FFD100") and not same(C.border, "FFD100"), "not the accent gold")
  -- the sidebar: one active row (Home), bright; the others muted
  local active = 0
  for _, b in ipairs(f.nav.buttons) do
    if b.active then
      active = active + 1
      expectEq(b.key, "Home")
      expect(b.label._textColor[1] == C.text[1], "the active page's name is bright")
      expect(b.edge:IsShown() and same(b.edge._color, "FFD100"), "with the gold marker")
    else
      expect(b.label._textColor[1] == C.muted[1], b.key .. " is muted")
      expect(not b.edge:IsShown(), b.key .. " has no marker")
    end
  end
  expectEq(active, 1)
end

-- every colour outside Style.lua comes from the palette: no colour codes or colour tables written out,
-- except the game's own (coin colours, recipe difficulty) and white (GameTooltip's default, the fallback)
function T.no_stray_hard_coded_colours(ns)
  local allowedCodes = { ffd700 = true, c7c7cf = true, eda55f = true, ffffff = true }
  local stray = {}
  for line in io.lines(ADDON_DIR .. "/GoldIntel.toc") do
    line = line:gsub("\r", "")
    if line:match("%.lua$") and line ~= "Style.lua" and line ~= "GoldIntelData.lua" then
      local n = 0
      for src in io.lines(ADDON_DIR .. "/" .. line) do
        n = n + 1
        local code = src:gsub("%-%-.*$", "")
        for hex in code:gmatch("|cff(%x%x%x%x%x%x)") do
          if not allowedCodes[hex:lower()] then stray[#stray + 1] = line .. ":" .. n .. " |cff" .. hex end
        end
        -- the old gold (0.83, 0.69, 0.22) anywhere, and colour tables / colour arguments written as numbers
        if code:find("0%.83, *0%.69, *0%.22") then stray[#stray + 1] = line .. ":" .. n .. " the old gold" end
        if code:find("{ *[01]%.?%d*, *[01]%.?%d*, *[01]%.?%d*, *0?%.%d+ *}") and not code:find("COUNTS") then
          stray[#stray + 1] = line .. ":" .. n .. " a colour table"
        end
        if (code:find("{ *0?%.%d+, *0?%.%d+, *0?%.%d+ *}") or code:find("Color%(0?%.%d+, *0?%.%d+, *0?%.%d+"))
            and not (line == "TabCraft.lua" and code:find("COLOUR")) then
          stray[#stray + 1] = line .. ":" .. n .. " a colour written as numbers"
        end
      end
    end
  end
  expectEq(#stray, 0, "hard-coded colours outside Style.lua: " .. table.concat(stray, "; "))
  -- and in Style.lua the window border isn't a gold tint
  local style = {}
  for src in io.lines(ADDON_DIR .. "/Style.lua") do style[#style + 1] = src end
  local text = table.concat(style, "\n")
  expect(text:find("f.edges = border(f, C.edge)", 1, true) and text:find("f.trim = ui.inset(f, 1, C.trim)", 1, true),
    "ui.window draws the classic frame from the palette")
  expect(not text:find("0%.83, *0%.69, *0%.22"), "no old gold in Style.lua")
end

-- ── 2. header ──────────────────────────────────────────────────────────────
function T.header_has_character_gold_data_age_and_sync(ns)
  local C = ns.ui.C
  MOCK.money = 1234567
  open(ns, "Home")
  local f = GoldIntelFrame
  local B = f.badges
  expectEq(f.subtitle:GetText(), "Tester", "the character")
  expectEq(strip(B.gold.label:GetText()), "123g 45s 67c", "current gold")
  -- the house you stand at (your faction's, away from the AH): 10 minutes old = fresh
  expect(strip(B.data.label:GetText()):find("^Horde 10 min ago"), B.data.label:GetText())
  expectEq(B.data.color, C.good, "fresh")
  expectEq(B.sync.label:GetText(), "Saved")
  expectEq(B.sync.color, C.muted)
  -- all in the header line, none in the strip under it
  for _, k in ipairs({ "gold", "data", "sync" }) do
    expectEq(B[k]:GetParent(), f.header, k .. " is in the header")
    expect(B[k]:IsShown(), k .. " shows")
  end
  for _, k in ipairs(ns.shell.STRIP) do expectEq(B[k]:GetParent(), f.badgeStrip, k .. " is in the strip") end
  local h = ns.shell.headerState()
  expect(h.name == "Tester" and h.money == 1234567 and h.kind == "horde" and h.age >= 600 and h.age < 660 and h.fresh == "fresh" and h.pending == 0,
    "headerState: " .. tostring(h.age) .. " " .. tostring(h.fresh))

  -- something waiting to be saved: the count, in the warning colour, with what it is in the tooltip
  ns.markDirty("scans", 2)
  ns.markDirty("cart", 1)
  ns.shell.refresh()
  expectEq(B.sync.label:GetText(), "Unsaved 3")
  expectEq(B.sync.color, C.warn)
  expect(B.sync.tip:find("2 scans, 1 cart change", 1, true), B.sync.tip)
  -- a click on it asks to save (the same prompt as Save now; not an AH action)
  MOCK.reloaded = nil
  B.sync:GetScript("OnClick")(B.sync)
  expect(not MOCK.reloaded, "asks first: no reload by itself")
end

function T.header_data_age_turns_stale_with_the_house_you_stand_at(ns)
  local C = ns.ui.C
  open(ns, "Home")
  local B = GoldIntelFrame.badges
  -- ageing: over 6 h
  GoldIntelData.markets.horde.t = NOW - 7 * 3600
  ns.shell.refresh()
  expectEq(B.data.color, C.warn, "over 6 h: ageing")
  -- stale: over 12 h is not a current price
  GoldIntelData.markets.horde.t = NOW - 13 * 3600
  ns.shell.refresh()
  expectEq(B.data.color, C.bad, "over 12 h: stale")
  expect(strip(B.data.label:GetText()):find("not current", 1, true), B.data.label:GetText())
  -- no market for the house: says so
  GoldIntelData.markets.horde = nil
  ns.shell.refresh()
  expect(strip(B.data.label:GetText()):find("no prices", 1, true), B.data.label:GetText())
  expectEq(B.data.color, C.bad)
  expectEq(#(GoldIntelDB.errors or {}), 0, "no errors")
end

function T.header_fits_the_narrowest_window(ns)
  open(ns, "Home")
  local f = GoldIntelFrame
  local B = f.badges
  ns.markDirty("scans", 12)
  ns.shell.refresh()
  local used = f.title:GetStringWidth() + 10 + 56 + 6
  for _, k in ipairs({ "gold", "data", "sync" }) do used = used + B[k]:GetWidth() + 4 end
  expect(used <= 598, "title, gold, data age, sync and the two buttons fit a 600 px window: " .. used)
  -- no room left for the name: it hides instead of running under the badges
  f.header:SetWidth(used + 10)
  ns.shell.fitHeader()
  expect(not f.subtitle:IsShown(), "the name gives way")
  f.header:SetWidth(698)
  ns.shell.fitHeader()
  expect(f.subtitle:IsShown(), "and is back when there is room")
end

-- ── 3. Home ────────────────────────────────────────────────────────────────
function T.home_has_one_freshness_line_per_house(ns)
  local C = ns.ui.C
  local p = open(ns, "Home")
  local fresh = ns.houseFreshness()
  expectEq(#fresh, 2, "the two houses in the app's data")
  expect(fresh[1].kind == "horde" and fresh[1].word == "fresh" and fresh[1].color == C.good and fresh[1].here, "Horde: fresh, here")
  expect(fresh[2].kind == "neutral" and fresh[2].word == "stale" and fresh[2].color == C.bad and not fresh[2].here, "Neutral: stale")
  expect(p.fresh[1]:IsShown() and p.fresh[2]:IsShown() and not p.fresh[3]:IsShown(), "two lines on the page")
  expect(strip(p.fresh[1]:GetText()):find("^Horde AH  fresh · scanned 10 min ago"), strip(p.fresh[1]:GetText()))
  expect(strip(p.fresh[2]:GetText()):find("^Neutral AH  stale · scanned 20 h ago"), strip(p.fresh[2]:GetText()))
  expect(strip(p.fresh[2]:GetText()):find("no current prices", 1, true), "says what stale means")
  -- the board and the session button are still there, under the lines (nothing overlaps)
  expect(p.dealsTitle:GetText():find("BEST TRADES HERE"), p.dealsTitle:GetText())
  expect(p.guideBtn:IsShown() and p.guideBtn:GetText() == "Start session", "guided session offered")
  local lineY, titleY, listY = p.fresh[2]._points.TOPLEFT[3], p.dealsTitle._points.TOPLEFT[3], p.deals._points.TOPLEFT[3]
  expect(titleY <= lineY - 14 and listY <= titleY - 16, string.format("lines %d, title %d, list %d", lineY, titleY, listY))
  -- the tiles left on Home (gold and the data age moved to the header)
  expectEq(#p.stats, 4)
  expect(p.tile.scan and p.tile.sales and p.tile.undercut and p.tile.farming, "scan, sales, undercut, farming")
end

function T.home_without_data_says_so_in_one_line(ns)
  GoldIntelData = nil
  local p = open(ns, "Home")
  expectEq(#ns.houseFreshness(), 0)
  expect(p.fresh[1]:IsShown() and strip(p.fresh[1]:GetText()):find("No price data", 1, true), "one line")
  expect(not p.fresh[2]:IsShown())
  expectEq(#(GoldIntelDB.errors or {}), 0, "no errors")
end

-- ── 4. lists ───────────────────────────────────────────────────────────────
function T.trade_lists_have_the_apps_columns_with_signed_profit(ns)
  local C = ns.ui.C
  local p = open(ns, "Buy", 1)
  local L = p.list
  expectEq(table.concat(L:ShownColumns(), ","), "buy,sell,profit,roi,conf,age", "item, buy, sell, profit, ROI, confidence, age")
  local good, bad
  for _, r in ipairs(L.rows) do
    if r:IsShown() and r.data and r.data.id == 2589 then good = r end
    if r:IsShown() and r.data and r.data.id == 2772 then bad = r end
  end
  expect(good and bad, "both deals listed")
  local cols = {}
  for i, c in ipairs(L.columns) do cols[c.key] = i end
  local function cell(r, k) return r.cells[cols[k]]:GetText() end
  expectEq(strip(cell(good, "buy")), "1s")
  expectEq(strip(cell(good, "sell")), "1s 30c")
  expectEq(cell(good, "profit"), ns.ui.hex(C.good) .. "+4s|r", "a profit: a plus sign and the profit colour")
  expectEq(cell(good, "roi"), ns.ui.hex(C.good) .. "+20%|r", "400 on 20 x 100")
  expectEq(strip(cell(good, "conf")), "High")             -- the dashboard's word; 72% is in the tooltip
  expectEq(strip(cell(good, "age")), "10m")
  expectEq(cell(bad, "profit"), ns.ui.hex(C.bad) .. "-2s 50c|r", "a loss: a minus sign and the loss colour")
  expectEq(cell(bad, "roi"), ns.ui.hex(C.bad) .. "-8%|r")
  -- numbers are right-aligned in fixed columns; the name ends before them
  for _, k in ipairs({ "buy", "sell", "profit", "roi", "conf", "age" }) do
    local fs = good.cells[cols[k]]
    expectEq(fs._points.RIGHT[2], good, k .. " is anchored to the row's right edge")
  end
  expect(good.left._points.RIGHT[2] == good and good.left._points.RIGHT[4] < -300, "the name stops before the columns")
  -- the row's whole text is still there for its tooltip and the filters
  expect(good.data.right:find("buy <=", 1, true) and strip(good.data.right):find("+4s", 1, true), good.data.right)

  -- a narrow list drops age, confidence, ROI first; profit stays
  L:SetWidth(380)
  L:Refresh()
  local shown = table.concat(L:ShownColumns(), ",")
  expect(shown:find("profit", 1, true) and not shown:find("age", 1, true) and not shown:find("conf", 1, true), shown)
  expectEq(#(GoldIntelDB.errors or {}), 0, "no errors")
end

function T.vendor_list_rows_and_plain_rows_share_the_list(ns)
  local p = open(ns, "Buy", 3)
  local L = p.list
  local n = 0
  for _, r in ipairs(L.rows) do
    if r:IsShown() and r.data then
      n = n + 1
      expect(r.data.cells and r.data.cells.buy and r.data.cells.sell and r.data.cells.profit and r.data.cells.roi, "vendor rows have buy, sell, profit, ROI")
      expect(strip(r.data.cells.profit[1]):find("^%+"), "signed: " .. r.data.cells.profit[1])
    end
  end
  expectEq(n, 2, "AH > vendor and vendor > AH")
  -- a list without number columns (the cart) shows its right-hand text as before
  ns.shell.go("Cart")
  local cart = ns.shell.page("Cart").list
  expect(cart.head == nil and cart.headH == 0, "no header line on the cart")
end

function T.home_board_columns_and_signed_gold_per_day(ns)
  local C = ns.ui.C
  local p = open(ns, "Home")
  local L = p.deals
  expectEq(table.concat(L:ShownColumns(), ","), "buy,profit,worst,day,conf")      -- at this width Days drops first
  local rows = L.data
  expectEq(#rows, 3)
  expect(rows[1].cells.buy == nil, "a craft has no buy limit")
  expectEq(rows[1].cells.day[1], ns.ui.hex(C.good) .. "+25s 22c|r")
  expectEq(rows[2].cells.profit[1], ns.ui.hex(C.good) .. "+22c|r")
  expect(strip(rows[2].right):find("^%+3c/day") and rows[2].right:find("risky"), rows[2].right)
  expectEq(strip(rows[3].cells.conf), "Low")
  -- without a board: the house's deals in the trade columns
  GoldIntelData.markets.horde.opp = nil
  ns.shell.refresh()
  expect(p.dealsTitle:GetText():find("BEST DEALS"), p.dealsTitle:GetText())
  expectEq(table.concat(L:ShownColumns(), ","), "buy,sell,profit,roi,conf,age")
  expectEq(L.data[2].cells.profit[1], ns.ui.hex(C.bad) .. "-2s 50c|r")
end

function T.app_tables_draw_profit_signed_but_keep_the_plain_value(ns)
  local C = ns.ui.C
  local tb = ns.tabs.table(UIParent, { item = false, filter = false, trust = false,
    columns = { { key = "n", label = "Item" }, ns.tabs.col.profit("p", "Profit", 70, 90), ns.tabs.col.money("b", "Buy", 70, 80) } })
  tb:SetWidth(400)
  tb.body.GetHeight = function() return 110 end
  tb:SetRows({ { n = "Up", p = 700, b = 90 }, { n = "Down", p = -1900, b = 900 }, { n = "Flat", p = 0, b = 5 } }, nil)
  local function drawn(i, j) return tb.lines[i].cells[j]:GetText() end
  local byName = {}
  for i = 1, 3 do byName[drawn(i, 1)] = i end
  expectEq(drawn(byName.Up, 2), ns.ui.hex(C.good) .. "+7s|r")
  expectEq(drawn(byName.Down, 2), ns.ui.hex(C.bad) .. "-19s|r")
  expectEq(drawn(byName.Flat, 2), ns.ui.hex(C.muted) .. "0c|r")
  expectEq(strip(drawn(byName.Up, 3)), "90c", "other money columns are unsigned")
  -- the value (sorting, the filter, the snapshot the app's tests read) is the plain number
  local snap = tb:Snapshot()
  for _, row in ipairs(snap.rows) do
    if row[1] == "Up" then expectEq(strip(row[2]), "7s") end
    if row[1] == "Down" then expectEq(strip(row[2]), "-19s") end
  end
  expectEq(ns.ui.signed(123456), ns.ui.hex(C.good) .. "+12g 34s 56c|r")
  expectEq(ns.ui.signed(134000, true), ns.ui.hex(C.good) .. "+13.4g|r")
  expectEq(ns.ui.signedPct(-0.5), ns.ui.hex(C.bad) .. "-50%|r")
  expectEq(ns.ui.signed(nil), "")
end

-- ── 5. detail panel ────────────────────────────────────────────────────────
function T.a_row_click_shows_the_plan_in_the_window_not_in_chat(ns)
  local p = open(ns, "Home")
  local f = GoldIntelFrame
  expect(ns.shell.detail() == nil, "closed to start with")
  local before = f.content._points.BOTTOMRIGHT[3]
  MOCK.printed = {}
  press(function() p.deals.data[1].onClick() end)                  -- the craft
  local d = f.detail
  expect(d and d:IsShown(), "the panel is in the window")
  expectEq(#MOCK.printed, 0, "nothing in chat: " .. table.concat(MOCK.printed, " | "))
  expect(strip(d.title:GetText()) == "Craft  Healing Potion", d.title:GetText())
  expectEq(d.plan:GetText(), "Craft 4x Healing Potion")
  local fig = strip(d.figures:GetText())
  expect(fig:find("Expected profit (est.) +24s 16c", 1, true) and fig:find("Per day (est.) +25s 22c", 1, true)
    and fig:find("Worst likely +21s 67c", 1, true) and fig:find("Confidence High 73%", 1, true), fig)
  expect(not d.cart:IsShown() and not d.search:IsShown(), "a craft has nothing to add or search")
  expectEq(searches(), 0, "and makes no AH request")
  -- the page ends above the panel: nothing overlaps
  local after = f.content._points.BOTTOMRIGHT[3]
  expect(after >= before + d:GetHeight(), string.format("content bottom %d -> %d, panel %d", before, after, d:GetHeight()))
  expectEq(d._points.BOTTOMLEFT[3], before, "the panel sits where the page ended, above the action bar")
  -- Home folds its tiles away while the panel is open, so the list keeps its room
  expect(not p.tile.scan:IsShown() and p.fresh[1]:IsShown(), "tiles folded, house lines stay")
  local listTop = p.deals._points.TOPLEFT[3]
  -- closing gives the room back
  d.close:GetScript("OnClick")(d.close)
  expect(not d:IsShown() and f.content._points.BOTTOMRIGHT[3] == before, "closed")
  expect(p.tile.scan:IsShown() and p.deals._points.TOPLEFT[3] == listTop - 60, "the tiles are back and the list moved down again")
  expect(d.close.tip and d.close.tip[1] == "Close", "the x has a tooltip")
end

function T.detail_actions_add_to_cart_and_search_with_one_press(ns)
  local p = open(ns, "Home")
  local f = GoldIntelFrame
  -- the flip, away from the AH: details, Add to cart works, Search waits for the AH
  press(function() p.deals.data[2].onClick() end)
  local d = f.detail
  expect(d:IsShown() and strip(d.title:GetText()) == "Flip  Linen Cloth", d.title:GetText())
  expect(strip(d.figures:GetText()):find("Buy <= 14c x7", 1, true) and strip(d.figures:GetText()):find("ROI +22%", 1, true), strip(d.figures:GetText()))
  expect(d.cart:IsShown() and d.cart.enabled and d.cart:GetText() == "Add to cart", "Add to cart offered")
  expect(d.search:IsShown() and not d.search.enabled, "Search is off while the AH is closed")
  expect(d.search.tip[2]:find("Open the Auction House", 1, true), d.search.tip[2])
  expectEq(searches(), 0, "no request away from the AH")
  d.search:Click()
  expectEq(searches(), 0, "a disabled Search does nothing")
  expect(ns.cartLineFor(2589, "horde") == nil, "not in the cart yet")
  d.cart:Click()
  local line = ns.cartLineFor(2589, "horde")
  expect(line and line.q == 7 and line.max == 14, "7 at up to 14c in the cart for the Horde house")
  ns.shell.refresh()
  expectEq(d.cart:GetText(), "In cart")
  expectEq(searches(), 0, "adding to the cart is not an AH request")

  -- at the AH: Search is one press, one request
  fire("AUCTION_HOUSE_SHOW")
  ns.shell.go("Home")
  expect(not d:IsShown(), "the panel belongs to its page: opening the AH's page closed it")
  local n0 = searches()
  p.deals.rows[2]:GetScript("OnClick")(p.deals.rows[2], "LeftButton")      -- the row: its details and its search
  expect(d:IsShown(), "details shown")
  expectEq(searches(), n0 + 1, "the row click is still exactly one search")
  expect(ns.ah.target.id == 2589 and ns.ah.target.want == 7 and ns.ah.target.max == 14, "with the plan's limit and quantity")
  expect(d.search.enabled, "Search is on at the AH")
  advance(5)
  local n1 = searches()
  d.search:Click()
  expectEq(searches(), n1 + 1, "the panel's Search: one press, one search")
  expect(ns.ah.target.id == 2589 and ns.ah.target.want == 7, "the same target")
  -- outside a press the same handler's request is refused (the gate in Press.lua still decides)
  advance(5)
  local n2 = searches()
  local ok = ns.ah.search(2589, 14, 7)
  expect(not ok and searches() == n2, "no press, no request")
  expectEq(#(GoldIntelDB.errors or {}), 0, "no errors")
end

function T.detail_for_a_trade_bought_elsewhere_and_the_chat_fallback(ns)
  local p = open(ns, "Home")
  local f = GoldIntelFrame
  press(function() p.deals.data[3].onClick() end)                  -- bought at Neutral
  local d = f.detail
  expect(d:IsShown() and d.search:IsShown() and not d.search.enabled, "Search shown but off")
  expect(d.search.tip[2]:find("Neutral Auction House", 1, true), d.search.tip[2])
  d.cart:Click()
  local line = ns.cartLineFor(4306, "neutral")
  expect(line and line.q == 4 and line.max == 342, "in the cart for the house it is bought at")
  -- leaving the page closes it
  ns.shell.go("Scan")
  expect(not d:IsShown(), "closed with its page")
  -- compact (only the badges and the bar show): the plan goes to chat as before
  ns.shell.go("Home")
  ns.shell.settings().compact = true
  ns.shell.layout()
  MOCK.printed = {}
  press(function() p.deals.data[1].onClick() end)
  expect(not d:IsShown() and table.concat(MOCK.printed, " "):find("Craft 4x", 1, true), "chat fallback: " .. table.concat(MOCK.printed, " "))
  ns.shell.settings().compact = false
  ns.shell.layout()
  -- the window hidden: chat too
  f:Hide()
  MOCK.printed = {}
  press(function() p.deals.data[1].onClick() end)
  expect(table.concat(MOCK.printed, " "):find("Craft 4x", 1, true), "chat when the window isn't shown")
end

function T.home_deal_click_shows_details_instead_of_the_open_the_ah_line(ns)
  GoldIntelData.markets.horde.opp = nil
  local p = open(ns, "Home")
  MOCK.printed = {}
  press(function() p.deals.data[1].onClick() end)
  local d = GoldIntelFrame.detail
  expect(d and d:IsShown() and strip(d.title:GetText()) == "Flip  Linen Cloth", "details")
  expectEq(#MOCK.printed, 0, "no chat line")
  expect(strip(d.figures:GetText()):find("Buy <= 1s", 1, true) and strip(d.figures:GetText()):find("Sell ~ 1s 30c", 1, true)
    and strip(d.figures:GetText()):find("Profit +4s", 1, true), strip(d.figures:GetText()))
  expectEq(searches(), 0)
end

-- ── 6. tabs and tooltips ───────────────────────────────────────────────────
function T.tabs_have_one_clear_active_state(ns)
  local C = ns.ui.C
  local picked
  local bar = ns.ui.tabs(UIParent, { "One", "Two", "Three" }, function(i) picked = i end)
  bar:Select(2)
  expectEq(picked, 2)
  for i, b in ipairs(bar.buttons) do
    local on = i == 2
    expectEq(b.active, on)
    expectEq(b.underline:IsShown(), on, "the gold marker only under the active tab")
    expectEq(b.bg:IsShown(), on, "the raised background only behind the active tab")
    expectEq(b.label._textColor[1], on and C.gold[1] or C.muted[1], "the game's gold when active, muted otherwise")
    expect(same(b.underline._color, "FFD100"), "the marker is the gold accent")
  end
  -- hover brightens an inactive tab and leaves the active one alone
  local b1 = bar.buttons[1]
  b1:GetScript("OnEnter")(b1)
  expectEq(b1.label._textColor[1], C.text[1])
  b1:GetScript("OnLeave")(b1)
  expectEq(b1.label._textColor[1], C.muted[1])
  -- the same widget on the list pages
  local p = open(ns, "Buy", 2)
  expect(p.subtabs.buttons[2].active and not p.subtabs.buttons[1].active, "Buy > Flips is the active sub-tab")
end

function T.icon_only_controls_have_tooltips(ns)
  open(ns, "Home")
  local f = GoldIntelFrame
  expect(f.close.tip and f.close.tip[1] == "Close", "the close button")
  expect(f.compactBtn.tip and f.navToggle.tip, "compact and the sidebar toggle")
  local box = ns.ui.search(UIParent, 120, "Search")
  box:SetText("ore")
  expectEq(box:GetText(), "ore")
  GameTooltip._lines = {}
  f.close:GetScript("OnEnter")(f.close)
  expect(contains(GameTooltip._lines, "Close"), "the close button's tooltip shows")
  -- the x inside a search box
  expect(box.clear:IsShown(), "the x shows once there is text")
  GameTooltip._lines = {}
  box.clear:GetScript("OnEnter")(box.clear)
  expect(contains(GameTooltip._lines, "Clear"), "the search box's x says what it does")
end

return T

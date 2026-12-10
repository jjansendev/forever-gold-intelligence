-- In-game tab framework (Tabs.lua, P5-01) and the hardened ns.addNav (GI-098, P4-08).
local T = {}

local function data(ext)
  return { v = 2, vm = 1, t = MOCK.time, vendor = {}, app = "http://127.0.0.1:9999",
    markets = { horde = { t = MOCK.time - 600, cur = 1, items = {}, deals = {}, cross = {}, toVendor = {},
                          vendorFlips = {}, shopping = {}, watch = {}, recipes = {} } },
    ext = ext }
end

local function rows()
  return {
    { id = "r1", item = 2589, n = "Linen Cloth", p = 400, u = 20, cf = 80, fl = "", ag = 10 },
    { id = "r2", item = 2772, n = "Iron Ore", p = 250000, u = 10, cf = 30, fl = "Mt2", ag = 30, vd = "?" },
    { id = "r3", item = 4306, n = "Silk Cloth", u = 5, cf = 10, fl = "Xx", vd = "!" },      -- no profit: sorts last
  }
end

local function register(ns, over)
  local spec = { key = "Probe", label = "Probe", ext = "probe", versions = { 1 }, order = 50,
    build = function(pg)
      pg.list = ns.tabs.table(pg.body, { sortId = "tab:Probe", sort = { key = "p", desc = true },
        columns = { ns.tabs.col.item(), ns.tabs.col.money("p", "Profit"), ns.tabs.col.number("u", "Units"), ns.tabs.col.trust() },
        empty = "No probe rows.",
        actions = {
          { label = "Mark", kind = "mark", run = function(r) GoldIntelDB.marked = r.id; ns.marked = ns.ahRequest("x", function() end) end },
          { label = "Search", kind = "ah", run = function(r) ns.ah.search(r.item) end },
        },
        onClick = function(r) ns.clicked = r.id; ns.ah.search(r.item) end })
      pg.list:SetPoint("TOPLEFT"); pg.list:SetPoint("BOTTOMRIGHT")
    end,
    refresh = function(pg, sec)
      local rs, total = ns.tabs.rows(sec)
      pg.list:SetRows(rs, sec)
      return #rs, total
    end }
  for k, v in pairs(over or {}) do spec[k] = v end
  return ns.tabs.register(spec)
end

local function items()
  MOCK.items[2589] = { name = "Linen Cloth", sell = 13, stack = 20, classID = 7 }
  MOCK.items[2772] = { name = "Iron Ore", sell = 50, stack = 20, classID = 7 }
  MOCK.items[4306] = { name = "Silk Cloth", sell = 150, stack = 20, classID = 7 }
end

local function strip(s) return (tostring(s or ""):gsub("|c%x%x%x%x%x%x%x%x", ""):gsub("|r", "")) end

function T.addNav_orders_tabs_before_settings_and_refuses_duplicates(ns)
  ns.addNav({ key = "Later", label = "Later", order = 80 })
  ns.addNav({ key = "Early", label = "Early", order = 10 })
  ns.addNav({ key = "Plain", label = "Plain" })                  -- no order: 100
  ns.addNav({ key = "Early2", label = "Early 2", order = 10 })   -- same order: in the order added
  local own = {}                                                 -- leave out the shipped tabs (TabIntel, ...)
  for _, k in ipairs(ns.shell.navKeys()) do if not ns.tabs.registered[k] then own[#own + 1] = k end end
  local keys = table.concat(own, ",")
  expect(keys:find("Route,Early,Early2,Later,Plain,More", 1, true), keys)
  for _, bad in ipairs({ { key = "Buy", label = "x" }, { key = "Early", label = "x" }, { key = "has space", label = "x" },
                         { label = "no key" }, { key = "NoLabel" }, { key = "BadOrder", label = "x", order = "1" } }) do
    local ok, err = pcall(ns.addNav, bad)
    expect(not ok and tostring(err):find("Gold Intel"), "refused: " .. tostring(bad.key) .. " " .. tostring(err))
  end
  local ok, err = pcall(ns.addNav, { key = "Buy", label = "x" })
  expect(tostring(err):find("already used"), tostring(err))
  ns.shell.build()
  ok, err = pcall(ns.addNav, { key = "TooLate", label = "x" })
  expect(not ok and tostring(err):find("after the window was built"), tostring(err))
  -- every page still fits the sidebar (here 18 with the 4 shipped tabs): the rows shrink, down to 18 px
  local n = #ns.shell.navKeys()
  expect(ns.shell.navStep >= 18 and ns.shell.navStep * n <= 500 - 29 - 26 - 64 - 6 - 28, "step " .. tostring(ns.shell.navStep) .. " x " .. n)
end

function T.register_refuses_a_second_tab_for_a_section(ns)
  register(ns)
  local ok, err = pcall(register, ns, { key = "Probe2" })
  expect(not ok and tostring(err):find("already has a tab"), tostring(err))
  ok, err = pcall(register, ns, { key = "Probe", ext = "other" })
  expect(not ok and tostring(err):find("already used"), tostring(err))
  ok, err = pcall(ns.tabs.table, UIParent, { actions = { { label = "Buy", run = function() end } } })
  expect(not ok and tostring(err):find("kind"), "an action must say what kind it is")
end

function T.section_states(ns)
  register(ns)
  local secs = {
    { nil, "nofile" },
    { data(nil), "missing" },
    { data({ v = 9 }), "version" },
    { data({ v = 1, probe = { v = 2, t = MOCK.time, rows = {} } }), "version" },
    { data({ v = 1, probe = { v = 1, t = MOCK.time, err = "too large" } }), "error" },
    { data({ v = 1 }), "missing" },
    { data({ v = 1, probe = { v = 1, t = MOCK.time, rows = rows() } }), "ok" },
  }
  for i, c in ipairs(secs) do
    GoldIntelData = c[1]
    local _, state, msg = ns.tabs.section("probe", ns.tabs.registered.Probe.versions)
    expectEq(state, c[2], "case " .. i .. " " .. tostring(msg))
  end
  local _, _, msg = (function() GoldIntelData = secs[4][1]; return ns.tabs.section("probe", ns.tabs.registered.Probe.versions) end)()
  expect(msg:find("newer version") and msg:find("update the addon"), msg)
  GoldIntelData = secs[5][1]
  ns.toggleUI("Probe")
  local snap = ns.tabs.snapshot("Probe")
  expect(snap.state == "error" and snap.message:find("too large"), tostring(snap.message))
  expect(not ns.shell.page("Probe").body:IsShown(), "no table under an error")
end

function T._data()
  return data({ v = 1, probe = { v = 1, t = MOCK.time - 23 * 60, rows = rows(), total = 7 } })
end

function T.header_says_data_as_of_and_how_old(ns)
  items()
  register(ns)
  GoldIntelDB.settings.ui = { guideDone = true }
  ns.toggleUI("Probe")
  local snap = ns.tabs.snapshot("Probe")
  expectEq(snap.state, "ok")
  expect(snap.header:find("^Data as of %d%d:%d%d · 23 min old · top 3 of 7$"), snap.header)
  expect(not snap.stale, "23 min is not stale")
  expect(snap.bar.main == "Save now" and snap.bar.status:find("^Probe: Data as of"), tostring(snap.bar.status))
  -- 13 hours later: stale banner, rows still there
  MOCK.time = MOCK.time + 13 * 3600
  ns.shell.refresh()
  snap = ns.tabs.snapshot("Probe")
  expect(snap.stale and snap.header:find("13 h old"), snap.header)
  expect(ns.shell.page("Probe").header.banner:IsShown(), "banner")
  expectEq(#snap.tables[1].rows, 3, "stale rows are still shown")
end

function T.table_sorts_filters_and_shows_empty_states(ns)
  items()
  register(ns)
  GoldIntelDB.settings.ui = { guideDone = true }
  ns.toggleUI("Probe")
  local tb = ns.shell.page("Probe").tables[1]
  local function names() local o = {}; for i, r in ipairs(tb:Snapshot().rows) do o[i] = r[1] end; return table.concat(o, ",") end
  expectEq(names(), "Iron Ore,Linen Cloth,Silk Cloth", "profit, high first; no profit last")
  tb:SortBy("p")                                                -- the same column again: ascending
  expectEq(names(), "Linen Cloth,Iron Ore,Silk Cloth", "ascending, blanks still last")
  expectEq(GoldIntelDB.settings.ui.sort["tab:Probe"].key, "p", "sort remembered")
  tb.headCells[1]:Click()                                       -- click the Item header: text sorts A->Z first (GB-156)
  expectEq(names(), "Iron Ore,Linen Cloth,Silk Cloth", "by name, ascending first")
  expect(tb.headCells[1].label:GetText():find("%^"), "the sorted column shows its direction")
  tb.headCells[1]:Click()
  expectEq(names(), "Silk Cloth,Linen Cloth,Iron Ore", "by name descending on the second click")
  tb.headCells[4]:Click()                                       -- trust: by confidence
  expectEq(names(), "Linen Cloth,Iron Ore,Silk Cloth")
  -- filter box
  tb.filter:SetText("cloth"); tb.filter.edit:GetScript("OnTextChanged")(tb.filter.edit)
  expectEq(names(), "Linen Cloth,Silk Cloth")
  expectEq(tb.count:GetText(), "2 of 3")
  tb.filter:SetText("zzz"); tb.filter.edit:GetScript("OnTextChanged")(tb.filter.edit)
  expectEq(tb:Snapshot().empty, "Nothing matches the filter.")
  tb.filter:SetText(""); tb.filter.edit:GetScript("OnTextChanged")(tb.filter.edit)
  tb:SetRows({}, nil)
  expectEq(tb:Snapshot().empty, "No probe rows.")
end

function T.table_scrolls_and_row_tooltip_has_the_trust_badge(ns)
  items()
  local many = {}
  for i = 1, 40 do many[i] = { id = "m" .. i, item = 2589, n = "Row " .. i, p = i, cf = 50, ag = 5 } end
  GoldIntelData.ext.probe.rows = many
  register(ns)
  GoldIntelDB.settings.ui = { guideDone = true }
  ns.toggleUI("Probe")
  local tb = ns.shell.page("Probe").tables[1]
  tb.body.GetHeight = function() return 240 end                -- 10 rows of ui.ROW_H (24 px)
  tb:Refresh()
  expectEq(strip(tb.lines[1].cells[1]:GetText()), "Row 40", "the top row")
  tb.body:GetScript("OnMouseWheel")(tb.body, -1)
  expectEq(tb.offset, 3, "scrolled 3 rows")
  expectEq(tb.lines[1].cells[1]:GetText(), "Row 37")
  for _ = 1, 30 do tb:Scroll(-1) end
  expectEq(tb.offset, 30, "stops at the last full page")
  expect(tb.thumb:IsShown(), "scroll thumb")
  -- tooltip of a cautious row (second of the original rows)
  GoldIntelData.ext.probe.rows = rows()
  ns.shell.refresh()
  local line = tb.lines[2]
  expectEq(line.data.id, "r1", "Linen second by profit")
  line = tb.lines[1]
  line:GetScript("OnEnter")(line)
  local tip = table.concat(GameTooltip._lines, "\n")
  expect(strip(tip):find("Confidence = Low 30%% · median 53m"), tip)    -- ag 30 + the section's 23 min
  expect(tip:find("Caution = few listings, 2 listing%(s%)"), tip)
  expect(tip:find("Verdict = careful"), tip)
end

function T.actions_one_press_for_ah_and_none_for_the_rest(ns)
  items()
  register(ns)
  GoldIntelDB.settings.ui = { guideDone = true }
  fire("AUCTION_HOUSE_SHOW")
  ns.shell.go("Probe")
  local tb = ns.shell.page("Probe").tables[1]
  local line = tb.lines[1]
  local n0 = #MOCK.calls
  line.buttons[2]:Click()                                       -- Search (ah): one request
  expectEq(#MOCK.calls - n0, 1, "one AH request for one press")
  expect(MOCK.calls[#MOCK.calls]:find("^SendSearchQuery 2772"), MOCK.calls[#MOCK.calls])
  line.buttons[1]:Click()                                       -- Mark: no press, its AH request is refused
  expect(GoldIntelDB.marked == "r2" and ns.marked == false, "marked; its AH call refused")
  expectEq(ns.press.lastRefusal.why, "no press")
  n0 = #MOCK.calls
  line:GetScript("OnClick")(line, "LeftButton")                -- a row click is not a press either
  expect(ns.clicked == "r2" and #MOCK.calls == n0, "the row click's search was refused")
  -- the action's own enabled() greys the button
  ns.tabs.registered.Probe.page.tables[1].opts.actions[2].enabled = function() return false end
  tb:Refresh()
  expect(not line.buttons[2].enabled, "disabled")
  n0 = #MOCK.calls
  line.buttons[2]:Click()
  expectEq(#MOCK.calls, n0, "a disabled action does nothing")
end

function T.row_age_counts_from_the_section_not_the_file(ns)
  -- a quick write (cart sent) makes the file new; the section's rows are as old as its own build
  GoldIntelData.t = MOCK.time
  GoldIntelData.ext.probe.t = MOCK.time - 3600
  local sec = GoldIntelData.ext.probe
  local t = ns.tabs.rowTrust({ cf = 80, ag = 10 }, sec)
  expectEq(t.age, 10 * 60 + 3600)
  expectEq(t.conf, 0.8)
  local _, plain = ns.tabs.badge({ cf = 80, ag = 10, fl = "" }, sec)
  expectEq(plain, "High 80% · live 70m")
  expectEq(ns.tabs.rowTrust({ n = "no trust fields" }, sec), nil)
end

function T.a_broken_tab_costs_only_itself(ns)
  ns.tabs.register({ key = "Broken", label = "Broken", ext = "broken", build = function() error("boom") end })
  ns.addNav({ key = "NoPage", label = "No page" })
  GoldIntelDB.settings.ui = { guideDone = true }
  ns.toggleUI("Broken")
  expect(ns.shell.page("Broken").failed:GetText():find("boom"), "says what broke")
  expect(contains((function() local o = {}; for _, e in ipairs(GoldIntelDB.errors or {}) do o[#o + 1] = e.where end; return o end)(), "page:Broken"), "logged")
  ns.shell.go("NoPage")
  expect(ns.shell.page("NoPage").failed:GetText():find("no page"), "a tab without a page")
  ns.shell.go("Home")
  expectEq(ns.shell.current(), "Home", "the window still works")
end

function T.houses_pick_the_current_house(ns)
  local sec = { v = 1, t = MOCK.time, houses = { horde = { rows = { { id = 1 } }, total = 4 }, neutral = { rows = {} } } }
  local r, total = ns.tabs.rows(sec)
  expect(#r == 1 and total == 4, "horde (the player's faction)")
  r, total = ns.tabs.rows(sec, "alliance")
  expect(#r == 0 and total == 0, "a house without rows")
end

return T

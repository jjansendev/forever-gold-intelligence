-- Item intel tab (TabIntel.lua, P5-02): the detail lines from a section the app wrote, the states, the
-- "not in export" answer, shift-click and /gi item (the item under the cursor), one AH request per press.
local T = {}
local DUST, WIDGET, WAND, NOPE = 9600001, 9600002, 9600003, 9600099

local function strip(s) return (tostring(s or ""):gsub("|c%x%x%x%x%x%x%x%x", ""):gsub("|r", "")) end

local function section()
  return { v = 1, t = MOCK.time - 5 * 60, tz = "UTC+01:00", houses = { horde = { total = 9, rows = {
    { id = tostring(DUST), item = DUST, n = "Synthetic Dust", w = "wi", s = 740, cf = 62, fl = "", ag = 30, b = 745, bc = 70,
      mv = 740, mn = 735, md = 620, av = 610, dh = 12, t7 = 0.152, t30 = 0.3, vo = 0.021, lo = 500, hi = 740,
      d = 12.34, dl = 8, dq = "r", hr = { b = 4, br = -0.095, s = 20, sr = 0.1, cf = 55, n = 20 }, vs = 100,
      ys = { n = 15, a = 720, st = 0.75, net = 10260 }, q = 40, up = { s = "Wrist", g = 4.5, c = "Crafter" } },
    { id = tostring(WIDGET), item = WIDGET, n = "Synthetic Widget", w = "c", s = 3000, cf = 40, fl = "Mt2", ag = 30, vd = "?",
      md = 3000, dh = 3, hr = { n = 2 }, de = 3000, dn = 2850, dm = "10940:100:3:3:2850;10978:0.5:1:1:", dr = "y20" },
    { id = tostring(WAND), item = WAND, n = "Synthetic Wand", w = "a", s = 9000, cf = 30, fl = "", dx = 1, hr = false },
  } } } }
end

local function data(ext)
  return { v = 2, vm = 1, t = MOCK.time, vendor = { [WIDGET] = 2500 }, app = "http://127.0.0.1:9999",
    markets = { horde = { t = MOCK.time - 600, cur = 1, items = {}, deals = {}, cross = {}, toVendor = {},
                          vendorFlips = {}, shopping = {}, watch = {}, recipes = { [1] = "1480,1200," .. WIDGET } } },
    ext = ext }
end

function T._data()
  -- the client's shift-click entry point (the mock doesn't have it): TabIntel post-hooks it at load
  HandleModifiedItemClick = function() return false end
  return data({ v = 1, intel = section() })
end

local function open(ns)
  MOCK.items[DUST] = { name = "Synthetic Dust" }
  MOCK.items[WIDGET] = { name = "Synthetic Widget" }
  MOCK.items[WAND] = { name = "Synthetic Wand", classID = 2, subclassID = 19 }
  MOCK.items[NOPE] = { name = "Synthetic Nothing" }
  -- the client's GetItemInfo also takes a (cached) item name; the mock's takes ids and links only
  local byId = C_Item.GetItemInfo
  C_Item.GetItemInfo = function(x)
    if type(x) == "string" and not x:find("item:") then
      for id, i in pairs(MOCK.items) do if i.name == x then return byId(id) end end
    end
    return byId(x)
  end
  GoldIntelDB.settings.ui = { guideDone = true }
  ns.toggleUI("TabIntel")
  return ns.shell.page("TabIntel")
end

local function detail(pg)
  local t = {}
  for _, r in ipairs(pg.detail:Snapshot().rows) do t[r[1]] = strip(r[2]) end
  return t
end

function T.registered_after_the_core_pages_with_the_header(ns)
  local pg = open(ns)
  local keys = table.concat(ns.shell.navKeys(), ",")
  expect(keys:find("TabIntel", 1, true), keys)
  local snap = ns.tabs.snapshot("TabIntel")
  expectEq(snap.state, "ok")
  expect(snap.header:find("5 min old · top 3 of 9$"), snap.header)
  expectEq(#snap.tables[1].rows, 3)
  expectEq(strip(snap.tables[1].rows[1][1]), "Synthetic Wand", "resale, high first")
  expect(pg.cur and pg.cur.item == WAND, "the first row is shown below")
end

function T.detail_lines_show_every_number_the_app_sent(ns)
  local pg = open(ns)
  ns.intel.show(DUST)
  local d = detail(pg)
  expectEq(d["Item"], "Synthetic Dust  (on your watchlist, in your bags)")
  expect(d["Resale value"]:find("^7s 40c  Medium 62%% · live 35m$") or d["Resale value"]:find("^740"), d["Resale value"])
  expect(d["Buying costs"]:find("70%%"), d["Buying costs"])
  expect(d["Now"]:find("value") and d["Now"]:find("cheapest"), d["Now"])
  expect(d["12-day median"] and d["12-day median"]:find("average"), tostring(d["12-day median"]))
  expectEq(d["30-day trend"]:match("^7d [^ ]+"), "7d +15.2%")
  expect(d["30-day trend"]:find("30d %+30.0%%") and d["30-day trend"]:find("volatility 0.021"), d["30-day trend"])
  expectEq(d["Sells per day"], "~12 (at least ~8), trust rough (estimate)")
  expectEq(d["Best hours"], "buy ~04:00 (-9.5%), sell ~20:00 (+10.0%) · 55% · 20 days (UTC+01:00)")
  expect(d["Your sales (30 d)"]:find("^15 sold") and d["Your sales (30 d)"]:find("75%% sell%-through"), d["Your sales (30 d)"])
  expectEq(d["You hold"], "40")
  expectEq(d["Upgrade"], "Wrist +4.5 for Crafter")
  expect(d["Vendor pays"], "vendor price")
  -- the widget: crafted-from cost from the core file's recipes, vendor sells for, no hour pattern
  ns.intel.show(WIDGET)
  d = detail(pg)
  expect(d["Crafted from"] and d["Crafted from"]:find("in materials"), tostring(d["Crafted from"]))
  expect(d["Vendor sells for"], "vendor sells for")
  expectEq(d["Best hours"], "no reliable pattern (2 days of hourly data): any time (UTC+01:00)")
  expectEq(d["3-day median"] ~= nil, true, "the true N of the N-day median")
  ns.intel.show(WAND)
  d = detail(pg)
  expectEq(d["Disenchant"], "can't be disenchanted (wand)")
  expect(d["Best hours"]:find("in the app"), "hours not computed for this row: " .. d["Best hours"])
end

function T.disenchant_breakdown_in_item_intel(ns)
  local pg = open(ns)
  GoldIntelDB.items[10940] = { name = "Strange Dust" }
  GoldIntelDB.items[10978] = { name = "Small Glimmering Shard" }
  ns.intel.show(WIDGET)
  local d = detail(pg)
  expect(strip(d["Disenchant"]):find("after the cut") and strip(d["Disenchant"]):find("(30s average; your rates, 20)", 1, true), strip(d["Disenchant"]))
  expectEq(strip(d["Disenchants into"]), "3 Strange Dust 100% · Small Glimmering Shard <1%")
  expect(d["  Strange Dust"] and strip(d["  Strange Dust"]):find("a disenchant"), "per-material value")
end

function T.not_in_export_points_to_the_app(ns)
  local pg = open(ns)
  ns.intel.show(NOPE)
  local d = detail(pg)
  expectEq(d["Item"], "Synthetic Nothing")
  expect(d["Not in export"]:find("9 items here"), d["Not in export"])
  expectEq(d["In the app"], "http://127.0.0.1:9999/#/item/" .. NOPE)
  -- typing a name the export doesn't have: the list says so, the panel explains
  local tb = pg.list
  tb.filter:SetText("Synthetic Nothing"); tb.filter.edit:GetScript("OnTextChanged")(tb.filter.edit)
  expectEq(tb:Snapshot().empty, "Not in the in-game export: see below.")
  d = detail(pg)
  expectEq(d["In the app"], "http://127.0.0.1:9999/#/item/" .. NOPE, "the name resolved through the client")
  tb.filter:SetText("dust"); tb.filter.edit:GetScript("OnTextChanged")(tb.filter.edit)
  expectEq(detail(pg)["Item"]:match("^Synthetic Dust") ~= nil, true, "a match shows the matching row")
  -- the action bar opens the app on the shown item
  ns.shell.refresh()
  expectEq(GoldIntelFrame.bar.main:GetText(), "Show in the app")
end

function T.shift_click_and_slash_item_pick_the_item(ns)
  local pg = open(ns)
  MOCK.shift = true
  HandleModifiedItemClick("|cffffffff|Hitem:" .. WIDGET .. "::::::::60:::::|h[Synthetic Widget]|h|r")
  expectEq(pg.cur and pg.cur.item, WIDGET, "shift-click while the tab is open")
  MOCK.shift = false
  HandleModifiedItemClick("|Hitem:" .. DUST .. "|h")
  expectEq(pg.cur.item, WIDGET, "a plain click doesn't change it")
  -- /gi item <name>, /gi item (the item under the cursor)
  SlashCmdList.GOLDINTEL("item Synthetic Dust")
  expectEq(pg.cur.item, DUST)
  GameTooltip.IsShown = function() return true end
  GameTooltip.GetItem = function() return "Synthetic Wand", "|Hitem:" .. WAND .. "|h" end
  SlashCmdList.GOLDINTEL("item")
  expectEq(pg.cur.item, WAND, "the hovered item")
  -- elsewhere (another page), shift-click leaves the window alone
  ns.shell.go("Home")
  MOCK.shift = true
  HandleModifiedItemClick("|Hitem:" .. DUST .. "|h")
  expectEq(ns.shell.current(), "Home")
  MOCK.shift = false
end

function T.search_is_one_request_per_press_and_needs_the_ah(ns)
  local pg = open(ns)
  local line = pg.list.lines[1]
  local n0 = #MOCK.calls
  line.buttons[1]:Click()
  expectEq(#MOCK.calls - n0, 0, "AH closed: the button does nothing")
  fire("AUCTION_HOUSE_SHOW")
  ns.shell.refresh()
  n0 = #MOCK.calls
  line.buttons[1]:Click()
  expectEq(#MOCK.calls - n0, 1, "one press, one request")
  expect(MOCK.calls[#MOCK.calls]:find("^SendSearchQuery " .. line.data.item), MOCK.calls[#MOCK.calls])
  -- a row click is never a press
  n0 = #MOCK.calls
  line:Click()
  expectEq(#MOCK.calls - n0, 0, "a row click makes no AH request")
end

function T.states_missing_and_newer_version(ns)
  GoldIntelData = data({ v = 1 })
  local pg = open(ns)
  local snap = ns.tabs.snapshot("TabIntel")
  expectEq(snap.state, "missing")
  GoldIntelData = data({ v = 1, intel = { v = 2, t = MOCK.time, houses = {} } })
  ns.shell.refresh()
  snap = ns.tabs.snapshot("TabIntel")
  expect(snap.state == "version" and snap.message:find("update the addon"), tostring(snap.message))
  expect(not pg.body:IsShown(), "no rows under a version message")
end

return T

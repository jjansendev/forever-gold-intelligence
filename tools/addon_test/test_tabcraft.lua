-- Crafting & planner tab (TabCraft.lua, P5-04) on a hand-written ext.crafting section: my recipes vs
-- everyone's, the profession filter, the empty-state reasons, plans for the character logged in, the
-- cart adds (never a press) and the shopping list's one-request-per-press searches.
local T = {}

local function strip(s) return (tostring(s or ""):gsub("|c%x%x%x%x%x%x%x%x", ""):gsub("|r", "")) end

local function section()
  return {
    v = 1, t = MOCK.time - 600, cr = "best",
    chars = { { n = "Alt" }, { n = "Tester" } },
    houses = {
      horde = {
        rows = {
          { id = "craft:1", rid = 1, n = "Dusty Rod", pr = "Enchanting", item = 2589, c = 90, r = 4750, p = 3230, d = 4.8,
            k = { 2 }, m = { { 2772, 1, 53, 0 }, { 4470, 1, 38, 1 } }, cf = 60, fl = "", ag = 5 },
          { id = "craft:2", rid = 2, n = "Lesser Wand", pr = "Enchanting", item = 4306, c = 440, r = 285, p = -440,
            k = { 2 }, m = { { 2772, 2, 60, 0 } }, cf = 40, fl = "p", ag = 5 },
          { id = "craft:5", rid = 5, n = "Bolts", pr = "Engineering", item = 2589, c = 200, r = 856, p = 398,
            k = { 1 }, m = { { 2772, 2, 105, 0 } }, cf = 50, fl = "", ag = 5 },
        },
        total = 7,
        prof = { { pr = "Enchanting", n = 4, ok = 1, bad = 1, miss = 2 }, { pr = "Engineering", n = 3, ok = 1, bad = 0, miss = 2 } },
        miss = { { item = 2772, n = "Iron Ore", c = 3 } }, rc = 7,
      },
      neutral = { rows = {}, prof = {}, miss = { { item = 2772, n = "Iron Ore", c = 3 } }, rc = 4 },
    },
    plans = {
      { id = "lv:7:Engineering", ch = 1, pr = "Engineering", h = "horde", s0 = 50, s1 = 75, ok = 1, x = 30, tot = 9000,
        mat = 9000, lc = 0, gr = 9000, cd = 0, net = 9000, legs = { rows = {} }, shop = { rows = {} } },
      { id = "lv:8:Enchanting", ch = 2, pr = "Enchanting", h = "horde", s0 = 20, s1 = 75, ok = 1, x = 110.5, tot = 5000,
        mat = 4400, lc = 600, gr = 19000, cd = 14600, net = 4400, cr = "best",
        legs = { rows = {
          { id = "lv:8:Enchanting:1:20", rid = 1, n = "Dusty Rod", s0 = 20, s1 = 50, col = "o", x = 82, c = 88, g = 7216, cr = 7216,
            p = 0, l = "known", item = 2589, mv = 20, ma = 4751, u = "a", cp = 88, m = { { 2772, 82 }, { 4470, 82 } }, cf = 44, fl = "p", ag = 3 },
          { id = "lv:8:Enchanting:2:50", rid = 2, n = "Lesser Wand", s0 = 50, s1 = 75, col = "y", x = 28.5, c = 438, g = 12483,
            cr = 8122, p = 4361, l = "trainer", lc = 600, item = 4306, md = 300, dn = "needs Enchanting 25", u = "a", cp = 285,
            m = { { 2772, 28.5 } }, cf = 44, fl = "p", ag = 3 },
        }, total = 2 },
        shop = { rows = {
          { id = "lvbuy:8:Enchanting:2772", item = 2772, n = "Iron Ore", q = 110.5, b = 111, h = 11, u = 50, c = 5550, src = "a", cf = 44, fl = "p", ag = 3 },
          { id = "lvbuy:8:Enchanting:4470", item = 4470, n = "Simple Wood", q = 82, b = 82, h = 0, u = 38, c = 3116, src = "v", cf = 95, fl = "V" },
          { id = "lvbuy:8:Enchanting:4306", item = 4306, n = "Silk Cloth", q = 3, b = 3, h = 3, u = 150, c = 450, src = "a", cf = 60, fl = "", ag = 3 },
        } },
      },
    },
  }
end

local function data(sec)
  return { v = 2, vm = 1, t = MOCK.time, vendor = {}, app = "http://127.0.0.1:9999",
    markets = { horde = { t = MOCK.time - 600, cur = 1, items = {}, deals = {}, cross = {}, toVendor = {},
                          vendorFlips = {}, shopping = {}, watch = {}, recipes = {} } },
    ext = { v = 1, crafting = sec } }
end

function T._data() return data(section()) end

local function items()
  MOCK.items[2589] = { name = "Linen Cloth", sell = 13, stack = 20, classID = 7 }
  MOCK.items[2772] = { name = "Iron Ore", sell = 50, stack = 20, classID = 7 }
  MOCK.items[4306] = { name = "Silk Cloth", sell = 150, stack = 20, classID = 7 }
  MOCK.items[4470] = { name = "Simple Wood", sell = 7, stack = 20, classID = 7 }
end

local function open(ns)
  items()
  GoldIntelDB.settings.ui = { guideDone = true }
  ns.toggleUI("TabCraft")
  return ns.shell.page("TabCraft")
end

local function names(tb) local o = {}; for i, r in ipairs(tb:Snapshot().rows) do o[i] = strip(r[1]) end; return table.concat(o, ",") end

function T.top_crafts_mine_first_then_everyone_and_by_profession(ns)
  local pg = open(ns)
  local snap = ns.tabs.snapshot("TabCraft")
  expectEq(snap.state, "ok")
  expect(snap.header:find("top 3 of 7"), snap.header)
  expectEq(names(pg.crafts), "Dusty Rod,Lesser Wand", "Tester's recipes, most profitable first")
  expect(strip(pg.summary:GetText()):find("recipes Tester knows"), pg.summary:GetText())
  expect(strip(pg.summary:GetText()):find("Enchanting: 1 profitable · 1 not · 2 missing prices"), pg.summary:GetText())
  pg.mineChip:Click(); ns.shell.refresh()
  expectEq(names(pg.crafts), "Dusty Rod,Bolts,Lesser Wand", "everyone's")
  ns.tabCraft.state.prof = "Engineering"; ns.shell.refresh()
  expectEq(names(pg.crafts), "Bolts")
  expect(strip(pg.summary:GetText()):find("Engineering") and not strip(pg.summary:GetText()):find("Enchanting:"), pg.summary:GetText())
  -- the profession menu lists the professions in the rows
  pg.profChip:Click()
  local m = {}
  for _, it in ipairs(_G.GoldIntelMenu.items) do m[#m + 1] = it.text end
  expectEq(table.concat(m, ","), "Profession,All professions,Enchanting,Engineering")
end

function T.a_character_not_in_the_file_sees_everyones(ns)
  MOCK.player = "Newbie"
  local pg = open(ns)
  expectEq(names(pg.crafts), "Dusty Rod,Bolts,Lesser Wand")
  expect(strip(pg.summary:GetText()):find("every character's recipes"), pg.summary:GetText())
  -- no plan for Newbie: everyone's plans, the first one shown
  pg.tabs:Select(2); ns.shell.refresh()
  expectEq(strip(pg.planChip.label:GetText()), "Alt: Engineering 50-75")
end

function T.empty_crafts_say_why(ns)
  MOCK.faction = "Alliance"                         -- no alliance house in the section
  local pg = open(ns)
  expectEq(#pg.crafts:Snapshot().rows, 0)
  expect(pg.crafts:Snapshot().empty:find("No recipes yet"), tostring(pg.crafts:Snapshot().empty))
  MOCK.faction = "Horde"
  GoldIntelData.ext.crafting.houses.horde.rows = {}
  ns.shell.refresh()
  local e = pg.crafts:Snapshot().empty
  expect(e:find("None of your recipes can be priced") and e:find("Iron Ore %(3%)") and e:find("All characters"), e)
end

function T.mats_add_to_the_cart_and_add_up_without_a_press(ns)
  local pg = open(ns)
  local n0 = #MOCK.calls
  local line = pg.crafts.lines[1]
  expectEq(line.data.id, "craft:1")
  line.buttons[1]:Click()                                       -- Mats x5: 5 ore (AH), 5 wood (vendor)
  line.buttons[1]:Click()                                       -- again: 10
  local q = {}
  for _, c in ipairs(GoldIntelDB.cartAdd or {}) do q[c.id] = c end
  expect(q[2772] and q[2772].q == 10 and q[2772].max == 53, "ore x10 at up to 53c")
  expect(q[4470] and q[4470].q == 10 and q[4470].max == 38, "vendor wood too, at up to the vendor's 38c")
  expectEq(#MOCK.calls, n0, "no AH request")
  -- the count chip cycles 1 / 5 / 10 / 20
  pg.countChip:Click(); ns.shell.refresh()
  expectEq(pg.countChip.label:GetText(), "Mats x10")
end

function T.level_plan_for_my_character_with_made_item_values(ns)
  local pg = open(ns)
  pg.tabs:Select(2); ns.shell.refresh()
  expectEq(strip(pg.planChip.label:GetText()), "Tester: Enchanting 20-75")
  local s = strip(pg.summary:GetText())
  expect(s:find("Enchanting 20 %-> 75 at the Horde AH") and s:find("net 44s") and s:find("learning 6s"), s)
  local snap = pg.legs:Snapshot()
  expectEq(strip(snap.rows[1][1]), "20-50")
  expectEq(strip(snap.rows[1][5]), "AH 88c")
  expectEq(strip(snap.rows[2][6]), "43s 61c")
  expect(ns.tabs.snapshot("TabCraft").header:find("just now") or ns.tabs.snapshot("TabCraft").header:find("min old"), "header")
  pg.legs.body.GetHeight = function() return 220 end
  pg.legs:Refresh()
  local line = pg.legs.lines[2]
  line:GetScript("OnEnter")(line)
  local tip = strip(table.concat(GameTooltip._lines, "\n"))
  expect(tip:find("disenchanted %(expected%) = 3s") and tip:find("needs Enchanting 25") and tip:find("Learn = trainer 6s"), tip)
  expect(tip:find("28.5x = Iron Ore"), tip)
  -- Mats for a step: the expected crafts rounded up, vendor materials at up to the vendor's price, no press
  local n0 = #MOCK.calls
  pg.legs.lines[1].buttons[1]:Click()
  local q = {}
  for _, c in ipairs(GoldIntelDB.cartAdd or {}) do q[c.id] = c.q end
  expect(q[2772] == 82 and q[4470] == 82 and #MOCK.calls == n0, "82 ore, 82 wood")
  -- the other plan is in the menu
  pg.planChip:Click()
  local m = {}
  for _, it in ipairs(_G.GoldIntelMenu.items) do m[#m + 1] = (it.checked and "* " or "") .. strip(it.text) end
  expectEq(table.concat(m, ","), "Profession plan,* Tester: Enchanting 20-75", "my plans only, the shown one ticked")
end

function T.shopping_list_one_search_per_press_and_all_to_cart(ns)
  local pg = open(ns)
  pg.tabs:Select(3); ns.shell.refresh()
  local snap = pg.shop:Snapshot()
  expectEq(names(pg.shop), "Iron Ore,Simple Wood,Silk Cloth", "by cost")
  expectEq(snap.rows[1][2], "100", "111 needed, 11 held")
  local win = _G.GoldIntelFrame
  expectEq(win.bar.main:GetText(), "All to cart", "away from the AH")
  win.bar.main:Click()
  local q = {}
  for _, c in ipairs(GoldIntelDB.cartAdd or {}) do q[c.id] = c.q end
  expect(q[2772] == 100 and q[4470] == 82 and q[4306] == nil, "lines still to buy, vendor wood too")
  -- an open line's lower limit stays (KI-52): a flip on the wood at up to 30c isn't raised to the vendor's 38c
  GoldIntelDB.cartAdd = { { id = 4470, q = 4, max = 30, at = "horde", g = "flip", k = "flip:4470" } }
  win.bar.main:Click()
  local w
  for _, c in ipairs(GoldIntelDB.cartAdd or {}) do if c.id == 4470 then w = c end end
  expect(w and w.max == 30, "lower limit kept: " .. tostring(w and w.max))
  -- at the AH: the bar searches the next material, one request per press
  fire("AUCTION_HOUSE_SHOW")
  ns.shell.go("TabCraft"); ns.shell.refresh()
  expectEq(win.bar.main:GetText(), "Search: Iron Ore")
  local n0 = #MOCK.calls
  win.bar.main:Click()
  expectEq(#MOCK.calls - n0, 1, "one request")
  expect(MOCK.calls[#MOCK.calls]:find("^SendSearchQuery 2772"), MOCK.calls[#MOCK.calls])
  ns.shell.refresh()
  expectEq(win.bar.main:GetText(), "Search: Iron Ore", "silk is held already: only ore is left to search")
  -- the row's Search: one request; Cart on a vendor line is disabled
  pg.shop.body.GetHeight = function() return 220 end
  pg.shop:Refresh()
  local line = pg.shop.lines[1]
  n0 = #MOCK.calls
  advance(2)
  line.buttons[2]:Click()
  expectEq(#MOCK.calls - n0, 1, "one request per press")
  expect(not pg.shop.lines[2].buttons[1].enabled, "vendor line: no AH cart")
end

function T.version_mismatch_and_build_error_states(ns)
  GoldIntelData.ext.crafting.v = 2
  open(ns)
  local snap = ns.tabs.snapshot("TabCraft")
  expect(snap.state == "version" and snap.message:find("update the addon"), tostring(snap.message))
  GoldIntelData.ext.crafting = { v = 1, t = MOCK.time, err = "build failed" }
  ns.shell.refresh()
  snap = ns.tabs.snapshot("TabCraft")
  expectEq(snap.state, "error")
end

return T

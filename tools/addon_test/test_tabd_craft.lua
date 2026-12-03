-- Batch D of the tab audit, Crafting tab (fixture copied from test_tabcraft.lua): the shopping list's Search
-- only for what's left to buy (TAB-GAMEB-007) and the "My recipes" chip lit only when it applies (TAB-GAMEB-011).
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

function T.no_search_for_a_material_you_have_enough_of(ns)
  local pg = open(ns)
  pg.tabs:Select(3); ns.shell.refresh()
  fire("AUCTION_HOUSE_SHOW")
  ns.shell.go("TabCraft"); ns.shell.refresh()
  expectEq(names(pg.shop), "Iron Ore,Simple Wood,Silk Cloth", "by cost")
  pg.shop.body.GetHeight = function() return 220 end
  pg.shop:Refresh()
  advance(2)
  expect(pg.shop.lines[1].buttons[2].enabled, "Iron Ore: 100 to buy, Search offered")
  expect(not pg.shop.lines[3].buttons[2].enabled, "Silk Cloth: all 3 held, no Search (it spent an AH request)")
  local n0 = #MOCK.calls
  pg.shop.lines[3].buttons[2]:Click()
  expectEq(#MOCK.calls - n0, 0, "no request for a target of 0")
end

function T.my_recipes_chip_is_off_when_it_does_not_apply(ns)
  MOCK.player = "Newbie"
  local pg = open(ns)
  expect(not pg.mineChip.on, "not lit: the app has no recipes for this character")
  expect(pg.mineChip.tip:find("Not available"), pg.mineChip.tip)
end

function T.my_recipes_chip_is_on_for_a_known_character(ns)
  local pg = open(ns)
  expect(pg.mineChip.on, "lit for Tester (in the app's list)")
end

return T

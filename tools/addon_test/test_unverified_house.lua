-- A house kind the app has no verified market for gets a provisional Blizzard house, labelled
-- unverified (markets[kind].uv = Blizzard house id; app: companion/datafile.unverified_houses).
-- The labels: tooltip header, the window's price status, tab headers. All prices SYNTHETIC.
local T = {}

function T._data()
  return { v = 2, vm = 1, t = MOCK.time - 60, vendor = {},
    markets = {
      horde = { id = "forever.us.house-114", uv = 114, uvn = 5, t = MOCK.time - 600, cur = 1,
                tr = { c = "", cf = 60, days = 10 }, items = { [2589] = "1200,1100,40,1300,,,30" },
                deals = {}, shopping = {}, watch = {}, recipes = {} },
      neutral = { id = "forever.us.pvp.neutral", t = MOCK.time - 600, cur = 1,
                  tr = { c = "", cf = 60, days = 10 }, items = { [2589] = "1500,1400,40,1500,,,30" },
                  deals = {}, shopping = {}, watch = {}, recipes = {} } } }
end

local function setup()
  MOCK.items[2589] = { name = "Linen Cloth", sell = 13, stack = 20 }
  GoldIntelDB.items[2589] = { name = "Linen Cloth", sell = 13, stack = 20 }
end

function T.unverified_house_is_named(ns)
  local D = ns.data
  expectEq(D.unverified("horde"), 114)
  expectEq(D.unverified("neutral"), nil, "a verified market has no label")
  expectEq(D.unverifiedNote("horde"), " · unverified house 114")
  expectEq(D.unverifiedNote("neutral"), "")
end

function T.tooltip_says_unverified(ns)
  setup()
  local lines = ns.tooltipLines(2589, 1)
  expect(tostring(lines[1][2]):find("unverified house", 1, true), tostring(lines[1][2]))
  expectEq(lines[2][1], "Market value")
end

return T

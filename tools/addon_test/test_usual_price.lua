-- Posting rules: "usual price" is the median (default) or, behind the rule's `usual = "resale"`, the
-- app's resale value (its sell quote, exported per item as rs). All prices SYNTHETIC.
local T = {}

-- rows: mv,min,dpd,med,sig,code,lo,cf,days,ag,rs
function T._data()
  return { v = 2, vm = 1, t = MOCK.time - 60, vendor = {},
    markets = { horde = { t = MOCK.time - 600, cur = 1, tr = { c = "", cf = 60, days = 10, dt = "r" },
      items = { [2772] = "500,480,50,1500,,f!,40,,,,450",      -- falling: median 15s, resale 4s 50c
                [2589] = "1200,1100,40,1300,,,30",            -- resale = mv (blank rs)
                [4306] = ",,50,1500,,X,40" },                 -- no price at all: no resale
      deals = {}, shopping = {}, watch = {}, recipes = {} } } }
end

local function setup()
  for id, i in pairs({ [2772] = { "Iron Ore", 5 }, [2589] = { "Linen Cloth", 13 }, [4306] = { "Silk Cloth", 15 } }) do
    MOCK.items[id] = { name = i[1], sell = i[2], stack = 20 }
    GoldIntelDB.items[id] = { name = i[1], sell = i[2], stack = 20 }
  end
end

function T.default_is_the_median(ns)
  setup()
  local p = ns.sellPrice(2772, nil)
  expectEq(p.price, 1500, "nobody else lists it: 100% of the 15s median")
  expectEq(p.rule.usual, "median", "default rule")
end

function T.resale_setting_uses_the_apps_sell_quote(ns)
  GoldIntelData.post = { d = { min = 70, normal = 100, max = 300, mode = "match", below = "hold", usual = "resale" } }
  setup()
  expectEq(ns.sellPrice(2772, nil).price, 450, "falling market: the resale value, not the median")
  expectEq(ns.sellPrice(2589, nil).price, 1200, "blank rs = the market value")
  -- min 70% of 450 = 315: a 400c cheapest listing is matched (under the median's 1050 it would hold)
  local p = ns.sellPrice(2772, 400)
  expectEq(p.action, "post", p.why)
  expectEq(p.price, 400)
  expectEq(ns.sellPrice(4306, nil).price, 1500, "no resale value: back to the median")
end

function T.resale_per_item_rule(ns)
  GoldIntelData.post = { d = { min = 70, normal = 100, max = 300, mode = "match", below = "hold" },
                         i = { [2772] = { usual = "resale" } } }
  setup()
  expectEq(ns.sellPrice(2772, nil).price, 450, "item rule: resale")
  expectEq(ns.sellPrice(2589, nil).price, 1300, "others: the median")
end

return T

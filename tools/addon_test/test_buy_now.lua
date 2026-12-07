-- #11: "Profit if bought now" on the item tooltip of a listing in Blizzard's AH window.
local T = {}
local function strip(s) return (tostring(s or ""):gsub("|c%x%x%x%x%x%x%x%x", ""):gsub("|r", "")) end

function T._data()
  return { v = 1, t = MOCK.time, fees = { cut = { horde = 0.05, alliance = 0.05, neutral = 0.15 } },
    markets = {
      horde = { t = MOCK.time - 600, items = { [2589] = "120,110,45.5,130,B", [2772] = "100,100,10,110," },
                opp = { { k = "f", id = 2589, n = "Linen Cloth", pl = "Buy 12", p = 200, g = 100, dy = 1, w = 50, cf = 70,
                          at = "h", to = "h", q = 12, b = 95 } } },
      neutral = { t = MOCK.time - 600, items = { [2589] = "190,185,8,200," } },
    } }
end

local function text(lines)
  local t = {}
  for _, l in ipairs(lines) do t[#t + 1] = strip(l[1]) .. "=" .. strip(l[2]) end
  return table.concat(t, "\n")
end

function T.the_best_house_after_its_cut_and_the_boards_limit(ns)
  MOCK.faction = "Horde"
  MOCK.zone, MOCK.subzone = "Orgrimmar", "Valley of Strength"
  local all = text(ns.buyNowLines(2589, 100, "horde"))
  -- here 120 * 0.95 - 100 = 14; at Neutral 190 * 0.85 - 100 = 61: the better one
  expect(all:find("Profit if bought now=+61c (61%) at Neutral AH", 1, true), all)
  expect(all:find("Your board=1s is over the buy limit 95c (plan: 12)", 1, true), all)
  all = text(ns.buyNowLines(2589, 90, "horde"))
  expect(all:find("90c is within the buy limit", 1, true), all)
end

function T.no_profit_says_what_it_resells_for(ns)
  MOCK.faction = "Horde"
  local all = text(ns.buyNowLines(2772, 500, "horde"))
  expect(all:find("Profit if bought now=none: resells for 95c after the cut", 1, true), all)
  GoldIntelDB.settings.tooltipBuyNow = false
  expectEq(#ns.buyNowLines(2772, 500, "horde"), 0, "the option turns it off")
end

function T.row_prices_from_blizzards_rows(ns)
  local row = { rowData = { buyoutAmount = 1000, quantity = 4 } }
  local cell = setmetatable({}, { __index = { GetParent = function() return row end } })
  local u, what = ns.ahRowUnit(cell)
  expectEq(u, 250, "item auction: buyout / quantity, from the row above the cell")
  expectEq(what, "listing")
  expectEq(ns.ahRowUnit({ rowData = { unitPrice = 37 } }), 37)
  local m, w2 = ns.ahRowUnit({ rowData = { minPrice = 12 } })
  expectEq(m, 12); expectEq(w2, "cheapest")
  expectEq(ns.ahRowUnit({}), nil)
  expectEq(ns.ahRowUnit({ rowData = {} }), nil)
end

function T.the_tooltip_of_a_listing_in_blizzards_window_gets_the_line(ns)
  MOCK.faction = "Horde"
  MOCK.zone, MOCK.subzone = "Orgrimmar", "Valley of Strength"
  fire("AUCTION_HOUSE_SHOW")
  local fn = TooltipDataProcessor.calls[Enum.TooltipDataType.Item]
  GameTooltip:SetOwner({ rowData = { unitPrice = 100 } })
  fn(GameTooltip, { type = 0, id = 2589 })
  local seen = {}
  for _, l in ipairs(GameTooltip._lines or {}) do seen[#seen + 1] = strip(type(l) == "table" and (l[1] or l.left) or l) end
  expect(contains(seen, "Profit if bought now"), table.concat(seen, " | "))
  -- elsewhere (a bag item, the AH closed) there is no row price: no line
  fire("AUCTION_HOUSE_CLOSED")
  local lines = showItemTooltip(2589)
  local seen2 = {}
  for _, l in ipairs(lines) do seen2[#seen2 + 1] = strip(type(l) == "table" and (l[1] or l.left) or l) end
  expect(not contains(seen2, "Profit if bought now"), table.concat(seen2, " | "))
end

return T

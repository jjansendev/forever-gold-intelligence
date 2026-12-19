-- Demand signals in game: GoldIntelData.ext.demand (core/goldintel/companion/ingame/demand.py), the app's demand
-- jumps per house, in the tooltip and in /gi demand. All numbers are synthetic.
local T = {}

function T._data()
  return { v = 2, t = MOCK.time, vendor = {},
    markets = { horde = { t = MOCK.time - 600, items = { [2589] = "120,110,45.5,130,B" } },
                alliance = { t = MOCK.time - 600, items = {} } },
    ext = { v = 1, demand = { v = 1, t = MOCK.time, why = "includes some cancellations",
      houses = { horde = { rows = {
        { id = 2589, n = "Linen Cloth", r = 42.4, b = 12, x = 3.53, h = 60, p = "f", cf = 61, fl = "L" },
        { id = 2592, n = "Wool|cffff0000 Cloth", r = 9.5, b = 3.1, x = 3.06, h = 50, p = "u", pc = 0.18 },
        { id = 2770, r = 5, b = 2.5, x = 2, h = 30, p = "d", pc = -0.12 },
      }, total = 12 } } } } }
end

local function all(lines)
  local t = {}
  for _, l in ipairs(lines) do t[#t + 1] = tostring(l[1]) .. "=" .. tostring(l[2]) end
  return table.concat(t, "\n")
end

function T.the_tooltip_says_demand_is_rising_and_whether_the_price_moved(ns)
  local a = all(ns.tooltipLines(2589))
  expect(a:find("Demand rising (est.)=~42/day lately, was ~12 (price hasn't moved yet)", 1, true), a)
  local w = all(ns.tooltipLines(2592))
  expect(w:find("~9.5/day lately, was ~3.1 (price already up 18%)", 1, true), w)
  expect(all(ns.tooltipLines(2770)):find("(price down 12%)", 1, true), "down")
end

function T.no_line_without_a_jump_or_at_another_house_or_when_demand_lines_are_off(ns)
  expect(not all(ns.tooltipLines(4306)):find("Demand rising"), "no jump for this item")
  MOCK.faction = "Alliance"
  expect(ns.data.demandJump(2589, "alliance") == nil, "the jump is the Horde house's")
  GoldIntelDB.settings.tooltipDemand = false
  expect(not all(ns.tooltipLines(2589)):find("Demand rising"), "the demand setting turns it off")
end

function T.a_newer_section_version_is_not_read(ns)
  GoldIntelData.ext.demand.v = 2
  expect(ns.data.demandJump(2589, "horde") == nil, "unknown version: nothing shown")
  GoldIntelData.ext.demand = { v = 1, err = "boom" }
  expect(ns.data.demandJump(2589, "horde") == nil, "a section the app couldn't build: nothing shown")
end

function T.slash_demand_lists_the_house_best_first(ns)
  MOCK.printed = {}
  SlashCmdList.GOLDINTEL("demand")
  local out = table.concat(MOCK.printed, "\n")
  expect(out:find("Demand rising at the Horde house (12 items; estimates", 1, true), out)
  expect(out:find("Linen Cloth: ~42/day lately, was ~12 (price hasn't moved yet)", 1, true), out)
  expect(out:find("Wool Cloth:", 1, true) and not out:find("|cffff0000", 1, true), "the app's name carries no escape codes")
  expect(out:find("the app's Signals page has the rest", 1, true), "says there are more")
end

function T.slash_demand_without_the_section_says_what_to_do(ns)
  GoldIntelData.ext.demand = nil
  MOCK.printed = {}
  SlashCmdList.GOLDINTEL("demand")
  expect(contains(MOCK.printed, "hasn't written demand signals yet"), table.concat(MOCK.printed, "\n"))
end

return T

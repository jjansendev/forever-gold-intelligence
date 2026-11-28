-- GI-033: a random-suffix item's own price in its tooltip (the suffix from the item link, field 7).
local T = {}

function T._data()
  return { v = 2, t = MOCK.time, vendor = {},
    markets = { horde = { t = MOCK.time - 600, items = { [9000004] = "900,880,2,950," },
                          vars = { [9000004] = { [1203] = "6000,5500,3,0", [1204] = "7000,7000,1,4" } } } } }
end

local function text(lines)
  local t = {}
  for _, l in ipairs(lines) do t[#t + 1] = l[1] .. "=" .. tostring(l[2]) end
  return table.concat(t, "\n")
end

function T.suffix_from_the_link(ns)
  expectEq(ns.variantOf("|cff1eff00|Hitem:9000004:0:0:0:0:0:1203:0:60|h[Bracers of the Eagle]|h|r"), 1203)
  expectEq(ns.variantOf("item:9000004:0:0:0:0:0:0:0"), nil, "no suffix")
  expectEq(ns.variantOf(nil), nil)
end

function T.variant_line_in_the_tooltip(ns)
  local all = text(ns.tooltipLines(9000004, nil, "item:9000004:0:0:0:0:0:1203:0"))
  expect(all:find("This variant=", 1, true) and all:find("median", 1, true), all)
  local old = text(ns.tooltipLines(9000004, nil, "item:9000004:0:0:0:0:0:1204:0"))
  expect(old:find("4d old", 1, true), "an old variant price says how old: " .. old)
  local base = text(ns.tooltipLines(9000004))
  expect(not base:find("This variant", 1, true), "no link: the item's own lines only")
  local unknown = text(ns.tooltipLines(9000004, nil, "item:9000004:0:0:0:0:0:999:0"))
  expect(not unknown:find("This variant", 1, true), "a suffix without data: nothing invented")
end

return T

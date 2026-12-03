-- Batch D of the tab audit: a route without a name shows its zone once (TAB-GAMEB-008).
local T = {}

function T._data()
  return { v = 1, t = MOCK.time, markets = {},
    route = { map = 1446, name = "", zone = "Tanaris", yards = { 3000, 2000 }, loopYards = 2400, minutes = 4.2,
              stops = { { 40, 40, 3, "Thorium" }, { 60, 40, 2, "Thorium" } } } }
end

function T.unnamed_route_title_is_the_zone_once(ns)
  local p = CreateFrame("Frame", nil, UIParent)
  ns.buildRoutePage(p)
  ns.refreshRoutePage(p)
  local t = (p.name:GetText() or ""):gsub("|c%x%x%x%x%x%x%x%x", ""):gsub("|r", "")
  expectEq(t, "Tanaris", "not \"Tanaris · Tanaris\"")
  GoldIntelData.route.name = "Thorium loop"
  ns.refreshRoutePage(p)
  t = (p.name:GetText() or ""):gsub("|c%x%x%x%x%x%x%x%x", ""):gsub("|r", "")
  expectEq(t, "Thorium loop  ·  Tanaris", "a named route keeps its zone")
end

return T

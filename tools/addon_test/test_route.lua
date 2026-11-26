local T = {}

function T._data()
  return { v = 1, t = MOCK.time, markets = {},
    route = { map = 1438, name = "Peacebloom loop", zone = "Durotar", yards = { 3000, 2000 }, loopYards = 2400, minutes = 4.2,
              stops = { { 40, 40, 3, "Peacebloom" }, { 60, 40, 2, "Peacebloom, Silverleaf" }, { 60, 60, 1, "Silverleaf" } } } }
end

function T.start_picks_nearest_stop_and_sets_game_waypoint(ns)
  MOCK.pos = { map = 1438, x = 59, y = 58 }
  expect(ns.route.start(), "started")
  expectEq(ns.route.step, 3, "nearest stop")
  expect(MOCK.waypoint and MOCK.waypoint.m == 1438 and math.abs(MOCK.waypoint.x - 0.6) < 1e-9, "Blizzard waypoint set")
  expect(MOCK.supertrack, "super-tracked")
  expect(GoldIntelRouteTracker and GoldIntelRouteTracker:IsShown(), "tracker shown")
end

function T.distance_in_yards_and_arrival_moves_on(ns)
  MOCK.pos = { map = 1438, x = 40, y = 50 }
  ns.route.start()
  expectEq(ns.route.step, 1)
  advance(0.3)
  expectEq(math.floor(ns.route.dist + 0.5), 200, "10% of 2000 yd")
  expectEq(ns.route.unit, "yd")
  -- target is due north: bearing 0; facing west (pi/2) -> arrow turned -pi/2
  expect(math.abs(ns.route.bearing) < 1e-9, "north")
  MOCK.facing = math.pi / 2
  advance(0.3)
  expect(math.abs(GoldIntelRouteTracker.arrow._rotation + math.pi / 2) < 1e-9, "arrow relative to facing")
  MOCK.pos = { map = 1438, x = 40.5, y = 40.5 }                  -- within 35 yd of stop 1
  advance(0.3)
  expectEq(ns.route.step, 2, "arrived: next stop")
  expect(math.abs(MOCK.waypoint.x - 0.6) < 1e-9, "waypoint moved on")
end

function T.loop_wraps_and_stop_clears(ns)
  MOCK.pos = { map = 1438, x = 60, y = 61 }
  ns.route.start()
  ns.route.next()
  expectEq(ns.route.step, 1, "after the last stop comes the first")
  ns.route.stop()
  expect(MOCK.waypoint == nil and not ns.route.active, "cleared")
  expect(not GoldIntelRouteTracker:IsShown(), "tracker hidden")
end

function T.off_the_map_says_where_to_go(ns)
  MOCK.pos = { map = 1, x = 50, y = 50 }
  ns.route.start()
  expectEq(ns.route.step, 1, "no position: start at stop 1")
  advance(0.3)
  expect(GoldIntelRouteTracker.sub:GetText():find("Go to Durotar"), GoldIntelRouteTracker.sub:GetText())
end

function T.position_hidden_uses_the_games_waypoint_distance(ns)
  MOCK.pos = nil                                   -- the game won't give the addon your position here
  MOCK.navDist = 180
  ns.route.start()
  advance(0.3)
  expectEq(math.floor(ns.route.dist), 180, "distance from the game's waypoint")
  local sub = GoldIntelRouteTracker.sub:GetText()
  expect(sub:find("gold arrow") and not sub:find("Go to"), sub)
  expect(not GoldIntelRouteTracker.arrow:IsShown(), "no addon arrow without a position (the game's arrow shows)")
  MOCK.navDist = 20
  advance(0.3)
  expectEq(ns.route.step, 2, "arrived by the game's distance: next stop")
end

function T.town_map_inside_the_zone_still_tracks(ns)
  MOCK.pos = { map = 1454, x = 10, y = 10 }        -- a city map inside the zone
  MOCK.mapParents = { [1454] = 1438 }
  MOCK.convert = { from = 1454, to = 1438, x = 0.59, y = 0.58 }
  ns.route.start()
  expectEq(ns.route.step, 3, "nearest stop from the converted position")
  advance(0.3)
  expect(ns.route.here and ns.route.dist, "position known")
  expect(GoldIntelRouteTracker.sub:GetText():find("60, 60"), GoldIntelRouteTracker.sub:GetText())
  MOCK.mapParents, MOCK.convert = nil, nil
end

function T.zone_name_falls_back_to_the_map_name(ns)
  GoldIntelData.route.zone = ""
  MOCK.pos = { map = 1, x = 50, y = 50 }
  ns.route.start()
  advance(0.3)
  expect(GoldIntelRouteTracker.sub:GetText():find("Go to Map 1438"), GoldIntelRouteTracker.sub:GetText())
end

function T.map_watcher_draws_when_the_map_switches_to_the_route_zone(ns)
  WorldMapFrame:Show()
  MOCK.worldMapID = 1                                -- map opened on another zone
  ns.route.watch()
  expect(not (GoldIntelRouteOverlay and GoldIntelRouteOverlay:IsShown()), "not on this map")
  MOCK.worldMapID = 1438                             -- you switch to the route's zone
  ns.route.watch()
  expect(GoldIntelRouteOverlay:IsShown(), "drawn without any hook firing")
  SlashCmdList.GOLDINTEL("route diag")
  expect(contains(MOCK.printed, "Drawn: yes") and contains(MOCK.printed, "Layer:"), "diag")
  expect(GoldIntelRouteOverlay:GetFrameLevel() > WorldMapFrame.ScrollContainer.Child:GetFrameLevel(), "above the map's layers")
end

function T.mob_levels_from_target_and_mouseover(ns)
  MOCK.npcGUID, MOCK.npcName = "Creature-0-1-2-3-1036-0000", "Dragonmaw Grunt"
  MOCK.npcLevel = 26
  fire("PLAYER_TARGET_CHANGED")
  MOCK.npcLevel = 28
  fire("UPDATE_MOUSEOVER_UNIT")
  local e = GoldIntelDB.npcLevels[1036]
  expect(e and e.lo == 26 and e.hi == 28 and e.n == "Dragonmaw Grunt", "26-28 recorded")
  MOCK.npcLevel = -1
  fire("PLAYER_TARGET_CHANGED")
  expectEq(GoldIntelDB.npcLevels[1036].hi, 28, "'??' (too high to see) isn't a level")
  MOCK.npcHostile, MOCK.npcLevel = false, 5
  MOCK.npcGUID = "Creature-0-1-2-3-2000-0000"
  fire("PLAYER_TARGET_CHANGED")
  expect(GoldIntelDB.npcLevels[2000] == nil, "friendly NPCs aren't farm targets")
  MOCK.npcGUID, MOCK.npcHostile, MOCK.npcLevel = nil, nil, nil
end

function T.coins_per_kill_from_loot(ns)
  local g1, g2 = "Creature-0-1-2-3-1036-00A1", "Creature-0-1-2-3-1036-00A2"
  -- AoE loot of two corpses: coins from both (12c and 30c reported), linen from one
  MOCK.loot = { { money = true, sources = { g1, 12, g2, 30 } }, { itemID = 2589, sources = { g1, 2 } } }
  MOCK.money = 1000
  fire("LOOT_OPENED")
  MOCK.money = 1042
  fire("LOOT_CLOSED")
  local e = GoldIntelDB.drops["npc:1036"]
  expect(e and e.w == 2 and e.cw == 2 and e.c == 42, "2 kills, 42c")
  -- a corpse with no coins still counts as a kill for the average
  MOCK.loot = { { itemID = 2589, sources = { "Creature-0-1-2-3-1036-00A3", 1 } } }
  fire("LOOT_OPENED"); fire("LOOT_CLOSED")
  expect(e.cw == 3 and e.c == 42, "3 kills, still 42c")
  -- group split: you only got 10c of a 40c pile; the client gave no per-corpse amount
  MOCK.loot = { { money = true, sources = { "Creature-0-1-2-3-1036-00A4", 0 } } }
  MOCK.money = 2000
  fire("LOOT_OPENED")
  MOCK.money = 2010
  fire("LOOT_CLOSED")
  expect(e.cw == 4 and e.c == 52, "your share counted")
  -- reopening the same corpse doesn't count again
  MOCK.loot = { { money = true, sources = { "Creature-0-1-2-3-1036-00A4", 0 } } }
  fire("LOOT_OPENED"); MOCK.money = 2050; fire("LOOT_CLOSED")
  expect(e.cw == 4 and e.c == 52, "not double counted")
  local d = ns.data.drops("n", 1036, "horde")
  expect(d and d.coin == 13, "13c a kill on the tooltip data: " .. tostring(d and d.coin))
  MOCK.loot = nil
end

function T.world_map_overlay_draws_on_the_route_map_only(ns)
  ns.route.showMap()
  expectEq(MOCK.openedMap, 1438)
  local n = ns.route.drawMap()
  expectEq(n, 3, "three pins")
  expect(GoldIntelRouteOverlay:IsShown(), "overlay visible")
  local p = GoldIntelRouteOverlay._children and nil
  MOCK.worldMapID = 1411
  expectEq(ns.route.drawMap(), 0, "other map: nothing drawn")
  expect(not GoldIntelRouteOverlay:IsShown(), "hidden")
end

function T.route_tab_and_slash(ns)
  ns.toggleUI(4)
  SlashCmdList.GOLDINTEL("route")
  expect(ns.route.active, "/gi route starts it")
  SlashCmdList.GOLDINTEL("route stop")
  expect(not ns.route.active, "/gi route stop")
end

function T.no_route_no_crash(ns)
  GoldIntelData.route = nil
  expect(not ns.route.start(), "nothing to start")
  expect(contains(MOCK.printed, "No route yet"), "told how to get one")
  expectEq(ns.route.drawMap(), 0)
end

return T

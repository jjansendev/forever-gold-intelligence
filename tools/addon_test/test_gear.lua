-- Gear.lua: equipped items per slot (full link, random suffix kept) and talent points per tree.
local T = {}

local SWORD = "|cff1eff00|Hitem:15210:0:0:0:0:0:1017:0:0|h[Raider Shortsword of the Tiger]|h|r"

function T.records_gear_and_talents_on_login(ns)
  MOCK.equipped = { [16] = SWORD, [1] = "|cffffffff|Hitem:3892::::::::40|h[Embroidered Hat]|h|r" }
  MOCK.linkStats[SWORD] = { ITEM_MOD_STRENGTH_SHORT = 4, ITEM_MOD_AGILITY_SHORT = 3, ITEM_MOD_DAMAGE_PER_SECOND_SHORT = 9.5 }
  MOCK.talentTabs = { { name = "Arms", ranks = { 5, 3, 0 } }, { name = "Fury", ranks = { 2 } }, { name = "Protection", ranks = { 0 } } }
  fire("PLAYER_ENTERING_WORLD")
  advance(1)
  local c = ns.char()
  expect(c.gear and #c.gear.items == 2, "two equipped items")
  local bySlot = {}
  for _, it in ipairs(c.gear.items) do bySlot[it.s] = it end
  expectEq(bySlot[16].id, 15210, "item id from the link")
  expectEq(bySlot[16].link, SWORD, "full link kept (suffix 1017)")
  expectEq(bySlot[16].stats.ITEM_MOD_STRENGTH_SHORT, 4, "in-game stats for the exact link")
  expect(bySlot[1].stats == nil, "no stats reported -> none stored")
  expectEq(c.gear.level, 60)
  expectEq(#c.talents.tabs, 3)
  expectEq(c.talents.tabs[1].points, 8, "ranks summed")
  expectEq(c.talents.tabs[1].name, "Arms")
  expectEq(c.talents.tabs[2].points, 2)
  expectEq(c.talents.via, "GetTalentInfo")
end

function T.equipment_change_updates_gear(ns)
  fire("PLAYER_ENTERING_WORLD"); advance(1)
  expectEq(#ns.char().gear.items, 0, "nothing worn")
  MOCK.equipped = { [5] = "|Hitem:2470::::::::|h[Robe]|h" }
  fire("PLAYER_EQUIPMENT_CHANGED", 5, false); advance(1)
  expectEq(ns.char().gear.items[1].s, 5)
  MOCK.talentTabs = { { name = "A", ranks = { 1 } } }
  fire("CHARACTER_POINTS_CHANGED", -1); advance(1)
  expectEq(ns.char().talents.tabs[1].points, 1)
end

function T.missing_apis_record_nothing_and_never_error(ns)
  local a, b, c = GetInventoryItemLink, GetNumTalentTabs, C_Item.GetItemStats
  GetInventoryItemLink, GetNumTalentTabs, C_Item.GetItemStats = nil, nil, nil
  ns.char().gear, ns.char().talents = nil, nil
  fire("PLAYER_ENTERING_WORLD"); advance(1)
  expect(ns.char().gear == nil and ns.char().talents == nil, "no API -> no record")
  GetInventoryItemLink = function() error("boom") end
  GetNumTalentTabs = function() return 2 end
  GetTalentTabInfo = function() error("boom") end
  GetNumTalents = function() error("boom") end
  fire("PLAYER_ENTERING_WORLD"); advance(1)
  expectEq(#ns.char().gear.items, 0, "erroring API -> empty, no crash")
  expect(ns.char().talents.tabs[1].points == nil, "points unknown, not 0")
  GetInventoryItemLink, GetNumTalentTabs, C_Item.GetItemStats = a, b, c
end

return T

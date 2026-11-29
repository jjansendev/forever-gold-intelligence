-- INT: the app names characters "<name> <surname>" (importer: info.name + info.nameSuffix); the tabs
-- compare that with UnitName("player") / c.info.name (the first name only).
local T = {}
function T.real_file_character_never_matches()
  MOCK.faction, MOCK.player = "Alliance", "Jarragar"          -- the app's 'Jarragar Lodeglimmer'
  local ns = boot("/home/claude/bughunt/evidence/GoldIntelData.lua")
  local sec = GoldIntelData.ext.crafting
  print("  ext.crafting.chars[1].n =", sec.chars[1].n, " UnitName('player') =", UnitName("player"))
  print("  TabCraft myIndex =", tostring(ns.tabCraft.myIndex(sec)), "(expected 1)")
  local mine = 0
  for _, r in ipairs(GoldIntelData.ext.auctions.mine.rows) do if r.ch == ns.char().info.name then mine = mine + 1 end end
  print("  My auctions rows whose ch equals this character's info.name:", mine, "of", #GoldIntelData.ext.auctions.mine.rows)
  expect(ns.tabCraft.myIndex(sec) == nil)
end
return T

-- GB-035 (ADD-005): a linked / guild / NPC profession window is not saved as your recipes, and your
-- own window rebuilds its profession's saved set instead of only adding to it.
local T = {}

local function openWindow()
  fire("TRADE_SKILL_SHOW"); advance(0.5)
end

function T.linked_window_is_not_saved(ns)
  MOCK.openProfession = { professionName = "Tailoring" }
  MOCK.recipeInfo = { [201] = { name = "Their Robe", learned = true } }
  MOCK.recipeIDs = { 201 }
  C_TradeSkillUI.IsTradeSkillLinked = function() return true end
  openWindow()
  expect(ns.char().recipes[201] == nil, "a linked window's recipes are not mine")
  C_TradeSkillUI.IsTradeSkillLinked = function() return false end
  C_TradeSkillUI.IsTradeSkillGuild = function() return true end
  openWindow()
  expect(ns.char().recipes[201] == nil, "nor a guild view")
  C_TradeSkillUI.IsTradeSkillGuild = nil
  C_TradeSkillUI.IsNPCCrafting = function() error("not on this client") end
  openWindow()
  expect(ns.char().recipes[201], "my own window (an erroring check counts as 'not foreign') is saved")
  C_TradeSkillUI.IsTradeSkillLinked, C_TradeSkillUI.IsNPCCrafting = nil, nil
end

function T.own_window_rebuilds_the_profession(ns)
  MOCK.openProfession = { professionName = "Tailoring" }
  local c = ns.char()
  -- saved by an older version from someone's link: listed as not learned in my own window
  c.recipes[301] = { name = "Linked Robe", prof = "Tailoring", profFix = 2, reagents = {} }
  -- a Tailoring recipe my window no longer lists at all
  c.recipes[302] = { name = "Gone", prof = "Tailoring", profFix = 2, reagents = {} }
  -- another profession: untouched
  c.recipes[401] = { name = "Bar", prof = "Mining", profFix = 2, reagents = {} }
  MOCK.recipeInfo = { [101] = { name = "Bolt", learned = true }, [102] = { name = "Shirt", learned = true },
                      [301] = { name = "Linked Robe", learned = false }, [303] = { name = "Cap", learned = false } }
  MOCK.recipeIDs = { 101, 102, 301, 303 }
  openWindow()
  expect(c.recipes[101] and c.recipes[102], "learned ones saved")
  expect(c.recipes[301] == nil, "listed as not learned: removed")
  expect(c.recipes[302] == nil, "no longer listed by its own profession's window: removed")
  expect(c.recipes[401], "another profession's recipes stay")
end

function T.half_loaded_window_never_empties_the_saved_set(ns)
  MOCK.openProfession = { professionName = "Tailoring" }
  local c = ns.char()
  for i = 1, 10 do c.recipes[500 + i] = { name = "R" .. i, prof = "Tailoring", profFix = 2, reagents = {} } end
  MOCK.recipeInfo = { [501] = { name = "R1", learned = true } }
  MOCK.recipeIDs = { 501 }                                -- the list is still filling
  openWindow()
  local n = 0
  for id in pairs(c.recipes) do if id > 500 and id <= 510 then n = n + 1 end end
  expectEq(n, 10, "nothing removed from a list shorter than the saved set")
end

return T

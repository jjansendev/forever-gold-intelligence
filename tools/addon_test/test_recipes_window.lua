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

-- GB-035 remainder: a profession dropped entirely (gone from the skill lines the client reports) loses
-- its recipes, for this character only, once a complete read 60 s or more later confirms it
function T.dropped_profession_loses_its_recipes(ns)
  local c = ns.char()
  local T2 = C_TradeSkillUI
  local was = { ns.features.professions, ns.features.professionLines, T2.GetAllProfessionTradeSkillLines,
                T2.GetProfessionInfoBySkillLineID }
  ns.features.professions, ns.features.professionLines = false, true
  local lines = { [164] = "Blacksmithing", [186] = "Mining" }
  local failing = false
  T2.GetAllProfessionTradeSkillLines = function()
    if failing then error("not ready") end
    local l = {}; for sl in pairs(lines) do l[#l + 1] = sl end; return l
  end
  T2.GetProfessionInfoBySkillLineID = function(sl)
    return { professionName = lines[sl], skillLevel = 100, maxSkillLevel = 150 }
  end
  c.recipes[601] = { name = "Bolt", prof = "Blacksmithing", profFix = 2, reagents = {} }
  c.recipes[602] = { name = "Smelt", prof = "Mining", profFix = 2, reagents = {} }
  fire("SKILL_LINES_CHANGED")
  expect(c.professions.Blacksmithing and c.professions.Mining, "both read")
  lines[164] = nil                                        -- Blacksmithing unlearned
  fire("SKILL_LINES_CHANGED")
  expect(c.recipes[601], "one read is not enough")
  advance(61)
  failing = true                                          -- an incomplete read never confirms a drop
  fire("SKILL_LINES_CHANGED")
  expect(c.recipes[601], "an incomplete read says nothing")
  failing = false
  fire("SKILL_LINES_CHANGED")
  expect(c.recipes[601] == nil, "dropped: its recipes go")
  expect(c.recipes[602], "another profession's recipes stay")
  expect(type(c.profDropped) == "table" and c.profDropped.Blacksmithing, "the app is told")
  lines[164] = "Blacksmithing"                            -- learned again
  fire("SKILL_LINES_CHANGED")
  expect(c.profDropped.Blacksmithing == nil, "relearned: no longer dropped")
  ns.features.professions, ns.features.professionLines, T2.GetAllProfessionTradeSkillLines,
    T2.GetProfessionInfoBySkillLineID = was[1], was[2], was[3], was[4]
end

return T

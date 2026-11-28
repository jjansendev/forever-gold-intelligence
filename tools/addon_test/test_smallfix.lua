-- Small addon fixes: GI-070 (bags/bank), GI-073 (farming loot), GI-074 (event cost), GI-075 (names
-- callbacks), GI-102 (bags-full match), GI-103 (loot GUID log), GI-038 (docking / post helper).
local T = {}

function T._data()
  return { v = 1, t = MOCK.time, markets = { horde = { t = MOCK.time, items = {}, recipes = {} } },
           recipes = { horde = { [101] = "100,250,2589" } } }
end

function T.names_loaded_runs_every_callback(ns)
  ns.queueName(424242)                                     -- the client doesn't know it: stays pending
  local a, b = false, false
  ns.whenNamesLoaded(function() a = true end)
  ns.whenNamesLoaded(function() b = true end)
  advance(30)
  expect(a and b, "both callbacks ran (the first used to be dropped)")
end

function T.crafts_listen_to_your_casts_only(ns)
  -- the cast frame registered UNIT_SPELLCAST_SUCCEEDED for the player unit
  local c = ns.char()
  c.recipes = { [3922] = { name = "Bolt" } }
  fire("UNIT_SPELLCAST_SUCCEEDED", "player", "cast-1", 3922)
  fire("UNIT_SPELLCAST_SUCCEEDED", "party1", "cast-2", 3922)
  expectEq(#c.crafts, 1, "your cast counted, not the party member's")
  expect(MOCK.unitEvents and MOCK.unitEvents.UNIT_SPELLCAST_SUCCEEDED == "player", "RegisterUnitEvent(..., \"player\")")
end

function T.profession_panel_refresh_is_coalesced(ns)
  MOCK.recipeInfo = { [101] = { name = "Bolt", learned = true } }
  MOCK.recipeIDs = { 101 }
  local n = 0
  local orig = C_TradeSkillUI.GetRecipeInfo
  C_TradeSkillUI.GetRecipeInfo = function(id) n = n + 1; return orig(id) end
  fire("TRADE_SKILL_SHOW"); advance(0.5)
  n = 0
  for _ = 1, 20 do fire("TRADE_SKILL_LIST_UPDATE") end
  advance(1)
  -- one pass from the panel's single refresh + one from the recipe recorder (Collectors); it was 40+
  expectEq(n, 2, "20 updates in a burst: one refresh, one GetRecipeInfo pass")
end

function T.farming_counts_loot_windows_only(ns)
  MOCK.items[2589] = { name = "Linen Cloth", sell = 13 }
  MOCK.items[2996] = { name = "Bolt of Linen", sell = 40 }
  MOCK.bags[0] = { [1] = { itemID = 2589, stackCount = 2 } }
  ns.startSession()
  fire("LOOT_OPENED")
  MOCK.bags[0][1].stackCount = 5
  fire("LOOT_CLOSED")
  fire("BAG_UPDATE_DELAYED")                               -- auto-loot: the bags update just after
  expectEq(ns.session.items[2589], 3, "looted")
  advance(10)
  MOCK.bags[0][2] = { itemID = 2996, stackCount = 1 }      -- a craft (or a quest reward)
  fire("BAG_UPDATE_DELAYED")
  expect(ns.session.items[2996] == nil, "not loot")
  fire("LOOT_OPENED")
  MOCK.bags[0][1].stackCount = 6
  fire("BAG_UPDATE_DELAYED")
  expectEq(ns.session.items[2589], 4, "the next loot still counts (baseline moved past the craft)")
  ns.stopSession()
end

function T.bank_is_reread_while_open(ns)
  MOCK.items[2589] = { name = "Linen Cloth" }
  ns.features.bankTabs = false
  MOCK.bags[-1] = { [1] = { itemID = 2589, stackCount = 10 } }
  fire("BANKFRAME_OPENED"); advance(1)
  expectEq(ns.char().inventory.bank.items[2589], 10)
  MOCK.bags[-1][1].stackCount = 4                          -- withdrew 6
  fire("PLAYERBANKSLOTS_CHANGED", 1); advance(1)
  expectEq(ns.char().inventory.bank.items[2589], 4, "updated during the visit")
  fire("BANKFRAME_CLOSED")
  MOCK.bags[-1][1].stackCount = 1
  fire("PLAYERBANKSLOTS_CHANGED", 1); advance(1)
  expectEq(ns.char().inventory.bank.items[2589], 4, "not read with the bank closed")
end

function T.bag_range_includes_the_reagent_bag_where_the_client_has_one(ns)
  expectEq(ns.lastBag(), 4, "old layout: bags 0-4 (5 would be a bank bag)")
  NUM_TOTAL_EQUIPPED_BAG_SLOTS = 5
  expectEq(ns.lastBag(), 5, "Mainline: the reagent bag (5) too")
  MOCK.items[2589] = { name = "Linen Cloth" }
  MOCK.bags[5] = { [1] = { itemID = 2589, stackCount = 7 } }
  expectEq(ns.bagCounts()[2589], 7)
  NUM_TOTAL_EQUIPPED_BAG_SLOTS = nil
end

function T.bags_full_matches_the_games_message_only(ns)
  MOCK.inbox = { { sender = "Bob", subject = "x", hasItem = true, item = { name = "Silk", itemID = 4306, count = 5 } },
                 { sender = "Ann", subject = "y", hasItem = true, item = { name = "Silk", itemID = 4306, count = 5 } } }
  ns.mailCollect("all")
  fire("UI_ERROR_MESSAGE", 0, "Your mailbox is full of joy")      -- not the bags-full message
  expect(ns.mail.running, "an unrelated message with 'full' doesn't stop it")
  fire("UI_ERROR_MESSAGE", 0, ERR_INV_FULL)
  expect(not ns.mail.running, "the game's bags-full message does")
end

function T.loot_sources_are_logged_for_the_guid_check(ns)
  MOCK.loot = { { itemID = 2589, sources = { "Creature-0-1-1-1-299-0000AA", 1 } } }
  fire("LOOT_OPENED"); fire("LOOT_CLOSED")
  fire("LOOT_OPENED")                                       -- the same corpse again
  local log = GoldIntelDB.diagnostics.lootGuids
  expect(#log == 2 and log[1].first == true and log[2].first == false and log[1].guid == log[2].guid, "re-open seen as the same corpse")
end

function T.docking_picks_a_side_with_room(ns)
  ns.shell.build()
  AuctionHouseFrame.GetLeft = function() return 10 end
  AuctionHouseFrame.GetRight = function() return 810 end
  UIParent.GetWidth = function() return 1920 end
  fire("AUCTION_HOUSE_SHOW")
  expectEq(ns.shell.docked, "right", "1920 px: beside the AH on the right")
  fire("AUCTION_HOUSE_CLOSED")
  AuctionHouseFrame.GetLeft = function() return 750 end
  AuctionHouseFrame.GetRight = function() return 1550 end
  UIParent.GetWidth = function() return 1600 end
  fire("AUCTION_HOUSE_SHOW")
  expectEq(ns.shell.docked, "left", "no room on the right: the left")
  fire("AUCTION_HOUSE_CLOSED")
  AuctionHouseFrame.GetLeft = function() return 10 end
  AuctionHouseFrame.GetRight = function() return 810 end
  UIParent.GetWidth = function() return 1365 end       -- 16:9 at UI scale 1 (GI-038)
  fire("AUCTION_HOUSE_SHOW")
  expectEq(ns.shell.docked, "right", "16:9: docked on the right, scaled down to fit")
  expectEq(ns.shell.dockScale, 0.78, "(1365 - 810 - 8) / 700 = 0.781 -> 0.78")
  expect(not GoldIntelFrame:isLocked(), "docked, it can still be dragged")
  fire("AUCTION_HOUSE_CLOSED")
  expect(ns.shell.dockScale == nil, "your own size again after the AH")
  UIParent.GetWidth = function() return 1229 end       -- 16:10 at UI scale 1: 411 px, 0.58 < 0.75
  fire("AUCTION_HOUSE_SHOW")
  expect(not ns.shell.docked, "no room either side: not docked over the AH")
  expect(ns.shell.autoCompact and not GoldIntelFrame.nav:IsShown(), "compact for this visit")
  expect(not GoldIntelFrame:isLocked(), "and it can be dragged")
  GoldIntelFrame.compactBtn:Click()
  expect(GoldIntelFrame.nav:IsShown() and not GoldIntelDB.settings.ui.compact, "+ expands it without changing your setting")
  fire("AUCTION_HOUSE_CLOSED")
  expect(not ns.shell.autoCompact, "not compact after the AH")
end

function T.dragging_while_docked_keeps_your_own_position(ns)
  ns.shell.build()
  GoldIntelDB.settings.pos = { GoldIntelFrame = { "CENTER", "CENTER", 10, 20 } }
  fire("AUCTION_HOUSE_SHOW")
  expect(ns.shell.docked, "docked")
  local hd = GoldIntelFrame.header
  hd:GetScript("OnDragStart")(hd)
  GoldIntelFrame.GetPoint = function() return "TOPLEFT", UIParent, "TOPLEFT", 900, -100 end
  hd:GetScript("OnDragStop")(hd)
  expect(ns.shell.dockMoved, "moved while docked")
  local p = GoldIntelDB.settings.pos.GoldIntelFrame
  expect(p[1] == "CENTER" and p[3] == 10 and p[4] == 20, "the undocked position is kept")
  fire("AUCTION_HOUSE_CLOSED")
  expect(GoldIntelFrame._point[1] == "CENTER" and GoldIntelFrame._point[4] == 10, "back to it after the AH")
end

function T.profession_panel_goes_left_on_a_narrow_screen(ns)
  GoldIntelDB.settings.profPanel = true
  ProfessionsFrame = CreateFrame("Frame", "ProfessionsFrame")
  ProfessionsFrame.GetLeft = function() return 500 end
  ProfessionsFrame.GetRight = function() return 1150 end
  UIParent.GetWidth = function() return 1229 end
  fire("TRADE_SKILL_SHOW")
  advance(1)
  expectEq(GoldIntelProfPanel.side, "left", "no room on the right")
  expectEq(GoldIntelProfPanel._point[1], "TOPRIGHT")
  ProfessionsFrame = nil
end

function T.post_helper_sits_under_the_docked_window(ns)
  MOCK.items[2589] = { name = "Linen Cloth", sell = 13, stack = 20 }
  GoldIntelData.markets.horde.items[2589] = "120,110,40,130,"
  fire("AUCTION_HOUSE_SHOW")
  expectEq(ns.shell.docked, "right")
  ns.showPostHelper({}, 2589)
  local p = GoldIntelPostHelper._point
  expect(p[1] == "TOPLEFT" and p[2] == GoldIntelFrame and p[3] == "BOTTOMLEFT", "below the window, off its Post next bar")
end

return T

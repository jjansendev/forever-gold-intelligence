-- SavedVariables bounds (GI-039; P2-12) and the size report.
local T = {}

local function ack(ns, t)
  GoldIntelDB.savedAt = MOCK.time
  GoldIntelData = GoldIntelData or {}
  GoldIntelData.v, GoldIntelData.markets = 1, GoldIntelData.markets or {}
  GoldIntelData.ack = { [GoldIntelDB.accountKey] = t }
end

local function count(t) local n = 0; for _ in pairs(t or {}) do n = n + 1 end; return n end

-- probe P3: 5,000 saved deposit rows plus one post used to leave 5,001
function T.deposits_are_pruned_to_the_cap_at_load_and_stay_there(ns)
  GoldIntelDB.deposits = {}
  for i = 1, 5000 do GoldIntelDB.deposits[string.format("%d:1:2:horde", i)] = string.format("100,quote,%d", 1795000000 + i) end
  fire("ADDON_LOADED", "GoldIntel")
  expectEq(count(GoldIntelDB.deposits), 3000, "pruned to 3,000 at load")
  expect(GoldIntelDB.deposits["5000:1:2:horde"] and not GoldIntelDB.deposits["2000:1:2:horde"], "oldest went first")
  -- posts during the visit never take it over the cap
  MOCK.items[9] = { name = "Thing", stack = 20 }
  MOCK.bags[0] = { [1] = { itemID = 9, stackCount = 5, quality = 1 } }
  fire("AUCTION_HOUSE_SHOW")
  C_AuctionHouse.CalculateCommodityDeposit = function() return 30 end
  for i = 1, 50 do
    C_AuctionHouse.PostCommodity({ bag = 0, slot = 1, itemID = 9 }, 1 + i % 3, i, 100)
  end
  expect(count(GoldIntelDB.deposits) <= 3000, "still at most 3,000: " .. count(GoldIntelDB.deposits))
end

function T.items_are_a_cache_trimmed_only_after_the_app_has_them(ns)
  local now = MOCK.time
  GoldIntelDB.items = {
    [1] = { name = "Old, imported", t = now - 40 * 86400 },
    [2] = { name = "Old, not imported yet", t = now - 40 * 86400 + 10 },
    [3] = { name = "Recent, imported", t = now - 86400 * 2 },
    [4] = { name = "No time" },
  }
  ack(ns, now - 40 * 86400 + 5)                        -- the app has everything up to just after item 1
  local out = ns.applyBounds()
  expect(GoldIntelDB.items[1] == nil, "old and imported: gone (the game re-reads it on demand)")
  expect(GoldIntelDB.items[2] and GoldIntelDB.items[3] and GoldIntelDB.items[4], "never one the app hasn't seen")
  expectEq(out.items, 1)
  GoldIntelData.ack = nil
  GoldIntelDB.items[5] = { name = "Old", t = now - 90 * 86400 }
  ns.applyBounds()
  expect(GoldIntelDB.items[5], "no ack: nothing trimmed")
end

function T.npc_levels_cap_drops_only_imported(ns)
  ns.bounds.NPCS = 10
  GoldIntelDB.npcLevels = {}
  for i = 1, 15 do GoldIntelDB.npcLevels[i] = { lo = 10, hi = 12, t = MOCK.time - 1000 + i } end
  ack(ns, MOCK.time - 1000 + 3)                        -- only mobs 1..3 imported
  ns.applyBounds()
  expectEq(count(GoldIntelDB.npcLevels), 12, "the 3 imported ones go; unimported ones stay even over the cap")
  ack(ns, MOCK.time)
  ns.applyBounds()
  expectEq(count(GoldIntelDB.npcLevels), 10, "down to the cap once imported")
  expect(GoldIntelDB.npcLevels[15] and not GoldIntelDB.npcLevels[5], "oldest first")
end

function T.drops_stop_growing_at_the_cap_and_say_so(ns)
  ns.bounds.DROPS = 2
  GoldIntelDB.drops = { ["npc:1"] = { w = 3, items = {} }, ["npc:2"] = { w = 1, items = {} } }
  MOCK.loot = { { itemID = 2589, sources = { "Creature-0-1-1-1-3-0000000001", 1 } } }
  fire("LOOT_OPENED")
  expect(GoldIntelDB.drops["npc:3"] == nil, "no new source over the cap")
  expectEq(GoldIntelDB.account.capped.drops, 1, "counted, not silent")
  MOCK.loot = { { itemID = 2589, sources = { "Creature-0-1-1-1-1-0000000002", 1 } } }
  fire("LOOT_OPENED")
  expectEq(GoldIntelDB.drops["npc:1"].w, 4, "known sources keep counting")
  expect(ns.svSizeText():find("not kept because a cap was reached"), ns.svSizeText())
end

function T.sessions_cap_warns(ns)
  ns.bounds.SESSIONS = 3
  for i = 1, 5 do table.insert(GoldIntelDB.sessions, { id = "s" .. i, startT = i, endT = i + 1, items = {} }) end
  ns.capSessions()
  expectEq(#GoldIntelDB.sessions, 3)
  expectEq(GoldIntelDB.sessions[1].id, "s3", "oldest went")
  expect(contains(MOCK.printed, "farming session%(s%) dropped"), "warned in chat")
  expectEq(GoldIntelDB.account.capped.sessions, 2)
end

function T.size_is_reported_in_settings_and_slash(ns)
  GoldIntelDB.scans = { { entries = { string.rep("x", 200000) } } }
  local total, parts = ns.svSize()
  expect(total > 200000 and parts[1].k == "scans", "scans are the biggest part")
  ns.optionsPanel:GetScript("OnShow")(ns.optionsPanel)
  expect(tostring(ns.optionsPanel.size:GetText()):find("^Saved data: about"), tostring(ns.optionsPanel.size:GetText()))
  SlashCmdList.GOLDINTEL("size")
  expect(contains(MOCK.printed, "Saved data: about"), "/gi size")
end

-- GB-032 (GI-039 regression): the app writes the format-2 ack { t =, skip = { ids } }, not a number
function T.format2_ack_table_trims_items_and_npc_levels(ns)
  local now = MOCK.time
  ns.bounds.NPCS = 10
  GoldIntelDB.items = { [1] = { name = "Old, imported", t = now - 40 * 86400 }, [2] = { name = "Recent", t = now - 86400 } }
  GoldIntelDB.npcLevels = {}
  for i = 1, 15 do GoldIntelDB.npcLevels[i] = { lo = 1, hi = 2, t = now - 1000 + i } end
  ack(ns, { t = now - 100, skip = { 77 } })
  local out = ns.applyBounds()
  expect(GoldIntelDB.items[1] == nil and GoldIntelDB.items[2], "acked item older than 30 days went")
  expectEq(out.items, 1)
  expectEq(count(GoldIntelDB.npcLevels), 10, "npc levels trimmed to the cap")
  -- the savedAt guard still holds for the table form
  GoldIntelDB.items[3] = { name = "Old", t = now - 50 * 86400 }
  ack(ns, { t = now + 500 })
  GoldIntelDB.savedAt = now
  ns.applyBounds()
  expect(GoldIntelDB.items[3], "an ack newer than our last save is not trusted")
end

-- GB-084: positions over the 6,000 cap are counted and said, not dropped silently
function T.positions_cap_is_counted_and_warned(ns)
  GoldIntelDB.positions = {}
  for i = 1, 6000 do GoldIntelDB.positions["npc:" .. i .. ":1:1:1"] = { k = "npc", id = i, map = 1, x = 1, y = 1, t = MOCK.time } end
  ns.positionCount = nil
  MOCK.pos = { map = 1438, x = 40, y = 50 }
  MOCK.loot = { { itemID = 2589, sources = { "Creature-0-1-1-1-9001-0000000001", 1 } } }
  fire("LOOT_OPENED")
  MOCK.loot = { { itemID = 2589, sources = { "Creature-0-1-1-1-9002-0000000002", 1 } } }
  fire("LOOT_OPENED")
  expectEq(count(GoldIntelDB.positions), 6000, "no new position over the cap")
  expectEq(GoldIntelDB.account.capped.positions, 2, "both counted")
  local warned = 0
  for _, l in ipairs(MOCK.printed) do if tostring(l):find("Map positions are full") then warned = warned + 1 end end
  expectEq(warned, 1, "one chat note per visit")
  expect(ns.svSizeText():find("not kept because a cap was reached"), ns.svSizeText())
end

return T

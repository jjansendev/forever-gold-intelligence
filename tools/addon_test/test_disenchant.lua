-- Disenchant capture (Disenchant.lua): one cast -> one record with the targeted item and the materials of
-- the loot window that follows; a loot window opened again, a /reload, an unknown target, several quick
-- disenchants, the loot-message fallback, Disenchant found by name, and the prune after the app's ack.
local T = {}

local SWORD, CLOAK, DUST, ESSENCE, SHARD = 9001, 9002, 10940, 10939, 10978

local function setup()
  MOCK.items[SWORD] = { name = "Copper Sword", quality = 2, ilvl = 20, classID = 2, subclassID = 7 }
  MOCK.items[CLOAK] = { name = "Cloth Cloak", quality = 2, ilvl = 18, classID = 4, subclassID = 1 }
  MOCK.items[DUST] = { name = "Strange Dust" }
  MOCK.bags[0] = {
    [1] = { itemID = SWORD, stackCount = 1, hyperlink = "|cff1eff00|Hitem:" .. SWORD .. ":0:0:0:0:0:1019:0|h[Copper Sword]|h|r" },
    [2] = { itemID = CLOAK, stackCount = 1, hyperlink = "|cff1eff00|Hitem:" .. CLOAK .. "::::::::|h[Cloth Cloak]|h|r" },
  }
end

-- aim Disenchant, click the bag slot, the cast goes out and succeeds (the item leaves the bag)
local function disenchant(bag, slot, guid, spell, target)
  spell = spell or 13262
  local it = MOCK.bags[bag] and MOCK.bags[bag][slot]
  MOCK.spellTargeting = true
  C_Container.UseContainerItem(bag, slot)
  fire("UNIT_SPELLCAST_SENT", "player", target or (it and MOCK.items[it.itemID].name) or "", guid, spell)
  advance(3)
  fire("UNIT_SPELLCAST_SUCCEEDED", "player", guid, spell)
  if it then MOCK.bags[bag][slot] = nil end
end

local function lootWindow(items, src)
  MOCK.loot = {}
  for _, it in ipairs(items) do
    table.insert(MOCK.loot, { itemID = it[1], qty = it[2], sources = { src or "Item-0-0-0001", it[2] } })
  end
  fire("LOOT_OPENED")
end

local function records(ns) return ns.char().disenchants or {} end

function T.one_disenchant_one_record_with_item_and_mats(ns)
  setup()
  disenchant(0, 1, "Cast-1")
  lootWindow({ { DUST, 2 }, { ESSENCE, 1 } })
  fire("LOOT_CLOSED")
  local r = records(ns)
  expectEq(#r, 1, "one record")
  r = r[1]
  expectEq(r.id, SWORD, "the targeted item")
  expectEq(r.l, "item:" .. SWORD .. ":0:0:0:0:0:1019:0", "its item string (random suffix -> variant)")
  expectEq(r.q, 2, "quality from the game")
  expectEq(r.il, 20, "item level from the game")
  expectEq(r.m[DUST], 2, "2 dust")
  expectEq(r.m[ESSENCE], 1, "1 essence")
  expectEq(r.src, "loot", "read from the loot window")
  expect(r.o == nil, "closed with the loot window")
  expect(type(r.k) == "string" and r.k:find("^%d+%.1$"), "a record key: <time>.<n>")
  local d = GoldIntelDB.diagnostics.de
  expectEq(d.casts, 1, "noted for the in-client check")
  expectEq(d.target.use, 1, "item found by the bag-slot hook")
  expectEq(d.mats.loot, 1, "materials from the loot window")
end

function T.loot_window_opened_again_never_counts_twice(ns)
  setup()
  disenchant(0, 1, "Cast-1")
  lootWindow({ { DUST, 2 }, { ESSENCE, 1 } })
  fire("LOOT_CLOSED")                                      -- bags full: closed with the essence left behind
  lootWindow({ { ESSENCE, 1 } })                           -- the same item's loot again
  fire("LOOT_CLOSED")
  advance(30)
  lootWindow({ { ESSENCE, 1 } }, "Item-0-0-0001")          -- much later, still the same source
  fire("LOOT_CLOSED")
  local r = records(ns)
  expectEq(#r, 1, "still one record")
  expectEq(r[1].m[DUST], 2, "dust once")
  expectEq(r[1].m[ESSENCE], 1, "essence once")
end

function T.a_corpse_after_the_cast_is_not_a_disenchant(ns)
  setup()
  disenchant(0, 1, "Cast-1")
  lootWindow({ { 2589, 3 } }, "Creature-0-1-2-3-4-5")       -- a mob's loot, right after
  fire("LOOT_CLOSED")
  lootWindow({ { DUST, 1 } })                               -- then the disenchant's
  fire("LOOT_CLOSED")
  local r = records(ns)[1]
  expect(r.m[2589] == nil, "the corpse's linen isn't a material")
  expectEq(r.m[DUST], 1, "the disenchant's dust")
end

function T.reload_closes_open_records_and_never_duplicates(ns)
  setup()
  disenchant(0, 1, "Cast-1")                               -- /reload before the loot window was read
  expectEq(records(ns)[1].o, 1, "open while waiting for the loot")
  fire("ADDON_LOADED", "GoldIntel")                         -- (what a /reload runs again)
  ns.de.open, ns.de.byGuid = {}, {}
  local r = records(ns)
  expectEq(#r, 1, "kept, not duplicated")
  expect(r[1].o == nil and r[1].cut == 1, "closed and marked: the loot can't be read any more")
  lootWindow({ { DUST, 2 } })                               -- the old loot window after the reload: not counted
  fire("LOOT_CLOSED")
  expect(next(records(ns)[1].m) == nil, "no materials invented")
  expectEq(#records(ns), 1, "still one record")
end

function T.unknown_item_still_records_the_mats(ns)
  setup()
  -- no bag click reached the hook (e.g. a macro), and the cast's target name isn't in the bags
  fire("UNIT_SPELLCAST_SENT", "player", "Mystery Bracers", "Cast-9", 13262)
  advance(3)
  fire("UNIT_SPELLCAST_SUCCEEDED", "player", "Cast-9", 13262)
  lootWindow({ { SHARD, 1 } })
  fire("LOOT_CLOSED")
  local r = records(ns)
  expectEq(#r, 1, "recorded")
  expect(r[1].id == nil, "item unknown")
  expectEq(r[1].m[SHARD], 1, "the shard is kept")
  expectEq(GoldIntelDB.diagnostics.de.target.none, 1, "noted")
end

function T.target_name_found_in_bags_when_no_hook_saw_the_click(ns)
  setup()
  fire("UNIT_SPELLCAST_SENT", "player", "Cloth Cloak", "Cast-5", 13262)
  advance(3)
  fire("UNIT_SPELLCAST_SUCCEEDED", "player", "Cast-5", 13262)
  lootWindow({ { DUST, 1 } })
  fire("LOOT_CLOSED")
  expectEq(records(ns)[1].id, CLOAK, "from the cast's target name")
  expectEq(GoldIntelDB.diagnostics.de.target.sent, 1, "noted")
end

function T.several_quick_disenchants_each_get_their_own(ns)
  setup()
  disenchant(0, 1, "Cast-1")
  lootWindow({ { DUST, 2 } })
  fire("LOOT_CLOSED")
  disenchant(0, 2, "Cast-2")
  lootWindow({ { DUST, 1 }, { ESSENCE, 2 } }, "Item-0-0-0002")
  fire("LOOT_CLOSED")
  local r = records(ns)
  expectEq(#r, 2, "two records")
  expectEq(r[1].id, SWORD, "first: the sword")
  expectEq(r[2].id, CLOAK, "second: the cloak")
  expectEq(r[1].m[DUST], 2, "the sword's dust")
  expect(r[1].m[ESSENCE] == nil, "the cloak's essence not on the sword")
  expectEq(r[2].m[DUST], 1, "the cloak's dust")
  expectEq(r[2].m[ESSENCE], 2, "the cloak's essence")
  expect(r[1].k ~= r[2].k, "distinct keys")
end

function T.loot_messages_when_no_loot_window_comes(ns)
  setup()
  disenchant(0, 1, "Cast-1")
  fire("CHAT_MSG_LOOT", "You receive loot: |cffffffff|Hitem:" .. DUST .. "::::::::|h[Strange Dust]|h|rx2.")
  fire("CHAT_MSG_LOOT", "You receive loot: |cff1eff00|Hitem:" .. ESSENCE .. "::::::::|h[Greater Magic Essence]|h|r.")
  fire("CHAT_MSG_LOOT", "Someone receives loot: |cffffffff|Hitem:" .. DUST .. "::::::::|h[Strange Dust]|h|rx5.")
  advance(7)                                                -- no loot window: the record closes
  fire("CHAT_MSG_LOOT", "You receive loot: |cffffffff|Hitem:" .. DUST .. "::::::::|h[Strange Dust]|h|rx9.")
  local r = records(ns)[1]
  expectEq(r.src, "chat", "from the loot messages")
  expectEq(r.m[DUST], 2, "your 2 dust (not another player's, not after it closed)")
  expectEq(r.m[ESSENCE], 1, "your essence")
  expect(r.o == nil, "closed")
end

function T.loot_window_replaces_the_messages_never_adds(ns)
  setup()
  disenchant(0, 1, "Cast-1")
  fire("CHAT_MSG_LOOT", "You receive loot: |cffffffff|Hitem:" .. DUST .. "::::::::|h[Strange Dust]|h|rx2.")
  lootWindow({ { DUST, 2 } })
  fire("CHAT_MSG_LOOT", "You receive loot: |cffffffff|Hitem:" .. DUST .. "::::::::|h[Strange Dust]|h|rx2.")
  fire("LOOT_CLOSED")
  local r = records(ns)[1]
  expectEq(r.m[DUST], 2, "2, not 4 or 6")
  expectEq(r.src, "loot", "the loot window wins")
end

function T.disenchant_found_by_name_when_the_id_differs(ns)
  setup()
  C_Spell = { GetSpellInfo = function(id)
    if id == 13262 or id == 99999 then return { name = "Disenchant" } end
    return { name = "Fireball" }
  end }
  disenchant(0, 1, "Cast-1", 99999)
  disenchant(0, 2, "Cast-2", 133)                           -- another spell: not a disenchant
  lootWindow({ { DUST, 1 } })
  fire("LOOT_CLOSED")
  C_Spell = nil
  local r = records(ns)
  expectEq(#r, 1, "only the disenchant")
  expectEq(r[1].id, SWORD, "its item")
  expectEq(GoldIntelDB.diagnostics.de.ids["99999"], "name", "the id noted for the in-client check")
end

function T.other_units_casts_are_ignored(ns)
  setup()
  fire("UNIT_SPELLCAST_SUCCEEDED", "party1", "Cast-1", 13262)
  expectEq(#records(ns), 0, "not yours")
end

function T.imported_records_are_pruned_after_the_ack(ns)
  setup()
  local db = GoldIntelDB
  disenchant(0, 1, "Cast-1")
  lootWindow({ { DUST, 2 } })
  fire("LOOT_CLOSED")
  local t1 = records(ns)[1].t
  advance(100)
  disenchant(0, 2, "Cast-2")
  lootWindow({ { DUST, 1 } }, "Item-0-0-0002")
  fire("LOOT_CLOSED")
  db.savedAt = t1 + 50
  GoldIntelData = { v = 2, t = 0, markets = {}, ack = { [db.accountKey] = { t = t1 + 50 } } }
  ns.pruneImported()
  local r = records(ns)
  expectEq(#r, 1, "the imported one went")
  expectEq(r[1].id, CLOAK, "the newer one stays until the app has it")
end

return T

-- Gear.lua item stats cache: weapon/armour links from AH scans, bags and gear -> GetItemStats, a few per
-- frame, kept per variant (suffix / bonus ids) with an LRU cap. All ids and stats are synthetic.
local T = {}

local function drain(n)
  local steps = 0
  while ns_ref.itemStatsPending() > 0 and steps < (n or 100) do
    ns_ref.itemStatsStep(50); advance(4); steps = steps + 1
  end
  return steps
end

local function gearItem(id, extra)
  local e = { name = "Gear " .. id, classID = 4, subclassID = 2, equipLoc = "INVTYPE_WRIST", quality = 1, req = 12, ilvl = 17 }
  for k, v in pairs(extra or {}) do e[k] = v end
  MOCK.items[id] = e
  return e
end

function T.key_keeps_suffix_and_bonus_ids_and_drops_the_rest(ns)
  expectEq(ns.itemStatKey("|cff1eff00|Hitem:15210:1897:0:0:0:0:1017:0:60:0:0:0:2:12718:42|h[x]|h|r"), "15210:1017:42.12718")
  expectEq(ns.itemStatKey("item:15210:0:0:0:0:0:1017:99:12:0:0:0:2:42:12718"), "15210:1017:42.12718", "unique/level/order ignored")
  expectEq(ns.itemStatKey("item:2825::::::-19:1234:40"), "2825:-19.1234:", "negative suffix keeps its factor")
  expectEq(ns.itemStatKey("item:3892::::::::40"), "3892::")
  expectEq(ns.itemStatKey("item:4566:0:0:0:0:0:0:0:60:0:0:0:1:12919"), "4566::12919")
  expect(ns.itemStatKey("Linen Cloth") == nil and ns.itemStatKey(nil) == nil, "not a link")
end

function T.full_scan_queues_distinct_gear_and_reads_50_per_frame(ns)
  ns_ref = ns
  MOCK.statsByString = {}
  MOCK.replicate = {}
  for i = 1, 120 do
    local id = 5000 + i
    gearItem(id)
    MOCK.statsByString["item:" .. id] = { ITEM_MOD_STAMINA_SHORT = i % 7 + 1, RESISTANCE0_NAME = 20 }
    -- every gear item listed twice: read once
    MOCK.replicate[#MOCK.replicate + 1] = { itemID = id, name = "Gear " .. id, count = 1, buyout = 100 * i, owner = "X" }
    MOCK.replicate[#MOCK.replicate + 1] = { itemID = id, name = "Gear " .. id, count = 1, buyout = 120 * i, owner = "Y" }
  end
  MOCK.items[2589] = { name = "Linen Cloth", sell = 13, classID = 7 }
  MOCK.replicate[#MOCK.replicate + 1] = { itemID = 2589, name = "Linen Cloth", count = 20, buyout = 2000, owner = "Z" }
  fire("AUCTION_HOUSE_SHOW")
  GoldIntelDB.settings.autoScan = false
  press(ns.startScan); fire("REPLICATE_ITEM_LIST_UPDATE"); advance(5)
  expect(GoldIntelDB.scans[#GoldIntelDB.scans].status == "complete", "scan complete")
  expectEq(ns.itemStatsPending(), 120, "distinct gear queued, cloth not")
  MOCK.statsCalls = 0
  expectEq(ns.itemStatsStep(50), 50, "one frame's worth")
  expectEq(MOCK.statsCalls, 50, "50 GetItemStats calls in that frame")
  expectEq(ns.itemStatsPending(), 70)
  ns.itemStatsStep(50); ns.itemStatsStep(50)
  expectEq(ns.itemStatsPending(), 0)
  local e = GoldIntelDB.itemStats["5003::"]
  expect(e and ns.itemStatValue(e, "ITEM_MOD_STAMINA_SHORT") == 4, "stats stored for the variant key")
  expectEq(e.s.STA, 4, "saved under its short code (format 3)")
  expectEq(e.a, 20, "armour from RESISTANCE0_NAME")
  expectEq(e.e, "INVTYPE_WRIST"); expectEq(e.c, 4); expectEq(e.sc, 2); expectEq(e.r, 12)
  expect(GoldIntelDB.itemStats["2589::"] == nil, "trade goods not read")
  -- a second scan of the same items doesn't read them again (fresh), only marks them seen
  MOCK.statsCalls = 0
  advance(16 * 60)
  press(ns.startScan); fire("REPLICATE_ITEM_LIST_UPDATE"); advance(5)
  ns.itemStatsStep(50)
  expectEq(MOCK.statsCalls, 0, "cached -> not read again")
end

function T.uncached_items_are_retried_then_given_up(ns)
  ns_ref = ns
  MOCK.statsByString = { ["item:7001"] = { ITEM_MOD_AGILITY_SHORT = 3 } }
  gearItem(7001, { uncached = true })
  gearItem(7002, { uncached = true })
  ns.noteItemLink("item:7001"); ns.noteItemLink("item:7002")
  ns.itemStatsStep(50)
  expectEq(ns.itemStatsPending(), 2, "both waiting for item data")
  MOCK.items[7001].uncached = nil                -- the client loaded this one
  drain()
  expect(ns.itemStatValue(GoldIntelDB.itemStats["7001::"], "ITEM_MOD_AGILITY_SHORT") == 3, "read once loaded")
  expect(GoldIntelDB.itemStats["7002::"] == nil, "never loaded -> given up, nothing stored")
  expectEq(ns.itemStats.gaveUp, 1)
end

function T.bag_links_with_bonus_ids_and_tooltip_damage(ns)
  ns_ref = ns
  local link = "|cff1eff00|Hitem:4566:0:0:0:0:0:0:0:60:0:0:0:1:12919|h[Sword of the Bear]|h|r"
  gearItem(4566, { classID = 2, subclassID = 7, equipLoc = "INVTYPE_WEAPON", quality = 2 })
  MOCK.linkStats[link] = { ITEM_MOD_STRENGTH_SHORT = 5, ITEM_MOD_STAMINA_SHORT = 5, ITEM_MOD_DAMAGE_PER_SECOND_SHORT = 12.5 }
  C_TooltipInfo = { GetHyperlink = function(l)
    if l:find("4566") then return { lines = { { leftText = "Sword of the Bear" }, { leftText = "20 - 45 Damage", rightText = "Speed 2,60" } } } end
    return { lines = { { leftText = "Cap" }, { leftText = "77 Armor" } } }
  end }
  ARMOR_TEMPLATE = "%s Armor"
  gearItem(4567, { equipLoc = "INVTYPE_HEAD" })
  MOCK.statsByString = { ["item:4567::::::::60"] = { ITEM_MOD_INTELLECT_SHORT = 2 } }
  MOCK.bags[0] = { [1] = { itemID = 4566, stackCount = 1, hyperlink = link },
                   [2] = { itemID = 4567, stackCount = 1, hyperlink = "|cffffffff|Hitem:4567::::::::60|h[Cap]|h|r" } }
  ns.bagCounts()
  drain()
  local e = GoldIntelDB.itemStats["4566::12919"]
  expect(e, "bag item cached under its bonus-id variant")
  expectEq(ns.itemStatValue(e, "ITEM_MOD_STRENGTH_SHORT"), 5)
  expectEq(e.d[1], 20); expectEq(e.d[2], 45); expectEq(e.sp, 2.6, "speed from the tooltip line")
  expectEq(GoldIntelDB.itemStats["4567::"].a, 77, "armour from the tooltip when GetItemStats has none")
  C_TooltipInfo, ARMOR_TEMPLATE = nil, nil
end

function T.cap_keeps_the_most_recently_seen(ns)
  ns_ref = ns
  GoldIntelDB.itemStats = {}
  for i = 1, 8 do GoldIntelDB.itemStats[i .. "::"] = { t = 100, u = 1000 + i, s = {} } end
  ns.itemStatsCap = 5
  expectEq(ns.pruneItemStats(), 3)
  local n = 0
  for _ in pairs(GoldIntelDB.itemStats) do n = n + 1 end
  expectEq(n, 5)
  expect(GoldIntelDB.itemStats["1::"] == nil and GoldIntelDB.itemStats["8::"] and GoldIntelDB.itemStats["4::"], "oldest evicted")
  -- pruning also runs by itself once the queue drains
  gearItem(9001); gearItem(9002)
  MOCK.statsByString = { ["item:9001"] = { ITEM_MOD_SPIRIT_SHORT = 1 }, ["item:9002"] = { ITEM_MOD_SPIRIT_SHORT = 2 } }
  ns.noteItemLink("item:9001"); ns.noteItemLink("item:9002")
  drain()
  n = 0
  for _ in pairs(GoldIntelDB.itemStats) do n = n + 1 end
  expectEq(n, 5, "still at the cap")
  expect(GoldIntelDB.itemStats["9002::"], "newest kept")
  ns.itemStatsCap = 20000
end

function T.gear_and_missing_apis(ns)
  ns_ref = ns
  local link = "|cff1eff00|Hitem:15210:0:0:0:0:0:1017:0:0|h[Raider Shortsword of the Tiger]|h|r"
  gearItem(15210, { classID = 2, equipLoc = "INVTYPE_WEAPON" })
  MOCK.equipped = { [16] = link }
  MOCK.linkStats[link] = { ITEM_MOD_STRENGTH_SHORT = 4 }
  fire("PLAYER_EQUIPMENT_CHANGED", 16, false); advance(1)
  expectEq(ns.char().gear.items[1].stats.ITEM_MOD_STRENGTH_SHORT, 4, "worn stats still kept per slot")
  drain()
  expectEq(ns.itemStatValue(GoldIntelDB.itemStats["15210:1017:"], "ITEM_MOD_STRENGTH_SHORT"), 4, "and cached by variant")
  -- no GetItemStats on this client: nothing stored, nothing breaks
  local a, b = C_Item.GetItemStats, GetItemStats
  C_Item.GetItemStats, GetItemStats = nil, nil
  gearItem(15211)
  ns.noteItemLink("item:15211")
  drain()
  expect(GoldIntelDB.itemStats["15211::"] == nil, "no API -> no entry")
  C_Item.GetItemStats, GetItemStats = a, b
  -- a link that isn't an item, a secret or nil: ignored
  ns.noteItemLink(nil); ns.noteItemLink(""); ns.noteItemLink("|Hspell:133|h")
  expectEq(ns.itemStatsPending(), 0)
end

return T

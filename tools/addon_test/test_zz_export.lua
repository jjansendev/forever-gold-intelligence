-- Plays through every feature, then writes GoldIntelDB the way WoW does (EXPORT_PATH) so the
-- Python test can import it with the real importer.
local T = {}

function T._data()
  return { v = 1, t = MOCK.time, markets = { horde = { t = MOCK.time, items = { [2589] = "120,110,40,130,B" }, deals = {} } },
           route = { map = 1411, name = "R", zone = "Durotar", yards = { 3000, 2000 }, stops = { { 40, 40, 2, "Herb" }, { 60, 60, 1, "Herb" } } } }
end

function T.full_session_export(ns)
  MOCK.items[2589] = { name = "Linen Cloth", sell = 13, quality = 1 }
  MOCK.items[2772] = { name = "Iron Ore", sell = 50, quality = 1 }
  ns.catalogItem(2589); ns.catalogItem(2772)
  -- full scan with own + others' listings
  MOCK.replicate = {
    { itemID = 2589, name = "Linen Cloth", count = 20, buyout = 2000, owner = "Rival" },
    { itemID = 2589, name = "Linen Cloth", count = 5, buyout = 600, owner = "Tester" },
  }
  GoldIntelDB.settings.autoScan = false
  fire("AUCTION_HOUSE_SHOW")
  press(ns.startScan); fire("REPLICATE_ITEM_LIST_UPDATE"); advance(3)
  -- searches (commodity + item) then close: partial scan
  MOCK.commodity[2772] = { { unitPrice = 95, quantity = 10 }, { unitPrice = 100.5, quantity = 3 } }
  fire("COMMODITY_SEARCH_RESULTS_UPDATED", 2772)
  MOCK.itemResults[2589] = { { buyoutAmount = 3333, quantity = 7 } }
  fire("ITEM_SEARCH_RESULTS_UPDATED", { itemID = 2589 })
  fire("AUCTION_HOUSE_CLOSED")
  -- mail
  MOCK.inbox = {
    { sender = "Horde Auction House", subject = "Auction successful: Linen Cloth", money = 1900, daysLeft = 29.5,
      invoice = { type = "seller", itemName = "Linen Cloth", buyer = "Bob", bid = 2000, buyout = 2000, deposit = 30, cut = 100, count = 20 } },
    { sender = "Horde Auction House", subject = "Auction expired: Iron Ore", daysLeft = 29.123456, hasItem = true,
      item = { name = "Iron Ore", itemID = 2772, count = 3 } },
  }
  ns.scanMailbox()
  -- farming session, money, positions, windows moved, route, options
  ns.startSession(); MOCK.money = MOCK.money + 12345; fire("PLAYER_MONEY"); advance(65); ns.stopSession()
  MOCK.pos = { map = 1411, x = 41.234567, y = 39.87654 }
  GoldIntelDB.positions = GoldIntelDB.positions or {}
  GoldIntelDB.settings.pos = { GoldIntelFrame = { "TOPLEFT", "TOPLEFT", 512.33333333, -230.75 } }
  GoldIntelDB.settings.minimap.angle = 123.456789
  ns.route.start(); advance(1); ns.route.stop()
  ns.toggleUI(1); ns.toggleUI(3)
  -- gear and talents (Gear.lua)
  MOCK.equipped = { [16] = "|cff1eff00|Hitem:15210:0:0:0:0:0:1017:0:0|h[Raider Shortsword of the Tiger]|h|r" }
  MOCK.linkStats[MOCK.equipped[16]] = { ITEM_MOD_STRENGTH_SHORT = 4 }
  MOCK.talentTabs = { { name = "Arcane", ranks = { 2 } }, { name = "Fire", ranks = { 5, 5 } }, { name = "Frost", ranks = { 0 } } }
  fire("PLAYER_EQUIPMENT_CHANGED", 16, false); fire("CHARACTER_POINTS_CHANGED", -1); advance(1)
  -- the item stats cache reads the worn sword (one frame's worth; export format 3 short codes)
  MOCK.items[15210] = MOCK.items[15210] or { name = "Raider Shortsword", classID = 2, subclassID = 7,
                                             equipLoc = "INVTYPE_WEAPON", quality = 2, req = 20, ilvl = 25 }
  ns.itemStatsStep(50)
  fire("PLAYER_LOGOUT")
  if EXPORT_PATH then
    local f = assert(io.open(EXPORT_PATH, "w"))
    f:write(serializeSV("GoldIntelDB", GoldIntelDB))
    f:write(serializeSV("GoldIntelCharDB", GoldIntelCharDB or {}))
    f:close()
  end
end

return T

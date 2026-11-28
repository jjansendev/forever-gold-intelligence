-- Existing behaviour the new features build on.
local T = {}

function T.login_creates_character(ns)
  local c = ns.char()
  expect(c and c.info.name == "Tester", "character recorded")
  expectEq(c.info.faction, "horde")
end

function T.full_scan_records_rows(ns)
  MOCK.items[2589] = { name = "Linen Cloth", sell = 13 }
  MOCK.replicate = {
    { itemID = 2589, name = "Linen Cloth", count = 20, buyout = 2000, owner = "Someone" },
    { itemID = 2589, name = "Linen Cloth", count = 5, buyout = 600, owner = "Tester" },
  }
  fire("AUCTION_HOUSE_SHOW")
  GoldIntelDB.settings.autoScan = false
  press(ns.startScan)
  fire("REPLICATE_ITEM_LIST_UPDATE")
  advance(5)
  local sc = GoldIntelDB.scans[#GoldIntelDB.scans]
  expect(sc and sc.status == "complete", "scan complete")
  expectEq(#sc.entries, 2, "rows")
end

return T

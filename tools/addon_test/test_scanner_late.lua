-- Gold Intel no longer runs a full scan (2026-12-13, "Auctionator only"): what used to be tested here (a late
-- ReplicateItems answer after a timeout, GB-083) can no longer happen. What is tested instead: an answer to someone
-- else's full scan (another addon's ReplicateItems) is never read or stored, and the house is still detected.
local T = {}

function T.another_addons_scan_answer_is_not_read(ns)
  MOCK.items[2589] = { name = "Linen Cloth", sell = 13 }
  MOCK.replicate = { { itemID = 2589, name = "Linen Cloth", count = 20, buyout = 2000, owner = "Someone" } }
  fire("AUCTION_HOUSE_SHOW")
  local before = #GoldIntelDB.scans
  fire("REPLICATE_ITEM_LIST_UPDATE"); advance(5)
  expectEq(#GoldIntelDB.scans, before, "nothing stored")
  expectEq(ns.scan.state, "idle", "no scan state")
  fire("AUCTION_HOUSE_CLOSED")
  expectEq(#GoldIntelDB.scans, before, "nothing stored on close either")
end

function T.the_house_is_still_detected(ns)
  MOCK.subzone = "Gadgetzan"
  fire("AUCTION_HOUSE_SHOW")
  expect(ns.scan.ahOpen and ns.scan.house and ns.scan.house.neutral, "neutral house at Gadgetzan")
  MOCK.subzone = ""
  fire("AUCTION_HOUSE_CLOSED")
  expect(not ns.scan.ahOpen, "closed")
end

return T

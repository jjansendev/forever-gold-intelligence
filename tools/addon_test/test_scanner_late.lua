-- GB-083 (ADD-008, repro t07 b): a ReplicateItems answer after the 90 s timeout records the server
-- throttle and, within a few minutes at the same open AH, is read as the scan that timed out.
local T = {}

local function start(ns)
  MOCK.items[2589] = { name = "Linen Cloth", sell = 13 }
  MOCK.replicate = { { itemID = 2589, name = "Linen Cloth", count = 20, buyout = 400, owner = "Bob" } }
  fire("AUCTION_HOUSE_SHOW")
  GoldIntelDB.settings.autoScan = false
  GoldIntelDB.account.lastReplicateT = nil
  press(ns.startScan)
  advance(95)
  expectEq(ns.scan.state, "failed", "timed out")
end

function T.late_answer_is_read_and_replaces_the_empty_failed_record(ns)
  start(ns)
  local before = #GoldIntelDB.scans
  fire("REPLICATE_ITEM_LIST_UPDATE")
  advance(5)
  expect(ns.scanCooldown() > 0, "the throttle the server used is recorded")
  local sc = GoldIntelDB.scans[#GoldIntelDB.scans]
  expectEq(sc.status, "complete", "the late answer became the scan")
  expectEq(#sc.entries, 1)
  expect(sc.late, "marked late")
  expectEq(#GoldIntelDB.scans, before, "the empty failed record was replaced, not kept beside it")
end

function T.too_late_answer_only_records_the_throttle(ns)
  start(ns)
  local before = #GoldIntelDB.scans
  advance(6 * 60)
  fire("REPLICATE_ITEM_LIST_UPDATE")
  advance(5)
  expect(ns.scanCooldown() > 0, "throttle recorded")
  expectEq(#GoldIntelDB.scans, before, "no scan read from an answer that is too late")
  expectEq(ns.scan.state, "failed")
end

function T.answer_after_a_complete_scan_does_not_extend_the_cooldown(ns)
  MOCK.items[2589] = { name = "Linen Cloth", sell = 13 }
  MOCK.replicate = { { itemID = 2589, name = "Linen Cloth", count = 20, buyout = 400, owner = "Bob" } }
  fire("AUCTION_HOUSE_SHOW")
  GoldIntelDB.settings.autoScan = false
  press(ns.startScan)
  fire("REPLICATE_ITEM_LIST_UPDATE"); advance(5)
  local t = GoldIntelDB.account.lastReplicateT
  advance(60)
  fire("REPLICATE_ITEM_LIST_UPDATE"); advance(1)
  expectEq(GoldIntelDB.account.lastReplicateT, t, "unchanged")
end

return T

-- Existing behaviour the new features build on.
local T = {}

function T.login_creates_character(ns)
  local c = ns.char()
  expect(c and c.info.name == "Tester", "character recorded")
  expectEq(c.info.faction, "horde")
end

function T.no_full_scan_is_ever_requested(ns)
  -- "Auctionator only" (2026-12-13): opening, using and closing the AH never asks for a full scan
  MOCK.items[2589] = { name = "Linen Cloth", sell = 13 }
  fire("AUCTION_HOUSE_SHOW")
  advance(20 * 60)
  fire("REPLICATE_ITEM_LIST_UPDATE")              -- another addon's scan answer: not read, not stored
  fire("AUCTION_HOUSE_CLOSED")
  for _, c in ipairs(MOCK.calls) do expect(c ~= "ReplicateItems", "no ReplicateItems call") end
  for _, sc in ipairs(GoldIntelDB.scans) do expect(sc.mode ~= "replicate", "no full scan stored") end
  expect(ns.startScan == nil and ns.scanCooldown == nil, "no full-scan entry point left")
end

return T

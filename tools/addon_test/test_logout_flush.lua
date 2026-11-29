-- GB-033 (ADD-006, repro t08_search_flush_logout): searches made at the AH and the rows read so far of
-- a running full scan are in the save written at logout / reload, even without AUCTION_HOUSE_CLOSED.
local T = {}

function T.searches_at_the_ah_are_saved_at_logout(ns)
  MOCK.items[2589] = { name = "Linen Cloth", sell = 13, stack = 20 }
  fire("AUCTION_HOUSE_SHOW")
  press(function() ns.ah.search(2589) end)
  MOCK.commodity[2589] = { { unitPrice = 90, quantity = 40 }, { unitPrice = 105, quantity = 50 } }
  fire("COMMODITY_SEARCH_RESULTS_UPDATED", 2589)
  fire("PLAYER_LOGOUT")
  local n = 0
  for _, sc in ipairs(GoldIntelDB.scans) do if sc.mode == "search" then n = n + 1 end end
  expectEq(n, 1, "the visit's search is in the save")
  expect(GoldIntelDB.savedAt and GoldIntelDB.savedAt >= GoldIntelDB.scans[#GoldIntelDB.scans].tEnd, "stamped after it")
  fire("AUCTION_HOUSE_CLOSED")
  n = 0
  for _, sc in ipairs(GoldIntelDB.scans) do if sc.mode == "search" then n = n + 1 end end
  expectEq(n, 1, "not stored twice when the AH closes after all")
end

function T.running_full_scan_is_kept_as_partial_at_logout(ns)
  MOCK.items[2589] = { name = "Linen Cloth", sell = 13 }
  MOCK.replicate = {}
  for i = 1, 30 do MOCK.replicate[i] = { itemID = 2589, name = "Linen Cloth", count = i, buyout = 100 * i, owner = "Bob" } end
  fire("AUCTION_HOUSE_SHOW")
  GoldIntelDB.settings.autoScan = false
  GoldIntelDB.settings.scanBatch = 10
  press(ns.startScan)
  fire("REPLICATE_ITEM_LIST_UPDATE")                        -- reads the first batch of 10, the rest next frames
  expectEq(ns.scan.state, "receiving")
  fire("PLAYER_LOGOUT")
  local sc = GoldIntelDB.scans[#GoldIntelDB.scans]
  expect(sc and sc.mode == "replicate" and sc.status == "partial", "kept as a partial scan")
  expect(#sc.entries >= 10 and #sc.entries < 30, "the rows read so far: " .. #sc.entries)
end

return T

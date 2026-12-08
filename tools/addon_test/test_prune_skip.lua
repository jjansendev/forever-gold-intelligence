-- Honest ack, scans kept until imported, identical mails, own-auction unit price, format versions
-- (GI-001, GI-008, GI-009, GI-031, GI-062).
local T = {}

local function scan(id, t, mode, rows)
  local e = {}
  for i = 1, rows or 3 do e[i] = "2589," .. i .. ",100,0,1,1," end
  return { id = id, t = t, tEnd = t + 5, mode = mode or "replicate", status = mode == "search" and "partial" or "complete",
           faction = "horde", entries = e, count = #e }
end

local function appData(ack, receipt)
  GoldIntelData = { v = 2, t = 0, markets = {}, ack = { [GoldIntelDB.accountKey] = ack },
                    receipt = receipt and { [GoldIntelDB.accountKey] = receipt } or nil }
end

function T.skipped_scan_survives_the_prune(ns)
  local db = GoldIntelDB
  db.savedAt = 2000
  db.scans = { scan("a", 1000), scan("bad", 1100), scan("new", 3000) }
  appData({ t = 2000, skip = { "bad" } })
  local n = ns.pruneImported()
  expectEq(n, 1, "only the stored scan up to the ack is dropped")
  expectEq(#db.scans, 2, "skipped + newer kept")
  expectEq(db.scans[1].id, "bad", "the scan the app skipped stays")
  expect(db.scans[1].notImported, "marked for Settings")
  expectEq(db.scans[2].id, "new", "a scan newer than the ack stays")
end

function T.legacy_number_ack_still_prunes(ns)
  local db = GoldIntelDB
  db.savedAt = 2000
  db.scans = { scan("a", 1000), scan("b", 3000) }
  GoldIntelData = { v = 1, markets = {}, ack = { [db.accountKey] = 2000 } }
  expectEq(ns.pruneImported(), 1, "format 1 ack")
  expectEq(db.scans[1].id, "b", "newer kept")
end

function T.no_ack_after_a_failed_import_keeps_everything(ns)
  local db = GoldIntelDB
  db.savedAt = 2000
  db.scans = { scan("a", 1000) }
  appData(nil, { t = 10, ok = 0, scans = 0, skipped = 0, rows = 0, mail = 0, msg = "import failed, nothing stored" })
  expectEq(ns.pruneImported(), 0, "nothing pruned")
  expectEq(#db.scans, 1, "scan kept")
  expect(ns.receiptText():find("nothing was cleaned up"), ns.receiptText())
end

function T.newer_data_file_format_is_refused_with_a_message(ns)
  GoldIntelData = { v = 3, markets = {}, ack = {} }
  expect(not ns.data.ok(), "format 3 not read")
  expect(ns.data.formatProblem():find("newer format"), "message")
  GoldIntelData = { v = 2, markets = {} }
  expect(ns.data.ok() and ns.data.formatProblem() == nil, "format 2 read")
end

function T.full_search_full_keeps_both_full_scans(ns)
  -- GI-008: keepScans = 2 used to drop the first full scan here (full -> AH close search flush -> full)
  GoldIntelDB.scans = {}
  ns.storeScan(scan("full1", 100))
  ns.storeScan(scan("s1", 200, "search"))
  ns.storeScan(scan("full2", 300))
  expectEq(#GoldIntelDB.scans, 3, "nothing evicted by count")
  expectEq(GoldIntelDB.scans[1].id, "full1", "first full scan kept")
  expectEq(GoldIntelDB.settings.keepScans, nil, "old count setting retired")
end

function T.size_cap_drops_searches_first_and_says_so(ns)
  GoldIntelDB.scans = {}
  GoldIntelDB.settings.scanBytesCap = 2000
  ns.storeScan(scan("full1", 100, nil, 20))          -- ~600 bytes each
  ns.storeScan(scan("s1", 200, "search", 20))
  ns.storeScan(scan("full2", 300, nil, 20))
  MOCK.printed = {}
  ns.storeScan(scan("full3", 400, nil, 20))
  local ids = {}
  for _, sc in ipairs(GoldIntelDB.scans) do ids[#ids + 1] = sc.id end
  expectEq(table.concat(ids, ","), "full1,full2,full3", "the search batch went first")
  expectEq(GoldIntelDB.account.evicted.n, 1, "counted")
  expect(contains(MOCK.printed, "dropped the 1 oldest"), "warned in chat")
end

function T.delete_stored_scans_needs_a_second_press(ns)
  local made = {}
  local real = CreateFrame
  CreateFrame = function(...) local f = real(...); made[#made + 1] = f; return f end
  ns.toggleUI("More")
  advance(1)
  CreateFrame = real
  GoldIntelDB.scans = { scan("a", 100) }
  local btn
  for _, f in ipairs(made) do
    if f._text == "Delete stored scans" or (f.label and f.label._text == "Delete stored scans") then btn = f end
  end
  expect(btn, "found the button")
  btn:Click()
  expectEq(#GoldIntelDB.scans, 1, "first press only asks")
  btn:Click()
  expectEq(#GoldIntelDB.scans, 0, "second press deletes")
end

local function sale(amount)
  return { sender = "Horde Auction House", subject = "Auction successful: Linen Cloth", money = amount * 0.95, daysLeft = 29.9,
           invoice = { type = "seller", itemName = "Linen Cloth", buyer = "Someone", bid = amount, buyout = amount,
                       deposit = 10, cut = amount * 0.05, count = 20 } }
end

function T.identical_mails_are_each_recorded_once(ns)
  -- GI-009: three identical sales in the same 10 minutes were one or two records
  MOCK.inbox = { sale(1000), sale(1000), sale(1000) }
  expectEq(ns.scanMailbox(), 3, "three records")
  local c = ns.char()
  expectEq(#c.sales, 3, "three sales")
  expectEq(c.sales[3].k, 3, "occurrence index")
  expectEq(ns.scanMailbox(), 0, "opening the mailbox again adds none")
  table.remove(MOCK.inbox, 1)                         -- one collected
  expectEq(ns.scanMailbox(), 0, "fewer mails: still none new")
end

function T.old_mail_fingerprints_migrate_to_the_first_occurrence(ns)
  MOCK.inbox = { sale(1000), sale(1000) }
  local c = ns.char()
  c.mailSeenK = nil
  -- what an older version stored for the first of these mails
  local rec = ns.readMail(1)
  local base = table.concat({ "sales", "Linen Cloth", "20", "1000", tostring(math.floor(rec.t / 600)) }, "|")
  c.mailSeen = { [base] = rec.t }
  expectEq(ns.scanMailbox(), 1, "only the second identical mail is new")
  -- migrated to #1 and honoured; since decision 4 (GB-013) the old key is then used up and the mail is
  -- known by its arrival instead, so it is still never recorded twice
  expect(not c.mailSeen[base], "migrated")
  expectEq(ns.scanMailbox(), 0, "the old-key mail is not recorded on a later visit either")
end

function T.owned_auction_exports_an_explicit_unit(ns)
  MOCK.items[2589] = { name = "Linen Cloth", sell = 13, stack = 20 }   -- commodity in the mock
  MOCK.items[6000] = { name = "Green Bracers", sell = 400, stack = 1 }
  MOCK.owned = {
    { auctionID = 11, itemKey = { itemID = 2589 }, quantity = 20, buyoutAmount = 25, status = 0, timeLeftSeconds = 3600 },
    { auctionID = 12, itemKey = { itemID = 6000 }, quantity = 1, buyoutAmount = 5000, status = 0, timeLeftSeconds = 3600 },
  }
  fire("AUCTION_HOUSE_SHOW")
  fire("OWNED_AUCTIONS_UPDATED")
  local list = ns.char().owned.f.list
  expectEq(list[1], "2589,20,500,0,3600,11,25", "commodity: buyoutAmount is per unit, total = unit x qty")
  expectEq(list[2], "6000,1,5000,0,3600,12,5000", "item: buyoutAmount is the auction")
  -- the game doesn't know the item key yet: no unit (the app falls back), re-read when it arrives
  local real = C_AuctionHouse.GetItemKeyInfo
  C_AuctionHouse.GetItemKeyInfo = function() return nil end
  local cat = GoldIntelDB.items[2589]
  GoldIntelDB.items[2589] = nil                           -- nor the catalogue (else its stack size decides)
  MOCK.items[2589].uncached = true                        -- nor the client's item cache (GetItemInfo)
  fire("OWNED_AUCTIONS_UPDATED")
  GoldIntelDB.items[2589] = cat
  MOCK.items[2589].uncached = nil
  expectEq(ns.char().owned.f.list[1], "2589,20,25,0,3600,11,", "unknown: no unit field")
  C_AuctionHouse.GetItemKeyInfo = real
  fire("ITEM_KEY_ITEM_INFO_RECEIVED")
  expectEq(ns.char().owned.f.list[1], "2589,20,500,0,3600,11,25", "re-read once the key is known")
  -- the selling helper reads the same way
  local unit = ns.ownedAuctionPrice(MOCK.owned[1])
  expectEq(unit, 25, "one shared reading")
end

function T.export_schema_is_3(ns)
  expectEq(GoldIntelDB.schema, 3, "SavedVariables schema (3: short stat codes in itemStats)")
end

-- GB-026: the app refused cart lines added in game (its cart was full): said at login, not only in Settings
function T.gb026_login_print_tells_of_refused_cart_lines(ns)
  appData({ t = 0 }, { t = MOCK.time - 60, ok = 1, scans = 1, skipped = 0, rows = 3, mail = 0, cart = 2,
                       msg = "cart full (100 lines): 2 item(s) added in game were not added" })
  MOCK.printed = {}
  fire("PLAYER_LOGIN")
  advance(7)
  local all = table.concat(MOCK.printed, "\n")
  expect(all:find("2 cart line%(s%) not added"), "printed at login: " .. all)
  appData({ t = 0 }, { t = MOCK.time - 60, ok = 1, scans = 1, skipped = 0, rows = 3, mail = 0 })
  MOCK.printed = {}
  fire("PLAYER_LOGIN")
  advance(7)
  expect(not table.concat(MOCK.printed, "\n"):find("Last import"), "a clean import prints nothing")
end

return T

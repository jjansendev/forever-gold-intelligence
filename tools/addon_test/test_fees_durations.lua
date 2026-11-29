-- The AH cut table from the app's file (one source, GI-061) and auction-duration detection (GI-015).
local T = {}

function T.cut_rate_built_in_and_from_the_app_file(ns)
  local D = ns.data
  GoldIntelData = nil
  expectEq(D.cutRate("neutral"), 0.15, "built-in neutral")
  expectEq(D.cutRate("horde"), 0.05, "built-in faction")
  expectEq(D.cutRate("moon"), 0.15, "unknown house: the conservative (highest) rate")
  expectEq(D.cutRate(nil), 0.15, "no house: conservative")
  GoldIntelData = { fees = { cut = { neutral = 0.12, horde = 0.04, alliance = 0.04 }, default = 0.12 } }
  expectEq(D.cutRate("neutral"), 0.12, "the app's table wins")
  expectEq(D.cutRate("alliance"), 0.04, "the app's faction rate")
  expectEq(D.cutRate("moon"), 0.12, "the app's default for an unknown house")
  GoldIntelData = { fees = { cut = { neutral = 2, horde = -1 } } }
  expectEq(D.cutRate("neutral"), 0.15, "a nonsense rate from the file is ignored")
  expectEq(D.cutRate("horde"), 0.15, "a negative rate is ignored")
  expectEq(D.cutLabel("neutral"), "15%", "label")
end

function T.cut_flows_into_the_cost_floor(ns)
  GoldIntelData = { fees = { cut = { neutral = 0.2, horde = 0.1, alliance = 0.1 }, default = 0.2 } }
  ns.costBasis = function() return { cost = 900, dep = 0, src = "flip" } end
  local f = ns.costFloor(1, "horde")
  expectEq(f, 1000, "900 / (1 - 0.1)")
end

function T.duration_labels_are_read_from_the_client(ns)
  _G.AUCTION_DURATION_ONE, _G.AUCTION_DURATION_TWO, _G.AUCTION_DURATION_THREE = "2 Hours", "8 Hours", "24 Hours"
  expectEq(ns.readDurationLabels(), 3, "three labels")
  expectEq(GoldIntelDB.durations[1].label, 2)
  expectEq(GoldIntelDB.durations[3].label, 24)
  expectEq(ns.hoursFromLabel("%d Hours"), nil, "a format string has no number")
  expectEq(ns.hoursFromLabel("900 Hours"), nil, "implausible")
  expectEq(ns.hoursFromLabel(nil), nil)
end

function T.posted_duration_is_learned_from_the_newest_owned_auction(ns)
  local loc = { bag = 0, slot = 1, itemID = 2589 }
  C_AuctionHouse.PostItem(loc, 2, 1, nil, 100)
  MOCK.owned = {
    { auctionID = 5, itemKey = { itemID = 1111 }, timeLeftSeconds = 40000, status = 0 },
    { auctionID = 9, itemKey = { itemID = 2589 }, timeLeftSeconds = 8 * 3600 - 30, status = 0 },
  }
  fire("OWNED_AUCTIONS_UPDATED")
  expect(GoldIntelDB.durations and GoldIntelDB.durations[2], "code 2 recorded")
  expectEq(GoldIntelDB.durations[2].owned, 8, "28770 s left -> 8 h")
  -- a later owned update without a new post changes nothing
  MOCK.owned[2].timeLeftSeconds = 100
  fire("OWNED_AUCTIONS_UPDATED")
  expectEq(GoldIntelDB.durations[2].owned, 8, "only right after a post")
end

function T.owned_auction_of_another_item_or_too_late_is_ignored(ns)
  local loc = { bag = 0, slot = 1, itemID = 2589 }
  C_AuctionHouse.PostItem(loc, 3, 1, nil, 100)
  MOCK.owned = { { auctionID = 9, itemKey = { itemID = 4444 }, timeLeftSeconds = 3600, status = 0 } }
  fire("OWNED_AUCTIONS_UPDATED")
  expect(not (GoldIntelDB.durations and GoldIntelDB.durations[3] and GoldIntelDB.durations[3].owned), "other item")
  MOCK.owned = { { auctionID = 10, itemKey = { itemID = 2589 }, timeLeftSeconds = 86000, status = 0 } }
  advance(200)
  fire("OWNED_AUCTIONS_UPDATED")
  expect(not (GoldIntelDB.durations and GoldIntelDB.durations[3] and GoldIntelDB.durations[3].owned), "too late")
end

function T.duration_hours_prefer_the_app_table(ns)
  GoldIntelData = { durations = { h = { 2, 8, 24 }, src = "assumed" } }
  local h, sure = ns.durationHours(2)
  expectEq(h, 8); expectEq(sure, false, "assumed")
  GoldIntelData = { durations = { h = { 12, 24, 48 }, src = "client" } }
  h, sure = ns.durationHours(3)
  expectEq(h, 48); expectEq(sure, true)
  GoldIntelData = nil
  GoldIntelDB.durations = { [1] = { owned = 2 } }
  h, sure = ns.durationHours(1)
  expectEq(h, 2); expectEq(sure, true, "seen on an owned auction")
  expectEq(ns.durationHours(2), nil, "unknown")
end

function T.money_right_after_a_post_is_filed_as_the_deposit(ns)
  fire("AUCTION_HOUSE_SHOW")
  C_AuctionHouse.PostItem({ bag = 0, slot = 1, itemID = 2589 }, 2, 1, nil, 100)
  MOCK.money = MOCK.money - 60
  fire("PLAYER_MONEY")
  local c = ns.char()
  local last = c.moneyLog[#c.moneyLog]
  expectEq(last.delta, -60)
  expectEq(last.ctx, "auction_post", "GI-094: the app files it under AH fees")
  advance(5)
  MOCK.money = MOCK.money - 500                       -- a buyout later: still the AH, not a deposit
  fire("PLAYER_MONEY")
  expectEq(c.moneyLog[#c.moneyLog].ctx, "auction")
end

-- GB-034 (t09_duration_owned): an older auction of the item is never measured as the new post
function T.duration_ignores_an_older_auction_of_the_same_item(ns)
  MOCK.owned = { { auctionID = 900, itemKey = { itemID = 2589 }, quantity = 20, timeLeftSeconds = 3.5 * 3600, status = 0 } }
  C_AuctionHouse.PostItem({ bag = 0, slot = 1, itemID = 2589 }, 2, 1, nil, 100)
  fire("OWNED_AUCTIONS_UPDATED")                         -- refreshed before the new auction is listed
  expect(not (GoldIntelDB.durations and GoldIntelDB.durations[2] and GoldIntelDB.durations[2].owned), "the old auction measured nothing")
  table.insert(MOCK.owned, { auctionID = 950, itemKey = { itemID = 2589 }, timeLeftSeconds = 8 * 3600 - 5, status = 0 })
  fire("OWNED_AUCTIONS_UPDATED")
  expectEq(GoldIntelDB.durations[2].owned, 8, "the new one (absent before the post) is measured")
end

function T.duration_uses_the_created_auction_id_and_needs_two_samples_against_a_label(ns)
  _G.AUCTION_DURATION_ONE, _G.AUCTION_DURATION_TWO, _G.AUCTION_DURATION_THREE = "2 Hours", "8 Hours", "24 Hours"
  ns.readDurationLabels()
  local function post(aid, secs)
    C_AuctionHouse.PostItem({ bag = 0, slot = 1, itemID = 2589 }, 2, 1, nil, 100)
    fire("AUCTION_HOUSE_AUCTION_CREATED", aid)
    table.insert(MOCK.owned, { auctionID = aid, itemKey = { itemID = 2589 }, timeLeftSeconds = secs, status = 0 })
    fire("OWNED_AUCTIONS_UPDATED")
  end
  post(1001, 12 * 3600 - 10)
  expect(GoldIntelDB.durations[2].owned == nil, "one reading against the 8 h label: not yet")
  expectEq(GoldIntelDB.durations[2].cand, 12)
  post(1002, 12 * 3600 - 20)
  expectEq(GoldIntelDB.durations[2].owned, 12, "second agreeing sample accepted")
  post(1003, 12 * 3600 - 5)
  expectEq(GoldIntelDB.durations[2].owned, 12, "agrees: kept")
end

return T

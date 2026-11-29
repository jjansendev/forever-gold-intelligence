-- Posting v2: ignore competitors about to expire, stop after N expiries in a row, floor at cost basis.
-- Nothing here adds an action: posting and cancelling stay one press each.
local T = {}

function T._data()
  return { v = 1, t = MOCK.time, vendor = {},
    markets = {
      horde = { t = MOCK.time - 600, items = { [2589] = "120,110,40,130,", [6000] = "5000,4800,2,5200," },
                deals = {}, shopping = {}, watch = {}, recipes = {} },
    } }
end

local function setup()
  MOCK.items[2589] = { name = "Linen Cloth", sell = 13, stack = 20 }
  MOCK.items[6000] = { name = "Green Bracers", sell = 400, stack = 1, classID = 4 }
  MOCK.bags[0] = { [1] = { itemID = 2589, stackCount = 20, quality = 1 }, [2] = { itemID = 6000, stackCount = 1, quality = 2 } }
  fire("AUCTION_HOUSE_SHOW")
end

local function calls(prefix)
  local n = {}
  for _, c in ipairs(MOCK.calls) do if c:sub(1, #prefix) == prefix then n[#n + 1] = c end end
  return n
end

local function linenSearch(list)
  MOCK.commodity[2589] = list
  fire("COMMODITY_SEARCH_RESULTS_UPDATED", 2589)
end

function T.competitors_about_to_expire_dont_set_the_price(ns)
  setup()
  press(ns.ah.search, 2589)
  linenSearch({ { unitPrice = 90, quantity = 5, timeLeftSeconds = 600 },        -- 10 minutes left
                { unitPrice = 115, quantity = 10, timeLeftSeconds = 40000 } })
  local lowest = ns.postLowest(2589)
  expectEq(lowest, 115, "the 90c auction expires before anyone buys yours")
  expect(ns.ignoredShort(2589), "and the app says it ignored it")
  local row
  for _, r in ipairs(ns.sellRows()) do if r.id == 2589 then row = r end end
  expectEq(row.plan.price, 115, "Sell tab: match the cheapest listing that will still be there")
  MOCK.bags[0][2] = nil                                  -- only the linen left to post
  press(ns.postNext)
  expectEq(#calls("PostCommodity"), 1, "one press, one post")
  expectEq(calls("PostCommodity")[1], "PostCommodity 0,1 2 20 115")
  expect(ns.postPrice(2589).why:find("about to expire"), ns.postPrice(2589).why)
end

function T.ignore_short_can_be_turned_off(ns)
  GoldIntelData.post = { d = { min = 70, normal = 100, max = 300, mode = "match", below = "hold", keep = 0, cap = 0, dur = 2,
                               ignore_short = false } }
  setup()
  press(ns.ah.search, 2589)
  linenSearch({ { unitPrice = 90, quantity = 5, timeLeftSeconds = 600 }, { unitPrice = 115, quantity = 10 } })
  expectEq(ns.postLowest(2589), 90, "rule off: every listing counts")
end

function T.only_short_competitors_means_your_normal_price(ns)
  setup()
  press(ns.ah.search, 2589)
  linenSearch({ { unitPrice = 90, quantity = 5, timeLeftSeconds = 100 } })
  expect(ns.postLowest(2589) == nil, "nobody who'll still be there")
  expectEq(ns.sellPrice(2589, ns.postLowest(2589)).why, "nobody else lists it: your normal price")
end

function T.gear_short_band_and_no_cancel_over_an_expiring_undercut(ns)
  setup()
  MOCK.owned = { { auctionID = 801, itemKey = { itemID = 6000 }, quantity = 1, buyoutAmount = 5000, status = 0 } }
  fire("OWNED_AUCTIONS_UPDATED")
  press(ns.ah.search, 6000)
  MOCK.itemResults[6000] = { { auctionID = 81, buyoutAmount = 4700, quantity = 1, timeLeft = 0 },     -- SHORT
                             { auctionID = 82, buyoutAmount = 5100, quantity = 1, timeLeft = 3 },
                             { auctionID = 801, buyoutAmount = 5000, quantity = 1, containsOwnerItem = true, timeLeft = 3 } }
  fire("ITEM_SEARCH_RESULTS_UPDATED", { itemID = 6000 })
  expectEq(ns.postLowest(6000), 5100, "the SHORT 47s auction is ignored")
  expectEq(#ns.cancelRows(), 0, "no cancel (and no lost deposit) over an auction that's about to expire")
  press(ns.cancelNext)
  expectEq(#calls("CancelAuction"), 0)
end

function T.expire_streak_boundary_is_the_apps_import_cutoff(ns)
  -- GI-069: an expiry mailed after the app's last import of this account but before its file was
  -- written was counted by neither side (the boundary was the file time)
  GoldIntelData.xs = { [2589] = 1 }
  GoldIntelData.t = MOCK.time
  GoldIntelData.ack = { [GoldIntelDB.accountKey] = { t = MOCK.time - 100, skip = {} } }
  setup()
  local c = ns.char()
  c.returns = { { t = MOCK.time - 200, id = 2589, name = "Linen Cloth", qty = 20, why = "expired" },   -- imported
                { t = MOCK.time - 50, id = 2589, name = "Linen Cloth", qty = 20, why = "expired" } }   -- after the cut-off
  expectEq(ns.expireStreak(2589), 2, "the app's 1 (with the imported one) + the one after its import")
  GoldIntelData.ack = nil
  ns.invalidateStreaks()
  expectEq(ns.expireStreak(2589), 1, "no ack for this account: the file time (older files)")
end

function T.stop_reposting_after_n_expiries_in_a_row(ns)
  GoldIntelData.xs = { [2589] = 2 }                  -- the app saw 2 expiries in a row
  setup()
  expectEq(ns.expireStreak(2589), 2)
  expectEq(ns.sellPrice(2589, 110).action, "post", "2 of 3: still posts")
  local c = ns.char()
  c.returns = { { t = MOCK.time + 5, id = 2589, name = "Linen Cloth", qty = 20, why = "expired" } }
  expectEq(ns.expireStreak(2589), 3, "plus the expiry read from mail since the app's file")
  local p = ns.sellPrice(2589, 110)
  expect(p.action == "hold" and p.why:find("expired 3 times in a row"), p.why)
  press(ns.ah.search, 2589)
  linenSearch({ { unitPrice = 110, quantity = 5 } })
  MOCK.bags[0][2] = nil
  press(ns.postNext)
  expectEq(#calls("PostCommodity"), 0, "Post next skips it")
  c.sales = { { t = MOCK.time + 10, id = 2589, name = "Linen Cloth", qty = 5, gross = 550 } }
  expectEq(ns.expireStreak(2589), 0, "a sale resets the count")
  expectEq(ns.sellPrice(2589, 110).action, "post")
  GoldIntelData.post = { d = { max_expires = 0 } }
  c.sales = {}
  expectEq(ns.sellPrice(2589, 110).action, "post", "max_expires 0 = off")
end

function T.cost_basis_keeps_fractions(ns)
  -- GB-058: the app sends unrounded per-unit amounts; the floor rounds up once, as posting.cost_floor does
  GoldIntelData.cb = { [6001] = "1000.4,2.5,c" }
  setup()
  local cb = ns.costBasis(6001)
  expectEq(cb.cost, 1000.4, "decimals kept")
  expectEq(cb.dep, 2.5)
  expectEq(cb.src, "craft")
  expectEq(ns.costFloor(6001), 1056, "ceil(1000.4/0.95 + 2.5) = ceil(1055.555)")
  GoldIntelData.cb = { [6002] = "4800,0,f" }
  expectEq(ns.costFloor(6002), 5053, "integers still parse: ceil(4800/0.95) = ceil(5052.63)")
end

function T.floor_at_cost_basis_plus_fees(ns)
  GoldIntelData.cb = { [6000] = "4800,100,f" }       -- bought at 48s, expects to lose 1s of deposit per unit
  setup()
  local floor = ns.costFloor(6000)
  -- GB-057: the expected deposit loss is added after the cut, not grossed up: ceil(4800/0.95 + 100) = 5153
  expectEq(floor, 5153, "cost after the 5% faction cut + expected deposit loss")
  local p = ns.sellPrice(6000, 4900)
  expect(p.action == "hold" and p.why:find("buy cost %+ fees"), p.why)
  expectEq(ns.sellPrice(6000, 6000).price, 6000, "above the floor: matches as usual")
  expectEq(ns.sellPrice(6000, nil).price, math.max(5200, floor), "nobody else: normal price, never under the floor")
  GoldIntelData.post = { i = { [6000] = { cost_floor = false } } }
  expectEq(ns.sellPrice(6000, 4900).price, 4900, "override for the item: posts at the cheapest again")
end

return T

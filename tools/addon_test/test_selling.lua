-- Working the AH: Post next, Cancel next, Buy, Search next. One call per press, never on a timer.
local T = {}

function T._data()
  return { v = 1, t = MOCK.time, vendor = {},
    markets = {
      horde = { t = MOCK.time - 600, items = { [2589] = "120,110,40,130,", [2772] = "500,480,10,520,", [6000] = "5000,4800,2,5200," },
                deals = { { id = 2589, n = "Linen Cloth", b = 100, u = 20, s = 130, p = 400 } },
                shopping = {}, watch = { 2772 }, recipes = {} },
    } }
end

local function setup()
  MOCK.items[2589] = { name = "Linen Cloth", sell = 13, stack = 20 }
  MOCK.items[2772] = { name = "Iron Ore", sell = 50, stack = 20 }
  MOCK.items[6000] = { name = "Green Bracers", sell = 400, stack = 1, classID = 4 }
  MOCK.bags[0] = { [1] = { itemID = 2589, stackCount = 20, quality = 1 }, [2] = { itemID = 6000, stackCount = 1, quality = 2 },
                   [3] = { itemID = 6000, stackCount = 1, quality = 2 }, [4] = { itemID = 9999, stackCount = 1, quality = 2, isBound = true } }
  MOCK.items[9999] = { name = "Soulbound Thing", sell = 1 }
  fire("AUCTION_HOUSE_SHOW")
end

local function calls(prefix)
  local n = {}
  for _, c in ipairs(MOCK.calls) do if c:sub(1, #prefix) == prefix then n[#n + 1] = c end end
  return n
end

function T.post_next_searches_first_then_posts_at_the_rule_price(ns)
  setup()
  local rows = ns.sellRows()
  expectEq(#rows, 2, "linen and bracers; soulbound items never listed")
  press(ns.postNext)                                            -- press 1: the price isn't fresh -> search
  expect(contains(MOCK.calls, "SendSearchQuery 6000"), "searched the bracers first (2 x ~52s: most to post)")
  expectEq(#calls("PostItem"), 0, "nothing posted on the search press")
  MOCK.itemResults[6000] = { { auctionID = 77, buyoutAmount = 4900, quantity = 1 } }
  fire("ITEM_SEARCH_RESULTS_UPDATED", { itemID = 6000 })
  expect(ns.sell.message:find("Press again", 1, true), ns.sell.message)
  press(ns.postNext)
  expect(ns.sell.message:find("Posting 1x Green Bracers"), ns.sell.message)
  expect(not ns.sell.posted[6000], "not counted before the AH confirms")
  fire("AUCTION_HOUSE_AUCTION_CREATED", 9001)
  expect(ns.sell.message:find("Posted 1x Green Bracers"), ns.sell.message)
  expectEq(ns.sell.posted[6000], 1, "counted once the AH confirms")
  press(ns.postNext)
  fire("AUCTION_HOUSE_AUCTION_CREATED", 9002)
  local p = calls("PostItem")
  expectEq(#p, 2, "gear: one auction per press")
  expectEq(p[1], "PostItem 0,2 2 1 4900", "matching the cheapest (49s), 24 h")
  expectEq(p[2], "PostItem 0,3 2 1 4900", "the second bracers, not the same slot again")
  press(ns.postNext)                                            -- linen: its price isn't fresh -> search
  expect(contains(MOCK.calls, "SendSearchQuery 2589"), "then the linen")
  MOCK.commodity[2589] = { { unitPrice = 110, quantity = 40 } }
  fire("COMMODITY_SEARCH_RESULTS_UPDATED", 2589)
  press(ns.postNext)
  expectEq(calls("PostCommodity")[1], "PostCommodity 0,1 2 20 110", "all 20 in one listing, matching 110")
  fire("AUCTION_HOUSE_AUCTION_CREATED", 9003)
  MOCK.bags[0][1], MOCK.bags[0][2], MOCK.bags[0][3] = nil, nil, nil     -- posted: gone from the bags
  press(ns.postNext)
  expect(ns.sell.message:find("Nothing to post"), ns.sell.message)
end

function T.rules_from_the_app_hold_keep_and_undercut(ns)
  GoldIntelData.post = { d = { min = 70, normal = 100, max = 300, mode = "match", below = "hold", keep = 0, cap = 0, dur = 2 },
                         c = { [4] = { mode = "undercut", dur = 3 } }, i = { [2589] = { min_c = 120, keep = 5 } } }
  setup()
  GoldIntelDB.items[6000] = { name = "Green Bracers", sell = 400, cls = 4 }
  local linen = ns.sellPrice(2589, 110)
  expect(linen.action == "hold" and linen.why:find("min"), "item rule: never under 1s 20c")
  local r = ns.sellRows()
  local l = (r[1].id == 2589) and r[1] or r[2]
  expectEq(l.qty, 15, "keep 5 of 20")
  local br = ns.sellPrice(6000, 4900)
  expect(br.action == "post" and br.price == 4899 and br.rule.dur == 3, "armour rule: undercut by 1c, 48 h")
  expectEq(ns.sellPrice(6000, nil).price, 5200, "nobody else lists it: normal = 100% of the usual (5200)")
  expectEq(ns.sellPrice(6000, 99999).price, 15600, "cheapest far above: max 300%")
  local low = ns.sellPrice(6000, 500)
  expect(low.action == "hold", "under min 70% of 5200 = 3640: hold")
end

function T.cancel_next_only_when_a_repost_would_be_lower(ns)
  setup()
  MOCK.owned = { { auctionID = 501, itemKey = { itemID = 2589 }, quantity = 20, buyoutAmount = 150, status = 0 },
                 { auctionID = 502, itemKey = { itemID = 2772 }, quantity = 5, buyoutAmount = 520, status = 0 },
                 { auctionID = 503, itemKey = { itemID = 2772 }, quantity = 5, buyoutAmount = 600, status = 1 } }   -- sold
  fire("OWNED_AUCTIONS_UPDATED")
  press(ns.ah.search, 2589)
  MOCK.commodity[2589] = { { unitPrice = 120, quantity = 10 }, { unitPrice = 150, quantity = 20, numOwnerItems = 1 } }
  fire("COMMODITY_SEARCH_RESULTS_UPDATED", 2589)
  press(ns.ah.search, 2772)
  MOCK.commodity[2772] = { { unitPrice = 200, quantity = 10 }, { unitPrice = 520, quantity = 5, numOwnerItems = 1 } }   -- a dump under min
  fire("COMMODITY_SEARCH_RESULTS_UPDATED", 2772)
  local rows = ns.cancelRows()
  expectEq(#rows, 1, "ore: the cheapest is a dump under your min, so cancelling would only lose the deposit")
  expect(rows[1].auctionID == 501 and rows[1].repost == 120, "linen: repost at 120")
  press(ns.cancelNext)
  expectEq(calls("CancelAuction")[1], "CancelAuction 501")
  expect(ns.sell.message:find("repost at"), ns.sell.message)
  press(ns.cancelNext)
  expectEq(#calls("CancelAuction"), 1, "one per press; nothing else to cancel")
end

function T.buy_commodity_quote_then_confirm_and_refuse_a_higher_quote(ns)
  setup()
  press(ns.ah.search, 2589, 100)
  ns.ah.target.want = 12
  MOCK.commodity[2589] = { { unitPrice = 95, quantity = 10 }, { unitPrice = 98, quantity = 5 }, { unitPrice = 140, quantity = 50 } }
  fire("COMMODITY_SEARCH_RESULTS_UPDATED", 2589)
  local plan = ns.buyPlan()
  expect(plan.kind == "commodity" and plan.qty == 12, "buy what you need (12), not all 15 under target")
  press(ns.buyNext)
  expectEq(calls("StartCommoditiesPurchase")[1], "StartCommoditiesPurchase 2589 12")
  press(ns.buyNext)
  expectEq(#calls("ConfirmCommoditiesPurchase"), 0, "no confirm before the game's quote")
  fire("COMMODITY_PRICE_UPDATED", 96, 1146)
  press(ns.buyNext)
  expectEq(calls("ConfirmCommoditiesPurchase")[1], "ConfirmCommoditiesPurchase 2589 12")
  fire("COMMODITY_PURCHASE_SUCCEEDED")
  expect(ns.sell.message:find("Bought 12x"), ns.sell.message)
  expect(ns.buyPlan() == nil, "you have the 12 you wanted: nothing more to buy")
  -- someone bought the cheap ones: the quote comes back higher -> cancelled, never confirmed
  ns.ah.target.want = 12
  press(ns.buyNext)
  fire("COMMODITY_PRICE_UPDATED", 140, 1680)
  expect(contains(MOCK.calls, "CancelCommoditiesPurchase"), "quote above target refused")
  expect(ns.sell.buy == nil and ns.sell.message:find("Cancelled"), ns.sell.message)
end

function T.big_purchases_need_one_more_press(ns)
  setup()
  MOCK.money = 10000                                   -- 1g: 10% is 10s
  press(ns.ah.search, 2589, 100)
  MOCK.commodity[2589] = { { unitPrice = 95, quantity = 20 } }
  fire("COMMODITY_SEARCH_RESULTS_UPDATED", 2589)
  ns.ah.target.want = 20
  press(ns.buyNext)
  fire("COMMODITY_PRICE_UPDATED", 95, 1900)            -- 19s: 19% of your gold
  press(ns.buyNext)
  expectEq(#calls("ConfirmCommoditiesPurchase"), 0, "asks first")
  expect(ns.sell.message:find("once more"), ns.sell.message)
  press(ns.buyNext)
  expectEq(#calls("ConfirmCommoditiesPurchase"), 1)
end

function T.buy_gear_one_auction_per_press(ns)
  setup()
  press(ns.ah.search, 6000, 5000)
  MOCK.itemResults[6000] = { { auctionID = 71, buyoutAmount = 4500, quantity = 1 }, { auctionID = 72, buyoutAmount = 4700, quantity = 1 },
                             { auctionID = 73, buyoutAmount = 6000, quantity = 1 }, { auctionID = 74, buyoutAmount = 100, quantity = 1, containsOwnerItem = true } }
  fire("ITEM_SEARCH_RESULTS_UPDATED", { itemID = 6000 })
  press(ns.buyNext); press(ns.buyNext); press(ns.buyNext)
  local b = calls("PlaceBid")
  expectEq(#b, 2, "only the two under 50s; never your own")
  expect(b[1] == "PlaceBid 71 4500" and b[2] == "PlaceBid 72 4700", table.concat(b, "; "))
end

function T.one_key_does_the_right_thing_per_tab(ns)
  setup()
  ns.shell.go("Sell")
  expectEq(ns.ah.currentTab(), "Sell")
  GoldIntel_NextAction()
  expect(contains(MOCK.calls, "SendSearchQuery 6000"), "Sell: post next (searching first)")
  ns.shell.go("Buy", 1)                               -- Deals, nothing targeted: search next watched item
  GoldIntel_NextAction()
  expect(contains(MOCK.calls, "SendSearchQuery 2772"), "watched ore searched")
  expect(ns.sell.message:find("Searching Iron Ore"), ns.sell.message)
  expect(BINDING_NAME_GOLDINTEL_NEXT and GoldIntel_PostNext and GoldIntel_CancelNext and GoldIntel_BuyNext, "key bindings")
end

function T.closing_the_ah_drops_an_unconfirmed_quote(ns)
  setup()
  press(ns.ah.search, 2589, 100)
  MOCK.commodity[2589] = { { unitPrice = 95, quantity = 5 } }
  fire("COMMODITY_SEARCH_RESULTS_UPDATED", 2589)
  press(ns.buyNext)
  fire("COMMODITY_PRICE_UPDATED", 95, 475)
  fire("AUCTION_HOUSE_CLOSED")
  expect(contains(MOCK.calls, "CancelCommoditiesPurchase") and ns.sell.buy == nil, "no purchase left pending")
end

function T.full_scan_only_on_a_press_with_a_scan_available_prompt(ns)
  GoldIntelDB.settings.autoScan = true                  -- the reminder
  GoldIntelDB.account.lastReplicateT = ns.now() - 16 * 60
  setup()
  local function scans() local n = 0; for _, c in ipairs(MOCK.calls) do if c == "ReplicateItems" then n = n + 1 end end; return n end
  advance(20 * 60)
  expectEq(scans(), 0, "never on its own, even with the cooldown over and the reminder on")
  expect(contains(MOCK.printed, "full scan is available"), "the reminder says a scan is available")
  expectEq(GoldIntelAHScanButton:GetText(), "Scan available")
  ns.startScan()
  expectEq(scans(), 0, "a call outside a press is refused")
  GoldIntelAHScanButton:Click()
  expectEq(scans(), 1, "one press, one scan")
end

function T.mine_lists_every_auction_and_checks_one_per_press(ns)
  setup()
  MOCK.owned = { { auctionID = 601, itemKey = { itemID = 2589 }, quantity = 20, buyoutAmount = 150, status = 0 },
                 { auctionID = 602, itemKey = { itemID = 2772 }, quantity = 5, buyoutAmount = 520, status = 0 } }
  fire("OWNED_AUCTIONS_UPDATED")
  local rows = ns.ahRows("Mine")
  expectEq(#rows, 2, "both listings shown before any search")
  expect(rows[1].right:find("not checked") and rows[2].right:find("not checked"), "both unchecked")
  expectEq(ns.ah.nextLabel("Mine"), "Check next")
  MOCK.calls = {}
  press(ns.cancelNext)                                   -- nothing to cancel yet: checks one listing instead
  expectEq(#calls("SendSearchQuery"), 1, "one search per press")
  local first = MOCK.lastSearch
  MOCK.commodity[first] = { { unitPrice = first == 2589 and 150 or 520, quantity = 5, numOwnerItems = 5 },   -- all yours (GB-015)
                            { unitPrice = 9999, quantity = 10 } }         -- you're the cheapest
  fire("COMMODITY_SEARCH_RESULTS_UPDATED", first)
  press(ns.cancelNext)
  expectEq(#calls("SendSearchQuery"), 2, "second press checks the other one")
  expect(MOCK.lastSearch ~= first, "the other item")
  -- a browse (sniper round) shows the other item went cheaper than yours: no search needed
  local other = MOCK.lastSearch
  ns.noteBrowse(other, other == 2589 and 110 or 300, true)
  local by = {}
  for _, g in ipairs(ns.mineRows()) do by[g.id] = g end
  expectEq(by[other].state, "undercut", "browse caught the undercut")
  -- browse shows you're the cheapest again
  ns.noteBrowse(other, other == 2589 and 150 or 520, true)
  for _, g in ipairs(ns.mineRows()) do by[g.id] = g end
  expect(by[other].state == "lowest" and by[other].browse, "cheapest, from a browse")
  -- a search that shows nobody else any more clears an old undercut
  MOCK.commodity[first] = { { unitPrice = first == 2589 and 150 or 520, quantity = 5, numOwnerItems = 5 } }
  fire("COMMODITY_SEARCH_RESULTS_UPDATED", first)
  for _, g in ipairs(ns.mineRows()) do by[g.id] = g end
  expect(by[first].state == "lowest" and not by[first].lowest, "only seller now")
  -- sold: gone from the list
  MOCK.owned[1].status = 1
  fire("OWNED_AUCTIONS_UPDATED")
  expectEq(#ns.mineRows(), 1)
end

function T.cart_rows_buy_and_count_purchases(ns)
  setup()
  GoldIntelData.cart = { { k = "c1", id = 2589, q = 15, max = 100, at = "horde", to = "neutral", s = 200, g = "cross" },
                         { k = "c2", id = 2772, q = 5, max = 400, at = "neutral", to = "horde", s = 600, g = "cross" },
                         { k = "c3", id = 2772, q = 8, max = 520, at = "horde", to = "", g = "craft", w = "4x Iron Bolt" },
                         { k = "c4", id = 3371, q = 4, max = 3, at = "vendor", to = "", g = "craft", w = "4x Iron Bolt" } }
  MOCK.items[3371] = { name = "Empty Vial", sell = 1 }
  local all = ns.ahRows("Shopping")
  -- by house (cartgame 2026-11-29): this house first (its groups), then the other houses, then vendors
  expect(all[1].pin and all[1].left:find("Horde AH"), "this house's heading first: " .. tostring(all[1].left))
  expect(all[2].header and all[2].left:find("Neutral"), "then its group heading")
  local rows = {}
  for _, r in ipairs(all) do if not r.header and not r.pin then rows[#rows + 1] = r end end
  expect(rows[1].cart and rows[1].id == 2589 and rows[1].want == 15 and rows[1].max == 100, "buy linen here")
  local heads = {}
  for _, r in ipairs(all) do if r.header then heads[#heads + 1] = r.left end end
  expect(#heads == 2 and heads[2] == "Crafting materials", table.concat(heads, ","))
  expect(rows[2].id == 2772 and rows[2].want == 8 and rows[2].note:find("Iron Bolt"), "craft materials, with the recipe")
  expect(rows[3].id == 2772 and rows[3].elsewhere == "neutral" and rows[3].right:find("at Neutral"), "ore for the flip is bought at the Neutral house")
  expect(rows[4].right:find("vendor"), "vendor reminder")
  expect(contains(ns.ah.quickList(), 2589), "Search next includes cart items for this house")
  -- click the row, then Buy: the target comes from the cart
  press(ns.ah.search, 2589, rows[1].max)
  ns.ah.target.want = rows[1].want
  MOCK.commodity[2589] = { { unitPrice = 90, quantity = 10 }, { unitPrice = 140, quantity = 50 } }
  fire("COMMODITY_SEARCH_RESULTS_UPDATED", 2589)
  press(ns.buyNext)
  fire("COMMODITY_PRICE_UPDATED", 90, 900)
  press(ns.buyNext)
  fire("COMMODITY_PURCHASE_SUCCEEDED")
  expectEq(GoldIntelDB.cartBought.c1, 10, "10 counted toward the cart")
  local linen
  for _, r in ipairs(ns.ahRows("Shopping")) do if r.id == 2589 and r.cart then linen = r end end
  expect(linen.want == 5 and linen.left:find("10 bought"), linen.left)
  ns.cartNoteBought(2589, 50)
  expectEq(GoldIntelDB.cartBought.c1, 15, "never more than the cart asked for")
  local done
  for _, r in ipairs(ns.ahRows("Shopping")) do if r.id == 2589 and not r.header then done = r end end
  expect(done.right == "bought", "done")
  GoldIntelData.cart = nil
end

return T

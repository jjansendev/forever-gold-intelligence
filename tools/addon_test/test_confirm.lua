-- Server-confirmed outcomes (GI-035, GI-036, GI-076; P2-11) and the owned-auction unit price with
-- uncached item keys (ADD-006 / GI-031). The mock defers every outcome: tests fire the events.
local T = {}

function T._data()
  return { v = 1, t = MOCK.time, vendor = {},
    markets = {
      horde = { t = MOCK.time - 600, items = { [2589] = "120,110,40,130,", [6000] = "5000,4800,2,5200," },
                deals = {}, shopping = {}, watch = {}, recipes = {} },
    } }
end

local function calls(prefix)
  local n = {}
  for _, c in ipairs(MOCK.calls) do if c:sub(1, #prefix) == prefix then n[#n + 1] = c end end
  return n
end

local function setup()
  MOCK.items[2589] = { name = "Linen Cloth", sell = 13, stack = 20 }
  MOCK.items[6000] = { name = "Green Bracers", sell = 400, stack = 1, classID = 4 }
  MOCK.bags[0] = { [1] = { itemID = 2589, stackCount = 20, quality = 1 }, [2] = { itemID = 6000, stackCount = 1, quality = 2 } }
  fire("AUCTION_HOUSE_SHOW")
end

local function freshLinen(ns, unit)
  press(ns.ah.search, 2589)
  MOCK.commodity[2589] = { { unitPrice = unit or 110, quantity = 40 } }
  fire("COMMODITY_SEARCH_RESULTS_UPDATED", 2589)
end

function T.post_needing_confirmation_takes_one_more_press(ns)
  setup()
  freshLinen(ns)
  MOCK.bags[0][2] = nil
  MOCK.needsConfirm = true                                 -- PostCommodity returns needsConfirmation
  press(ns.postNext)
  expectEq(#calls("PostCommodity"), 1)
  expect(ns.sell.message:find("confirm"), ns.sell.message)
  expect(not ns.sell.posted[2589], "nothing counted")
  press(ns.postNext)                                       -- the confirm press
  expectEq(calls("ConfirmPostCommodity")[1], "ConfirmPostCommodity 0,1 2 20 110", "same item, duration, quantity, price")
  expectEq(#calls("PostCommodity"), 1, "not posted twice")
  fire("AUCTION_HOUSE_AUCTION_CREATED", 1)
  expectEq(ns.sell.posted[2589], 20, "counted after the AH confirms")
end

function T.post_warning_event_also_asks(ns)
  setup()
  freshLinen(ns)
  MOCK.bags[0][2] = nil
  press(ns.postNext)
  fire("AUCTION_HOUSE_POST_WARNING")
  expect(ns.sell.message:find("confirm"), ns.sell.message)
  press(ns.postNext)
  expectEq(#calls("ConfirmPostCommodity"), 1)
end

function T.post_error_and_timeout_count_nothing(ns)
  setup()
  freshLinen(ns)
  press(ns.postNext)                                       -- the bracers (search first)
  MOCK.itemResults[6000] = { { auctionID = 77, buyoutAmount = 4900, quantity = 1 } }
  fire("ITEM_SEARCH_RESULTS_UPDATED", { itemID = 6000 })
  press(ns.postNext)
  fire("AUCTION_HOUSE_POST_ERROR")
  expect(not ns.sell.posted[6000] and ns.sell.message:find("didn't post"), ns.sell.message)
  expect(not ns.sell.used[2], "the slot is free to try again")
  press(ns.postNext)
  advance(16)
  expect(not ns.sell.posted[6000] and ns.sell.message:find("No answer"), ns.sell.message)
end

function T.a_forbidden_post_counts_nothing_and_says_so(ns)
  setup()
  freshLinen(ns)
  MOCK.bags[0][2] = nil
  MOCK.forbid.PostCommodity = true
  press(ns.postNext)
  expect(ns.sell.message:find("blocked by the client"), ns.sell.message)
  expectEq(#ns.sell.acts, 0, "nothing waiting")
  expect(not ns.sell.posted[2589] and not ns.sell.used[1], "nothing counted, the slot stays free")
end

function T.cancel_reads_the_cost_first_and_waits_for_the_ah(ns)
  setup()
  local cancelled = {}
  C_AuctionHouse.GetCancelCost = function(id) return cancelled[id] and 0 or 75 end      -- gone once cancelled
  local orig = C_AuctionHouse.CancelAuction
  C_AuctionHouse.CancelAuction = function(id) cancelled[id] = true; return orig(id) end
  MOCK.owned = { { auctionID = 501, itemKey = { itemID = 2589 }, quantity = 20, buyoutAmount = 150, status = 0 } }
  fire("OWNED_AUCTIONS_UPDATED")
  freshLinen(ns, 120)
  press(ns.cancelNext)
  expectEq(calls("CancelAuction")[1], "CancelAuction 501")
  expect(ns.sell.message:find("Cancelling") and ns.sell.message:find("cancel cost"), "cost read before cancelling: " .. ns.sell.message)
  expectEq(#ns.cancelRows(), 0, "not offered twice while the AH answers")
  fire("AUCTION_HOUSE_SHOW_ERROR", 3)
  expect(ns.sell.message:find("didn't cancel"), ns.sell.message)
  expectEq(#ns.cancelRows(), 1, "an error puts it back")
  cancelled = {}
  press(ns.cancelNext)
  fire("AUCTION_CANCELED", 501)
  expect(ns.sell.message:find("^Cancelled") and ns.sell.message:find("cancel cost"), ns.sell.message)
end

function T.gear_buy_counts_only_when_the_ah_confirms(ns)
  setup()
  GoldIntelData.cart = { { k = "g1", id = 6000, q = 2, max = 5000, at = "horde", to = "", g = "upgrade" } }
  press(ns.ah.search, 6000, 5000)
  ns.ah.target.want = 2
  MOCK.itemResults[6000] = { { auctionID = 71, buyoutAmount = 4500, quantity = 1 }, { auctionID = 72, buyoutAmount = 4700, quantity = 1 },
                             { auctionID = 73, buyoutAmount = 4800, quantity = 1 } }
  fire("ITEM_SEARCH_RESULTS_UPDATED", { itemID = 6000 })
  press(ns.buyNext)
  expectEq(calls("PlaceBid")[1], "PlaceBid 71 4500")
  expect(ns.sell.message:find("Buying"), ns.sell.message)
  expect(not (GoldIntelDB.cartBought and GoldIntelDB.cartBought.g1), "the cart waits for the AH")
  fire("AUCTION_HOUSE_SHOW_ERROR", 1)                      -- sold to someone else / not enough gold
  expect(not (GoldIntelDB.cartBought and GoldIntelDB.cartBought.g1) and ns.sell.message:find("didn't go through"), ns.sell.message)
  expectEq(ns.ah.target.want, 2, "still want 2")
  press(ns.buyNext)
  expectEq(calls("PlaceBid")[2], "PlaceBid 71 4500", "the failed one can be tried again")
  fire("AUCTION_HOUSE_PURCHASE_COMPLETED", 71)
  expectEq(GoldIntelDB.cartBought.g1, 1, "counted once confirmed")
  expectEq(ns.ah.target.want, 1)
  press(ns.buyNext)
  expectEq(calls("PlaceBid")[3], "PlaceBid 72 4700")
  advance(16)                                              -- no answer
  expectEq(GoldIntelDB.cartBought.g1, 1, "an unanswered buy isn't counted")
  expect(ns.sell.message:find("not counted"), ns.sell.message)
  press(ns.buyNext)
  expectEq(calls("PlaceBid")[4], "PlaceBid 73 4800", "and isn't offered again")
  GoldIntelData.cart = nil
end

function T.commodity_quote_without_an_answer_gives_up(ns)
  setup()
  press(ns.ah.search, 2589, 100)
  MOCK.commodity[2589] = { { unitPrice = 95, quantity = 10 } }
  fire("COMMODITY_SEARCH_RESULTS_UPDATED", 2589)
  press(ns.buyNext)
  advance(16)
  expect(ns.sell.buy == nil and contains(MOCK.calls, "CancelCommoditiesPurchase"), "quote dropped")
  press(ns.buyNext)
  fire("COMMODITY_PRICE_UNAVAILABLE")
  expect(ns.sell.buy == nil and ns.sell.message:find("No price"), ns.sell.message)
end

function T.my_auctions_are_read_on_the_first_press(ns)
  setup()
  expectEq(ns.ah.nextLabel("Mine"), "Read my auctions")
  press(ns.cancelNext)
  expect(contains(MOCK.calls, "QueryOwnedAuctions"), "asked for the list")
  expect(not contains(MOCK.calls, "CancelAuction"), "nothing else")
  fire("OWNED_AUCTIONS_UPDATED")
  expect(ns.ah.nextLabel("Mine") ~= "Read my auctions", "known now")
end

-- ADD-006: a 20x commodity at 500c each with the item key not cached gave a unit price of 25c
function T.owned_commodity_price_when_the_item_key_isnt_cached(ns)
  setup()
  MOCK.keyUncached[2589] = true
  GoldIntelDB.items[2589] = { name = "Linen Cloth", stack = 20 }       -- catalogue: stackable
  MOCK.owned = { { auctionID = 9, itemKey = { itemID = 2589 }, quantity = 20, buyoutAmount = 500, status = 0 } }
  fire("OWNED_AUCTIONS_UPDATED")
  expectEq(ns.sell.owned[1].unit, 500, "per unit, from the catalogue's stack size")
  -- neither the key nor the catalogue knows the item yet: left out, then read again
  MOCK.items[7777] = { name = "Mystery Ore", stack = 20 }
  MOCK.keyUncached[7777] = true
  MOCK.owned[2] = { auctionID = 10, itemKey = { itemID = 7777 }, quantity = 20, buyoutAmount = 300, status = 0 }
  MOCK.items[7777].uncached = true                                   -- GetItemInfo has nothing either
  fire("OWNED_AUCTIONS_UPDATED")
  expectEq(#ns.sell.owned, 1, "never a guessed price")
  expectEq(ns.sell.ownedUnsure, 1)
  MOCK.keyUncached[7777], MOCK.items[7777].uncached = nil, nil
  fire("ITEM_KEY_ITEM_INFO_RECEIVED", 7777)
  advance(1)
  expectEq(#ns.sell.owned, 2, "read again once the client knows it")
  expectEq(ns.sell.owned[2].unit, 300)
  -- a gear stack of 1 never needed the flag
  expectEq(ns.ownedUnit({ quantity = 1, buyoutAmount = 4500, itemKey = { itemID = 6000 } }), 4500)
  -- a non-commodity stack: total / qty
  MOCK.keyUncached[6000] = nil
  MOCK.items[6000].stack = 1
  expectEq(ns.ownedUnit({ quantity = 5, buyoutAmount = 5000, itemKey = { itemID = 6000 } }), 1000)
end

-- GI-036: only what the game shows attached is credited
function T.mail_credits_only_what_was_attached(ns)
  MOCK.items[2589] = { name = "Linen Cloth" }
  MOCK.items[2772] = { name = "Iron Ore" }
  MOCK.player = "Mainguy"
  GoldIntelData.mailPlan = { id = 5, items = { { to = "Gearhead", id = 2772, q = 3 }, { to = "Gearhead", id = 2589, q = 25 } } }
  MOCK.bags[0] = { [1] = { itemID = 2589, stackCount = 20 }, [2] = { itemID = 2589, stackCount = 20 }, [3] = { itemID = 2772, stackCount = 10 } }
  fire("MAIL_SHOW")
  MOCK.attachFails[3] = true                               -- the split of 5 linen (3rd slot) didn't attach
  press(ns.sendNextMaterials)
  expect(contains(MOCK.calls, "ClearCursor"), "the split stack goes back, not left on the cursor")
  press(ns.sendNextMaterials)
  expect(contains(MOCK.calls, "SendMail Gearhead 2589x20,2772x3"), table.concat(MOCK.calls, " | "))
  fire("MAIL_SEND_SUCCESS")
  local sent = GoldIntelDB.mailSent.sent
  expectEq(sent["Gearhead:2589"], 20, "20 linen, not the 25 attempted")
  expectEq(sent["Gearhead:2772"], 3)
  fire("MAIL_SEND_SUCCESS")                               -- a mail you send by hand afterwards
  expectEq(sent["Gearhead:2589"], 20, "credits nothing")
end

return T

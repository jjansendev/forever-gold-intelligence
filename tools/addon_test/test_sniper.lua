-- Sniper: browse rounds, the three ways to profit, buying a hit with the normal one-press flow.
local T = {}

function T._data()
  return { v = 1, t = MOCK.time, vendor = {},
    markets = {
      horde = { t = MOCK.time - 600, items = { [2589] = "1200,1100,40,1300,", [2772] = "500,480,10,520,", [4306] = "3000,2900,0.2,3000," },
                deals = {}, shopping = {}, watch = {}, recipes = {} },
      neutral = { t = MOCK.time - 600, items = { [2772] = "2000,1900,3,2100,", [2589] = "1300,1250,5,1300," }, deals = {}, watch = {} },
    } }
end

local function key(id) return { itemID = id, itemLevel = 0, itemSuffix = 0, battlePetSpeciesID = 0 } end

local function setup()
  MOCK.items[2589] = { name = "Linen Cloth", sell = 13, stack = 20 }
  MOCK.items[2772] = { name = "Iron Ore", sell = 50, stack = 20 }
  MOCK.items[4306] = { name = "Silk Cloth", sell = 150, stack = 20 }
  MOCK.items[6000] = { name = "Bracers", sell = 4000, stack = 1 }
  for id, i in pairs(MOCK.items) do GoldIntelDB.items[id] = { name = i.name, sell = i.sell, stack = i.stack } end
  GoldIntelDB.settings.sniperMinProfit = 100
  GoldIntelDB.settings.autoScan = false
  MOCK.browse = {
    { itemKey = key(2589), minPrice = 600, totalQuantity = 30 },      -- resale: 54% under usual 1300, sells 40/day
    { itemKey = key(2772), minPrice = 450, totalQuantity = 12 },      -- flip: Neutral ~2100 -> 1785 after 15%
    { itemKey = key(4306), minPrice = 1000, totalQuantity = 5 },      -- under usual but sells 0.2/day: no
    { itemKey = key(6000), minPrice = 1500, totalQuantity = 1 },      -- vendor pays 40s
    { itemKey = key(3575), minPrice = 100, totalQuantity = 1 },       -- nothing known: no
  }
  fire("AUCTION_HOUSE_SHOW")
end

function T.values_the_three_ways(ns)
  setup()
  local v = ns.snipeValue(6000, 1500)
  expect(v.kind == "vendor" and v.profit == 2500 and v.max == 3999, "vendor pays 40s")
  local f = ns.snipeValue(2772, 450)
  expect(f.kind == "flip" and f.where == "Neutral AH" and f.profit == math.floor(2100 * 0.85 - 450), "flip to Neutral")
  local r = ns.snipeValue(2589, 600)
  expect(r.kind == "resale" and r.profit == math.floor(1300 * 0.95 - 600), "resale here")
  expect(ns.snipeValue(2589, 1000) == nil, "only 23% under usual: not a snipe (needs 40%)")
  expect(ns.snipeValue(4306, 1000) == nil, "sells too slowly")
  expect(r.max == math.floor(1300 * 0.95 / 1.2), "buys only while it still makes 20%")
end

function T.rounds_page_through_the_browse_list_and_repeat(ns)
  setup()
  ns.sniperStart()
  expect(contains(MOCK.calls, "SendBrowseQuery "), "browse query sent")
  fire("AUCTION_HOUSE_BROWSE_RESULTS_UPDATED")
  fire("AUCTION_HOUSE_BROWSE_RESULTS_ADDED")
  fire("AUCTION_HOUSE_BROWSE_RESULTS_ADDED")
  expectEq(ns.sniper.done, 5, "read all pages")
  local ids = {}
  for _, h in ipairs(ns.sniper.hits) do ids[h.id] = h.kind end
  expect(ids[2589] == "resale" and ids[2772] == "flip" and ids[6000] == "vendor" and not ids[4306] and not ids[3575], "three hits")
  expect(contains(MOCK.printed, "Snipe:"), "alerted")
  local n = 0
  for _, c in ipairs(MOCK.calls) do if c:find("^SendBrowseQuery") then n = n + 1 end end
  advance(4)
  local n2 = 0
  for _, c in ipairs(MOCK.calls) do if c:find("^SendBrowseQuery") then n2 = n2 + 1 end end
  expectEq(n2, n + 1, "next round after a short gap")
  table.remove(MOCK.browse, 4)                                  -- the bracers sold
  fire("AUCTION_HOUSE_BROWSE_RESULTS_UPDATED"); fire("AUCTION_HOUSE_BROWSE_RESULTS_ADDED")
  local still = false
  for _, h in ipairs(ns.sniper.hits) do if h.id == 6000 then still = true end end
  expect(not still, "a hit that's gone from the AH is dropped after the round")
  fire("AUCTION_HOUSE_CLOSED")
  expect(not ns.sniper.running, "stops when the AH closes")
end

function T.taking_a_hit_searches_then_buys_within_its_max(ns)
  setup()
  ns.sniperStart()
  fire("AUCTION_HOUSE_BROWSE_RESULTS_UPDATED"); fire("AUCTION_HOUSE_BROWSE_RESULTS_ADDED"); fire("AUCTION_HOUSE_BROWSE_RESULTS_ADDED")
  ns.ah.build()
  GoldIntelAHPanel.tabs:Select(5)
  expectEq(ns.ah.currentTab(), "Snipe")
  local top = ns.sniper.hits[1]
  GoldIntel_NextAction()                                       -- press 1: take the top hit (search)
  expect(contains(MOCK.calls, "SendSearchQuery " .. top.id), "searched the top hit")
  expect(ns.ah.target.max == top.max, "with its max price")
  MOCK.commodity[top.id] = { { unitPrice = top.price, quantity = 3 }, { unitPrice = top.max + 500, quantity = 50 } }
  fire("COMMODITY_SEARCH_RESULTS_UPDATED", top.id)
  GoldIntel_NextAction()                                       -- press 2: quote
  expect(contains(MOCK.calls, "StartCommoditiesPurchase " .. top.id .. " 3"), "only the units under the max")
  fire("COMMODITY_PRICE_UPDATED", top.price, top.price * 3)
  GoldIntel_NextAction()                                       -- press 3: confirm
  expect(contains(MOCK.calls, "ConfirmCommoditiesPurchase " .. top.id .. " 3"), "confirmed")
end

function T.one_round_per_press_when_the_client_requires_it(ns)
  setup()
  MOCK.blockBrowse = true
  ns.sniperStart()
  expect(ns.sniper.manual and ns.sell.message:find("one AH query per press"), "switched to manual")
  MOCK.blockBrowse = false
  ns.ah.build()
  GoldIntelAHPanel.tabs:Select(5)
  local before = #MOCK.calls
  advance(10)
  expectEq(#MOCK.calls, before, "nothing runs on its own in manual mode")
  GoldIntel_NextAction()
  expect(contains(MOCK.calls, "SendBrowseQuery "), "a press runs a round")
end

function T.right_click_ignores_an_item(ns)
  setup()
  ns.sniperStart()
  fire("AUCTION_HOUSE_BROWSE_RESULTS_UPDATED"); fire("AUCTION_HOUSE_BROWSE_RESULTS_ADDED"); fire("AUCTION_HOUSE_BROWSE_RESULTS_ADDED")
  ns.sniperIgnore(6000)
  for _, h in ipairs(ns.sniper.hits) do expect(h.id ~= 6000, "gone") end
  fire("AUCTION_HOUSE_BROWSE_RESULTS_UPDATED"); fire("AUCTION_HOUSE_BROWSE_RESULTS_ADDED"); fire("AUCTION_HOUSE_BROWSE_RESULTS_ADDED")
  for _, h in ipairs(ns.sniper.hits) do expect(h.id ~= 6000, "stays gone next round") end
  SlashCmdList.GOLDINTEL("snipe clear")
  expect(next(GoldIntelDB.settings.sniperIgnore) == nil, "cleared")
end

function T.app_settings_apply_once_then_slash_can_change_them(ns)
  GoldIntelData.snipe = { pct = 30, roi = 25, min_profit = 15000, sound = false, vendor = true, flip = true, resale = false, t = 100 }
  fire("ADDON_LOADED", "GoldIntel")
  local S = GoldIntelDB.settings
  expect(S.sniperPct == 30 and S.sniperRoi == 25 and S.sniperMinProfit == 15000 and S.sniperSound == false, "applied")
  expect(S.sniperKinds.resale == false, "kinds applied")
  S.sniperMinProfit = 100
  setup()
  S.sniperMinProfit = 100
  local v = ns.snipeValue(2589, 600)
  expect(v and v.kind == "flip", "resale switched off in the app: only the flip remains")
  SlashCmdList.GOLDINTEL("snipe pct 50")
  fire("ADDON_LOADED", "GoldIntel")
  expectEq(S.sniperPct, 50, "same app settings aren't re-applied over your slash change")
end

function T.cheap_trade_goods_count_by_the_stack(ns)
  setup()
  GoldIntelDB.settings.sniperMinProfit = 2000                  -- 20s for the whole hit
  -- Linen at 600: 505-635c a unit (flip or resale). One unit: under 20s. 30 listed: well over.
  expect(ns.snipeValue(2589, 600, 1) == nil, "one unit isn't worth 20s")
  local v = ns.snipeValue(2589, 600, 30)
  expect(v and v.profit >= 505 and v.lot == 30, "the stack is")
end

function T.added_pages_use_the_event_payload_and_status_explains(ns)
  setup()
  ns.sniperStart()
  local all = MOCK.browse
  MOCK.browse = { all[1], all[2] }
  fire("AUCTION_HOUSE_BROWSE_RESULTS_UPDATED")
  fire("AUCTION_HOUSE_BROWSE_RESULTS_ADDED", { all[3], all[4], all[5] })
  expectEq(ns.sniper.done, 5)
  local ids = {}
  for _, h in ipairs(ns.sniper.hits) do ids[h.id] = true end
  expect(ids[6000] and ids[2772], "hits from the added page too")
  expect(ns.sniperStatus():find("listings read"), ns.sniperStatus())
end

function T.perf_report(ns)
  setup()
  ns.ah.build(); GoldIntelAHPanel:Show(); ns.emit("AHPANEL"); advance(1)
  SlashCmdList.GOLDINTEL("perf")
  expect(contains(MOCK.printed, "AH panel refresh"), "timings printed")
end

function T.slash_settings(ns)
  SlashCmdList.GOLDINTEL("snipe min 1g 50s")
  expectEq(GoldIntelDB.settings.sniperMinProfit, 15000)
  SlashCmdList.GOLDINTEL("snipe pct 30")
  expectEq(GoldIntelDB.settings.sniperPct, 30)
  expectEq(ns.parseMoney("2g 3s 4c"), 20304)
  expect(ns.parseMoney("abc") == nil, "not money")
end

return T

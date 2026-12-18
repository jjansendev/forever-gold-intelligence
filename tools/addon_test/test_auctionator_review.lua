-- SPEC-2 review fixes (economist and reviewer): the leftover browse list, sold-out rows, age limits, clearing old
-- undercuts, a recipe's profit, negative suffixes. MOCK prices only. Rows carry an item level, as on Forever (C-111).
local T = {}
local HOUR = 3600

function T._data()
  return { v = 2, vm = 1, t = 1000, fees = { cut = { alliance = 0.05, horde = 0.05, neutral = 0.15 }, default = 0.15 },
           markets = { horde = { t = MOCK.time - 20 * HOUR, cur = 1,
                                 items = { [2772] = "700,700,5,700,", [2589] = "100,100,5,100,", [2996] = "900,900,5,900," },
                                 recipes = { [2963] = "200,300,2996,70,,0" } },
                       neutral = { t = MOCK.time - 20 * HOUR, cur = 1, items = {} } } }
end

local cbs
local function mock()
  cbs = {}
  Auctionator = { API = { v1 = { GetAuctionPriceByItemID = function() end, GetAuctionAgeByItemID = function() end,
                                 RegisterForDBUpdate = function(_, fn) cbs[#cbs + 1] = fn end } } }
end
local function row(id, price, qty, suffix)
  return { itemKey = { itemID = id, itemLevel = 5, itemSuffix = suffix or 0, battlePetSpeciesID = 0 }, minPrice = price,
           totalQuantity = qty == nil and 3 or qty }
end
local function guard(fn) return function(ns) Auctionator = nil; local ok, e = pcall(fn, ns); Auctionator = nil; if not ok then error(e, 0) end end end
local function rec(kind) return (GoldIntelDB.atr or {})[kind or "horde"] end
local function p(id, kind) return (rec(kind) or { p = {} }).p[id] end
local function ts(id, kind) return ((rec(kind) or {}).ts or {})[id] end
local function browseQuery() C_AuctionHouse.SendBrowseQuery({ searchString = "" }) end
local function openAt(where)
  MOCK.faction = "Horde"
  if where == "neutral" then MOCK.zone, MOCK.subzone = "Tanaris", "Gadgetzan" else MOCK.zone, MOCK.subzone = "Orgrimmar", "" end
  fire("AUCTION_HOUSE_SHOW")
end

-- ── 1: a browse list the client kept from an earlier visit is not a new observation ────────────────────
T.old_list_at_the_same_house_3_h_later_is_not_re_stamped = guard(function(ns)
  mock(); ns.auctionatorRegister(); openAt("horde")
  browseQuery()
  MOCK.browse = { row(2589, 100), row(2592, 200) }; MOCK.browseShown = 2
  fire("AUCTION_HOUSE_BROWSE_RESULTS_UPDATED")
  local t0 = ts(2589)
  expect(t0, "recorded after a browse query")
  fire("AUCTION_HOUSE_CLOSED"); advance(3 * HOUR)
  openAt("horde")                                              -- the client still holds the old list
  fire("AUCTION_HOUSE_BROWSE_RESULTS_UPDATED")                 -- e.g. a single-item search refreshing it
  expectEq(ts(2589), t0, "the old rows keep their old time")
  C_AuctionHouse.SendSearchQuery({ itemID = 2589 })           -- an item search is no browse query
  fire("AUCTION_HOUSE_BROWSE_RESULTS_UPDATED")
  expectEq(ts(2589), t0, "an item search does not make the list fresh")
  -- changed in round 2: right after a query the client still shows the OLD list until the answer arrives, so an
  -- UPDATED with the list unchanged is not the answer. (Accepted cost: a genuine repeat search whose answer is
  -- identical to the list shown keeps its older time.)
  MOCK.holdBrowse = true
  browseQuery(); fire("AUCTION_HOUSE_BROWSE_RESULTS_UPDATED")
  expectEq(ts(2589), t0, "a query whose answer has not come re-dates nothing")
  MOCK.browse = { row(2589, 100), row(2592, 210) }; MOCK.browseShown = 2        -- the answer
  fire("AUCTION_HOUSE_BROWSE_RESULTS_UPDATED")
  expect(ts(2589) > t0, "after the answer the same rows are new observations")
end)

T.old_list_at_the_neutral_house_is_not_filed_there = guard(function(ns)
  mock(); ns.auctionatorRegister(); openAt("horde")
  browseQuery()
  MOCK.browse = { row(2589, 100) }; MOCK.browseShown = 1
  fire("AUCTION_HOUSE_BROWSE_RESULTS_UPDATED")
  fire("AUCTION_HOUSE_CLOSED"); advance(HOUR)
  openAt("neutral")
  fire("AUCTION_HOUSE_BROWSE_RESULTS_UPDATED")
  fire("AUCTION_HOUSE_BROWSE_RESULTS_ADDED", { row(2592, 5) })
  expect(rec("neutral") == nil or next(rec("neutral").p) == nil, "nothing is filed under the other house before a query")
end)

T.a_second_scan_in_one_visit_gets_new_times_but_a_refresh_does_not = guard(function(ns)
  mock(); ns.auctionatorRegister(); openAt("horde")
  browseQuery(); fire("AUCTION_HOUSE_BROWSE_RESULTS_ADDED", { row(2589, 100) })
  local t0 = ts(2589)
  advance(600)
  fire("AUCTION_HOUSE_BROWSE_RESULTS_ADDED", { row(2589, 100) })      -- a refresh, no new query
  expectEq(ts(2589), t0, "a refresh keeps the old time")
  browseQuery(); fire("AUCTION_HOUSE_BROWSE_RESULTS_ADDED", { row(2589, 100) })
  expect(ts(2589) >= t0 + 600, "an identical row after a new query is a new observation")
end)

T.variants_stay_dropped_for_the_whole_visit_across_queries = guard(function(ns)
  mock(); ns.auctionatorRegister(); openAt("horde")
  browseQuery(); fire("AUCTION_HOUSE_BROWSE_RESULTS_ADDED", { row(2589, 100), row(2589, 50, 3, 7) })
  browseQuery(); fire("AUCTION_HOUSE_BROWSE_RESULTS_ADDED", { row(2589, 100) })
  expect(p(2589) == nil, "an ID seen as a variant stays out after the next query")
end)

T.the_sniper_query_goes_through_the_hook = guard(function(ns)
  mock(); ns.auctionatorRegister()
  MOCK.items[2589] = { name = "Linen Cloth", sell = 13, stack = 20 }
  GoldIntelDB.settings.autoScan = false
  openAt("horde")
  ns.shell.go("Snipe")
  -- changed in round 2: the client shows the old list until the answer comes (MOCK.holdBrowse), so the answer is set
  -- after the press
  MOCK.holdBrowse = true
  press(ns.sniperStart)
  MOCK.browse = { row(2589, 600) }; MOCK.browseShown = 1
  fire("AUCTION_HOUSE_BROWSE_RESULTS_UPDATED")
  expectEq(p(2589), 600, "recorded after Gold Intel's own browse query")
end)

-- ── 2: sold-out rows ───────────────────────────────────────────────────────────────────────────────────
T.rows_with_no_quantity_are_skipped = guard(function(ns)
  mock(); ns.auctionatorRegister(); openAt("horde")
  browseQuery()
  local noq = row(2772, 300); noq.totalQuantity = nil
  local secret = row(2996, 300, 777)                       -- a quantity the client marks secret
  local real = issecretvalue
  issecretvalue = function(v) return v == 777 end
  local ok = pcall(fire, "AUCTION_HOUSE_BROWSE_RESULTS_ADDED", { row(2589, 100, 0), noq, row(2592, 200, 1), secret })
  issecretvalue = real
  expect(ok, "no error")
  expect(p(2589) == nil, "a sold-out row (quantity 0) is not a price")
  expect(p(2772) == nil, "a row with no readable quantity is not a price")
  expect(p(2996) == nil, "a secret quantity is not readable: not a price")
  expectEq(p(2592), 200)
end)

-- ── 6: a negative suffix is a variant too ──────────────────────────────────────────────────────────────
T.a_negative_suffix_is_a_variant = guard(function(ns)
  mock(); ns.auctionatorRegister(); openAt("horde")
  browseQuery()
  fire("AUCTION_HOUSE_BROWSE_RESULTS_ADDED", { row(2589, 100, 3, -5) })
  expect(p(2589) == nil, "random-suffix gear (negative suffix) is not the base price")
end)

-- ── 9: a search that stores nothing leaves an old record as it was ─────────────────────────────────────
T.a_search_that_stores_nothing_leaves_an_old_record_untouched = guard(function(ns)
  mock(); ns.auctionatorRegister()
  GoldIntelDB.atr = { horde = { t = 5, n = 1, p = { [2589] = 95 } } }
  openAt("horde"); browseQuery()
  fire("AUCTION_HOUSE_BROWSE_RESULTS_ADDED", { row(2592, 100, 0) })
  expect(rec().ts == nil, "no ts table is added to an older record by a search that stored nothing")
  expectEq(rec().t, 5)
  GoldIntelDB.atr = nil
  fire("AUCTION_HOUSE_BROWSE_RESULTS_ADDED", { row(2592, 100, 0) })
  expect(GoldIntelDB.atr == nil or GoldIntelDB.atr.horde == nil, "and no empty record is made")
end)

-- ── 3: age limits ──────────────────────────────────────────────────────────────────────────────────────
local function keep(id, price, ageSec, kind)
  kind = kind or "horde"
  GoldIntelDB.atr = GoldIntelDB.atr or {}
  local r = GoldIntelDB.atr[kind] or { t = MOCK.time, n = 0, p = {}, ts = {} }
  GoldIntelDB.atr[kind] = r
  r.p[id], r.ts[id], r.n = price, MOCK.time - ageSec, (r.n or 0) + 1
end
local function line(lines, label)
  for _, l in ipairs(lines) do if l[1] and l[1]:find(label, 1, true) then return l end end
end

T.a_kept_price_over_12_h_does_not_override_the_app_or_feed_a_net = guard(function(ns)
  keep(2772, 50, 13 * HOUR); GoldIntelData.markets.horde.t = MOCK.time - 20 * HOUR
  expect(ns.auctionatorNewer(2772, "horde") == nil, "13 h old: no override")
  local lines = ns.tooltipLines(2772, 1)
  expect(line(lines, "Your Auctionator scan") == nil, "no override line")
  keep(2772, 50, 11 * HOUR)
  expect(line(ns.tooltipLines(2772, 1), "Your Auctionator scan"), "11 h old: it may override the older app price")
end)

T.an_old_kept_price_shows_as_a_price_line_with_age_and_old_but_no_net = guard(function(ns)
  keep(4306, 777, 13 * HOUR)
  local lines = ns.tooltipLines(4306, 1)
  local l = line(lines, "Auctionator price")
  expect(l and l[2]:find(ns.money(777), 1, true) and l[2]:find("13 h ago", 1, true) and l[2]:find("old", 1, true), l and l[2] or "none")
  expect(line(lines, "Net if sold here") == nil, "no net on a price over 12 h old")
  keep(4306, 777, 2 * HOUR)
  l = line(ns.tooltipLines(4306, 1), "Auctionator price")
  expect(l and not l[2]:find("old", 1, true), "2 h old: no old badge")
  expect(line(ns.tooltipLines(4306, 1), "Net if sold here"), "a net")
end)

T.crafts_treat_a_kept_price_over_12_h_as_no_price_and_label_the_age = guard(function(ns)
  keep(55555, 20, 13 * HOUR)
  local price = ns.reagentPrice(55555, "horde")
  expect(price == nil, "no price for a craft")
  keep(55555, 20, 3 * HOUR)
  local pr, src = ns.reagentPrice(55555, "horde")
  expectEq(pr, 20)
  expect(src:find("Auctionator scan", 1, true) and src:find("3 h ago", 1, true), src)
end)

T.the_undercut_check_uses_kept_prices_up_to_15_min = guard(function(ns)
  mock(); ns.auctionatorRegister(); openAt("horde")
  MOCK.items[2589] = { name = "Linen Cloth", sell = 13 }
  local function owned() MOCK.owned = { { auctionID = 1, itemKey = { itemID = 2589 }, quantity = 10, buyoutAmount = 1000, status = 0 } }
    fire("OWNED_AUCTIONS_UPDATED"); advance(2) end
  owned()
  keep(2589, 90, 20 * 60)
  ns.checkWithAuctionator()
  expectEq(#ns.ah.undercuts, 0, "a 20 min old price is not used")
  keep(2589, 90, 10 * 60)
  ns.checkWithAuctionator()
  expectEq(#ns.ah.undercuts, 1, "a 10 min old price is")
end)

-- ── 4: an old undercut clears after a fresher check, a live result never does ─────────────────────────
T.an_old_undercut_clears_but_a_live_search_result_is_never_cleared = guard(function(ns)
  mock(); ns.auctionatorRegister(); openAt("horde")
  local A = ns.ah
  ns.applyAuctionatorLowest({ [1] = 100, [2] = 100, [3] = 100 }, { [1] = 90, [2] = 90, [3] = 90 })
  expectEq(A.others[1], 90)
  A.results[2] = { t = ns.now(), lowest = 90 }; A.others[2] = 90                   -- a live search result
  A.browseAt = A.browseAt or {}; A.browseAt[3] = ns.now(); A.others[3] = 90          -- a browse check
  ns.applyAuctionatorLowest({ [1] = 100, [2] = 100, [3] = 100 }, { [1] = 120, [2] = 120, [3] = 120 })
  expect(A.others[1] == nil, "the old undercut clears: the fresher check is not under")
  expectEq(A.others[2], 90, "a live search result stays")
  expectEq(A.others[3], 90, "a browse check stays")
  ns.applyAuctionatorLowest({ [1] = 100 }, { [1] = 80 })
  expectEq(A.others[1], 80)
  ns.applyAuctionatorLowest({ [1] = 100 }, {})                                      -- no kept price within 15 min: unknown
  expect(A.others[1] == nil, "unknown clears the old warning, it is not kept as true")
  for _, u in ipairs(A.undercuts) do expect(u.id ~= 1, "and it is no longer an undercut") end
end)

-- ── 5: a recipe's profit comes from the in-game breakdown only when it used a kept price ──────────────
T.an_unrelated_search_leaves_a_recipes_profit_alone = guard(function(ns)
  local c = ns.char(); c.recipes = { [2963] = { reagents = { { 2589, 2 } }, out = 2996, qmin = 1, qmax = 1 } }
  GoldIntelData.markets.horde.items[2589] = "50,50,5,50,"
  GoldIntelData.markets.horde.items[2996] = "900,900,5,900,"
  GoldIntelData.markets.horde.recipes = { [2963] = "500,300,2996," }                 -- the app prices it: profit 300
  local before, est0 = ns.recipeProfit(2963, "horde")
  expectEq(before, 300, "the app's profit")
  expect(not est0, "from the app")
  keep(9999, 5, 60)                                                              -- an unrelated item, searched just now
  GoldIntelData.markets.horde.t = MOCK.time - 5 * HOUR
  local after, est1 = ns.recipeProfit(2963, "horde")
  expectEq(after, before, "profit unchanged")
  expectEq(est1, est0)
  keep(2589, 40, 60)                                                             -- a reagent of the recipe: now it counts
  local p2, est2 = ns.recipeProfit(2963, "horde")
  expect(est2 and p2 ~= 300, "the in-game breakdown comes first once one of its prices is from the kept scan")
end)

-- ═══ round 2 ═══════════════════════════════════════════════════════════════════════════════════════════
local MIN = 60
local function strip(s) return (tostring(s):gsub("|c%x%x%x%x%x%x%x%x", ""):gsub("|r", "")) end
local function own(ns, unit)
  MOCK.items[2589] = { name = "Linen Cloth", sell = 13 }
  -- cloth is a commodity: buyoutAmount is per unit (Data.lua ns.ownedAuctionPrice)
  MOCK.owned = { { auctionID = 1, itemKey = { itemID = 2589 }, quantity = 10, buyoutAmount = unit or 100, status = 0 } }
  fire("OWNED_AUCTIONS_UPDATED"); advance(2)
end

-- 1: the newest reading wins
T.r2_an_old_live_reading_does_not_block_a_fresh_kept_undercut = guard(function(ns)
  mock(); ns.auctionatorRegister(); openAt("horde"); own(ns)
  local A = ns.ah
  A.results[2589] = { id = 2589, t = ns.now() - 5 * HOUR, lowest = 100, others = {} }
  A.browseAt = A.browseAt or {}; A.browseAt[2589] = ns.now() - 4 * HOUR
  ns.applyAuctionatorLowest({ [2589] = 100 }, { [2589] = 90 }, { [2589] = ns.now() - MIN })
  expectEq(A.others[2589], 90, "a 4 h old reading does not block a kept price from a minute ago")
  expectEq(#A.undercuts, 1)
end)

T.r2_a_current_live_reading_newer_than_the_kept_price_stays = guard(function(ns)
  mock(); ns.auctionatorRegister(); openAt("horde"); own(ns)
  local A = ns.ah
  A.results[2589] = { id = 2589, t = ns.now() - MIN, lowest = 95, others = {} }; A.others[2589] = 95
  ns.applyAuctionatorLowest({ [2589] = 100 }, { [2589] = 120 }, { [2589] = ns.now() - 5 * MIN })
  expectEq(A.others[2589], 95, "a live reading from 1 min ago beats a kept price from 5 min ago")
  -- changed in round 3: a newer kept price does not replace it either (posting and cancelling trust A.others by the
  -- age of the search; both reviews found a kept price cancelling an auction that way)
  ns.applyAuctionatorLowest({ [2589] = 100 }, { [2589] = 120 }, { [2589] = ns.now() - 10 })
  expectEq(A.others[2589], 95, "and a kept price from 10 s ago")
end)

-- 2: the 15 min limit holds when the warning is read
T.r2_a_kept_warning_is_ignored_once_over_15_minutes_without_a_new_check = guard(function(ns)
  mock(); ns.auctionatorRegister(); openAt("horde")
  local A = ns.ah
  A.mine[2589] = 100
  ns.applyAuctionatorLowest({ [2589] = 100 }, { [2589] = 90 }, { [2589] = ns.now() - MIN })
  expectEq(ns.undercutCount(), 1, "raised")
  advance(16 * MIN)
  local rows = ns.ahRows("Mine")
  expect(A.others[2589] == nil and #A.undercuts == 0, "dropped when read after 16 min")
  expectEq((ns.undercutCount()), 0)
  expect(ns.postLowest(2589) == nil, "and not a price to post against")
  for _, r in ipairs(rows or {}) do expect(r.id ~= 2589, "no undercut row for it") end
end)

-- 3: withdrawing a variant is no observation
T.r2_withdrawing_a_variant_does_not_move_t_or_add_ts = guard(function(ns)
  mock(); ns.auctionatorRegister()
  GoldIntelDB.atr = { horde = { t = 5, n = 2, p = { [2589] = 95, [2592] = 40 } } }
  openAt("horde"); browseQuery()
  fire("AUCTION_HOUSE_BROWSE_RESULTS_ADDED", { row(2589, 100, 3, 7) })
  expectEq(rec().t, 5, "t unchanged")
  expect(rec().ts == nil, "still no ts")
  expect(rec().p[2589] == nil and rec().p[2592] == 40, "the variant's ID was withdrawn")
end)

-- 4: a query is answered by a changed list or an ADDED page
T.r2_old_list_at_the_other_house_waits_for_the_answer = guard(function(ns)
  mock(); ns.auctionatorRegister(); openAt("horde")
  browseQuery(); MOCK.browse = { row(2589, 100), row(2592, 200) }; MOCK.browseShown = 2
  fire("AUCTION_HOUSE_BROWSE_RESULTS_UPDATED")
  fire("AUCTION_HOUSE_CLOSED"); advance(3 * HOUR)
  openAt("neutral"); MOCK.holdBrowse = true
  browseQuery()                                                    -- the client still shows the horde list
  fire("AUCTION_HOUSE_BROWSE_RESULTS_UPDATED")
  expect(p(2589, "neutral") == nil, "the unchanged old list is not an answer")
  MOCK.browse = { row(2589, 150) }; MOCK.browseShown = 1           -- the answer
  fire("AUCTION_HOUSE_BROWSE_RESULTS_UPDATED")
  expectEq(p(2589, "neutral"), 150, "the answer is filed")
end)

T.r2_a_failed_query_then_an_item_search_records_nothing = guard(function(ns)
  mock(); ns.auctionatorRegister(); openAt("horde")
  browseQuery(); MOCK.browse = { row(2589, 100) }; MOCK.browseShown = 1
  fire("AUCTION_HOUSE_BROWSE_RESULTS_UPDATED")
  fire("AUCTION_HOUSE_CLOSED"); advance(3 * HOUR)
  openAt("neutral"); MOCK.holdBrowse = true
  browseQuery(); fire("AUCTION_HOUSE_BROWSE_FAILURE"); advance(5 * MIN)
  C_AuctionHouse.SendSearchQuery({ itemID = 2589 })
  MOCK.browse = { row(2589, 100), row(2592, 7) }; MOCK.browseShown = 2        -- even a list that differs
  fire("AUCTION_HOUSE_BROWSE_RESULTS_UPDATED")
  expect(p(2589, "neutral") == nil, "after a failure nothing is accepted until the next query")
  browseQuery(); MOCK.browse = { row(2589, 120) }; MOCK.browseShown = 1
  fire("AUCTION_HOUSE_BROWSE_RESULTS_UPDATED")
  expectEq(p(2589, "neutral"), 120, "the next query accepts again")
  -- changed in round 3: a dropped message no longer stops the recording (it doesn't say which request was dropped);
  -- see r3_a_dropped_message_does_not_end_a_scan
end)

T.r2_same_house_later_an_unchanged_list_is_ignored_but_an_added_page_is_the_answer = guard(function(ns)
  mock(); ns.auctionatorRegister(); openAt("horde")
  browseQuery(); MOCK.browse = { row(2589, 100) }; MOCK.browseShown = 1
  fire("AUCTION_HOUSE_BROWSE_RESULTS_UPDATED")
  local t0 = ts(2589)
  fire("AUCTION_HOUSE_CLOSED"); advance(3 * HOUR)
  openAt("horde"); MOCK.holdBrowse = true
  browseQuery(); fire("AUCTION_HOUSE_BROWSE_RESULTS_UPDATED")
  expectEq(ts(2589), t0, "the unchanged list keeps its old time (a genuine identical answer does too: accepted cost)")
  fire("AUCTION_HOUSE_BROWSE_RESULTS_ADDED", { row(2589, 100) })
  expect(ts(2589) > t0, "an ADDED page shows the answer has arrived")
end)

-- 5: your own newer live search beats a kept price
T.r2_a_newer_live_search_beats_a_kept_price = guard(function(ns)
  ns.char().recipes = { [2963] = { reagents = { { 2589, 2 } }, out = 2996, qmin = 1, qmax = 1 } }
  GoldIntelData.markets.horde.items[2589] = "100,100,5,100,"
  MOCK.faction = "Horde"
  keep(2589, 100, 11 * HOUR); ns.data.seen(2589, 400, "horde")
  expect(ns.auctionatorNewer(2589, "horde") == nil, "no override of a live search made later")
  expectEq((ns.reagentPrice(2589, "horde")), 400, "the live price, not the older kept one")
  for _, l in ipairs(ns.tooltipLines(2589, 1)) do expect(not (l[1] and l[1]:find("Your Auctionator scan", 1, true)), "no kept line") end
end)

-- 6: mixed ages
T.r2_app_prices_carry_their_age_in_the_label = guard(function(ns)
  local _, src = ns.reagentPrice(2589, "horde")
  expect(src:find("^AH, ") and src:find("ago", 1, true), src)
end)

T.r2_mixed_ages_use_the_apps_profit_not_a_blend = guard(function(ns)
  ns.char().recipes = { [2963] = { reagents = { { 2589, 2 } }, out = 2996, qmin = 1, qmax = 1 } }
  GoldIntelData.markets.horde.t = MOCK.time - 120 * HOUR; GoldIntelData.t = MOCK.time - 120 * HOUR
  keep(2996, 1800, 5 * MIN)
  local p, est = ns.recipeProfit(2963, "horde")
  expectEq(p, 300, "the app's profit when the app's own prices are old")
  expect(not est)
  GoldIntelData.markets.horde.recipes = {}
  local p2, est2 = ns.recipeProfit(2963, "horde")
  expect(p2 and est2, "no app profit: the estimate")
  local text = table.concat(ns.breakdownText(ns.recipeBreakdown(2963, "horde"), "horde"), "\n")
  expect(text:find("ago", 1, true), "with its ages shown: " .. text)
end)

T.r2_an_estimate_row_shows_no_app_badge_or_caution = guard(function(ns)
  ns.char().recipes = { [2963] = { reagents = { { 2589, 2 } }, out = 2996, qmin = 1, qmax = 1 } }
  GoldIntelData.markets.horde.t = MOCK.time - HOUR; GoldIntelData.t = MOCK.time - HOUR
  GoldIntelData.markets.horde.recipes = { [2963] = "200,300,2996,70,,0" }
  keep(2589, 40, 5 * MIN)
  C_TradeSkillUI.GetAllRecipeIDs = function() return { 2963 } end
  C_TradeSkillUI.GetRecipeInfo = function() return { learned = true, name = "Bolt" } end
  local rows
  local ol = ns.ui.list
  ns.ui.list = function(...) local l = ol(...); local o = l.SetRows; l.SetRows = function(s, x, ...) rows = x; return o(s, x, ...) end; return l end
  GoldIntelDB.settings.profPanel = true
  fire("TRADE_SKILL_SHOW"); advance(1); MOCK.faction = "Horde"
  ns.char().recipes = { [2963] = { reagents = { { 2589, 2 } }, out = 2996, qmin = 1, qmax = 1 } }
  ns.refreshProfPanel()
  ns.ui.list = ol
  expect(rows and rows[1], "a row")
  local right = strip(rows[1].right)
  expect(right:find("est.", 1, true), "it is an estimate: " .. right)
  expect(not right:find("%d%d%%") and not right:find("conf", 1, true), "no app confidence badge: " .. right)
  for _, l in ipairs(rows[1].tip or {}) do expect(not tostring(l):find("Caution", 1, true), "no app caution: " .. tostring(l)) end
end)

-- 7: a lone high kept output price is capped by the existing rule
T.r2_a_lone_high_kept_output_price_is_capped_at_the_median = guard(function(ns)
  ns.char().recipes = { [2963] = { reagents = { { 2589, 2 } }, out = 2996, qmin = 1, qmax = 1 } }
  keep(2996, 50000, MIN)
  local b = ns.recipeBreakdown(2963, "horde")
  expectEq(b.value, 900, "capped at the 900c median")
  expect(b.valueSrc:find("median", 1, true), b.valueSrc)
  ns.char().recipes[2964] = { reagents = { { 2589, 2 } }, out = 4306, qmin = 1, qmax = 1 }
  keep(4306, 50000, MIN)                                            -- no median known for it: the price stays
  local b2 = ns.recipeBreakdown(2964, "horde")
  expectEq(b2.value, 50000)
  expect(b2.valueSrc:find("your Auctionator scan, ", 1, true) and not b2.valueSrc:find("capped", 1, true), b2.valueSrc)
end)

-- 8: the undercut screens agree
T.r2_a_kept_undercut_shows_on_mine_and_counts_as_not_checked_never_cancels = guard(function(ns)
  mock(); ns.auctionatorRegister(); openAt("horde"); own(ns)
  keep(2589, 90, 2 * MIN)
  ns.checkWithAuctionator()
  local g = ns.mineRows()[1]
  expectEq(g.state, "unchecked", "a kept price is not a reading")
  expect(ns.priceAge(2589) == nil, "it does not set the price age")
  expectEq(#ns.cancelRows(), 0, "and never leads to a cancel row")
  local row
  for _, r in ipairs(ns.ahRows("Mine")) do if r.id == 2589 then row = r end end
  local txt = strip((row.right or "") .. " " .. (row.note or ""))
  expect(txt:find("Auctionator scan 2 min ago: 90c", 1, true) and txt:find("search to confirm", 1, true), txt)
  expect(ns.uncheckedCount() == 1)
  ns.toggleUI("Home")
  expectEq(strip(GoldIntelFrame.badges.under.label:GetText()), "1 not checked")
  local home = ns.shell.page("Home").tile.undercut
  local t = strip(home.value and home.value:GetText() or home.big and home.big:GetText() or "")
  expect(t:find("1 not checked", 1, true) and not t:find("none", 1, true), "Home: " .. t)
end)

-- 10: a query sent before our SHOW handler is kept; CLOSED resets
T.r2_a_query_sent_before_our_show_handler_is_kept_and_closed_resets = guard(function(ns)
  mock(); ns.auctionatorRegister()
  browseQuery(); openAt("horde")
  MOCK.browse = { row(2589, 100) }; MOCK.browseShown = 1
  fire("AUCTION_HOUSE_BROWSE_RESULTS_UPDATED")
  expectEq(p(2589), 100, "recorded")
  fire("AUCTION_HOUSE_CLOSED"); openAt("horde")
  MOCK.browse = { row(2592, 5) }; MOCK.browseShown = 1
  fire("AUCTION_HOUSE_BROWSE_RESULTS_UPDATED")
  expect(p(2592) == nil, "CLOSED forgot the query")
end)

T.r2_gi_price_shows_the_hooks_and_sold_out_rows = guard(function(ns)
  mock(); ns.auctionatorRegister(); openAt("horde"); browseQuery()
  fire("AUCTION_HOUSE_BROWSE_RESULTS_ADDED", { row(2589, 100, 0) })
  local all = table.concat(ns.debugPrice("2589"), "\n")
  expect(all:find("hooks", 1, true) and all:find("sold out", 1, true), all)
end)

-- ═══ round 3 (second recheck by both reviewers) ═══════════════════════════════════════════════════════
-- a search of yours (others' cheapest `lowest`, nil: nobody) `ago` seconds ago, then a kept price 1 min old
local function searched(ns, lowest, ago)
  local A = ns.ah
  A.results[2589] = { id = 2589, t = ns.now() - ago, lowest = lowest or 100, others = {} }
  A.others[2589], A.othersLong[2589], A.othersShort[2589] = lowest, lowest or false, 0
end
local function mineState(ns) advance(1); for _, g in ipairs(ns.mineRows()) do if g.id == 2589 then return g.state end end end

T.r3_a_newer_kept_price_never_cancels_after_a_search = guard(function(ns)
  mock(); ns.auctionatorRegister(); openAt("horde"); own(ns)
  searched(ns, 120, 5 * MIN)
  expectEq(mineState(ns), "lowest")
  keep(2589, 90, MIN); ns.checkWithAuctionator()
  expectEq(mineState(ns), "lowest", "the search from 5 min ago stands")
  expectEq(#ns.cancelRows(), 0, "no cancel row")
  MOCK.calls = {}
  press(ns.cancelNext)
  for _, c in ipairs(MOCK.calls) do expect(not c:find("CancelAuction", 1, true), "nothing is cancelled: " .. c) end
end)

T.r3_a_kept_price_does_not_erase_a_competitor_your_search_found = guard(function(ns)
  mock(); ns.auctionatorRegister(); openAt("horde"); own(ns)
  searched(ns, 100, 5 * MIN)
  expectEq(mineState(ns), "matched")
  keep(2589, 100, MIN); ns.checkWithAuctionator()                    -- maybe your own auction
  expectEq(mineState(ns), "matched", "the tie stays")
  searched(ns, 98, 90)
  keep(2589, 100, 30); ns.checkWithAuctionator()
  expectEq((ns.postLowest(2589)), 98, "the price to post against stays the competitor's")
end)

T.r3_an_old_search_is_replaced_whole = guard(function(ns)
  mock(); ns.auctionatorRegister(); openAt("horde"); own(ns)
  searched(ns, 120, 20 * MIN); ns.ah.othersShort[2589] = 2
  keep(2589, 90, MIN); ns.checkWithAuctionator()
  expectEq(ns.ah.others[2589], 90)
  expect(ns.ah.othersLong[2589] == nil and ns.ah.othersShort[2589] == nil, "nothing of the old search is left beside it")
  expectEq(mineState(ns), "unchecked")
  expectEq(#ns.cancelRows(), 0)
end)

T.r3_reopening_the_house_keeps_what_a_current_search_found = guard(function(ns)
  mock(); ns.auctionatorRegister(); openAt("horde"); own(ns)
  searched(ns, 90, MIN)
  expectEq(mineState(ns), "undercut")
  fire("AUCTION_HOUSE_CLOSED"); advance(MIN); openAt("horde"); own(ns)
  expectEq(mineState(ns), "undercut", "not 'you're the cheapest' because the price was forgotten")
  ns.ah.browseAt[2589] = ns.now()
  fire("AUCTION_HOUSE_CLOSED"); openAt("neutral")
  expect(ns.ah.others[2589] == nil and ns.priceAge(2589) == nil, "another house: neither the price nor its age")
end)

T.r3_a_dropped_message_does_not_end_a_scan = guard(function(ns)
  mock(); ns.auctionatorRegister(); openAt("horde"); browseQuery()
  fire("AUCTION_HOUSE_BROWSE_RESULTS_ADDED", { row(2589, 100) })
  fire("AUCTION_HOUSE_THROTTLED_MESSAGE_DROPPED")                      -- some click of yours, not the scan
  fire("AUCTION_HOUSE_BROWSE_RESULTS_ADDED", { row(2592, 200) })
  expectEq(p(2592), 200, "the rest of the scan is kept")
  browseQuery(); fire("AUCTION_HOUSE_THROTTLED_MESSAGE_DROPPED")       -- before the first answer
  fire("AUCTION_HOUSE_BROWSE_RESULTS_ADDED", { row(2772, 300) })
  expectEq(p(2772), 300)
end)

T.r3_an_item_search_refreshing_the_old_list_is_not_the_answer = guard(function(ns)
  mock(); ns.auctionatorRegister(); openAt("horde")
  browseQuery(); MOCK.browse = { row(2589, 100), row(2592, 200), row(2772, 300) }; MOCK.browseShown = 3
  fire("AUCTION_HOUSE_BROWSE_RESULTS_UPDATED")
  fire("AUCTION_HOUSE_CLOSED"); advance(HOUR); openAt("neutral"); MOCK.holdBrowse = true
  browseQuery()                                                    -- dropped or still waiting: the horde list is shown
  C_AuctionHouse.SendSearchQuery({ itemID = 2589 })
  MOCK.browse = { row(2589, 80), row(2592, 200), row(2772, 300) }
  fire("AUCTION_HOUSE_BROWSE_RESULTS_UPDATED")
  C_AuctionHouse.SendSearchQuery({ itemID = 2592 })                -- a second one, over the refreshed list
  MOCK.browse = { row(2589, 80), row(2592, 150), row(2772, 300) }
  fire("AUCTION_HOUSE_BROWSE_RESULTS_UPDATED")
  expect(rec("neutral") == nil or next(rec("neutral").p) == nil, "the horde list is not filed under neutral")
  MOCK.browse = { row(2589, 80), row(2592, 150), row(2772, 310) }  -- an item nobody searched changed: the answer
  fire("AUCTION_HOUSE_BROWSE_RESULTS_UPDATED")
  expectEq(p(2772, "neutral"), 310)
end)

T.r3_a_query_from_long_before_the_visit_is_forgotten_at_show = guard(function(ns)
  mock(); ns.auctionatorRegister()
  browseQuery(); advance(MIN); openAt("horde")
  fire("AUCTION_HOUSE_BROWSE_RESULTS_ADDED", { row(2589, 100) })
  expect(p(2589) == nil, "not this visit's query")
end)

T.r3_an_app_output_value_is_never_labelled_as_your_search = guard(function(ns)
  ns.char().recipes = { [2963] = { reagents = { { 2589, 2 } }, out = 2996, qmin = 1, qmax = 1 } }
  GoldIntelData.markets.horde.t = MOCK.time - 120 * HOUR; GoldIntelData.t = MOCK.time - 120 * HOUR
  MOCK.faction = "Horde"
  -- you just searched the output and it costs more than the app's value (a cheaper one replaces that value, under its
  -- own label: test_craft_one_profit)
  ns.data.seen(2996, 950, "horde")
  keep(2589, 40, 5 * MIN)
  local b = ns.recipeBreakdown(2963, "horde")
  expectEq(b.value, 900, "the app's market value")
  expect(b.valueSrc:find("^AH, 5 days ago"), b.valueSrc)
  expect(not b.fresh, "a 5 day old value is not fresh")
  local profit, est = ns.recipeProfit(2963, "horde")
  expect(profit == 300 and not est, "the app's profit stands")
end)

T.r3_an_app_price_is_dated_by_its_own_age = guard(function(ns)
  GoldIntelData.vm = 1; GoldIntelData.t = MOCK.time - HOUR
  GoldIntelData.markets.horde.t = MOCK.time - HOUR
  GoldIntelData.markets.horde.items[2589] = "100,100,5,100,,,,,," .. (3 * 24 * 60)      -- read 3 days before the file
  local _, src, age = ns.reagentPrice(2589, "horde")
  expect(src:find("^AH, 3 days ago"), src)
  expect(age > 12 * HOUR, "and it is not fresh")
end)

T.r3_the_suggested_price_never_uses_a_kept_price = guard(function(ns)
  mock(); ns.auctionatorRegister(); openAt("horde"); own(ns)
  GoldIntelData.markets.horde.items[2589] = "130,110,5,130,"
  local before = ns.postPrice(2589, "horde").price
  keep(2589, 90, MIN); ns.checkWithAuctionator()                     -- never searched
  expectEq(ns.ah.others[2589], 90, "the scan's warning is there")
  local s = ns.postPrice(2589, "horde")
  expectEq(s.price, before, "the suggestion does not move")
  expect(s.why:find("not searched this visit", 1, true), s.why)
  -- a search 20 min ago found 98; then a kept price equal to yours, maybe your own auction
  ns.data.seen(2589, 98, "horde"); searched(ns, 98, 20 * MIN)
  before = ns.postPrice(2589, "horde").price
  keep(2589, 100, MIN); ns.checkWithAuctionator()
  s = ns.postPrice(2589, "horde")
  expectEq(s.price, before, "still the last known competitor")
  expect(not s.why:find("nobody else", 1, true), s.why)
  expect(s.why:find("not checked in the last 15 minutes", 1, true), s.why)
end)

T.r3_the_tooltip_never_shows_a_kept_price_as_your_search = guard(function(ns)
  mock(); ns.auctionatorRegister(); openAt("horde"); own(ns)
  searched(ns, 120, 20 * MIN)
  keep(2589, 90, MIN); ns.checkWithAuctionator()
  expectEq(ns.ah.others[2589], 90)
  local lines = ns.fallbackLines(2589, 1, "horde")
  expect(line(lines, "Lowest (search here)") == nil, "90c came from the scan, not your search")
  expect(line(lines, "Auctionator price"), "it is shown as Auctionator's")
end)

T.r3_home_says_not_checked_before_your_auction_list_is_read = guard(function(ns)
  mock(); ns.auctionatorRegister(); openAt("horde")
  ns.char().inventory = { auctions = { list = { { id = 2589 } } } }
  local function home() return strip(ns.shell.page("Home").tile.undercut.value:GetText()) end
  ns.toggleUI("Home")
  expectEq(home(), "not checked", "a listing is known, its competition is not")
  expectEq(strip(GoldIntelFrame.badges.under.label:GetText()), "not checked")
  fire("AUCTION_HOUSE_CLOSED"); advance(1)                          -- the window closes with the AH: open it again
  GoldIntelFrame:Show(); ns.shell.go("Home"); ns.shell.refresh()
  expectEq(home(), "not checked", "Home still says so away from the AH")
  local bd = GoldIntelFrame.badges                                 -- wanted: has something to show (it may not fit)
  expect(bd.listed.wanted and not bd.under.wanted and not bd.under:IsShown(), "no badge away from the AH")
  ns.char().inventory = { auctions = { list = {} } }
  ns.shell.refresh()
  expectEq(home(), "none", "nothing listed")
end)

return T

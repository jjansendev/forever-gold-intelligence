-- SPEC-2 phase 2 rules A1, A5, A6 beyond test_auctionator_provenance.lua: gear variants, stale re-listings, a
-- house that is not known, the replicate-scan notice. MOCK prices only. On the Forever client EVERY browse row has an
-- item level above 0, cloth and ore too (C-111, owner's client, 2026-12-17), so rows here have one by default.
local T = {}

function T._data()
  return { v = 2, vm = 1, t = 1000, fees = { cut = { alliance = 0.05, horde = 0.05, neutral = 0.15 }, default = 0.15 },
           markets = { horde = { t = MOCK.time - 4 * 3600, cur = 1, items = {} } } }
end

-- Changed with the review fixes: browse rows count only after a browse query was sent in the visit (the hooks in
-- Auctionator.lua), so a visit here starts with one, as a scan or Blizzard's window would. The new rules for a visit
-- without one are tested in test_auctionator_review.lua.
local function fire(event, ...)
  _G.fire(event, ...)                    -- the mock is rebuilt for every test: look it up each time
  if event == "AUCTION_HOUSE_SHOW" then C_AuctionHouse.SendBrowseQuery({ searchString = "" }) end
end

local cbs
local function mock()
  cbs = {}
  Auctionator = { API = { v1 = { GetAuctionPriceByItemID = function() end, GetAuctionAgeByItemID = function() end,
                                 RegisterForDBUpdate = function(_, fn) cbs[#cbs + 1] = fn end } } }
end
local function row(id, price, lvl, qty)
  return { itemKey = { itemID = id, itemLevel = lvl or 5, itemSuffix = 0, battlePetSpeciesID = 0 }, minPrice = price, totalQuantity = qty or 3 }
end
local function p(id) return ((GoldIntelDB.atr or {}).horde or { p = {} }).p[id] end
local function guard(fn) return function(ns) Auctionator = nil; local ok, e = pcall(fn, ns); Auctionator = nil; if not ok then error(e, 0) end end end

T.a5_an_id_with_variants_on_a_later_page_is_not_filed_as_the_base_price = guard(function(ns)
  mock(); ns.auctionatorRegister(); fire("AUCTION_HOUSE_SHOW")
  fire("AUCTION_HOUSE_BROWSE_RESULTS_ADDED", { row(2589, 100), row(2592, 200) })
  expectEq(p(2589), 100, "a single plain row is the item's price")
  fire("AUCTION_HOUSE_BROWSE_RESULTS_ADDED", { row(2589, 90, 55) })   -- same ID, another variant, next page
  expect(p(2589) == nil, "ambiguous now: the first page's price is withdrawn, not left as the base price")
  fire("AUCTION_HOUSE_BROWSE_RESULTS_ADDED", { row(2589, 80) })
  expect(p(2589) == nil, "and stays out for the rest of the visit")
  expectEq(p(2592), 200, "other items are untouched")
  expectEq(GoldIntelDB.atr.horde.n, 1, "the count follows")
end)

T.a5_a_lone_variant_row_is_skipped = guard(function(ns)
  mock(); ns.auctionatorRegister(); fire("AUCTION_HOUSE_SHOW")
  fire("AUCTION_HOUSE_BROWSE_RESULTS_ADDED", { row(2589, 100, 60),
    -- (round 2: with a quantity, so they are skipped for being variants and not for the missing quantity)
    { itemKey = { itemID = 2592, itemLevel = 60, itemSuffix = 7, battlePetSpeciesID = 0 }, minPrice = 5, totalQuantity = 2 },
    { itemKey = { itemID = 2772, itemLevel = 1, itemSuffix = 0, battlePetSpeciesID = 40 }, minPrice = 5, totalQuantity = 2 } })
  expectEq(p(2589), 100, "an item level alone is not a variant: every row on Forever has one")
  expect(p(2592) == nil and p(2772) == nil, "suffix and pet variants are not base prices")
end)

T.a_stale_relisting_keeps_the_old_time_and_a_changed_row_is_fresh = guard(function(ns)
  mock(); ns.auctionatorRegister(); fire("AUCTION_HOUSE_SHOW")
  MOCK.browse = { row(2589, 100), row(2592, 200) }; MOCK.browseShown = 2
  fire("AUCTION_HOUSE_BROWSE_RESULTS_UPDATED")
  local t0 = GoldIntelDB.atr.horde.ts[2589]
  advance(600)
  MOCK.browse = { row(2589, 100), row(2592, 150) }                      -- a search refreshes the list shown
  fire("AUCTION_HOUSE_BROWSE_RESULTS_UPDATED")
  expectEq(GoldIntelDB.atr.horde.ts[2589], t0, "the same row again is not a new observation")
  expectEq(p(2592), 150)
  expect(GoldIntelDB.atr.horde.ts[2592] > t0, "a row whose price changed is a fresh observation")
end)

T.no_known_house_means_nothing_is_recorded = guard(function(ns)
  mock(); ns.auctionatorRegister()
  fire("AUCTION_HOUSE_BROWSE_RESULTS_ADDED", { row(2589, 100) })      -- no auction house open
  expect(GoldIntelDB.atr == nil or next(GoldIntelDB.atr) == nil, "nothing without an open house")
end)

T.secret_and_malformed_values_are_skipped = guard(function(ns)
  mock(); ns.auctionatorRegister(); fire("AUCTION_HOUSE_SHOW")
  local real = issecretvalue
  issecretvalue = function(v) return v == 777 end
  local ok = pcall(fire, "AUCTION_HOUSE_BROWSE_RESULTS_ADDED", { row(2589, 777), row(2592, 200), { itemKey = 5 }, { minPrice = 5 }, row(777, 10) })
  issecretvalue = real
  expect(ok, "no error")
  expect(p(2589) == nil and p(777) == nil, "a secret price or id is not stored")
  expectEq(p(2592), 200)
end)

T.a6_replicate_scan_is_told_once_per_visit_and_normal_scans_are_not = guard(function(ns)
  mock(); ns.auctionatorRegister(); fire("AUCTION_HOUSE_SHOW")
  MOCK.printed = {}
  fire("AUCTION_HOUSE_BROWSE_RESULTS_ADDED", { row(2589, 100) })
  cbs[1]()
  expect(not contains(MOCK.printed, "replicate"), "a scan that sent browse results is not told")
  fire("AUCTION_HOUSE_CLOSED"); fire("AUCTION_HOUSE_SHOW")
  cbs[1](); cbs[1]()
  local n = 0
  for _, l in ipairs(MOCK.printed) do if tostring(l):find("replicate", 1, true) then n = n + 1 end end
  expectEq(n, 1, "once per visit, when the callback came with no browse results")
end)

T.a6_replicate_scan_after_browsing_in_the_same_visit_is_told = guard(function(ns)
  mock(); ns.auctionatorRegister(); fire("AUCTION_HOUSE_SHOW")
  MOCK.printed = {}
  fire("AUCTION_HOUSE_BROWSE_RESULTS_ADDED", { row(2589, 100) })
  cbs[1]()                                                     -- a normal scan: browse results came
  expect(not contains(MOCK.printed, "replicate"), "a scan that sent browse results is not told")
  cbs[1]()                                                     -- a later update with no browse results since
  expect(contains(MOCK.printed, "replicate"), "browsing earlier in the visit doesn't hide a replicate scan")
end)

T.the_cap_is_kept = guard(function(ns)
  mock(); ns.auctionatorRegister(); fire("AUCTION_HOUSE_SHOW")
  GoldIntelDB.atr = { horde = { t = 1, n = 40000, p = { [1] = 5 }, ts = { [1] = 1 } } }
  fire("AUCTION_HOUSE_BROWSE_RESULTS_ADDED", { row(2589, 100), row(1, 7) })
  expect(p(2589) == nil, "a new item over the cap is not added")
  expectEq(p(1), 7, "a known item is still updated")
end)

return T

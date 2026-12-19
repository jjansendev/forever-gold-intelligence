-- SPEC-2 phase 1: failing tests for the three known faults in the Auctionator bridge (KI-32, KI-33, KI-34) and the
-- compatibility rules, written against the contract (A1-A4: GoldIntelDB.atr[kind] = { t, n, p, ts }), not against
-- how the fix is built. All prices are MOCK numbers. Auctionator is mocked the way its public API behaves
-- (Source/API/v1, read in the installed copy, NOT verified in the Forever client):
--   * one price database per player faction, shared by the neutral houses (no neutral list);
--   * GetAuctionPriceByItemID / GetAuctionAgeByItemID by item ID, age in whole days;
--   * RegisterForDBUpdate callbacks fire after a browse search finishes, small or full.
-- The browse events are driven as the client sends them: UPDATED (page 1, read with GetBrowseResults), ADDED (the
-- next page as the argument). Assumes Q1 of the spec is answered yes (other addons get those events).
-- Today (before phase 2) the fault tests fail by assertion; "passes today" tests guard behaviour to keep.
local T = {}

local HOUR, DAY = 3600, 86400
-- item IDs and mock prices (copper): alliance house, neutral house
local A, B, C, D, E = 2589, 2592, 2772, 2771, 2320
local ALL = { [A] = 10101, [B] = 20202, [C] = 30303, [D] = 40404, [E] = 50505 }
local NEU = { [A] = 17777, [B] = 27777, [C] = 37777, [D] = 47777, [E] = 57777 }
local ORDER = { A, B, C, D, E }

function T._data()
  return { v = 2, vm = 1, t = 1000, fees = { cut = { alliance = 0.05, horde = 0.05, neutral = 0.15 }, default = 0.15 },
           markets = {
             alliance = { t = MOCK.time - 4 * HOUR, cur = 1, items = {} },
             neutral = { t = MOCK.time - 4 * HOUR, cur = 1, items = {} } } }
end

local st   -- the mocked Auctionator

local function mockAuctionator(ns)
  st = { db = { alliance = {}, horde = {} }, cbs = {} }
  local function mine() return st.db[string.lower(MOCK.faction)] end
  Auctionator = { API = { v1 = {
    GetAuctionPriceByItemID = function(_, id) local r = mine()[id]; return r and r.price end,
    GetAuctionAgeByItemID = function(_, id)
      local r = mine()[id]
      return r and math.floor((MOCK.time - r.at) / DAY) or nil
    end,
    RegisterForDBUpdate = function(_, fn) st.cbs[#st.cbs + 1] = fn end } } }
  for _, id in ipairs(ORDER) do GoldIntelDB.items[id] = { name = "Mock item " .. id } end
  expect(ns.auctionatorRegister(), "registered with the mocked Auctionator")
end

local function stand(where)
  MOCK.faction = "Alliance"
  if where == "neutral" then MOCK.zone, MOCK.subzone = "Tanaris", "Gadgetzan"
  else MOCK.zone, MOCK.subzone = "Stormwind City", "Trade District" end
end
local function openAH(where) stand(where); fire("AUCTION_HOUSE_SHOW"); advance(2) end
local function closeAH() fire("AUCTION_HOUSE_CLOSED"); advance(1) end

local function row(id, price)
  return { itemKey = { itemID = id, itemLevel = 5, itemSuffix = 0, battlePetSpeciesID = 0 },
           minPrice = price, totalQuantity = 5, containsOwnerItem = false }
end

-- a browse search at the open house: `ids` in order with `prices`; Auctionator writes its (faction) database and
-- calls its DB-update callbacks when the search is done. pages: how many rows come per event.
local function search(ids, prices, pageSize)
  pageSize = pageSize or 2
  -- changed with the review fixes: a scan or search starts with a browse query (the hooks in Auctionator.lua)
  C_AuctionHouse.SendBrowseQuery({ searchString = "" })
  local now = MOCK.time
  MOCK.browse, MOCK.browseShown = {}, 0
  local first = true
  local i = 1
  while i <= #ids do
    local page = {}
    for j = i, math.min(#ids, i + pageSize - 1) do
      local id = ids[j]
      page[#page + 1] = row(id, prices[id])
      MOCK.browse[#MOCK.browse + 1] = page[#page]
      st.db[string.lower(MOCK.faction)][id] = { price = prices[id], at = now }
    end
    MOCK.browseShown = #MOCK.browse
    if first then fire("AUCTION_HOUSE_BROWSE_RESULTS_UPDATED") else fire("AUCTION_HOUSE_BROWSE_RESULTS_ADDED", page) end
    first = false
    i = i + pageSize
  end
  for _, cb in ipairs(st.cbs) do cb() end
  advance(2)
end

local function rec(kind)
  local r = type(GoldIntelDB.atr) == "table" and GoldIntelDB.atr[kind] or nil
  return type(r) == "table" and r or {}
end
local function pOf(kind, id) return (rec(kind).p or {})[id] end
local function tsOf(kind, id) return (rec(kind).ts or {})[id] end
local function near(a, b, tol) return type(a) == "number" and math.abs(a - b) <= (tol or 30) end

local function fullScanAlliance(ns)
  mockAuctionator(ns)
  openAH("alliance")
  local t0 = ns.now()
  search(ORDER, ALL)
  closeAH()
  return t0
end

-- ── A2: each item carries its own observation time ─────────────────────────────────────────────────────
function T.a_full_scan_stamps_every_item_with_its_own_time(ns)
  local t0 = fullScanAlliance(ns)
  for _, id in ipairs(ORDER) do
    expectEq(pOf("alliance", id), ALL[id], "price of " .. id)
    expect(near(tsOf("alliance", id), t0), "ts of " .. id .. " is the scan time, got " .. tostring(tsOf("alliance", id)))
  end
  expect(near(rec("alliance").t, t0), "t is the newest observation")
end

-- ── F1 (KI-32) ─────────────────────────────────────────────────────────────────────────────────────────
function T.f1_small_search_restamps_only_the_items_it_returned(ns)
  local t0 = fullScanAlliance(ns)
  GoldIntelData.markets.alliance.t = t0 - HOUR
  advance(3 * HOUR)
  openAH("alliance")
  local t1 = ns.now()
  search({ A }, { [A] = 11111 })
  expectEq(pOf("alliance", A), 11111, "the returned item has its new price")
  expectEq(pOf("alliance", B), ALL[B], "an item not returned keeps its price")
  local price, age = ns.auctionatorNewer(B, "alliance")
  expectEq(price, ALL[B], "still offered where the app is older")
  expect(near(age, 3 * HOUR, 60), "its age is the real age (3 h), not re-stamped to now; got " .. tostring(age))
  expect(near(tsOf("alliance", A), t1), "the returned item is stamped now")
  expect(near(tsOf("alliance", B), t0), "an item not returned keeps its old time, got " .. tostring(tsOf("alliance", B)))
end

function T.f1_an_old_price_never_overrides_a_newer_app_price(ns)
  local t0 = fullScanAlliance(ns)
  advance(2 * HOUR)
  GoldIntelData.markets.alliance.t = ns.now()          -- the app's prices are from now, newer than the scan of B
  advance(HOUR)
  openAH("alliance")
  search({ A }, { [A] = 11111 })
  expect(ns.auctionatorNewer(B, "alliance") == nil, "B was seen before the app's prices: no override")
  expectEq((ns.auctionatorNewer(A, "alliance")), 11111, "A was seen after the app's prices: it may override")
end

-- ── F2 (KI-33) ─────────────────────────────────────────────────────────────────────────────────────────
function T.f2_alliance_then_neutral_same_day_files_only_neutral_results_as_neutral(ns)
  fullScanAlliance(ns)
  advance(HOUR)
  openAH("neutral")
  search({ A, B }, NEU)
  expectEq(pOf("neutral", A), NEU[A]); expectEq(pOf("neutral", B), NEU[B])
  for _, id in ipairs({ C, D, E }) do
    expect(pOf("neutral", id) == nil, "alliance price of " .. id .. " filed as neutral: " .. tostring(pOf("neutral", id)))
  end
  expectEq(pOf("alliance", A), ALL[A], "the alliance record keeps alliance prices")
end

function T.f2_alliance_house_after_a_neutral_visit_keeps_alliance_prices(ns)
  fullScanAlliance(ns)
  advance(HOUR)
  openAH("neutral"); search({ A, B }, NEU); closeAH()
  advance(HOUR)
  openAH("alliance")
  search({ C }, ALL)
  expectEq(pOf("alliance", B), ALL[B], "B is not overwritten by the neutral price Auctionator's list now holds")
  expectEq(pOf("alliance", C), ALL[C])
end

function T.f2_neutral_then_alliance_same_day_files_only_alliance_results_as_alliance(ns)
  mockAuctionator(ns)
  openAH("neutral"); search(ORDER, NEU); closeAH()
  advance(HOUR)
  openAH("alliance")
  search({ A }, ALL)
  expectEq(pOf("alliance", A), ALL[A])
  for _, id in ipairs({ B, C, D, E }) do
    expect(pOf("alliance", id) == nil, "neutral price of " .. id .. " filed as alliance: " .. tostring(pOf("alliance", id)))
  end
  expectEq(pOf("neutral", B), NEU[B], "the neutral record keeps its prices")
end

local function moneyText(ns, c) return ns.money(c) end

function T.f2_live_tooltip_shows_no_other_houses_price_at_neutral(ns)
  fullScanAlliance(ns)
  advance(HOUR)
  openAH("neutral"); search({ A, B }, NEU)
  local function has(id, copper)
    for _, l in ipairs(ns.tooltipLines(id, 1)) do
      if type(l[2]) == "string" and l[2]:find(moneyText(ns, copper), 1, true) then return true end
    end
    return false
  end
  expect(has(A, NEU[A]), "a price seen at this house shows")
  expect(not has(C, ALL[C]), "an alliance-only price must not show at the neutral house")
end

function T.f2_live_tooltip_shows_no_other_houses_price_at_alliance(ns)
  mockAuctionator(ns)
  openAH("neutral"); search(ORDER, NEU); closeAH()
  advance(HOUR)
  openAH("alliance"); search({ A }, ALL)
  local function has(id, copper)
    for _, l in ipairs(ns.tooltipLines(id, 1)) do
      if type(l[2]) == "string" and l[2]:find(moneyText(ns, copper), 1, true) then return true end
    end
    return false
  end
  expect(has(A, ALL[A]), "a price seen at this house shows")
  expect(not has(B, NEU[B]), "a neutral-only price must not show at the alliance house")
end

-- ── F3 (KI-34) ─────────────────────────────────────────────────────────────────────────────────────────
function T.f3_a_small_search_next_day_keeps_the_full_scans_items(ns)
  local t0 = fullScanAlliance(ns)
  advance(DAY + HOUR)
  openAH("alliance")
  search({ A }, { [A] = 11111 })
  expectEq(pOf("alliance", A), 11111)
  for _, id in ipairs({ B, C, D, E }) do
    expectEq(pOf("alliance", id), ALL[id], "item " .. id .. " kept from the full scan")
    expect(near(tsOf("alliance", id), t0), "item " .. id .. " keeps the full scan's time")
  end
  -- changed with the review fixes: a price over 12 h old (this one is 25 h) is kept and shown with its age, but no
  -- longer overrides the app
  expect(ns.auctionatorKept(B, "alliance") ~= nil, "and it is still kept, with its real age")
  expect(ns.auctionatorNewer(B, "alliance") == nil, "but a price over 12 h old overrides nothing")
end

-- ── compatibility ──────────────────────────────────────────────────────────────────────────────────────
function T.a_saved_record_without_ts_loads_and_does_not_override_app_prices(ns)
  GoldIntelDB.atr = { alliance = { t = ns.now() - 600, n = 2, p = { [A] = 95, [C] = 800 } } }
  stand("alliance")
  local ok, err = pcall(function() ns.tooltipLines(A, 1); ns.auctionatorNewer(A, "alliance") end)
  expect(ok, "loads without error: " .. tostring(err))
  expect(ns.auctionatorNewer(A, "alliance") == nil, "untrusted time: the app's prices (4 h old) stay")
  mockAuctionator(ns)
  openAH("alliance")
  local ok2, err2 = pcall(search, { B }, ALL)
  expect(ok2, "a new search merges into it without error: " .. tostring(err2))
  expectEq(pOf("alliance", C), 800, "the old record's items are kept (the app still imports them)")
  expect(ns.auctionatorNewer(C, "alliance") == nil, "and still do not override the app")
  expectEq((ns.auctionatorNewer(B, "alliance")), ALL[B], "the new observation is trusted")
end

function T.without_auctionator_nothing_errors_and_nothing_is_kept(ns)
  Auctionator = nil
  local ok, err = pcall(function()
    expect(not ns.auctionatorRegister(), "not registered")
    expectEq(ns.auctionatorBridge.take({ row(A, ALL[A]) }), 0, "nothing taken")
    openAH("alliance")
    MOCK.browse = { row(A, ALL[A]), { itemKey = { itemID = B } }, {}, "x" }
    MOCK.browseShown = #MOCK.browse
    fire("AUCTION_HOUSE_BROWSE_RESULTS_UPDATED")
    fire("AUCTION_HOUSE_BROWSE_RESULTS_ADDED", MOCK.browse)
    ns.tooltipLines(A, 1); ns.fallbackLines(A, 1, "alliance")
    expect(ns.auctionatorNewer(A, "alliance") == nil)
  end)
  expect(ok, tostring(err))
  expect(GoldIntelDB.atr == nil or next(GoldIntelDB.atr) == nil, "A1: nothing is recorded without Auctionator")
end

function T.a_scan_is_passive_and_odd_rows_are_skipped(ns)
  mockAuctionator(ns)
  openAH("alliance")
  -- changed in round 2: a scan starts with a browse query (sent by Auctionator, not by us), before the calls are
  -- counted; without it the test passed without recording anything
  C_AuctionHouse.SendBrowseQuery({ searchString = "" })
  local n0 = #MOCK.calls
  MOCK.browse = { row(A, ALL[A]), { itemKey = { itemID = B } }, {}, "x", row(C, 0) }
  MOCK.browseShown = #MOCK.browse
  fire("AUCTION_HOUSE_BROWSE_RESULTS_UPDATED")
  fire("AUCTION_HOUSE_BROWSE_RESULTS_ADDED", MOCK.browse)
  for _, cb in ipairs(st.cbs) do cb() end
  advance(2)
  for i = n0 + 1, #MOCK.calls do
    local c = MOCK.calls[i]
    expect(not (c:find("^Send") or c:find("^Request") or c:find("^Replicate") or c:find("^FORBIDDEN")), "AH request: " .. c)
  end
  expectEq(pOf("alliance", A), ALL[A], "the good row was recorded (so the skips below are real)")
  expect(pOf("alliance", B) == nil or pOf("alliance", B) > 0, "a row without a price is not kept as 0")
  expect(pOf("alliance", C) == nil, "a zero price is not kept")
end

-- the runner does not reset globals between tests: never leave the mocked Auctionator behind
for name, fn in pairs(T) do
  if name:sub(1, 1) ~= "_" then
    T[name] = function(ns)
      Auctionator = nil
      local ok, err = pcall(fn, ns)
      Auctionator = nil
      if not ok then error(err, 0) end
    end
  end
end

return T

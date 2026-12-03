-- AH page performance (GI-037; P4-06) and its correctness: the memoised expire streak must give
-- exactly what the old per-item scan gave.
local T = {}

-- the old implementation, kept here as the reference
local function referenceStreak(itemID)
  local base = type(GoldIntelData) == "table" and type(GoldIntelData.xs) == "table" and tonumber(GoldIntelData.xs[itemID]) or 0
  local since = type(GoldIntelData) == "table" and tonumber(GoldIntelData.t) or 0
  local ev = {}
  for _, c in pairs(GoldIntelDB.characters or {}) do
    for _, r in ipairs(type(c.returns) == "table" and c.returns or {}) do
      if r.id == itemID and r.why == "expired" and (r.t or 0) > since then ev[#ev + 1] = { t = r.t, x = true } end
    end
    for _, r in ipairs(type(c.sales) == "table" and c.sales or {}) do
      if r.id == itemID and (r.t or 0) > since then ev[#ev + 1] = { t = r.t, x = false } end
    end
  end
  table.sort(ev, function(a, b) return a.t < b.t end)
  local n = base
  for _, e in ipairs(ev) do if e.x then n = n + 1 else n = 0 end end
  return n
end

function T._data() return { v = 1, t = MOCK.time - 5000, markets = { horde = { t = MOCK.time, items = {} } }, xs = { [1001] = 2, [1002] = 5 } } end

local function history(chars, per, seed)
  math.randomseed(seed or 7)
  for c = 1, chars do
    local ch = { info = {}, professions = {}, recipes = {}, inventory = {}, sales = {}, returns = {} }
    GoldIntelDB.characters["Player-1-0000000" .. c] = ch
    for i = 1, per do
      -- distinct times so the order is well defined (the old code's sort is not stable on ties)
      local t = MOCK.time - 9000 + c * 0.001 + i * 2 + math.random()
      if math.random() < 0.5 then ch.sales[#ch.sales + 1] = { id = 1000 + math.random(1, 40), t = t }
      else ch.returns[#ch.returns + 1] = { id = 1000 + math.random(1, 40), t = t, why = math.random() < 0.8 and "expired" or "cancelled" } end
    end
  end
end

function T.memoised_streak_matches_the_reference(ns)
  history(3, 1500, 11)
  for id = 995, 1045 do expectEq(ns.expireStreak(id), referenceStreak(id), "item " .. id) end
  -- new mail appended (the cap keeps lists at a fixed length: the signature must still notice)
  local c = GoldIntelDB.characters["Player-1-00000001"]
  table.remove(c.returns, 1)
  c.returns[#c.returns + 1] = { id = 1003, t = MOCK.time + 50, why = "expired" }
  expectEq(ns.expireStreak(1003), referenceStreak(1003), "after an expiry")
  c.sales[#c.sales + 1] = { id = 1003, t = MOCK.time + 60 }
  expectEq(ns.expireStreak(1003), 0, "a sale resets")
  expectEq(referenceStreak(1003), 0)
  -- the app's file changes
  GoldIntelData.xs[1040] = 9
  GoldIntelData.t = MOCK.time + 100
  for id = 995, 1045 do expectEq(ns.expireStreak(id), referenceStreak(id), "new file, item " .. id) end
end

-- probe2/3: 100 auctions, 3 characters x 4,000 mail records took 97-154 ms per Mine refresh
function T.mine_page_refresh_is_fast_with_full_history(ns)
  history(3, 4000, 3)
  MOCK.owned = {}
  for i = 1, 100 do
    MOCK.items[1000 + i] = { name = "I" .. i, sell = 10, quality = 2, stack = 20 }
    MOCK.owned[i] = { auctionID = i, itemKey = { itemID = 1000 + i }, quantity = 20, buyoutAmount = 500, status = 0 }
  end
  fire("AUCTION_HOUSE_SHOW")
  fire("OWNED_AUCTIONS_UPDATED")
  for i = 1, 100 do ns.ah.others[1000 + i] = 400; ns.ah.results[1000 + i] = { t = MOCK.time } end
  ns.ah.undercuts = ns.computeUndercuts(ns.ah.mine, ns.ah.others)
  ns.shell.go("Auctions")
  ns.shell.refresh()                                       -- warm: builds the streak memo once
  local times = {}
  for _ = 1, 5 do
    advance(1)                                             -- a new frame: the row caches start over
    local t0 = os.clock()
    ns.shell.refresh()
    times[#times + 1] = (os.clock() - t0) * 1000
  end
  table.sort(times)
  local worst = times[3]                                   -- the median (the machine is shared)
  expect(#ns.cancelRows() > 0, "the page has work to show")
  print(string.format("  perf: Mine refresh median %.2f ms (100 auctions, 3 x 4,000 mail records)", worst))
  -- 40 ms: shared CI runners (Windows) measured 12 ms for a 2.5 ms local run; the regression was 97-154 ms
  expect(worst < 40, string.format("Mine refresh %.1f ms (target < 40 ms; was 97-154 ms)", worst))
end

function T.cancel_rows_built_once_per_refresh(ns)
  local builds = 0
  local orig = ns.sellPrice
  ns.sellPrice = function(...) builds = builds + 1; return orig(...) end
  MOCK.items[2589] = { name = "Linen Cloth", sell = 13, stack = 20 }
  MOCK.owned = { { auctionID = 1, itemKey = { itemID = 2589 }, quantity = 20, buyoutAmount = 150, status = 0 } }
  fire("AUCTION_HOUSE_SHOW"); fire("OWNED_AUCTIONS_UPDATED")
  ns.ah.others[2589] = 100; ns.ah.results[2589] = { t = MOCK.time }
  ns.ah.undercuts = ns.computeUndercuts(ns.ah.mine, ns.ah.others)
  ns.shell.go("Auctions")
  advance(1)                                               -- next frame
  builds = 0
  ns.shell.refresh()
  ns.ah.nextLabel("Mine")
  ns.cancelRows()
  expectEq(builds, 1, "one sellPrice per auction per refresh (list + action label + badges)")
end

return T

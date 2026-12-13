-- Auctionator as the in-game scan source (the owner's decision, 2026-12-13: "Auctionator only"). Gold Intel runs no
-- full scan of its own; it reads Auctionator's prices through Auctionator's public API (Auctionator.API.v1):
--   * tooltips: Auctionator's price for items the app's file has no price for (Data.lua D.auctionator);
--   * undercuts: when Auctionator's database updates (its scan finished) and when the AH opens, your auctions at this
--     house are checked against Auctionator's lowest price (AHPanel.lua ns.applyAuctionatorLowest).
-- Everything is feature-detected and pcall-guarded: without Auctionator (or with one whose API differs on the Forever
-- client: NOT verified) nothing here runs and nothing errors. Reads only; never buys, posts or cancels.
local _, ns = ...
local D = ns.data

ns.auctionatorBridge = { registered = false, checks = 0 }
local B = ns.auctionatorBridge

local function api()
  local a = type(Auctionator) == "table" and type(Auctionator.API) == "table" and Auctionator.API.v1 or nil
  return type(a) == "table" and a or nil
end

-- the Scan page's and action bar's line: where full scans come from now
function ns.scanSourceText()
  if not ns.hasAuctionator() then
    return "Gold Intel doesn't scan the whole house. Install Auctionator for full scans: Gold Intel reads its prices."
  end
  local open = ns.scan and ns.scan.ahOpen
  return (open and "Full scans: use Auctionator's Full Scan; Gold Intel reads its prices and checks your auctions. "
    or "Full scans are Auctionator's. ") .. "Quick scan searches your important items, one per press."
end

function ns.hasAuctionator() return api() ~= nil and type(api().GetAuctionPriceByItemID) == "function" end

-- your cheapest unit price per item listed at the house that's open (the owned-auctions list AHButton.lua keeps)
local function myPrices()
  local c = ns.char and ns.char()
  local house = (ns.scan and ns.scan.house and ns.scan.house.neutral) and "n" or "f"
  local o = c and type(c.owned) == "table" and c.owned[house]
  local out = {}
  for _, row in ipairs(o and o.list or {}) do
    local id, _, _, status, _, _, unit = string.match(row, "^(%d+),(%d+),([%d.]+),(%d+),(%d+),([%d.]+),([%d.]*)$")
    id, status, unit = tonumber(id), tonumber(status), tonumber(unit)
    if id and unit and unit > 0 and status ~= 1 then out[id] = math.min(out[id] or unit, unit) end
  end
  return out
end

-- check your auctions here against Auctionator's prices; returns how many it found undercut (nil: no Auctionator)
function ns.checkWithAuctionator()
  if not ns.hasAuctionator() or not (ns.scan and ns.scan.ahOpen) then return nil end
  local mine, lowest = myPrices(), {}
  for id in pairs(mine) do
    local p = D.auctionator(id)
    if p then lowest[id] = p end
  end
  B.checks = B.checks + 1
  B.at = ns.now()
  return ns.applyAuctionatorLowest(mine, lowest)
end

-- ── Auctionator's scan, kept for the app and for "newer than the app's prices" ─────────────────────────
-- When Auctionator's database updates (its scan finished), Gold Intel asks Auctionator's published API for the price
-- of every item it knows (the app's items for this house, and the items this account has seen), a few hundred per
-- frame, and keeps those Auctionator scanned TODAY (age 0 days) in GoldIntelDB.atr[house kind] = { t = when, n, p =
-- { [itemID] = copper } }. The app imports them on your next save (labelled as Auctionator's), and in game they are
-- used wherever they are newer than the app's prices (ns.auctionatorNewer). Auctionator's own save file is never read.
-- A scan at a Neutral (Blackwater) AH is kept as neutral: Auctionator files it under your faction, Gold Intel by
-- where you stood.
local PER_FRAME, MAX_ROWS = 400, 40000
local harvesting

local function candidates(kind)
  local ids, seen = {}, {}
  local function add(k)
    local id = tonumber(k)
    if id and id > 0 and not seen[id] then seen[id] = true; ids[#ids + 1] = id end
  end
  local m = D.market(kind)
  for k in pairs(m and type(m.items) == "table" and m.items or {}) do add(k) end
  for k in pairs(type(GoldIntelDB.items) == "table" and GoldIntelDB.items or {}) do add(k) end
  return ids
end

function ns.auctionatorHarvest(kind, now, done)
  local a = api()
  if not a or type(a.GetAuctionPriceByItemID) ~= "function" then return false end
  kind = kind or D.currentKind()
  local t = now or ns.now()
  local ids, i, p, n = candidates(kind), 1, {}, 0
  harvesting = { kind = kind, t = t }
  local function step()
    local stop = math.min(#ids, i + PER_FRAME - 1)
    for j = i, stop do
      local id = ids[j]
      local price, age = D.auctionator(id)
      if price and age == 0 and n < MAX_ROWS then p[id] = price; n = n + 1 end
    end
    i = stop + 1
    if i <= #ids then return C_Timer.After(0, step) end
    GoldIntelDB.atr = type(GoldIntelDB.atr) == "table" and GoldIntelDB.atr or {}
    GoldIntelDB.atr[kind] = { t = t, n = n, p = p }
    harvesting = nil
    B.harvested = { kind = kind, n = n, t = t, of = #ids }
    if n > 0 and ns.markDirty then ns.markDirty("auctionator", n) end
    ns.emit("AHPANEL")
    if done then done(n) end
  end
  step()
  return true
end

-- Auctionator's price for an item when its kept scan for this house is newer than the app's prices: (copper,
-- seconds since that scan) or nil. Also when the app has no prices for this house at all.
function ns.auctionatorNewer(itemID, kind)
  kind = kind or D.currentKind()
  local r = type(GoldIntelDB.atr) == "table" and GoldIntelDB.atr[kind]
  if type(r) ~= "table" or type(r.p) ~= "table" or type(r.t) ~= "number" then return nil end
  local price = r.p[itemID] or r.p[tostring(itemID)]
  if type(price) ~= "number" or price <= 0 then return nil end
  local scanAge = math.max(0, ns.now() - r.t)
  local appAge = D.age(kind)
  if appAge and appAge <= scanAge then return nil end           -- the app's prices are at least as new
  return price, scanAge
end

-- ask Auctionator to tell us when its database updates (a scan finished); once
function ns.auctionatorRegister()
  local a = api()
  if a and type(a.RegisterForDBUpdate) == "function" and not B.registered then
    local ok = pcall(a.RegisterForDBUpdate, ns.ADDON or "GoldIntel", function()
      pcall(ns.checkWithAuctionator)
      if not harvesting then pcall(ns.auctionatorHarvest, D.currentKind()) end
    end)
    B.registered = ok and true or false
  end
  return B.registered
end
ns.on("PLAYER_LOGIN", function() ns.auctionatorRegister() end)
ns.on("AUCTION_HOUSE_SHOW", function() C_Timer.After(1, function() pcall(ns.checkWithAuctionator) end) end)
ns.on("OWNED_AUCTIONS_UPDATED", function() C_Timer.After(0, function() pcall(ns.checkWithAuctionator) end) end)

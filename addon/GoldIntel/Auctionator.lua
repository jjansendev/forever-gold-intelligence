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

-- ask Auctionator to tell us when its database updates (a scan finished); once
function ns.auctionatorRegister()
  local a = api()
  if a and type(a.RegisterForDBUpdate) == "function" and not B.registered then
    local ok = pcall(a.RegisterForDBUpdate, ns.ADDON or "GoldIntel", function() pcall(ns.checkWithAuctionator) end)
    B.registered = ok and true or false
  end
  return B.registered
end
ns.on("PLAYER_LOGIN", function() ns.auctionatorRegister() end)
ns.on("AUCTION_HOUSE_SHOW", function() C_Timer.After(1, function() pcall(ns.checkWithAuctionator) end) end)
ns.on("OWNED_AUCTIONS_UPDATED", function() C_Timer.After(0, function() pcall(ns.checkWithAuctionator) end) end)

-- Auction House state and stored observations. Gold Intel does NOT scan the whole house itself any more (the owner's
-- decision, 2026-12-13: "Auctionator only"): full scans are Auctionator's. The addon keeps the browse results the
-- game shares while Auctionator scans or you search, per house, each item with its own time (Auctionator.lua); the
-- app's market prices come from its own sources. What stays here:
-- which house is open (Neutral or faction), the AH open/closed state, and the store for what YOUR searches at the AH
-- showed (AHPanel.lua), saved for the app like before. Never buys, posts or cancels.
local _, ns = ...

-- Neutral (Blackwater) houses: Gadgetzan, Booty Bay, Everlook. 15% cut instead of 5%.
local NEUTRAL_TOWNS = { ["Gadgetzan"] = true, ["Booty Bay"] = true, ["Everlook"] = true }

ns.scan = { state = "idle", progress = 0, total = 0, message = "" }
local S = ns.scan

-- ── stored scans ───────────────────────────────────────────────────────────
-- Every scan stays in the save until the app has imported it (Data.lua drops it once the app's ack
-- covers it, and keeps any scan the app reported as skipped). Nothing is dropped by count. Only when
-- the stored scans pass a size limit (settings.scanBytesCap, default 32 MB of rows: about 4-8 full
-- scans) are the oldest dropped, search batches first, with a warning in chat and a count in
-- GoldIntelDB.account.evicted, so a loss is never silent.
local DEFAULT_SCAN_BYTES = 32 * 1024 * 1024

local sizeOf = setmetatable({}, { __mode = "k" })     -- scan -> bytes (not saved; a stored scan doesn't change)
function ns.scanBytes(sc)
  if sizeOf[sc] then return sizeOf[sc] end
  local n = 64
  for _, row in ipairs(sc.entries or {}) do n = n + #row + 6 end
  sizeOf[sc] = n
  return n
end

function ns.storedScanBytes()
  local total = 0
  for _, sc in ipairs(GoldIntelDB.scans or {}) do total = total + ns.scanBytes(sc) end
  return total
end

function ns.storeScan(sc)
  local db = GoldIntelDB
  db.scans = db.scans or {}
  table.insert(db.scans, sc)
  local cap = tonumber(db.settings.scanBytesCap) or DEFAULT_SCAN_BYTES
  local total = ns.storedScanBytes()
  if total <= cap then return 0 end
  local dropped, rows = 0, 0
  for _, searchesFirst in ipairs({ true, false }) do
    local i = 1
    while total > cap and i < #db.scans do              -- never the scan just stored (the last one)
      local old = db.scans[i]
      if (old.mode == "search") == searchesFirst then
        total = total - ns.scanBytes(old)
        rows = rows + (old.count or #(old.entries or {}))
        table.remove(db.scans, i)
        dropped = dropped + 1
      else
        i = i + 1
      end
    end
  end
  if dropped > 0 then
    local e = db.account.evicted or { n = 0, rows = 0 }
    db.account.evicted = { n = (e.n or 0) + dropped, rows = (e.rows or 0) + rows, t = ns.now() }
    ns.print(string.format(ns.col("warn") .. "Stored scans are over %d MB: dropped the %d oldest (%d listings) that the app had not imported yet.|r Save (/reload) with the app running to keep every scan.",
      math.floor(cap / 1048576), dropped, rows))
  end
  return dropped
end

-- Which auction house is open? Two independent signals:
--   town: the player is in Gadgetzan / Booty Bay / Everlook
--   auctioneer: the auctioneer has no Alliance/Horde faction (goblin auctioneers are neutral)
function ns.detectHouse()
  local sub, zone = GetSubZoneText() or "", GetZoneText() or ""
  local town = NEUTRAL_TOWNS[sub] or NEUTRAL_TOWNS[zone] or false
  local npcKnown, npcNeutral = false, false
  local okE, exists = pcall(UnitExists, "npc")
  if okE and exists == true then
    local okF, fac = pcall(UnitFactionGroup, "npc")
    if okF and not ns.isSecret(fac) then
      npcKnown = true
      npcNeutral = (fac == nil or fac == "Neutral")
    end
  end
  local neutral = town or (npcKnown and npcNeutral)
  local by = town and (npcKnown and (npcNeutral and "town+auctioneer" or "town (auctioneer disagrees)") or "town")
             or (neutral and "auctioneer") or (npcKnown and "auctioneer" or "town")
  S.house = { neutral = neutral and true or false, by = by, place = (sub ~= "" and sub) or zone }
  return S.house
end

ns.on("AUCTION_HOUSE_SHOW", function() S.ahOpen = true; ns.detectHouse(); ns.emit("SCAN") end)
ns.on("AUCTION_HOUSE_CLOSED", function()
  S.ahOpen = false
  ns.emit("SCAN")
end)

-- Backfill names for items in scans saved before names were collected.
ns.on("PLAYER_LOGIN", function()
  C_Timer.After(5, function()
    local items = GoldIntelDB.items
    local scans = type(GoldIntelDB.scans) == "table" and GoldIntelDB.scans or {}
    for i = math.max(1, #scans - 1), #scans do                      -- newest two scans only: cheap at login
      local sc = scans[i]
      -- saved data can be from a newer addon (read-only mode, GB-146) or damaged: only tables of strings
      local entries = type(sc) == "table" and type(sc.entries) == "table" and sc.entries or {}
      for _, row in ipairs(entries) do
        local id = type(row) == "string" and tonumber(string.match(row, "^(%d+),"))
        if id and not (items[id] and items[id].name) then ns.queueName(id) end
      end
    end
  end)
end)

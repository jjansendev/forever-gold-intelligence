-- Auction House scanner. Starts only on your press (the Gold Intel scan button or the Scan page's
-- Start full scan): one ReplicateItems per press (Press.lua). Reads listings, never buys/posts/cancels.
-- Uses C_AuctionHouse.ReplicateItems (present in Forever 1.60.1). On Mainline that call has a
-- 15-minute account-wide throttle; we track our own last successful call and refuse earlier.
-- Results are processed in small batches per frame (Mainline caps ~2000 replicate events/frame).
local _, ns = ...

local THROTTLE = 15 * 60
local TIMEOUT = 90
local LATE_WINDOW = 5 * 60    -- an answer this soon after a timeout is still read as that scan (GB-083)
-- Neutral (Blackwater) houses: Gadgetzan, Booty Bay, Everlook. 15% cut instead of 5%.
local NEUTRAL_TOWNS = { ["Gadgetzan"] = true, ["Booty Bay"] = true, ["Everlook"] = true }

ns.scan = { state = "idle", progress = 0, total = 0, message = "" }
local S = ns.scan
local current, timeoutHandle
local timedOut                -- { scan = the record stored as failed, at = time } after a timeout

local function setState(state, message)
  S.state, S.message = state, message or ""
  ns.emit("SCAN")
end

function ns.scanCooldown()
  local last = GoldIntelDB.account.lastReplicateT or 0
  return math.max(0, THROTTLE - (ns.now() - last))
end
-- the Scan page's and the action bar's line: a running scan's message; otherwise the last message (e.g.
-- "Scan complete: ...") followed by the cooldown while "Start full scan" waits for it (TAB-GAMEA-004)
function ns.scanStatus(dot)
  local s = ns.scan
  local busy = s.state == "requesting" or s.state == "receiving"
  local msg = s.message ~= "" and s.message or nil
  if busy then return msg or "Scanning..." end
  local cd = ns.scanCooldown()
  if cd > 0 then
    local wait = string.format("Next full scan in %dm %ds (15-minute server limit)%s", math.floor(cd / 60), cd % 60, dot or "")
    return msg and (msg .. " · " .. wait) or wait
  end
  return msg or ("Full scan available" .. (dot or ""))
end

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

local watchdog

local function finish(state, message)
  if timeoutHandle then timeoutHandle:Cancel(); timeoutHandle = nil end
  if watchdog then watchdog:Cancel(); watchdog = nil end
  if current then
    current.status = state
    current.complete = (state == "complete")
    current.tEnd = ns.now()
    -- identical listings (same item, stack, buyout, bid, quality, level, link) were kept once:
    -- write how many there were as an 8th field (",n"), only when n > 1. About half the rows of a
    -- full scan are repeats, so this roughly halves the SavedVariables. The app expands them again.
    for idx, n in pairs(current.mult or {}) do current.entries[idx] = current.entries[idx] .. "," .. n end
    current.seen, current.mult, current.whiteSeen, current.kind = nil, nil, nil, nil   -- not saved
    current.merged = 1                       -- format marker for the app's importer
    current.rows = #current.entries
    current.count = current.listings or #current.entries
    ns.storeScan(current)
    if (current.rowErrors or 0) > 0 then
      ns.print(string.format("%d row(s) could not be read and were skipped. First: %s",
        current.rowErrors, tostring(current.firstError)))
    end
  end
  local saved = current and (current.count or #current.entries) or 0
  if current and state == "complete" and ns.afterFullScan then ns.afterFullScan() end
  current = nil
  setState(state, message)
  if state ~= "complete" then ns.print("Scan " .. state .. ": " .. tostring(message)) end
  if saved > 0 then
    if ns.markDirty then ns.markDirty("scans") end
    local summary = string.format("Auction scan %s: %d listings.", state, saved)
    if ns.namesPending() > 0 then
      S.message = S.message .. " — loading item names…"
      ns.emit("SCAN")
    end
    local auto = S.autoRun
    ns.whenNamesLoaded(function()
      if S.state == state then S.message = message; ns.emit("SCAN") end
      if not auto then ns.offerSave(summary) end      -- repeat scans at the AH don't nag; save when you're done
    end)
  end
end

function ns.startScan(auto)
  S.autoRun = auto and true or false
  if not ns.features.auctionScan then
    return setState("failed", "ReplicateItems is not available on this client (see /gi diag)")
  end
  if not S.ahOpen then return setState("idle", "Open the Auction House first") end
  if S.state == "requesting" or S.state == "receiving" then return end
  local cd = ns.scanCooldown()
  if cd > 0 then return setState("idle", string.format("Throttled: wait %dm %ds", math.floor(cd / 60), math.floor(cd % 60))) end
  if not ns.canRequest() then return setState("idle", "Press the Gold Intel scan button to scan (one press, one scan).") end
  current = {
    id = ns.charKey() .. "-" .. tostring(ns.now()), t = ns.now(), mode = "replicate",
    faction = string.lower(UnitFactionGroup("player") or "unknown"),
    zone = GetZoneText(), subzone = GetSubZoneText(),
    entries = {}, status = "requesting", rowErrors = 0, skipped = 0, me = UnitName("player"),
    seen = {}, mult = {}, listings = 0,      -- merging identical rows (not saved: cleared in finish)
    whiteSeen = {}, refreshBefore = ns.now() - (ns.CATALOG_REFRESH_S or 86400),
  }
  timedOut = nil
  local house = ns.detectHouse()
  current.neutral = house.neutral
  current.houseBy = house.by
  current.kind = house.neutral and "neutral" or ns.data.playerKind()
  if ns.beforeFullScan then ns.beforeFullScan() end
  local ok, err = ns.ahRequest("ReplicateItems", C_AuctionHouse.ReplicateItems)
  if not ok then
    current.error = tostring(err)
    return finish("failed", "ReplicateItems call failed: " .. tostring(err))
  end
  setState("requesting", "Waiting for the server…")
  timeoutHandle = C_Timer.NewTimer(TIMEOUT, function()
    if S.state == "requesting" then
      timedOut = { scan = current, at = ns.now() }
      finish("failed", "No response from the server (timeout)")
    end
  end)
end

-- Logout or /reload while a full scan is being read: keep the rows read so far as a partial scan
-- (Core.lua calls this at PLAYER_LOGOUT, GB-033). Nothing to keep while still waiting for the server.
function ns.scanSavePartial(why)
  if not current or S.state ~= "receiving" then return false end
  finish("partial", string.format("%s at row %d of %d", why or "Stopped", S.progress or 0, S.total or 0))
  return true
end

-- A plain, non-secret number (secret values can't be compared or formatted by addons).
local function num(v)
  if type(v) == "number" and not ns.isSecret(v) then return v end
  return nil
end

local function int(v) return tostring(math.floor(v + 0.5)) end

-- Reads one row; raises on unexpected data (caller wraps it in pcall).
local function readRow(idx, wantLinks)
  -- returns: name, texture, count, qualityID, usable, level, levelType, minBid, minIncrement,
  --          buyoutPrice, bidAmount, highBidder, bidderFullName, owner, ownerFullName,
  --          saleStatus, itemID, hasAllInfo
  local name, _, count, quality, _, level, _, minBid, _, buyout, _, _, _, owner, _, _, itemID, hasAll =
    C_AuctionHouse.GetReplicateItemInfo(idx)
  itemID, count = num(itemID), num(count)
  if not itemID or not count or count <= 0 then return nil end
  buyout, minBid, quality, level = num(buyout) or 0, num(minBid) or 0, num(quality), num(level)
  if buyout > 0 and ns.noteListing then
    local mine = type(owner) == "string" and not ns.isSecret(owner) and owner == current.me
    ns.noteListing(itemID, buyout / count, mine, current.kind)    -- the house kind, worked out once per scan
  end
  -- item names: take them from the row when present, otherwise load them in the background
  local items = GoldIntelDB.items
  local ce = items[itemID]
  if not (ce and ce.name) then
    if hasAll == true and type(name) == "string" and not ns.isSecret(name) then
      items[itemID] = { name = name, q = quality, t = ns.now() }
    else
      ns.queueName(itemID)
    end
  elseif (ce.t or 0) < (current.refreshBefore or 0) then
    ns.queueName(itemID)               -- read again: a vendor price can change in a hotfix (Collectors.lua)
  end
  local link = ""
  -- links (for random-suffix variants) only for uncommon+ rows whose data is loaded
  if wantLinks and hasAll == true and quality and quality >= 2 then
    local l = C_AuctionHouse.GetReplicateItemLink(idx)
    if type(l) == "string" and not ns.isSecret(l) then link = string.match(l, "|H(item:[^|]+)|h") or "" end
  end
  -- weapon/armour stats for the app (Gear.lua reads them later, a few per frame; never breaks the row)
  if ns.noteItemLink then
    if link ~= "" then pcall(ns.noteItemLink, link)
    elseif quality and quality < 2 and not current.whiteSeen[itemID] then   -- no random suffix below green:
      current.whiteSeen[itemID] = true                                     -- one note per item per scan
      pcall(ns.noteItemLink, "item:" .. int(itemID))
    end
  end
  -- compact row: itemID,count,buyoutTotal,minBid,quality,level,itemString
  return table.concat({ int(itemID), int(count), int(buyout), int(minBid),
    quality and int(quality) or "", level and int(level) or "", link }, ",")
end

local FRAME_BUDGET_MS = 8      -- keep each frame's work small so the game stays smooth
local SCAN_CAP = 5000
local STALL_SECONDS = 15

local function processBatch(i, total)
  if not current then return end
  if not S.ahOpen then return finish("partial", string.format("Auction House closed at row %d of %d", i, total)) end
  -- rows per frame: the frame budget (8 ms) sets the pace; the cap only bounds a frame on a very fast machine.
  -- 500 (the old saved default) held fast machines to 500 rows a frame (perf, 2026-12).
  local cap = GoldIntelDB.settings.scanBatch
  if not cap or cap == 500 then cap = SCAN_CAP end
  local wantLinks = ns.features.auctionLinks
  local clock = debugprofilestop
  local t0 = clock and clock() or 0
  local idx = i
  while idx < total and idx < i + cap do
    local ok, row = pcall(readRow, idx, wantLinks)
    if ok then
      if row then
        current.listings = current.listings + 1
        local at = current.seen[row]
        if at then
          current.mult[at] = (current.mult[at] or 1) + 1
        else
          local n = #current.entries + 1
          current.entries[n] = row
          current.seen[row] = n
        end
      else
        current.skipped = current.skipped + 1
      end
    else
      current.rowErrors = current.rowErrors + 1
      if not current.firstError then current.firstError = "row " .. idx .. ": " .. tostring(row) end
    end
    idx = idx + 1
    if clock and clock() - t0 > FRAME_BUDGET_MS then break end
  end
  S.progress = idx
  S.lastProgressAt = GetTime()
  current.lastIndex = idx
  ns.emit("SCAN")
  if idx >= total then
    finish("complete", string.format("Scan complete: %d listings (%d skipped, %d unreadable)",
      current.listings, current.skipped, current.rowErrors))
  else
    C_Timer.After(0, function()
      local ok, err = pcall(processBatch, idx, total)
      if not ok and current then
        current.firstError = current.firstError or ("batch at row " .. idx .. ": " .. tostring(err))
        finish("partial", "Stopped at row " .. idx .. " of " .. total .. " (" .. tostring(err) .. ")")
      end
    end)
  end
end

-- A late answer (after the timeout): the server did answer, so its throttle is running; within
-- LATE_WINDOW at the same open AH it is read as the scan that timed out, whose empty "failed" record
-- it replaces (GB-083). Returns true when a scan now waits for this answer.
local function acceptLate()
  local db = GoldIntelDB
  if ns.now() - (db.account.lastReplicateT or 0) > THROTTLE then db.account.lastReplicateT = ns.now() end
  local L = timedOut
  if current or not L or ns.now() - L.at > LATE_WINDOW or not S.ahOpen then return false end
  timedOut = nil
  local old = L.scan
  for i = #(db.scans or {}), 1, -1 do
    if db.scans[i] == old and #(old.entries or {}) == 0 then table.remove(db.scans, i) end
  end
  current = { id = tostring(old.id) .. "-late", t = old.t, mode = old.mode, faction = old.faction, zone = old.zone,
              subzone = old.subzone, me = old.me, neutral = old.neutral, houseBy = old.houseBy, late = true,
              entries = {}, status = "requesting", rowErrors = 0, skipped = 0, seen = {}, mult = {}, listings = 0,
              whiteSeen = {}, refreshBefore = ns.now() - (ns.CATALOG_REFRESH_S or 86400),
              kind = old.neutral and "neutral" or ns.data.playerKind() }
  setState("requesting", "A late answer from the server: reading it…")
  return true
end

ns.on("REPLICATE_ITEM_LIST_UPDATE", function()
  if not current or S.state ~= "requesting" then
    if S.state == "receiving" then return end           -- more updates while reading: nothing new
    if not acceptLate() then return end
  end
  GoldIntelDB.account.lastReplicateT = ns.now()
  local ok, total = ns.safe(C_AuctionHouse.GetNumReplicateItems)
  if not ok or not num(total) then return finish("failed", "Could not read result count") end
  current.serverTotal = total
  S.total, S.progress, S.lastProgressAt = total, 0, GetTime()
  setState("receiving", "Reading listings…")
  -- Watchdog: if reading stops advancing, save what we have as a partial scan instead of hanging.
  watchdog = C_Timer.NewTicker(3, function()
    if S.state == "receiving" and current and GetTime() - (S.lastProgressAt or 0) > STALL_SECONDS then
      finish("partial", string.format("Stalled at row %d of %d", S.progress or 0, S.total or 0))
    end
  end)
  processBatch(0, total)
end)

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
  if current and (S.state == "requesting") then finish("failed", "Auction House closed before data arrived") end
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

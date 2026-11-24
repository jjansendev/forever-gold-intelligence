-- Auction House scanner. Manual start only; reads listings, never buys/posts/cancels.
-- Uses C_AuctionHouse.ReplicateItems (present in Forever 1.60.1). On Mainline that call has a
-- 15-minute account-wide throttle; we track our own last successful call and refuse earlier.
-- Results are processed in small batches per frame (Mainline caps ~2000 replicate events/frame).
local _, ns = ...

local THROTTLE = 15 * 60
local TIMEOUT = 90
local NEUTRAL_SUBZONES = { ["Gadgetzan"] = true, ["Booty Bay"] = true, ["Everlook"] = true }

ns.scan = { state = "idle", progress = 0, total = 0, message = "" }
local S = ns.scan
local current, timeoutHandle

local function setState(state, message)
  S.state, S.message = state, message or ""
  ns.emit("SCAN")
end

function ns.scanCooldown()
  local last = GoldIntelDB.account.lastReplicateT or 0
  return math.max(0, THROTTLE - (ns.now() - last))
end

local function finish(state, message)
  if timeoutHandle then timeoutHandle:Cancel(); timeoutHandle = nil end
  if current then
    current.status = state
    current.complete = (state == "complete")
    current.tEnd = ns.now()
    current.count = #current.entries
    table.insert(GoldIntelDB.scans, current)
    local keep = GoldIntelDB.settings.keepScans or 10
    while #GoldIntelDB.scans > keep do table.remove(GoldIntelDB.scans, 1) end
  end
  current = nil
  setState(state, message)
end

function ns.startScan()
  if not ns.features.auctionScan then
    return setState("failed", "ReplicateItems is not available on this client (see /gi diag)")
  end
  if not S.ahOpen then return setState("idle", "Open the Auction House first") end
  if S.state == "requesting" or S.state == "receiving" then return end
  local cd = ns.scanCooldown()
  if cd > 0 then return setState("idle", string.format("Throttled: wait %dm %ds", math.floor(cd / 60), math.floor(cd % 60))) end
  current = {
    id = string.format("%s-%d", ns.charKey(), ns.now()), t = ns.now(), mode = "replicate",
    faction = string.lower(UnitFactionGroup("player") or "unknown"),
    zone = GetZoneText(), subzone = GetSubZoneText(),
    entries = {}, status = "requesting",
  }
  current.neutral = NEUTRAL_SUBZONES[current.subzone or ""] or NEUTRAL_SUBZONES[current.zone or ""] or false
  local ok, err = ns.safe(C_AuctionHouse.ReplicateItems)
  if not ok then
    current.error = tostring(err)
    return finish("failed", "ReplicateItems call failed")
  end
  setState("requesting", "Waiting for the server…")
  timeoutHandle = C_Timer.NewTimer(TIMEOUT, function()
    if S.state == "requesting" then finish("failed", "No response from the server (timeout)") end
  end)
end

local function processBatch(i, total)
  if not current then return end
  if not S.ahOpen then return finish("partial", "Auction House closed during processing") end
  local batch = GoldIntelDB.settings.scanBatch or 500
  local last = math.min(total - 1, i + batch - 1)
  local wantLinks = ns.features.auctionLinks
  for idx = i, last do
    -- returns: name, texture, count, qualityID, usable, level, levelType, minBid, minIncrement,
    --          buyoutPrice, bidAmount, highBidder, bidderFullName, owner, ownerFullName,
    --          saleStatus, itemID, hasAllInfo
    local ok, _, _, count, quality, _, level, _, minBid, _, buyout, _, _, _, _, _, _, itemID, hasAll =
      ns.safe(C_AuctionHouse.GetReplicateItemInfo, idx)
    if ok and itemID and count and not ns.isSecret(itemID) then
      local link = ""
      -- links (for random-suffix variants) only for uncommon+ equipment-quality rows
      if wantLinks and hasAll and quality and quality >= 2 then
        local okL, l = ns.safe(C_AuctionHouse.GetReplicateItemLink, idx)
        if okL and l and not ns.isSecret(l) then link = string.match(l, "|H(item:[^|]+)|h") or "" end
      end
      -- compact row: itemID,count,buyoutTotal,minBid,quality,level,itemString
      current.entries[#current.entries + 1] = string.format("%d,%d,%d,%d,%s,%s,%s",
        itemID, count, buyout or 0, minBid or 0, tostring(quality or ""), tostring(level or ""), link)
    end
  end
  S.progress = last + 1
  ns.emit("SCAN")
  if last + 1 >= total then
    finish("complete", string.format("Scan complete: %d listings", #current.entries))
  else
    C_Timer.After(0, function() processBatch(last + 1, total) end)
  end
end

ns.on("REPLICATE_ITEM_LIST_UPDATE", function()
  if not current or S.state ~= "requesting" then return end
  GoldIntelDB.account.lastReplicateT = ns.now()
  local ok, total = ns.safe(C_AuctionHouse.GetNumReplicateItems)
  if not ok or type(total) ~= "number" then return finish("failed", "Could not read result count") end
  current.serverTotal = total
  S.total, S.progress = total, 0
  setState("receiving", "Reading listings…")
  processBatch(0, total)
end)

ns.on("AUCTION_HOUSE_SHOW", function() S.ahOpen = true; ns.emit("SCAN") end)
ns.on("AUCTION_HOUSE_CLOSED", function()
  S.ahOpen = false
  if current and (S.state == "requesting") then finish("failed", "Auction House closed before data arrived") end
  ns.emit("SCAN")
end)

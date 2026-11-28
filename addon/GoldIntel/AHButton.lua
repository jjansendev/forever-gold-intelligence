-- A "Gold Intel" scan button on the Auction House window, automatic scans when the AH opens,
-- and a record of your own auctions. Reads only; never buys, posts or cancels anything.
--   Left-click: scan now (respects the 15-minute ReplicateItems throttle)
--   Right-click: turn automatic scanning on/off
--   Hover: last scan, cooldown, house type
local _, ns = ...

local button

local function ago(t)
  if not t or t == 0 then return "never" end
  local s = ns.now() - t
  if s < 90 then return "just now" end
  if s < 5400 then return math.floor(s / 60) .. " min ago" end
  if s < 172800 then return math.floor(s / 3600) .. " h ago" end
  return math.floor(s / 86400) .. " days ago"
end

local function lastScanTime()
  local scans = GoldIntelDB.scans or {}
  local last = scans[#scans]
  return last and (last.tEnd or last.t) or nil
end

local function label()
  if not button then return end
  local S = ns.scan
  if S.state == "receiving" and (S.total or 0) > 0 then
    button:SetText(string.format("Scanning %d%%", math.floor(100 * (S.progress or 0) / S.total)))
  elseif S.state == "requesting" then
    button:SetText("Requesting…")
  else
    local cd = ns.scanCooldown()
    button:SetText(cd > 0 and string.format("Scan in %dm", math.ceil(cd / 60)) or "Gold Intel scan")
  end
end

local function tooltip(self)
  GameTooltip:SetOwner(self, "ANCHOR_RIGHT")
  GameTooltip:AddLine("Gold Intel")
  local S = ns.scan
  local house = ns.scan.house
  GameTooltip:AddLine((house and house.neutral) and "Neutral auction house (15% cut)" or "Faction auction house (5% cut)", 1, 1, 1)
  GameTooltip:AddLine("Last scan: " .. ago(lastScanTime()), 1, 1, 1)
  local cd = ns.scanCooldown()
  GameTooltip:AddLine(cd > 0 and string.format("Next full scan possible in %dm %ds", math.floor(cd / 60), cd % 60)
    or "Full scan available", 1, 1, 1)
  if S.message and S.message ~= "" then GameTooltip:AddLine(S.message, 0.8, 0.8, 0.8, true) end
  GameTooltip:AddLine(" ")
  GameTooltip:AddLine("Left-click: scan now", 0.6, 0.8, 1)
  GameTooltip:AddLine("Right-click: automatic scan when the AH opens: " ..
    (GoldIntelDB.settings.autoScan and "|cff40ff40on|r" or "|cffff6060off|r"), 0.6, 0.8, 1)
  GameTooltip:Show()
end

local function create()
  if button then return button end
  local parent = AuctionHouseFrame or UIParent
  button = ns.ui.button(parent, "Gold Intel scan", 160, 24, "primary")
  _G.GoldIntelAHScanButton = button
  if AuctionHouseFrame then
    button:SetPoint("TOPLEFT", AuctionHouseFrame, "TOPRIGHT", 4, -28)   -- just outside the frame: never covers Blizzard UI
  else
    button:SetPoint("TOP", UIParent, "TOP", 0, -120)
  end
  button:RegisterForClicks("LeftButtonUp", "RightButtonUp")
  button:SetScript("OnClick", function(self, mouse)
    if mouse == "RightButton" then
      GoldIntelDB.settings.autoScan = not GoldIntelDB.settings.autoScan
      ns.print("Automatic scan when the Auction House opens: " .. (GoldIntelDB.settings.autoScan and "on" or "off"))
      if GameTooltip:IsOwned(self) then tooltip(self) end
    else
      ns.startScan()
    end
    label()
  end)
  button:HookScript("OnEnter", tooltip)
  button:HookScript("OnLeave", function() GameTooltip:Hide() end)
  -- keep the cooldown text current while the AH is open
  local acc = 0
  button:SetScript("OnUpdate", function(_, dt)
    acc = acc + dt
    if acc > 1 then acc = 0; label() end
  end)
  return button
end

ns.listen("SCAN", label)

-- While you stay at the AH (sniping, posting), run the full scan again whenever its 15-minute
-- cooldown is over, so prices stay current. Never while you're in the middle of buying.
function ns.maybeRescan()
  local st = GoldIntelDB.settings
  if not (st.autoScan and st.autoRescan ~= false) or not ns.scan.ahOpen or not ns.features.auctionScan then return end
  if ns.scanCooldown() > 0 or ns.scan.state == "requesting" or ns.scan.state == "receiving" then return end
  if (ns.sell and ns.sell.buy) or (ns.ah and ns.ah.quick) then return end
  if not ns.scan.lastAutoAt or ns.now() - ns.scan.lastAutoAt > 60 then
    ns.scan.lastAutoAt = ns.now()
    ns.startScan(true)
  end
end

-- ── your own auctions ──────────────────────────────────────────────────────
local unknownKey = false
local function readOwned()
  unknownKey = false
  local A = C_AuctionHouse
  if not (A and A.GetNumOwnedAuctions and A.GetOwnedAuctionInfo) then return end
  local okN, n = ns.safe(A.GetNumOwnedAuctions)
  if not okN or type(n) ~= "number" or ns.isSecret(n) then return end
  local items, list = {}, {}
  for i = 1, n do
    local ok, a = ns.safe(A.GetOwnedAuctionInfo, i)
    if ok and type(a) == "table" and a.itemKey and type(a.itemKey.itemID) == "number" and not ns.isSecret(a.itemKey.itemID) then
      local id, qty = a.itemKey.itemID, tonumber(a.quantity) or 1
      if a.status ~= 1 then                         -- 1 = sold (waiting in the mailbox)
        items[id] = (items[id] or 0) + qty
      end
      -- item, qty, buyout of the whole auction, status (1 = sold), seconds left, auction id, unit price
      -- (empty while the game doesn't say whether it's a commodity: then re-read when it does)
      local unit, total, known = ns.ownedAuctionPrice(a)
      if not known and (tonumber(a.buyoutAmount) or 0) > 0 then unknownKey = true end
      table.insert(list, string.format("%d,%d,%d,%d,%d,%d,%s", id, qty, total or 0,
        tonumber(a.status) or 0, tonumber(a.timeLeftSeconds) or 0, tonumber(a.auctionID) or 0,
        (known and unit) and string.format("%d", unit) or ""))
      ns.catalogItem(id)
    end
  end
  local c = ns.char()
  -- this house's auctions (the neutral and faction houses each list only their own)
  local house = (ns.detectHouse and ns.detectHouse() or {}).neutral and "n" or "f"
  c.owned = c.owned or {}
  c.owned[house] = { t = ns.now(), list = list, items = items }
  -- your auctions as an inventory place: both houses together
  local all = {}
  for _, h in pairs(c.owned) do
    for iid, q in pairs(h.items or {}) do all[iid] = (all[iid] or 0) + q end
  end
  c.inventory.auctions = { t = ns.now(), items = all, list = list }
end

ns.on("OWNED_AUCTIONS_UPDATED", readOwned)
-- the game learned an item key's details (commodity or not): read your auctions again (no server call)
if C_AuctionHouse and C_AuctionHouse.GetItemKeyInfo then
  pcall(ns.on, "ITEM_KEY_ITEM_INFO_RECEIVED", function() if unknownKey then readOwned() end end)
end

local rescanTicker
ns.on("AUCTION_HOUSE_CLOSED", function() if rescanTicker then rescanTicker:Cancel(); rescanTicker = nil end end)

ns.on("AUCTION_HOUSE_SHOW", function()
  if rescanTicker then rescanTicker:Cancel() end
  rescanTicker = C_Timer.NewTicker(5, function() ns.maybeRescan() end)
  create():Show()
  label()
  if C_AuctionHouse and C_AuctionHouse.QueryOwnedAuctions then ns.safe(C_AuctionHouse.QueryOwnedAuctions, {}) end
  if GoldIntelDB.settings.autoScan and ns.scanCooldown() == 0 and ns.features.auctionScan then
    C_Timer.After(1.5, function()
      if ns.scan.ahOpen and ns.scanCooldown() == 0 and ns.scan.state ~= "requesting" and ns.scan.state ~= "receiving" then
        ns.print("Automatic scan started (right-click the Gold Intel button on the AH to turn this off).")
        ns.startScan()
      end
    end)
  end
end)

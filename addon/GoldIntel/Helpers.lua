-- Small helpers around town:
--   Neutral scan reminder: entering Gadgetzan, Booty Bay or Everlook when your Neutral prices are
--   stale (Neutral/faction flips depend on your own scans there).
--   Sell junk: a "Sell junk" button beside the merchant window; each press sells up to 10 grey items
--   (never on its own: one press per batch, no timers).
local _, ns = ...
local D = ns.data

-- ── Neutral reminder ───────────────────────────────────────────────────────
local NEUTRAL_TOWNS = { ["Gadgetzan"] = true, ["Booty Bay"] = true, ["Everlook"] = true }
local lastNudge = 0

-- seconds since the newest Neutral price you have (your own scans or the app's data), or nil if never
function ns.neutralAge()
  local newest = 0
  for _, sc in ipairs(GoldIntelDB.scans or {}) do
    if sc.neutral then newest = math.max(newest, sc.tEnd or sc.t or 0) end
  end
  local m = D.market("neutral")
  if m and m.t then newest = math.max(newest, D.fileTime(m.t)) end   -- the file's clock on the realm's (GB-149)
  if newest == 0 then return nil end
  return ns.now() - newest
end

function ns.checkNeutralReminder()
  local s = GoldIntelDB.settings
  if not s.neutralReminder then return false end
  local sub, zone = GetSubZoneText() or "", GetZoneText() or ""
  if not (NEUTRAL_TOWNS[sub] or NEUTRAL_TOWNS[zone]) then return false end
  if ns.now() - lastNudge < 1800 then return false end
  local age = ns.neutralAge()
  local stale = (s.neutralStaleHours or 6) * 3600
  if age and age < stale then return false end
  lastNudge = ns.now()
  local msg = age and ("Neutral AH prices are " .. ns.ago(age):gsub(" ago", " old") .. ": check prices here (Auctionator's scan or a search) before a Neutral/faction flip.")
              or "No Neutral AH prices yet: check prices here (Auctionator's scan or a search) before a Neutral/faction flip."
  ns.print(msg)
  if UIErrorsFrame then UIErrorsFrame:AddMessage("Gold Intel: " .. msg, ns.ui.C.gold[1], ns.ui.C.gold[2], ns.ui.C.gold[3]) end
  return true
end

for _, ev in ipairs({ "ZONE_CHANGED", "ZONE_CHANGED_NEW_AREA", "ZONE_CHANGED_INDOORS", "PLAYER_ENTERING_WORLD" }) do
  ns.on(ev, function() C_Timer.After(2, ns.checkNeutralReminder) end)
end

-- ── sell junk ──────────────────────────────────────────────────────────────
local PER_PRESS = 10     -- gentle: the server drops sales sent too fast; press again for the rest
local junkBtn

function ns.junkSlots()
  local out = {}
  for bag = 0, ns.lastBag() do
    local okN, n = pcall(C_Container.GetContainerNumSlots, bag)
    for slot = 1, (okN and type(n) == "number" and n or 0) do
      local ok, info = pcall(C_Container.GetContainerItemInfo, bag, slot)
      if ok and type(info) == "table" and info.quality == 0 and not info.hasNoValue and not info.isLocked
          and type(info.itemID) == "number" and not ns.isSecret(info.itemID) then
        ns.catalogItem(info.itemID)
        local e = GoldIntelDB.items[info.itemID]
        local value = (e and e.sell or 0) * (info.stackCount or 1)
        if value > 0 then out[#out + 1] = { bag = bag, slot = slot, value = value } end
      end
    end
  end
  return out
end

local function paintJunk()
  if not junkBtn then return end
  local list = ns.junkSlots()
  if #list == 0 or not GoldIntelDB.settings.sellJunk or GoldIntelDB.settings.sellJunkBlocked then junkBtn:Hide(); return end
  local total = 0
  for _, j in ipairs(list) do total = total + j.value end
  junkBtn:SetText(string.format("Sell junk (%d)", #list))
  if junkBtn.SetTip then junkBtn:SetTip("Sell junk", string.format("Sells up to %d grey items per press (%s in all). Buyback keeps the last 12.", PER_PRESS, ns.money(total))) end
  junkBtn:Show()
end

-- One press: sell up to PER_PRESS grey items now (called from a click or /gi selljunk).
function ns.sellJunk(manual)
  if not (MerchantFrame and MerchantFrame:IsShown()) then if manual then ns.print("Open a merchant first.") end; return 0 end
  local list = ns.junkSlots()
  if #list == 0 then if manual then ns.print("No junk to sell.") end; return 0 end
  local sold, value, blocked = 0, 0, false
  ns.junkBlocked = nil
  for i = 1, math.min(PER_PRESS, #list) do
    local j = list[i]
    C_Container.UseContainerItem(j.bag, j.slot)
    if ns.junkBlocked then blocked = true; break end      -- set by the handler below
    sold, value = sold + 1, value + j.value
  end
  if not blocked then
    local left = #list - sold
    ns.print(string.format("Sold %d junk item(s) for %s.%s", sold, ns.money(value), left > 0 and string.format(" %d more: press again.", left) or ""))
  end
  C_Timer.After(0.5, paintJunk)
  return sold
end

ns.on("MERCHANT_SHOW", function()
  if not junkBtn and MerchantFrame and ns.ui then
    junkBtn = ns.ui.button(MerchantFrame, "Sell junk", 120, 22, "primary")
    junkBtn:SetPoint("TOPLEFT", MerchantFrame, "TOPRIGHT", 4, -28)    -- outside the frame: covers nothing
    junkBtn:SetScript("OnClick", ns.pressed(function() ns.sellJunk(true) end))
  end
  C_Timer.After(0.4, paintJunk)
end)
ns.on("BAG_UPDATE_DELAYED", function() if junkBtn and junkBtn:IsShown() then paintJunk() end end)

ns.listen("ACTION_BLOCKED", function(fn)
  if not tostring(fn):find("UseContainerItem") then return end
  ns.junkBlocked = true
  GoldIntelDB.settings.sellJunkBlocked = true
  if junkBtn then junkBtn:Hide() end
  ns.print("This client doesn't let addons sell items; Gold Intel's Sell junk is off. " ..
           "Use the game's own Sell Junk button.")
end)

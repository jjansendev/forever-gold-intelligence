-- Small helpers around town:
--   Neutral scan reminder: entering Gadgetzan, Booty Bay or Everlook when your Neutral prices are
--   stale (Neutral/faction flips depend on your own scans there).
--   Sell junk: grey items go to the vendor when you open a merchant (shown as a total).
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
  if m and m.t then newest = math.max(newest, m.t) end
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
  local msg = age and ("Neutral AH prices are " .. ns.ago(age):gsub(" ago", " old") .. ": scan here to refresh Neutral/faction flips.")
              or "No Neutral AH prices yet: scan here so Gold Intel can find Neutral/faction flips."
  ns.print(msg)
  if UIErrorsFrame then UIErrorsFrame:AddMessage("Gold Intel: " .. msg, 0.83, 0.69, 0.22) end
  return true
end

for _, ev in ipairs({ "ZONE_CHANGED", "ZONE_CHANGED_NEW_AREA", "ZONE_CHANGED_INDOORS", "PLAYER_ENTERING_WORLD" }) do
  ns.on(ev, function() C_Timer.After(2, ns.checkNeutralReminder) end)
end

-- ── sell junk ──────────────────────────────────────────────────────────────
local selling
local PER_TICK, TICK = 10, 0.3     -- gentle: the server drops sales sent too fast

function ns.junkSlots()
  local out = {}
  for bag = 0, (NUM_BAG_SLOTS or 4) do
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

function ns.sellJunk(manual)
  if selling then return end
  local list = ns.junkSlots()
  if #list == 0 then if manual then ns.print("No junk to sell.") end; return end
  local total, i = 0, 0
  for _, j in ipairs(list) do total = total + j.value end
  selling = { n = #list }
  local function step(ticker)
    if not selling or not (MerchantFrame and MerchantFrame:IsShown()) then
      if ticker then ticker:Cancel() end
      selling = nil
      return
    end
    for _ = 1, PER_TICK do
      i = i + 1
      local j = list[i]
      if not j then break end
      C_Container.UseContainerItem(j.bag, j.slot)
      if not selling then return end                 -- blocked: stopped by the handler below
    end
    if i >= #list then
      if ticker then ticker:Cancel() end
      selling = nil
      ns.print(string.format("Sold %d junk item(s) for %s.", #list, ns.money(total)))
    end
  end
  step(nil)
  if selling then C_Timer.NewTicker(TICK, step) end
end

ns.on("MERCHANT_SHOW", function()
  if GoldIntelDB.settings.sellJunk and not GoldIntelDB.settings.sellJunkBlocked then
    C_Timer.After(0.4, function() ns.sellJunk(false) end)
  end
end)
ns.on("MERCHANT_CLOSED", function() selling = nil end)

ns.on("ADDON_ACTION_BLOCKED", function(_, addon, fn)
  if addon ~= "GoldIntel" or not selling then return end
  selling = nil
  GoldIntelDB.settings.sellJunkBlocked = true
  ns.print("This client doesn't let addons sell items automatically; automatic junk selling is off. " ..
           "Use the game's own Sell Junk button.")
end)

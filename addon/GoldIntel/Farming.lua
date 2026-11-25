-- Farming sessions. Item gains are measured as bag-count increases (not by parsing loot chat,
-- which may be restricted), and only while no vendor/mail/AH/trade/bank window is open so
-- purchases and mail pickups are not counted as farmed loot.
local _, ns = ...

ns.session = nil
local baseline
local blocked = {}

local function isBlocked()
  for _, v in pairs(blocked) do if v then return true end end
  return false
end

for ev, key in pairs({ MERCHANT_SHOW = "m", MAIL_SHOW = "mail", AUCTION_HOUSE_SHOW = "ah",
                      TRADE_SHOW = "trade", BANKFRAME_OPENED = "bank" }) do
  ns.on(ev, function() blocked[key] = true end)
end
for ev, key in pairs({ MERCHANT_CLOSED = "m", MAIL_CLOSED = "mail", AUCTION_HOUSE_CLOSED = "ah",
                      TRADE_CLOSED = "trade", BANKFRAME_CLOSED = "bank" }) do
  ns.on(ev, function()
    blocked[key] = nil
    if ns.session then baseline = ns.bagCounts() end   -- re-baseline after a window closes
  end)
end

local function money()
  local ok, m = ns.safe(GetMoney)
  if ok and type(m) == "number" and not ns.isSecret(m) then return m end
  return nil
end

function ns.startSession()
  if ns.session then return ns.print("A session is already running") end
  if not ns.features.bags then return ns.print("Bag API unavailable; cannot track loot (see /gi diag)") end
  baseline = ns.bagCounts() or {}
  ns.session = {
    id = string.format("%s-%d", ns.charKey(), ns.now()), char = ns.charKey(),
    startT = ns.now(), startMoney = money(), zone = GetZoneText(), items = {}, lootCopper = 0,
    otherCopper = 0,
  }
  GoldIntelCharDB.activeSession = ns.session        -- survives /reload and logout
  ns.print("Farming session started in " .. (ns.session.zone or "?"))
  ns.emit("SESSION")
end

function ns.stopSession()
  local s = ns.session
  if not s then return ns.print("No session running") end
  s.endT = ns.now()
  s.endMoney = money()
  table.insert(GoldIntelDB.sessions, s)
  if ns.markDirty then ns.markDirty("sessions") end
  ns.session = nil
  GoldIntelCharDB.activeSession = nil
  baseline = nil
  ns.print(string.format("Session saved: %d min", math.floor((s.endT - s.startT) / 60)))
  ns.emit("SESSION")
  ns.offerSave(string.format("Farming session finished (%d min).", math.floor((s.endT - s.startT) / 60)))
end

ns.on("BAG_UPDATE_DELAYED", function()
  local s = ns.session
  if not s or isBlocked() or not baseline then return end
  local now = ns.bagCounts()
  if not now then return end
  for id, n in pairs(now) do
    local gained = n - (baseline[id] or 0)
    if gained > 0 then
      s.items[id] = (s.items[id] or 0) + gained
      ns.catalogItem(id)
    end
  end
  baseline = now     -- decreases (used/destroyed items) are not counted as negative loot
  ns.emit("SESSION")
end)

ns.listen("MONEY", function(delta, ctx)
  local s = ns.session
  if not s then return end
  if ctx == "loot" and delta > 0 then
    s.lootCopper = s.lootCopper + delta
  else
    s.otherCopper = s.otherCopper + delta
  end
  ns.emit("SESSION")
end)

-- Rough in-game estimate only: vendor value of looted items (AH values live in the companion).
function ns.sessionVendorValue(s)
  local total = 0
  for id, n in pairs(s.items) do
    local e = GoldIntelDB.items[id]
    if e and e.sell then total = total + e.sell * n end
  end
  return total
end

ns.on("PLAYER_LOGIN", function()
  local s = GoldIntelCharDB and GoldIntelCharDB.activeSession
  if s and ns.features.bags then
    ns.session = s
    s.resumedT = ns.now()     -- anything gained while logged out is not counted
    baseline = ns.bagCounts() or {}
    ns.print("Resumed farming session")
  end
end)

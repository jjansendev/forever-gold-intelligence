-- Farming sessions. Item gains are measured as bag-count increases (not by parsing loot chat,
-- which may be restricted), only while a loot window is open (or just closed: auto-loot closes it
-- before the bags update) and no vendor/mail/AH/trade/bank window is open. So purchases, mail
-- pickups, crafts and quest rewards are not counted as farmed loot (GI-073).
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
    if ns.session then baseline = ns.bagCounts() end   -- re-baseline after a window closes (unreadable: nil, the next readable read sets it)
  end)
end

-- loot windows: gains count while one is open and for LOOT_GRACE seconds after it closes
local LOOT_GRACE = 3
local lootOpen, lootUntil, fromItem = false, 0, false
-- a loot window from one of your own items (disenchanting, a lockbox, a clam: source GUID "Item-..."), or
-- while a disenchant cast is waiting for its loot, isn't farmed loot (TAB-GAMEB-005)
local function itemLoot()
  if GetLootSourceInfo then
    local ok, guid = pcall(GetLootSourceInfo, 1)
    if ok and type(guid) == "string" and not ns.isSecret(guid) and guid:match("^Item%-") then return true end
  end
  local de = ns.de
  if type(de) == "table" and type(de.open) == "table" then
    local gt = GetTime()
    for _, e in ipairs(de.open) do
      if type(e) == "table" and not e.looted and gt - (e.at or 0) <= (de.WINDOW or 0) then return true end
    end
  end
  return false
end
ns.farmItemLoot = itemLoot
ns.on("LOOT_OPENED", function()
  fromItem = itemLoot()
  lootOpen = not fromItem
end)
ns.on("LOOT_CLOSED", function()
  lootOpen = false
  if fromItem then fromItem = false; lootUntil = 0 else lootUntil = GetTime() + LOOT_GRACE end
end)
local function looting() return lootOpen or GetTime() <= lootUntil end
ns.farmLooting = looting

local function money()
  local ok, m = ns.safe(GetMoney)
  if ok and type(m) == "number" and not ns.isSecret(m) then return m end
  return nil
end

function ns.startSession()
  if ns.session then return ns.print("A session is already running") end
  if not ns.features.bags then return ns.print("Bag API unavailable; cannot track loot (see /gi diag)") end
  baseline = ns.bagCounts()      -- nil when unreadable: the first readable BAG_UPDATE_DELAYED sets it (never {}: the whole bag would count as loot)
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
  if ns.capSessions then ns.capSessions() end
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
  if not s or isBlocked() then return end
  local now = ns.bagCounts()
  if not now then return end
  if not baseline then baseline = now; return end   -- first readable read: baseline only, no loot
  if not looting() then baseline = now; return end   -- not from a loot window: re-baseline only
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

ns.on("PLAYER_LOGIN", function()
  local s = GoldIntelCharDB and GoldIntelCharDB.activeSession
  if s and ns.features.bags then
    ns.session = s
    s.resumedT = ns.now()     -- anything gained while logged out is not counted
    baseline = ns.bagCounts()      -- nil if unreadable yet: see BAG_UPDATE_DELAYED
    ns.print("Resumed farming session")
  end
end)

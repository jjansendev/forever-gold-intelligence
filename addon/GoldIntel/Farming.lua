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
ns.farmBlocked = isBlocked

local function money()
  local ok, m = ns.safe(GetMoney)
  if ok and type(m) == "number" and not ns.isSecret(m) then return m end
  return nil
end

-- ── active time (SPEC-3 E4) ────────────────────────────────────────────────
-- A session's clock counts only time it is running: activeSec is what is already counted, runT is when the
-- current running stretch began. Pause, AFK and logout fold the stretch into activeSec and stop the clock.
-- Sessions saved before this (no activeSec) fall back to endT - startT. Additive fields: the app ignores them.
local MIN_RATE_SEC = 300        -- [ESTIMATED] no rate under 5 min of active time
ns.FARM_MIN_RATE_SEC = MIN_RATE_SEC

local function fold(s, now)
  if s.runT then s.activeSec = (s.activeSec or 0) + math.max(0, now - s.runT); s.runT = nil end
end

-- seconds counted, legacy (true when the session has no activeSec: the span includes time logged out)
function ns.farmActive(s, now)
  now = now or ns.now()
  if type(s.activeSec) ~= "number" then return math.max(0, (s.endT or now) - (s.startT or now)), true end
  local a = s.activeSec
  if s.runT and not s.pausedAt then a = a + math.max(0, now - s.runT) end
  return a, false
end

-- "running" | "manual" | "afk"
function ns.farmState(s)
  if not s or not s.pausedAt then return "running" end
  return s.pauseWhy == "afk" and "afk" or "manual"
end

function ns.pauseSession(why)
  local s = ns.session
  if not s then return false end
  why = why == "afk" and "afk" or "manual"
  if s.pausedAt then
    if why == "manual" then s.pauseWhy = "manual" end      -- a manual pause on top of AFK stays when AFK clears
    ns.emit("SESSION")
    return true
  end
  fold(s, ns.now())
  s.pausedAt, s.pauseWhy = ns.now(), why
  ns.emit("SESSION")
  return true
end

function ns.resumeSession(why)
  local s = ns.session
  if not s or not s.pausedAt then return false end
  if why == "afk" and s.pauseWhy ~= "afk" then return false end     -- AFK clearing never undoes a manual pause
  s.runT, s.pausedAt, s.pauseWhy = ns.now(), nil, nil
  ns.emit("SESSION")
  return true
end

function ns.startSession()
  if ns.session then return ns.print("A session is already running") end
  if not ns.features.bags then return ns.print("Bag API unavailable; cannot track loot (see /gi diag)") end
  baseline = ns.bagCounts()      -- nil when unreadable: the first readable BAG_UPDATE_DELAYED sets it (never {}: the whole bag would count as loot)
  ns.session = {
    id = string.format("%s-%d", ns.charKey(), ns.now()), char = ns.charKey(),
    startT = ns.now(), startMoney = money(), zone = GetZoneText(), items = {}, lootCopper = 0,
    otherCopper = 0,
    activeSec = 0, runT = ns.now(),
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
  fold(s, s.endT)
  s.runT, s.pausedAt, s.pauseWhy = nil, nil, nil
  table.insert(GoldIntelDB.sessions, s)
  if ns.capSessions then ns.capSessions() end
  if ns.markDirty then ns.markDirty("sessions") end
  ns.session = nil
  GoldIntelCharDB.activeSession = nil
  baseline = nil
  local summary = ns.farmSummary(s)
  ns.print(summary)
  ns.emit("SESSION")
  ns.offerSave(string.format("Farming session finished (%d min active).", math.floor((s.activeSec or 0) / 60)))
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

-- logout, exit and /reload: stop the clock here (what WoW saves next has no running stretch)
ns.on("PLAYER_LOGOUT", function()
  local s = ns.session
  if s and type(s.activeSec) == "number" then fold(s, ns.now()) end
end)

ns.on("PLAYER_LOGIN", function()
  local s = GoldIntelCharDB and GoldIntelCharDB.activeSession
  if s and ns.features.bags then
    ns.session = s
    s.resumedT = ns.now()     -- anything gained while logged out is not counted
    baseline = ns.bagCounts()      -- nil if unreadable yet: see BAG_UPDATE_DELAYED
    local now = ns.now()
    if type(s.activeSec) ~= "number" then
      -- a session from before active time was kept: count up to the last save, none of the time since
      s.activeSec = math.max(0, math.min(now, GoldIntelDB.savedAt or s.startT) - s.startT)
      s.runT = nil
      s.activeApprox = true        -- the save time is account-wide, so another character's logout may have cut it short or stretched it
    elseif s.runT then
      -- no logout fold (a crash): that stretch can't be told from time logged out, so it isn't counted
      ns.print("Farming session resumed; time since the last save isn't counted.")
      s.runT = nil
    end
    if s.pausedAt and s.pauseWhy == "afk" and ns.farmAfk and ns.farmAfk() == false then
      s.pausedAt, s.pauseWhy = nil, nil
    end
    if not s.pausedAt then
      if ns.farmAfk() == true then s.pausedAt, s.pauseWhy = now, "afk" else s.runT = now end
    end
    ns.print("Resumed farming session")
  end
end)

-- AFK auto-pause: PLAYER_FLAGS_CHANGED + UnitIsAFK("player"), unverified in the Forever client (SPEC-3 Q1). A missing
-- event or function is not an error: Pause then stays manual only.
function ns.farmAfk()
  if type(UnitIsAFK) ~= "function" then return nil end
  local ok, r = pcall(UnitIsAFK, "player")
  if not ok or ns.isSecret(r) then return nil end
  return r and true or false
end
local afkFrame = CreateFrame("Frame")
pcall(afkFrame.RegisterEvent, afkFrame, "PLAYER_FLAGS_CHANGED")   -- a client without the event: no AFK pause, manual only
afkFrame:SetScript("OnEvent", function(_, _, unit)
  if unit ~= nil and unit ~= "player" then return end
  if not ns.session then return end
  local afk = ns.farmAfk()
  if afk == true then ns.pauseSession("afk")
  elseif afk == false then ns.resumeSession("afk") end
end)

-- ── the figures (SPEC-3 E0-E3): ONE function for the HUD, the Farming tab and the End summary ─────────
-- Loot is valued per item id: the AH price after the cut (a current, non-median price only) or the vendor price,
-- whichever is higher. An item with neither is UNPRICED: named, counted and left out of the value, never 0.
-- Every rate is integer copper (floored). No rate under MIN_RATE_SEC of active time. otherCopper is in no rate.
function ns.farmFigures(s, now)
  local D = ns.data
  now = now or ns.now()
  local f = { rows = {}, unpriced = {}, unpricedN = 0 }
  f.active, f.legacy = ns.farmActive(s, now)
  f.legacyLoggedOut = (f.legacy and s.resumedT ~= nil) or s.activeApprox == true
  f.state = (not s.endT) and ns.farmState(s) or "ended"
  f.lootCopper, f.otherCopper = s.lootCopper or 0, s.otherCopper or 0
  f.rateOk = f.active >= MIN_RATE_SEC
  local kind = D.playerKind()
  local cut = D.cutRate(kind)
  local sum, nPriced, ageMax, anyAh = 0, 0, nil, false
  for id, n in pairs(s.items or {}) do
    local r = D.resale(D.item(id, kind), kind)
    local ahNet, why
    if r and type(r.value) == "number" and r.value > 0 and r.basis ~= "median" and not (r.flags and r.flags.stale) then
      ahNet = math.floor(r.value * (1 - cut))
    elseif r then why = "no current price" end
    local cat = GoldIntelDB.items[id]
    local vend = cat and type(cat.sell) == "number" and cat.sell > 0 and cat.sell or nil
    local unit = math.max(ahNet or 0, vend or 0)
    if unit > 0 then
      local viaAh = (ahNet or 0) >= (vend or 0) and ahNet ~= nil
      f.rows[#f.rows + 1] = { id = id, n = n, unit = unit, value = unit * n, src = viaAh and "ah" or "vendor" }
      sum, nPriced = sum + unit * n, nPriced + 1
      if viaAh then
        anyAh = true
        local a = r.age or D.age(kind)
        if a and (not ageMax or a > ageMax) then ageMax = a end
      end
    else
      f.unpriced[#f.unpriced + 1] = { id = id, n = n, reason = why or "no price" }
    end
  end
  f.unpricedN = #f.unpriced
  table.sort(f.rows, function(a, b) if a.value ~= b.value then return a.value > b.value end return a.id < b.id end)
  table.sort(f.unpriced, function(a, b) return a.id < b.id end)
  if next(s.items or {}) == nil then f.lootValue = 0
  elseif nPriced > 0 then f.lootValue = sum end          -- nil: items, none priced
  f.vendorOnly = nPriced > 0 and not anyAh
  f.age = anyAh and ageMax or nil
  f.ageStale = f.age ~= nil and f.age > D.LIVE_MAX
  f.kind, f.cutLabel = kind, D.cutLabel(kind)
  if f.rateOk then
    f.coinH = math.floor(f.lootCopper * 3600 / f.active)
    f.lootH = f.lootValue and math.floor(f.lootValue * 3600 / f.active) or nil
    f.totalH = math.floor((f.lootCopper + (f.lootValue or 0)) * 3600 / f.active)
  end
  return f
end

local function signed(c) return (c < 0 and "-" or "+") .. ns.money(math.abs(c)) end
local function minutes(sec) return math.floor(sec / 60) end

-- the lines, shared word for word by the HUD and the tab. Missing is "–" with the reason, never 0.
function ns.farmText(f)
  local t = {}
  local state = f.state == "manual" and "  ·  paused" or f.state == "afk" and "  ·  AFK – paused" or ""
  t.active = "Active " .. minutes(f.active) .. "m" .. state
  if f.legacyLoggedOut then t.active = t.active .. "  (time includes logged-out time)" end
  local un = f.unpricedN > 0 and (f.unpricedN .. " unpriced") or nil
  if not f.rateOk then
    local why = "needs " .. minutes(MIN_RATE_SEC) .. " min of active time"
    t.coin, t.loot, t.total = "Coin: –  (" .. why .. ")", "Loot: –  (" .. why .. ")", "Total: –  (" .. why .. ")"
  else
    t.coin = "Coin: " .. ns.money(f.coinH) .. "/h  (looted, observed)"
    local age
    if f.vendorOnly then age = "vendor prices only"
    elseif f.age then
      age = "prices " .. ns.shortAge(f.age)
      if f.ageStale then age = ns.col("warn") .. age .. "|r" end
    end
    if f.lootValue == nil then
      t.loot = "Loot: –  (" .. (un or "no prices") .. ")"
      t.total = "Total: " .. ns.money(f.totalH) .. "/h  (coin only, " .. (un or "no prices") .. ")"
    else
      t.loot = "Loot: ~" .. ns.money(f.lootH) .. "/h  (estimate, if all sells" .. (age and (" · " .. age) or "") .. ")"
        .. (un and ("  · " .. un) or "")
      t.total = "Total: ~" .. ns.money(f.totalH) .. "/h  (estimate, if all loot sells)"
        .. (un and ("  · lower bound, " .. un) or "")
    end
  end
  t.other = "Other gold: " .. signed(f.otherCopper) .. " (vendor, repairs, quests, mail – not in the rates)"
  t.valuation = "Valued at your " .. (f.kind:sub(1, 1):upper() .. f.kind:sub(2)) .. " auction house, " .. f.cutLabel
    .. " cut, deposit not counted; the vendor price where it is higher."
  local names = {}
  for i, u in ipairs(f.unpriced) do
    if i > 8 then names[#names + 1] = "…"; break end
    names[#names + 1] = u.n .. "x " .. ns.itemName(u.id) .. " (" .. u.reason .. ")"
  end
  t.unpriced = #names > 0 and ("Unpriced, not counted: " .. table.concat(names, ", ")) or nil
  return t
end

-- E5: one line when a session ends
function ns.farmSummary(s)
  local f = ns.farmFigures(s)
  local parts = { "Session " .. minutes(f.active) .. "m active" .. (f.legacyLoggedOut and " (time includes logged-out time)" or "") }
  if f.rateOk then
    parts[#parts + 1] = "coin " .. ns.money(f.coinH) .. "/h (observed)"
    local age = f.vendorOnly and "vendor prices only" or (f.age and ("prices " .. ns.shortAge(f.age)) or nil)
    parts[#parts + 1] = (f.lootValue == nil and "total " or "total ~") .. ns.money(f.totalH) .. "/h ("
      .. (f.lootValue == nil and "coin only" or ("estimate, if all loot sells" .. (age and (", " .. age) or ""))) .. ")"
  else
    parts[#parts + 1] = "no rate (needs " .. minutes(MIN_RATE_SEC) .. " min of active time)"
  end
  if f.unpricedN > 0 then parts[#parts + 1] = f.unpricedN .. " unpriced" end
  parts[#parts + 1] = "other gold " .. signed(f.otherCopper) .. " (not in the rate)"
  return table.concat(parts, " · ")
end

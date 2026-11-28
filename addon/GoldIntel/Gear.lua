-- Gear: what each character wears and how its talent points are spent, for the app's "Upgrades for
-- you" page (AH items that beat what you wear, for your class and build). Read-only: it only looks at
-- your own character. Every API is feature-detected and called through pcall, so a client without
-- one of them just records less.
--
-- GoldIntelDB.characters[key].gear    = { t, level, items = { { s = slot, id, link, stats = {...} } } }
-- GoldIntelDB.characters[key].talents = { t, level, via, tabs = { { i, name, points } } }
local _, ns = ...

local SLOT_FIRST, SLOT_LAST = 1, 19

local function plain(v)
  return v ~= nil and not ns.isSecret(v)
end

-- the item's stats as the client reports them for this exact link (random suffix included)
local function linkStats(link)
  local fn = (C_Item and C_Item.GetItemStats) or GetItemStats
  if type(fn) ~= "function" then return nil end
  local ok, st = pcall(fn, link)
  if not ok or type(st) ~= "table" then return nil end
  local out, n = {}, 0
  for k, v in pairs(st) do
    if type(k) == "string" and type(v) == "number" and plain(v) and v ~= 0 then out[k] = v; n = n + 1 end
  end
  return n > 0 and out or nil
end

function ns.collectGear()
  local c = ns.char and GoldIntelDB and GoldIntelDB.characters and ns.char()
  if not c then return nil end
  if type(GetInventoryItemLink) ~= "function" then return nil end
  local items = {}
  for slot = SLOT_FIRST, SLOT_LAST do
    local ok, link = pcall(GetInventoryItemLink, "player", slot)
    if ok and type(link) == "string" and plain(link) then
      local id = tonumber(link:match("item:(%d+)"))
      if id then
        items[#items + 1] = { s = slot, id = id, link = link, stats = linkStats(link) }
        if ns.catalogItem and not ns.catalogItem(id) and ns.queueName then ns.queueName(id) end
      end
    end
  end
  local okL, level = pcall(UnitLevel, "player")
  level = okL and type(level) == "number" and plain(level) and level or nil
  c.gear = { t = ns.now(), level = level, items = items }
  if level and c.info then c.info.level = level end
  return c.gear
end

-- points per talent tree. Summing each talent's rank works on every client that has GetTalentInfo;
-- GetTalentTabInfo's own "points spent" moved position between clients, so it's only the fallback.
local function tabPoints(tab)
  if type(GetNumTalents) == "function" and type(GetTalentInfo) == "function" then
    local ok, n = pcall(GetNumTalents, tab)
    if ok and type(n) == "number" and n > 0 then
      local sum = 0
      for i = 1, n do
        local okI, _, _, _, _, rank = pcall(GetTalentInfo, tab, i)
        if okI and type(rank) == "number" and plain(rank) then sum = sum + rank end
      end
      return sum, "GetTalentInfo"
    end
  end
  return nil
end

function ns.collectTalents()
  local c = ns.char and GoldIntelDB and GoldIntelDB.characters and ns.char()
  if not c or type(GetNumTalentTabs) ~= "function" then return nil end
  local ok, tabs = pcall(GetNumTalentTabs)
  if not ok or type(tabs) ~= "number" or tabs < 1 then return nil end
  local out, via = {}, nil
  for tab = 1, math.min(tabs, 5) do
    local name, spent
    if type(GetTalentTabInfo) == "function" then
      local r = { pcall(GetTalentTabInfo, tab) }
      if r[1] then
        -- Classic 1.x: name, icon, pointsSpent, background; newer: id, name, description, icon, pointsSpent, ...
        if type(r[2]) == "string" then name, spent = r[2], r[4]
        elseif type(r[3]) == "string" then name, spent = r[3], r[6] end
      end
    end
    local pts, how = tabPoints(tab)
    if pts == nil and type(spent) == "number" and plain(spent) then pts, how = spent, "GetTalentTabInfo" end
    via = via or how
    out[#out + 1] = { i = tab, name = plain(name) and name or nil, points = pts }
  end
  local okL, level = pcall(UnitLevel, "player")
  c.talents = { t = ns.now(), level = okL and plain(level) and level or nil, via = via, tabs = out }
  return c.talents
end

local refreshGear = ns.coalesce(function() pcall(ns.collectGear) end, 0.5)
local refreshTalents = ns.coalesce(function() pcall(ns.collectTalents) end, 0.5)
local function refreshAll() refreshGear(); refreshTalents() end

-- own frame with pcall'd RegisterEvent: an event this client doesn't know must not break the addon
local ef = CreateFrame("Frame")
for _, e in ipairs({ "PLAYER_ENTERING_WORLD", "PLAYER_EQUIPMENT_CHANGED", "CHARACTER_POINTS_CHANGED",
                     "PLAYER_LEVEL_UP", "PLAYER_TALENT_UPDATE" }) do
  pcall(ef.RegisterEvent, ef, e)
end
ef:SetScript("OnEvent", function(_, event)
  if not (GoldIntelDB and GoldIntelDB.characters and ns.char and ns.char()) then return end
  if event == "PLAYER_EQUIPMENT_CHANGED" then refreshGear()
  elseif event == "CHARACTER_POINTS_CHANGED" or event == "PLAYER_TALENT_UPDATE" then refreshTalents()
  else refreshAll() end
end)
ns.listen("LOGIN", refreshAll)

-- ── item stats from the game (for the app's Upgrades for you) ──────────────────────────────────
-- The client files the app reads lack many items, and random-suffix variants ("…of the Bear") have no
-- fixed stats there. So for every weapon/armour link the AH scan, your bags/bank or your gear show us,
-- we ask the client once for its stats (GetItemStats) and keep them, keyed by the variant:
--   GoldIntelDB.itemStats["<itemID>:<suffix>:<bonus ids>"] =
--     { t = read at, u = last seen, s = { ITEM_MOD_..._SHORT = n }, a = armour, d = { min, max }, sp = speed (s),
--       e = equip loc, c = class, sc = subclass, q = quality, r = required level, l = item level }
-- suffix = the link's random suffix id (negative ones keep their scaling factor: "-19.1234"), bonus ids
-- sorted and joined by "."; enchant, gems, link level and spec don't change an item's own stats and are
-- dropped. Work is queued and done PER_FRAME links per frame, so a full AH scan never stalls the game.
-- Read-only: only item info calls, nothing hardware-press gated, no AH actions.
local STATS_PER_FRAME, STATS_TRIES, STATS_RETRY_S, STATS_REREAD_S = 50, 5, 3, 7 * 86400
ns.itemStatsCap = 20000

local function statsDB()
  if not GoldIntelDB then return nil end
  GoldIntelDB.itemStats = GoldIntelDB.itemStats or {}
  return GoldIntelDB.itemStats
end

local function fields(s)
  local f = {}
  for v in (s .. ":"):gmatch("([^:]*):") do f[#f + 1] = v end
  return f
end

-- "<itemID>:<suffix>:<bonus ids>", itemID  (nil for something that isn't an item link)
function ns.itemStatKey(link)
  if type(link) ~= "string" then return nil end
  local s = link:match("item:([%-%d:]+)")
  if not s then return nil end
  local f = fields(s)
  local id = tonumber(f[1])
  if not id or id <= 0 then return nil end
  local suffix, unique = tonumber(f[7] or ""), tonumber(f[8] or "")
  local sfx = ""
  if suffix and suffix ~= 0 then
    sfx = tostring(suffix)
    if suffix < 0 and unique and unique ~= 0 then sfx = sfx .. "." .. tostring(unique) end
  end
  local bonus = {}
  local n = tonumber(f[13] or "")
  if n and n > 0 then
    for i = 14, 13 + n do
      local b = tonumber(f[i] or "")
      if b and b ~= 0 then bonus[#bonus + 1] = b end
    end
    table.sort(bonus)
  end
  return id .. ":" .. sfx .. ":" .. table.concat(bonus, "."), id
end

local function instantClass(id)
  local fn = (C_Item and C_Item.GetItemInfoInstant) or GetItemInfoInstant
  if type(fn) ~= "function" then return nil end
  local ok, _, _, _, _, _, cls = pcall(fn, id)
  if ok and type(cls) == "number" and plain(cls) then return cls end
  return nil
end

local statQ, statQueued, statTries, statLater = {}, {}, {}, {}
local qHead, qTail, laterTimer = 1, 0, nil
local seenRaw, seenCount = {}, 0
local statsFrame = CreateFrame("Frame")
statsFrame:Hide()
ns.itemStats = { read = 0, gaveUp = 0, queued = 0 }

local function push(key)
  qTail = qTail + 1
  statQ[qTail] = key
  statsFrame:Show()
end

-- note one link (or item string). Cheap: it dedups and queues; the reading happens later, per frame.
function ns.noteItemLink(raw)
  if type(raw) ~= "string" or raw == "" or not plain(raw) or seenRaw[raw] then return end
  if seenCount > 50000 then wipe(seenRaw); seenCount = 0 end
  seenRaw[raw] = true
  seenCount = seenCount + 1
  local key, id = ns.itemStatKey(raw)
  if not key or statQueued[key] then return end
  local db = statsDB()
  if not db then return end
  local e = db[key]
  local now = ns.now()
  if e then
    e.u = now
    if now - (e.t or 0) < STATS_REREAD_S then return end
  end
  local cls = instantClass(id)
  if cls ~= nil and cls ~= 2 and cls ~= 4 then return end    -- weapons and armour only
  statQueued[key] = raw
  ns.itemStats.queued = ns.itemStats.queued + 1
  push(key)
end

-- weapon damage / speed and armour from the tooltip data API, only where the client has it (no frames)
local function tooltipBits(link, wantDmg, wantArmor)
  local api = C_TooltipInfo and C_TooltipInfo.GetHyperlink
  if type(api) ~= "function" then return nil end
  local ok, data = pcall(api, link)
  if not ok or type(data) ~= "table" or type(data.lines) ~= "table" then return nil end
  local out = {}
  local armorPat
  if wantArmor and type(ARMOR_TEMPLATE) == "string" and ARMOR_TEMPLATE:find("%%s") then
    armorPat = "^" .. ARMOR_TEMPLATE:gsub("([%(%)%.%+%-%*%?%[%]%^%$])", "%%%1"):gsub("%%s", "(%%d+)") .. "$"
  end
  for _, ln in ipairs(data.lines) do
    local left, right = ln.leftText, ln.rightText
    if type(left) == "string" and plain(left) then
      if wantDmg and not out.dmin then
        local lo, hi = left:match("^(%d+)%s*%-%s*(%d+)%s")
        if lo then
          out.dmin, out.dmax = tonumber(lo), tonumber(hi)
          if type(right) == "string" and plain(right) then
            local sp = right:match("(%d+[%.,]%d+)")
            if sp then out.speed = tonumber((sp:gsub(",", "."))) end
          end
        end
      end
      if armorPat and not out.armor then
        local a = left:match(armorPat)
        if a then out.armor = tonumber(a) end
      end
    end
  end
  return out
end

-- -> "ok" | "retry" (item data not loaded yet) | "skip" (not gear / no API)
local function readOne(key, raw)
  local statsFn = (C_Item and C_Item.GetItemStats) or GetItemStats
  local infoFn = (C_Item and C_Item.GetItemInfo) or GetItemInfo
  if type(statsFn) ~= "function" or type(infoFn) ~= "function" then return "skip" end
  local ok, name, link, q, ilvl, req, _, _, _, equipLoc, _, _, cls, sub = pcall(infoFn, raw)
  if not ok or type(name) ~= "string" or not plain(name) then return "retry" end
  if cls ~= 2 and cls ~= 4 then return "skip" end
  if type(link) ~= "string" or not plain(link) then link = raw end
  local okS, st = pcall(statsFn, link)
  if not okS then return "skip" end
  if type(st) ~= "table" then return "retry" end
  local s = {}
  for k, v in pairs(st) do
    if type(k) == "string" and type(v) == "number" and plain(v) and v ~= 0 then s[k] = v end
  end
  local e = { t = ns.now(), s = s, c = cls, sc = plain(sub) and sub or nil, q = plain(q) and q or nil,
              r = plain(req) and req or nil, l = plain(ilvl) and ilvl or nil }
  e.u = e.t
  if type(equipLoc) == "string" and equipLoc ~= "" and plain(equipLoc) then e.e = equipLoc end
  if s.RESISTANCE0_NAME then e.a = s.RESISTANCE0_NAME end
  local tip = tooltipBits(link, cls == 2, cls == 4 and not e.a)
  if tip then
    if tip.dmin then e.d = { tip.dmin, tip.dmax } end
    if tip.speed then e.sp = tip.speed end
    if tip.armor and not e.a then e.a = tip.armor end
  end
  statsDB()[key] = e
  ns.itemStats.read = ns.itemStats.read + 1
  return "ok"
end

-- keep the newest ns.itemStatsCap entries (by last seen)
function ns.pruneItemStats()
  local db = statsDB()
  if not db then return 0 end
  local list = {}
  for k, e in pairs(db) do list[#list + 1] = { k, type(e) == "table" and (e.u or e.t) or 0 } end
  local cap = ns.itemStatsCap
  if #list <= cap then return 0 end
  table.sort(list, function(a, b) return a[2] > b[2] end)
  for i = cap + 1, #list do db[list[i][1]] = nil end
  return #list - cap
end

local function retryLater()
  laterTimer = nil
  local later = statLater
  statLater = {}
  for _, key in ipairs(later) do push(key) end
end

function ns.itemStatsStep(n)
  local done = 0
  while done < (n or STATS_PER_FRAME) and qHead <= qTail do
    local key = statQ[qHead]
    statQ[qHead] = nil
    qHead = qHead + 1
    local raw = statQueued[key]
    if raw then
      local ok, res = pcall(readOne, key, raw)
      if ok and res == "retry" then
        statTries[key] = (statTries[key] or 0) + 1
        if statTries[key] < STATS_TRIES then
          statLater[#statLater + 1] = key
        else
          statQueued[key], statTries[key] = nil, nil
          ns.itemStats.gaveUp = ns.itemStats.gaveUp + 1
        end
      else
        statQueued[key], statTries[key] = nil, nil
      end
    end
    done = done + 1
  end
  if qHead > qTail then
    statQ, qHead, qTail = {}, 1, 0
    statsFrame:Hide()
    if #statLater > 0 and not laterTimer then laterTimer = C_Timer.NewTimer(STATS_RETRY_S, retryLater) end
    if #statLater == 0 and not laterTimer then pcall(ns.pruneItemStats) end
  end
  return done
end

function ns.itemStatsPending() return (qTail - qHead + 1) + #statLater end

statsFrame:SetScript("OnUpdate", function() pcall(ns.itemStatsStep, STATS_PER_FRAME) end)

-- what you wear goes into the cache too (its stats are also kept per slot above)
local baseCollect = ns.collectGear
function ns.collectGear()
  local g = baseCollect()
  if g and g.items then
    for _, it in ipairs(g.items) do pcall(ns.noteItemLink, it.link) end
  end
  return g
end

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

-- World positions for farming routes, recorded from your own play.
-- When you loot a gathering node (herb, ore, chest...) or a mob, the addon stores the node/mob id and
-- YOUR position on the map at that moment (close to the node; a few yards off for mobs).
-- It also counts what each node/mob dropped (your own drop rates and stack sizes).
-- Also records the names of maps you visit so the companion can show "Tanaris" instead of a number.
-- Everything is pcall-protected; positions are unavailable inside instances and are then skipped.
local _, ns = ...

local MAX_POINTS = 6000

local function plain(v) return v ~= nil and not ns.isSecret(v) end

local function playerPosition()
  if not (C_Map and C_Map.GetBestMapForUnit and C_Map.GetPlayerMapPosition) then return end
  local ok, mapID = pcall(C_Map.GetBestMapForUnit, "player")
  if not ok or not plain(mapID) or type(mapID) ~= "number" then return end
  local ok2, pos = pcall(C_Map.GetPlayerMapPosition, mapID, "player")
  if not ok2 or not pos then return end
  local ok3, x, y = pcall(pos.GetXY, pos)
  if not ok3 or not plain(x) or not plain(y) or type(x) ~= "number" or (x == 0 and y == 0) then return end
  return mapID, x * 100, y * 100
end

local function rememberMap(mapID)
  if not (mapID and C_Map and C_Map.GetMapInfo) then return end
  local db = GoldIntelDB
  db.maps = db.maps or {}
  if db.maps[mapID] then return end
  local ok, info = pcall(C_Map.GetMapInfo, mapID)
  if ok and type(info) == "table" and plain(info.name) and type(info.name) == "string" then
    db.maps[mapID] = info.name
  end
end

-- "GameObject-0-1-2-3-<id>-..." / "Creature-0-1-2-3-<id>-..." -> kind, id
local parseGUID
parseGUID = function(guid)
  if type(guid) ~= "string" or ns.isSecret(guid) then return end
  local kind, _, _, _, _, id = strsplit("-", guid)
  id = tonumber(id)
  if not id then return end
  if kind == "GameObject" then return "object", id end
  if kind == "Creature" then return "npc", id end
end

local function record(kind, id, name, level)
  local mapID, x, y = playerPosition()
  if not mapID then return end
  rememberMap(mapID)
  local db = GoldIntelDB
  db.positions = db.positions or {}
  -- one entry per id per ~1% map cell; later sightings refresh the time
  local key = string.format("%s:%d:%d:%d:%d", kind, id, mapID, math.floor(x + 0.5), math.floor(y + 0.5))
  local e = db.positions[key]
  if e then e.t = ns.now(); e.n = (e.n or 1) + 1; e.lv = e.lv or level; return end
  if not ns.positionCount then
    ns.positionCount = 0
    for _ in pairs(db.positions) do ns.positionCount = ns.positionCount + 1 end
  end
  if ns.positionCount >= MAX_POINTS then
    -- never silent (GB-084): counted in account.capped (svSizeText shows it) and said once per visit
    if ns.noteCapped then ns.noteCapped("positions", 1) end
    if not ns.positionsCapWarned then
      ns.positionsCapWarned = true
      ns.print(string.format("Map positions are full (%d): new ones are not kept. Save (/gi save) with the app running.", MAX_POINTS))
    end
    return
  end
  ns.positionCount = ns.positionCount + 1
  db.positions[key] = { k = kind, id = id, map = mapID, x = math.floor(x * 100 + 0.5) / 100,
                        y = math.floor(y * 100 + 0.5) / 100, t = ns.now(), n = 1, name = name, lv = level }
end

-- Your own drop data: per source (node/mob), how many loot windows you opened and how often /
-- how many of each item were in them. Lets the companion show real rates and stack sizes.
local pendingCoins, coinSrc, coinAny

local function recordDrops(sources, slotItems)
  local db = GoldIntelDB
  db.drops = db.drops or {}
  for key, corpses in pairs(sources) do      -- one loot window per corpse/node (AoE loot merges several)
    local e = db.drops[key]
    if not e and (not ns.dropsRoom or ns.dropsRoom()) then e = { w = 0, items = {} }; db.drops[key] = e end
    if e then e.w = e.w + corpses end
  end
  for _, si in ipairs(slotItems) do
    local e = db.drops[si.src]
    if e then
      local it = e.items[si.item] or { d = 0, q = 0 }
      e.items[si.item] = it
      if not si.counted then it.d = it.d + 1 end
      it.q = it.q + si.qty
    end
  end
end

-- A corpse or node re-opened (items left behind) must not count as a second loot window.
local countedGUIDs, countedOrder = {}, {}
local function firstTime(guid)
  if countedGUIDs[guid] then return false end
  countedGUIDs[guid] = true
  table.insert(countedOrder, guid)
  if #countedOrder > 300 then countedGUIDs[table.remove(countedOrder, 1)] = nil end
  return true
end

ns.on("LOOT_OPENED", function()
  if not (GetNumLootItems and GetLootSourceInfo) then return end
  local okN, n = pcall(GetNumLootItems)
  if not okN or not plain(n) or type(n) ~= "number" then return end
  local seen, sources, slotItems, perSrcItem, fresh = {}, {}, {}, {}, {}
  coinSrc, coinAny = {}, false
  for slot = 1, n do
    -- GetLootSourceInfo returns guid1, qty1, guid2, qty2, ... (stacks merged from several corpses)
    local okS, info = pcall(function() return { GetLootSourceInfo(slot) } end)
    local itemID
    if GetLootSlotLink then
      local okL, link = pcall(GetLootSlotLink, slot)
      if okL and plain(link) and type(link) == "string" then itemID = tonumber(link:match("item:(%d+)")) end
    end
    local isMoney = false
    if GetLootSlotType then
      local okT, st = pcall(GetLootSlotType, slot)
      isMoney = okT and plain(st) and st == ((Enum and Enum.LootSlotType and Enum.LootSlotType.Money) or 2)
    end
    if okS and type(info) == "table" then
      for i = 1, #info, 2 do
        local guid, qty = info[i], info[i + 1]
        local kind, id = parseGUID(guid)
        if kind and fresh[guid] == nil then
          fresh[guid] = firstTime(guid)
          -- the last 20 loot sources, for the in-client check that a re-opened corpse keeps its GUID
          -- (Forever obfuscates spawn ids; GI-103 / C-11): /gi diag shows them
          local dg = GoldIntelDB.diagnostics
          if dg then
            dg.lootGuids = dg.lootGuids or {}
            table.insert(dg.lootGuids, { t = ns.now(), guid = guid, first = fresh[guid] })
            while #dg.lootGuids > 20 do table.remove(dg.lootGuids, 1) end
          end
        end
        if isMoney and kind and fresh[guid] then
          -- coins: the slot's amount per corpse (copper), if the client gives it; else shared out below
          local key = kind .. ":" .. id
          coinSrc[key] = (coinSrc[key] or 0) + ((plain(qty) and type(qty) == "number" and qty > 0) and qty or 0)
          coinAny = true
        end
        if kind and fresh[guid] then
          local key = kind .. ":" .. id
          if not seen[guid] then seen[guid] = true; sources[key] = (sources[key] or 0) + 1 end
          if not seen[key] then
            seen[key] = true
            local name, level
            if kind == "npc" and UnitGUID then
              local okT, tg = pcall(UnitGUID, "target")
              if okT and plain(tg) and tg == guid then
                local okU, un = pcall(UnitName, "target")
                if okU and plain(un) then name = un end
                local okV, lv = pcall(UnitLevel, "target")
                if okV and plain(lv) and type(lv) == "number" and lv > 0 then level = lv end
              end
            elseif kind == "object" and GetLootSlotInfo then
              local okI, _, itemName = pcall(GetLootSlotInfo, slot)
              if okI and plain(itemName) and type(itemName) == "string" then name = "node: " .. itemName end
            end
            record(kind, id, name, level)
          end
          if itemID and plain(qty) and type(qty) == "number" and qty > 0 then
            local pk = guid .. ":" .. itemID
            table.insert(slotItems, { src = key, item = itemID, qty = qty, counted = perSrcItem[pk] })
            perSrcItem[pk] = true
          end
        end
      end
    end
  end
  if next(sources) then recordDrops(sources, slotItems) end
  -- coins: what actually reached your bags (your share in a group), measured when the window closes
  if next(sources) then
    local okM, m = pcall(GetMoney)
    pendingCoins = { start = okM and plain(m) and m or nil, sources = sources, perSource = coinSrc, any = coinAny }
  end
end)

-- Coin per kill: every loot window counts (0 when a corpse had no coins); the money you gained while
-- the window was open is shared out by the slot amounts the client reported (or evenly).
ns.on("LOOT_CLOSED", function()
  local p = pendingCoins
  pendingCoins = nil
  if not p or not p.start then return end
  local okM, m = pcall(GetMoney)
  if not okM or not plain(m) or type(m) ~= "number" then return end
  local gained = math.max(0, m - p.start)
  local db = GoldIntelDB
  local weights, wsum = {}, 0
  for key, n in pairs(p.sources) do
    local w = p.perSource[key] or 0
    if p.any and not p.perSource[key] then w = 0 end
    weights[key] = w
    wsum = wsum + w
  end
  local coinKeys = 0
  for key in pairs(p.perSource) do coinKeys = coinKeys + 1 end
  for key, n in pairs(p.sources) do
    local e = db.drops and db.drops[key]
    if e then
      e.cw = (e.cw or 0) + n
      local share = 0
      if gained > 0 then
        if wsum > 0 then share = gained * weights[key] / wsum
        elseif coinKeys > 0 then share = p.perSource[key] and gained / coinKeys or 0
        else share = 0 end
      end
      e.c = (e.c or 0) + math.floor(share + 0.5)
    end
  end
end)

-- Mob levels as the game shows them: whenever you target or mouse over a hostile creature, its
-- level goes into GoldIntelDB.npcLevels[id] = { n = name, lo, hi, t }. The app trusts these over
-- the player-reported levels from Everloot (which can be wrong or from before Forever's changes).
ns.parseGUID = parseGUID

local function noteLevel(unit)
  if not (UnitExists and UnitGUID and UnitLevel) then return end
  local okE, exists = pcall(UnitExists, unit)
  if not okE or not exists then return end
  if UnitIsPlayer then local okP, isP = pcall(UnitIsPlayer, unit); if okP and isP then return end end
  if UnitCanAttack then local okA, can = pcall(UnitCanAttack, "player", unit); if okA and plain(can) and not can then return end end
  local okG, guid = pcall(UnitGUID, unit)
  if not okG or not plain(guid) then return end
  local kind, id = parseGUID(guid)
  if kind ~= "npc" then return end
  local okL, lv = pcall(UnitLevel, unit)
  if not okL or not plain(lv) or type(lv) ~= "number" or lv <= 0 then return end   -- -1: "??" (too high to see)
  local db = GoldIntelDB
  db.npcLevels = db.npcLevels or {}
  local e = db.npcLevels[id]
  if not e then
    local okN, name = pcall(UnitName, unit)
    db.npcLevels[id] = { n = (okN and plain(name)) and name or nil, lo = lv, hi = lv, t = ns.now() }
  else
    if lv < e.lo then e.lo = lv end
    if lv > e.hi then e.hi = lv end
    e.t = ns.now()
  end
end
ns.noteLevel = noteLevel
ns.on("PLAYER_TARGET_CHANGED", function() noteLevel("target") end)
ns.on("UPDATE_MOUSEOVER_UNIT", function() noteLevel("mouseover") end)

local function noteMap()
  local ok, mapID = pcall(C_Map and C_Map.GetBestMapForUnit, "player")
  if ok and plain(mapID) and type(mapID) == "number" then rememberMap(mapID) end
end
ns.on("ZONE_CHANGED_NEW_AREA", noteMap)
ns.on("PLAYER_ENTERING_WORLD", noteMap)

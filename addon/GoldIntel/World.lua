-- World positions for farming routes, recorded from your own play.
-- When you loot a gathering node (herb, ore, chest...) or a mob, the addon stores the node/mob id and
-- YOUR position on the map at that moment (close to the node; a few yards off for mobs).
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
local function parseGUID(guid)
  if type(guid) ~= "string" or ns.isSecret(guid) then return end
  local kind, _, _, _, _, id = strsplit("-", guid)
  id = tonumber(id)
  if not id then return end
  if kind == "GameObject" then return "object", id end
  if kind == "Creature" then return "npc", id end
end

local function record(kind, id, name)
  local mapID, x, y = playerPosition()
  if not mapID then return end
  rememberMap(mapID)
  local db = GoldIntelDB
  db.positions = db.positions or {}
  -- one entry per id per ~1% map cell; later sightings refresh the time
  local key = string.format("%s:%d:%d:%d:%d", kind, id, mapID, math.floor(x + 0.5), math.floor(y + 0.5))
  local e = db.positions[key]
  if e then e.t = ns.now(); e.n = (e.n or 1) + 1; return end
  local count = 0
  for _ in pairs(db.positions) do count = count + 1; if count >= MAX_POINTS then return end end
  db.positions[key] = { k = kind, id = id, map = mapID, x = math.floor(x * 100 + 0.5) / 100,
                        y = math.floor(y * 100 + 0.5) / 100, t = ns.now(), n = 1, name = name }
end

ns.on("LOOT_OPENED", function()
  if not (GetNumLootItems and GetLootSourceInfo) then return end
  local okN, n = pcall(GetNumLootItems)
  if not okN or not plain(n) or type(n) ~= "number" then return end
  local seen = {}
  for slot = 1, n do
    local okS, guid = pcall(GetLootSourceInfo, slot)
    local kind, id = parseGUID(okS and guid or nil)
    if kind and not seen[kind .. id] then
      seen[kind .. id] = true
      local name
      if kind == "npc" and UnitGUID then
        local okT, tg = pcall(UnitGUID, "target")
        if okT and plain(tg) and tg == guid then
          local okU, un = pcall(UnitName, "target")
          if okU and plain(un) then name = un end
        end
      elseif kind == "object" and GetLootSlotInfo then
        local okL, _, itemName = pcall(GetLootSlotInfo, slot)
        if okL and plain(itemName) and type(itemName) == "string" then name = "node: " .. itemName end
      end
      record(kind, id, name)
    end
  end
end)

local function noteMap()
  local ok, mapID = pcall(C_Map and C_Map.GetBestMapForUnit, "player")
  if ok and plain(mapID) and type(mapID) == "number" then rememberMap(mapID) end
end
ns.on("ZONE_CHANGED_NEW_AREA", noteMap)
ns.on("PLAYER_ENTERING_WORLD", noteMap)

-- Farming route on the game's own world map, with turn-by-turn stops.
-- The route comes from the app (Farming Routes > "Show in game"), via GoldIntelData.lua:
--   route = { map, name, zone, yards = {w, h}, loopYards, minutes, stops = { {x, y, spots, what}, ... } }
-- World map: numbered stops joined by a gold line, the next stop highlighted, whenever the map
-- shows the route's zone. Navigation: Blizzard's own waypoint arrow to the next stop (where the
-- client has it) plus a small tracker with a direction arrow and distance; arriving at a stop moves
-- on to the next one, round the loop.
local _, ns = ...
local ui, C = ns.ui, ns.ui.C

ns.route = { step = nil, active = false }
local R = ns.route
local ARRIVE_YARDS, ARRIVE_PCT = 35, 2.0
local atan2 = math.atan2 or function(y, x) return math.atan(y, x) end

function R.get()
  local r = ns.data.ok() and GoldIntelData.route
  if type(r) ~= "table" or type(r.stops) ~= "table" or #r.stops == 0 or not r.map then return nil end
  return r
end

-- distance between two map positions (percent coordinates): yards if the map size is known
function R.distance(r, x1, y1, x2, y2)
  local w, h = r.yards and r.yards[1] or 0, r.yards and r.yards[2] or 0
  if w > 0 and h > 0 then return math.sqrt(((x2 - x1) * w / 100) ^ 2 + ((y2 - y1) * h / 100) ^ 2), "yd" end
  return math.sqrt((x2 - x1) ^ 2 + (y2 - y1) ^ 2), "%"
end

-- where the player is on the route's map (percent), or nil when not on it / position hidden.
-- Tries the route's map directly, then the map you're on converted through world coordinates
-- (a town or sub-zone map inside the route's zone).
local function posOn(mapID)
  local ok, pos = pcall(C_Map.GetPlayerMapPosition, mapID, "player")
  if not ok or type(pos) ~= "table" then return nil end
  local okx, x, y = pcall(pos.GetXY, pos)
  if not okx or type(x) ~= "number" or type(y) ~= "number" or ns.isSecret(x) or ns.isSecret(y) or (x == 0 and y == 0) then return nil end
  return x, y, pos
end

function R.playerPos(r)
  if not (C_Map and C_Map.GetPlayerMapPosition) then return nil end
  local x, y = posOn(r.map)
  if x then return x * 100, y * 100 end
  if not (C_Map.GetBestMapForUnit and C_Map.GetWorldPosFromMapPos and C_Map.GetMapPosFromWorldPos) then return nil end
  local okB, best = pcall(C_Map.GetBestMapForUnit, "player")
  if not okB or type(best) ~= "number" or ns.isSecret(best) or best == r.map then return nil end
  local bx, by, pos = posOn(best)
  if not bx then return nil end
  local okW, continent, world = pcall(C_Map.GetWorldPosFromMapPos, best, pos)
  if not okW or not world then return nil end
  local okM, _, mpos = pcall(C_Map.GetMapPosFromWorldPos, continent, world, r.map)
  if not okM or type(mpos) ~= "table" then return nil end
  local okx, mx, my = pcall(mpos.GetXY, mpos)
  if okx and type(mx) == "number" and type(my) == "number" and mx >= 0 and mx <= 1 and my >= 0 and my <= 1 then
    return mx * 100, my * 100
  end
  return nil
end

-- The game's own distance to its waypoint (yards), when it has one: works even where the addon
-- can't read your position.
function R.gameDistance()
  if not (R.usingGame and C_Navigation and C_Navigation.GetDistance) then return nil end
  local ok, d = pcall(C_Navigation.GetDistance)
  if ok and type(d) == "number" and not ns.isSecret(d) and d > 0 then return d end
  return nil
end

-- Is the player in the route's zone at all (or a map inside it)?
function R.inZone(r)
  if not (C_Map and C_Map.GetBestMapForUnit) then return nil end
  local ok, m = pcall(C_Map.GetBestMapForUnit, "player")
  if not ok or type(m) ~= "number" or ns.isSecret(m) then return nil end
  local guard = 0
  while m and m > 0 and guard < 8 do
    if m == r.map then return true end
    local okI, info = pcall(C_Map.GetMapInfo, m)
    m = okI and type(info) == "table" and info.parentMapID or nil
    guard = guard + 1
  end
  return false
end

function R.zoneName(r)
  if r.zone and r.zone ~= "" then return r.zone end
  if C_Map and C_Map.GetMapInfo then
    local ok, info = pcall(C_Map.GetMapInfo, r.map)
    if ok and type(info) == "table" and type(info.name) == "string" then return info.name end
  end
  return "the route's zone"
end

local function nearestStop(r, x, y)
  local best, bd = 1, math.huge
  for i, s in ipairs(r.stops) do
    local d = R.distance(r, x, y, s[1], s[2])
    if d < bd then best, bd = i, d end
  end
  return best
end

-- ── Blizzard waypoint (the on-screen arrow + distance) ───────────────────────
-- The waypoint the route set is remembered (per character, so a /reload knows it too): Stop and login
-- clear the game's user waypoint only while it is still that one, never a pin you placed since (GB-137).
local function ours() return GoldIntelCharDB and GoldIntelCharDB.routeWaypoint end
local function setGameWaypoint(r, s)
  if not (C_Map and C_Map.SetUserWaypoint and UiMapPoint and UiMapPoint.CreateFromCoordinates) then return false end
  local ok = pcall(function()
    C_Map.SetUserWaypoint(UiMapPoint.CreateFromCoordinates(r.map, s[1] / 100, s[2] / 100))
    if C_SuperTrack and C_SuperTrack.SetSuperTrackedUserWaypoint then C_SuperTrack.SetSuperTrackedUserWaypoint(true) end
  end)
  if ok and GoldIntelCharDB then GoldIntelCharDB.routeWaypoint = { map = r.map, x = s[1] / 100, y = s[2] / 100 } end
  return ok
end

-- is the game's user waypoint still the one the route set? nil when the client can't say
local function stillOurs(w)
  if not (C_Map and C_Map.GetUserWaypoint) then return nil end
  local ok, p = pcall(C_Map.GetUserWaypoint)
  if not ok then return nil end
  if type(p) ~= "table" then return false end                    -- no waypoint at all
  local x, y
  local pos = p.position
  if type(pos) == "table" then
    if pos.GetXY then local okXY, a, b = pcall(pos.GetXY, pos); if okXY then x, y = a, b end end
    x, y = x or pos.x, y or pos.y
  end
  if p.uiMapID ~= w.map or type(x) ~= "number" or type(y) ~= "number" then return false end
  return math.abs(x - w.x) < 0.001 and math.abs(y - w.y) < 0.001
end

local function clearGameWaypoint()
  local w = ours()
  if GoldIntelCharDB then GoldIntelCharDB.routeWaypoint = nil end
  if not (w and C_Map and C_Map.ClearUserWaypoint) then return end
  local mine = stillOurs(w)
  if mine == false then return end                               -- yours now (or none): leave it
  if mine == nil and not R.usingGame then return end             -- the client can't tell: only right after setting it
  pcall(C_Map.ClearUserWaypoint)
end
R.clearGameWaypoint = clearGameWaypoint

-- a /reload or login with a route that isn't running any more: its leftover waypoint goes
ns.on("PLAYER_LOGIN", function() if not R.active and ours() then clearGameWaypoint() end end)

-- ── navigation ─────────────────────────────────────────────────────────────
local ticker

function R.goTo(i)
  local r = R.get()
  if not r then return end
  R.step = ((i - 1) % #r.stops) + 1
  R.usingGame = setGameWaypoint(r, r.stops[R.step])
  ns.emit("ROUTE")
end

function R.next() if R.step then R.goTo(R.step + 1) end end

function R.update()
  local r = R.get()
  if not (R.active and r and R.step) then return end
  local x, y = R.playerPos(r)
  R.here = x ~= nil
  R.zoneKnown = R.inZone(r)
  if not x then
    R.bearing = nil
    local gd = R.gameDistance()
    if gd then
      R.dist, R.unit = gd, "yd"
      if gd <= ARRIVE_YARDS then
        if PlaySound and SOUNDKIT and SOUNDKIT.MAP_PING then pcall(PlaySound, SOUNDKIT.MAP_PING) end
        R.next()
        return
      end
    else
      R.dist = nil
    end
  end
  if x then
    local s = r.stops[R.step]
    local d, unit = R.distance(r, x, y, s[1], s[2])
    R.dist, R.unit = d, unit
    -- direction: map y grows southwards; WoW facing is radians counter-clockwise from north
    local w, h = (r.yards and r.yards[1] or 0), (r.yards and r.yards[2] or 0)
    local dx, dy = (s[1] - x) * (w > 0 and w or 1), (s[2] - y) * (h > 0 and h or 1)
    R.bearing = atan2(-dx, -dy)
    if d <= (unit == "yd" and ARRIVE_YARDS or ARRIVE_PCT) then
      if PlaySound and SOUNDKIT and SOUNDKIT.MAP_PING then pcall(PlaySound, SOUNDKIT.MAP_PING) end
      R.next()
      return
    end
  end
  ns.refreshTracker()                       -- cheap, 4x a second; the map and windows redraw on "ROUTE"
end

function R.start()
  local r = R.get()
  if not r then
    ns.print("No route yet: pick one in the app (Farming Routes > Show in game), then Save now.")
    return false
  end
  R.active = true
  local x, y = R.playerPos(r)
  R.goTo(x and nearestStop(r, x, y) or 1)
  if ticker then ticker:Cancel() end
  ticker = C_Timer.NewTicker(0.25, R.update)
  if ns.showTracker then ns.showTracker() end
  ns.print(string.format("Route: %s, %d stops. Follow the arrow; arriving moves you to the next stop.", r.name ~= "" and r.name or r.zone, #r.stops))
  return true
end

function R.stop()
  R.active, R.step, R.dist, R.bearing = false, nil, nil, nil
  if ticker then ticker:Cancel(); ticker = nil end
  clearGameWaypoint()
  if ns.hideTracker then ns.hideTracker() end
  ns.emit("ROUTE")
end

function R.showMap()
  local r = R.get()
  if not r then return end
  if OpenWorldMap then pcall(OpenWorldMap, r.map)
  elseif WorldMapFrame then
    if not WorldMapFrame:IsShown() and ToggleWorldMap then pcall(ToggleWorldMap) end
    if WorldMapFrame.SetMapID then pcall(WorldMapFrame.SetMapID, WorldMapFrame, r.map) end
  end
end

-- ── world map overlay ──────────────────────────────────────────────────────
local overlay, pins, lines = nil, {}, {}

local function canvas()
  if not WorldMapFrame then return nil end
  local sc = WorldMapFrame.ScrollContainer
  if type(sc) == "table" and type(sc.Child) == "table" then return sc.Child end
  return WorldMapDetailFrame
end

local function mapShown()
  if not (WorldMapFrame and WorldMapFrame:IsShown() and WorldMapFrame.GetMapID) then return nil end
  local ok, id = pcall(WorldMapFrame.GetMapID, WorldMapFrame)
  return ok and id or nil
end

local function pin(i)
  local p = pins[i]
  if p then return p end
  p = CreateFrame("Frame", nil, overlay)
  p:SetSize(18, 18)
  p.bg = p:CreateTexture(nil, "ARTWORK")
  p.bg:SetAllPoints()
  p.edge = p:CreateTexture(nil, "BACKGROUND")
  p.edge:SetPoint("TOPLEFT", -1, 1)
  p.edge:SetPoint("BOTTOMRIGHT", 1, -1)
  ui.paint(p.edge, ui.tint(C.bg, 0.85))
  p.num = p:CreateFontString(nil, "OVERLAY", "GameFontHighlightSmall")
  p.num:SetPoint("CENTER", 0, 0)
  p:EnableMouse(true)
  p:SetScript("OnEnter", function(self)
    GameTooltip:SetOwner(self, "ANCHOR_RIGHT")
    GameTooltip:AddLine("Gold Intel route: stop " .. self.i)
    if self.what and self.what ~= "" then GameTooltip:AddLine(self.what, 1, 1, 1, true) end
    GameTooltip:AddLine(string.format("%.1f, %.1f · %d spot%s", self.x, self.y, self.spots, self.spots == 1 and "" or "s"), C.muted[1], C.muted[2], C.muted[3])
    GameTooltip:AddLine("Click: go here next", C.info[1], C.info[2], C.info[3])
    GameTooltip:Show()
  end)
  p:SetScript("OnLeave", function() GameTooltip:Hide() end)
  p:SetScript("OnMouseUp", function(self) if not R.active then R.start() end; R.goTo(self.i) end)
  pins[i] = p
  return p
end

function R.drawMap()
  local r = R.get()
  local cv = canvas()
  if not cv then return 0 end
  if not overlay then
    overlay = CreateFrame("Frame", "GoldIntelRouteOverlay", cv)
    overlay:SetAllPoints(cv)
    if cv.HookScript then cv:HookScript("OnSizeChanged", function() R.drawMap() end) end
  end
  -- Above every layer of the map: the map's art and pins live in child frames of the canvas whose
  -- levels the map assigns itself (often well above the canvas), so a fixed offset can end up under
  -- the art: the route counts as drawn but you can't see it.
  local top = cv:GetFrameLevel() or 1
  if cv.GetChildren then
    for _, c in ipairs({ cv:GetChildren() }) do
      if c ~= overlay and c.GetFrameLevel then top = math.max(top, c:GetFrameLevel() or 0) end
    end
  end
  if cv.GetFrameStrata and overlay.SetFrameStrata then overlay:SetFrameStrata(cv:GetFrameStrata()) end
  overlay:SetFrameLevel(math.min(9000, top + 20))
  overlay.levelOver = top
  for _, p in ipairs(pins) do p:Hide() end
  for _, l in ipairs(lines) do l:Hide() end
  if not r or mapShown() ~= r.map or not GoldIntelDB.settings.routeOnMap then overlay:Hide(); return 0 end
  overlay:Show()
  local W, H = cv:GetWidth() or 0, cv:GetHeight() or 0
  if W <= 0 or H <= 0 then return 0 end
  local n = #r.stops
  if overlay.CreateLine then
    for i = 1, n do
      local a, b = r.stops[i], r.stops[i % n + 1]
      local l = lines[i]
      if not l then
        l = overlay:CreateLine(nil, "ARTWORK")
        l:SetThickness(3)
        lines[i] = l
      end
      ui.paint(l, ui.tint(C.gold, 0.85))
      l:SetStartPoint("TOPLEFT", overlay, a[1] / 100 * W, -a[2] / 100 * H)
      l:SetEndPoint("TOPLEFT", overlay, b[1] / 100 * W, -b[2] / 100 * H)
      l:Show()
    end
  end
  for i, s in ipairs(r.stops) do
    local p = pin(i)
    p.i, p.x, p.y, p.spots, p.what = i, s[1], s[2], s[3] or 1, s[4]
    local cur = R.active and R.step == i
    p:SetSize(cur and 24 or 18, cur and 24 or 18)
    ui.paint(p.bg, cur and C.good or C.gold)
    p.num:SetText(i)
    p.num:SetTextColor(C.onGold[1], C.onGold[2], C.onGold[3])
    p:ClearAllPoints()
    p:SetPoint("CENTER", overlay, "TOPLEFT", s[1] / 100 * W, -s[2] / 100 * H)
    p:SetFrameLevel(overlay:GetFrameLevel() + (cur and 3 or 2))
    p:Show()
  end
  return n
end

ns.listen("ROUTE", function() if mapShown() then R.drawMap() end end)

-- Redraw whenever the map shows a different zone or changes size. A small watcher on the map
-- window checks 5x a second while it's open, so this works whether or not the client calls the
-- hooks below (and on clients that load the map later).
local watcher, seenMap, seenW, seenRoute
function R.watch()
  local id = mapShown()
  if not id then seenMap = nil; return end
  local cv = canvas()
  local w = cv and cv:GetWidth() or 0
  local r = R.get()
  local key = r and (r.map .. ":" .. #r.stops .. ":" .. tostring(r.set or 0)) or "none"
  if id ~= seenMap or w ~= seenW or key ~= seenRoute then
    seenMap, seenW, seenRoute = id, w, key
    R.drawMap()
  end
end

local function attach()
  if watcher or not WorldMapFrame then return end
  watcher = CreateFrame("Frame", nil, WorldMapFrame)
  local acc = 0
  watcher:SetScript("OnUpdate", function(_, dt)
    acc = acc + dt
    if acc >= 0.2 then acc = 0; R.watch() end
  end)
  WorldMapFrame:HookScript("OnShow", function() seenMap = nil; R.watch() end)
  if type(WorldMapFrame.OnMapChanged) == "function" then
    hooksecurefunc(WorldMapFrame, "OnMapChanged", function() seenMap = nil; R.watch() end)
  end
end

ns.on("PLAYER_LOGIN", function()
  if GoldIntelDB.settings.routeOnMap == nil then GoldIntelDB.settings.routeOnMap = true end
  attach()
end)
ns.on("ADDON_LOADED", function(_, name) if name == "Blizzard_WorldMap" then attach() end end)

-- /gi route diag: why the route isn't on the map
function R.diag()
  local r = R.get()
  local cv = canvas()
  local lines = {
    "Route: " .. (r and string.format("%s, map %d, %d stops", R.zoneName(r), r.map, #r.stops) or "none in the data file (Show in game in the app, then /reload)"),
    "World map: " .. (WorldMapFrame and (WorldMapFrame:IsShown() and ("open on map " .. tostring(mapShown())) or "closed") or "not loaded"),
    "Drawing surface: " .. (cv and string.format("%dx%d", cv:GetWidth() or 0, cv:GetHeight() or 0) or "not found"),
    "Show route on the map (Options): " .. (GoldIntelDB.settings.routeOnMap and "on" or "OFF"),
    "Layer: " .. (overlay and string.format("%d (highest map layer %d), strata %s", overlay:GetFrameLevel() or 0, overlay.levelOver or 0,
      tostring(overlay.GetFrameStrata and overlay:GetFrameStrata())) or "none"),
    "First stop on screen: " .. ((pins[1] and pins[1]:IsShown() and pins[1].GetCenter and pins[1]:GetCenter())
      and string.format("%.0f, %.0f", pins[1]:GetCenter()) or "not placed"),
    "Drawn: " .. ((overlay and overlay:IsShown()) and "yes" or "no") .. (r and mapShown() and mapShown() ~= r.map
      and (" (the map shows " .. tostring(mapShown()) .. ", the route is on " .. r.map .. ": press Map on the tracker)") or ""),
  }
  for _, l in ipairs(lines) do ns.print(l) end
end

-- ── tracker (small, movable) ───────────────────────────────────────────────
local tracker

function ns.showTracker()
  if not tracker then
    tracker = ui.window("GoldIntelRouteTracker", UIParent, 300, 118, "Route", { save = true, strata = "MEDIUM", escape = false,
      onClose = function() R.stop() end, win = { label = "Route tracker", minW = 260, minH = 110, maxW = 640, maxH = 320 } })
    if not (GoldIntelDB.settings.pos and GoldIntelDB.settings.pos.GoldIntelRouteTracker) then
      tracker:SetPoint("TOP", UIParent, "TOP", 0, -120)
    end
    tracker.arrow = tracker.body:CreateTexture(nil, "ARTWORK")
    tracker.arrow:SetTexture("Interface\\Minimap\\MinimapArrow")
    tracker.arrow:SetSize(34, 34)
    tracker.arrow:SetPoint("TOPLEFT", 0, 0)
    tracker.text = ui.text(tracker.body, "normal", C.text)
    tracker.text:SetWordWrap(false)
    tracker.sub = ui.text(tracker.body, "tiny", C.muted)
    tracker.sub:SetWordWrap(true)
    tracker.sub:SetJustifyV("TOP")
    local nxt = ui.button(tracker.body, "Skip stop", 90, 22, "secondary")
    nxt:SetPoint("BOTTOMLEFT", 0, 0)
    nxt:SetScript("OnClick", function() R.next() end)
    local map = ui.button(tracker.body, "Map", 70, 22, "secondary")
    map:SetPoint("LEFT", nxt, "RIGHT", 6, 0)
    map:SetScript("OnClick", function() R.showMap() end)
    local stop = ui.button(tracker.body, "Stop", 60, 22, "ghost")
    stop:SetPoint("BOTTOMRIGHT", 0, 0)
    stop:SetScript("OnClick", function() R.stop() end)
    tracker.layout = function(withArrow)
      local x = withArrow and 42 or 0
      tracker.text:ClearAllPoints()
      tracker.text:SetPoint("TOPLEFT", x, -2)
      tracker.text:SetPoint("RIGHT", 0, 0)
      tracker.sub:ClearAllPoints()
      tracker.sub:SetPoint("TOPLEFT", x, -20)
      tracker.sub:SetPoint("BOTTOMRIGHT", 0, 28)          -- always above the buttons
    end
    tracker.layout(false)
  end
  tracker:Show()
  ns.refreshTracker()
end
function ns.hideTracker() if tracker then tracker:Hide() end end

function ns.refreshTracker()
  local r = R.get()
  if not (tracker and tracker:IsShown() and r and R.step) then return end
  local s = r.stops[R.step]
  tracker.subtitle:SetText(R.step .. " / " .. #r.stops)
  local what = (s[4] and s[4] ~= "") and s[4] or nil
  tracker.text:SetText("Stop " .. R.step .. (R.dist and string.format("  ·  %d %s", math.floor(R.dist + 0.5), R.unit) or "")
    .. (what and ("  ·  " .. what) or ""))
  local coords = string.format("%.0f, %.0f", s[1], s[2])
  local line
  if R.here then
    line = coords .. (s[3] and s[3] > 1 and string.format(" · %d spots", s[3]) or "")
  elseif R.zoneKnown == false then
    line = "Go to " .. R.zoneName(r) .. " (" .. coords .. ")"
  elseif R.dist then
    line = coords .. " · follow the game's gold arrow (the game hides your exact position from addons here)"
  else
    line = coords .. " in " .. R.zoneName(r) .. " · open the map to see the stop"
  end
  tracker.sub:SetText(line)
  local showArrow = false
  if R.bearing and GetPlayerFacing then
    local ok, facing = pcall(GetPlayerFacing)
    if ok and type(facing) == "number" and not ns.isSecret(facing) and tracker.arrow.SetRotation then
      tracker.arrow:SetRotation(R.bearing - facing)
      showArrow = true
    end
  end
  tracker.arrow:SetShown(showArrow)
  if tracker.arrowShown ~= showArrow then tracker.arrowShown = showArrow; tracker.layout(showArrow) end
end
ns.listen("ROUTE", function() ns.refreshTracker() end)

-- ── the Route tab in the Gold Intel window ──────────────────────────────────
function ns.buildRoutePage(p)
  p.name = ui.text(p, "large", C.text)
  p.name:SetPoint("TOPLEFT", 0, 0)
  p.name:SetPoint("RIGHT", 0, 0)
  p.info = ui.text(p, "small", C.muted)
  p.info:SetPoint("TOPLEFT", 0, -22)
  p.info:SetPoint("RIGHT", 0, 0)
  -- Start/Stop is on the window's action bar
  p.map = ui.button(p, "Show on map", 110, 24)
  p.map:SetPoint("TOPLEFT", 0, -46)
  p.map:SetScript("OnClick", function() R.showMap() end)
  p.skip = ui.button(p, "Skip stop", 100, 24)
  p.skip:SetPoint("LEFT", p.map, "RIGHT", 8, 0)
  p.skip:SetScript("OnClick", function() R.next() end)
  p.list = ui.list(p, 24, { empty = "No route yet. In the Gold Intel app: Farming Routes > pick mobs/nodes > Plan route > Show in game, then Save now here.",
    hint = "Click: go to this stop" })
  p.list:SetPoint("TOPLEFT", 0, -84)
  p.list:SetPoint("BOTTOMRIGHT")
end

function ns.refreshRoutePage(p)
  local r = R.get()
  p.map:SetEnabled(r ~= nil)
  p.skip:SetEnabled(R.active)
  if not r then
    p.name:SetText(ui.hex(C.muted) .. "No route|r")
    p.info:SetText("")
    p.list:SetRows({})
    return
  end
  -- the zone after the name only when there is a name (an unnamed route read "Tanaris · Tanaris", TAB-GAMEB-008)
  local rname, rzone = r.name or "", r.zone or ""
  p.name:SetText((rname ~= "" and rname or rzone) .. (rname ~= "" and rzone ~= "" and rname ~= rzone and (ui.hex(C.muted) .. "  ·  " .. rzone .. "|r") or ""))
  local bits = { #r.stops .. " stops" }
  if (r.loopYards or 0) > 0 then bits[#bits + 1] = string.format("%d yd per loop", r.loopYards) end
  if (r.minutes or 0) > 0 then bits[#bits + 1] = string.format("~%s min per loop", r.minutes) end
  if R.active and R.step then bits[#bits + 1] = ui.hex(C.good) .. "heading to stop " .. R.step .. "|r" end
  p.info:SetText(table.concat(bits, "  ·  "))
  local rows = {}
  for i, s in ipairs(r.stops) do
    local cur = R.active and R.step == i
    rows[#rows + 1] = { icon = false, left = (cur and (ui.hex(C.good) .. "> ") or "") .. i .. ".  " .. (s[4] ~= "" and s[4] or "stop") .. (cur and "|r" or ""),
                        right = string.format("%.0f, %.0f  ·  %d spot%s", s[1], s[2], s[3] or 1, (s[3] or 1) == 1 and "" or "s"),
                        onClick = function() if not R.active then R.start() end; R.goTo(i) end }
  end
  p.list:SetRows(rows, true)
end

-- /gi route [stop|next|map|diag]
local base = SlashCmdList.GOLDINTEL
SlashCmdList.GOLDINTEL = function(msg)
  local cmd, arg = string.match(string.lower(msg or ""), "^%s*(%S*)%s*(.-)%s*$")
  if cmd ~= "route" then return base(msg) end
  if arg == "stop" then R.stop()
  elseif arg == "next" or arg == "skip" then R.next()
  elseif arg == "map" then R.showMap()
  elseif arg == "diag" then R.diag()
  elseif R.active then ns.toggleUI("Route")
  else R.start() end
end

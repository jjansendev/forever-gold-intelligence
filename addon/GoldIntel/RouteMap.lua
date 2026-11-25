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

-- where the player is on the route's map (percent), or nil when not on it / position hidden
function R.playerPos(r)
  if not (C_Map and C_Map.GetPlayerMapPosition) then return nil end
  local ok, pos = pcall(C_Map.GetPlayerMapPosition, r.map, "player")
  if not ok or type(pos) ~= "table" or ns.isSecret(pos) then return nil end
  local okx, x, y = pcall(pos.GetXY, pos)
  if not okx or type(x) ~= "number" or ns.isSecret(x) or (x == 0 and y == 0) then return nil end
  return x * 100, y * 100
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
local function setGameWaypoint(r, s)
  if not (C_Map and C_Map.SetUserWaypoint and UiMapPoint and UiMapPoint.CreateFromCoordinates) then return false end
  local ok = pcall(function()
    C_Map.SetUserWaypoint(UiMapPoint.CreateFromCoordinates(r.map, s[1] / 100, s[2] / 100))
    if C_SuperTrack and C_SuperTrack.SetSuperTrackedUserWaypoint then C_SuperTrack.SetSuperTrackedUserWaypoint(true) end
  end)
  return ok
end

local function clearGameWaypoint()
  if C_Map and C_Map.ClearUserWaypoint then pcall(C_Map.ClearUserWaypoint) end
end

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
  ui.paint(p.edge, { 0, 0, 0, 0.85 })
  p.num = p:CreateFontString(nil, "OVERLAY", "GameFontHighlightSmall")
  p.num:SetPoint("CENTER", 0, 0)
  p:EnableMouse(true)
  p:SetScript("OnEnter", function(self)
    GameTooltip:SetOwner(self, "ANCHOR_RIGHT")
    GameTooltip:AddLine("Gold Intel route: stop " .. self.i)
    if self.what and self.what ~= "" then GameTooltip:AddLine(self.what, 1, 1, 1, true) end
    GameTooltip:AddLine(string.format("%.1f, %.1f · %d spot%s", self.x, self.y, self.spots, self.spots == 1 and "" or "s"), 0.7, 0.7, 0.7)
    GameTooltip:AddLine("Click: go here next", 0.55, 0.75, 1)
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
    overlay:SetFrameLevel((cv:GetFrameLevel() or 1) + 40)     -- above the map art, below Blizzard's dialogs
    if cv.HookScript then cv:HookScript("OnSizeChanged", function() R.drawMap() end) end
  end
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
      ui.paint(l, { 0.83, 0.69, 0.22, 0.85 })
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
    p.num:SetTextColor(0.05, 0.05, 0.05)
    p:ClearAllPoints()
    p:SetPoint("CENTER", overlay, "TOPLEFT", s[1] / 100 * W, -s[2] / 100 * H)
    p:SetFrameLevel(overlay:GetFrameLevel() + (cur and 3 or 2))
    p:Show()
  end
  return n
end

ns.listen("ROUTE", function() if mapShown() then R.drawMap() end end)
ns.on("PLAYER_LOGIN", function()
  if GoldIntelDB.settings.routeOnMap == nil then GoldIntelDB.settings.routeOnMap = true end
  if WorldMapFrame then
    WorldMapFrame:HookScript("OnShow", function() R.drawMap() end)
    if type(WorldMapFrame.OnMapChanged) == "function" then
      hooksecurefunc(WorldMapFrame, "OnMapChanged", function() R.drawMap() end)
    end
  end
end)

-- ── tracker (small, movable) ───────────────────────────────────────────────
local tracker

function ns.showTracker()
  if not tracker then
    tracker = ui.window("GoldIntelRouteTracker", UIParent, 260, 92, "Route", { save = true, strata = "MEDIUM", escape = false,
      onClose = function() R.stop() end })
    if not (GoldIntelDB.settings.pos and GoldIntelDB.settings.pos.GoldIntelRouteTracker) then
      tracker:SetPoint("TOP", UIParent, "TOP", 0, -120)
    end
    tracker.arrow = tracker.body:CreateTexture(nil, "ARTWORK")
    tracker.arrow:SetTexture("Interface\\Minimap\\MinimapArrow")
    tracker.arrow:SetSize(34, 34)
    tracker.arrow:SetPoint("LEFT", 0, 4)
    tracker.text = ui.text(tracker.body, "normal", C.text)
    tracker.text:SetPoint("TOPLEFT", 42, -2)
    tracker.text:SetPoint("RIGHT", 0, 0)
    tracker.sub = ui.text(tracker.body, "tiny", C.muted)
    tracker.sub:SetPoint("TOPLEFT", 42, -20)
    tracker.sub:SetPoint("RIGHT", 0, 0)
    local nxt = ui.button(tracker.body, "Skip stop", 76, 20, "secondary")
    nxt:SetPoint("BOTTOMRIGHT", -82, 0)
    nxt:SetScript("OnClick", function() R.next() end)
    local map = ui.button(tracker.body, "Map", 76, 20, "secondary")
    map:SetPoint("BOTTOMRIGHT", 0, 0)
    map:SetScript("OnClick", function() R.showMap() end)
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
  tracker.text:SetText("Stop " .. R.step .. (R.dist and string.format("  ·  %d %s", math.floor(R.dist + 0.5), R.unit) or ""))
  tracker.sub:SetText(R.here == false and ("Go to " .. (r.zone ~= "" and r.zone or "the route's zone") .. " (" .. string.format("%.0f, %.0f", s[1], s[2]) .. ")")
    or (s[4] ~= "" and s[4] or string.format("%.0f, %.0f", s[1], s[2])))
  if R.bearing and GetPlayerFacing then
    local ok, facing = pcall(GetPlayerFacing)
    if ok and type(facing) == "number" and not ns.isSecret(facing) and tracker.arrow.SetRotation then
      tracker.arrow:SetRotation(R.bearing - facing)
      tracker.arrow:Show()
    else
      tracker.arrow:Hide()
    end
  else
    tracker.arrow:Hide()
  end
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
  p.go = ui.button(p, "Start route", 120, 26, "primary")
  p.go:SetPoint("TOPLEFT", 0, -46)
  p.go:SetScript("OnClick", function() if R.active then R.stop() else R.start() end end)
  p.map = ui.button(p, "Show on map", 110, 26)
  p.map:SetPoint("LEFT", p.go, "RIGHT", 8, 0)
  p.map:SetScript("OnClick", function() R.showMap() end)
  p.skip = ui.button(p, "Skip stop", 100, 26)
  p.skip:SetPoint("LEFT", p.map, "RIGHT", 8, 0)
  p.skip:SetScript("OnClick", function() R.next() end)
  p.list = ui.list(p, 24, { empty = "No route yet. In the Gold Intel app: Farming Routes > pick mobs/nodes > Plan route > Show in game, then Save now here.",
    hint = "Click: go to this stop" })
  p.list:SetPoint("TOPLEFT", 0, -84)
  p.list:SetPoint("BOTTOMRIGHT")
end

function ns.refreshRoutePage(p)
  local r = R.get()
  p.go:SetEnabled(r ~= nil)
  p.map:SetEnabled(r ~= nil)
  p.skip:SetEnabled(R.active)
  p.go:SetText(R.active and "Stop route" or "Start route")
  if not r then
    p.name:SetText(ui.hex(C.muted) .. "No route|r")
    p.info:SetText("")
    p.list:SetRows({})
    return
  end
  p.name:SetText((r.name ~= "" and r.name or r.zone) .. (r.zone ~= "" and r.name ~= r.zone and (ui.hex(C.muted) .. "  ·  " .. r.zone .. "|r") or ""))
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

-- /gi route [stop|next|map]
local base = SlashCmdList.GOLDINTEL
SlashCmdList.GOLDINTEL = function(msg)
  local cmd, arg = string.match(string.lower(msg or ""), "^%s*(%S*)%s*(.-)%s*$")
  if cmd ~= "route" then return base(msg) end
  if arg == "stop" then R.stop()
  elseif arg == "next" or arg == "skip" then R.next()
  elseif arg == "map" then R.showMap()
  elseif R.active then ns.toggleUI(4)
  else R.start() end
end

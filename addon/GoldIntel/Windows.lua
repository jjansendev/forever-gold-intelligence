-- Every Gold Intel window can be resized and scaled, and remembers both per window:
--   resize   the grip in the bottom-right corner (drag; right-click resets size and scale), within the
--            window's min/max size and never bigger than the screen. Layout reflows on OnSizeChanged,
--            throttled (one reflow per 0.05 s while dragging; nothing heavy in the handler).
--   scale    Ctrl + mouse wheel over the title bar, or Settings > Windows (one slider, pick the window),
--            clamped to 0.6 .. 1.5.
--   saved    GoldIntelDB.settings.windows = { v = 1, frames = { [frame name] = { w, h, scale, dw, dh } } }
--            (dw / dh: the main window's size while docked at the AH, so resizing it there never loses the
--            size you keep away from the AH). Missing values mean the window's defaults; older versions of
--            the addon ignore the table.
--   on screen after a resize or a scale change (ns.keepOnScreen, Bounds.lua), unless a host frame
--            positions the window (docked at the AH, beside the profession window).
-- The resize API differs between clients: SetResizeBounds (newer) or SetMinResize / SetMaxResize (older);
-- whichever exists is used, and the size is clamped here too in case neither does.
local _, ns = ...
local ui = ns.ui

local Wn = { MIN_SCALE = 0.6, MAX_SCALE = 1.5, STEP = 0.05, VERSION = 1, order = {}, by = {}, THROTTLE = 0.05 }
ns.windows = Wn

function Wn.clampScale(v)
  v = tonumber(v) or 1
  v = math.floor(v / Wn.STEP + 0.5) * Wn.STEP
  v = math.floor(v * 100 + 0.5) / 100               -- 0.6000000001 -> 0.6
  return math.max(Wn.MIN_SCALE, math.min(Wn.MAX_SCALE, v))
end

-- ── saved state (schema v1; added with defaults, nothing else changes) ─────
function Wn.db()
  local s = GoldIntelDB.settings
  local w = s.windows
  if type(w) ~= "table" then w = {}; s.windows = w end
  if type(w.frames) ~= "table" then w.frames = {} end
  local v = tonumber(w.v) or 0
  if v < 1 then
    local u = type(s.ui) == "table" and s.ui or nil
    -- the main window's scale lived in settings.ui.scale (0.7 .. 1.3): carried over (and still written there)
    if u and tonumber(u.scale) and type(w.frames.GoldIntelFrame) ~= "table" then
      w.frames.GoldIntelFrame = { scale = Wn.clampScale(u.scale) }
    end
    -- the window background is opaque by default now: a translucent one let the quest tracker and the
    -- world show through the tables. Your old value is kept (alphaWas); the Background slider still works.
    if u and tonumber(u.alpha) and u.alpha < 1 then u.alphaWas, u.alpha = u.alpha, nil end
    w.v = Wn.VERSION
  end
  return w
end
function Wn.rec(name, create)
  local f = Wn.db().frames
  if create and type(f[name]) ~= "table" then f[name] = {} end
  return type(f[name]) == "table" and f[name] or nil
end

-- ── declared windows (Settings lists them before they are first built) ──────
-- spec: label, w, h (default size), minW, minH, maxW, maxH, resize (default true), scale (default true),
--   anchored = fn() -> true while a host frame positions it (no keep-on-screen, no saved position),
--   sizeKey = fn() -> "" | "d" (which saved size: w/h or dw/dh), save (remember the position),
--   onResize(f, w, h) after a size change (throttled), onSized(f, w, h) when a grip drag ends,
--   applyScale(f, scale) (default f:SetScale), manageSize (the window sets its own size from Wn.size)
function Wn.declare(name, spec)
  local s = Wn.by[name]
  if not s then
    s = { name = name }
    Wn.by[name] = s
    Wn.order[#Wn.order + 1] = name
  end
  for k, v in pairs(spec or {}) do s[k] = v end
  return s
end

local function screen()
  local ok, w, h = pcall(function() return UIParent:GetWidth(), UIParent:GetHeight() end)
  if ok and type(w) == "number" and type(h) == "number" and w > 0 and h > 0 then return w, h end
  return nil
end

-- min/max size for a window at a scale: never bigger than the screen
function Wn.bounds(spec, scale)
  local minW, minH = spec.minW or spec.w or 200, spec.minH or spec.h or 80
  local maxW, maxH = spec.maxW or 1600, spec.maxH or 1200
  local sw, sh = screen()
  scale = scale or 1
  if sw then maxW, maxH = math.min(maxW, math.floor(sw / scale)), math.min(maxH, math.floor(sh / scale)) end
  maxW, maxH = math.max(maxW, minW), math.max(maxH, minH)
  return minW, minH, maxW, maxH
end
function Wn.clampSize(spec, w, h, scale)
  local minW, minH, maxW, maxH = Wn.bounds(spec, scale)
  w, h = tonumber(w) or spec.w or minW, tonumber(h) or spec.h or minH
  return math.floor(math.max(minW, math.min(maxW, w)) + 0.5), math.floor(math.max(minH, math.min(maxH, h)) + 0.5)
end

function Wn.scale(name)
  local r = Wn.rec(name)
  return Wn.clampScale(r and r.scale or 1)
end
-- the saved size (w, h) of a window, for the current size key ("" free, "d" docked)
function Wn.size(name, key)
  local spec = Wn.by[name] or {}
  key = key or (spec.sizeKey and spec.sizeKey()) or ""
  local r = Wn.rec(name) or {}
  local w = r[key .. "w"] or (key ~= "" and r.w) or spec.w
  local h = r[key .. "h"] or (key ~= "" and r.h) or spec.h
  return Wn.clampSize(spec, w, h, Wn.scale(name))
end

local function setBounds(f, spec, scale)
  local minW, minH, maxW, maxH = Wn.bounds(spec, scale)
  if f.SetResizeBounds then pcall(f.SetResizeBounds, f, minW, minH, maxW, maxH); return "SetResizeBounds" end
  local used
  if f.SetMinResize then pcall(f.SetMinResize, f, minW, minH); used = "SetMinResize" end
  if f.SetMaxResize then pcall(f.SetMaxResize, f, maxW, maxH) end
  return used
end
Wn.setBounds = setBounds

local function anchored(spec) return spec.anchored and spec.anchored() or false end

local function savePos(f, spec)
  if not (spec.save and spec.name) or anchored(spec) then return end
  local p, _, rp, x, y = f:GetPoint()
  if not p then return end
  GoldIntelDB.settings.pos = GoldIntelDB.settings.pos or {}
  GoldIntelDB.settings.pos[spec.name] = { p, rp, x, y }
end
Wn.savePos = savePos

-- after a size or scale change: back on screen (and that position remembered)
function Wn.settle(name)
  local spec = Wn.by[name]
  local f = spec and spec.frame
  if not f or anchored(spec) then return false end
  local moved = ns.keepOnScreen and ns.keepOnScreen(f)
  if moved then savePos(f, spec) end
  return moved
end

function Wn.setScale(name, v)
  local spec = Wn.by[name] or Wn.declare(name, {})
  v = Wn.clampScale(v)
  local r = Wn.rec(name, true)
  r.scale = v
  local f = spec.frame
  if f then
    if spec.resize ~= false then setBounds(f, spec, v) end
    if spec.applyScale then spec.applyScale(f, v) else f:SetScale(v) end
    Wn.settle(name)
  end
  return v
end

-- size the window from what's saved (manageSize windows do this themselves)
function Wn.restore(name)
  local spec = Wn.by[name]
  local f = spec and spec.frame
  if not f then return end
  local scale = Wn.scale(name)
  if spec.resize ~= false then setBounds(f, spec, scale) end
  if not spec.manageSize then f:SetSize(Wn.size(name)) end
  if spec.applyScale then spec.applyScale(f, scale) else f:SetScale(scale) end
end

function Wn.reset(name)
  local frames = Wn.db().frames
  frames[name] = nil
  if name == "GoldIntelFrame" and type(GoldIntelDB.settings.ui) == "table" then GoldIntelDB.settings.ui.scale = nil end
  local spec = Wn.by[name]
  if spec and spec.frame then
    Wn.restore(name)
    if spec.onReset then spec.onReset(spec.frame) end
    Wn.settle(name)
  end
end
function Wn.resetAll()
  for _, name in ipairs(Wn.order) do Wn.reset(name) end
  Wn.db().frames = {}
end

-- ── sizing (the grip) ──────────────────────────────────────────────────────
function Wn.startSizing(f)
  local spec = f and f.giWindow
  if not spec or spec.resize == false or f.sizing then return false end
  if f.isLocked and f:isLocked() then return false end
  f.sizing = true
  f:StartSizing("BOTTOMRIGHT")
  return true
end
function Wn.stopSizing(f)
  local spec = f and f.giWindow
  if not (spec and f.sizing) then return false end
  f.sizing = nil
  f:StopMovingOrSizing()
  local w, h = Wn.clampSize(spec, f:GetWidth(), f:GetHeight(), Wn.scale(spec.name))
  f:SetSize(w, h)
  local key = spec.sizeKey and spec.sizeKey() or ""
  local r = Wn.rec(spec.name, true)
  r[key .. "w"], r[key .. "h"] = w, h
  if spec.onSized then spec.onSized(f, w, h) end
  Wn.settle(spec.name)
  if not anchored(spec) then savePos(f, spec) end
  return true
end

local GRIP = "Interface\\ChatFrame\\UI-ChatIM-SizeGrabber-"
local function makeGrip(f, spec)
  local g = CreateFrame("Button", nil, f)
  g:SetSize(14, 14)
  g:SetPoint("BOTTOMRIGHT", -1, 1)
  if f.GetFrameLevel and g.SetFrameLevel then g:SetFrameLevel((f:GetFrameLevel() or 1) + 20) end
  if g.SetNormalTexture then
    pcall(g.SetNormalTexture, g, GRIP .. "Up")
    pcall(g.SetHighlightTexture, g, GRIP .. "Highlight")
    pcall(g.SetPushedTexture, g, GRIP .. "Down")
  end
  g:RegisterForClicks("LeftButtonUp", "RightButtonUp")
  g:SetScript("OnMouseDown", function(_, button) if button ~= "RightButton" then Wn.startSizing(f) end end)
  g:SetScript("OnMouseUp", function(_, button)
    if button == "RightButton" then Wn.reset(spec.name) else Wn.stopSizing(f) end
  end)
  g:SetScript("OnEnter", function(self)
    GameTooltip:SetOwner(self, "ANCHOR_TOP")
    GameTooltip:AddLine("Resize")
    GameTooltip:AddLine("Drag to resize. Ctrl + mouse wheel over the title bar scales the window. Right-click: reset size and scale.", 1, 1, 1, true)
    GameTooltip:Show()
  end)
  g:SetScript("OnLeave", function() GameTooltip:Hide() end)
  -- releasing the mouse outside the grip still ends the drag
  f:HookScript("OnHide", function() if f.sizing then Wn.stopSizing(f) end end)
  return g
end

-- ── registering a built window ─────────────────────────────────────────────
function Wn.register(f, name, spec)
  spec = Wn.declare(name, spec)
  spec.frame = f
  f.giWindow = spec
  if spec.resize ~= false then
    if f.SetResizable then f:SetResizable(true) end
    f.grip = makeGrip(f, spec)
  end
  if spec.scale ~= false and f.header then
    f.header:EnableMouseWheel(true)
    f.header:SetScript("OnMouseWheel", function(_, delta)
      if IsControlKeyDown and IsControlKeyDown() then Wn.setScale(name, Wn.scale(name) + (delta > 0 and Wn.STEP or -Wn.STEP)) end
    end)
  end
  if spec.onResize then
    spec.reflow = ns.coalesce(function() spec.onResize(f, f:GetWidth(), f:GetHeight()) end, Wn.THROTTLE)
    f:HookScript("OnSizeChanged", function() spec.reflow() end)
  end
  Wn.restore(name)
  return spec
end

-- ── Settings: one control for every window ────────────────────────────────
-- [Main window v] Scale ----o---- 1.00x   (row.reset / row.all: "Reset window", "Reset all"; the caller places them)
function Wn.settingsRow(p, y)
  local row = { sel = "GoldIntelFrame" }
  local function label(name) local s = Wn.by[name]; return s and s.label or name end
  row.pick = ui.button(p, label(row.sel), 130, 22)
  row.pick:SetPoint("TOPLEFT", 0, y - 10)
  -- the window that holds this slider is scaled when the drag ends, not under the cursor while it moves
  -- (the thumb moved with the window and could feed back, TAB-GAMEB-013); other windows follow live
  local function holdsSlider(name)
    local sp = Wn.by[name]
    local fr = sp and sp.frame
    local q = p
    while q and fr do
      if q == fr then return true end
      q = q.GetParent and q:GetParent() or nil
    end
    return false
  end
  row.slider = ui.slider(p, "Scale", 150, Wn.MIN_SCALE, Wn.MAX_SCALE, Wn.STEP, "%.2fx", function(v)
    if row.dragging and holdsSlider(row.sel) then row.pending = v; return end
    Wn.setScale(row.sel, v)
  end)
  row.slider:SetPoint("TOPLEFT", 140, y)
  local knob = row.slider.slider
  if knob and knob.HookScript then
    knob:HookScript("OnMouseDown", function() row.dragging = true end)
    knob:HookScript("OnMouseUp", function()
      row.dragging = false
      local v = row.pending
      row.pending = nil
      if v then Wn.setScale(row.sel, v) end
    end)
  end
  row.holdsSlider = holdsSlider
  local function select(name)
    row.sel = name
    row.pick:SetText(label(name))
    row.slider:SetValue(Wn.scale(name))
  end
  row.select = select
  row.pick:SetTip("Window", "Pick the window the Scale slider and Reset window change. Ctrl + mouse wheel over a window's title bar scales it too; drag its bottom-right corner to resize it.")
  row.pick:SetScript("OnClick", function(self)
    local items = {}
    for _, name in ipairs(Wn.order) do
      items[#items + 1] = { text = label(name), checked = name == row.sel, onClick = function() select(name) end }
    end
    ui.menu(self, items, "Window")
  end)
  row.reset = ui.button(p, "Reset window", 104, 22)
  row.reset:SetScript("OnClick", function() Wn.reset(row.sel); select(row.sel) end)
  row.reset:SetTip("Reset size & scale", "The picked window back to its default size and scale. Right-click a window's resize grip does the same.")
  row.all = ui.button(p, "Reset all", 74, 22)
  row.all:SetScript("OnClick", function() Wn.resetAll(); select(row.sel); ns.print("Every Gold Intel window is back to its default size and scale.") end)
  row.all:SetTip("Reset all windows", "Every Gold Intel window back to its default size and scale.")
  p:HookScript("OnShow", function() select(row.sel) end)
  select(row.sel)
  p.windowsRow = row
  return row
end

ns.on("ADDON_LOADED", function(_, name)
  if name ~= ns.ADDON then return end
  if GoldIntelDB and GoldIntelDB.settings then Wn.db() end
end)

-- windows built later (on first use) are declared here so Settings can list them from the start
Wn.declare("GoldIntelFrame", { label = "Main window" })
Wn.declare("GoldIntelPostHelper", { label = "Suggested price (AH)" })
Wn.declare("GoldIntelProfPanel", { label = "Profession panel" })
Wn.declare("GoldIntelRouteTracker", { label = "Route tracker" })
Wn.declare("GoldIntelSavePrompt", { label = "Save prompt" })
Wn.declare("GoldIntelLink", { label = "App link" })
Wn.declare("GoldIntelToast", { label = "Sale pop-up", resize = false })

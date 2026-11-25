-- Gold Intel's look: one small widget kit so every window feels the same.
--   ui.window   dark panel with a header (title, subtitle, close), drag to move, Esc closes,
--               position remembered
--   ui.button   flat buttons: "primary" (gold), "secondary", "ghost"
--   ui.tabs     underline tabs
--   ui.list     virtual list (only visible rows exist, so long lists stay instant): item icons,
--               hover highlight, stripes, mouse-wheel scrolling with a slim scroll thumb
--   ui.stat     label + big value + small note
--   ui.progress slim progress bar
-- Plain textures and fonts only (no Blizzard templates that taint or change between clients).
local _, ns = ...

local ui = {}
ns.ui = ui

local C = {
  bg = { 0.055, 0.063, 0.082, 0.97 }, header = { 0.085, 0.095, 0.12, 1 }, line = { 1, 1, 1, 0.07 },
  border = { 0.83, 0.69, 0.22, 0.45 }, gold = { 0.83, 0.69, 0.22, 1 }, text = { 0.93, 0.93, 0.94, 1 },
  muted = { 0.58, 0.61, 0.68, 1 }, good = { 0.30, 0.80, 0.48, 1 }, bad = { 0.92, 0.38, 0.36, 1 },
  warn = { 0.96, 0.66, 0.26, 1 }, hover = { 1, 1, 1, 0.07 }, stripe = { 1, 1, 1, 0.022 },
  btn = { 0.15, 0.165, 0.2, 1 }, btnHover = { 0.2, 0.22, 0.27, 1 }, ghostHover = { 1, 1, 1, 0.08 },
}
ui.C = C
local WHITE = "Interface\\Buttons\\WHITE8x8"

function ui.hex(c)
  local function b(v) return math.floor(math.max(0, math.min(1, v)) * 255 + 0.5) end
  return string.format("|cff%02x%02x%02x", b(c[1]), b(c[2]), b(c[3]))
end
function ui.paint(t, c) t:SetColorTexture(c[1], c[2], c[3], c[4] or 1) end

local function fill(frame, c, layer)
  local t = frame:CreateTexture(nil, layer or "BACKGROUND")
  t:SetAllPoints()
  ui.paint(t, c)
  return t
end

local function border(frame, c)
  for _, side in ipairs({ { "TOPLEFT", "TOPRIGHT", nil, 1 }, { "BOTTOMLEFT", "BOTTOMRIGHT", nil, 1 },
                          { "TOPLEFT", "BOTTOMLEFT", 1, nil }, { "TOPRIGHT", "BOTTOMRIGHT", 1, nil } }) do
    local t = frame:CreateTexture(nil, "BORDER")
    ui.paint(t, c)
    t:SetPoint(side[1])
    t:SetPoint(side[2])
    if side[3] then t:SetWidth(side[3]) else t:SetHeight(side[4]) end
  end
end

function ui.text(parent, size, color, justify)
  local fs = parent:CreateFontString(nil, "OVERLAY", size == "large" and "GameFontNormalLarge"
    or size == "small" and "GameFontHighlightSmall" or size == "tiny" and "GameFontDisableSmall" or "GameFontHighlight")
  local c = color or C.text
  fs:SetTextColor(c[1], c[2], c[3], c[4] or 1)
  fs:SetJustifyH(justify or "LEFT")
  fs:SetWordWrap(true)
  return fs
end

-- ── window ─────────────────────────────────────────────────────────────────
-- opts: { movable = true, save = true, strata = "DIALOG", noClose = false, onClose = fn }
function ui.window(name, parent, w, h, title, opts)
  opts = opts or {}
  local f = CreateFrame("Frame", name, parent or UIParent)
  f:SetSize(w, h)
  f:SetFrameStrata(opts.strata or "HIGH")
  f:SetClampedToScreen(true)
  f:EnableMouse(true)
  fill(f, C.bg)
  border(f, C.border)
  local hd = CreateFrame("Frame", nil, f)
  hd:SetPoint("TOPLEFT", 1, -1)
  hd:SetPoint("TOPRIGHT", -1, -1)
  hd:SetHeight(28)
  fill(hd, C.header)
  local sep = hd:CreateTexture(nil, "ARTWORK")
  ui.paint(sep, C.line)
  sep:SetPoint("BOTTOMLEFT")
  sep:SetPoint("BOTTOMRIGHT")
  sep:SetHeight(1)
  f.header = hd
  f.title = ui.text(hd, "normal", C.gold)
  f.title:SetPoint("LEFT", 10, 0)
  f.title:SetText(title or "Gold Intel")
  f.subtitle = ui.text(hd, "small", C.muted, "RIGHT")
  f.subtitle:SetPoint("RIGHT", opts.noClose and -10 or -32, 0)
  f.subtitle:SetPoint("LEFT", f.title, "RIGHT", 8, 0)
  if not opts.noClose then
    local x = ui.button(hd, "", 24, 22, "ghost")
    x:SetPoint("RIGHT", -3, 0)
    local icon = x:CreateTexture(nil, "ARTWORK")
    icon:SetTexture("Interface\\Buttons\\UI-StopButton")
    icon:SetSize(12, 12)
    icon:SetPoint("CENTER")
    icon:SetVertexColor(C.muted[1], C.muted[2], C.muted[3])
    x:SetScript("OnClick", function() f:Hide(); if opts.onClose then opts.onClose(f) end end)
    f.close = x
  end
  local body = CreateFrame("Frame", nil, f)
  body:SetPoint("TOPLEFT", 10, -36)
  body:SetPoint("BOTTOMRIGHT", -10, 10)
  f.body = body
  if opts.movable ~= false then
    f:SetMovable(true)
    hd:EnableMouse(true)
    hd:RegisterForDrag("LeftButton")
    hd:SetScript("OnDragStart", function() f:StartMoving() end)
    hd:SetScript("OnDragStop", function()
      f:StopMovingOrSizing()
      if opts.save and name then
        local p, _, rp, x, y = f:GetPoint()
        GoldIntelDB.settings.pos = GoldIntelDB.settings.pos or {}
        GoldIntelDB.settings.pos[name] = { p, rp, x, y }
      end
    end)
  end
  local saved = opts.save and name and GoldIntelDB.settings.pos and GoldIntelDB.settings.pos[name]
  if saved then f:SetPoint(saved[1], UIParent, saved[2], saved[3], saved[4]) end
  f:Hide()
  if opts.escape ~= false then ns.closeOnEscape(f) end
  return f
end

-- ── button ─────────────────────────────────────────────────────────────────
function ui.button(parent, text, w, h, kind, template)
  kind = kind or "secondary"
  local b = CreateFrame("Button", nil, parent, template)
  b:SetSize(w or 110, h or 24)
  local base = kind == "primary" and C.gold or kind == "ghost" and { 0, 0, 0, 0 } or C.btn
  local hover = kind == "primary" and { 0.92, 0.78, 0.3, 1 } or kind == "ghost" and C.ghostHover or C.btnHover
  b.bg = fill(b, base)
  if kind ~= "ghost" then border(b, kind == "primary" and { 0, 0, 0, 0.25 } or C.line) end
  b.label = ui.text(b, "small", kind == "primary" and { 0.08, 0.07, 0.04, 1 } or C.text, "CENTER")
  b.label:SetPoint("CENTER")
  b.label:SetText(text or "")
  b.kind, b.enabled = kind, true
  b:SetScript("OnEnter", function(self)
    if self.enabled then ui.paint(self.bg, hover) end
    if self.tip then
      GameTooltip:SetOwner(self, "ANCHOR_TOP")
      GameTooltip:AddLine(self.tip[1])
      if self.tip[2] then GameTooltip:AddLine(self.tip[2], 1, 1, 1, true) end
      GameTooltip:Show()
    end
  end)
  b:SetScript("OnLeave", function(self) ui.paint(self.bg, base); if self.tip then GameTooltip:Hide() end end)
  function b:SetText(t) self.label:SetText(t) end
  function b:GetText() return self.label:GetText() end
  function b:SetEnabled(on)
    self.enabled = on and true or false
    if on then self:Enable() else self:Disable() end
    self:SetAlpha(on and 1 or 0.45)
  end
  function b:SetTip(title, body) self.tip = title and { title, body } or nil end
  return b
end

-- "Save now": a secure button that runs /reload exactly as if you typed it. The addon never calls
-- the reload itself, so newer clients can't block it ("Interface action failed because of an
-- AddOn") and nothing is left half-broken. Never SetScript("OnClick") on it (that would replace
-- the secure handler); use HookScript("PreClick", ...) for anything extra.
function ui.saveButton(parent, text, w, h)
  local b = ui.button(parent, text or "Save now", w, h, "primary", "SecureActionButtonTemplate")
  b:SetAttribute("type", "macro")
  b:SetAttribute("macrotext", "/reload")
  b:RegisterForClicks("AnyUp", "AnyDown")     -- fires once, honouring the "cast on key down" setting
  b.secure = true
  return b
end

-- ── tabs ───────────────────────────────────────────────────────────────────
function ui.tabs(parent, names, onSelect, width)
  local bar = CreateFrame("Frame", nil, parent)
  bar:SetHeight(24)
  bar.buttons, bar.selected = {}, 1
  local x = 0
  for i, n in ipairs(names) do
    local b = CreateFrame("Button", nil, bar)
    local w = width or (string.len(n) * 7 + 22)
    b:SetSize(w, 24)
    b:SetPoint("LEFT", x, 0)
    x = x + w + 2
    b.label = ui.text(b, "small", C.muted, "CENTER")
    b.label:SetPoint("CENTER", 0, 1)
    b.label:SetText(n)
    b.underline = b:CreateTexture(nil, "ARTWORK")
    ui.paint(b.underline, C.gold)
    b.underline:SetPoint("BOTTOMLEFT", 4, 0)
    b.underline:SetPoint("BOTTOMRIGHT", -4, 0)
    b.underline:SetHeight(2)
    b.underline:Hide()
    b:SetScript("OnClick", function() bar:Select(i) end)
    b:SetScript("OnEnter", function(self) if bar.selected ~= i then self.label:SetTextColor(C.text[1], C.text[2], C.text[3]) end end)
    b:SetScript("OnLeave", function(self) if bar.selected ~= i then self.label:SetTextColor(C.muted[1], C.muted[2], C.muted[3]) end end)
    bar.buttons[i] = b
  end
  local sep = bar:CreateTexture(nil, "BACKGROUND")
  ui.paint(sep, C.line)
  sep:SetPoint("BOTTOMLEFT")
  sep:SetPoint("BOTTOMRIGHT")
  sep:SetHeight(1)
  function bar:Select(i, silent)
    self.selected = i
    for j, b in ipairs(self.buttons) do
      local on = (j == i)
      local c = on and C.gold or C.muted
      b.label:SetTextColor(c[1], c[2], c[3])
      b.underline:SetShown(on)
    end
    if onSelect and not silent then onSelect(i) end
  end
  return bar
end

-- ── item icons ─────────────────────────────────────────────────────────────
local QUESTION = 134400
function ui.itemIcon(itemID)
  if not itemID then return QUESTION end
  local fn = (C_Item and C_Item.GetItemIconByID) or GetItemIcon
  if fn then
    local ok, icon = pcall(fn, itemID)
    if ok and icon and not ns.isSecret(icon) then return icon end
  end
  return QUESTION
end

-- ── virtual list ───────────────────────────────────────────────────────────
-- rows: { id = itemID (icon + item tooltip), icon = texture, left, right, sub, color = C.*, onClick = fn(row) }
function ui.list(parent, rowH, opts)
  opts = opts or {}
  rowH = rowH or 24
  local L = CreateFrame("Frame", nil, parent)
  L.rows, L.data, L.offset = {}, {}, 0
  L.empty = ui.text(L, "small", C.muted, "CENTER")
  L.empty:SetPoint("TOP", 0, -24)
  L.empty:SetPoint("LEFT", 12, 0)
  L.empty:SetPoint("RIGHT", -12, 0)
  L.empty:SetText(opts.empty or "Nothing here yet.")
  local thumb = L:CreateTexture(nil, "OVERLAY")
  ui.paint(thumb, { 1, 1, 1, 0.18 })
  thumb:SetWidth(3)
  L.thumb = thumb

  local function visible() return math.max(1, math.floor((L:GetHeight() or rowH) / rowH)) end

  local function makeRow(i)
    local r = CreateFrame("Button", nil, L)
    r:RegisterForClicks("LeftButtonUp", "RightButtonUp")
    r:SetHeight(rowH)
    r:SetPoint("TOPLEFT", 0, -(i - 1) * rowH)
    r:SetPoint("TOPRIGHT", -6, -(i - 1) * rowH)
    r.stripe = fill(r, (i % 2 == 0) and C.stripe or { 0, 0, 0, 0 })
    r.hl = r:CreateTexture(nil, "HIGHLIGHT")
    r.hl:SetAllPoints()
    ui.paint(r.hl, C.hover)
    r.icon = r:CreateTexture(nil, "ARTWORK")
    r.icon:SetSize(rowH - 6, rowH - 6)
    r.icon:SetPoint("LEFT", 4, 0)
    r.icon:SetTexCoord(0.08, 0.92, 0.08, 0.92)
    r.left = ui.text(r, "small", C.text)
    r.left:SetPoint("LEFT", r.icon, "RIGHT", 6, 0)
    r.left:SetWordWrap(false)
    r.right = ui.text(r, "small", C.text, "RIGHT")
    r.right:SetPoint("RIGHT", -6, 0)
    r.right:SetWordWrap(false)
    r.left:SetPoint("RIGHT", r.right, "LEFT", -8, 0)
    r:SetScript("OnClick", function(self, mouse)
      local d = self.data
      if d and d.onClick then d.onClick(d, mouse) elseif d and opts.onClick then opts.onClick(d, mouse) end
    end)
    r:SetScript("OnEnter", function(self)
      local d = self.data
      if not d then return end
      GameTooltip:SetOwner(self, "ANCHOR_LEFT")
      if d.id and GameTooltip.SetItemByID then pcall(GameTooltip.SetItemByID, GameTooltip, d.id) else GameTooltip:AddLine(d.left or "") end
      if d.tip then for _, line in ipairs(d.tip) do GameTooltip:AddLine(line, 0.85, 0.85, 0.85, true) end end
      if d.hint or opts.hint then GameTooltip:AddLine(d.hint or opts.hint, 0.55, 0.75, 1) end
      GameTooltip:Show()
    end)
    r:SetScript("OnLeave", function() GameTooltip:Hide() end)
    L.rows[i] = r
    return r
  end

  function L:Refresh()
    local n = visible()
    local total = #self.data
    self.offset = math.max(0, math.min(self.offset, total - n))
    for i = 1, math.max(n, #self.rows) do
      local r = self.rows[i] or (i <= n and makeRow(i))
      if r then
        local d = (i <= n) and self.data[i + self.offset] or nil
        if d then
          r.data = d
          r.icon:SetTexture(d.icon or ui.itemIcon(d.id))
          r.icon:SetShown(d.icon ~= false and (d.icon or d.id) and true or false)
          local c = d.color or C.text
          r.left:SetTextColor(c[1], c[2], c[3])
          r.left:SetText(d.left or "")
          r.right:SetText(d.right or "")
          r:Show()
        else
          r.data = nil
          r:Hide()
        end
      end
    end
    self.empty:SetShown(total == 0)
    if total > n then
      local h = self:GetHeight()
      local th = math.max(16, h * n / total)
      thumb:SetHeight(th)
      thumb:ClearAllPoints()
      thumb:SetPoint("TOPRIGHT", 0, -((h - th) * self.offset / (total - n)))
      thumb:Show()
    else
      thumb:Hide()
    end
  end

  function L:SetRows(rows, keepScroll)
    self.data = rows or {}
    if not keepScroll then self.offset = 0 end
    self:Refresh()
  end
  function L:SetEmptyText(t) self.empty:SetText(t) end

  L:EnableMouseWheel(true)
  L:SetScript("OnMouseWheel", function(self, delta)
    self.offset = math.max(0, self.offset - delta * 3)
    self:Refresh()
  end)
  L:SetScript("OnSizeChanged", function(self) self:Refresh() end)
  return L
end

-- ── stat tile ──────────────────────────────────────────────────────────────
function ui.stat(parent, label, w, h)
  local s = CreateFrame("Frame", nil, parent)
  s:SetSize(w or 150, h or 54)
  fill(s, { 1, 1, 1, 0.03 })
  border(s, C.line)
  s.label = ui.text(s, "tiny", C.muted)
  s.label:SetPoint("TOPLEFT", 8, -7)
  s.label:SetText(string.upper(label))
  s.value = ui.text(s, "normal", C.text)
  s.value:SetPoint("TOPLEFT", 8, -21)
  s.value:SetPoint("RIGHT", -8, 0)
  s.value:SetWordWrap(false)
  s.note = ui.text(s, "tiny", C.muted)
  s.note:SetPoint("TOPLEFT", 8, -38)
  s.note:SetPoint("RIGHT", -8, 0)
  s.note:SetWordWrap(false)
  function s:Set(v, note, color)
    self.value:SetText(v or "")
    local c = color or C.text
    self.value:SetTextColor(c[1], c[2], c[3])
    self.note:SetText(note or "")
  end
  return s
end

-- ── progress bar ───────────────────────────────────────────────────────────
function ui.progress(parent, w, h)
  local p = CreateFrame("Frame", nil, parent)
  p:SetSize(w or 200, h or 6)
  fill(p, { 1, 1, 1, 0.08 })
  p.bar = p:CreateTexture(nil, "ARTWORK")
  ui.paint(p.bar, C.gold)
  p.bar:SetPoint("TOPLEFT")
  p.bar:SetPoint("BOTTOMLEFT")
  p.bar:SetWidth(0.001)
  function p:SetProgress(f)
    f = math.max(0, math.min(1, f or 0))
    self.bar:SetWidth(math.max(0.001, (self:GetWidth() or 0) * f))
    self.bar:SetShown(f > 0)
  end
  return p
end

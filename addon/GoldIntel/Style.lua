-- Gold Intel's look: one small widget kit so every window feels the same.
--   ui.window   dark panel with a header (title, subtitle, close), drag to move, Esc closes,
--               position remembered
--   ui.button   flat buttons: "primary" (gold), "secondary", "ghost"
--   ui.tabs     tabs: the active one is bright on a raised background with a gold marker under it
--   ui.list     virtual list (only visible rows exist, so long lists stay instant): item icons,
--               hover highlight, stripes, mouse-wheel scrolling with a slim scroll thumb
--   ui.stat     label + big value + small note
--   ui.progress slim progress bar
--   ui.search   search box; ui.chip toggle chip; ui.badge clickable status pill; ui.check checkbox
--   ui.menu     small right-click / dropdown menu; ui.slider value slider
-- Plain textures and fonts only (no Blizzard templates that taint or change between clients).
local _, ns = ...

local ui = {}
ns.ui = ui

-- The palette: the Gold Intel app's classic, game-inspired colours (warm dark stone, parchment text, the game's
-- gold); before 0.28 the "trading desk" colours (background, header, panel, raised, border,
-- text, secondary text, tertiary text, gold, up, down, warn, info) as 0-1 colour tables.
-- Surfaces go bg < header < panel < raised; borders and separators are the neutral border colour.
-- Gold is an accent only: the brand, the active tab / page marker, a selection, the one key figure and
-- the primary button. good / bad are profit / loss (always with a sign too), warn is "check this",
-- info is a hint. Every colour in the addon comes from here (ui.C, ui.hex, ui.tint) except the game's
-- own: item quality, coin (g/s/c) and recipe difficulty colours.
local function rgb(hex, a)
  return { tonumber(hex:sub(1, 2), 16) / 255, tonumber(hex:sub(3, 4), 16) / 255, tonumber(hex:sub(5, 6), 16) / 255, a or 1 }
end
local C = {
  bg = rgb("0E0A06"), header = rgb("18110A"), panel = rgb("1D160E"), raised = rgb("2A2015"),
  border = rgb("4B3B24"), line = rgb("4B3B24"),
  text = rgb("F4EBD8"), muted = rgb("C8B99A"), dim = rgb("A89A7C"),
  gold = rgb("FFD100"), goldHover = rgb("FFE04D"), onGold = rgb("1A1000"),
  good = rgb("47D16C"), bad = rgb("FF6F61"), warn = rgb("F0923E"), info = rgb("6FB8F5"),
  intel = rgb("5CCFE6"),          -- cyan: market intelligence (strategy tags, analysis), as the dashboard's --intel
  btn = rgb("2A2015"), btnHover = rgb("37291A"),
  -- the classic frame (game-inspired, overhaul "classic"): a bronze-gold trim inside a black edge, and the red
  -- button of the game's own panels for the primary action (no token: the dashboard draws these in CSS)
  trim = rgb("8A6A2E"), edge = rgb("000000"), btnRed = rgb("7A1610"), btnRedHover = rgb("9A2016"),
  -- overlays on whatever is underneath (white / black with alpha)
  hover = { 1, 0.86, 0.59, 0.07 }, ghostHover = { 1, 0.86, 0.59, 0.09 }, stripe = { 1, 0.86, 0.59, 0.025 }, thumb = { 1, 0.86, 0.59, 0.22 },
  track = { 1, 1, 1, 0.10 }, input = { 0, 0, 0, 0.35 }, shade = { 0, 0, 0, 0.45 }, clear = { 0, 0, 0, 0 },
}
ui.C = C
ui.rgb = rgb
-- a palette colour at another opacity (a tinted background, a soft bar)
function ui.tint(c, a) return { c[1], c[2], c[3], a } end
-- One row height for every item list and table (Home, Buy, Cart, Sell, My auctions, Snipe, the added tabs), so the
-- pages scan the same way; the item icon is ROW_H - 6 px.
ui.ROW_H = 24
-- the trust badge's colour codes (Data.lua ns.trustBadge, loaded before this file) come from here too
if ns.data then
  local function code(c) return string.format("|cff%02x%02x%02x", math.floor(c[1] * 255 + 0.5), math.floor(c[2] * 255 + 0.5), math.floor(c[3] * 255 + 0.5)) end
  ns.data.BADGE_GOOD, ns.data.BADGE_WARN, ns.data.BADGE_BAD = code(C.good), code(C.warn), code(C.bad)
end
local WHITE = "Interface\\Buttons\\WHITE8x8"

function ui.hex(c)
  local function b(v) return math.floor(math.max(0, math.min(1, v)) * 255 + 0.5) end
  return string.format("|cff%02x%02x%02x", b(c[1]), b(c[2]), b(c[3]))
end
function ui.paint(t, c) t:SetColorTexture(c[1], c[2], c[3], c[4] or 1) end
-- a font string in a palette colour (every text colour outside this file goes through here; audit L9)
function ui.textColor(fs, c) fs:SetTextColor(c[1], c[2], c[3], c[4] or 1) end

-- ── numbers ────────────────────────────────────────────────────────────────
-- Profit and loss always carry a sign as well as a colour: "+1g 20s" (good), "-45s" (bad), "0c" (muted).
-- short: at most ~6 characters ("+13.4g") for a narrow cell.
local function plainMoney(c, short)
  if short and ns.tabs and ns.tabs.moneyShort then return ns.tabs.moneyShort(c, true) end
  return (ns.money(c):gsub("|c%x%x%x%x%x%x%x%x", ""):gsub("|r", ""))
end
function ui.signed(c, short)
  c = tonumber(c)
  if not c then return "" end
  c = math.floor(c + 0.5)
  local col = c > 0 and C.good or c < 0 and C.bad or C.muted
  return ui.hex(col) .. (c > 0 and "+" or c < 0 and "-" or "") .. plainMoney(math.abs(c), short) .. "|r"
end
-- a profit / loss for a label or tooltip: signed and coloured, or "n/a" when the figure is missing (never a made-up 0)
function ui.pnl(c, short)
  if tonumber(c) == nil then return ui.hex(C.muted) .. "n/a|r" end
  return ui.signed(c, short)
end
-- a return as a signed, coloured percentage: 0.153 -> "+15%"
function ui.signedPct(r)
  r = tonumber(r)
  if not r then return "" end
  local n = math.floor(math.abs(r) * 100 + 0.5)
  local col = (n == 0 and C.muted) or (r > 0 and C.good) or C.bad
  return ui.hex(col) .. ((n == 0 and "") or (r > 0 and "+") or "-") .. n .. "%|r"
end
-- ── confidence and age, in the dashboard's words (web/app.js conf / trustBadge / trustAgeWords) ─────────
-- The word for a confidence (0-1): High from 0.70, Medium from 0.40, else Low; no figure: "Unrated". Data past the
-- 12 h a scan stays current (D.LIVE_MAX) keeps its word but never reads as live: its colour is capped at amber
-- (High and Medium amber, Low stays red: a stale Low never looks less alarming than a fresh one; Unrated amber),
-- and the chip adds a "stale" marker with the age (web/app.js, the same rule).
-- Returns word, colour (High good, Medium warn, Low bad, Unrated muted; stale: at most warn).
ui.CONF_HIGH, ui.CONF_MEDIUM = 0.70, 0.40
function ui.confLevel(conf, stale)
  conf = tonumber(conf)
  local word, col
  if not conf then word, col = "Unrated", C.muted
  elseif conf >= ui.CONF_HIGH then word, col = "High", C.good
  elseif conf >= ui.CONF_MEDIUM then word, col = "Medium", C.warn
  else word, col = "Low", C.bad end
  if stale and col ~= C.bad then col = C.warn end
  return word, col
end
-- an age in the dashboard's words: "just now", "23 min ago", "5 h ago", "3 d old" (nil: "age unknown")
function ui.ageWords(sec)
  sec = tonumber(sec)
  if not sec then return "age unknown" end
  sec = math.max(0, sec)
  if sec < 60 then return "just now" end
  if sec < 3600 then return math.floor(sec / 60 + 0.5) .. " min ago" end
  if sec < 48 * 3600 then return math.floor(sec / 3600 + 0.5) .. " h ago" end
  return math.floor(sec / 86400 + 0.5) .. " d old"
end
-- the confidence chip of a row: "High · 23 min ago", "Medium · stale 3 d old" (coloured, stale capped at amber);
-- short: the word alone ("High", "Med", "Low", "Unrated") in that colour: the row's amber left edge marks it stale.
-- conf 0-1, age in seconds, stale: true / false, or nil to decide by the age (past the 12 h a scan stays current)
function ui.confChip(conf, age, stale, short)
  if stale == nil and tonumber(age) and ns.data and ns.data.LIVE_MAX then stale = tonumber(age) > ns.data.LIVE_MAX end
  local word, col = ui.confLevel(conf, stale)
  local text
  if short then
    text = word == "Medium" and "Med" or word
  elseif stale then
    text = word .. " · stale" .. (age and (" " .. ui.ageWords(age)) or "")
  else
    text = word .. (age and (" · " .. ui.ageWords(age)) or "")
  end
  return ui.hex(col) .. text .. "|r", text, col
end

-- how fresh a house's prices are: colour and word. Under 6 h fresh, to 12 h ageing, past that (or no
-- current scan) stale: the app values from medians then (Data.lua D.LIVE_MAX).
function ui.freshness(age, notCurrent)
  if not age then return C.bad, "no data" end
  if notCurrent or age > 12 * 3600 then return C.bad, "stale" end
  if age > 6 * 3600 then return C.warn, "ageing" end
  return C.good, "fresh"
end

local function fill(frame, c, layer)
  local t = frame:CreateTexture(nil, layer or "BACKGROUND")
  t:SetAllPoints()
  ui.paint(t, c)
  return t
end

local function border(frame, c)
  local edges = {}
  for _, side in ipairs({ { "TOPLEFT", "TOPRIGHT", nil, 1 }, { "BOTTOMLEFT", "BOTTOMRIGHT", nil, 1 },
                          { "TOPLEFT", "BOTTOMLEFT", 1, nil }, { "TOPRIGHT", "BOTTOMRIGHT", 1, nil } }) do
    local t = frame:CreateTexture(nil, "BORDER")
    ui.paint(t, c)
    t:SetPoint(side[1])
    t:SetPoint(side[2])
    if side[3] then t:SetWidth(side[3]) else t:SetHeight(side[4]) end
    edges[#edges + 1] = t
  end
  return edges
end

-- a 1 px frame of colour `c`, `d` px inside `frame` (the classic trim inside the outer edge)
function ui.inset(frame, d, c)
  local h = CreateFrame("Frame", nil, frame)
  h:SetPoint("TOPLEFT", d, -d)
  h:SetPoint("BOTTOMRIGHT", -d, d)
  return border(h, c)
end

-- The game's own dark dialog background, tiled and tinted warm over the solid fill (a game texture every client
-- ships; if a client lacks it, or tiling, the solid fill under it is what shows)
local DIALOG_BG = "Interface\\DialogFrame\\UI-DialogBox-Background-Dark"
function ui.classicBackground(frame)
  local t = frame:CreateTexture(nil, "BACKGROUND", nil, 1)
  t:SetPoint("TOPLEFT", 2, -2)
  t:SetPoint("BOTTOMRIGHT", -2, 2)
  -- SetTexture answers false (it doesn't raise) for a file the client lacks: then the texture is hidden
  local okCall, loaded = pcall(t.SetTexture, t, DIALOG_BG, true, true)
  if not okCall then okCall, loaded = pcall(t.SetTexture, t, DIALOG_BG) end
  if not okCall or loaded == false then t:Hide() end
  if t.SetHorizTile then pcall(t.SetHorizTile, t, true); pcall(t.SetVertTile, t, true) end
  t:SetVertexColor(1, 0.86, 0.62, 0.55)
  frame.classicBg = t
  return t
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
  f.bgTex = fill(f, C.bg)
  ui.classicBackground(f)
  f.edges = border(f, C.edge)            -- classic frame: a black outer edge with a bronze-gold trim inside it
  f.trim = ui.inset(f, 1, C.trim)
  local hd = CreateFrame("Frame", nil, f)
  hd:SetPoint("TOPLEFT", 2, -2)
  hd:SetPoint("TOPRIGHT", -2, -2)
  hd:SetHeight(28)
  fill(hd, ui.tint(C.header, 0.92))
  local shine = hd:CreateTexture(nil, "ARTWORK")      -- the faint light along the top of a game frame's title bar
  ui.paint(shine, ui.tint(C.gold, 0.10))
  shine:SetPoint("TOPLEFT")
  shine:SetPoint("TOPRIGHT")
  shine:SetHeight(1)
  local sep = hd:CreateTexture(nil, "ARTWORK")
  ui.paint(sep, C.trim)
  sep:SetPoint("BOTTOMLEFT")
  sep:SetPoint("BOTTOMRIGHT")
  sep:SetHeight(1)
  f.header = hd
  f.title = ui.text(hd, "normal", C.gold)
  f.title:SetPoint("LEFT", 10, 0)
  f.title:SetText(title or "Gold Intel")
  f.title:SetWordWrap(false)
  f.subtitle = ui.text(hd, "small", C.muted, "RIGHT")
  f.subtitle:SetWordWrap(false)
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
    x:SetTip("Close", "Esc closes it too.")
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
    hd:SetScript("OnDragStart", function() if not (f.isLocked and f:isLocked()) then f.moving = true; f:StartMoving() end end)
    hd:SetScript("OnDragStop", function()
      if not f.moving then return end
      f.moving = nil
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
  -- resizable and scalable, remembered per window (Windows.lua); opts.win adds to / overrides the spec
  if name and opts.window ~= false and ns.windows then
    local spec = { label = title, w = w, h = h, save = opts.save and true or false }
    for k, v in pairs(opts.win or {}) do spec[k] = v end
    ns.windows.register(f, name, spec)
  end
  return f
end

-- Which side of `host` has room for a frame `w` wide (UI units, after `scale`): "right", "left" or
-- nil, plus the room on the roomier side. Unknown geometry (an API missing): "right". (GI-038)
function ui.sideWithRoom(host, w, scale)
  local okL, l = pcall(function() return host:GetLeft() end)
  local okR, r = pcall(function() return host:GetRight() end)
  local okW, sw = pcall(function() return UIParent:GetWidth() end)
  if not (okL and okR and okW and type(l) == "number" and type(r) == "number" and type(sw) == "number") then return "right", nil end
  local need = w * (scale or 1)
  local roomR, roomL = sw - r - 8, l - 8
  if roomR >= need then return "right", roomR end
  if roomL >= need then return "left", roomL end
  return nil, math.max(roomR, roomL), roomL > roomR and "left" or "right"
end

-- ── button ─────────────────────────────────────────────────────────────────
function ui.button(parent, text, w, h, kind, template)
  kind = kind or "secondary"
  local b = CreateFrame("Button", nil, parent, template)
  b:SetSize(w or 110, h or 24)
  -- primary: the game's red panel button with gold text (its texture over a solid red, which shows if a client
  -- lacks the texture); secondary: dark with the bronze trim; ghost: no fill until hovered
  local base = kind == "primary" and C.btnRed or kind == "ghost" and C.clear or C.btn
  local hover = kind == "primary" and C.btnRedHover or kind == "ghost" and C.ghostHover or C.btnHover
  b.bg = fill(b, base)
  -- the game's art is one piece with rounded ends: drawn only where it doesn't stretch out of shape (up to 140 x 26);
  -- a wider or taller primary button is the solid red with its black edge
  if kind == "primary" and (w or 110) <= 140 and (h or 24) <= 26 then
    local function art(layer, file)
      local t = b:CreateTexture(nil, layer, nil, layer == "BACKGROUND" and 1 or nil)
      t:SetAllPoints()
      local okCall, loaded = pcall(t.SetTexture, t, file)
      if not okCall or loaded == false then t:Hide() else t:SetTexCoord(0, 0.625, 0, 0.6875) end
      return t
    end
    b.art = art("BACKGROUND", "Interface\\Buttons\\UI-Panel-Button-Up")
    b.hi = art("HIGHLIGHT", "Interface\\Buttons\\UI-Panel-Button-Highlight")
    b.hi:SetBlendMode("ADD")
  end
  if kind ~= "ghost" then border(b, kind == "primary" and C.edge or C.trim) end
  b.label = ui.text(b, "small", kind == "primary" and C.gold or C.text, "CENTER")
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
    -- a disabled primary button: the red art greyed and no hover glow, its label dim
    if self.art and self.art.SetDesaturated then self.art:SetDesaturated(not on) end
    if self.hi then self.hi:SetShown(on) end
    if self.kind == "primary" then ui.textColor(self.label, on and C.gold or C.dim) end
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
-- One look for every tab bar (list sub-tabs, Deals & flips, Crafting, My auctions): the active tab is
-- bright text on a raised background with a gold marker under it; the others are muted and brighten on
-- hover. No animation.
function ui.tabs(parent, names, onSelect, width)
  local bar = CreateFrame("Frame", nil, parent)
  bar:SetHeight(24)
  bar.buttons, bar.selected = {}, 1
  local x = 0
  for i, n in ipairs(names) do
    local b = CreateFrame("Button", nil, bar)
    local w = width or (string.len(n) * 6 + 16)        -- the small font is ~5.5 px a character: compact, never cut
    b:SetSize(w, 24)
    b:SetPoint("LEFT", x, 0)
    x = x + w + 2
    b.bg = b:CreateTexture(nil, "BACKGROUND")
    b.bg:SetPoint("TOPLEFT", 0, -1)
    b.bg:SetPoint("BOTTOMRIGHT", 0, 1)
    ui.paint(b.bg, C.raised)
    b.bg:Hide()
    b.label = ui.text(b, "small", C.muted, "CENTER")
    b.label:SetPoint("CENTER", 0, 1)
    b.label:SetText(n)
    b.underline = b:CreateTexture(nil, "ARTWORK")
    ui.paint(b.underline, C.gold)
    b.underline:SetPoint("BOTTOMLEFT", 0, 0)
    b.underline:SetPoint("BOTTOMRIGHT", 0, 0)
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
      local c = on and C.gold or C.muted               -- the selected tab reads in the game's gold
      b.label:SetTextColor(c[1], c[2], c[3])
      b.underline:SetShown(on)
      b.bg:SetShown(on)
      b.active = on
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

-- What a list row's tooltip shows besides the item's own lines: the row as listed (quantity, price
-- limit, trust badge), its details (d.card), why it's listed (d.tip) and what a click does.
local function str(v) return (type(v) == "string" or type(v) == "number") and v or nil end
function ui.rowTip(d, opts)
  local lines = {}
  local item = d.id and not d.header
  if item and (str(d.left) or str(d.right)) then lines[#lines + 1] = { str(d.left) or "", str(d.right) or "" } end
  for _, l in ipairs(type(d.card) == "table" and d.card or {}) do
    if type(l) == "table" then lines[#lines + 1] = { str(l[1]) or "", str(l[2]) or "" } end
  end
  for _, t in ipairs(type(d.tip) == "table" and d.tip or {}) do if str(t) then lines[#lines + 1] = t end end
  return { id = item and d.id or nil, link = item and str(d.link) or nil, title = str(d.left) or "", header = d.header,
           lines = lines, hint = not d.header and (str(d.hint) or (opts and str(opts.hint))) or nil }
end

-- ── virtual list ───────────────────────────────────────────────────────────
-- rows: { id = itemID (icon + item tooltip), icon = texture, left, right, sub, color = C.*, onClick = fn(row) }
-- Number columns (opts.columns = true keeps a header line; L:SetColumns(cols) picks them):
--   cols  { { key, label, width, prio, tip }, ... } left to right; every one is right-aligned
--   row   cells = { [key] = text or { text, short } }: shown in the columns instead of `right` (which stays
--         the row's whole text for its tooltip); status = a short note after the name (a search's answer)
-- Rows without cells (headings, notes) show `right` as before. Columns that don't fit beside LIST_NAME_MIN
-- px of name are dropped, lowest prio first; the tooltip still has the whole row.
ui.LIST_NAME_MIN, ui.LIST_GAP = 130, 8
function ui.list(parent, rowH, opts)
  opts = opts or {}
  rowH = rowH or 24
  local L = CreateFrame("Frame", nil, parent)
  L.rows, L.data, L.offset = {}, {}, 0
  local headH = opts.columns and 16 or 0
  L.headH = headH
  if opts.columns then
    L.head = CreateFrame("Frame", nil, L)
    L.head:SetPoint("TOPLEFT", 0, 0)
    L.head:SetPoint("TOPRIGHT", -6, 0)
    L.head:SetHeight(headH)
    L.head.item = ui.text(L.head, "tiny", C.dim)
    L.head.item:SetPoint("LEFT", rowH + 4, 0)
    L.head.item:SetText("ITEM")
    L.head.labels = {}
    local sep = L.head:CreateTexture(nil, "ARTWORK")
    ui.paint(sep, C.line)
    sep:SetPoint("BOTTOMLEFT")
    sep:SetPoint("BOTTOMRIGHT")
    sep:SetHeight(1)
  end
  -- where the columns go at the list's width: L.colX[i] = px from a row's right edge to the column's right
  -- edge (nil: dropped), L.colsW = the room they take. Recomputed only when the columns or the width change.
  local function layoutCols()
    local cols = L.columns
    local w = math.floor((L:GetWidth() or 0) + 0.5)
    if L.colFor == cols and L.colAt == w then return end
    L.colFor, L.colAt = cols, w
    L.colSig = (L.colSig or 0) + 1
    L.colX, L.colsW = {}, 0
    if not L.head then return end
    for _, fs in ipairs(L.head.labels) do fs:Hide() end
    L.head:SetShown(cols ~= nil)
    if not cols then return end
    local gap = ui.LIST_GAP
    local avail = w - 6 - (rowH + 4) - ui.LIST_NAME_MIN - 6
    local shown, need = {}, 0
    for i, c in ipairs(cols) do shown[i] = true; need = need + c.width + gap end
    while need > avail do
      local drop, dp
      for i, c in ipairs(cols) do
        local pr = c.prio or 50
        if shown[i] and (not drop or pr < dp) then drop, dp = i, pr end
      end
      if not drop then break end
      shown[drop] = false
      need = need - cols[drop].width - gap
    end
    local x = 6
    for i = #cols, 1, -1 do
      if shown[i] then
        L.colX[i] = x
        x = x + cols[i].width + gap
        local fs = L.head.labels[i]
        if not fs then
          fs = ui.text(L.head, "tiny", C.dim, "RIGHT")
          fs:SetWordWrap(false)
          L.head.labels[i] = fs
        end
        fs:ClearAllPoints()
        fs:SetPoint("RIGHT", L.head, "RIGHT", -L.colX[i], 0)
        fs:SetWidth(cols[i].width)
        fs:SetText(string.upper(cols[i].label or ""))
        fs:Show()
      end
    end
    L.colsW = x
  end
  function L:SetColumns(cols)
    self.columns = cols          -- drawn by the next SetRows / Refresh
  end
  -- the columns on screen, left to right (tests, tooltips)
  function L:ShownColumns()
    local out = {}
    for i, c in ipairs(self.columns or {}) do if self.colX and self.colX[i] then out[#out + 1] = c.key end end
    return out
  end
  L.empty = ui.text(L, "small", C.muted, "CENTER")
  L.empty:SetPoint("TOP", 0, -24 - (opts.columns and 16 or 0))
  L.empty:SetPoint("LEFT", 12, 0)
  L.empty:SetPoint("RIGHT", -12, 0)
  L.empty:SetText(opts.empty or "Nothing here yet.")
  local thumb = L:CreateTexture(nil, "OVERLAY")
  ui.paint(thumb, C.thumb)
  thumb:SetWidth(3)
  L.thumb = thumb

  local function visible() return math.max(1, math.floor(((L:GetHeight() or rowH) - headH) / rowH)) end

  -- a row's name and numbers: `right` (plain rows) or one cell per shown column; re-anchored only when the
  -- row changes between the two or the columns moved
  local function placeRow(r, cells)
    local mode = cells and L.colSig or 0
    if r.mode == mode then return end
    r.mode = mode
    r.left:ClearAllPoints()
    r.left:SetPoint("LEFT", r.icon, "RIGHT", 6, 0)
    for _, fs in ipairs(r.cells) do fs:Hide() end
    if not cells then
      r.left:SetPoint("RIGHT", r.right, "LEFT", -8, 0)
      r.right:Show()
      return
    end
    r.right:Hide()
    r.left:SetPoint("RIGHT", r, "RIGHT", -(L.colsW + 2), 0)
    for i, c in ipairs(L.columns) do
      if L.colX[i] then
        local fs = r.cells[i]
        if not fs then
          fs = ui.text(r, "small", C.text, "RIGHT")
          fs:SetWordWrap(false)
          r.cells[i] = fs
        end
        fs:ClearAllPoints()
        fs:SetPoint("RIGHT", r, "RIGHT", -L.colX[i], 0)
        fs:SetWidth(c.width)
        fs:Show()
      end
    end
  end

  local function makeRow(i)
    local r = CreateFrame("Button", nil, L)
    r:RegisterForClicks("LeftButtonUp", "RightButtonUp")
    r:SetHeight(rowH)
    r:SetPoint("TOPLEFT", 0, -headH - (i - 1) * rowH)
    r:SetPoint("TOPRIGHT", -6, -headH - (i - 1) * rowH)
    r.cells = {}
    r.stripe = fill(r, (i % 2 == 0) and C.stripe or C.clear)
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
    r.bar = r:CreateTexture(nil, "ARTWORK")          -- profit bar along the bottom edge
    r.bar:SetPoint("BOTTOMLEFT", 2, 1)
    r.bar:SetHeight(2)
    r.bar:Hide()
    r.edge = r:CreateTexture(nil, "ARTWORK")          -- a stale / caution row: an amber edge on the left (never looks live)
    r.edge:SetPoint("TOPLEFT", 0, 0)
    r.edge:SetPoint("BOTTOMLEFT", 0, 0)
    r.edge:SetWidth(2)
    r.edge:Hide()
    r.flash = r:CreateTexture(nil, "OVERLAY")          -- a refused click: the row flashes (L:Flash)
    r.flash:SetAllPoints()
    ui.paint(r.flash, ui.tint(C.warn, 0.35))
    r.flash:Hide()
    -- a row click is a press: it may make one AH request (Press.lua)
    r:SetScript("OnClick", ns.pressed(function(self, mouse)
      local d = self.data
      if not d or d.header then return end
      if mouse == "RightButton" and opts.onRightClick then return opts.onRightClick(d, self) end
      if d.onClick then d.onClick(d, mouse, self) elseif opts.onClick then opts.onClick(d, mouse, self) end
    end))
    -- the item's own game tooltip (with Gold Intel's price lines), then this row's details (Tooltip.lua)
    r:SetScript("OnEnter", function(self)
      local d = self.data
      if not d then return end
      if ns.itemTip then return ns.itemTip(self, ui.rowTip(d, opts)) end
      GameTooltip:SetOwner(self, "ANCHOR_LEFT")
      GameTooltip:AddLine(type(d.left) == "string" and d.left or "")
      GameTooltip:Show()
    end)
    r:SetScript("OnLeave", function() if ns.itemTipHide then ns.itemTipHide() else GameTooltip:Hide() end end)
    L.rows[i] = r
    return r
  end

  function L:Refresh()
    local n = visible()
    local total = #self.data
    layoutCols()
    local cols = self.columns
    self.offset = math.max(0, math.min(self.offset, total - n))
    for i = 1, math.max(n, #self.rows) do
      local r = self.rows[i] or (i <= n and makeRow(i))
      if r then
        local d = (i <= n) and self.data[i + self.offset] or nil
        if d then
          r.data = d
          r.icon:SetTexture(d.icon or ui.itemIcon(d.id))
          r.icon:SetShown(not d.header and d.icon ~= false and (d.icon or d.id) and true or false)
          local c = d.color or (opts.quality and d.id and ui.qualityColor(d.quality or ns.itemQuality and ns.itemQuality(d.id))) or C.text
          if d.bar and d.bar > 0 then
            r.bar:SetWidth(math.max(2, ((r:GetWidth() or 300) - 4) * math.min(1, d.bar)))
            ui.paint(r.bar, d.barColor or ui.tint(C.good, 0.55))
            r.bar:Show()
          else
            r.bar:Hide()
          end
          if d.header then r.stripe:Hide() else r.stripe:Show() end
          local edge = not d.header and (d.edge or (d.stale and C.warn)) or nil
          if edge then ui.paint(r.edge, edge); r.edge:Show() else r.edge:Hide() end
          local cells = cols and type(d.cells) == "table" and d.cells or nil
          placeRow(r, cells)
          r.left:SetTextColor(c[1], c[2], c[3])
          if cells then
            r.left:SetText((d.left or "") .. (d.status and ("  " .. d.status) or ""))
            r.right:SetText("")
            for j, col in ipairs(cols) do
              local fs = self.colX[j] and r.cells[j]
              if fs then
                local v = cells[col.key]
                local short = type(v) == "table" and v[2] or nil
                if type(v) == "table" then v = v[1] end
                fs:SetText(v or "")
                if short and (fs:GetStringWidth() or 0) > col.width + 0.5 then fs:SetText(short) end
              end
            end
          else
            r.left:SetText(d.left or "")
            r.right:SetText(d.right or "")
          end
          r:Show()
        else
          r.data = nil
          r:Hide()
        end
      end
    end
    self.empty:SetShown(total == 0)
    if total > n then
      local h = (self:GetHeight() or 0) - headH
      local th = math.max(16, h * n / total)
      thumb:SetHeight(th)
      thumb:ClearAllPoints()
      thumb:SetPoint("TOPRIGHT", 0, -headH - ((h - th) * self.offset / (total - n)))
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
  -- flash one row (a click that did nothing says so where you clicked); its tooltip is shown again
  function L:Flash(row)
    if not (row and row.flash) then return end
    row.flash:Show()
    row.flashAt = GetTime()
    local at = row.flashAt
    if C_Timer and C_Timer.After then C_Timer.After(1.2, function() if row.flashAt == at then row.flash:Hide() end end) end
    if row.IsMouseOver and row:IsMouseOver() and row:GetScript("OnEnter") then row:GetScript("OnEnter")(row) end
  end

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
  fill(s, C.panel)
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
  fill(p, C.track)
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

-- ── item quality colours ───────────────────────────────────────────────────
-- the game's own colours (not the palette): poor, common (the palette's text), uncommon, rare, epic, legendary
local QUALITY = { [0] = { 0.62, 0.62, 0.62 }, [1] = C.text, [2] = { 0.12, 1, 0 }, [3] = { 0, 0.44, 0.87 },
                  [4] = { 0.64, 0.21, 0.93 }, [5] = { 1, 0.5, 0 } }
function ui.qualityColor(q) return q and QUALITY[q] or nil end

-- ── search box ─────────────────────────────────────────────────────────────
function ui.search(parent, w, placeholder, onChange)
  local box = CreateFrame("Frame", nil, parent)
  box:SetSize(w or 150, 22)
  fill(box, C.input)
  border(box, C.line)
  local e = CreateFrame("EditBox", nil, box)
  e:SetPoint("TOPLEFT", 6, 0)
  e:SetPoint("BOTTOMRIGHT", -18, 0)
  e:SetAutoFocus(false)
  e:SetFontObject("GameFontHighlightSmall")
  e:SetMaxLetters(40)
  local ph = ui.text(box, "small", C.muted)
  ph:SetPoint("LEFT", 6, 0)
  ph:SetText(placeholder or "Search")
  local clear = CreateFrame("Button", nil, box)
  clear:SetSize(16, 16)
  clear:SetPoint("RIGHT", -2, 0)
  clear.label = ui.text(clear, "small", C.muted, "CENTER")
  clear.label:SetPoint("CENTER")
  clear.label:SetText("x")
  clear:SetScript("OnEnter", function(self)
    GameTooltip:SetOwner(self, "ANCHOR_TOP")
    GameTooltip:AddLine("Clear")
    GameTooltip:Show()
  end)
  clear:SetScript("OnLeave", function() GameTooltip:Hide() end)
  clear:Hide()
  local function changed()
    local t = e:GetText() or ""
    ph:SetShown(t == "")
    clear:SetShown(t ~= "")
    if onChange then onChange(t) end
  end
  e:SetScript("OnTextChanged", changed)
  e:SetScript("OnEscapePressed", function(self) self:ClearFocus() end)
  e:SetScript("OnEnterPressed", function(self) self:ClearFocus() end)
  clear:SetScript("OnClick", function() e:SetText(""); changed() end)
  function box:GetText() return e:GetText() or "" end
  function box:SetText(t) e:SetText(t or ""); ph:SetShown((t or "") == ""); clear:SetShown((t or "") ~= "") end
  box.edit, box.clear = e, clear
  return box
end

-- ── chip (toggle) ──────────────────────────────────────────────────────────
function ui.chip(parent, text, onClick)
  local b = CreateFrame("Button", nil, parent)
  b.bg = fill(b, C.panel)
  border(b, C.line)
  b.label = ui.text(b, "tiny", C.muted, "CENTER")
  b.label:SetPoint("CENTER")
  function b:SetText(t)
    if type(t) ~= "string" and type(t) ~= "number" then t = "" end     -- the client's SetText refuses anything else
    self.label:SetText(t)
    self:SetSize(math.max(34, (self.label:GetStringWidth() or 40) + 16), 20)
  end
  function b:SetOn(on)
    self.on = on and true or false
    ui.paint(self.bg, on and ui.tint(C.gold, 0.22) or C.panel)
    local c = on and C.gold or C.muted
    self.label:SetTextColor(c[1], c[2], c[3])
  end
  b:SetText(text)
  b:SetOn(false)
  b:SetScript("OnClick", function(self) if onClick then onClick(self) end end)
  b:SetScript("OnEnter", function(self)
    if self.tip then GameTooltip:SetOwner(self, "ANCHOR_TOP"); GameTooltip:AddLine(self.tip, 1, 1, 1, true); GameTooltip:Show() end
  end)
  b:SetScript("OnLeave", function() GameTooltip:Hide() end)
  return b
end

-- ── badge (status pill, clickable) ─────────────────────────────────────────
function ui.badge(parent)
  local b = CreateFrame("Button", nil, parent)
  b.bg = fill(b, C.panel)
  b.label = ui.text(b, "tiny", C.text, "CENTER")
  b.label:SetPoint("CENTER")
  b:SetHeight(18)
  function b:Set(text, color, tip)
    self.label:SetText(text or "")
    local c = color or C.text
    self.color = c
    self.label:SetTextColor(c[1], c[2], c[3])
    self:SetWidth(math.max(20, (self.label:GetStringWidth() or 30) + 14))
    self.tip = tip
    self:SetShown(text ~= nil and text ~= "")
  end
  b:SetScript("OnEnter", function(self)
    ui.paint(self.bg, C.btnHover)
    if self.tip then GameTooltip:SetOwner(self, "ANCHOR_BOTTOM"); GameTooltip:AddLine(self.tip, 1, 1, 1, true); GameTooltip:Show() end
  end)
  b:SetScript("OnLeave", function(self) ui.paint(self.bg, C.panel); GameTooltip:Hide() end)
  return b
end

-- ── checkbox ───────────────────────────────────────────────────────────────
function ui.check(parent, text, onToggle)
  local b = CreateFrame("Button", nil, parent)
  b:SetSize(260, 20)
  local box = CreateFrame("Frame", nil, b)
  box:SetSize(14, 14)
  box:SetPoint("LEFT", 0, 0)
  fill(box, C.input)
  border(box, C.line)
  b.tick = box:CreateTexture(nil, "ARTWORK")
  b.tick:SetPoint("TOPLEFT", 3, -3)
  b.tick:SetPoint("BOTTOMRIGHT", -3, 3)
  ui.paint(b.tick, C.gold)
  b.label = ui.text(b, "small", C.text)
  b.label:SetPoint("LEFT", box, "RIGHT", 8, 0)
  b.label:SetText(text)
  function b:SetChecked(on) self.checked = on and true or false; self.tick:SetShown(self.checked) end
  function b:GetChecked() return self.checked end
  b:SetScript("OnClick", function(self) self:SetChecked(not self.checked); if onToggle then onToggle(self.checked) end end)
  b:SetChecked(false)
  return b
end

-- ── slider ─────────────────────────────────────────────────────────────────
function ui.slider(parent, label, w, lo, hi, step, fmt, onChange)
  local f = CreateFrame("Frame", nil, parent)
  f:SetSize(w or 220, 34)
  f.label = ui.text(f, "small", C.text)
  f.label:SetPoint("TOPLEFT", 0, 0)
  f.value = ui.text(f, "small", C.text, "RIGHT")
  f.value:SetPoint("TOPRIGHT", 0, 0)
  local s = CreateFrame("Slider", nil, f)
  s:SetPoint("BOTTOMLEFT", 0, 2)
  s:SetPoint("BOTTOMRIGHT", 0, 2)
  s:SetHeight(12)
  s:SetOrientation("HORIZONTAL")
  s:SetMinMaxValues(lo, hi)
  s:SetValueStep(step)
  if s.SetObeyStepOnDrag then s:SetObeyStepOnDrag(true) end
  local track = s:CreateTexture(nil, "BACKGROUND")
  track:SetPoint("LEFT")
  track:SetPoint("RIGHT")
  track:SetHeight(4)
  ui.paint(track, C.track)
  local thumb = s:CreateTexture(nil, "OVERLAY")
  thumb:SetSize(10, 14)
  ui.paint(thumb, C.gold)
  s:SetThumbTexture(thumb)
  local function show(v) f.label:SetText(label); f.value:SetText(string.format(fmt or "%s", v)) end
  s:SetScript("OnValueChanged", function(_, v)
    v = math.floor(v / step + 0.5) * step
    show(v)
    if f.ready and onChange then onChange(v) end
  end)
  function f:SetValue(v) self.ready = false; s:SetValue(v); show(v); self.ready = true end
  function f:GetValue() return s:GetValue() end
  f.slider = s
  return f
end

-- ── menu ───────────────────────────────────────────────────────────────────
-- items: { { text, onClick, disabled = bool, checked = bool }, ... }; a nil text makes a divider
local menu, catcher
-- passive: opened beside another menu (Blizzard's): nothing covers the screen; a press outside closes it
function ui.menu(anchor, items, title, passive)
  if not menu then
    catcher = CreateFrame("Button", nil, UIParent)
    catcher:SetAllPoints(UIParent)
    catcher:SetFrameStrata("FULLSCREEN_DIALOG")
    catcher:RegisterForClicks("LeftButtonUp", "RightButtonUp")
    catcher:SetScript("OnClick", function() menu:Hide(); catcher:Hide() end)
    catcher:Hide()
    menu = CreateFrame("Frame", "GoldIntelMenu", UIParent)
    menu:SetFrameStrata("FULLSCREEN_DIALOG")
    menu:SetFrameLevel(50)
    fill(menu, C.header)
    border(menu, C.border)
    menu:EnableMouse(true)
    menu:SetClampedToScreen(true)          -- opened at the cursor near an edge: it stays on screen (GB-135)
    menu.rows = {}
    menu:SetScript("OnHide", function()
      if catcher then catcher:Hide() end
      pcall(menu.UnregisterEvent, menu, "GLOBAL_MOUSE_DOWN")
    end)
    menu:SetScript("OnEvent", function() if not menu:IsMouseOver() then menu:Hide() end end)
    ns.closeOnEscape(menu)
  end
  for _, r in ipairs(menu.rows) do r:Hide() end
  local y, w = -4, 160
  local all = {}
  if title then all[1] = { text = title, title = true } end
  for _, it in ipairs(items) do all[#all + 1] = it end
  for i, it in ipairs(all) do
    local r = menu.rows[i]
    if not r then
      r = CreateFrame("Button", nil, menu)
      r:SetHeight(20)
      r.hl = r:CreateTexture(nil, "HIGHLIGHT")
      r.hl:SetAllPoints()
      ui.paint(r.hl, C.hover)
      r.label = ui.text(r, "small", C.text)
      r.label:SetPoint("LEFT", 10, 0)
      menu.rows[i] = r
    end
    r:ClearAllPoints()
    r:SetPoint("TOPLEFT", 1, y)
    r:SetPoint("TOPRIGHT", -1, y)
    local c = it.title and C.muted or (it.disabled and C.dim) or C.text
    r.label:SetTextColor(c[1], c[2], c[3])
    r.label:SetText((it.checked and "* " or "") .. (it.text or ""))
    w = math.max(w, (r.label:GetStringWidth() or 100) + 30)
    r:SetScript("OnClick", ns.pressed(function()
      if it.title or it.disabled or not it.onClick then return end
      menu:Hide()
      it.onClick()
    end))
    r:Show()
    y = y - 20
  end
  menu:SetSize(w, -y + 4)
  menu:ClearAllPoints()
  local x, cy = GetCursorPosition and GetCursorPosition()
  if anchor then menu:SetPoint("TOPLEFT", anchor, "BOTTOMLEFT", 0, -2)
  else
    local sc = UIParent:GetEffectiveScale()
    menu:SetPoint("TOPLEFT", UIParent, "BOTTOMLEFT", (x or 0) / sc, (cy or 0) / sc)
  end
  local alone = not (passive and pcall(menu.RegisterEvent, menu, "GLOBAL_MOUSE_DOWN"))
  if not alone then catcher:Hide() else pcall(menu.UnregisterEvent, menu, "GLOBAL_MOUSE_DOWN"); catcher:Show() end
  menu:Show()
  menu.items = all
  return menu
end

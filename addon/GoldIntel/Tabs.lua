-- In-game tabs fed by the app's data file (P5-01; contract: docs/INGAME_TABS.md).
-- The app computes each tab's rows and writes them to GoldIntelData.ext[name] = { v, t, ... }
-- (core/goldintel/companion/ingame/<name>.py); a tab is one Lua file loaded after this one that calls
--   ns.tabs.register{ key, label, icon, order, ext = name, versions = { 1 }, build = fn(page, tab),
--                     refresh = fn(page, sec, tab), action = fn(page, sec, tab)? }
-- and builds its page from the shared widgets here:
--   tab.header (made for you)  "Data as of 14:05 · 23 min old · top 50 of 312", coloured by age
--   T.table(parent, opts)      sortable columns, scrolling, a filter box, row tooltips with the trust
--                              badge, empty / filtered-out text, per-row action buttons
--   T.rowTrust / T.badge       a row's trust fields (cf, fl, ag, vd) through the shared ns.trustBadge
-- States the framework handles for every tab: no data file, the app hasn't written this section yet,
-- a section version this addon doesn't read, a section the app failed to build, stale data.
-- Actions: kind "ah" (search, buy, post, cancel) runs only as its own button's press, through the
-- one-request-per-press gate (Press.lua); every other kind ("cart", "mark", "open") runs outside a press,
-- so an AH request from it is refused. Row clicks are never presses. Nothing here polls: pages refresh
-- through the window's debounced refresh (events and the 10 s fallback).
local _, ns = ...
local ui, C = ns.ui, ns.ui.C
local D = ns.data

local T = { registered = {}, order = {} }
ns.tabs = T

T.EXT_VERSIONS = { [1] = true }        -- GoldIntelData.ext.v this addon reads (datafile.EXT_VERSION)
T.WARN_AGE = 3600                      -- header turns amber
T.STALE_AGE = D.LIVE_MAX               -- 12 h: the stale banner ("Save now to load newer")
T.ACTION_KINDS = { ah = true, cart = true, mark = true, open = true }
T.THROTTLE = 0.05                      -- s between table reflows while a window is resized

local function plain(s) return string.lower((tostring(s or ""):gsub("|c%x%x%x%x%x%x%x%x", ""):gsub("|r", ""))) end
T.plain = plain

-- ── the section in the data file ───────────────────────────────────────────
-- sec, state, message. state: "ok" | "nofile" | "missing" | "version" | "error"
function T.section(name, versions)
  if not D.ok() then return nil, "nofile", "No data from the app yet: let the app run, then Save now (/reload)." end
  local ext = GoldIntelData.ext
  if type(ext) ~= "table" then return nil, "missing", "The app hasn't written this page's data yet: update the app, then Save now." end
  if not T.EXT_VERSIONS[ext.v] then
    return nil, "version", "The app's in-game data is a newer format (" .. tostring(ext.v) .. "): update the addon."
  end
  local sec = ext[name]
  if type(sec) ~= "table" then return nil, "missing", "The app hasn't written this page's data yet: update the app, then Save now." end
  if sec.err then
    return sec, "error", "The app couldn't build this page's data (" .. tostring(sec.err) .. "). The app's log has the details."
  end
  if versions and not versions[sec.v] then
    local newer = type(sec.v) == "number" and type(versions.max) == "number" and sec.v > versions.max
    return nil, "version", newer and "The app writes a newer version of this page (" .. tostring(sec.v) .. "): update the addon."
      or ("This page's data is version " .. tostring(sec.v) .. ", which this addon doesn't read: update the app and the addon.")
  end
  return sec, "ok"
end

-- a section's t (the computer's clock when the app built it) on the realm's clock: the clock-skew
-- correction the core ages use (D.fileTime, GB-149), so every tab agrees with Home (TAB-GAMEB-001)
function T.secTime(sec)
  if type(sec) ~= "table" or not tonumber(sec.t) then return nil end
  return D.fileTime(tonumber(sec.t))
end
-- seconds since the app built the section (its own t: a quick write of the cart keeps the file's t new)
function T.age(sec)
  local t = T.secTime(sec)
  if not t then return nil end
  return math.max(0, ns.now() - t)
end

-- rows (and the total before the app's cap) of a section, per house when it has houses
function T.rows(sec, kind)
  if type(sec) ~= "table" then return {}, 0 end
  local src = sec
  if type(sec.houses) == "table" then src = sec.houses[kind or D.currentKind()] or {} end
  local rows = type(src.rows) == "table" and src.rows or {}
  return rows, tonumber(src.total) or #rows
end

-- ── trust (the shared badge: ns.trustBadge in Data.lua) ────────────────────
-- A row's trust fields as the app writes them (companion/trustexport.row_fields): cf (percent),
-- fl (basis + flag letters), ag (minutes old when the section was built), vd ("?" caution, "!" don't).
local VERDICT = { [""] = "ok", ["?"] = "caution", ["!"] = "no" }
function T.rowTrust(row, sec)
  if type(row) ~= "table" or row.cf == nil then return nil end
  local basis, flags, listings = D.parseCode(row.fl)
  local ag = tonumber(row.ag)
  local age = ag and (ag * 60 + (T.age(sec) or 0)) or T.age(sec)
  return { conf = (tonumber(row.cf) or 0) / 100, age = age, basis = basis, flags = flags, listings = listings,
           vd = VERDICT[row.vd or ""] or "caution" }
end
function T.badge(row, sec)
  local text, plainText = ns.trustBadge(T.rowTrust(row, sec))
  return text, plainText
end
-- Is a row's data past the 12 h a scan stays current, now? A row that knows how to tell (staleOf: the board's view
-- rows, aged from the data file) asks it; else the app's own mark (st = 1), else the row's age (ag plus the section's
-- age), both at draw time. A stale row keeps its numbers and its word but never looks live: an amber edge, and its
-- badge says "stale" with a colour capped at amber.
function T.rowStale(row, sec)
  if type(row) ~= "table" then return false end
  if type(row.staleOf) == "function" then return row.staleOf(row) and true or false end
  if row.st == 1 then return true end
  local t = T.rowTrust(row, sec)
  return (t and t.age and t.age > T.STALE_AGE) and true or false
end
-- the trust cell when the whole badge doesn't fit: the dashboard's word ("High", "Med", "Low") in the badge's colour
-- (capped at amber when stale; the amber left edge marks the row stale); the whole badge stays in the row tooltip
function T.badgeShort(row, sec)
  local t = T.rowTrust(row, sec)
  if not t then return nil end
  local _, _, col = ns.trustBadge(t)
  local _, text = ui.confChip(t.conf, t.age, T.rowStale(row, sec), true)
  return (col or "") .. text .. "|r"
end
local FLAG_WORD = { thin = "few listings", lone_high = "one high listing", stale = "old data", provisional = "provisional",
                    falling = "falling market", diverging = "far from its median", short_depth = "little stock",
                    not_listed = "not listed now", no_price = "no price", over_max = "over your max" }
-- tooltip lines for a trust table: { { "Confidence", badge }, { "Caution", "few listings, ..." } }
function T.trustLines(t)
  if not t then return {} end
  local out = { { "Confidence", (ns.trustBadge(t)) } }
  local words = {}
  for k in pairs(t.flags or {}) do words[#words + 1] = FLAG_WORD[k] or k end
  table.sort(words)
  if t.listings and t.flags and t.flags.thin then words[#words + 1] = t.listings .. " listing(s)" end
  if #words > 0 then out[#out + 1] = { "Caution", table.concat(words, ", ") } end
  if t.vd == "no" then out[#out + 1] = { "Verdict", "don't buy to resell" } elseif t.vd == "caution" then out[#out + 1] = { "Verdict", "careful" } end
  return out
end

-- ── header: data as of / N min old ─────────────────────────────────────────
local function clock(t)
  local fn = type(date) == "function" and date or (os and os.date)
  if not fn or not t then return nil end
  local ok, s = pcall(fn, "%H:%M", t)
  return ok and s or nil
end
-- "23 min", "13 h", "2 days"
function T.old(sec) return (string.gsub(ns.ago(sec), " ago$", "")) end
-- text, colour, stale? for a section's age
function T.ageText(sec, staleAfter)
  local age = T.age(sec)
  if not age then return "No data yet", C.warn, true end
  local at = clock(sec.t)
  local text = (at and ("Data as of " .. at .. " · ") or "Data ") .. (age < 90 and "just now" or (T.old(age) .. " old"))
  local stale = age > (staleAfter or T.STALE_AGE)
  return text, (stale or age > T.WARN_AGE) and C.warn or C.muted, stale
end
-- ── text that fits ─────────────────────────────────────────────────────────
-- Does a font string's text run past `w`? (the unbounded width when the client has it; UNVERIFIED in the
-- 1.60.1 client which of the two it has: C-UI-1)
local function overflow(fs, w)
  local sw
  if fs.GetUnboundedStringWidth then sw = fs:GetUnboundedStringWidth() end
  if type(sw) ~= "number" then sw = fs:GetStringWidth() end
  return type(sw) == "number" and type(w) == "number" and sw > w + 0.5
end
T.overflow = overflow
T.SEP = " · "
-- Set `text` on `fs`, dropping whole " · " parts from the end until it fits `w` (default: the string's
-- own width): "38 active, 8 undercut · would pay 5g 48s · ..." never cuts a money value in half. A part
-- that still doesn't fit alone is cut by the client with "...". fs.full holds the whole text and fs.cut
-- says whether anything was left out (the hover shows it).
function T.fitText(fs, text, w)
  text = tostring(text or "")
  fs.full, fs.cut = text, false
  fs:SetText(text)
  w = w or fs:GetWidth()
  if type(w) ~= "number" or w <= 1 or not overflow(fs, w) then return text end
  fs.cut = true
  local parts, start = {}, 1
  while true do
    local a, b = string.find(text, T.SEP, start, true)
    if not a then parts[#parts + 1] = string.sub(text, start); break end
    parts[#parts + 1] = string.sub(text, start, a - 1)
    start = b + 1
  end
  for k = #parts - 1, 1, -1 do
    local t = table.concat(parts, T.SEP, 1, k) .. " ..."
    fs:SetText(t)
    if not overflow(fs, w) then return t end
  end
  fs:SetText(parts[1])
  return parts[1]
end

-- A one-line text that fits its width (T.fitText) and shows the whole text on hover when it had to be
-- shortened. Same calls as a font string for the page code: SetText, GetText (the whole text), SetTextColor.
function T.fitLine(parent, size, color, justify)
  local f = CreateFrame("Frame", nil, parent)
  f:SetHeight(14)
  f.text = ui.text(f, size or "tiny", color or C.muted, justify)
  f.text:SetPoint("LEFT")
  f.text:SetPoint("RIGHT")
  f.text:SetWordWrap(false)
  f.full = ""
  function f:SetText(t) self.full = tostring(t or ""); T.fitText(self.text, self.full, self:GetWidth()) end
  function f:GetText() return self.full end
  function f:IsCut() return self.text.cut end
  function f:SetTextColor(...) self.text:SetTextColor(...) end
  function f:SetWordWrap() end
  f:EnableMouse(true)
  f:SetScript("OnEnter", function(self)
    if not self.text.cut then return end
    GameTooltip:SetOwner(self, "ANCHOR_BOTTOM")
    GameTooltip:AddLine(self.full, 1, 1, 1, true)
    GameTooltip:Show()
  end)
  f:SetScript("OnLeave", function() GameTooltip:Hide() end)
  f:SetScript("OnSizeChanged", function(self) T.fitText(self.text, self.full, self:GetWidth()) end)
  return f
end

function T.header(parent)
  local h = CreateFrame("Frame", nil, parent)
  h:SetHeight(18)
  h.text = ui.text(h, "tiny", C.muted)
  h.text:SetPoint("LEFT")
  h.text:SetPoint("RIGHT")
  h.text:SetWordWrap(false)
  h.banner = ui.text(parent, "small", C.warn)
  h.banner:SetPoint("TOPLEFT", h, "BOTTOMLEFT", 0, -2)
  h.banner:SetPoint("RIGHT", h, "RIGHT")
  h.banner:SetWordWrap(false)
  h.banner:Hide()
  -- shortened to fit (whole " · " parts dropped from the end), the whole line on hover
  h:EnableMouse(true)
  h:SetScript("OnEnter", function(self)
    if not (self.text.cut or (self.stale and overflow(self.banner, self:GetWidth()))) then return end
    GameTooltip:SetOwner(self, "ANCHOR_BOTTOM")
    GameTooltip:AddLine(self.plain or "", 1, 1, 1, true)
    if self.stale then GameTooltip:AddLine(self.banner:GetText() or "", C.warn[1], C.warn[2], C.warn[3], true) end
    GameTooltip:Show()
  end)
  h:SetScript("OnLeave", function() GameTooltip:Hide() end)
  h:SetScript("OnSizeChanged", function(self) if self.plain then T.fitText(self.text, self.plain, self:GetWidth()) end end)
  -- sec, shown rows, total rows, extra text
  function h:Set(sec, shown, total, extra, staleAfter)
    local text, col, stale = T.ageText(sec, staleAfter)
    if total and shown and total > shown then text = text .. " · top " .. shown .. " of " .. total end
    if sec and sec.warn then text = text .. " · " .. tostring(sec.warn) end
    if D.ok() then text = text .. D.unverifiedNote(D.currentKind()) end    -- a Blizzard house not matched to yours
    if extra and extra ~= "" then text = text .. " · " .. extra end
    T.fitText(self.text, text, self:GetWidth())
    ui.textColor(self.text, col)
    self.stale = stale and sec ~= nil
    self.banner:SetShown(self.stale)
    -- the dashboard's wording ("Stale · 3 d old"); the rows stay visible, each with the amber edge
    if self.stale then self.banner:SetText("Stale · " .. ui.ageWords(T.age(sec)) .. ": let the app update, then Save now (/reload).") end
    self.plain = text
  end
  return h
end

-- ── table ──────────────────────────────────────────────────────────────────
-- opts:
--   columns  { { key, label, width (nil: the flexible one, takes the rest), align, text = fn(row, sec),
--                value = fn(row) (sort), color = fn(row) -> {r,g,b}, noSort, tip (header hover),
--                min (narrowest width before the column is dropped; default its width, 90 for the flexible one),
--                prio (which columns stay when the table is narrow: higher stays longer; default 100 - position),
--                keep (never dropped), short = fn(row, sec) (a shorter text when the full one doesn't fit,
--                e.g. 13.4g for money), draw = fn(row, sec) -> text, short (what the cell shows instead of
--                its value: a profit with its sign and colour) } ... }; text defaults to row[key]
--   rowH, empty (text when there are no rows), filter (false: no filter box), placeholder
--   item     fn(row) -> item id for the icon, item tooltip and quality colour (default row.item)
--   trust    true: the trust lines in the tooltip (default true)
--   tooltip  fn(row, sec) -> lines: "text" or { left, right }
--   actions  { { label, kind = "ah"|"cart"|"mark"|"open", run = fn(row, tbl), enabled = fn(row) -> bool,
--                width, tip } ... }  at most 2 per row. A button shows only on the rows where it is enabled
--                (no column of greyed-out buttons), and room is kept only for the buttons some visible row shows.
--   oneAction  true: the actions share one slot, the row shows the first one enabled for it (e.g. Cancel on the
--                one row it applies to, Check on the others)
--   onClick  fn(row, mouse) (not a press: never an AH request); sortId: remembered sort ("tab:Key")
--   sort     default { key, desc }
-- Layout (T.layoutColumns): every cell and its header label share one geometry (left edge + width); no
-- cell wraps; a value that doesn't fit is cut with "..." by the client (money first tries its short form)
-- and the whole value is in the row's tooltip, as are the columns dropped when the table is narrow.
T.GAP, T.FLEX_MIN, T.FLEX_PREF = 6, 90, 170
local function sortVal(col, r)
  if col.value then return col.value(r) end
  local v = r[col.key]
  if type(v) == "string" then return plain(v) end
  return v
end
local function cellText(col, r, sec)
  local v
  if col.text then v = col.text(r, sec) else v = r[col.key] end
  if v == nil then return "" end
  return tostring(v)
end
T.cellText = cellText

local function colMin(c) return c.min or c.width or T.FLEX_MIN end
-- Where each column goes in `avail` px: { x = {}, w = {} (shown columns), shown = { [i] = bool },
-- dropped = { i, ... }, right = right edge }. The flexible column (width nil) is never dropped; the others
-- drop lowest prio first (ties: the later column) until the rest fit at their min widths. Spare room goes
-- to the flexible column up to T.FLEX_PREF, then the fixed columns up to their widths, then the flexible one.
function T.layoutColumns(cols, avail)
  avail = math.floor(math.max(0, tonumber(avail) or 0))
  local shown, flex = {}, nil
  for i, c in ipairs(cols) do
    shown[i] = true
    if c.width == nil and not flex then flex = i end
  end
  local function need()
    local sum, k = 0, 0
    for i, c in ipairs(cols) do if shown[i] then sum = sum + colMin(c); k = k + 1 end end
    return sum + math.max(0, k - 1) * T.GAP, k
  end
  while need() > avail do
    local drop, dp
    for i, c in ipairs(cols) do
      if shown[i] and i ~= flex and not c.keep then
        local p = c.prio or (100 - i)
        if not drop or p <= dp then drop, dp = i, p end
      end
    end
    if not drop then break end
    shown[drop] = false
  end
  local w = {}
  for i, c in ipairs(cols) do if shown[i] then w[i] = colMin(c) end end
  local total, k = need()
  local extra = avail - total
  if extra < 0 then                                  -- even the kept columns don't fit: squeeze them all
    local gaps = math.max(0, k - 1) * T.GAP
    local f = math.max(0, avail - gaps) / math.max(1, total - gaps)
    for i in pairs(w) do w[i] = math.max(8, math.floor(w[i] * f)) end
    extra = 0
  end
  local function grow(i, upto)
    local add = math.max(0, math.min(extra, upto - w[i]))
    w[i] = w[i] + add
    extra = extra - add
  end
  if flex then grow(flex, cols[flex].pref or T.FLEX_PREF) end
  for i, c in ipairs(cols) do if shown[i] and i ~= flex then grow(i, c.width or w[i]) end end
  if flex then w[flex] = w[flex] + extra end
  local out, x = { x = {}, w = {}, shown = shown, dropped = {} }, 0
  for i = 1, #cols do
    if shown[i] then out.x[i], out.w[i] = x, w[i]; x = x + w[i] + T.GAP else out.dropped[#out.dropped + 1] = i end
  end
  out.right = math.max(0, x - T.GAP)
  return out
end

-- "13.4g", "-61s", "45c": money in at most ~6 characters, for a cell too narrow for "13g 40s 23c"
-- (rounded to the unit shown; plain: no colour codes)
function T.moneyShort(c, plainText)
  c = tonumber(c)
  if not c then return "" end
  c = math.floor(c + 0.5)
  local sign = c < 0 and "-" or ""
  c = math.abs(c)
  if c >= 9950 then
    local g = c / 10000
    local t = g >= 100 and tostring(math.floor(g + 0.5)) or (string.gsub(string.format("%.1f", g), "%.0$", ""))
    return plainText and (sign .. t .. "g") or (sign .. D.COIN.g .. t .. "g|r")      -- the game's coin colours (Data.lua)
  elseif c >= 100 then
    local s = math.floor(c / 100 + 0.5)
    return plainText and (sign .. s .. "s") or (sign .. D.COIN.s .. s .. "s|r")
  end
  return plainText and (sign .. c .. "c") or (sign .. D.COIN.c .. c .. "c|r")
end

function T.table(parent, opts)
  opts = opts or {}
  local owner = parent
  while owner and not owner.tables do owner = owner.GetParent and owner:GetParent() or nil end
  for _, a in ipairs(opts.actions or {}) do
    if not T.ACTION_KINDS[a.kind] then error("Gold Intel: table action '" .. tostring(a.label) .. "' needs kind ah, cart, mark or open", 2) end
    if type(a.run) ~= "function" then error("Gold Intel: table action '" .. tostring(a.label) .. "' needs run", 2) end
  end
  if #(opts.actions or {}) > 2 then error("Gold Intel: at most 2 actions per row (put more in the tooltip or the action bar)", 2) end
  local rowH = opts.rowH or ui.ROW_H or 22         -- one row height across the window (Style.lua ui.ROW_H)
  local cols = opts.columns or {}
  local acts = opts.actions or {}
  local tb = CreateFrame("Frame", nil, parent)
  tb.cols, tb.opts, tb.rows, tb.view, tb.offset, tb.filterText = cols, opts, {}, {}, 0, ""
  local y = 0
  if opts.filter ~= false then
    tb.filter = ui.search(tb, 150, opts.placeholder or "Filter", function(t)
      if (t or "") ~= tb.filterText then tb.offset = 0 end        -- a new filter starts at the top
      tb.filterText = t or ""; tb.dirty = true; tb:Refresh()
    end)
    tb.filter:SetPoint("TOPLEFT", 0, 0)
    tb.count = ui.text(tb, "tiny", C.muted)
    tb.count:SetPoint("LEFT", tb.filter, "RIGHT", 8, 0)
    tb.count:SetWordWrap(false)
    y = -26
  end
  -- sorting: remembered per table (Shell settings), else opts.sort
  local function sortState()
    local u = ns.shell.settings().sort
    local s = opts.sortId and u[opts.sortId]
    if type(s) == "table" then return s end
    return opts.sort or {}
  end
  function tb:SortBy(key, desc)
    local s = { key = key, desc = desc }
    if desc == nil then
      local cur = sortState()
      if cur.key == key then s.desc = not cur.desc
      else
        -- a new column: text A->Z first, numbers high first (GB-156)
        local col, v
        for _, c in ipairs(cols) do if c.key == key then col = c end end
        for _, d in ipairs(col and self.rows or {}) do v = sortVal(col, d); if v ~= nil then break end end
        s.desc = v ~= nil and type(v) ~= "string"
      end
    end
    if opts.sortId then ns.shell.settings().sort[opts.sortId] = s else opts.sort = s end
    self.dirty = true
    self:Refresh()
  end
  -- the item icon's room at the left of every row and of the header
  local lead = (opts.item ~= false) and rowH or 4
  -- header row
  tb.head = CreateFrame("Frame", nil, tb)
  tb.head:SetPoint("TOPLEFT", 0, y)
  tb.head:SetPoint("TOPRIGHT", 0, y)
  tb.head:SetHeight(18)
  tb.headCells = {}
  for i, c in ipairs(cols) do
    local b = CreateFrame("Button", nil, tb.head)
    b:SetHeight(18)
    b.label = ui.text(b, "tiny", C.muted, c.align or "LEFT")
    b.label:SetAllPoints()
    b.label:SetWordWrap(false)
    b.label:SetText(c.label or c.key or "")
    b:SetScript("OnClick", function() if not c.noSort then tb:SortBy(c.key) end end)
    b:SetScript("OnEnter", function(self)
      local cut = overflow(self.label, self:GetWidth())
      if not cut and not c.tip then return end
      GameTooltip:SetOwner(self, "ANCHOR_TOP")
      GameTooltip:AddLine(c.label or c.key or "")
      if c.tip then GameTooltip:AddLine(c.tip, 1, 1, 1, true) end
      GameTooltip:Show()
    end)
    b:SetScript("OnLeave", function() GameTooltip:Hide() end)
    tb.headCells[i] = b
  end
  -- body
  tb.body = CreateFrame("Frame", nil, tb)
  tb.body:SetPoint("TOPLEFT", 0, y - 20)
  tb.body:SetPoint("BOTTOMRIGHT")
  tb.empty = ui.text(tb.body, "small", C.muted, "CENTER")
  tb.empty:SetPoint("TOP", 0, -24)
  tb.empty:SetPoint("LEFT", 12, 0)
  tb.empty:SetPoint("RIGHT", -12, 0)
  tb.thumb = tb.body:CreateTexture(nil, "OVERLAY")
  ui.paint(tb.thumb, C.thumb)
  tb.thumb:SetWidth(3)
  tb.lines = {}

  local function visible() return math.max(1, math.floor((tb.body:GetHeight() or rowH) / rowH)) end
  tb.visible = visible

  local function rowItem(d) if opts.item then return opts.item(d) end; return d.item end
  local function enabledFor(a, d) return not a.enabled or (a.enabled(d) and true or false) end

  -- one cell / header label at its column's place
  local function placeCell(region, parentRow, j)
    local L = tb.colLayout
    region:ClearAllPoints()
    if L and L.shown[j] then
      region:SetPoint("LEFT", parentRow, "LEFT", lead + L.x[j], 0)
      region:SetWidth(L.w[j])
      region:Show()
    else
      region:Hide()
    end
  end
  -- the action buttons of a row: each in its own slot from the right (or all in one slot)
  local function placeButtons(r)
    for j, b in ipairs(r.buttons) do
      b:ClearAllPoints()
      b:SetPoint("RIGHT", r, "RIGHT", -2 - ((tb.slots and tb.slots[j]) or 0), 0)
    end
  end

  -- (re)compute the columns for the table's width and the action buttons in use; cheap, and only
  -- re-anchors anything when the result changes
  function tb:Layout(used)
    used = used or self.used or {}
    local slots, area = {}, 0
    if opts.oneAction then
      for j, a in ipairs(acts) do if used[j] then area = math.max(area, a.width or 46) end end
      for j in ipairs(acts) do slots[j] = 0 end
    else
      for j = #acts, 1, -1 do
        slots[j] = area
        if used[j] then area = area + (acts[j].width or 46) + 4 end
      end
      if area > 0 then area = area - 4 end
    end
    if area > 0 then area = area + 6 end
    local width = math.floor((self:GetWidth() or 0) + 0.5)
    local sig = width .. "|" .. area
    for j in ipairs(acts) do sig = sig .. (used[j] and "1" or "0") end
    if sig == self.layoutSig then return false end
    self.layoutSig, self.used, self.slots, self.actArea = sig, used, slots, area
    -- a line is 6 px narrower than the table (the scroll thumb); 4 px of air before the buttons / the edge
    self.colLayout = T.layoutColumns(cols, width - 6 - lead - area - 4)
    for i, b in ipairs(self.headCells) do placeCell(b, self.head, i) end
    for _, r in ipairs(self.lines) do
      for j, fs in ipairs(r.cells) do placeCell(fs, r, j) end
      placeButtons(r)
    end
    return true
  end

  local function showTip(self)
    local d = self.data
    if not d then return end
    local id = rowItem(d)
    local lines = {}
    -- the values this row couldn't show whole: cut off, or in a column dropped at this width
    local L = tb.colLayout
    for j, c in ipairs(cols) do
      local full = self.full and self.full[j]
      local dropped = L and not L.shown[j]
      if (full or dropped) and not (j == 1 and id) then
        local t = full or cellText(c, d, tb.sec)
        if t ~= "" then lines[#lines + 1] = { c.label ~= "" and c.label or c.key, t } end
      end
    end
    if opts.trust ~= false then for _, l in ipairs(T.trustLines(T.rowTrust(d, tb.sec))) do lines[#lines + 1] = l end end
    if opts.tooltip then
      local ok, extra = pcall(opts.tooltip, d, tb.sec)
      if ok and type(extra) == "table" then for _, l in ipairs(extra) do lines[#lines + 1] = l end end
    end
    -- the item's own game tooltip (variant link when the row has one) with Gold Intel's price lines,
    -- then this row's lines (Tooltip.lua ns.itemTip)
    local link = opts.link and opts.link(d) or d.link
    ns.itemTip(self, { id = id, link = type(link) == "string" and link or nil,
                       title = cellText(cols[1] or { key = "n" }, d, tb.sec), lines = lines, hint = opts.hint })
    tb.tipLines = lines
  end
  tb.showTip = showTip

  local function runAction(a, line)
    local d = line.data
    if not d then return end
    if a.enabled and not a.enabled(d) then return end
    local ok, err = pcall(a.run, d, tb)
    if not ok then ns.logError("tab action " .. tostring(a.label), err) end
    if ns.shell.refreshSoon then ns.shell.refreshSoon() end
  end

  local function makeLine(i)
    local r = CreateFrame("Button", nil, tb.body)
    r:RegisterForClicks("LeftButtonUp", "RightButtonUp")
    r:SetHeight(rowH)
    r:SetPoint("TOPLEFT", 0, -(i - 1) * rowH)
    r:SetPoint("TOPRIGHT", -6, -(i - 1) * rowH)
    r.stripe = r:CreateTexture(nil, "BACKGROUND")
    r.stripe:SetAllPoints()
    ui.paint(r.stripe, (i % 2 == 0) and C.stripe or C.clear)
    r.hl = r:CreateTexture(nil, "HIGHLIGHT")
    r.hl:SetAllPoints()
    ui.paint(r.hl, C.hover)
    r.edge = r:CreateTexture(nil, "ARTWORK")           -- stale data: an amber edge on the left (T.rowStale)
    r.edge:SetPoint("TOPLEFT", 0, 0)
    r.edge:SetPoint("BOTTOMLEFT", 0, 0)
    r.edge:SetWidth(2)
    ui.paint(r.edge, C.warn)
    r.edge:Hide()
    if opts.item ~= false then
      r.icon = r:CreateTexture(nil, "ARTWORK")
      r.icon:SetSize(rowH - 6, rowH - 6)
      r.icon:SetPoint("LEFT", 3, 0)
      r.icon:SetTexCoord(0.08, 0.92, 0.08, 0.92)
    end
    r.cells, r.full = {}, {}
    for j, c in ipairs(cols) do
      local fs = ui.text(r, "small", C.text, c.align or "LEFT")
      fs:SetWordWrap(false)
      if fs.SetMaxLines then fs:SetMaxLines(1) end
      placeCell(fs, r, j)
      r.cells[j] = fs
    end
    r.buttons = {}
    for j, a in ipairs(acts) do
      local b = ui.button(r, a.label, a.width or 46, rowH - 4, a.kind == "ah" and "primary" or nil)
      if a.tip then b:SetTip(a.label, a.tip) end
      -- an AH action is its own press (one request, Press.lua); anything else is not a press at all
      local handler = function() runAction(a, r) end
      if a.kind == "ah" then handler = ns.pressed(handler) end
      b:SetScript("OnClick", handler)
      b.action = a
      r.buttons[j] = b
    end
    placeButtons(r)
    -- a row click opens / selects (never an AH request: not a press)
    r:SetScript("OnClick", function(self, mouse) if self.data and opts.onClick then opts.onClick(self.data, mouse) end end)
    r:SetScript("OnEnter", showTip)
    r:SetScript("OnLeave", function() ns.itemTipHide() end)
    tb.lines[i] = r
    return r
  end

  -- filter + sort the source rows into tb.view
  function tb:Rebuild()
    local f = plain(self.filterText)
    local out = {}
    for _, d in ipairs(self.rows) do
      local keep = true
      if f ~= "" then
        local hay = {}
        for _, c in ipairs(cols) do hay[#hay + 1] = plain(cellText(c, d, self.sec)) end
        local id = rowItem(d)
        if id and ns.itemName then hay[#hay + 1] = plain(ns.itemName(id)) end
        keep = string.find(table.concat(hay, " "), f, 1, true) ~= nil
      end
      if keep then out[#out + 1] = d end
    end
    local s = sortState()
    local col
    for _, c in ipairs(cols) do if c.key == s.key then col = c end end
    if col then
      local desc = s.desc
      local keyed = {}
      for i, d in ipairs(out) do keyed[i] = { v = sortVal(col, d), i = i, d = d } end
      table.sort(keyed, function(a, b)
        local x, y = a.v, b.v
        if x == nil and y == nil then return a.i < b.i end
        if x == nil then return false end            -- blanks last either way
        if y == nil then return true end
        if type(x) ~= type(y) then x, y = tostring(x), tostring(y) end
        if x == y then return a.i < b.i end
        if desc then return x > y end
        return x < y
      end)
      for i, k in ipairs(keyed) do out[i] = k.d end
    end
    self.view = out
    self.sorted = col and s or nil
    self.dirty = false
  end

  -- a cell's text; a value too wide for its column tries the column's short form (money: 13.4g), and
  -- either way the whole value goes to the row tooltip
  -- A column's draw(row, sec) -> text, short text is what the cell shows instead of its value when it
  -- returns one: profit and return columns draw the value with its sign in the profit / loss colour
  -- (ui.signed). The value itself (text: sorting, the filter, Snapshot) stays the plain number.
  local function fillCell(r, j, c, d, sec, w)
    local fs = r.cells[j]
    local text = cellText(c, d, sec)
    local drawn, dshort
    if c.draw and text ~= "" then drawn, dshort = c.draw(d, sec) end
    fs:SetText(drawn or text)
    r.full[j] = nil
    if text ~= "" and overflow(fs, w) then
      r.full[j] = drawn or text
      local s = dshort
      if not s and not drawn and c.short then s = c.short(d, sec) end
      if s and s ~= "" then fs:SetText(s) end
    end
  end

  function tb:Refresh()
    if self.dirty then self:Rebuild() end
    local n = visible()
    local total = #self.view
    self.offset = math.max(0, math.min(self.offset, total - n))
    -- which buttons each visible row shows: the enabled ones (oneAction: the first enabled one)
    local used, picks = {}, {}
    for i = 1, n do
      local d = self.view[i + self.offset]
      if d then
        local p = {}
        for j, a in ipairs(acts) do
          if enabledFor(a, d) then
            if not (opts.oneAction and next(p)) then p[j] = true; used[j] = true end
          end
        end
        picks[i] = p
      end
    end
    self:Layout(used)
    local L = self.colLayout
    for i = 1, math.max(n, #self.lines) do
      local r = self.lines[i] or (i <= n and makeLine(i))
      if r then
        local d = (i <= n) and self.view[i + self.offset] or nil
        r.data = d
        if d then
          local id = rowItem(d)
          if r.icon then
            r.icon:SetTexture(ui.itemIcon(id))
            r.icon:SetShown(id ~= nil)
          end
          r.stale = T.rowStale(d, self.sec)
          r.edge:SetShown(r.stale)
          for j, c in ipairs(cols) do
            if L.shown[j] then
              fillCell(r, j, c, d, self.sec, L.w[j])
              local col = (c.color and c.color(d)) or (j == 1 and id and ui.qualityColor(ns.itemQuality and ns.itemQuality(id))) or C.text
              ui.textColor(r.cells[j], col)
            else
              r.full[j] = nil
            end
          end
          for j, b in ipairs(r.buttons) do
            b:SetEnabled(enabledFor(b.action, d))
            b:SetShown(picks[i] and picks[i][j] or false)
          end
          r:Show()
        else
          r:Hide()
        end
      end
    end
    for i, c in ipairs(cols) do
      local arrow = (self.sorted and self.sorted.key == c.key) and (self.sorted.desc and " v" or " ^") or ""
      self.headCells[i].label:SetText((c.label or c.key or "") .. arrow)
    end
    local filtered = #self.rows > 0 and total == 0
    self.empty:SetText(filtered and "Nothing matches the filter." or (opts.empty or "Nothing here yet."))
    self.empty:SetShown(total == 0)
    if self.count then self.count:SetText(total < #self.rows and (total .. " of " .. #self.rows) or "") end
    if total > n then
      local h = self.body:GetHeight() or 0
      local th = math.max(16, h * n / total)
      self.thumb:SetHeight(th)
      self.thumb:ClearAllPoints()
      self.thumb:SetPoint("TOPRIGHT", 0, -((h - th) * self.offset / (total - n)))
      self.thumb:Show()
    else
      self.thumb:Hide()
    end
  end
  -- resizing: one refresh per THROTTLE s while the window is dragged (rows to show, column widths)
  tb.refreshSoon = ns.coalesce(function() tb:Refresh() end, T.THROTTLE)

  -- rows: the section's rows (not copied); sec: the section (ages, trust)
  -- New rows keep the scroll position (GB-045/GB-130: a live update, a minute's tick or a refresh rebuilds the
  -- rows table; the list mustn't jump back to the top under the cursor). Refresh clamps it to the new length;
  -- tb:ResetScroll() (or SetRows(rows, sec, true)) goes back to the top when the content is a different list.
  function tb:SetRows(rows, sec, reset)
    local same = rows == self.rows and sec == self.sec
    self.rows, self.sec = rows or {}, sec
    if not same then self.dirty = true end
    if reset then self.offset = 0 end
    self:Refresh()
  end
  function tb:ResetScroll() self.offset = 0; self:Refresh() end
  function tb:Scroll(delta)
    self.offset = math.max(0, self.offset - delta * 3)
    self:Refresh()
  end
  -- what the table shows, for tests: { header = {...}, rows = { { cells... } }, shown, total, empty,
  -- columns (the labels of the columns shown at the table's current width) }
  function tb:Snapshot()
    if self.dirty then self:Rebuild() end
    local snap = { header = {}, rows = {}, total = #self.rows, shown = #self.view, actions = {}, columns = {} }
    for i, c in ipairs(cols) do
      snap.header[i] = c.label or c.key
      if not self.colLayout or self.colLayout.shown[i] then snap.columns[#snap.columns + 1] = c.label or c.key end
    end
    snap.stale = {}
    for i, d in ipairs(self.view) do
      local cells = {}
      for j, c in ipairs(cols) do cells[j] = cellText(c, d, self.sec) end
      snap.rows[i] = cells
      snap.stale[i] = T.rowStale(d, self.sec)
    end
    for i, a in ipairs(acts) do snap.actions[i] = a.label end
    snap.empty = self.empty:IsShown() and self.empty:GetText() or nil
    return snap
  end
  tb.body:EnableMouseWheel(true)
  tb.body:SetScript("OnMouseWheel", function(_, delta) tb:Scroll(delta) end)
  tb.body:SetScript("OnSizeChanged", function() tb.refreshSoon() end)
  tb:SetScript("OnSizeChanged", function() tb.refreshSoon() end)
  tb.dirty = true
  if owner then owner.tables[#owner.tables + 1] = tb end
  return tb
end

-- ready-made columns
T.col = {}
function T.col.item(label, key)
  key = key or "n"
  return { key = key, label = label or "Item", keep = true,
           text = function(r) return r[key] or (r.item and ns.itemName(r.item)) or "" end }
end
-- money: the full "13g 40s 23c" when it fits, else "13.4g" (the whole value in the row tooltip)
function T.col.money(key, label, width, prio)
  return { key = key, label = label, width = width or 70, min = 46, align = "RIGHT", prio = prio,
           text = function(r) local v = tonumber(r[key]); return v and ns.money(v) or "" end,
           short = function(r) local v = tonumber(r[key]); return v and T.moneyShort(v) or nil end }
end
-- a profit or loss: the same value, drawn with its sign in the profit / loss colour ("+1g 20s", "-45s")
function T.signedDraw(get)
  return function(r)
    local v = tonumber(get(r))
    if not v then return nil end
    return ui.signed(v), ui.signed(v, true)
  end
end
function T.col.profit(key, label, width, prio)
  local c = T.col.money(key, label, width, prio)
  c.draw = T.signedDraw(function(r) return r[key] end)
  return c
end
function T.col.number(key, label, width, prio)
  return { key = key, label = label, width = width or 44, align = "RIGHT", prio = prio }
end
function T.col.trust(label, width, prio)
  return { key = "cf", label = label or "Trust", width = width or 86, min = 60, align = "RIGHT", prio = prio,
           text = function(r, sec) return (T.badge(r, sec)) end, value = function(r) return tonumber(r.cf) end,
           short = function(r, sec) return T.badgeShort(r, sec) end }
end

-- ── registering a tab ──────────────────────────────────────────────────────
-- spec: key, label, icon, order (default 100), ext (section name), versions ({ 1, 2 } or { [1] = true }),
-- staleAfter (seconds), build(page, tab) and refresh(page, sec, tab) for the page body (tab.body),
-- action(page, sec, tab) -> the action bar's label, enabled, run, [label 2, enabled 2, run 2], status
local function versionSet(v)
  local set, max = {}, 0
  for k, x in pairs(v or { 1 }) do
    local n = type(k) == "number" and x == true and k or x
    if type(n) == "number" then set[n] = true; if n > max then max = n end end
  end
  set.max = max
  return set
end

function T.register(spec)
  if type(spec) ~= "table" or type(spec.ext) ~= "string" then error("Gold Intel: ns.tabs.register needs ext (the section name)", 2) end
  if T.registered[spec.key] then error("Gold Intel: ns.tabs.register: the tab key '" .. tostring(spec.key) .. "' is already used", 2) end
  for _, other in pairs(T.registered) do
    if other.ext == spec.ext then error("Gold Intel: ns.tabs.register: section '" .. spec.ext .. "' already has a tab (" .. other.key .. ")", 2) end
  end
  local tab = { key = spec.key, ext = spec.ext, spec = spec, versions = versionSet(spec.versions) }
  local function action()
    local pg = ns.shell.page(spec.key)
    local sec, state = T.section(spec.ext, tab.versions)
    if spec.action and state == "ok" then return spec.action(pg, sec, tab) end
    local text = T.ageText(sec, spec.staleAfter)
    return "Save now", true, ns.askSave, nil, nil, nil,
      spec.label .. ": " .. (state == "ok" and (text .. ". Save now (/reload) loads newer numbers from the app.") or (select(3, T.section(spec.ext, tab.versions)) or ""))
  end
  ns.addNav({ key = spec.key, label = spec.label, nav = spec.nav, icon = spec.icon, order = spec.order, action = action, tab = tab })
  ns.homePages[spec.key] = {
    build = function(pg)
      tab.page = pg
      pg.tabKey, pg.tables = spec.key, {}
      pg.header = T.header(pg)
      pg.header:SetPoint("TOPLEFT")
      pg.header:SetPoint("TOPRIGHT")
      pg.state = ui.text(pg, "small", C.muted, "CENTER")
      pg.state:SetPoint("TOP", 0, -60)
      pg.state:SetPoint("LEFT", 20, 0)
      pg.state:SetPoint("RIGHT", -20, 0)
      pg.state:Hide()
      pg.body = CreateFrame("Frame", nil, pg)
      pg.body:SetPoint("TOPLEFT", 0, -22)
      pg.body:SetPoint("BOTTOMRIGHT")
      if spec.build then spec.build(pg, tab) end
    end,
    refresh = function(pg)
      local sec, state, msg = T.section(spec.ext, tab.versions)
      tab.sec, tab.state = sec, state
      if state ~= "ok" then
        pg.header:Set(sec, nil, nil, nil, spec.staleAfter)
        pg.state:SetText(msg or "")
        pg.state:Show()
        pg.body:Hide()
        return
      end
      pg.state:Hide()
      pg.body:Show()
      local shown, total, extra
      if spec.refresh then shown, total, extra = spec.refresh(pg, sec, tab) end
      pg.header:Set(sec, shown, total, extra, spec.staleAfter)
      -- the banner sits over the top of the body when the data is stale
      pg.body:ClearAllPoints()
      pg.body:SetPoint("TOPLEFT", 0, pg.header.stale and -40 or -22)
      pg.body:SetPoint("BOTTOMRIGHT")
    end,
  }
  T.registered[spec.key] = tab
  T.order[#T.order + 1] = spec.key
  return tab
end

-- What a tab shows right now (tests and the extension harness): state, header, the action bar
-- and every table's header and rows.
function T.snapshot(key)
  local tab = T.registered[key]
  local pg = tab and ns.shell.page(key)
  if not pg then return nil end
  local win = _G.GoldIntelFrame
  local out = { key = key, state = tab.state, message = pg.state:IsShown() and pg.state:GetText() or nil,
                header = pg.header.plain, stale = pg.header.stale or false, tables = {} }
  if win and win.bar then out.bar = { main = win.bar.main:GetText(), status = win.bar.status:GetText() } end
  for i, tb in ipairs(pg.tables or {}) do out.tables[i] = tb:Snapshot() end
  return out
end

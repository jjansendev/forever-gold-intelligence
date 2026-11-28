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

-- seconds since the app built the section (its own t: a quick write of the cart keeps the file's t new)
function T.age(sec)
  if type(sec) ~= "table" or not sec.t then return nil end
  return math.max(0, ns.now() - sec.t)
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
  h.banner:Hide()
  -- sec, shown rows, total rows, extra text
  function h:Set(sec, shown, total, extra, staleAfter)
    local text, col, stale = T.ageText(sec, staleAfter)
    if total and shown and total > shown then text = text .. " · top " .. shown .. " of " .. total end
    if sec and sec.warn then text = text .. " · " .. tostring(sec.warn) end
    if D.ok() then text = text .. D.unverifiedNote(D.currentKind()) end    -- a Blizzard house not matched to yours
    if extra and extra ~= "" then text = text .. " · " .. extra end
    self.text:SetText(text)
    self.text:SetTextColor(col[1], col[2], col[3])
    self.stale = stale and sec ~= nil
    self.banner:SetShown(self.stale)
    if self.stale then self.banner:SetText("These numbers are " .. T.old(T.age(sec)) .. " old: let the app update, then Save now (/reload).") end
    self.plain = text
  end
  return h
end

-- ── table ──────────────────────────────────────────────────────────────────
-- opts:
--   columns  { { key, label, width (nil: takes the rest), align, text = fn(row, sec), value = fn(row) (sort),
--                color = fn(row) -> {r,g,b}, noSort } ... }; text defaults to row[key]
--   rowH, empty (text when there are no rows), filter (false: no filter box), placeholder
--   item     fn(row) -> item id for the icon, item tooltip and quality colour (default row.item)
--   trust    true: the trust lines in the tooltip (default true)
--   tooltip  fn(row, sec) -> lines: "text" or { left, right }
--   actions  { { label, kind = "ah"|"cart"|"mark"|"open", run = fn(row, tbl), enabled = fn(row) -> bool,
--                width, tip } ... }  at most 2 per row
--   onClick  fn(row, mouse) (not a press: never an AH request); sortId: remembered sort ("tab:Key")
--   sort     default { key, desc }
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

function T.table(parent, opts)
  opts = opts or {}
  local owner = parent
  while owner and not owner.tables do owner = owner.GetParent and owner:GetParent() or nil end
  for _, a in ipairs(opts.actions or {}) do
    if not T.ACTION_KINDS[a.kind] then error("Gold Intel: table action '" .. tostring(a.label) .. "' needs kind ah, cart, mark or open", 2) end
    if type(a.run) ~= "function" then error("Gold Intel: table action '" .. tostring(a.label) .. "' needs run", 2) end
  end
  if #(opts.actions or {}) > 2 then error("Gold Intel: at most 2 actions per row (put more in the tooltip or the action bar)", 2) end
  local rowH = opts.rowH or 22
  local cols = opts.columns or {}
  local tb = CreateFrame("Frame", nil, parent)
  tb.cols, tb.opts, tb.rows, tb.view, tb.offset, tb.filterText = cols, opts, {}, {}, 0, ""
  local y = 0
  if opts.filter ~= false then
    tb.filter = ui.search(tb, 150, opts.placeholder or "Filter", function(t) tb.filterText = t or ""; tb.dirty = true; tb:Refresh() end)
    tb.filter:SetPoint("TOPLEFT", 0, 0)
    tb.count = ui.text(tb, "tiny", C.muted)
    tb.count:SetPoint("LEFT", tb.filter, "RIGHT", 8, 0)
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
      if cur.key == key then s.desc = not cur.desc else s.desc = true end
    end
    if opts.sortId then ns.shell.settings().sort[opts.sortId] = s else opts.sort = s end
    self.dirty = true
    self:Refresh()
  end
  -- header row
  local actW = 0
  for _, a in ipairs(opts.actions or {}) do actW = actW + (a.width or 46) + 4 end
  tb.head = CreateFrame("Frame", nil, tb)
  tb.head:SetPoint("TOPLEFT", 0, y)
  tb.head:SetPoint("TOPRIGHT", 0, y)
  tb.head:SetHeight(18)
  tb.headCells = {}
  local function place(region, parentRow, i, yy)
    local x = (opts.item ~= false) and rowH or 4
    for j = 1, i - 1 do x = x + (cols[j].width or 0) + 6 end
    local c = cols[i]
    region:ClearAllPoints()
    if c.width then
      region:SetPoint("LEFT", parentRow, "LEFT", x, yy or 0)
      region:SetWidth(c.width)
    else
      -- the flexible column: from here to the fixed columns after it (and the action buttons)
      local after = actW + 6
      for j = i + 1, #cols do after = after + (cols[j].width or 0) + 6 end
      region:SetPoint("LEFT", parentRow, "LEFT", x, yy or 0)
      region:SetPoint("RIGHT", parentRow, "RIGHT", -after, yy or 0)
    end
  end
  tb.place = place
  for i, c in ipairs(cols) do
    local b = CreateFrame("Button", nil, tb.head)
    b:SetHeight(18)
    b.label = ui.text(b, "tiny", C.muted, c.align or "LEFT")
    b.label:SetAllPoints()
    b.label:SetText(c.label or c.key or "")
    place(b, tb.head, i)
    if c.width == nil then b:SetPoint("TOP"); b:SetPoint("BOTTOM") end
    b:SetScript("OnClick", function() if not c.noSort then tb:SortBy(c.key) end end)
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
  ui.paint(tb.thumb, { 1, 1, 1, 0.18 })
  tb.thumb:SetWidth(3)
  tb.lines = {}

  local function visible() return math.max(1, math.floor((tb.body:GetHeight() or rowH) / rowH)) end
  tb.visible = visible

  local function rowItem(d) if opts.item then return opts.item(d) end; return d.item end

  local function showTip(self)
    local d = self.data
    if not d then return end
    GameTooltip:SetOwner(self, "ANCHOR_LEFT")
    local id = rowItem(d)
    if id and GameTooltip.SetItemByID then pcall(GameTooltip.SetItemByID, GameTooltip, id)
    else GameTooltip:AddLine(cellText(cols[1] or { key = "n" }, d, tb.sec)) end
    local lines = {}
    if opts.trust ~= false then for _, l in ipairs(T.trustLines(T.rowTrust(d, tb.sec))) do lines[#lines + 1] = l end end
    if opts.tooltip then
      local ok, extra = pcall(opts.tooltip, d, tb.sec)
      if ok and type(extra) == "table" then for _, l in ipairs(extra) do lines[#lines + 1] = l end end
    end
    if #lines > 0 then GameTooltip:AddLine(" ") end
    for _, l in ipairs(lines) do
      if type(l) == "table" then GameTooltip:AddDoubleLine(l[1], l[2], 0.6, 0.62, 0.68, 0.93, 0.93, 0.94)
      else GameTooltip:AddLine(l, 0.85, 0.85, 0.85, true) end
    end
    if opts.hint then GameTooltip:AddLine(opts.hint, 0.55, 0.75, 1) end
    GameTooltip:Show()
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
    ui.paint(r.stripe, (i % 2 == 0) and C.stripe or { 0, 0, 0, 0 })
    r.hl = r:CreateTexture(nil, "HIGHLIGHT")
    r.hl:SetAllPoints()
    ui.paint(r.hl, C.hover)
    if opts.item ~= false then
      r.icon = r:CreateTexture(nil, "ARTWORK")
      r.icon:SetSize(rowH - 6, rowH - 6)
      r.icon:SetPoint("LEFT", 3, 0)
      r.icon:SetTexCoord(0.08, 0.92, 0.08, 0.92)
    end
    r.cells = {}
    for j, c in ipairs(cols) do
      local fs = ui.text(r, "small", C.text, c.align or "LEFT")
      fs:SetWordWrap(false)
      place(fs, r, j)
      r.cells[j] = fs
    end
    r.buttons = {}
    local prev
    for j = #(opts.actions or {}), 1, -1 do
      local a = opts.actions[j]
      local b = ui.button(r, a.label, a.width or 46, rowH - 4, a.kind == "ah" and "primary" or nil)
      if prev then b:SetPoint("RIGHT", prev, "LEFT", -4, 0) else b:SetPoint("RIGHT", -2, 0) end
      if a.tip then b:SetTip(a.label, a.tip) end
      -- an AH action is its own press (one request, Press.lua); anything else is not a press at all
      local handler = function() runAction(a, r) end
      if a.kind == "ah" then handler = ns.pressed(handler) end
      b:SetScript("OnClick", handler)
      b.action = a
      r.buttons[j] = b
      prev = b
    end
    -- a row click opens / selects (never an AH request: not a press)
    r:SetScript("OnClick", function(self, mouse) if self.data and opts.onClick then opts.onClick(self.data, mouse) end end)
    r:SetScript("OnEnter", showTip)
    r:SetScript("OnLeave", function() GameTooltip:Hide() end)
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

  function tb:Refresh()
    if self.dirty then self:Rebuild() end
    local n = visible()
    local total = #self.view
    self.offset = math.max(0, math.min(self.offset, total - n))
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
          for j, c in ipairs(cols) do
            r.cells[j]:SetText(cellText(c, d, self.sec))
            local col = (c.color and c.color(d)) or (j == 1 and id and ui.qualityColor(ns.itemQuality and ns.itemQuality(id))) or C.text
            r.cells[j]:SetTextColor(col[1], col[2], col[3])
          end
          for _, b in ipairs(r.buttons) do
            local a = b.action
            b:SetEnabled(not a.enabled or a.enabled(d) and true or false)
            b:Show()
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

  -- rows: the section's rows (not copied); sec: the section (ages, trust)
  function tb:SetRows(rows, sec)
    local same = rows == self.rows and sec == self.sec
    self.rows, self.sec = rows or {}, sec
    if not same then self.offset = 0; self.dirty = true end
    self:Refresh()
  end
  function tb:Scroll(delta)
    self.offset = math.max(0, self.offset - delta * 3)
    self:Refresh()
  end
  -- what the table shows, for tests: { header = {...}, rows = { { cells... } }, shown, total, empty }
  function tb:Snapshot()
    if self.dirty then self:Rebuild() end
    local snap = { header = {}, rows = {}, total = #self.rows, shown = #self.view, actions = {} }
    for i, c in ipairs(cols) do snap.header[i] = c.label or c.key end
    for i, d in ipairs(self.view) do
      local cells = {}
      for j, c in ipairs(cols) do cells[j] = cellText(c, d, self.sec) end
      snap.rows[i] = cells
    end
    for i, a in ipairs(opts.actions or {}) do snap.actions[i] = a.label end
    snap.empty = self.empty:IsShown() and self.empty:GetText() or nil
    return snap
  end
  tb.body:EnableMouseWheel(true)
  tb.body:SetScript("OnMouseWheel", function(_, delta) tb:Scroll(delta) end)
  tb.body:SetScript("OnSizeChanged", function() tb:Refresh() end)
  tb.dirty = true
  if owner then owner.tables[#owner.tables + 1] = tb end
  return tb
end

-- ready-made columns
T.col = {}
function T.col.item(label, key)
  key = key or "n"
  return { key = key, label = label or "Item", text = function(r) return r[key] or (r.item and ns.itemName(r.item)) or "" end }
end
function T.col.money(key, label, width)
  return { key = key, label = label, width = width or 70, align = "RIGHT",
           text = function(r) local v = tonumber(r[key]); return v and ns.money(v) or "" end }
end
function T.col.number(key, label, width)
  return { key = key, label = label, width = width or 44, align = "RIGHT" }
end
function T.col.trust(label, width)
  return { key = "cf", label = label or "Trust", width = width or 86, align = "RIGHT",
           text = function(r, sec) return (T.badge(r, sec)) end, value = function(r) return tonumber(r.cf) end }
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
  ns.addNav({ key = spec.key, label = spec.label, icon = spec.icon, order = spec.order, action = action, tab = tab })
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

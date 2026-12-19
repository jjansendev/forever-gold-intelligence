-- Item intel (P5-02; contract docs/INGAME_TABS.md): the app's item page, in game, for the items that
-- matter (your cart, watchlist, auctions, bags, gear upgrades and the top deals). The app builds every
-- number (core/goldintel/companion/ingame/intel.py, the same service calls as the dashboard's item page
-- and its hour-of-day card): this file only shows them. Read-only: the one AH action is the Search
-- button, one request per press.
--
-- Pick an item: click a row, type in the filter, shift-click an item anywhere (bags, chat links, the AH)
-- while this tab is open, or /gi item [name or link]; /gi item with nothing after it takes the item
-- under the cursor (put it in a macro on a key: hover an item, press the key).
-- An item outside the export shows "not in the in-game export" and the app's address for it.
local _, ns = ...
local T = ns.tabs
local D = ns.data
local C = ns.ui.C

local I = {}
ns.intel = I

local WHY = { c = "in your cart", w = "on your watchlist", a = "you have it on the AH", u = "a gear upgrade",
              d = "a top deal", i = "in your bags" }
local WHY_ORDER = "cwaudi"
local DQ = { g = "good", r = "rough", p = "poor" }

local function money(v) v = tonumber(v); return v and ns.money(v) or nil end
local function pct(x, d)
  x = tonumber(x)
  if not x then return nil end
  return string.format("%s%." .. (d or 1) .. "f%%", x > 0 and "+" or "", x * 100)
end
local function num(x)
  x = tonumber(x)
  if not x then return nil end
  if x >= 10 then return tostring(math.floor(x + 0.5)) end
  return (string.format("%.1f", x):gsub("%.0$", ""))
end
local function hour(h, m)
  h = tonumber(h)
  -- m: minutes past the hour the buckets start at in a :30/:45 time zone (the file's tzm, GB-198)
  return h and string.format("%02d:%02d", h, tonumber(m) or 0) or "?"
end
function I.whyText(w)
  local out = {}
  for i = 1, #WHY_ORDER do
    local c = WHY_ORDER:sub(i, i)
    if w and w:find(c, 1, true) then out[#out + 1] = WHY[c] end
  end
  return table.concat(out, ", ")
end

local function appURL(path)
  local base = D.ok() and GoldIntelData.app or "http://127.0.0.1:8765"
  return base .. "/#/" .. path
end
I.appURL = appURL

-- an item id from an id, a link, an item string or a (cached) item name
function I.resolve(x)
  if type(x) == "number" then return x end
  if type(x) ~= "string" or x == "" then return nil end
  local id = tonumber(x:match("item:(%d+)") or x:match("^%s*(%d+)%s*$"))
  if id then return id end
  -- an item in the app's export resolves by its name there (the client's lookup needs it cached, TAB-GAMEB-010)
  local want = string.lower((x:gsub("^%s+", ""):gsub("%s+$", "")))
  local sec = T.section("intel", { 1 })
  if type(sec) == "table" and type(sec.houses) == "table" then
    for _, h in pairs(sec.houses) do
      for _, r in ipairs(type(h) == "table" and type(h.rows) == "table" and h.rows or {}) do
        if type(r) == "table" and type(r.n) == "string" and string.lower(r.n) == want and tonumber(r.item) then
          return tonumber(r.item)
        end
      end
    end
  end
  local info = (C_Item and C_Item.GetItemInfo) or GetItemInfo
  if type(info) == "function" then
    local ok, _, link = pcall(info, (x:gsub("^%s+", ""):gsub("%s+$", "")))
    if ok and type(link) == "string" then return tonumber(link:match("item:(%d+)")) end
  end
  return nil
end

-- the section's row for an item at this house (nil: not in the export)
function I.find(sec, id, kind)
  local rows = T.rows(sec, kind)
  for _, r in ipairs(rows) do if r.item == id then return r end end
  return nil
end

-- r.dm -> { { id, chance, lo, hi, net } ... } (intel.py de_mats)
function I.deDetail(dm)
  local out = {}
  for id, ch, lo, hi, net in string.gmatch(type(dm) == "string" and dm or "", "(%d+):([%d%.]*):(%d*):(%d*):(%d*)") do
    out[#out + 1] = { id = tonumber(id), chance = tonumber(ch) and tonumber(ch) / 100 or nil, lo = tonumber(lo),
                      hi = tonumber(hi), net = tonumber(net) }
  end
  return out
end

-- the detail lines of one row: { { k = label, v = text } ... } (pure; tested offline)
function I.lines(r, sec, kind)
  local L = {}
  local function add(k, v) if v and v ~= "" then L[#L + 1] = { k = k, v = v } end end
  add("Item", (r.n and r.n ~= "" and r.n or ns.itemName(r.item)) .. (r.w and r.w ~= "" and ("  (" .. I.whyText(r.w) .. ")") or ""))
  if r.s then
    add("Resale value", money(r.s) .. "  " .. (T.badge(r, sec)))
  else
    add("Resale value", "no sell price")
  end
  if r.b then add("Buying costs", money(r.b) .. (r.bc and ("  " .. r.bc .. "%") or "")) end
  if r.mv or r.mn then
    add("Now", (r.mv and ("value " .. money(r.mv)) or "") .. (r.mv and r.mn and " · " or "") .. (r.mn and ("cheapest " .. money(r.mn)) or ""))
  else
    add("Now", "no current scan")
  end
  if r.md then
    add((r.dh and r.dh < 30 and (r.dh .. "-day") or "30-day") .. " median", money(r.md) .. (r.av and ("  (average " .. money(r.av) .. ")") or ""))
  end
  local tr = {}
  if r.t7 then tr[#tr + 1] = "7d " .. pct(r.t7) end
  if r.t30 then tr[#tr + 1] = "30d " .. pct(r.t30) end
  if r.lo and r.hi then tr[#tr + 1] = "range " .. money(r.lo) .. " - " .. money(r.hi) end
  if r.vo then tr[#tr + 1] = string.format("volatility %.3f", r.vo) end
  add("30-day trend", #tr > 0 and table.concat(tr, " · ") or "needs 3+ days of history")
  if r.d then
    add("Sells per day", "~" .. num(r.d) .. (r.dl and (" (at least ~" .. num(r.dl) .. ")") or "") .. (r.dq and (", trust " .. DQ[r.dq]) or "") .. " (estimate)")
  end
  local h = r.hr
  local tz = sec and sec.tz and (" (" .. sec.tz .. ")") or ""
  if type(h) == "table" and h.b then
    local tzm = sec and sec.tzm
    add("Best hours", "buy ~" .. hour(h.b, tzm) .. " (" .. pct(h.br) .. "), sell ~" .. hour(h.s, tzm) .. " (" .. pct(h.sr) .. ")"
      .. (h.cf and (" · " .. h.cf .. "%") or "") .. " · " .. tostring(h.n) .. " days" .. tz)
  elseif type(h) == "table" then
    add("Best hours", "no reliable pattern (" .. tostring(h.n) .. " days of hourly data): any time" .. tz)
  elseif h == false then
    add("Best hours", "on the item's page in the app (the game file has them for the first rows only)")
  else
    add("Best hours", "no hourly data yet")
  end
  add("Vendor pays", money(r.vs))
  add("Vendor sells for", money(D.vendorBuy(r.item)))
  if r.dx then add("Disenchant", "can't be disenchanted (wand)")
  elseif r.de then
    -- the app's outcome (disenchanting/outcome.py): dm "mat:chance%:lo:hi:net;...", dr the rates used
    local src, n = string.match(type(r.dr) == "string" and r.dr or "", "^([ybt])(%d*)$")
    add("Disenchant", money(r.dn or r.de) .. " after the cut (" .. money(r.de) .. " average; "
      .. D.deRatesLabel(src, tonumber(n)) .. ")")
    local det = I.deDetail(r.dm)
    if #det > 0 then
      add("Disenchants into", D.deMatsText(det, 4))
      for _, m in ipairs(det) do
        if m.net then add("  " .. ns.itemName(m.id), "~" .. money(m.net) .. " a disenchant") end
      end
    end
  end
  local c = D.craftFor(r.item, kind)
  if c then
    local p, est, cost = ns.recipeProfit(c.recipeID, kind)             -- the same number as the Crafting tab
    if not est then p, cost = c.profit, c.cost end
    add("Crafted from", money(cost) .. " in materials  (profit " .. (est and "~" or "") .. money(p) .. ")")
  end
  local ys = r.ys
  if type(ys) == "table" then
    add("Your sales (30 d)", tostring(ys.n) .. " sold" .. (ys.a and (" at ~" .. money(ys.a)) or "")
      .. (ys.st and (" · " .. math.floor(ys.st * 100 + 0.5) .. "% sell-through") or "") .. (ys.net and (" · " .. money(ys.net) .. " received") or ""))
  end
  if r.q then add("You hold", tostring(r.q)) end
  if type(r.up) == "table" then
    add("Upgrade", tostring(r.up.s or "?") .. " +" .. tostring(r.up.g or "?") .. ((r.up.c and r.up.c ~= "") and (" for " .. r.up.c) or ""))
  end
  return L
end

-- the "not in the export" lines for an item the file doesn't carry
function I.missingLines(id, sec, kind, text)
  local _, total = T.rows(sec, kind)
  local name = id and ns.itemName(id) or (text and text ~= "" and text) or "This item"
  return {
    { k = "Item", v = name },
    { k = "Not in export", v = "The game file carries only your cart, watchlist, auctions, bags, gear upgrades and the top deals (" .. tostring(total or 0) .. " items here)." },
    { k = "In the app", v = id and appURL("item/" .. id) or appURL("auction") },
    { k = "To add it", v = "Watch it in the app (its item page), let the app update, then Save now." },
  }
end

-- what the detail panel shows: the hovered/shift-clicked/typed item, else the selected row, else the first row
local function current(pg, sec)
  local kind = D.currentKind()
  local want = pg.want
  if want then
    local r = I.find(sec, want, kind)
    if r then return r, nil end
    return nil, I.missingLines(want, sec, kind)
  end
  local f = pg.list and pg.list.filterText or ""
  if f ~= "" and pg.list.view and #pg.list.view == 0 then
    local id = I.resolve(f)
    return nil, I.missingLines(id, sec, kind, f)
  end
  local view = pg.list and pg.list.view or {}
  for _, r in ipairs(view) do if r.item == pg.sel then return r, nil end end
  return view[1], nil
end

local function showDetail(pg, sec)
  local r, missing = current(pg, sec)
  pg.cur, pg.missing = r, missing and true or false
  local lines = missing or (r and I.lines(r, sec, D.currentKind())) or {}
  pg.lines = lines
  -- the same item again (a refresh) keeps the scroll position; another item starts at its top (GB-130)
  local shown = (r and r.item) or pg.want or false
  pg.detail:SetRows(lines, sec, shown ~= pg.detailItem)
  pg.detailItem = shown
end

-- show an item (shift-click, /gi item): opens the tab
function I.show(x)
  local id = I.resolve(x)
  if not id then
    ns.print("Item intel: couldn't find '" .. tostring(x) .. "' (the client may not have it cached: shift-click it instead).")
    return false
  end
  ns.toggleUI("TabIntel")
  local pg = ns.shell.page("TabIntel")
  if pg then
    if pg.list and pg.list.filter and pg.list.filterText ~= "" then
      pg.list.filter:SetText("")
      pg.list.filterText, pg.lastFilter, pg.list.dirty = "", "", true
      pg.list:Refresh()
    end
    pg.want = id
    if ns.shell.refreshSoon then ns.shell.refreshSoon() end
    local sec = T.section("intel", { 1 })
    if sec and pg.detail then showDetail(pg, sec) end
  end
  return true
end

-- the item under the cursor (the tooltip's item)
function I.hovered()
  if not GameTooltip or not GameTooltip.IsShown or not GameTooltip:IsShown() or not GameTooltip.GetItem then return nil end
  local ok, _, link = pcall(GameTooltip.GetItem, GameTooltip)
  if ok and type(link) == "string" and not ns.isSecret(link) then return tonumber(link:match("item:(%d+)")) end
  return nil
end

local function isOpen()
  local pg = ns.shell.page and ns.shell.page("TabIntel")
  return ns.uiShown and ns.uiShown() and ns.shell.current and ns.shell.current() == "TabIntel" and pg ~= nil
end
I.isOpen = isOpen

T.register({
  key = "TabIntel", label = "Item intel", icon = "Interface\\Icons\\INV_Misc_Spyglass_03", order = 40,
  ext = "intel", versions = { 1 },
  build = function(pg)
    pg.list = T.table(pg.body, {
      sortId = "tab:TabIntel", sort = { key = "s", desc = true }, placeholder = "Find an item",
      empty = "No items in the export for this house: watch items or fill your cart in the app, then Save now.",
      columns = {
        T.col.item("Item"),
        { key = "w", label = "Why", width = 44, prio = 60, text = function(r) return r.w or "" end },
        T.col.money("s", "Resale", 70, 90),
        T.col.money("md", "Median", 66, 80),
        T.col.trust("Trust", 86, 70),
      },
      tooltip = function(r) return { { "Why", I.whyText(r.w) }, "Click: details below." } end,
      actions = {
        { label = "Search", kind = "ah", width = 52, tip = "Search the Auction House for it (one search per press).",
          run = function(r) ns.ah.search(r.item) end, enabled = function() return ns.scan.ahOpen end },
      },
      onClick = function(r) pg.sel, pg.want = r.item, nil; showDetail(pg, pg.sec) end,
    })
    pg.list:SetPoint("TOPLEFT")
    pg.list:SetPoint("TOPRIGHT")
    pg.list:SetHeight(196)
    -- the filter can name an item that isn't in the export: say so in the list, the panel explains
    local refresh = pg.list.Refresh
    function pg.list:Refresh()
      refresh(self)
      if self.filterText ~= "" and #self.view == 0 and #self.rows > 0 then
        self.empty:SetText("Not in the in-game export: see below.")
      end
      -- typing in the filter replaces a shift-clicked item; scrolling or resizing keeps it
      if self.filterText ~= (pg.lastFilter or "") then
        pg.lastFilter = self.filterText
        pg.want = nil
        if pg.detail and pg.sec and not pg.inRefresh then showDetail(pg, pg.sec) end
      end
    end
    pg.detail = T.table(pg.body, {
      filter = false, item = false, trust = false, rowH = 18, empty = "Pick an item above.",
      columns = { { key = "k", label = "", width = 110, keep = true, noSort = true, text = function(l) return l.k end,
                    color = function() return C.muted end },
                  { key = "v", label = "", noSort = true, text = function(l) return l.v end } },
    })
    pg.detail:SetPoint("TOPLEFT", pg.list, "BOTTOMLEFT", 0, -6)
    pg.detail:SetPoint("BOTTOMRIGHT")
  end,
  refresh = function(pg, sec)
    local rows, total = T.rows(sec)
    pg.sec = sec
    pg.inRefresh = true
    pg.list:SetRows(rows, sec)
    pg.inRefresh = nil
    showDetail(pg, sec)
    return #rows, total
  end,
  action = function(pg, sec)
    local r = pg.cur
    local id = (r and r.item) or pg.want
    local status = "Item intel: " .. T.ageText(sec) .. ". Shift-click an item, or /gi item, to look it up."
    return "Show in the app", id ~= nil, function() if id then ns.shell.showURL(appURL("item/" .. id), ns.itemName(id)) end end,
      "Save now", true, ns.askSave, status
  end,
})

-- shift-click an item anywhere while this tab is open: show it (a post-hook; feature-detected)
if type(hooksecurefunc) == "function" and type(HandleModifiedItemClick) == "function" then
  hooksecurefunc("HandleModifiedItemClick", function(link)
    if not isOpen() or not (IsShiftKeyDown and IsShiftKeyDown()) then return end
    if type(link) ~= "string" or ns.isSecret(link) then return end
    local id = tonumber(link:match("item:(%d+)"))
    if id then pcall(I.show, id) end
  end)
end

-- /gi item [name | link | id]; nothing: the item under the cursor
local base = SlashCmdList.GOLDINTEL
SlashCmdList.GOLDINTEL = function(msg)
  local cmd, arg = string.match(msg or "", "^%s*(%S*)%s*(.-)%s*$")
  if string.lower(cmd or "") ~= "item" then return base(msg) end
  if arg == "" then
    local id = I.hovered()
    if id then return I.show(id) end
    ns.toggleUI("TabIntel")
    return
  end
  I.show(arg)
end

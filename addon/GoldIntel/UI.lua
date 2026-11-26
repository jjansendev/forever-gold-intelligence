-- The Gold Intel window (/gi or the minimap button): Overview, Scanner, Farming, Route, More.
-- Built on first open (nothing is created at login), refreshed only while visible: on events,
-- plus a light 1-second tick for timers on the tabs that show them.
local _, ns = ...
local ui, C = ns.ui, ns.ui.C
local D = ns.data

local W, H = 560, 430
local TABS = { "Overview", "Scanner", "Farming", "Route", "More" }
local win, tabs, pages, current = nil, nil, {}, 1

-- ── unsaved data ("New since your last save") ─────────────────────────────
ns.dirty = {}
function ns.markDirty(kind, n)
  ns.dirty[kind] = (ns.dirty[kind] or 0) + (n or 1)
  ns.emit("DIRTY")
end
local DIRTY_LABEL = { scans = "scan", searches = "searched item", sales = "mail record", recipes = "recipe update",
                      sessions = "farming session" }
function ns.dirtySummary()
  local parts, total = {}, 0
  for _, k in ipairs({ "scans", "searches", "sales", "sessions", "recipes" }) do
    local n = ns.dirty[k]
    if n and n > 0 then
      total = total + n
      parts[#parts + 1] = n .. " " .. DIRTY_LABEL[k] .. (n == 1 and "" or "s")
    end
  end
  return total, table.concat(parts, ", ")
end

local function count(t) local n = 0; for _ in pairs(t or {}) do n = n + 1 end; return n end
local function fmtTime(sec)
  sec = math.max(0, math.floor(sec or 0))
  return string.format("%d:%02d:%02d", math.floor(sec / 3600), math.floor(sec / 60) % 60, sec % 60)
end
local function lastScan()
  local scans = GoldIntelDB.scans or {}
  for i = #scans, 1, -1 do if scans[i].mode ~= "search" then return scans[i] end end
  return nil
end

-- ── pages ──────────────────────────────────────────────────────────────────
local P = {}

-- Overview: what matters now + the save banner
P[1] = {
  build = function(p)
    p.banner = CreateFrame("Frame", nil, p)
    p.banner:SetPoint("TOPLEFT")
    p.banner:SetPoint("TOPRIGHT")
    p.banner:SetHeight(30)
    local bbg = p.banner:CreateTexture(nil, "BACKGROUND")
    bbg:SetAllPoints()
    ui.paint(bbg, { 0.83, 0.69, 0.22, 0.12 })
    p.bannerText = ui.text(p.banner, "small", C.text)
    p.bannerText:SetPoint("LEFT", 8, 0)
    p.save = ui.button(p.banner, "Save now", 90, 22, "primary")
    p.save:SetPoint("RIGHT", -4, 0)
    p.save:SetScript("OnClick", function() ns.askSave() end)
    p.save:SetTip("Save now", "Reloads your UI for a moment: WoW writes your data for the Gold Intel app and loads its newest prices.")
    p.stats = {}
    local labels = { "Gold", "Prices", "Last AH scan", "Sales (7 days)", "Undercut", "Farming" }
    for i, l in ipairs(labels) do
      local s = ui.stat(p, l, 172, 54)
      s:SetPoint("TOPLEFT", ((i - 1) % 3) * 180, -40 - math.floor((i - 1) / 3) * 62)
      p.stats[i] = s
    end
    p.dealsTitle = ui.text(p, "small", C.muted)
    p.dealsTitle:SetPoint("TOPLEFT", 0, -172)
    p.dealsTitle:SetText("BEST DEALS AT YOUR AUCTION HOUSE")
    p.deals = ui.list(p, 24, { empty = "No deals in the latest data. The app refreshes them as prices change.",
                               hint = "Click to search for it at the Auction House" })
    p.deals:SetPoint("TOPLEFT", 0, -188)
    p.deals:SetPoint("BOTTOMRIGHT", 0, 0)
  end,
  refresh = function(p)
    local n, what = ns.dirtySummary()
    p.banner:SetShown(n > 0)
    p.bannerText:SetText("New since your last save: " .. what)
    local yOff = n > 0 and 0 or 30
    for i, s in ipairs(p.stats) do s:SetPoint("TOPLEFT", ((i - 1) % 3) * 180, -40 + yOff - math.floor((i - 1) / 3) * 62) end
    p.dealsTitle:SetPoint("TOPLEFT", 0, -172 + yOff)
    p.deals:SetPoint("TOPLEFT", 0, -188 + yOff)

    local c = ns.char() or {}
    p.stats[1]:Set(ns.money(c.money and c.money.copper), c.info and (c.info.name .. ", level " .. tostring(c.info.level)) or "")
    if D.ok() then
      local fa, na = D.age(D.playerKind()), D.age("neutral")
      p.stats[2]:Set(fa and ns.ago(fa) or "no data", na and ("Neutral " .. ns.ago(na)) or "no Neutral prices yet",
        fa and fa > 6 * 3600 and C.warn or C.text)
    else
      p.stats[2]:Set("not loaded", "run the app, then Save now", C.warn)
    end
    local ls = lastScan()
    local cd = ns.scanCooldown()
    p.stats[3]:Set(ls and ns.ago(ns.now() - (ls.tEnd or ls.t)) or "never",
      cd > 0 and string.format("next in %dm %ds", math.floor(cd / 60), cd % 60) or "full scan available")
    local sold, net = 0, 0
    for _, s in ipairs(c.sales or {}) do
      if ns.now() - (s.t or 0) < 7 * 86400 then sold, net = sold + 1, net + (s.net or 0) end
    end
    p.stats[4]:Set(sold > 0 and ns.money(net) or "none yet", sold > 0 and (sold .. " sale" .. (sold == 1 and "" or "s")) or "read when you open your mail")
    local u = #(ns.ah and ns.ah.undercuts or {})
    p.stats[5]:Set(u > 0 and (u .. " item" .. (u == 1 and "" or "s")) or "none", u > 0 and "see Mine in the AH panel" or "after your last scan",
      u > 0 and C.warn or C.text)
    local s = ns.session
    p.stats[6]:Set(s and fmtTime(ns.now() - s.startT) or "idle", s and (s.zone or "") or "start a session on the Farming tab",
      s and C.good or C.text)

    local rows = {}
    local m = D.market(D.playerKind())
    for _, d in ipairs(m and m.deals or {}) do
      rows[#rows + 1] = { id = d.id, left = d.n ~= "" and d.n or ns.itemName(d.id),
                          right = "buy <= " .. ns.money(d.b) .. "   " .. ui.hex(C.good) .. "+" .. ns.money(d.p) .. "|r",
                          onClick = function()
                            if ns.scan.ahOpen then ns.ah.search(d.id, d.b) else ns.print("Open the Auction House, then click the deal again.") end
                          end }
    end
    p.deals:SetRows(rows, true)
  end,
  tick = true,
}

-- Scanner: house, progress, scan + quick scan, stored scans
P[2] = {
  build = function(p)
    p.house = ui.text(p, "normal", C.text)
    p.house:SetPoint("TOPLEFT", 0, 0)
    p.state = ui.text(p, "small", C.muted)
    p.state:SetPoint("TOPLEFT", 0, -20)
    p.state:SetPoint("RIGHT", 0, 0)
    p.bar = ui.progress(p, W - 20, 6)
    p.bar:SetPoint("TOPLEFT", 0, -42)
    p.scan = ui.button(p, "Start full scan", 130, 26, "primary")
    p.scan:SetPoint("TOPLEFT", 0, -58)
    p.scan:SetScript("OnClick", function() ns.startScan() end)
    p.quick = ui.button(p, "Quick scan", 110, 26)
    p.quick:SetPoint("LEFT", p.scan, "RIGHT", 8, 0)
    p.quick:SetScript("OnClick", function() if ns.ah.quick then ns.ah.quickStop() else ns.ah.quickStart() end end)
    p.quick:SetTip("Quick scan", "Searches your watchlist, shopping list, deals, flips and undercut items one by one.")
    p.auto = ui.button(p, "", 150, 26, "ghost")
    p.auto:SetPoint("LEFT", p.quick, "RIGHT", 8, 0)
    p.auto:SetScript("OnClick", function() GoldIntelDB.settings.autoScan = not GoldIntelDB.settings.autoScan; ns.emit("SCAN") end)
    p.title = ui.text(p, "small", C.muted)
    p.title:SetPoint("TOPLEFT", 0, -98)
    p.title:SetText("STORED SCANS (sent to the app on your next save)")
    p.list = ui.list(p, 22, { empty = "No scans stored. Open the Auction House to scan." })
    p.list:SetPoint("TOPLEFT", 0, -114)
    p.list:SetPoint("BOTTOMRIGHT", 0, 0)
  end,
  refresh = function(p)
    local s = ns.scan
    if s.ahOpen then
      local neutral = s.house and s.house.neutral
      p.house:SetText(neutral and (ui.hex(C.warn) .. "Neutral auction house|r  (" .. (s.house.place or "?") .. ", 15% cut)")
        or "Faction auction house  (5% cut)")
    else
      p.house:SetText(ui.hex(C.muted) .. "Auction House closed|r")
    end
    local cd = ns.scanCooldown()
    local busy = s.state == "requesting" or s.state == "receiving"
    p.state:SetText((s.message ~= "" and s.message) or (cd > 0 and string.format("Next full scan in %dm %ds (15-minute server limit)",
      math.floor(cd / 60), cd % 60)) or "Full scan available")
    p.bar:SetProgress(busy and (s.total or 0) > 0 and (s.progress or 0) / s.total or (s.state == "complete" and 1 or 0))
    p.scan:SetEnabled(s.ahOpen and cd == 0 and not busy)
    p.scan:SetText(busy and "Scanning…" or "Start full scan")
    p.quick:SetEnabled(s.ahOpen and (ns.ah.quick ~= nil or #ns.ah.quickList() > 0))
    p.quick:SetText(ns.ah.quick and "Stop quick scan" or "Quick scan")
    p.auto:SetText("Auto-scan: " .. (GoldIntelDB.settings.autoScan and (ui.hex(C.good) .. "on|r") or (ui.hex(C.muted) .. "off|r")))
    local rows = {}
    local scans = GoldIntelDB.scans or {}
    for i = #scans, 1, -1 do
      local sc = scans[i]
      local kind = sc.mode == "search" and "Searches" or "Full scan"
      local where = sc.neutral and "Neutral" or (sc.faction and (sc.faction:sub(1, 1):upper() .. sc.faction:sub(2)) or "?")
      rows[#rows + 1] = { icon = false, left = kind .. " · " .. where .. (sc.complete and "" or (sc.mode == "search" and "" or "  " .. ui.hex(C.warn) .. "(partial)|r")),
                          right = (sc.count or #(sc.entries or {})) .. " rows · " .. ns.ago(ns.now() - (sc.tEnd or sc.t or 0)) }
    end
    p.list:SetRows(rows, true)
  end,
  tick = true,
}

-- Farming: session + loot with market values
P[3] = {
  build = function(p)
    p.btn = ui.button(p, "Start session", 130, 26, "primary")
    p.btn:SetPoint("TOPLEFT", 0, 0)
    p.btn:SetScript("OnClick", function() if ns.session then ns.stopSession() else ns.startSession() end end)
    p.stats = {}
    for i, l in ipairs({ "Time", "Looted gold", "Items worth" }) do
      local s = ui.stat(p, l, 172, 54)
      s:SetPoint("TOPLEFT", (i - 1) * 180, -36)
      p.stats[i] = s
    end
    p.list = ui.list(p, 24, { empty = "Start a session, then farm: loot appears here with what it's worth." })
    p.list:SetPoint("TOPLEFT", 0, -100)
    p.list:SetPoint("BOTTOMRIGHT", 0, 0)
  end,
  refresh = function(p)
    local s = ns.session or GoldIntelDB.sessions[#GoldIntelDB.sessions]
    p.btn:SetText(ns.session and "Stop session" or "Start session")
    if not s then
      for _, st in ipairs(p.stats) do st:Set("–", "") end
      p.list:SetRows({})
      return
    end
    local elapsed = (s.endT or ns.now()) - s.startT
    local total, rows = 0, {}
    for id, n in pairs(s.items or {}) do
      local e = D.item(id, D.playerKind())
      local cat = GoldIntelDB.items[id]
      -- the better of the AH (after the cut) and the vendor; junk with no AH price counts at vendor price
      local cut = D.playerKind() == "neutral" and 0.15 or 0.05
      local ah = e and (e.mv or e.med) and math.floor((e.mv or e.med) * (1 - cut)) or 0
      local unit = math.max(ah, cat and cat.sell or 0)
      total = total + unit * n
      rows[#rows + 1] = { id = id, left = n .. "x " .. ns.itemName(id), right = ns.money(unit * n), _v = unit * n }
    end
    table.sort(rows, function(a, b) return a._v > b._v end)
    p.stats[1]:Set(fmtTime(elapsed), ns.session and (s.zone or "") or "last session")
    p.stats[2]:Set(ns.money(s.lootCopper or 0), "")
    local perHour = elapsed > 60 and (total + (s.lootCopper or 0)) * 3600 / elapsed or nil
    p.stats[3]:Set(ns.money(total), perHour and ("~" .. ns.money(perHour) .. " per hour") or "", C.good)
    p.list:SetRows(rows, true)
  end,
  tick = true,
}

-- Route (RouteMap.lua fills in the details)
P[4] = {
  build = function(p) if ns.buildRoutePage then ns.buildRoutePage(p) end end,
  refresh = function(p) if ns.refreshRoutePage then ns.refreshRoutePage(p) end end,
  tick = true,
}

-- More: options, data, diagnostics
P[5] = {
  build = function(p)
    local opt = ui.button(p, "Options", 110, 26, "primary")
    opt:SetPoint("TOPLEFT", 0, 0)
    opt:SetScript("OnClick", function() ns.openOptions() end)
    local save = ui.button(p, "Save now", 100, 26)
    save:SetPoint("LEFT", opt, "RIGHT", 8, 0)
    save:SetScript("OnClick", function() ns.askSave() end)
    local diag = ui.button(p, "Run diagnostics", 130, 26)
    diag:SetPoint("LEFT", save, "RIGHT", 8, 0)
    diag:SetScript("OnClick", function() ns.runDiagnostics(true); ns.emit("DIAGNOSTICS") end)
    local wipeBtn = ui.button(p, "Delete stored scans", 150, 26, "ghost")
    wipeBtn:SetPoint("LEFT", diag, "RIGHT", 8, 0)
    wipeBtn:SetScript("OnClick", function() wipe(GoldIntelDB.scans); ns.print("Stored scans deleted."); ns.emit("SCAN") end)
    wipeBtn:SetTip("Delete stored scans", "Scans the app has already imported are removed automatically; use this only to start over.")
    p.info = ui.text(p, "small", C.text)
    p.info:SetPoint("TOPLEFT", 0, -40)
    p.info:SetPoint("RIGHT", 0, 0)
    p.info:SetJustifyV("TOP")
    p.title = ui.text(p, "small", C.muted)
    p.title:SetPoint("TOPLEFT", 0, -132)
    p.title:SetText("WHAT THIS CLIENT SUPPORTS")
    p.list = ui.list(p, 20, {})
    p.list:SetPoint("TOPLEFT", 0, -148)
    p.list:SetPoint("BOTTOMRIGHT", 0, 0)
  end,
  refresh = function(p)
    local rows = 0
    for _, sc in ipairs(GoldIntelDB.scans) do rows = rows + (sc.count or #(sc.entries or {})) end
    local errs = GoldIntelDB.errors or {}
    local pr = GoldIntelDB.account.pruned
    p.info:SetText(table.concat({
      "Gold Intel " .. ns.VERSION .. "  ·  client " .. tostring(GoldIntelDB.clientBuild),
      "Price data: " .. (D.ok() and ("written by the app " .. ns.ago(ns.now() - (GoldIntelData.t or 0))) or (ui.hex(C.warn) .. "not loaded|r (let the app run, then Save now)")),
      "Waiting to be saved: " .. #GoldIntelDB.scans .. " scans (" .. rows .. " rows), " .. count(GoldIntelDB.characters) .. " character(s)",
      pr and ("Cleaned up at login: " .. pr.n .. " records the app already had (" .. ns.ago(ns.now() - pr.t) .. ")") or "",
      #errs > 0 and (ui.hex(C.warn) .. #errs .. " recent error(s)|r are included in your save for troubleshooting") or "",
    }, "\n"))
    local list = {}
    local d = GoldIntelDB.diagnostics or {}
    local names = {}
    for f in pairs(d.results or {}) do names[#names + 1] = f end
    table.sort(names)
    for _, f in ipairs(names) do
      local r = d.results[f]
      list[#list + 1] = { icon = false, left = f, right = r.ok and (ui.hex(C.good) .. "available|r") or (r.optional and (ui.hex(C.muted) .. "not on this client|r") or (ui.hex(C.bad) .. "missing|r")) }
    end
    p.list:SetRows(list, true)
  end,
}

-- ── window ─────────────────────────────────────────────────────────────────
local function refresh()
  if not win or not win:IsShown() then return end
  local pg = pages[current]
  if not pg then return end
  local ok, err = pcall(P[current].refresh, pg)
  if not ok then ns.logError("ui:" .. current, err) end
  local c = ns.char()
  win.subtitle:SetText((c and c.info and c.info.name or "") .. (D.ok() and ("  ·  prices " .. ns.ago(D.age(D.playerKind()))) or ""))
end
ns.refreshUI = refresh

local function select(i)
  current = i
  for j = 1, #TABS do
    if pages[j] then pages[j]:SetShown(j == i) end
  end
  if not pages[i] then
    local pg = CreateFrame("Frame", nil, win.body)
    pg:SetPoint("TOPLEFT", 0, -34)
    pg:SetPoint("BOTTOMRIGHT")
    P[i].build(pg)
    pages[i] = pg
  end
  pages[i]:Show()
  GoldIntelDB.settings.uiTab = i
  refresh()
end

local function build()
  win = ui.window("GoldIntelFrame", UIParent, W, H, "Gold Intel", { save = true })
  if not (GoldIntelDB.settings.pos and GoldIntelDB.settings.pos.GoldIntelFrame) then win:SetPoint("CENTER") end
  tabs = ui.tabs(win.body, TABS, select, 96)
  tabs:SetPoint("TOPLEFT")
  tabs:SetPoint("TOPRIGHT")
  local acc = 0
  win:SetScript("OnUpdate", function(_, dt)
    acc = acc + dt
    if acc >= 1 then acc = 0; if P[current].tick then refresh() end end
  end)
  win:HookScript("OnShow", refresh)
end

function ns.toggleUI(tab)
  if not win then build() end
  if tab or not win:IsShown() then
    win:Show()
    local t = tab or GoldIntelDB.settings.uiTab or 1
    tabs:Select(t, true)
    select(t)
  else
    win:Hide()
  end
end
function ns.uiShown() return win and win:IsShown() end

refresh = ns.timed("Gold Intel window refresh", refresh)
ns.refreshUI = refresh
local soon = ns.coalesce(refresh, 0.2)
for _, m in ipairs({ "SCAN", "SESSION", "PROFESSIONS", "RECIPES", "DIAGNOSTICS", "LOGIN", "NAMES", "DIRTY", "AHPANEL", "ROUTE" }) do
  ns.listen(m, soon)
end

-- Pages of the Gold Intel window (Shell.lua): Home, Scan, Farm, Route and Settings.
-- Each page: build(p) once on first view, refresh(p) while visible; tick = refresh every second.
local _, ns = ...
local ui, C = ns.ui, ns.ui.C
local D = ns.data

local W = 540

-- ── unsaved data ("New since your last save") ─────────────────────────────
ns.dirty = {}
function ns.markDirty(kind, n)
  ns.dirty[kind] = (ns.dirty[kind] or 0) + (n or 1)
  ns.emit("DIRTY")
end
-- every kind something marks (TAB-GAMEB-002): one not listed here would read "Everything is saved"
local DIRTY_LABEL = { scans = "scan", searches = "searched item", sales = "mail record", recipes = "recipe update",
                      sessions = "farming session", cart = "cart change", requests = "watchlist/tracker change",
                      disenchants = "disenchant", crafts = "craft", trainer = "trainer update" }
local DIRTY_ORDER = { "scans", "searches", "sales", "sessions", "recipes", "cart", "requests", "disenchants", "crafts",
                      "trainer" }
function ns.dirtySummary()
  local parts, total = {}, 0
  for _, k in ipairs(DIRTY_ORDER) do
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

-- stat tiles in rows of `per`, as wide as the page allows (the window can be resized): placed again
-- when the page's width changes
local function tiles(p, stats, per, top)
  local function place()
    local w = p:GetWidth() or 0
    local tw = (w > 1) and math.max(110, math.min(172, math.floor((w - (per - 1) * 8) / per))) or 172
    for i, s in ipairs(stats) do
      s:SetWidth(tw)
      s:ClearAllPoints()
      s:SetPoint("TOPLEFT", ((i - 1) % per) * (tw + 8), top - math.floor((i - 1) / per) * 62)
    end
  end
  place()
  p:HookScript("OnSizeChanged", place)
end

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
      p.stats[i] = ui.stat(p, l, 172, 54)
    end
    tiles(p, p.stats, 3, -40)
    p.dealsTitle = ui.text(p, "small", C.muted)
    p.dealsTitle:SetPoint("TOPLEFT", 0, -172)
    p.dealsTitle:SetText("BEST DEALS AT YOUR AUCTION HOUSE")
    -- guided session (#12, Selling.lua): start / skip / stop beside the board's title
    p.guideBtn = ui.button(p, "Start session", 110, 20, "ghost")
    p.guideBtn:SetScript("OnClick", function()
      if ns.guideProgress() then ns.guideStop() else ns.guideStart() end
      ns.emit("AHPANEL")
    end)
    p.guideBtn:SetTip("Guided session", "Puts the board's trades you can start at this house into your cart, best first. At the Auction House each Search next (or your Next key) searches the next one; Buy buys under its limit. One press each.")
    p.skipBtn = ui.button(p, "Skip", 50, 20, "ghost")
    p.skipBtn:SetScript("OnClick", function() ns.guideSkip(); ns.emit("AHPANEL") end)
    p.skipBtn:SetTip("Skip this step", "Moves the session to the next trade; the cart line stays.")
    p.deals = ui.list(p, 24, { empty = "No deals in the latest data. The app refreshes them as prices change.",
                               hint = "Click to search for it at the Auction House" })
    p.deals:SetPoint("TOPLEFT", 0, -188)
    p.deals:SetPoint("BOTTOMRIGHT", 0, 0)
  end,
  refresh = function(p)
    local n, what = ns.dirtySummary()
    if ns.readOnly then n = math.max(n, 1) end     -- the banner stays up: nothing is kept (TAB-GAMEB-003)
    p.banner:SetShown(n > 0)
    p.bannerText:SetText(ns.readOnly and "Read-only: nothing from this session is saved. Update the addon."
      or ("New since your last save: " .. what))
    local yOff = n > 0 and 0 or 30
    for i, s in ipairs(p.stats) do s:SetPoint("TOPLEFT", ((i - 1) % 3) * 180, -40 + yOff - math.floor((i - 1) / 3) * 62) end
    p.dealsTitle:SetPoint("TOPLEFT", 0, -172 + yOff)
    p.deals:SetPoint("TOPLEFT", 0, -188 + yOff)
    p.guideBtn:ClearAllPoints(); p.guideBtn:SetPoint("TOPRIGHT", p, "TOPRIGHT", 0, -168 + yOff)
    p.skipBtn:ClearAllPoints(); p.skipBtn:SetPoint("RIGHT", p.guideBtn, "LEFT", -4, 0)
    p.guideBtn:Hide(); p.skipBtn:Hide()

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
    local uc, mt = 0, 0                    -- the badge's count (GB-134): undercut + matched, here
    if ns.undercutCount then uc, mt = ns.undercutCount() end
    local u = uc + mt
    p.stats[5]:Set(u > 0 and (u .. " item" .. (u == 1 and "" or "s")) or "none",
      u > 0 and (mt > 0 and (uc .. " undercut, " .. mt .. " matched here") or "here: see My auctions") or "at this house",
      u > 0 and C.warn or C.text)
    local s = ns.session
    p.stats[6]:Set(s and fmtTime(ns.now() - s.startT) or "idle", s and (s.zone or "") or "start a session on the Farming tab",
      s and C.good or C.text)

    local rows = {}
    -- the house you stand at (the Neutral one at Gadgetzan), as Buy > Deals: a click sets a buy limit there
    -- (TAB-GAMEA-001: the faction house's deals set limits from the wrong house's prices)
    local here = D.currentKind()
    local m = D.market(here)
    if m and type(m.opp) == "table" and #m.opp > 0 then
      p.dealsTitle:SetText("BEST TRADES HERE (gold per day, every strategy)")
      local pr = ns.guideProgress and ns.guideProgress()
      if pr then
        local st, i = ns.guideCurrent()
        p.dealsTitle:SetText(st and string.format("SESSION %d/%d: next %s, %d at up to %s (Search next at the AH)", i, pr.n,
            ns.itemName(st.id), ns.cartLeft(ns.cartLineFor(st.id, pr.kind) or { q = 0, k = "" }), ns.money(st.b))
          or string.format("SESSION DONE: %d unit%s bought, ~+%s expected", pr.units, pr.units == 1 and "" or "s", ns.money(pr.profit)))
        p.guideBtn:SetText(st and "Stop session" or "End session")
        p.guideBtn:Show()
        p.skipBtn:SetShown(st ~= nil)
      elseif ns.guidePlan and #ns.guidePlan(here) > 0 then
        p.guideBtn:SetText("Start session")
        p.guideBtn:Show()
      end
      rows = ns.homeOppRows(m.opp, here)
      p.deals:SetRows(rows, true)
      return
    end
    p.dealsTitle:SetText("BEST DEALS AT YOUR AUCTION HOUSE")
    for _, d in ipairs(m and m.deals or {}) do
      local t = D.rowTrust(d, here)
      local badge = t and ns.trustBadge(t) or ""
      rows[#rows + 1] = { id = d.id, left = ((d.pv or (t and t.vd ~= "ok")) and "~ " or "") .. (d.n ~= "" and d.n or ns.itemName(d.id)),
                          right = "buy <= " .. ns.money(d.b) .. "   " .. ui.hex(C.good) .. "+" .. ns.money(d.p) .. "|r"
                            .. (badge ~= "" and ("  " .. badge) or ""),
                          onClick = function()        -- with the app's quantity (GB-005)
                            if ns.scan.ahOpen then ns.ah.search(d.id, d.b, d.u) else ns.print("Open the Auction House, then click the deal again.") end
                          end }
    end
    p.deals:SetRows(rows, true)
  end,
  tick = true,
}

-- The app's Opportunities board (GoldIntelData markets[kind].opp, companion/datafile.py opportunity_rows): the
-- house's best trades across every strategy, most gold per day first. Rows you can start here (bought at this
-- house or from a vendor) come first; a click on one with a price limit searches it with the planned quantity,
-- others print their plan.
local OPP_TAG = { f = "Flip", x = "N⇄F", c = "Craft", d = "DE", v = "Vendor", a = "To vendor", s = "Swing", u = "Shuffle" }
local HOUSE_LETTER = { neutral = "n", alliance = "a", horde = "h" }
function ns.homeOppRows(list, here)
  local ui, C = ns.ui, ns.ui.C
  local mine = HOUSE_LETTER[here] or "?"
  local startHere, elsewhere = {}, {}
  for _, o in ipairs(list) do
    if type(o) == "table" and type(o.id) == "number" then
      if o.at == mine or o.at == "v" then startHere[#startHere + 1] = o else elsewhere[#elsewhere + 1] = o end
    end
  end
  local rows = {}
  local function add(o, canStart)
    local tag = OPP_TAG[o.k] or "?"
    local left = ui.hex(C.muted) .. tag .. "|r  " .. ((o.n ~= "" and o.n) or ns.itemName(o.id))
    if not canStart then left = left .. ui.hex(C.muted) .. " (buy at " .. ({ n = "Neutral", a = "Alliance", h = "Horde" })[o.at or ""] .. ")|r" end
    local right = ui.hex(C.good) .. "+" .. ns.money(o.g or 0) .. "/day|r  " .. tostring(o.dy or "?") .. "d"
      .. ((o.w or 0) < 0 and (ui.hex(C.warn) .. "  risky|r") or "")
    rows[#rows + 1] = {
      id = (o.k == "c") and nil or o.id, left = left, right = right,
      card = { { "Plan", tostring(o.pl or "") }, { "Profit", ns.money(o.p or 0) },
               { "Worst likely", ns.money(o.w or 0) }, { "Days until sold", tostring(o.dy or "?") },
               { "Confidence", tostring(o.cf or 0) .. "%" } },
      onClick = function()
        if canStart and o.b and o.b > 0 and o.at ~= "v" and ns.scan.ahOpen then
          ns.ah.search(o.id, o.b, o.q)
        else
          ns.print((OPP_TAG[o.k] or "") .. ": " .. tostring(o.pl or "") .. "  (+" .. ns.money(o.p or 0) .. ", ~" .. tostring(o.dy) .. " days, worst likely " .. ns.money(o.w or 0) .. ")")
        end
      end }
  end
  for _, o in ipairs(startHere) do add(o, true) end
  for _, o in ipairs(elsewhere) do add(o, false) end
  return rows
end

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
    -- Start full scan and Quick scan are on the window's action bar
    p.auto = ui.button(p, "", 150, 22, "ghost")
    p.auto:SetPoint("TOPLEFT", -6, -54)
    p.auto:SetScript("OnClick", function() GoldIntelDB.settings.autoScan = not GoldIntelDB.settings.autoScan; ns.emit("SCAN") end)
    p.title = ui.text(p, "small", C.muted)
    p.title:SetPoint("TOPLEFT", 0, -86)
    p.title:SetText("STORED SCANS (sent to the app on your next save)")
    p.list = ui.list(p, 22, { empty = "No scans stored. Open the Auction House to scan." })
    p.list:SetPoint("TOPLEFT", 0, -102)
    p.list:SetPoint("BOTTOMRIGHT", 0, 0)
  end,
  refresh = function(p)
    local s = ns.scan
    if s.ahOpen then
      local neutral = s.house and s.house.neutral
      p.house:SetText(neutral and (ui.hex(C.warn) .. "Neutral auction house|r  (" .. (s.house.place or "?") .. ", " .. D.cutLabel("neutral") .. " cut)")
        or ("Faction auction house  (" .. D.cutLabel(D.playerKind()) .. " cut)"))
    else
      p.house:SetText(ui.hex(C.muted) .. "Auction House closed|r")
    end
    local busy = s.state == "requesting" or s.state == "receiving"
    p.state:SetText(ns.scanStatus())
    p.bar:SetProgress(busy and (s.total or 0) > 0 and (s.progress or 0) / s.total or (s.state == "complete" and 1 or 0))
    p.auto:SetText("Scan reminder: " .. (GoldIntelDB.settings.autoScan and (ui.hex(C.good) .. "on|r") or (ui.hex(C.muted) .. "off|r")))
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
    -- Start/Stop session is on the window's action bar
    p.stats = {}
    for i, l in ipairs({ "Time", "Looted gold", "Items worth" }) do
      p.stats[i] = ui.stat(p, l, 172, 54)
    end
    tiles(p, p.stats, 3, 0)
    p.list = ui.list(p, 24, { empty = "Start a session, then farm: loot appears here with what it's worth.", quality = true })
    p.list:SetPoint("TOPLEFT", 0, -64)
    p.list:SetPoint("BOTTOMRIGHT", 0, 0)
  end,
  refresh = function(p)
    local s = ns.session or GoldIntelDB.sessions[#GoldIntelDB.sessions]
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
      local cut = D.cutRate(D.playerKind())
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
    local opt = ui.button(p, "All options", 110, 26, "primary")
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
    -- two presses: the first says what would be lost, the second (within 5 s) deletes
    wipeBtn:SetScript("OnClick", function(self)
      local n = #GoldIntelDB.scans
      if n == 0 then ns.print("No stored scans.") return end
      if not self.armedAt or ns.now() - self.armedAt > 5 then
        self.armedAt = ns.now()
        local rows = 0
        for _, sc in ipairs(GoldIntelDB.scans) do rows = rows + (sc.count or #(sc.entries or {})) end
        ns.print(string.format("|cffff8040Delete %d stored scan(s) (%d listings) the app has not imported yet?|r Press \"Delete stored scans\" again within 5 seconds to delete them.", n, rows))
        return
      end
      self.armedAt = nil
      wipe(GoldIntelDB.scans); ns.print("Stored scans deleted."); ns.emit("SCAN")
    end)
    wipeBtn:SetTip("Delete stored scans", "Scans stay here until the app has imported them, then they are removed automatically. Deleting them loses whatever the app hasn't imported. Press twice to confirm.")
    -- look and feel (Shell.lua): size, background, lock, compact, sidebar, bag colours, toasts, guide
    local y = ns.buildDisplaySettings and ns.buildDisplaySettings(p, -36) or -36
    p.info = ui.text(p, "small", C.text)
    p.info:SetPoint("TOPLEFT", 0, y - 6)
    p.info:SetPoint("RIGHT", 0, 0)
    p.info:SetJustifyV("TOP")
    p.title = ui.text(p, "small", C.muted)
    p.title:SetPoint("TOPLEFT", 0, y - 132)          -- room for the import receipt lines
    p.title:SetText("WHAT THIS CLIENT SUPPORTS")
    p.list = ui.list(p, 20, {})
    p.list:SetPoint("TOPLEFT", 0, y - 148)
    p.list:SetPoint("BOTTOMRIGHT", 0, 0)
  end,
  refresh = function(p)
    local rows, notImported = 0, 0
    for _, sc in ipairs(GoldIntelDB.scans) do
      rows = rows + (sc.count or #(sc.entries or {}))
      if sc.notImported then notImported = notImported + 1 end
    end
    local ev = GoldIntelDB.account.evicted
    local errs = GoldIntelDB.errors or {}
    local pr = GoldIntelDB.account.pruned
    -- the file's age on the realm's clock, with a note when the computer's clock is off (GB-149)
    p.info:SetText(table.concat({
      "Gold Intel " .. ns.VERSION .. "  ·  client " .. tostring(GoldIntelDB.clientBuild)
        .. (ns.schemaNote and ("\n" .. ui.hex(C.warn) .. ns.schemaNote .. "|r") or ""),     -- read-only (TAB-GAMEB-003)
      "Price data: " .. (D.ok() and ("written by the app " .. ns.ago(D.fileAge()) .. D.clockNote()) or (ui.hex(C.warn) .. "not loaded|r (let the app run, then Save now)")),
      "Waiting to be saved: " .. #GoldIntelDB.scans .. " scans (" .. rows .. " rows, " .. string.format("%.1f MB", (ns.storedScanBytes and ns.storedScanBytes() or 0) / 1048576) .. "), " .. count(GoldIntelDB.characters) .. " character(s)" .. (notImported > 0 and (ui.hex(C.warn) .. "  ·  " .. notImported .. " the app could not import|r") or ""),
      pr and ("Cleaned up at login: " .. pr.n .. " records the app already had (" .. ns.ago(ns.now() - pr.t) .. ")") or "",
      ns.receiptText and ns.receiptText() or "",
      (D.formatProblem and D.formatProblem()) and (ui.hex(C.warn) .. D.formatProblem() .. "|r") or "",
      ev and (ui.hex(C.warn) .. "Dropped over the size limit before the app imported them: " .. (ev.n or 0) .. " scan(s), " .. (ev.rows or 0) .. " listings (last " .. ns.ago(ns.now() - (ev.t or 0)) .. ")|r") or "",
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

ns.homePages = { Home = P[1], Scan = P[2], Farm = P[3], Route = P[4], More = P[5] }

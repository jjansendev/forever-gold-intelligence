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
-- when the page's width changes. Returns shift(dy): move the block down by dy px (a banner above it).
local function tiles(p, stats, per, top, minW)
  local off = 0
  local function place()
    local w = p:GetWidth() or 0
    local tw = (w > 1) and math.max(minW or 110, math.min(172, math.floor((w - (per - 1) * 8) / per))) or 172
    for i, s in ipairs(stats) do
      s:SetWidth(tw)
      s:ClearAllPoints()
      s:SetPoint("TOPLEFT", ((i - 1) % per) * (tw + 8), top + off - math.floor((i - 1) / per) * 62)
    end
  end
  place()
  p:HookScript("OnSizeChanged", place)
  return function(dy) if dy ~= off then off = dy; place() end end
end

-- One line per house in the app's data: how old its newest scan is, fresh / ageing / stale, and whether it
-- is the house you stand at. { { kind, name, age, color, word, here, notCurrent, unverified, text } ... }
local HOUSE_ORDER = { "horde", "alliance", "neutral" }
local HOUSE_NAME = { horde = "Horde", alliance = "Alliance", neutral = "Neutral" }
function ns.houseFreshness()
  local out = {}
  if not D.ok() or type(GoldIntelData.markets) ~= "table" then return out end
  local here, mine = D.currentKind(), D.playerKind()
  for _, kind in ipairs(HOUSE_ORDER) do
    if type(GoldIntelData.markets[kind]) == "table" then
      local age, noCur, uv = D.age(kind), D.noCurrentScan(kind), D.unverified(kind)
      local col, word = ui.freshness(age, noCur)
      if uv and col == C.good then col = C.warn end
      local where = kind == here and (ns.scan.ahOpen and "you are here" or (kind == mine and "your faction's" or nil)) or nil
      local text = ui.hex(C.text) .. HOUSE_NAME[kind] .. " AH|r  " .. ui.hex(col)
        .. (age and (word .. " · scanned " .. ns.ago(age)) or "no scan in the app's data yet") .. "|r"
        .. (age and noCur and (ui.hex(C.muted) .. " · no current prices (valued from medians)|r") or "")
        .. (uv and (ui.hex(C.warn) .. " · unverified house " .. uv .. "|r") or "")
        .. (where and (ui.hex(C.dim) .. " · " .. where .. "|r") or "")
        .. (D.creditSuffix() ~= "" and (ui.hex(C.dim) .. D.creditSuffix() .. "|r") or "")
      out[#out + 1] = { kind = kind, name = HOUSE_NAME[kind], age = age, color = col, word = word, here = kind == here,
                        notCurrent = noCur, unverified = uv, text = text }
    end
  end
  return out
end

-- Overview: what matters now + the save banner
local HOME_TILES_TOP, FRESH_H = -40, 14
P[1] = {
  build = function(p)
    p.banner = CreateFrame("Frame", nil, p)
    p.banner:SetPoint("TOPLEFT")
    p.banner:SetPoint("TOPRIGHT")
    p.banner:SetHeight(30)
    local bbg = p.banner:CreateTexture(nil, "BACKGROUND")
    bbg:SetAllPoints()
    ui.paint(bbg, ui.tint(C.warn, 0.12))
    p.bannerText = ui.text(p.banner, "small", C.text)
    p.bannerText:SetPoint("LEFT", 8, 0)
    p.save = ui.button(p.banner, "Save now", 90, 22, "primary")
    p.save:SetPoint("RIGHT", -4, 0)
    p.bannerText:SetPoint("RIGHT", p.save, "LEFT", -8, 0)
    p.bannerText:SetWordWrap(false)
    p.save:SetScript("OnClick", function() ns.askSave() end)
    p.save:SetTip("Save now", "Reloads your UI for a moment: WoW writes your data for the Gold Intel app and loads its newest prices.")
    -- gold and the data age are in the window's top line and the house lines below: the tiles are the rest
    p.stats = {}
    local labels = { "Last AH scan", "Sales (7 days)", "Undercut", "Farming" }
    for i, l in ipairs(labels) do
      p.stats[i] = ui.stat(p, l, 130, 54)
    end
    p.tile = { scan = p.stats[1], sales = p.stats[2], undercut = p.stats[3], farming = p.stats[4] }
    p.shiftTiles = tiles(p, p.stats, 4, HOME_TILES_TOP, 100)
    -- data freshness: one line per house in the app's data
    p.fresh = {}
    for i = 1, #HOUSE_ORDER do
      local fs = ui.text(p, "small", C.muted)
      fs:SetWordWrap(false)
      fs:Hide()
      p.fresh[i] = fs
    end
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
    p.dealsTitle:SetWordWrap(false)
    p.deals = ui.list(p, ui.ROW_H, { empty = "No deals in the latest data. The app refreshes them as prices change.",
                               hint = "Click: details here (and a search at the Auction House)", columns = true })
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
    p.shiftTiles(yOff)
    -- while a row's details are open (the panel above the action bar) the tiles fold away, so the list
    -- keeps its rows in a short window
    local folded = ns.shell.detail and ns.shell.detail() ~= nil
    for _, s in ipairs(p.stats) do s:SetShown(not folded) end
    -- the house lines, then the board's title and list under them
    local fresh = ns.houseFreshness()
    local y = HOME_TILES_TOP + yOff - (folded and 0 or 60)
    for i, fs in ipairs(p.fresh) do
      local f = fresh[i]
      fs:SetShown(f ~= nil)
      if f then
        fs:ClearAllPoints()
        fs:SetPoint("TOPLEFT", 0, y)
        fs:SetPoint("TOPRIGHT", 0, y)
        fs:SetText(f.text)
        y = y - FRESH_H
      end
    end
    if #fresh == 0 then
      p.fresh[1]:ClearAllPoints()
      p.fresh[1]:SetPoint("TOPLEFT", 0, y)
      p.fresh[1]:SetPoint("TOPRIGHT", 0, y)
      p.fresh[1]:SetText(ui.hex(C.warn) .. "No price data from the app yet|r: let the app run, then Save now.")
      p.fresh[1]:Show()
      y = y - FRESH_H
    end
    p.freshShown = math.max(1, #fresh)
    y = y - 6
    p.dealsTitle:SetPoint("TOPLEFT", 0, y)
    p.dealsTitle:SetPoint("TOPRIGHT", -172, y)           -- ends before Skip and Start / Stop session
    p.deals:SetPoint("TOPLEFT", 0, y - 16)
    p.guideBtn:ClearAllPoints(); p.guideBtn:SetPoint("TOPRIGHT", p, "TOPRIGHT", 0, y + 4)
    p.skipBtn:ClearAllPoints(); p.skipBtn:SetPoint("RIGHT", p.guideBtn, "LEFT", -4, 0)
    p.guideBtn:Hide(); p.skipBtn:Hide()

    local c = ns.char() or {}
    local ls = lastScan()
    local cd = ns.scanCooldown()
    p.tile.scan:Set(ls and ns.ago(ns.now() - (ls.tEnd or ls.t)) or "never",
      cd > 0 and string.format("next in %dm %ds", math.floor(cd / 60), cd % 60) or "full scan available")
    local sold, net = 0, 0
    for _, s in ipairs(c.sales or {}) do
      if ns.now() - (s.t or 0) < 7 * 86400 then sold, net = sold + 1, net + (s.net or 0) end
    end
    p.tile.sales:Set(sold > 0 and ns.money(net) or "none yet", sold > 0 and (sold .. " sale" .. (sold == 1 and "" or "s")) or "read when you open your mail")
    local uc, mt = 0, 0                    -- the badge's count (GB-134): undercut + matched, here
    if ns.undercutCount then uc, mt = ns.undercutCount() end
    local u = uc + mt
    p.tile.undercut:Set(u > 0 and (u .. " item" .. (u == 1 and "" or "s")) or "none",
      u > 0 and (mt > 0 and (uc .. " undercut, " .. mt .. " matched here") or "here: see My auctions") or "at this house",
      u > 0 and C.warn or C.text)
    local s = ns.session
    p.tile.farming:Set(s and fmtTime(ns.now() - s.startT) or "idle", s and (s.zone or "") or "start a session on the Farming tab",
      s and C.good or C.text)

    local rows = {}
    -- the house you stand at (the Neutral one at Gadgetzan), as Buy > Deals: a click sets a buy limit there
    -- (TAB-GAMEA-001: the faction house's deals set limits from the wrong house's prices)
    local here = D.currentKind()
    local m = D.market(here)
    if m and type(m.opp) == "table" and #m.opp > 0 then
      p.dealsTitle:SetText("BEST TRADES HERE · start here first · board rank shown · estimates")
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
      p.deals:SetColumns(ns.shell.BOARD_COLUMNS)
      p.deals:SetRows(rows, true)
      return
    end
    p.dealsTitle:SetText("BEST DEALS AT YOUR AUCTION HOUSE")
    for _, d in ipairs(m and m.deals or {}) do
      local t = D.rowTrust(d, here)
      local badge = t and ns.trustBadge(t) or ""
      local name = d.n ~= "" and d.n or ns.itemName(d.id)
      local cost = (d.b or 0) * (d.u or 1)
      rows[#rows + 1] = { id = d.id, left = ((d.pv or (t and t.vd ~= "ok")) and "~ " or "") .. name,
                          right = "buy <= " .. ns.money(d.b) .. "   " .. ui.signed(d.p)
                            .. (badge ~= "" and ("  " .. badge) or ""),
                          cells = ns.shell.tradeCells(d.b, d.s, d.p, cost, t),
                          onClick = function()        -- with the app's quantity (GB-005)
                            local lines = { { "Buy <=", ns.money(d.b) } }
                            if d.s then lines[#lines + 1] = { "Sell ~", ns.money(d.s) } end
                            lines[#lines + 1] = { "Profit", ui.signed(d.p) }
                            if cost > 0 and d.p then lines[#lines + 1] = { "ROI", ui.signedPct(d.p / cost) } end
                            if d.u then lines[#lines + 1] = { "Units", tostring(d.u) } end
                            if badge ~= "" then lines[#lines + 1] = { "Confidence", badge } end
                            local shown = ns.shell.showDetail({
                              page = "Home", id = d.id, title = name, tag = "Flip", lines = lines,
                              plan = "Buy " .. (d.u and (d.u .. " ") or "") .. "at or below " .. ns.plainMoney(d.b) .. (d.s and (", relist at about " .. ns.plainMoney(d.s)) or "") .. ".",
                              cart = (d.b and d.b > 0) and { id = d.id, q = d.u or 1, max = d.b, at = here, group = "flip", sell = d.s, to = here } or nil,
                              search = (d.b and d.b > 0) and { id = d.id, max = d.b, want = d.u } or nil })
                            if ns.scan.ahOpen then return ns.ah.search(d.id, d.b, d.u) end
                            if not shown then ns.print("Open the Auction House, then click the deal again.") end
                          end }
    end
    p.deals:SetColumns(ns.shell.TRADE_COLUMNS)
    p.deals:SetRows(rows, true)
  end,
  tick = true,
}

-- The app's Opportunities board (GoldIntelData markets[kind].opp, companion/datafile.py opportunity_rows): the
-- house's best trades across every strategy, most gold per day first. Rows you can start here (bought at this
-- house or from a vendor) come first. A click shows the trade in the window's detail panel (its plan, numbers,
-- Add to cart and Search); a row you can start here with a price limit is also searched, with the planned
-- quantity, when the Auction House is open (one press, one search). With the window hidden the plan goes to chat.
local OPP_TAG = { f = "Flip", x = "N⇄F", c = "Craft", d = "DE", v = "Vendor", a = "To vendor", s = "Swing", u = "Shuffle" }
local HOUSE_LETTER = { neutral = "n", alliance = "a", horde = "h" }
local LETTER_HOUSE = { n = "neutral", a = "alliance", h = "horde" }
-- the board's kind -> the cart group (as the guided session labels its lines: Selling.lua GUIDE_GROUP)
local OPP_GROUP = { f = "flip", x = "cross", d = "disenchant", a = "vendor", s = "swing", u = "shuffle" }
function ns.plainMoney(c) return (ns.money(c):gsub("|c%x%x%x%x%x%x%x%x", ""):gsub("|r", "")) end

-- what the detail panel shows for a board row (Shell.lua Sh.showDetail)
function ns.oppDetail(o, here)
  here = here or D.currentKind()
  local mine = HOUSE_LETTER[here] or "?"
  local canStart = o.at == mine or o.at == "v"
  local limit = type(o.b) == "number" and o.b > 0
  local qty = type(o.q) == "number" and o.q >= 1 and math.floor(o.q) or nil
  local at = LETTER_HOUSE[o.at or ""]
  local cost = limit and qty and o.b * qty or nil
  local lines = {}
  if limit then lines[#lines + 1] = { "Buy <=", ns.money(o.b) .. (qty and (" x" .. qty) or "") } end
  lines[#lines + 1] = { "Expected profit (est.)", ns.signedOr(o.p) }
  if cost and cost > 0 and tonumber(o.p) then lines[#lines + 1] = { "ROI", ui.signedPct(o.p / cost) } end
  lines[#lines + 1] = { "Per day (est.)", ns.signedOr(o.g) }
  lines[#lines + 1] = { "Sold in", o.dy and ("~" .. tostring(o.dy) .. " d") or "n/a" }
  lines[#lines + 1] = { "Worst likely", ns.signedOr(o.w) }
  lines[#lines + 1] = { "Confidence", ns.oppConfText(o) }
  local spec = { page = "Home", id = (o.k ~= "c") and o.id or nil, title = (o.n ~= "" and o.n) or ns.itemName(o.id), tag = OPP_TAG[o.k] or "?",
                 lines = lines, plan = tostring(o.pl or "") }
  if o.k == "c" then spec.icon = "Interface\\Icons\\Trade_Alchemy" end        -- a recipe, not an item
  if limit and qty and at and OPP_GROUP[o.k] then
    spec.cart = { id = o.id, q = qty, max = o.b, at = at, group = OPP_GROUP[o.k],
                  to = o.k == "a" and "vendor" or (o.k == "d" and "" or LETTER_HOUSE[o.to or ""] or "") }
  end
  if limit and at then
    if canStart then spec.search = { id = o.id, max = o.b, want = qty }
    else spec.searchWhy = "This trade is bought at the " .. HOUSE_NAME[at] .. " Auction House: search it there." end
  end
  return spec
end

-- a profit / loss with its sign and colour; a missing figure says so ("n/a"), never a made-up 0
function ns.signedOr(c)
  if tonumber(c) == nil then return ui.hex(C.muted) .. "n/a|r" end
  return ui.signed(c)
end

-- how old a board row's data is now (s): its age when the file was written (ag, minutes) plus the file's age; nil when
-- the app sent none. Stale: the app said so (st = 1) or the age is past the 12 h a scan stays current.
function ns.oppAge(o) return tonumber(o.ag) and D.rowAge(tonumber(o.ag)) or nil end
function ns.oppStale(o)
  if o.st == 1 then return true end
  local a = ns.oppAge(o)
  return (a and a > D.LIVE_MAX) and true or false
end

-- A board row's confidence in the dashboard's words (cf = conf_effective, aged to when the file was written):
-- "Medium 62% · 20 min ago"; stale data keeps its word but never reads as live: "Medium 40% · stale 3 d old";
-- no figure from the app: "Unrated" (never a made-up 0%)
function ns.oppConfText(o)
  local cf = tonumber(o.cf)
  local age = ns.oppAge(o)
  local stale = ns.oppStale(o)
  local word = ui.confLevel(cf and cf / 100 or nil, stale)
  local head = word .. (cf and (" " .. cf .. "%") or "")
  if stale then return head .. " · stale" .. (age and (" " .. ui.ageWords(age)) or "") end
  return head .. (age and (" · " .. ui.ageWords(age)) or "")
end

-- the limits a row fails (the app's eligibility gates, nx letters), in the dashboard's words (web Desk "Why not")
local GATE_WORDS = { f = "prices are stale (rescan the house)", c = "confidence below your minimum", d = "takes longer to sell than your limit",
                     g = "costs more than your gold", s = "needs too much of your gold in one trade",
                     b = "bought where none of your characters trades", o = "sells where none of your characters trades",
                     r = "needs a recipe you don't know", l = "needs a higher level", k = "loses money after your risk setting",
                     p = "shows no profit" }
function ns.oppLimits(o)
  if type(o.nx) ~= "string" or o.nx == "" then return nil end
  local out = {}
  for ch in string.gmatch(o.nx, ".") do out[#out + 1] = GATE_WORDS[ch] or "fails one of your limits" end
  return table.concat(out, "; ")
end

-- The Home board: the rows of the app's Opportunities board in its order (gold per day), the same rows and ids as the
-- dashboard's Trading Desk. Per row: the board rank, the strategy tag (cyan: market intelligence), the item, and the
-- columns Buy <=, Expected (estimate, signed), Worst likely (signed), Per day (signed), Days and the confidence chip
-- (High / Med / Low; stale capped at amber). The Desk's "Best actions now" carry "Best N" in gold; a row outside your limits says
-- so (amber) with the reasons in its tooltip. Stale rows get the amber edge. Rows you can start here come first (so the
-- list is not in board order: the title says so, and every row keeps its board rank).
function ns.homeOppRows(list, here)
  local mine = HOUSE_LETTER[here] or "?"
  local startHere, elsewhere = {}, {}
  for i, o in ipairs(list) do
    if type(o) == "table" and type(o.id) == "number" then
      local e = { o = o, rank = tonumber(o.rk) or i }
      if o.at == mine or o.at == "v" then startHere[#startHere + 1] = e else elsewhere[#elsewhere + 1] = e end
    end
  end
  local rows = {}
  local function add(e, canStart)
    local o, rank = e.o, e.rank
    local tag = OPP_TAG[o.k] or "?"
    local stale = ns.oppStale(o)
    local limits = ns.oppLimits(o)
    local best = tonumber(o.ba)
    local left = ui.hex(C.dim) .. rank .. "|r " .. (best and (ui.hex(C.gold) .. "Best " .. best .. "|r ") or "")
      .. ui.hex(C.intel) .. tag .. "|r  " .. ((o.n ~= "" and o.n) or ns.itemName(o.id))
    if not canStart then left = left .. ui.hex(C.muted) .. " (buy at " .. (({ n = "Neutral", a = "Alliance", h = "Horde" })[o.at or ""] or "?") .. ")|r" end
    if limits then left = left .. ui.hex(C.warn) .. " · outside your limits|r" end
    local risky = tonumber(o.w) ~= nil and o.w < 0
    local right = ns.signedOr(o.g) .. ui.hex(C.muted) .. "/day|r  " .. tostring(o.dy or "?") .. "d"
      .. (risky and (ui.hex(C.warn) .. "  risky|r") or "")
    local cf = tonumber(o.cf)
    local age = ns.oppAge(o)
    local chip = ui.confChip(cf and cf / 100 or nil, age, stale, true)
    local function money2(v) if tonumber(v) == nil then return ns.signedOr(v) end; return { ui.signed(v), ui.signed(v, true) } end
    local cells = { profit = money2(o.p), worst = money2(o.w), day = money2(o.g),
                    days = ui.hex(risky and C.warn or C.text) .. tostring(o.dy or "?") .. "d|r", conf = chip }
    if type(o.b) == "number" and o.b > 0 then cells.buy = { ns.money(o.b), ns.tabs.moneyShort(o.b) } end
    local card = { { "Plan", tostring(o.pl or "") }, { "Board rank", "#" .. rank .. " of the app's board (gold per day)" } }
    if best then card[#card + 1] = { "Best actions now", "#" .. best .. " on the Trading Desk" } end
    card[#card + 1] = { "Expected profit (est.)", ns.signedOr(o.p) }
    card[#card + 1] = { "Worst likely", ns.signedOr(o.w) }
    card[#card + 1] = { "Per day (est.)", ns.signedOr(o.g) }
    card[#card + 1] = { "Days until sold", tostring(o.dy or "?") }
    card[#card + 1] = { "Confidence", ns.oppConfText(o) }
    local tip = {}
    if limits then tip[#tip + 1] = ui.hex(C.warn) .. "Outside your limits: " .. limits .. ".|r" end
    if stale then tip[#tip + 1] = ui.hex(C.warn) .. "Stale: the prices behind this row are past the 12 h a scan stays current. Rescan before acting.|r" end
    if risky then tip[#tip + 1] = ui.hex(C.warn) .. "Risky: the worst likely outcome is a loss.|r" end
    tip[#tip + 1] = "Estimates from the app's data, not a guarantee."
    if type(o.ri) == "string" then tip[#tip + 1] = ui.hex(C.dim) .. "App id: " .. o.ri .. "|r" end
    rows[#rows + 1] = {
      id = (o.k == "c") and nil or o.id, left = left, right = right, cells = cells, rank = rank, best = best, ri = o.ri,
      stale = stale, limits = limits, edge = (not stale and best) and C.gold or nil,
      card = card, tip = tip,
      onClick = function()
        -- the details in the window; the search (one press, one request) as before when it can start here
        local shown = ns.shell.showDetail(ns.oppDetail(o, here))
        if canStart and o.b and o.b > 0 and o.at ~= "v" and ns.scan.ahOpen then
          return ns.ah.search(o.id, o.b, o.q)
        elseif not shown then
          ns.print((OPP_TAG[o.k] or "") .. ": " .. tostring(o.pl or "") .. "  (" .. ns.signedOr(o.p) .. ", ~" .. tostring(o.dy) .. " days, worst likely " .. ns.signedOr(o.w) .. ")")
        end
      end }
  end
  for _, e in ipairs(startHere) do add(e, true) end
  for _, e in ipairs(elsewhere) do add(e, false) end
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
        ns.print(string.format(ui.hex(C.warn) .. "Delete %d stored scan(s) (%d listings) the app has not imported yet?|r Press \"Delete stored scans\" again within 5 seconds to delete them.", n, rows))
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

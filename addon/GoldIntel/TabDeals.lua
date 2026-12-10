-- Deals & flips (audit P5-03; contract: docs/INGAME_TABS.md). The dashboard's Flip & trade lists, per
-- house, as the app computed them (core/goldintel/companion/ingame/deals.py writes GoldIntelData.ext.deals):
--   Flips          #/flips        buy here below "Buy <=", resell here
--   N <-> Faction  #/cross        buy at one house, sell at the other
--   AH > vendor    #/vendorflips  listings under what a vendor pays
--   Vendor > AH    #/vendorflips  unlimited vendor stock that sells on the AH for more
--   Board          #/  (Trading Desk) the app's Opportunities board for the house: every strategy, ranked by gold per day,
--                  with the Desk's "Best actions now" and the rows outside your limits (core data: markets[kind].opp,
--                  the same rows and ids as Home and the dashboard; not this section)
-- Same row ids and numbers as the app (the ids are the app's cart identity: "flip:2589", ...), with the
-- shared trust badge (confidence, basis, age counted from the section's own build time).
-- Actions: Cart (not a press: adds to the in-game cart for the row's buy house) and Search (kind "ah":
-- one AH search per press, at the row's buy house only; it sets the target, so the action bar's Buy, the
-- existing one-press buy, buys under the row's limit). A row click opens the item in the app (never a press).
local _, ns = ...
local T = ns.tabs
local D = ns.data
local ui, C = ns.ui, ns.ui.C

local VIEWS = {
  { key = "flips", label = "Flips", page = "flips",
    empty = "No flips at this house with the app's current data (the app's Flipping page says why items were skipped)." },
  { key = "cross", label = "N <-> Faction", page = "cross",
    empty = "No Neutral <-> Faction flips at 15%+ return (before market impact and the deposit) with the app's current data." },
  { key = "tovendor", label = "AH > vendor", page = "vendorflips",
    empty = "Nothing listed below vendor price in the app's latest full scan of this house." },
  { key = "fromvendor", label = "Vendor > AH", page = "vendorflips",
    empty = "No vendor item currently sells on the AH here for more than it costs." },
  { key = "board", label = "Board", page = "", board = true,
    empty = "The app sent no Opportunities board for this house: let the app update, then Save now." },
}
local HOUSE = { horde = "Horde", alliance = "Alliance", neutral = "Neutral" }
local SHORT = { horde = "H", alliance = "A", neutral = "N" }
local RISK = { l = "low", m = "medium", h = "high" }
local DEMAND = { h = "high", m = "medium", l = "low", n = "none seen", u = "unknown" }
local CHECK_ROI = 3          -- the app marks a return above 300% "check" (often a mistyped listing that's gone)

local function S() return ns.shell.settings() end
local TD = {}
ns.tabDeals = TD

-- "Upcoming: <event> in N days - stock: ..." (nil: no line). Days from today on the realm's clock, from the
-- event's epoch day (e), not the count at build time (d, older apps only); past its sell window (w): no line
-- (TAB-PAR-008)
function TD.eventText(ev)
  if type(ev) ~= "table" or type(ev.n) ~= "string" or not tonumber(ev.d) then return nil end
  local d = tonumber(ev.d)
  if tonumber(ev.e) then d = tonumber(ev.e) - math.floor(ns.now() / 86400) end
  if tonumber(ev.w) and d < 0 and -d >= tonumber(ev.w) then return nil end
  local text = "Upcoming: " .. ev.n .. (d > 0 and (" in " .. d .. (d == 1 and " day" or " days")) or d == 0 and " today" or " (under way)")
  if d > 0 and type(ev.s) == "table" and #ev.s > 0 then text = text .. " - stock: " .. table.concat(ev.s, ", ") .. " (estimate)" end
  return text
end

local function pct(r)
  if r == nil then return "" end
  return string.format("%d%%", math.floor(r * 100 + 0.5))
end

local function appURL(path)
  local base = D.ok() and GoldIntelData.app or "http://127.0.0.1:8765"
  return base .. "/#/" .. path
end

-- the house whose lists show: the one you picked, else the one you stand at / your faction's
local function houseOf(sec)
  local h = S().dealsHouse
  if h and type(sec) == "table" and type(sec.houses) == "table" and sec.houses[h] then return h end
  return D.currentKind()
end

local function listOf(sec, view, house)
  local hs = type(sec) == "table" and type(sec.houses) == "table" and sec.houses[house] or nil
  return type(hs) == "table" and type(hs[view]) == "table" and hs[view] or nil
end

-- where a row is bought: cross rows name it, every other list buys at the house shown
local function buyHouse(r, house) return r.at or house end

-- ── actions ────────────────────────────────────────────────────────────────
-- Add to the in-game cart for the row's buy house (not a press: no AH request). Here it is the shared
-- ns.cartAddLocal; for another house (a Neutral <-> Faction row bought at the other house) the same
-- entry is written for that house, so the cart and the app put it where it is bought.
local function addToCart(r, q, max, at, to, group, sell)
  if not r.item or not max or max <= 0 then return end
  q = math.max(1, q or 1)
  -- the shared add: an item already in the cart for that house (the app's line too) changes that line
  -- (TAB-PAR-004); an edit of an app line keeps the app's group and note
  local c = ns.cartAddLocal(r.item, q, max, at)
  if c and not c.e then c.to, c.g, c.w, c.s = to or "", group, "Deals & flips tab", sell end
  return c
end

-- One AH search for the row's item, with the row's price limit and quantity as the target (the action
-- bar's Buy then buys under it, one press per purchase). Runs only as its own button's press (kind "ah").
local function search(r, max, want)
  local ok = ns.ah.search(r.item, max, want)
  if ok and ns.sell then ns.sell.message = nil end      -- refused: keep the refusal on the bar (GB-071)
  return ok
end

local function canSearch(r, house)
  return ns.scan.ahOpen and r.item ~= nil and buyHouse(r, house) == D.currentKind()
end

-- ── columns and tooltips per list ──────────────────────────────────────────
local function roiCol()
  return { key = "r", label = "ROI", width = 42, prio = 50, align = "RIGHT", text = function(r) return pct(r.r) end,
           color = function(r) return (r.r and r.r >= CHECK_ROI) and C.warn or nil end,
           -- signed and in the profit / loss colour; a "check" return keeps the warning colour
           draw = function(r) if r.r and r.r < CHECK_ROI then return ui.signedPct(r.r) end end }
end
local function money(label, v) return { label, v and ns.money(v) or "n/a" } end

local function flipTip(r, sec)
  local out = { money("Buy at or below", r.b), { "Units", tostring(r.u or "?") }, money("Cost", r.c),
                money("Resale each", r.s), money("AH cut", r.ct), money("Net profit (expected)", r.p) }
  if r.im then out[#out + 1] = money("Market impact (taken off)", r.im) end
  if r.dp then out[#out + 1] = money("Deposit risk (taken off)", r.dp) end
  if r.ds then out[#out + 1] = { "Days to sell (est.)", tostring(r.ds) } end
  if r.rk then out[#out + 1] = { "Risk", RISK[r.rk] or r.rk } end
  if r.lq then out[#out + 1] = { "Liquidity", tostring(r.lq) } end
  if r.pv then out[#out + 1] = "Provisional: under the strategy's usual days of history." end
  return out
end
local function crossTip(r)
  local out = { { "Buy at", HOUSE[r.at] or tostring(r.at) }, { "Sell at", HOUSE[r.to] or tostring(r.to) },
                money("Buy at or below", r.b), money("Cart limit", r.cm), { "Units", tostring(r.u or "?") }, money("Cost", r.c),
                money("Sell at", r.s), money("AH cut", r.ct), money("Profit (expected)", r.p) }
  if r.im then out[#out + 1] = money("Market impact (taken off)", r.im) end
  if r.dp then out[#out + 1] = money("Deposit risk (taken off)", r.dp) end
  if r.dm then out[#out + 1] = { "Demand (sell side)", (DEMAND[r.dm] or r.dm) .. (r.dd and (" · ~" .. r.dd .. "/day") or "") } end
  if r.rk then out[#out + 1] = { "Risk", RISK[r.rk] or r.rk } end
  if r.th then out[#out + 1] = "No demand evidence at the selling house: the profit is theoretical." end
  if r.r and r.r >= CHECK_ROI then out[#out + 1] = "Unusually high return: check the listing in game before buying." end
  return out
end
local function toVendorTip(r)
  return { { "Units", tostring(r.u or "?") }, money("Cheapest", r.ch), money("Buy up to", r.b), money("Vendor pays", r.vs),
           money("Cost", r.c), money("Profit", r.p), "Others may buy these first: the listings are from the app's latest full scan." }
end
local function fromVendorTip(r)
  local out = { money("Vendor price", r.vp), money("Sells on the AH for", r.s), money("Profit each", r.pu),
                { "Sells per day (est.)", tostring(r.sd or "?") }, money("Profit per day*", r.pd),
                { "Stock to buy", tostring(r.su or "?") } }
  if r.sy then out[#out + 1] = { "Stock listed", r.sy .. " days" } end
  if r.w then out[#out + 1] = "Check the item page in the app before stocking up (see the app's note)." end
  out[#out + 1] = "* at 25% of the sales (or your measured share). Buy from the vendor, then post here."
  return out
end

-- ── the board (core data, markets[kind].opp: companion/datafile.py opportunity_rows) ─────────────────────
-- One view row per board row, made once per data file (the file only changes at /reload): the board rank (its place,
-- or rk), the strategy tag, the signed estimates and the chip. No cf / ag on the view row: the board's age counts from
-- the data file (UI.lua ns.oppAge), not this section. Staleness is never cached: the file keeps ageing while the game
-- runs, so the chip, the tooltip and the amber edge (T.rowStale via staleOf) ask ns.oppStale at draw time.
local OPP_TAG = { f = "Flip", x = "N<>F", c = "Craft", d = "DE", v = "Vendor", a = "To vendor", s = "Swing", u = "Shuffle" }
local boardMemo = setmetatable({}, { __mode = "k" })
-- is a board view row stale now (the app's st = 1, or its age past the 12 h a scan stays current)?
local function boardStale(r) return ns.oppStale(r.o) end
function TD.boardRows(house)
  local m = D.market(house)
  local list = m and type(m.opp) == "table" and m.opp or nil
  if not list then return nil end
  local hit = boardMemo[list]
  if hit then return hit end
  local rows = {}
  for i, o in ipairs(list) do
    if type(o) == "table" and type(o.id) == "number" then
      rows[#rows + 1] = { o = o, item = o.k ~= "c" and o.id or nil, n = (o.n ~= "" and o.n) or ns.itemName(o.id),
                          rank = tonumber(o.rk) or i, ba = tonumber(o.ba), tag = OPP_TAG[o.k] or "?", p = o.p, w = o.w, g = o.g,
                          dy = o.dy, conf = tonumber(o.cf), staleOf = boardStale, ri = o.ri, b = o.b, q = o.q,
                          limits = ns.oppLimits(o) }
    end
  end
  boardMemo[list] = rows
  return rows
end
local function boardChip(r, short)
  return ui.confChip(r.conf and r.conf / 100 or nil, ns.oppAge(r.o), boardStale(r), short)
end
local function boardTip(r)
  local out = { { "Plan", tostring(r.o.pl or "") }, { "Board rank", "#" .. r.rank .. " (gold per day)" } }
  if r.ba then out[#out + 1] = { "Best actions now", "#" .. r.ba .. " on the Trading Desk" } end
  out[#out + 1] = { "Expected profit (est.)", ui.pnl(r.p) }
  out[#out + 1] = { "Worst likely", ui.pnl(r.w) }
  out[#out + 1] = { "Per day (est.)", ui.pnl(r.g) }
  out[#out + 1] = { "Confidence", ns.oppConfText(r.o) }
  if r.limits then out[#out + 1] = ui.hex(C.warn) .. "Outside your limits: " .. r.limits .. ".|r" end
  if boardStale(r) then out[#out + 1] = ui.hex(C.warn) .. "Stale: past the 12 h a scan stays current. Rescan before acting.|r" end
  out[#out + 1] = "Estimates from the app's data, not a guarantee."
  if r.ri then out[#out + 1] = ui.hex(C.dim) .. "App id: " .. r.ri .. "|r" end
  return out
end

local function makeTable(pg, v)
  local house = function() return houseOf(pg.sec) end
  local cols, actions, tooltip, sort
  local openApp = { label = "App", kind = "open", width = 40, tip = "The link to this item in the app",
                    run = function(r) ns.shell.showURL(appURL("item/" .. tostring(r.item)), ns.itemName(r.item)) end }
  if v.key == "flips" then
    sort = { key = "p", desc = true }
    -- narrow tables drop ROI, then Units, then Trust (all stay in the row tooltip); prio: higher stays longer
    cols = { T.col.item("Item"), T.col.money("b", "Buy <=", 66, 85), T.col.number("u", "Units", 36, 60), T.col.profit("p", "Profit", 70, 95),
             roiCol(), T.col.trust(nil, nil, 70) }
    tooltip = flipTip
    actions = {
      { label = "Cart", kind = "cart", width = 40, tip = "Add to your cart for this house (up to the Buy <= price)",
        run = function(r) addToCart(r, r.u, r.b, house(), house(), "flip", r.s) end, enabled = function(r) return r.b ~= nil end },
      { label = "Search", kind = "ah", width = 52, tip = "Search the AH for it (one search). Then Buy buys under the limit.",
        run = function(r) search(r, r.b, r.u) end, enabled = function(r) return canSearch(r, house()) end },
    }
  elseif v.key == "cross" then
    sort = { key = "p", desc = true }
    cols = { T.col.item("Item"), { key = "at", label = "Route", width = 40, prio = 80, text = function(r) return (SHORT[r.at] or "?") .. " > " .. (SHORT[r.to] or "?") end },
             T.col.money("b", "Buy <=", 66, 85), T.col.number("u", "Units", 36, 60), T.col.profit("p", "Profit", 70, 95), roiCol(), T.col.trust(nil, nil, 70) }
    tooltip = crossTip
    actions = {
      { label = "Cart", kind = "cart", width = 40, tip = "Add to your cart for the house you buy it at (the app's cart limit)",
        run = function(r) addToCart(r, r.u, r.cm or r.b, r.at, r.to, "cross", r.s) end, enabled = function(r) return (r.cm or r.b) ~= nil end },
      { label = "Search", kind = "ah", width = 52, tip = "Search the AH for it (one search), at the house you buy it at",
        run = function(r) search(r, r.cm or r.b, r.u) end, enabled = function(r) return canSearch(r, house()) end },
    }
  elseif v.key == "tovendor" then
    sort = { key = "p", desc = true }
    cols = { T.col.item("Item"), T.col.number("u", "Units", 36, 60), T.col.money("b", "Buy <=", 66, 85), T.col.money("vs", "Vendor", 66, 75),
             T.col.profit("p", "Profit", 70, 95), T.col.trust(nil, nil, 70) }
    tooltip = toVendorTip
    actions = {
      { label = "Cart", kind = "cart", width = 40, tip = "Add to your cart for this house (to sell to a vendor)",
        run = function(r) addToCart(r, r.u, r.b, house(), "vendor", "vendor", r.vs) end, enabled = function(r) return r.b ~= nil end },
      { label = "Search", kind = "ah", width = 52, tip = "Search the AH for it (one search). Then Buy buys under the limit.",
        run = function(r) search(r, r.b, r.u) end, enabled = function(r) return canSearch(r, house()) end },
    }
  elseif v.board then
    sort = { key = "rank", desc = false }
    local function signedCol(key, label, width, prio)
      local c = T.col.profit(key, label, width, prio)
      c.text = function(r) local x = tonumber(r[key]); return x and ns.money(x) or "n/a" end
      return c
    end
    cols = { T.col.item("Item"), { key = "rank", label = "#", width = 26, keep = true, align = "RIGHT", text = function(r) return tostring(r.rank) end,
               value = function(r) return r.rank end,
               draw = function(r) return r.ba and (ui.hex(C.gold) .. r.rank .. "|r") or (ui.hex(C.dim) .. r.rank .. "|r") end },
             { key = "tag", label = "Strategy", width = 54, prio = 45, color = function() return C.intel end,
               text = function(r) return (r.ba and ("Best " .. r.ba .. " ") or "") .. r.tag end,
               draw = function(r) return (r.ba and (ui.hex(C.gold) .. "B" .. r.ba .. "|r ") or "") .. ui.hex(C.intel) .. r.tag .. "|r" end },
             signedCol("p", "Expected", 66, 85), signedCol("w", "Worst", 62, 55), signedCol("g", "Per day", 66, 90),
             { key = "dy", label = "Days", width = 34, prio = 30, align = "RIGHT", text = function(r) return r.dy and (tostring(r.dy) .. "d") or "n/a" end,
               value = function(r) return tonumber(r.dy) end },
             { key = "conf", label = "Conf", width = 58, min = 40, prio = 80, align = "RIGHT",
               text = function(r) local _, t = boardChip(r, false); return t end, value = function(r) return r.conf end,
               draw = function(r) local full = boardChip(r, false); return full, (boardChip(r, true)) end,
               color = function(r) return r.limits and C.warn or nil end } }
    tooltip = boardTip
    local function startHere(r)
      local mine = ({ horde = "h", alliance = "a", neutral = "n" })[D.currentKind()]
      return r.o.at == mine
    end
    actions = {
      { label = "Cart", kind = "cart", width = 40, tip = "Add this trade's quantity and price limit to your cart for the house you buy it at",
        run = function(r)
          local sp = ns.oppDetail(r.o, D.currentKind())
          local c = sp and sp.cart
          if c then ns.cartAddLocal(c.id, c.q, c.max, c.at, c.group, nil, c.to) end
        end,
        enabled = function(r) local sp = ns.oppDetail(r.o, D.currentKind()); return sp and sp.cart ~= nil end },
      { label = "Search", kind = "ah", width = 52, tip = "Search the AH for it (one search) with its price limit and quantity. Then Buy buys under the limit.",
        run = function(r) search({ item = r.o.id }, r.o.b, r.o.q) end,
        enabled = function(r) return ns.scan.ahOpen and r.item ~= nil and type(r.o.b) == "number" and r.o.b > 0 and startHere(r) end },
    }
  else
    sort = { key = "pd", desc = true }
    cols = { T.col.item("Item"), T.col.money("vp", "Vendor", 62, 85), T.col.money("s", "Sells for", 66, 80),
             { key = "sd", label = "/day", width = 36, prio = 55, align = "RIGHT" }, T.col.profit("pd", "Profit/d", 70, 95), T.col.trust(nil, nil, 70) }
    tooltip = fromVendorTip
    actions = { openApp }        -- bought from a vendor: nothing to search or buy on the AH
  end
  local tb = T.table(pg.body, {
    sortId = "tab:TabDeals:" .. v.key, sort = sort, empty = v.empty, columns = cols, tooltip = tooltip, actions = actions,
    trust = not v.board,                 -- the board's own lines (its age counts from the data file, not this section)
    hint = "Click: the item in the app",
    onClick = function(r) if r.item then ns.shell.showURL(appURL("item/" .. tostring(r.item)), ns.itemName(r.item)) end end,
  })
  tb:SetPoint("TOPLEFT", 0, -28)
  tb:SetPoint("BOTTOMRIGHT")
  return tb
end

local function viewIndex()
  local k = S().dealsView
  for i, v in ipairs(VIEWS) do if v.key == k then return i end end
  return 1
end

local function houseList(sec)
  local out = {}
  for _, k in ipairs({ "horde", "alliance", "neutral" }) do
    if type(sec) == "table" and type(sec.houses) == "table" and sec.houses[k] then out[#out + 1] = k end
  end
  return out
end

T.register({
  key = "TabDeals", label = "Deals & flips", icon = "Interface\\Icons\\INV_Misc_Bag_10", order = 10,
  ext = "deals", versions = { 1 },
  staleAfter = 6 * 3600,               -- listings move: past 6 h the banner says to let the app update
  build = function(pg)
    pg.lists = {}
    local names = {}
    for i, v in ipairs(VIEWS) do names[i] = v.label end
    pg.viewBar = ui.tabs(pg.body, names, function(i)
      S().dealsView = VIEWS[i].key
      ns.shell.refresh()
    end)
    pg.viewBar:SetPoint("TOPLEFT")
    pg.viewBar:SetPoint("RIGHT", -120, 0)
    -- the house shown: the one you stand at, or click to look at another
    pg.houseChip = ui.chip(pg.body, "", function()
      local hs = houseList(pg.sec)
      if #hs == 0 then return end
      local cur, nextH = houseOf(pg.sec), hs[1]
      for i, h in ipairs(hs) do if h == cur then nextH = hs[i % #hs + 1] end end
      S().dealsHouse = (nextH ~= D.currentKind()) and nextH or nil
      ns.shell.refresh()
    end)
    pg.houseChip:SetPoint("TOPRIGHT", 0, -2)
    pg.houseChip.tip = "The house these lists are for. Click for another house; Search only works at the house you buy at."
    for i, v in ipairs(VIEWS) do pg.lists[i] = makeTable(pg, v) end
  end,
  refresh = function(pg, sec)
    pg.sec = sec
    local idx = viewIndex()
    pg.viewBar:Select(idx, true)
    local house = houseOf(sec)
    pg.houseChip:SetText((HOUSE[house] or house) .. (house == D.currentKind() and " (here)" or ""))
    pg.houseChip:SetOn(S().dealsHouse ~= nil)
    local shown, total, extra = 0, 0, {}
    -- the nearest raid event and materials at or below their usual price here (the app's Events page)
    local ev = type(sec) == "table" and type(sec.ev) == "table" and type(sec.ev[house]) == "table" and sec.ev[house] or nil
    local evText = TD.eventText(ev)
    for i, v in ipairs(VIEWS) do
      local tb = pg.lists[i]
      local L = listOf(sec, v.key, house)
      if v.board then
        local br = TD.boardRows(house)
        L = br and { rows = br } or nil
      end
      local rows = L and type(L.rows) == "table" and L.rows or {}
      if v.board then
        tb.opts.empty = v.empty
      elseif not L then tb.opts.empty = "The app wrote no " .. v.label .. " list for the " .. (HOUSE[house] or house) .. " house."
      elseif L.err then tb.opts.empty = "The app couldn't build this list (the app's log has the details)."
      elseif #rows == 0 and L.why and L.why ~= "" then tb.opts.empty = L.why
      else tb.opts.empty = v.empty end
      tb:SetRows(rows, sec)
      tb:SetShown(i == idx)
      if i == idx then
        shown, total = #rows, tonumber(L and L.total) or #rows
        extra[#extra + 1] = HOUSE[house] or house
        if L and L.sh then extra[#extra + 1] = "short history" end
      end
    end
    if evText then extra[#extra + 1] = evText end
    return shown, total, table.concat(extra, " · ")
  end,
  -- the action bar: the existing one-press Buy once a Search found listings under the row's limit
  action = function(pg, sec)
    local S2 = ns.sell
    if ns.scan.ahOpen and ((S2 and S2.buy) or ns.buyPlan()) then
      local label = (S2 and S2.buy and S2.buy.state == "quoted") and "Confirm buy" or "Buy"
      return label, true, ns.buyNext, "Save now", true, ns.askSave, ns.ah.status and ns.ah.status() or ""
    end
    return "Save now", true, ns.askSave, nil, nil, nil,
      (ns.scan.ahOpen and "Search a row, then Buy buys under its limit (one press each). " or "Open the Auction House to search and buy. ")
        .. T.ageText(sec, 6 * 3600) .. "."
  end,
})

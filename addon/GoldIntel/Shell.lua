-- The Gold Intel window: one place for everything.
--   header      title, character, gold, this house's data age (fresh / ageing / stale), what's waiting to be
--               saved, compact and close buttons: one line
--   badges      this session, sold today, listed, undercut, cart (click to jump)
--   detail      a row's plan and numbers with its actions (Add to cart, Search), above the action bar
--   sidebar     Home, Buy, Cart, Sell, My auctions, Snipe, Scan, Farm, Route, Settings
--   page        Home/Scan/Farm/Route/Settings come from UI.lua; the AH lists from AHPanel.lua,
--               with search, filter chips, sorting, hover cards and a right-click menu
--   action bar  the one next thing to do on this page (one press per action), a second button,
--               a status line and a progress bar
-- At the Auction House it lives on its own tab of Blizzard's window, hidden until you click the tab
-- (Options: ahTab). With that off, or where no tab can be added, it docks beside the AH when the AH opens
-- and goes back where it was when it closes (ahPanel).
-- Compact mode shrinks it to the header, badges and action bar.
local _, ns = ...
local ui, C = ns.ui, ns.ui.C
local D = ns.data
local A = ns.ah

local Sh = {}
ns.shell = Sh

local W, H = 700, 500                      -- the default size; yours is remembered (Windows.lua)
local MIN_W = 600
local NAV_W, NAV_MINI = 122, 38
local HEAD, BADGES, BAR = 29, 26, 64
local DETAIL_H = 90                         -- the detail panel (Sh.showDetail), when it is open

local NAV = {
  { key = "Home", label = "Home", icon = "Interface\\Icons\\INV_Misc_Coin_01" },
  { key = "Buy", label = "Buy", icon = "Interface\\Icons\\INV_Misc_Bag_10", lists = { "Deals", "Flips", "Vendor" }, ah = true },
  { key = "Cart", label = "Cart", icon = "Interface\\Icons\\INV_Misc_Bag_08", lists = { "Shopping" }, ah = true },
  { key = "Sell", label = "Sell", icon = "Interface\\Icons\\INV_Misc_Coin_02", lists = { "Sell" }, ah = true },
  { key = "Auctions", label = "My auctions", icon = "Interface\\Icons\\INV_Letter_15", lists = { "Mine" }, ah = true },
  { key = "Snipe", label = "Snipe", icon = "Interface\\Icons\\Ability_Hunter_SniperShot", lists = { "Snipe" }, ah = true },
  { key = "Scan", label = "Scan", icon = "Interface\\Icons\\INV_Misc_Spyglass_02" },
  { key = "Farm", label = "Farm", icon = "Interface\\Icons\\INV_Misc_Herb_07" },
  { key = "Route", label = "Route", icon = "Interface\\Icons\\INV_Misc_Map_01" },
  { key = "More", label = "Settings", icon = "Interface\\Icons\\Trade_Engineering" },
}
local BY = {}
for _, n in ipairs(NAV) do BY[n.key] = n end

-- Extension point: a file loaded after this one adds its own tab (before Settings) with
--   ns.addNav({ key = "Craft", label = "Crafting", icon = "...", order = 20, lists = {...}? })
-- and, for a non-list page, ns.homePages[key] = { build = function(pg) end, refresh = function(pg) end }
-- (Tabs.lua's ns.tabs.register does both for a data-file tab; docs/INGAME_TABS.md).
-- Added tabs sit between the core pages and Settings, by `order` (then the order they were added).
-- A duplicate or malformed key, or a tab added after the window was built, is an error (GI-098).
local extSeq = 0
function ns.addNav(n)
  if type(n) ~= "table" or type(n.key) ~= "string" or not n.key:match("^%a[%w_]*$") then
    error("Gold Intel: ns.addNav needs a key (letters, digits, _), got " .. tostring(type(n) == "table" and n.key or n), 2)
  end
  if BY[n.key] then error("Gold Intel: ns.addNav: the tab key '" .. n.key .. "' is already used", 2) end
  if type(n.label) ~= "string" or n.label == "" then error("Gold Intel: ns.addNav: tab '" .. n.key .. "' needs a label", 2) end
  if Sh.built then error("Gold Intel: ns.addNav('" .. n.key .. "') after the window was built: add tabs at load time", 2) end
  if n.order ~= nil and type(n.order) ~= "number" then error("Gold Intel: ns.addNav: order must be a number", 2) end
  extSeq = extSeq + 1
  n.ext, n.seq = true, extSeq
  n.icon = n.icon or "Interface\\Icons\\INV_Misc_QuestionMark"
  local at = #NAV
  for i, e in ipairs(NAV) do
    if e.key == "More" then at = i break end
    if e.ext and ((e.order or 100) > (n.order or 100) or ((e.order or 100) == (n.order or 100) and e.seq > n.seq)) then at = i break end
  end
  table.insert(NAV, at, n)
  BY[n.key] = n
  return n
end
function Sh.navKeys() local k = {}; for i, n in ipairs(NAV) do k[i] = n.key end; return k end
local LEGACY = { "Home", "Scan", "Farm", "Route", "More" }        -- ns.toggleUI(1..5) from older code
local SUBLABEL = { Deals = "Deals", Flips = "Neutral <-> Faction", Vendor = "Vendor" }

local win, cur = nil, nil
local pages = {}

local function S()
  local s = GoldIntelDB.settings
  if type(s.ui) ~= "table" then s.ui = {} end      -- a damaged saved value (GB-148 S5)
  local u = s.ui
  -- a damaged saved field (wrong type) is reset instead of breaking every page (GB-148 S5)
  if type(u.sub) ~= "table" then u.sub = nil end
  if type(u.filters) ~= "table" then u.filters = nil end
  if type(u.sort) ~= "table" then u.sort = nil end
  if type(u.ignore) ~= "table" then u.ignore = nil end
  u.sub, u.filters, u.sort, u.ignore = u.sub or {}, u.filters or {}, u.sort or {}, u.ignore or {}
  if u.bagColors == nil then u.bagColors = true end
  if u.toasts == nil then u.toasts = true end
  return u
end
Sh.settings = S

function ns.itemQuality(id)
  local e = GoldIntelDB.items and GoldIntelDB.items[id]
  return e and e.q or nil
end

-- the AH list on screen (Deals | Flips | Vendor | Shopping | Snipe | Sell | Mine)
function Sh.listName()
  local n = cur and BY[cur]
  if n and n.lists then return n.lists[math.max(1, math.min(#n.lists, tonumber(S().sub[cur]) or 1))] end
  local ah = BY[S().ahPage or "Buy"]
  return ah and ah.lists and ah.lists[1] or "Deals"
end
function Sh.current() return cur end
function Sh.page(key) return pages and pages[key or cur] end

-- ── filters, sorting and row decoration for the AH lists ───────────────────
local function cls(r)
  local e = r.id and GoldIntelDB.items[r.id]
  return e and e.cls
end
local profitChips = {
  { k = "1g", t = "1g+ profit", f = function(r) return (r.profit or 0) >= 10000 end, group = "p" },
  { k = "10g", t = "10g+", f = function(r) return (r.profit or 0) >= 100000 end, group = "p" },
}
-- CartFit.lua is newer than some running clients' file list: WoW reads the TOC only at launch, so after an
-- update and a /reload (not a restart) it isn't loaded. Everything here works without it.
local function fitOn() return ns.cartFitOn ~= nil and ns.cartFitOn() or false end
local function fitLoaded() return ns.cartFitOn ~= nil end

local CHIPS = {
  Deals = profitChips, Flips = profitChips, Vendor = profitChips,
  Shopping = { { k = "here", t = "To buy here", f = function(r) return (r.want or 0) > 0 and (r.max ~= nil or r.cart == true) end },
               -- not filters: the "Fit to my gold" option (CartFit.lua), its mode, and the gold box after them
               { k = "fit", action = function() if ns.cartFitToggle then ns.cartFitToggle() end end, isOn = fitOn, shown = fitLoaded,
                 t = "Fit to my gold", tip = "Divide this house's cart lines by your gold (minus the app's reserve) or the amount you type: each line shows buy N of M and Buy stops at N. Off: full quantities. The cart itself doesn't change." },
               { k = "fitmode", action = function() if ns.cartFitCycleMode then ns.cartFitCycleMode() end end, isOn = function() return false end, shown = fitOn,
                 t = function() return ns.CART_FIT_MODES and ns.cartFitMode and ns.CART_FIT_MODES[ns.cartFitMode()] or "" end,
                 tip = "Best return first: the lines that return the most per gold get your gold first. Proportional: every line gets the same share. Click to switch." },
               -- not a filter either: empties the cart after a confirmation (AHPanel.lua ns.cartClearAsk)
               { k = "clear", action = function() if ns.cartClearAsk then ns.cartClearAsk() end end, isOn = function() return false end,
                 shown = function() return ns.cartSummary ~= nil and (ns.cartSummary()) > 0 end,
                 t = "Clear cart", tip = "Empty the cart here, after you confirm. The app's cart loses the same lines with your next save; lines added in the app since stay." } },
  Sell = {
    { k = "post", t = "To post", f = function(r) return r.postable end },
    { k = "c7", t = "Trade goods", group = "cls", f = function(r) return cls(r) == 7 end },
    { k = "c0", t = "Consumables", group = "cls", f = function(r) return cls(r) == 0 end },
    { k = "gear", t = "Gear", group = "cls", f = function(r) local c = cls(r); return c == 2 or c == 4 end },
    { k = "other", t = "Other", group = "cls", f = function(r) local c = cls(r); return c ~= 7 and c ~= 0 and c ~= 2 and c ~= 4 end },
  },
  Mine = { { k = "todo", t = "Needs attention", f = function(r) return r.warn or r.unchecked end } },
  Snipe = {
    { k = "vendor", t = "Vendor", group = "kind", f = function(r) return r.hit and r.hit.kind == "vendor" end },
    { k = "flip", t = "Flip", group = "kind", f = function(r) return r.hit and r.hit.kind == "flip" end },
    { k = "resale", t = "Resale", group = "kind", f = function(r) return r.hit and r.hit.kind ~= "vendor" and r.hit.kind ~= "flip" end },
  },
}
local SORTS = { { k = "default", t = "Sort: as listed" }, { k = "profit", t = "Sort: profit" }, { k = "price", t = "Sort: price" },
                { k = "name", t = "Sort: name" } }
local NOSORT = { Shopping = true }

local function plain(s) return string.lower((tostring(s or ""):gsub("|c%x%x%x%x%x%x%x%x", ""):gsub("|r", ""))) end

-- does a row pass the list's search text and chips? (chips in one group: any; across groups: all)
local function passes(name, r, search)
  if r.header or r.pin then return true end
  if search and search ~= "" then
    local hay = plain(r.left) .. " " .. plain(r.id and ns.itemName(r.id) or "")
    if not string.find(hay, search, 1, true) then return false end
  end
  local on = S().filters[name] or {}
  local groups = {}
  for _, c in ipairs(CHIPS[name] or {}) do
    if on[c.k] and c.f then
      local g = c.group or c.k
      groups[g] = groups[g] or false
      if c.f(r) then groups[g] = true end
    end
  end
  for _, ok in pairs(groups) do if not ok then return false end end
  local ign = S().ignore[name]
  if ign and r.id and ign[r.id] then return false end
  return true
end

local searchText = {}
function Sh.filterRows(name, rows)
  local search = searchText[name] and plain(searchText[name]) or ""
  local out = {}
  for _, r in ipairs(rows) do if passes(name, r, search) then out[#out + 1] = r end end
  -- drop group headings left without rows under them
  local clean = {}
  for i, r in ipairs(out) do
    if not r.header or (out[i + 1] and not out[i + 1].header) then clean[#clean + 1] = r end
  end
  local mode = not NOSORT[name] and S().sort[name] or "default"
  if mode ~= "default" then
    -- by the item's name, not the row text ("10x ", "~ " prefixes: GB-127)
    local key = {}
    for _, r in ipairs(clean) do key[r] = plain(r.id and ns.itemName(r.id) or r.left) end
    table.sort(clean, function(a, b)
      if mode == "name" then
        if key[a] ~= key[b] then return key[a] < key[b] end
        return plain(a.left) < plain(b.left)
      end
      local x, y = a[mode] or -1, b[mode] or -1
      if x ~= y then if mode == "price" then return x < y end return x > y end
      return key[a] < key[b]
    end)
  end
  return clean
end

-- the Post next group: the Sell page's search and item-type chips
ns.sellFilter = function(r)
  local row = { id = r.id, left = ns.itemName(r.id), postable = true }
  local search = searchText.Sell and plain(searchText.Sell) or ""
  if search ~= "" and not string.find(plain(row.left), search, 1, true) then return false end
  local on = S().filters.Sell or {}
  local any, hit = false, false
  for _, c in ipairs(CHIPS.Sell) do
    if c.group == "cls" and on[c.k] then any = true; if c.f(row) then hit = true end end
  end
  return not any or hit
end
function Sh.sellGroupLabel()
  local parts = {}
  if searchText.Sell and searchText.Sell ~= "" then parts[#parts + 1] = '"' .. searchText.Sell .. '"' end
  for _, c in ipairs(CHIPS.Sell) do if c.group == "cls" and (S().filters.Sell or {})[c.k] then parts[#parts + 1] = c.t end end
  return #parts > 0 and table.concat(parts, ", ") or nil
end

local function decorate(rows)
  -- the row's hover shows the item's own tooltip, where Gold Intel's item lines already are when the
  -- tooltip option is on: then the card adds only what's this row's (GB-129: no number twice)
  local itemLines = GoldIntelDB.settings.tooltip and D.ok() and GameTooltip and GameTooltip.SetItemByID and true or false
  local top = 0
  for _, r in ipairs(rows) do if r.profit and r.profit > top then top = r.profit end end
  for _, r in ipairs(rows) do
    if r.warn then r.color = C.warn end
    if r.note and r.note ~= "" then r.tip = { r.note } end
    -- the last refused click on this item (under a minute ago): its tooltip says why (A.search)
    local lr = A.lastRefused
    if lr and r.id and lr.id == r.id and not r.header and GetTime() - lr.t < 60 then
      r.tip = r.tip or {}
      r.tip[#r.tip + 1] = ui.hex(C.warn) .. "Not searched: " .. lr.text .. "|r"
    end
    if r.header then r.icon = false end
    local tr = r.trade                   -- a trade row's number columns (AHPanel.lua tradeOf)
    if tr and not r.cells then r.cells = Sh.tradeCells(tr.buy, tr.sell, tr.profit, tr.cost, tr.t) end
    -- data past the 12 h a scan stays current: the amber edge (never looks live)
    if tr and tr.t and tr.t.age and tr.t.age > D.LIVE_MAX then r.stale = true end
    -- the clicked row's search: searching…, then what the AH answered (A.searchBadge)
    if r.id and not r.header and not r.pin and A.searchBadge then
      local sb = A.searchBadge(r.id)
      if sb then
        r.status = sb                    -- beside the name when the list shows number columns
        r.right = sb .. (r.right and r.right ~= "" and ("  " .. r.right) or "")
        r.tip = r.tip or {}
        r.tip[#r.tip + 1] = "Searched: " .. (sb:gsub("|c%x%x%x%x%x%x%x%x", ""):gsub("|r", "")) .. ". The results are read here; Blizzard's AH window doesn't list an addon's search."
      end
    end
    if top > 0 and r.profit and r.profit > 0 then r.bar = r.profit / top end
    if r.id and not r.header then
      local e = D.item(r.id)
      local card = {}
      if r.profit and r.profit > 0 then card[#card + 1] = { "Expected profit", ui.signed(r.profit) } end
      if e and not itemLines then
        if e.mv then card[#card + 1] = { "Market value", ns.money(e.mv) } end
        if e.med then card[#card + 1] = { D.medianLabel(e), ns.money(e.med) } end
        local rv = D.resale(e)
        if rv and rv.value ~= e.mv then card[#card + 1] = { "Resale value", ((rv.trust and rv.vd ~= "ok") and "~" or "") .. ns.money(rv.value) } end
        if e.trust then card[#card + 1] = { "Confidence", (ns.trustBadge({ conf = e.conf, age = D.rowAge(e.ag), basis = e.basis, vd = e.vd })) } end
        if rv and rv.trust and rv.vd ~= "ok" and rv.why ~= "" then card[#card + 1] = { "Caution", rv.why } end
        if e.min then card[#card + 1] = { "Lowest listed" .. (e.minLive and " (just now)" or ""), ns.money(e.min) } end
        if e.dpd then card[#card + 1] = { "Sells per day (est.)", tostring(e.dpd) } end
        if e.sig then card[#card + 1] = { "App signal", D.SIGNALS[e.sig] or e.sig } end
      end
      local cat = GoldIntelDB.items[r.id]
      if not itemLines and cat and cat.sell and cat.sell > 0 then card[#card + 1] = { "Vendor pays", ns.money(cat.sell) } end
      if #card > 0 then r.card = card end
    end
  end
  return rows
end

-- ── number columns of the trade lists ──────────────────────────────────────
-- The app's order: item, buy, sell, profit, return, confidence, data age. Right-aligned; the narrow window
-- drops them from the lowest prio up (age, confidence, return, sell, buy): profit stays, and the row's
-- tooltip has everything.
Sh.TRADE_COLUMNS = {
  { key = "buy", label = "Buy", width = 68, prio = 50 }, { key = "sell", label = "Sell", width = 68, prio = 40 },
  { key = "profit", label = "Profit", width = 76, prio = 90 }, { key = "roi", label = "ROI", width = 42, prio = 30 },
  { key = "conf", label = "Conf", width = 44, prio = 20 }, { key = "age", label = "Age", width = 30, prio = 10 },
}
-- the Home board (every strategy), as the dashboard's Trading Desk: what it costs, the expected profit (an estimate),
-- the worst likely outcome, gold per day, how fast and how sure (the dashboard's High / Med / Low, capped at amber when stale).
-- Narrow windows drop Days, Buy, then Worst; Per day, Expected and Conf stay longest.
Sh.BOARD_COLUMNS = {
  { key = "buy", label = "Buy <=", width = 64, prio = 40 }, { key = "profit", label = "Expected", width = 70, prio = 80 },
  { key = "worst", label = "Worst", width = 64, prio = 50 }, { key = "day", label = "Per day", width = 70, prio = 90 },
  { key = "days", label = "Days", width = 34, prio = 30 }, { key = "conf", label = "Conf", width = 58, prio = 70 },
}
-- A row's cells for those columns. buy / sell: copper each; profit: copper for the whole trade; cost: what
-- the trade ties up (for the return); t: the row's trust (D.rowTrust) for confidence and age.
function Sh.tradeCells(buy, sell, profit, cost, t)
  local cells = {}
  if buy and buy > 0 then cells.buy = { ns.money(buy), ns.tabs.moneyShort(buy) } end
  if sell and sell > 0 then cells.sell = { ns.money(sell), ns.tabs.moneyShort(sell) } end
  if profit then cells.profit = { ui.signed(profit), ui.signed(profit, true) } end
  if profit and cost and cost > 0 then cells.roi = ui.signedPct(profit / cost) end
  if t then
    -- the dashboard's word (High / Med / Low), in the badge's colour (stale: at most amber); the figure is in the row tooltip
    local _, _, col = ns.trustBadge(t)
    if t.conf or (t.age and t.age > D.LIVE_MAX) then
      local _, word = ui.confChip(t.conf, nil, t.age and t.age > D.LIVE_MAX or false, true)
      cells.conf = (col or "") .. word .. "|r"
    end
    if t.age then cells.age = ui.hex(ui.freshness(t.age)) .. ns.shortAge(t.age) .. "|r" end
  end
  return cells
end

-- ── right-click menu on a list row ─────────────────────────────────────────
local urlBox
function Sh.showURL(url, what)
  if not urlBox then
    urlBox = ui.window("GoldIntelLink", UIParent, 420, 96, "Open in the Gold Intel app", { strata = "DIALOG",
      win = { label = "App link", minW = 320, minH = 96, maxW = 900, maxH = 200 } })
    urlBox:SetPoint("CENTER", 0, 120)
    urlBox.text = ui.text(urlBox.body, "small", C.muted)
    urlBox.text:SetPoint("TOPLEFT")
    urlBox.text:SetPoint("RIGHT")
    urlBox.edit = ui.search(urlBox.body, 400, "", nil)
    urlBox.edit:SetPoint("TOPLEFT", 0, -20)
    urlBox.edit:SetPoint("RIGHT")
  end
  urlBox.text:SetText("Copy with Ctrl+C (Cmd+C on a Mac) and paste it into your browser" .. (what and (" for " .. what) or "") .. ".")
  urlBox.edit:SetText(url)
  urlBox:Show()
  if urlBox.edit.edit.SetFocus then urlBox.edit.edit:SetFocus(); urlBox.edit.edit:HighlightText() end
end

local function appURL(path)
  local base = D.ok() and GoldIntelData.app or "http://127.0.0.1:8765"
  return base .. "/#/" .. path
end

function Sh.rowMenu(name, r)
  if r.hit then
    return ui.menu(nil, {
      { text = "Buy it (search first)", onClick = function() ns.sniperTake(r.hit) end },
      { text = "Never snipe this item", onClick = function() ns.sniperIgnore(r.hit.id) end },
      { text = "Show in the app", onClick = function() Sh.showURL(appURL("item/" .. r.id), ns.itemName(r.id)) end },
    }, ns.itemName(r.id))
  end
  local e = D.item(r.id)
  local price = r.max or (e and (e.min or e.mv))
  local items = {
    { text = "Search the Auction House", disabled = not ns.scan.ahOpen, onClick = function()
        if A.search(r.id, r.max, r.want, r.sx, r.cart and (r.k or true) or nil) and ns.sell then ns.sell.message = nil end     -- refused: the old target stays (GB-003)
      end },
  }
  -- not on a cart line: it is in the cart already (TAB-GAMEA-007; Remove from cart is below)
  if type(r.k) ~= "string" then
    items[#items + 1] = { text = "Add to cart (buy here)", disabled = not price, onClick = function() ns.cartAddLocal(r.id, r.want or 1, price) end }
  end
  -- a cart line: removed here, and from the app's cart with the next save (AHPanel.lua ns.cartRemove)
  if type(r.k) == "string" and ns.cartRemove then
    items[#items + 1] = { text = "Remove from cart", onClick = function()
        if ns.cartRemove({ r.k }) > 0 then ns.print(ns.itemName(r.id) .. " removed from your cart. The app's cart loses it with your next save.") end
        Sh.refresh()
      end }
  end
  items[#items + 1] = { text = "Hide on this list", onClick = function()
      local ig = S().ignore
      ig[name] = ig[name] or {}
      ig[name][r.id] = true
      ns.print(ns.itemName(r.id) .. " hidden on this list. Settings > Show hidden items brings it back.")
      Sh.refresh()
    end }
  items[#items + 1] = { text = "Show in the app", onClick = function() Sh.showURL(appURL("item/" .. r.id), ns.itemName(r.id)) end }
  return ui.menu(nil, items, ns.itemName(r.id))
end

-- ── a list page (Buy, Cart, Sell, My auctions, Snipe) ──────────────────────
local function buildListPage(p, nav)
  local y = 0
  if #nav.lists > 1 then
    local labels = {}
    for i, l in ipairs(nav.lists) do labels[i] = SUBLABEL[l] or l end
    p.subtabs = ui.tabs(p, labels, function(i) S().sub[nav.key] = i; if ns.sell then ns.sell.message = nil end; Sh.refresh() end)
    p.subtabs:SetPoint("TOPLEFT")
    p.subtabs:SetPoint("TOPRIGHT")
    p.subtabs:Select(tonumber(S().sub[nav.key]) or 1, true)
    y = -30
  end
  p.search = ui.search(p, 130, "Search", function(t) searchText[Sh.listName()] = t; Sh.refreshSoon() end)
  p.search:SetPoint("TOPLEFT", 0, y)
  p.chips = {}
  p.sort = ui.chip(p, "Sort", function()
    local name = Sh.listName()
    local mode = S().sort[name] or "default"
    local nxt = 1
    for i, o in ipairs(SORTS) do if o.k == mode then nxt = i % #SORTS + 1 end end
    S().sort[name] = SORTS[nxt].k
    Sh.refresh()
  end)
  p.sort:SetPoint("TOPRIGHT", 0, y - 25)
  p.sort.tip = "Click to change the order. Remembered per list."
  p.hint = ui.text(p, "tiny", C.muted)
  p.hint:SetPoint("TOPLEFT", 0, y - 29)
  p.hintY = y - 29
  p.hint:SetPoint("RIGHT", p.sort, "LEFT", -8, 0)
  p.hint:SetWordWrap(false)
  -- the Cart page's "To Auctionator" (Auctionator.lua ns.atrCartSend): beside the hint, where other pages have Sort.
  -- Not an AH request: a plain click, never a press's request
  if nav.key == "Cart" then
    p.atr = ui.chip(p, "To Auctionator", function() if ns.atrCartSend then ns.atrCartSend() end; Sh.refresh() end)
    p.atr:SetPoint("TOPRIGHT", 0, y - 25)
    p.atr.tip = ns.atrCartTip and ns.atrCartTip() or "Make an Auctionator shopping list called \"Gold Intel\" from this house's cart lines."
    p.atr:Hide()
  end
  p.list = ui.list(p, ui.ROW_H, { quality = true, hint = "Click: search the AH   Right-click: more",
    columns = (nav.key == "Buy") or nil,          -- Deals, Flips, Vendor: the app's number columns
    onClick = function(d, mouse, row)
      if d.hit then return ns.sniperTake(d.hit) end
      if not d.id then return end
      -- a refused search changes nothing and its message stays on the bar (GB-003); the row says why too
      local ok, why
      local ahf = AuctionHouseFrame
      if not ns.scan.ahOpen and not (type(ahf) == "table" and ahf.IsShown and ahf:IsShown()) then
        why = "ah closed"
        A.refuse(d.id, why)
      elseif d.elsewhere and d.elsewhere ~= D.currentKind() then
        ok, why = A.refuseElsewhere(d.id, d.elsewhere)     -- a cart line bought at another house: no request
      else
        ok, why = A.search(d.id, d.max, d.want, d.sx, d.cart and (d.k or true) or nil)
      end
      if ok then
        if ns.sell then ns.sell.message = nil end
      elseif row then
        if A.lastRefused and A.lastRefused.id == d.id then
          d.tip = d.tip or {}
          d.tip[#d.tip + 1] = ui.hex(C.warn) .. "Not searched: " .. A.lastRefused.text .. "|r"
        end
        p.list:Flash(row)
      end
      return ok, why
    end,
    onRightClick = function(d) if d.id then Sh.rowMenu(Sh.listName(), d) end end })
  p.list:SetPoint("TOPLEFT", 0, y - 44)
  p.list:SetPoint("BOTTOMRIGHT")
end

local function layoutChips(p, name)
  for _, c in ipairs(p.chips) do c:Hide() end
  local defs = CHIPS[name] or {}
  local on = S().filters[name] or {}
  local prev
  for i, def in ipairs(defs) do
    local c = p.chips[i]
    -- a chip's label can be a function (the Fit mode chip): resolve it before it reaches SetText, which
    -- in the client takes only a string or a number (2026-11-29: Style.lua:490 "bad argument #1 to 'SetText'")
    local label = def.t
    if type(label) == "function" then label = label() end
    if type(label) ~= "string" and type(label) ~= "number" then label = "" end
    if not c then
      c = ui.chip(p, label)
      p.chips[i] = c
    end
    c:SetText(label)
    c.tip = def.tip
    if def.action then                     -- an option, not a filter
      c:SetOn(def.isOn())
      c:SetScript("OnClick", function() def.action(); Sh.refresh() end)
    else
      c:SetOn(on[def.k])
      c:SetScript("OnClick", function()
        local f = S().filters
        f[name] = f[name] or {}
        f[name][def.k] = not f[name][def.k] or nil
        Sh.refresh()
      end)
    end
    c:ClearAllPoints()
    if def.shown and not def.shown() then
      c:Hide()
    else
      if prev then c:SetPoint("LEFT", prev, "RIGHT", 4, 0) else c:SetPoint("LEFT", p.search, "RIGHT", 8, 0) end
      c:Show()
      prev = c
    end
  end
  -- the Cart page's gold box (Fit to my gold): an amount to divide instead of your gold
  if name == "Shopping" and fitOn() then
    if not p.goldBox then
      p.goldBox = ui.search(p, 96, "Gold: mine", function(t) ns.cartFitSetOverride(t); Sh.refreshSoon() end)
    end
    local ov = ns.cartFitSettings().override
    local want = ov and (ov % 10000 == 0 and tostring(ov / 10000) or (ns.money(ov):gsub("|c%x%x%x%x%x%x%x%x", ""):gsub("|r", ""))) or ""
    if not (p.goldBox.edit.HasFocus and p.goldBox.edit:HasFocus()) and p.goldBox:GetText() ~= want and ns.parseMoney(p.goldBox:GetText()) ~= ov then
      p.goldBox:SetText(want)
    end
    p.goldBox:ClearAllPoints()
    if prev then p.goldBox:SetPoint("LEFT", prev, "RIGHT", 6, 0) else p.goldBox:SetPoint("LEFT", p.search, "RIGHT", 8, 0) end
    p.goldBox:Show()
  elseif p.goldBox then
    p.goldBox:Hide()
  end
  p.sort:SetShown(not NOSORT[name])
  if p.atr then
    local on = name == "Shopping" and ns.atrCartAvailable ~= nil and ns.atrCartAvailable()
    p.atr:SetShown(on and true or false)
    p.hint:ClearAllPoints()
    p.hint:SetPoint("TOPLEFT", 0, p.hintY)
    p.hint:SetPoint("RIGHT", on and p.atr or p.sort, "LEFT", -8, 0)
  end
  local mode = S().sort[name] or "default"
  for _, o in ipairs(SORTS) do if o.k == mode then p.sort:SetText(o.t) end end
  p.sort:SetOn(mode ~= "default")
end

local function refreshListPage(p, nav)
  local name = Sh.listName()
  if p.subtabs then p.subtabs:Select(tonumber(S().sub[nav.key]) or 1, true) end
  if p.search:GetText() ~= (searchText[name] or "") then p.search:SetText(searchText[name] or "") end
  layoutChips(p, name)
  local all = ns.ahRows(name)
  local rows = decorate(Sh.filterRows(name, all))
  local shown, total = 0, 0
  -- pinned notes (the "Fit to your gold" line) aren't rows: an emptied cart showed the filters' message (TAB-GAMEA-008)
  for _, r in ipairs(rows) do if not r.header and not r.pin then shown = shown + 1 end end
  for _, r in ipairs(all) do if not r.header and not r.pin then total = total + 1 end end
  p.hint:SetText(((A.subText and A.subText(name)) or A.SUB[name] or "") .. (shown < total and (ui.hex(C.info) .. "   showing " .. shown .. " of " .. total .. "|r") or ""))
  if p.list.head then p.list:SetColumns(Sh.TRADE_COLUMNS) end
  p.list:SetRows(rows, p.lastName == name)
  p.lastName = name
  p.list:SetEmptyText(total > 0 and "Nothing matches the search or filters." or A.emptyText(name))
end

-- ── what the action bar does on each page ──────────────────────────────────
-- each returns: label, enabled, run, [second label, second enabled, second run], status, progress (0..1 or nil)
local function bindHint()
  local k = GetBindingKey and GetBindingKey("GOLDINTEL_NEXT")
  return k and ("  [" .. k .. "]") or ""
end

-- Quick scan: one search per press (the button shows how far it got)
local function quickAlt()
  local q = #A.quickList()
  if not A.quick and GoldIntelDB.settings.quickScanBlocked then return "Quick scan (blocked)", false, A.quickNext end   -- GB-125
  local label = A.quick and string.format("Quick scan %d/%d", math.min(A.quick.i + 1, #A.quick.items), #A.quick.items)
    or ("Quick scan (" .. q .. ")")
  return label, ns.scan.ahOpen and (A.quick ~= nil or q > 0), A.quickNext
end

local function listAction(name)
  local ah = ns.scan.ahOpen
  local main = A.nextLabel(name)
  local label = main .. bindHint()
  local l2, e2, r2
  if name == "Sell" then l2, e2, r2 = "Skip", ah, ns.skipNext
  elseif name == "Snipe" then
    -- no second "Start sniper" beside the main one while it's off (TAB-GAMEA-009)
    if ns.sniper.running or main ~= "Start sniper" then
      l2, e2, r2 = ns.sniper.running and "Stop sniper" or "Start sniper", ah and ns.features.sniper and true or false, ns.sniperToggle
    end
  elseif name ~= "Mine" then l2, e2, r2 = quickAlt() end
  local status = ah and A.status() or "Open the Auction House to buy, post or cancel. The lists still show what to do."
  local prog
  if A.quick then prog = A.quick.i / math.max(1, #A.quick.items)
  elseif name == "Sell" then
    local posted, left = 0, 0
    for _, n in pairs(ns.sell.posted) do posted = posted + 1 end
    for _, r in ipairs(ns.sellRows()) do if r.plan.action == "post" and not r.skipped and ns.sellFilter(r) then left = left + 1 end end
    if posted + left > 0 then prog = posted / (posted + left) end
    local g = Sh.sellGroupLabel()
    if g and ah and not ns.sell.message then status = "Post next posts only: " .. g .. " (" .. left .. " left)" end
  elseif name == "Mine" then
    local done, all = 0, 0
    for _, g in ipairs(ns.mineRows()) do all = all + 1; if g.state ~= "unchecked" then done = done + 1 end end
    if all > 0 then prog = done / all end
  elseif name == "Shopping" then
    local got, want = 0, 0
    for _, c in ipairs(ns.cartHere()) do want = want + (c.q or 0); got = got + (c.q or 0) - ns.cartLeft(c) end
    if want > 0 then prog = got / want end
  end
  return label, ah, ns.listNextAction, l2, e2, r2, status, prog
end

local ACTIONS = {
  Home = function()
    local n, what = ns.dirtySummary()
    return "Save now", true, ns.askSave,
      ns.session and "Stop farming" or "Start farming", true, function() if ns.session then ns.stopSession() else ns.startSession() end end,
      ns.readOnly and "Read-only (newer saved data): nothing from this session is saved. Update the addon."
      or n > 0 and ("Not saved yet: " .. what .. ". Saving reloads your UI for a moment.") or "Everything is saved. Prices: " ..
        (D.ok() and ns.ago(D.age(D.playerKind()) or 0) or "not loaded yet") .. D.creditSuffix() .. "."
  end,
  Scan = function()
    -- full scans are Auctionator's (Auctionator.lua); here: Gold Intel's quick scan, one search per press
    local l, e, r = quickAlt()
    return l, e, r, nil, nil, nil, ns.scanSourceText()
  end,
  Farm = function()
    local s = ns.session
    return s and "Stop session" or "Start session", true, function() if ns.session then ns.stopSession() else ns.startSession() end end,
      "Scan inventory", true, function() ns.scanInventory() end,
      s and ("Farming in " .. (s.zone or "?") .. ": loot and coin are counted as you go.") or "Start a session, then farm: loot appears here with what it's worth. /gi hud shows a small window with the rate."
  end,
  Route = function()
    local R = ns.route
    local r = R.get and R.get()
    return R.active and "Stop route" or "Start route", r ~= nil, function() if R.active then R.stop() else R.start() end end,
      "Next stop", R.active, function() R.next() end,
      r and (R.active and ("Heading to stop " .. tostring(R.step)) or (#r.stops .. " stops ready")) or "No route yet: plan one in the app (Farming Routes > Show in game)."
  end,
  More = function()
    return "Save now", true, ns.askSave, "Show the guide", true, function() Sh.guide(1) end,
      "Gold Intel " .. ns.VERSION .. ". Everything here is also in /gi options."
  end,
}

-- ── badges ─────────────────────────────────────────────────────────────────
local function auctionsListed()
  if ns.sell and #ns.sell.owned > 0 then return #ns.sell.owned end
  local c = ns.char()
  local a = c and c.inventory and c.inventory.auctions
  local n = 0
  for _ in ipairs(a and a.list or {}) do n = n + 1 end
  return n
end
ns.auctionsListed = auctionsListed

-- the header's fields (one line): character, gold, the data age of the house you stand at, and what is
-- waiting to be saved. Sh.headerState() is the same as data (tests, other pages).
local HOUSE_NAME = { horde = "Horde", alliance = "Alliance", neutral = "Neutral" }
function Sh.headerState()
  local c = ns.char()
  local kind = D.currentKind()
  local ok = D.ok()
  local age = ok and D.age(kind) or nil
  local noCur = ok and D.noCurrentScan(kind) or false
  local uv = ok and D.unverified(kind) or nil
  local col, word = ui.freshness(age, noCur)
  if uv and col == C.good then col = C.warn end
  local n, what = ns.dirtySummary()
  return { name = c and c.info and c.info.name or (UnitName and UnitName("player")) or "", level = c and c.info and c.info.level,
           money = GetMoney and GetMoney() or 0, kind = kind, house = HOUSE_NAME[kind] or kind, age = age, fresh = word,
           color = col, notCurrent = noCur, unverified = uv, pending = n, what = what, readOnly = ns.readOnly and true or false }
end

local function refreshHeader()
  local b = win.badges
  local h = Sh.headerState()
  win.subtitle:SetText(h.name)
  b.gold:Set(ns.money(h.money), C.gold, "Gold on " .. (h.name ~= "" and h.name or "this character") .. (h.level and (", level " .. tostring(h.level)) or ""))
  b.data:Set(h.age and (h.house .. " " .. ns.ago(h.age) .. (h.notCurrent and " · not current" or "") .. (h.unverified and " · unverified" or ""))
      or (h.house .. ": no prices"), h.color,
    "Prices for the " .. h.house .. " Auction House: " .. (h.age and (h.fresh .. ", scanned " .. ns.ago(h.age)) or "none in the app's data yet")
    .. ". Over 12 h old: no current prices (the app values from medians). Save now (or /reload) loads newer ones."
    .. (h.unverified and (" Unverified: these prices are Blizzard house " .. h.unverified .. ", not yet matched to your auction house (scan here once so the app can match it).") or "")
    .. " Click: Settings.")
  if h.readOnly then
    b.sync:Set("Read-only", C.bad, "Your saved data is from a newer Gold Intel: nothing from this session is saved. Update the addon.")
  elseif h.pending > 0 then
    b.sync:Set("Unsaved " .. h.pending, C.warn, "Waiting to be saved: " .. h.what .. ". Save now (or /reload) writes it for the app. Click: Save now.")
  else
    b.sync:Set("Saved", C.muted, "Everything is saved: nothing new since your last save. Click: Save now (loads the app's newest prices).")
  end
  Sh.fitHeader()
end

-- in the header line, and in the strip under it (most important first: the ones that don't fit are hidden)
Sh.HEADER = { gold = true, data = true, sync = true }
Sh.STRIP = { "update", "session", "sold", "listed", "under", "cart" }
local function refreshBadges()
  local b = win.badges
  refreshHeader()
  local money = GetMoney and GetMoney() or 0
  local delta = Sh.loginMoney and (money - Sh.loginMoney) or 0
  b.session:Set("Session " .. (delta >= 0 and "+" or "-") .. ns.money(math.abs(delta)), delta > 0 and C.good or delta < 0 and C.bad or C.muted,
    "Gold gained or spent since you logged in (sales, purchases, loot, repairs: everything).")
  local n, gold, src = 0, 0, "chat"
  if ns.soldToday then n, gold, src = ns.soldToday() end
  b.sold:Set("Sold " .. n .. (gold > 0 and (" ~" .. ns.money(gold)) or ""), n > 0 and C.good or C.muted,
    src == "mail" and "Auctions sold today, read from this character's mail (the amount is what the mail paid, after the cut)."
      or "Auctions sold today (from the game's 'A buyer has been found' messages; the amount is what you listed at, before the cut). None seen: the sales read from your mail today.")
  local listed = auctionsListed()
  b.listed:Set("Listed " .. listed, C.text, "Your auctions at this house (as of your last AH visit).")
  local uc, mt, src = 0, 0, "scan"
  if ns.undercutCount then uc, mt, src = ns.undercutCount() end
  local under = uc + mt
  -- items not checked in the last 15 minutes are not "fine": with no undercut shown, say how many wait for a check
  -- (only at the AH, where you can check them)
  local unchecked = under == 0 and ns.scan.ahOpen and ns.uncheckedNote and ns.uncheckedNote() or nil
  b.under:Set(under > 0 and ("Undercut " .. under) or unchecked or "",
    under > 0 and C.warn or C.muted,
    string.format("Your items at this house: %d undercut, %d matched (%s)%s. Click: My auctions", uc, mt,
      src == "live" and "from your auction list" or "from the last scan or searches",
      unchecked and ("; " .. unchecked .. " in the last 15 minutes: Check next searches them") or ""))
  local left, here = 0, 0
  for _, c in ipairs(ns.cartList and ns.cartList() or {}) do
    local l = ns.cartLeft(c)
    if l > 0 then left = left + 1; if c.at == D.currentKind() then here = here + 1 end end
  end
  b.cart:Set(left > 0 and ("Cart " .. left .. (here > 0 and here < left and (" (" .. here .. " here)") or "")) or "", C.text, "Click: your cart")
  local upd = ns.addonUpdateNote and ns.addonUpdateNote()
  b.update:Set(upd and upd.short or "", C.warn, upd and upd.long)
  for _, k in ipairs(Sh.STRIP) do b[k].wanted = b[k]:IsShown() end
  Sh.fitBadges()
end

-- ── layout ─────────────────────────────────────────────────────────────────
local Wn = ns.windows
local NAME = "GoldIntelFrame"
-- which saved size applies: "d" while docked at the AH (so resizing there keeps your own size), else ""
local function sizeKey() return Sh.docked and "d" or "" end
-- the window's full size (not compact) and scale: yours, or the docked one (never above yours)
function Sh.size()
  if Sh.inTab and Sh.tabW then return Sh.tabW, Sh.tabH end        -- on the AH tab: what the AH window has room for
  return Wn.size(NAME, sizeKey())
end
function Sh.userScale() return Wn.scale(NAME) end
-- the smallest height that keeps every sidebar row at least NAV_MIN_STEP px
local NAV_MIN_STEP = 18
function Sh.minHeight() return HEAD + BADGES + BAR + 6 + 28 + NAV_MIN_STEP * #NAV end

-- sidebar rows: as tall as fit (18 .. 30 px), recomputed when the window's height changes
local function layoutNav(h)
  local step = math.max(NAV_MIN_STEP, math.min(30, math.floor((h - HEAD - BADGES - BAR - 6 - 28) / #NAV)))
  if step == Sh.navStep then return end
  Sh.navStep = step
  for i, b in ipairs(win.nav.buttons) do
    b:SetHeight(step - 2)
    b:SetPoint("TOPLEFT", 0, -6 - (i - 1) * step)
    b:SetPoint("TOPRIGHT", 0, -6 - (i - 1) * step)
    b.icon:SetSize(math.min(18, step - 4), math.min(18, step - 4))
  end
end
Sh.layoutNav = function(h) if win then layoutNav(h or select(2, Sh.size())) end end

-- the badges strip: the ones that don't fit the window's width are hidden (in priority order: the
-- strip is built most-important first), so they never run past the window's edge
local function fitBadges()
  local b = win.badges
  local room = (win.badgeStrip:GetWidth() or 0) - 16
  local used, prev = 0, nil
  for _, k in ipairs(Sh.STRIP) do
    local x = b[k]
    x:ClearAllPoints()
    if x.wanted then
      local w = (x:GetWidth() or 0) + (prev and 4 or 0)
      if room > 0 and used + w > room then
        x:Hide()
      else
        x:Show()
        used = used + w
        if prev then x:SetPoint("LEFT", prev, "RIGHT", 4, 0) else x:SetPoint("LEFT", 8, 0) end
        prev = x
      end
    end
  end
end
Sh.fitBadges = function() if win then fitBadges() end end

-- the header line: gold, data age and sync sit at the right (before the compact button) and always show;
-- the character's name takes what is left after the title and is hidden when there is no room for it
local function fitHeader()
  local b = win.badges
  local w = win.header:GetWidth() or 0
  local used = (win.title:GetStringWidth() or 0) + 10 + 56 + 6
  for _, k in ipairs({ "gold", "data", "sync" }) do used = used + (b[k]:GetWidth() or 0) + 4 end
  local nameW = win.subtitle:GetStringWidth() or 0
  win.subtitle:SetShown(w <= 1 or w - used - 16 >= math.min(nameW, 40))
end
Sh.fitHeader = function() if win then fitHeader() end end

-- the window background's opacity: yours, never under ALPHA_MIN so nothing behind (the quest tracker)
-- reads through the text (GB-159; a value saved by an older version is clamped too)
Sh.ALPHA_MIN = 0.85
function Sh.alpha()
  local a = tonumber(S().alpha) or C.bg[4]
  return math.max(Sh.ALPHA_MIN, math.min(1, a))
end

-- compact right now: by your choice or by docking. The AH tab is always full size, whatever is saved.
local function isCompact()
  return not Sh.inTab and (S().compact or Sh.autoCompact) and true or false
end

local function layout()
  local u = S()
  local navW = u.navMini and NAV_MINI or NAV_W
  win.nav:SetWidth(navW)
  for _, b in ipairs(win.nav.buttons) do b.label:SetShown(not u.navMini) end
  win.navToggle.label:SetText(u.navMini and ">>" or "<<")
  local compact = isCompact()
  -- the detail panel sits between the page and the action bar; the page ends above it (nothing overlaps)
  local det = win.detail
  if det and compact and det:IsShown() then det:Hide() end
  local dh = (det and det:IsShown()) and (DETAIL_H + 6) or 0
  if det then
    det:ClearAllPoints()
    det:SetPoint("BOTTOMLEFT", navW + 12, BAR + 6)
    det:SetPoint("BOTTOMRIGHT", -10, BAR + 6)
  end
  win.content:ClearAllPoints()
  win.content:SetPoint("TOPLEFT", navW + 12, -(HEAD + BADGES + 8))
  win.content:SetPoint("BOTTOMRIGHT", -10, BAR + 6 + dh)
  win.nav:SetShown(not compact)
  win.content:SetShown(not compact)
  local w, h = Sh.size()
  Wn.setBounds(win, win.giWindow, Sh.userScale())
  win:SetWidth(w)
  win:SetHeight(compact and (HEAD + BADGES + BAR + 4) or h)
  if not compact then layoutNav(h) end
  -- no resizing while compact (only the badges and the bar show) or locked
  if win.grip then win.grip:SetShown(not compact and not u.locked and not Sh.inTab) end
  win.compactBtn:SetShown(not Sh.inTab)
  win.compactBtn.label:SetText(compact and "+" or "-")
  win:SetScale(Sh.inTab and Sh.tabScale or Sh.dockScale or Sh.userScale())
  local bg = C.bg
  ui.paint(win.bgTex, { bg[1], bg[2], bg[3], Sh.alpha() })
end
Sh.layout = function() if win then layout(); Sh.refresh() end end

local function setNavSelected()
  for _, b in ipairs(win.nav.buttons) do
    local on = b.key == cur
    b.sel:SetShown(on)
    b.active = on
    local c = on and C.text or C.muted          -- the active page: bright, on a raised row with a gold edge
    ui.textColor(b.label, c)
    b.icon:SetDesaturated(not on and BY[b.key].ah and not ns.scan.ahOpen or false)
  end
end

-- ── refresh ────────────────────────────────────────────────────────────────
local function refresh()
  if not win or not win:IsShown() then return end
  local nav = BY[cur]
  if not nav then return end            -- the first Show of a session, before Sh.go picks a page (GB-046)
  local pg = pages[cur]
  if pg then
    local ok, err
    if pg.failed then ok = true
    elseif nav.lists then ok, err = pcall(refreshListPage, pg, nav)
    else ok, err = pcall(ns.homePages[cur].refresh, pg) end
    if not ok then
      ns.logError("page:" .. cur, err)
      -- the page shows it instead of an empty "Nothing here yet."
      if pg.list and pg.list.empty then
        local msg = tostring(err):gsub("^.-AddOns[/\\]GoldIntel[/\\]", "")
        if pg.list.SetRows then pcall(pg.list.SetRows, pg.list, {}) end
        local set = pg.list.SetEmptyText or function(l, t) l.empty:SetText(t) end
        set(pg.list, "Gold Intel hit an error on this page: " .. msg:sub(1, 180) .. "\n/gi errors shows it again.")
      end
    end
  end
  local ok, err = pcall(refreshBadges)
  if not ok then ns.logError("badges", err) end
  local l1, e1, r1, l2, e2, r2, status, prog
  if nav.lists then l1, e1, r1, l2, e2, r2, status, prog = listAction(Sh.listName())
  elseif ACTIONS[cur] then l1, e1, r1, l2, e2, r2, status, prog = ACTIONS[cur]()
  else
    -- an added tab: its own action(), else Save now (the file only changes at /reload)
    local ok, a, b, c, d, e, f, g, h = pcall(nav.action or ACTIONS.More)
    if ok then l1, e1, r1, l2, e2, r2, status, prog = a, b, c, d, e, f, g, h
    else ns.logError("action:" .. cur, a); l1, e1, r1 = "Save now", true, ns.askSave end
    -- an AH answer or refusal from this page's own press (Search, Buy...) shows here too (GB-071)
    if ns.scan.ahOpen and ns.sell and ns.sell.message then status = ns.sell.message end
  end
  local bar = win.bar
  bar.main:SetText(l1 or "")
  bar.main:SetEnabled(e1 and true or false)
  bar.main.run = r1
  bar.alt:SetShown(l2 ~= nil)
  bar.alt:SetText(l2 or "")
  bar.alt:SetEnabled(e2 and true or false)
  bar.alt.run = r2
  bar.status:SetText(status or "")
  bar.progress:SetShown(prog ~= nil)
  bar.progress:SetProgress(prog or 0)
  Sh.refreshDetail()
  setNavSelected()
end
Sh.refresh = ns.timed("Gold Intel window refresh", function(...)
  Sh.lastFull = GetTime and GetTime() or 0
  return refresh(...)
end)
Sh.refreshSoon = ns.coalesce(function() Sh.refresh() end, 0.15)
ns.refreshUI = Sh.refresh

-- The action bar's main button as it is on screen (GB-002): run, enabled, label; nil when the window
-- is hidden. The "Next action" key runs exactly this, so it never does a hidden page's action.
function Sh.barAction()
  if not win or not win:IsShown() then return nil end
  local m = win.bar.main
  if m.run == nil then refresh() end
  local on = m.enabled
  if on == nil then on = m:IsEnabled() end
  return m.run, on and true or false, m:GetText()
end

-- The 1-second tick: only the badges (gold, session, data age), which are cheap. Lists, the action
-- bar and the pages are rebuilt on events (bags, AH, mail, money, the addon's own messages; see
-- the bottom of this file), debounced. Pages that show a running clock (Home, Scan, Farm) still
-- update each second; everything else gets a full refresh at most every FALLBACK seconds as a safety
-- net (ages like "5 m ago", anything an event didn't cover).
local TIMED = { Home = true, Scan = true, Farm = true }
Sh.FALLBACK = 10
function Sh.tick()
  if not win or not win:IsShown() then return end
  local now = GetTime and GetTime() or 0
  if TIMED[cur] or now - (Sh.lastFull or 0) >= Sh.FALLBACK then return Sh.refresh() end
  local ok, err = pcall(refreshBadges)
  if not ok then ns.logError("badges", err) end
  Sh.ticks = (Sh.ticks or 0) + 1
end

-- ── detail panel ───────────────────────────────────────────────────────────
-- A row's plan and numbers inside the window, above the action bar (instead of a line in chat):
--   Sh.showDetail{ page = the page the row is on (nil: the one on screen),
--                  id = itemID (icon, quality colour), title, tag (the strategy: "Flip"),
--                  lines = { { label, value }, ... } (the numbers, one line), plan = text,
--                  cart = { id, q, max, at, group, sell, to } or nil (Add to cart: ns.cartAddLocal, no AH request),
--                  search = { id, max, want } or nil (Search: one AH search, this button's own press),
--                  searchWhy = why Search is off when it isn't the closed AH (bought at another house...) }
-- returns true when the panel is on screen (false: the window or its page isn't shown; the caller prints).
-- Search is one hardware press for one request (Press.lua), exactly as a row click; nothing here chains
-- a second action. It belongs to the page it was opened on: leaving the page closes it.
local function buildDetail()
  local d = CreateFrame("Frame", nil, win)
  d:SetHeight(DETAIL_H)
  d:EnableMouse(true)
  local bg = d:CreateTexture(nil, "BACKGROUND")
  bg:SetAllPoints()
  ui.paint(bg, C.panel)
  for _, side in ipairs({ "TOP", "BOTTOM" }) do
    local t = d:CreateTexture(nil, "BORDER")
    ui.paint(t, C.border)
    t:SetPoint(side .. "LEFT")
    t:SetPoint(side .. "RIGHT")
    t:SetHeight(1)
  end
  local mark = d:CreateTexture(nil, "ARTWORK")          -- the selection's gold edge, as on the sidebar
  ui.paint(mark, C.gold)
  mark:SetPoint("TOPLEFT")
  mark:SetPoint("BOTTOMLEFT")
  mark:SetWidth(2)
  d.icon = d:CreateTexture(nil, "ARTWORK")
  d.icon:SetSize(20, 20)
  d.icon:SetPoint("TOPLEFT", 10, -7)
  d.icon:SetTexCoord(0.08, 0.92, 0.08, 0.92)
  d.close = ui.button(d, "x", 22, 20, "ghost")
  d.close:SetPoint("TOPRIGHT", -4, -7)                   -- level with the icon and the title
  d.close:SetTip("Close", "Hide these details.")
  d.close:SetScript("OnClick", function() Sh.hideDetail() end)
  d.title = ui.text(d, "normal", C.text)
  d.title:SetPoint("LEFT", d.icon, "RIGHT", 8, 0)
  d.title:SetPoint("RIGHT", d.close, "LEFT", -8, 0)
  d.title:SetWordWrap(false)
  d.figures = ui.text(d, "small", C.text)
  d.figures:SetPoint("TOPLEFT", 10, -32)
  d.figures:SetPoint("TOPRIGHT", -10, -32)
  d.figures:SetWordWrap(false)
  -- Search: one press, one AH search (the row's item, limit and quantity)
  d.search = ui.button(d, "Search", 84, 22, "primary")
  d.search:SetPoint("BOTTOMRIGHT", -8, 8)
  d.search:SetScript("OnClick", ns.pressed(function(self)
    local sp = d.spec and d.spec.search
    if not sp or not self.enabled then return end
    local ok, why = A.search(sp.id, sp.max, sp.want)
    if ok and ns.sell then ns.sell.message = nil end         -- refused: the refusal stays on the bar (GB-003)
    Sh.refreshSoon()
    return ok, why
  end))
  -- Add to cart: the in-game cart (no AH request, so not a press)
  d.cart = ui.button(d, "Add to cart", 94, 22)
  d.cart:SetPoint("RIGHT", d.search, "LEFT", -6, 0)
  d.cart:SetScript("OnClick", function(self)
    local c = d.spec and d.spec.cart
    if not c or not self.enabled then return end
    ns.cartAddLocal(c.id, c.q, c.max, c.at, c.group, c.sell, c.to)
    Sh.refreshSoon()
  end)
  d.plan = ui.text(d, "small", C.muted)
  d.plan:SetHeight(30)                                   -- two lines; longer plans end in "..." (whole on hover)
  d.plan:SetJustifyV("TOP")
  if d.plan.SetMaxLines then d.plan:SetMaxLines(2) end
  d:SetScript("OnEnter", function(self)
    local sp = self.spec
    if not sp then return end
    GameTooltip:SetOwner(self, "ANCHOR_TOP")
    GameTooltip:AddLine(sp.title or "")
    for _, l in ipairs(sp.lines or {}) do GameTooltip:AddDoubleLine(l[1], l[2], C.muted[1], C.muted[2], C.muted[3], 1, 1, 1) end
    if sp.plan and sp.plan ~= "" then GameTooltip:AddLine(sp.plan, 1, 1, 1, true) end
    GameTooltip:Show()
  end)
  d:SetScript("OnLeave", function() GameTooltip:Hide() end)
  d:Hide()
  win.detail = d
  return d
end

function Sh.refreshDetail()
  local d = win and win.detail
  if not d or not d:IsShown() or not d.spec then return end
  local sp = d.spec
  local ah = ns.scan.ahOpen and true or false
  local showSearch = sp.search ~= nil or sp.searchWhy ~= nil
  d.cart:SetShown(sp.cart ~= nil)
  d.search:SetShown(showSearch)
  -- the buttons sit at the bottom right; the plan text ends before whichever are shown
  d.cart:ClearAllPoints()
  if showSearch then d.cart:SetPoint("RIGHT", d.search, "LEFT", -6, 0) else d.cart:SetPoint("BOTTOMRIGHT", -8, 8) end
  d.plan:ClearAllPoints()
  d.plan:SetPoint("TOPLEFT", 10, -50)
  d.plan:SetPoint("TOPRIGHT", d, "TOPRIGHT", -(10 + (showSearch and 90 or 0) + (sp.cart and 100 or 0)), -50)
  d.search:SetEnabled(sp.search ~= nil and ah)
  d.search:SetTip("Search the Auction House", sp.search == nil and sp.searchWhy
    or (ah and "One search for this item with its price limit and quantity. Then the action bar's Buy buys under the limit (one press each)."
        or "Open the Auction House first."))
  if sp.cart then
    local have = ns.cartLineFor and ns.cartLineFor(sp.cart.id, sp.cart.at or D.currentKind())
    d.cart:SetText(have and "In cart" or "Add to cart")
    d.cart:SetTip(have and "In your cart" or "Add to cart",
      have and "This item is already in your cart for that house. Click to set the line to this trade's quantity and limit."
        or "Add this trade's quantity and price limit to your cart for the house you buy it at. It goes to the app with your next save.")
  end
end

function Sh.showDetail(spec)
  if type(spec) ~= "table" or not win or not win:IsShown() then return false end
  if isCompact() then return false end           -- only the badges and the bar show
  local pg = pages[cur]
  if not pg or not pg:IsShown() or (spec.page and spec.page ~= cur) then return false end     -- the row's page isn't on screen
  local d = win.detail or buildDetail()
  d.spec, d.page = spec, cur
  d.icon:SetTexture(spec.icon or ui.itemIcon(spec.id))
  local q = spec.id and ui.qualityColor(ns.itemQuality(spec.id)) or C.text
  ui.textColor(d.title, q)
  d.title:SetText((spec.tag and spec.tag ~= "" and (ui.hex(C.muted) .. spec.tag .. "|r  ") or "") .. tostring(spec.title or ""))
  local parts = {}
  for _, l in ipairs(spec.lines or {}) do parts[#parts + 1] = ui.hex(C.muted) .. tostring(l[1]) .. "|r " .. tostring(l[2]) end
  d.figures:SetText(table.concat(parts, "    "))
  d.plan:SetText(tostring(spec.plan or ""))
  local was = d:IsShown()
  d:Show()
  if not was then
    layout()
    refresh()                     -- the page makes room (Home folds its tiles away while the panel is open)
  end
  Sh.refreshDetail()
  return true
end
function Sh.hideDetail()
  local d = win and win.detail
  if not d or not d:IsShown() then return end
  d:Hide()
  d.spec = nil
  layout()
  refresh()
end
-- the spec on screen (nil: closed)
function Sh.detail() local d = win and win.detail; return d and d:IsShown() and d.spec or nil end

-- ── pages ──────────────────────────────────────────────────────────────────
function Sh.go(key, sub)
  if type(key) == "number" then key = LEGACY[key] or "Home" end
  if not BY[key] then key = "Home" end
  if not win then Sh.build() end
  cur = key
  if sub then
    local n = BY[key]
    if type(sub) == "string" and n and n.lists then         -- a list name ("Deals"): its index
      for i, l in ipairs(n.lists) do if l == sub then sub = i end end
    end
    if type(sub) == "number" then S().sub[key] = sub end
  end
  for k, pg in pairs(pages) do pg:SetShown(k == key) end
  if win.detail and win.detail:IsShown() and win.detail.page ~= key then Sh.hideDetail() end     -- it belongs to its page
  if not pages[key] then
    local pg = CreateFrame("Frame", nil, win.content)
    pg:SetAllPoints()
    local nav = BY[key]
    local page = not nav.lists and ns.homePages[key]
    local ok, err = pcall(function()
      if nav.lists then buildListPage(pg, nav)
      elseif not page then error("no page for this tab (ns.homePages['" .. key .. "'])")
      else page.build(pg) end
    end)
    if not ok then
      -- a broken added tab costs only itself: say so on the page instead of breaking the window
      ns.logError("page:" .. key, err)
      pg.failed = ui.text(pg, "small", C.warn)
      pg.failed:SetPoint("TOPLEFT", 0, -10)
      pg.failed:SetPoint("RIGHT")
      pg.failed:SetText("This page couldn't be built (" .. tostring(err) .. "). /gi errors has the details.")
    end
    pages[key] = pg
  end
  pages[key]:Show()
  S().page = key
  if BY[key].ah and ns.scan.ahOpen then S().ahPage = key end
  if ns.sell then ns.sell.message = nil end
  Sh.refresh()
end

function Sh.build()
  if win then return win end
  Sh.built = true
  win = ui.window(NAME, UIParent, W, H, "Gold Intel", { save = true, win = {
    label = "Main window", minW = MIN_W, minH = Sh.minHeight(), maxW = 1600, maxH = 1200, manageSize = true,
    sizeKey = sizeKey,
    anchored = function() return (Sh.docked or Sh.inTab) and true or false end,
    applyScale = function(f, v)
      S().scale = v                                    -- older versions read it here
      if not Sh.built or not f.nav then return end
      if Sh.inTab then Sh.fitTab(); return end
      -- docked: fit beside the AH again (your scale is the upper bound); a window you dragged keeps its place
      if Sh.docked and not Sh.dockMoved and Sh.redock then Sh.redock() else layout() end
    end,
    onSized = function()
      if Sh.docked and not Sh.dockMoved and Sh.redock then Sh.redock() else layout() end
    end,
    onReset = function()
      if Sh.inTab then Sh.fitTab() elseif Sh.docked and Sh.redock then Sh.redock() else layout() end
    end,
    -- live while dragging the grip (throttled): sidebar rows, badges, then the page (its tables reflow
    -- on their own OnSizeChanged)
    onResize = function(_, _, h)
      if not win.nav or not win.nav:IsShown() then return end
      layoutNav(h)
      fitBadges()
      fitHeader()
      Sh.refreshSoon()
    end,
  } })
  -- docked or not, the window can be dragged (GI-038): a drag while docked moves it for this AH visit
  -- only, and the position you keep away from the AH stays as it was
  win.isLocked = function() return S().locked or Sh.inTab or false end      -- on the AH tab it moves with the AH window
  win.header:HookScript("OnDragStart", function()
    local p = GoldIntelDB.settings.pos and GoldIntelDB.settings.pos.GoldIntelFrame
    Sh.dragSaved = { docked = Sh.docked, pos = p and { p[1], p[2], p[3], p[4] } or false }
  end)
  win.header:HookScript("OnDragStop", function()
    local d = Sh.dragSaved
    Sh.dragSaved = nil
    if not (d and d.docked) then return end
    GoldIntelDB.settings.pos = GoldIntelDB.settings.pos or {}
    GoldIntelDB.settings.pos.GoldIntelFrame = d.pos or nil
    Sh.dockMoved = true
  end)
  if not (GoldIntelDB.settings.pos and GoldIntelDB.settings.pos.GoldIntelFrame) then win:SetPoint("CENTER") end
  win.body:Hide()
  -- header buttons: compact
  win.compactBtn = ui.button(win.header, "-", 24, 22, "ghost")
  win.compactBtn:SetPoint("RIGHT", win.close, "LEFT", -2, 0)
  win.compactBtn:SetScript("OnClick", function()
    if Sh.autoCompact then Sh.autoCompact = false           -- expand what docking made compact (this visit)
    else S().compact = not S().compact end
    Sh.layout()
  end)
  win.compactBtn:SetTip("Compact", "Shrink to the badges and the action bar (click again to expand).")
  -- badges
  local bs = CreateFrame("Frame", nil, win)
  bs:SetPoint("TOPLEFT", 1, -HEAD)
  bs:SetPoint("TOPRIGHT", -1, -HEAD)
  bs:SetHeight(BADGES)
  local jump = { under = "Auctions", cart = "Cart", sold = "Auctions", listed = "Auctions", data = "More" }
  win.badges = {}
  for _, k in ipairs({ "update", "gold", "session", "sold", "listed", "under", "cart", "data", "sync" }) do
    local x = ui.badge(Sh.HEADER[k] and win.header or bs)
    x:SetScript("OnClick", function()
      if k == "sync" then return ns.askSave() end
      if not jump[k] then return end
      -- expand first: compact by choice or by docking (GB-131), else the page would change unseen
      if isCompact() then S().compact, Sh.autoCompact = false, false; layout() end
      Sh.go(jump[k])
    end)
    win.badges[k] = x
  end
  win.badgeStrip = bs
  -- the header line: title, character ......... gold, this house's data age, sync, [-] [x]
  win.badges.sync:SetPoint("RIGHT", win.compactBtn, "LEFT", -6, 0)
  win.badges.data:SetPoint("RIGHT", win.badges.sync, "LEFT", -4, 0)
  win.badges.gold:SetPoint("RIGHT", win.badges.data, "LEFT", -4, 0)
  win.subtitle:ClearAllPoints()
  win.subtitle:SetPoint("LEFT", win.title, "RIGHT", 10, 0)
  win.subtitle:SetPoint("RIGHT", win.badges.gold, "LEFT", -8, 0)
  win.subtitle:SetJustifyH("LEFT")
  ui.textColor(win.subtitle, C.text)
  -- sidebar
  local nav = CreateFrame("Frame", nil, win)
  nav:SetPoint("TOPLEFT", 1, -(HEAD + BADGES))
  nav:SetPoint("BOTTOMLEFT", 1, BAR)
  local nbg = nav:CreateTexture(nil, "BACKGROUND")
  nbg:SetAllPoints()
  ui.paint(nbg, C.header)
  nav.buttons = {}
  -- added tabs make the sidebar longer: rows shrink (down to 18 px in a short window) so all fit above
  -- the << button; layoutNav places them (and again when the window is resized)
  for i, n in ipairs(NAV) do
    local b = CreateFrame("Button", nil, nav)
    b.sel = b:CreateTexture(nil, "BACKGROUND")
    b.sel:SetAllPoints()
    ui.paint(b.sel, C.raised)
    b.sel:Hide()
    local edge = b:CreateTexture(nil, "ARTWORK")
    edge:SetPoint("TOPLEFT")
    edge:SetPoint("BOTTOMLEFT")
    edge:SetWidth(2)
    ui.paint(edge, C.gold)
    edge:SetShown(false)
    b.edge = edge
    b.hl = b:CreateTexture(nil, "HIGHLIGHT")
    b.hl:SetAllPoints()
    ui.paint(b.hl, C.hover)
    b.icon = b:CreateTexture(nil, "ARTWORK")
    b.icon:SetSize(18, 18)
    b.icon:SetPoint("LEFT", 10, 0)
    b.icon:SetTexture(n.icon)
    b.icon:SetTexCoord(0.08, 0.92, 0.08, 0.92)
    b.label = ui.text(b, "small", C.muted)
    b.label:SetPoint("LEFT", b.icon, "RIGHT", 8, 0)
    b.label:SetPoint("RIGHT", -4, 0)             -- never past the sidebar's edge (GB-132); the full name is in the tooltip
    b.label:SetWordWrap(false)
    b.label:SetText(n.nav or n.label)
    b.key = n.key
    b:SetScript("OnClick", function() Sh.go(n.key) end)
    b:SetScript("OnEnter", function(self)
      GameTooltip:SetOwner(self, "ANCHOR_RIGHT")
      GameTooltip:AddLine(n.label)
      if n.ah then GameTooltip:AddLine("Works at the Auction House", C.muted[1], C.muted[2], C.muted[3]) end
      if n.ext then GameTooltip:AddLine("The app's data (Save now loads newer)", C.muted[1], C.muted[2], C.muted[3]) end
      GameTooltip:Show()
    end)
    b:SetScript("OnLeave", function() GameTooltip:Hide() end)
    local sel = b.sel
    b.sel = { SetShown = function(_, on) sel:SetShown(on); edge:SetShown(on) end }
    nav.buttons[i] = b
  end
  win.navToggle = ui.button(nav, "<<", 28, 20, "ghost")
  win.navToggle:SetPoint("BOTTOMLEFT", 4, 4)
  win.navToggle:SetScript("OnClick", function() S().navMini = not S().navMini; Sh.layout() end)
  win.navToggle:SetTip("Sidebar", "Show or hide the page names.")
  win.nav = nav
  -- content
  win.content = CreateFrame("Frame", nil, win)
  -- action bar
  local bar = CreateFrame("Frame", nil, win)
  bar:SetPoint("BOTTOMLEFT", 1, 1)
  bar:SetPoint("BOTTOMRIGHT", -1, 1)
  bar:SetHeight(BAR)
  local bbg = bar:CreateTexture(nil, "BACKGROUND")
  bbg:SetAllPoints()
  ui.paint(bbg, C.header)
  bar.progress = ui.progress(bar, W - 2, 3)        -- anchored to both edges: follows the window's width
  bar.progress:SetPoint("TOPLEFT")
  bar.progress:SetPoint("TOPRIGHT")
  bar.status = ui.text(bar, "small", C.text)
  bar.status:SetPoint("TOPLEFT", 10, -9)
  bar.status:SetPoint("RIGHT", -10, 0)
  bar.status:SetWordWrap(false)
  bar.main = ui.button(bar, "", 220, 28, "primary")
  bar.main:SetPoint("BOTTOMLEFT", 10, 6)
  bar.main:SetScript("OnClick", ns.pressed(function(self) if self.run then self.run() end end))
  bar.main:SetTip("Next action", "One press, one action: buy, post, cancel, search or scan, depending on the page. Bind a key: Options > Key Bindings > AddOns > Gold Intel.")
  bar.alt = ui.button(bar, "", 150, 28)
  bar.alt:SetPoint("LEFT", bar.main, "RIGHT", 6, 0)
  bar.alt:SetScript("OnClick", ns.pressed(function(self) if self.run then self.run() end end))
  win.bar = bar
  -- one-second tick: badges and clocks only (Sh.tick); the rest refreshes on events
  local acc = 0
  win:SetScript("OnUpdate", function(_, dt)
    acc = acc + dt
    if acc >= 1 then acc = 0; Sh.tick() end
  end)
  win:HookScript("OnShow", function() Sh.refresh() end)
  -- closed (x, Esc) while on the AH tab: leave the tab too, or it would stay selected and empty
  win:HookScript("OnHide", function()
    if not Sh.inTab then return end
    Sh.leaveTab(true)
  end)
  layout()
  return win
end

-- ── open / close / docking ─────────────────────────────────────────────────
-- the guide, the first time the window opens
function Sh.maybeGuide()
  if S().guideDone or Sh.guideQueued then return end
  Sh.guideQueued = true
  C_Timer.After(0.3, function()
    Sh.guideQueued = nil
    if win and win:IsShown() and not S().guideDone and not Sh.guideStep() then Sh.guide(1) end
  end)
end

function ns.toggleUI(page)
  if not win then Sh.build() end
  -- at the AH, opening it means opening its tab
  if Sh.inTab and not page then return Sh.leaveTab(true) end
  if (page or not win:IsShown()) and Sh.selectTab() then
    if page then Sh.go(page) end
    return
  end
  if page or not win:IsShown() then
    win:Show()
    Sh.go(page or S().page or "Home")
    Sh.maybeGuide()
  else
    win:Hide()
  end
end
function ns.uiShown() return win and win:IsShown() end

-- Dock where the whole window fits beside the AH (GI-038; UNVERIFIED in game, C-09):
--   1. its right (under the Scan button), else its left, at your window size;
--   2. else the same, scaled down to fit (not below DOCK_MIN_SCALE, so the text stays readable);
--   3. else not docked: the window stays where you put it, compact (header, badges, action bar) for
--      this AH visit so it covers as little as possible (+ expands it).
-- It never sits over the AH's own columns and buttons, and it can always be dragged.
Sh.DOCK_MIN_SCALE = 0.75
function Sh.dockSide()
  local scale = Sh.userScale()
  local w = Wn.size(NAME, "d")                    -- the docked size (yours unless you resized it at the AH)
  local side, room, best = ui.sideWithRoom(AuctionHouseFrame, w, scale)
  if side or not room then return side or "right", scale end
  local fit = math.floor(room / w * 100) / 100
  if fit >= Sh.DOCK_MIN_SCALE then return best, fit end
  return nil, scale
end

local function dock()
  if not AuctionHouseFrame then return end
  local side, scale = Sh.dockSide()
  Sh.dockMoved = nil
  if not side then
    Sh.docked, Sh.dockScale = false, nil
    Sh.autoCompact = not S().compact
    layout()
    return
  end
  Sh.autoCompact = false
  Sh.dockScale = (scale ~= Sh.userScale()) and scale or nil
  layout()
  win:ClearAllPoints()
  if side == "right" then
    win:SetPoint("TOPLEFT", AuctionHouseFrame, "TOPRIGHT", 4, -56)     -- under the Scan button
  else
    win:SetPoint("TOPRIGHT", AuctionHouseFrame, "TOPLEFT", -4, -28)
  end
  Sh.docked = side
  layout()                                          -- the docked size (dw / dh) now applies
end
Sh.redock = function() if win and AuctionHouseFrame and ns.scan.ahOpen then dock() else layout() end end
local function undock()
  local was = Sh.docked
  Sh.docked, Sh.dockScale, Sh.dockMoved = false, nil, nil
  if Sh.autoCompact then Sh.autoCompact = false; layout() end
  if not was then return end
  layout()
  win:ClearAllPoints()
  local p = GoldIntelDB.settings.pos and GoldIntelDB.settings.pos.GoldIntelFrame
  if p then win:SetPoint(p[1], UIParent, p[2], p[3], p[4]) else win:SetPoint("CENTER") end
end

function Sh.toggleAH()
  if not win then Sh.build() end
  if Sh.inTab then return Sh.leaveTab(true) end
  if not win:IsShown() and Sh.selectTab() then return end
  if win:IsShown() then win:Hide() else win:Show(); Sh.go(S().ahPage or "Buy") end
end

-- ── the tab in Blizzard's AH window ────────────────────────────────────────
-- A "Gold Intel" tab beside Buy / Sell / Auctions and other addons' tabs. Nothing shows until it is clicked,
-- and no click on a tab sends an AH request. Two ways to add it:
--   shared   LibAHTab-1-0 is loaded (Auctionator and others bring it): its CreateTab / SetSelected, so every
--            addon's tab stands in one row and only one is open. Gold Intel doesn't ship the library.
--   own      no library: a button made from Blizzard's tab template. Our page lies over Blizzard's, whose
--            display mode is never written from here (written by an addon it can taint Blizzard's window).
-- The window itself isn't re-parented: it is laid over `host` (the AH window's inside) while the tab is open.
local TAB_ID, TAB_TEXT = "GoldIntel", "Gold Intel"
local TAB_TOP, TAB_BOTTOM, TAB_SIDE = 22, 27, 4         -- Blizzard's title bar, its money strip, its edges
local host, tab, tabLib

local function tabOn() return GoldIntelDB.settings.ahTab ~= false end

-- size and scale that fill the host: your scale, smaller when the window's minimum size wouldn't fit
function Sh.fitTab()
  if not (win and host and Sh.inTab) then return end
  local ok, w, h = pcall(function()
    local k = host:GetEffectiveScale() / UIParent:GetEffectiveScale()
    return host:GetWidth() * k, host:GetHeight() * k
  end)
  if ok and type(w) == "number" and type(h) == "number" and w > 0 and h > 0 then
    local s = math.min(Sh.userScale(), w / MIN_W, h / Sh.minHeight())
    Sh.tabScale, Sh.tabW, Sh.tabH = s, w / s, h / s
  else
    Sh.tabScale, Sh.tabW, Sh.tabH = nil, nil, nil
  end
  win:ClearAllPoints()
  win:SetPoint("TOPLEFT", host, "TOPLEFT", 0, 0)
  layout()
end

local function enterTab()
  if Sh.inTab then return end
  Sh.build()
  -- how the window was before this visit's first click on the tab: put back when the AH closes
  Sh.tabWas = Sh.tabWas or { shown = win:IsShown() and true or false, page = cur }
  Sh.inTab = true
  Sh.fitTab()
  win:Show()
  Sh.go(S().ahPage or "Buy")
  if ns.ah.bz and ns.ah.bz.refresh then ns.ah.bz.refresh() end            -- the cart strip would cover the tabs
  Sh.maybeGuide()
end

-- another tab was opened, or ours was closed: hidden, with your own size and place back for later
local function exitTab()
  if not Sh.inTab then return end
  Sh.inTab, Sh.tabScale, Sh.tabW, Sh.tabH = false, nil, nil, nil
  layout()
  win:ClearAllPoints()
  local p = GoldIntelDB.settings.pos and GoldIntelDB.settings.pos.GoldIntelFrame
  if p then win:SetPoint(p[1], UIParent, p[2], p[3], p[4]) else win:SetPoint("CENTER") end
  win:Hide()
  if ns.ah.bz and ns.ah.bz.refresh then ns.ah.bz.refresh() end
end

local function look(fn, ...) if type(fn) == "function" then pcall(fn, ...) end end
-- own tab only: how Blizzard's tabs and title look (nothing Blizzard's code reads)
-- neighbours: other addons' tab buttons found in the row. `under`: the one that was open when ours was clicked; its
-- page is still there under ours, so leaving ours goes back to it (blizzard = true: Blizzard's page was asked for).
local neighbours, under = {}, nil
local function ownLook(open, blizzard)
  local f = AuctionHouseFrame
  local sel
  if open then
    under = nil
    for b in pairs(neighbours) do
      if b.IsEnabled and not b:IsEnabled() then under = b end
      look(PanelTemplates_DeselectTab, b)
    end
  end
  local back = not open and not blizzard and under or nil
  if not open then under = nil end
  if not open and type(PanelTemplates_GetSelectedTab) == "function" then
    local ok, v = pcall(PanelTemplates_GetSelectedTab, f)
    sel = ok and v or nil
  end
  for i, t in ipairs(f.Tabs) do look((not open and not back and i == (sel or 1)) and PanelTemplates_SelectTab or PanelTemplates_DeselectTab, t) end
  look(open and PanelTemplates_SelectTab or PanelTemplates_DeselectTab, tab)
  if back then look(PanelTemplates_SelectTab, back) end
  if open then look(f.SetTitle, f, TAB_TEXT) elseif not back then look(f.UpdateTitle, f) end
end

local function makeHost(f)
  host = CreateFrame("Frame", "GoldIntelAHHost", f)
  host:SetPoint("TOPLEFT", f, "TOPLEFT", TAB_SIDE, -TAB_TOP)
  host:SetPoint("BOTTOMRIGHT", f, "BOTTOMRIGHT", -TAB_SIDE, TAB_BOTTOM)
  host:SetFrameLevel((f:GetFrameLevel() or 1) + 10)
  host:EnableMouse(true)                                  -- no clicks through to Blizzard's page underneath
  local bg = host:CreateTexture(nil, "BACKGROUND")
  bg:SetAllPoints()
  ui.paint(bg, { C.bg[1], C.bg[2], C.bg[3], 1 })
  host:Hide()
  host:SetScript("OnShow", enterTab)
  host:SetScript("OnHide", exitTab)
  host:SetScript("OnSizeChanged", function() if Sh.inTab then Sh.fitTab() end end)
end

-- own tab only: stand after the last tab in the row, other addons' included (without the library each of them
-- anchors to Blizzard's last tab), and make way when one of theirs is clicked: not all of them tell Blizzard's window.
local function placeOwnTab()
  local f = AuctionHouseFrame
  local last = f.Tabs[#f.Tabs]
  local blizz = {}
  for _, t in ipairs(f.Tabs) do blizz[t] = true end
  local after = last
  pcall(function()
    local top, right = last:GetTop(), last:GetRight()
    if not (top and right) then return end
    local function look1(b, deeper)
      if b == tab or b == host or blizz[b] then return end
      if b:IsObjectType("Button") and b:IsVisible() and b:GetTop() and math.abs(b:GetTop() - top) < 12 and b:GetLeft() >= last:GetRight() - 1 then
        if b:GetRight() > right then after, right = b, b:GetRight() end
        if not neighbours[b] then
          neighbours[b] = true
          b:HookScript("OnClick", function() if host:IsShown() then host:Hide(); Sh.ownTabOff() end end)
        end
      elseif deeper then
        for _, c in ipairs({ b:GetChildren() }) do look1(c, false) end
      end
    end
    for _, c in ipairs({ f:GetChildren() }) do look1(c, true) end
  end)
  tab:ClearAllPoints()
  -- a button that is itself anchored to ours can't be our anchor: then after Blizzard's last tab
  if not pcall(tab.SetPoint, tab, "TOPLEFT", after, "TOPRIGHT", 3, 0) then tab:SetPoint("TOPLEFT", last, "TOPRIGHT", 3, 0) end
end
local function placeSoon() C_Timer.After(0, placeOwnTab); C_Timer.After(0.2, placeOwnTab) end    -- some addons add theirs late
-- our tab no longer looks selected; Blizzard's tabs and title are whoever's was clicked to set
function Sh.ownTabOff() look(PanelTemplates_DeselectTab, tab) end

-- Add the tab (once a session). True when it is there; false when this client's AH window has no tab row.
function Sh.makeTab()
  if tab then
    tab:Show()
    if not tabLib then placeSoon() end
    return true
  end
  local f = AuctionHouseFrame
  if type(f) ~= "table" or type(f.Tabs) ~= "table" or #f.Tabs == 0 then return false end
  if not host then makeHost(f) end
  local lib
  if LibStub then
    local ok, l = pcall(function() return LibStub("LibAHTab-1-0", true) end)
    if ok and type(l) == "table" and type(l.CreateTab) == "function" and type(l.SetSelected) == "function"
      and type(l.GetButton) == "function" then lib = l end
  end
  if lib then
    local ok, b = pcall(function()
      lib:CreateTab(TAB_ID, host, TAB_TEXT, TAB_TEXT)
      return lib:GetButton(TAB_ID)
    end)
    if not ok or type(b) ~= "table" then ns.logError("ahtab", b); return false end
    tab, tabLib = b, lib
    return true
  end
  local ok, b = pcall(CreateFrame, "Button", "GoldIntelAHTab", f, "AuctionHouseFrameDisplayModeTabTemplate")
  if not ok or type(b) ~= "table" then ns.logError("ahtab", b); return false end
  tab = b
  tab:SetText(TAB_TEXT)
  look(PanelTemplates_TabResize, tab, 20, nil, 70)
  look(PanelTemplates_DeselectTab, tab)
  tab:SetScript("OnClick", function() Sh.selectTab() end)
  placeOwnTab()
  placeSoon()                                             -- again once every addon has made its tabs
  -- any change of Blizzard's page (its own tabs, another addon's) puts ours away
  hooksecurefunc(f, "SetDisplayMode", function()
    if host:IsShown() then host:Hide(); ownLook(false, true) end
  end)
  return true
end

-- Open the tab; false when there is none to open (away from the AH, turned off, no tab row)
function Sh.selectTab()
  if Sh.inTab then return true end
  local f = AuctionHouseFrame
  if not (tab and Sh.tabVisit and ns.scan.ahOpen and f and f:IsShown()) then return false end
  if tabLib then
    local ok, err = pcall(tabLib.SetSelected, tabLib, TAB_ID)
    if not ok then ns.logError("ahtab", err); return false end
  else
    ownLook(true)
    host:Show()
  end
  return Sh.inTab and true or false
end

-- Back to Blizzard's page. closed: you closed Gold Intel itself, so a window open before the visit stays closed too
function Sh.leaveTab(closed)
  if not Sh.inTab then return end
  if closed and Sh.tabWas then Sh.tabWas.shown = false end
  local f, modes = AuctionHouseFrame, AuctionHouseFrameDisplayMode
  if tabLib then
    -- the library hid Blizzard's page: only Blizzard's Buy page brings one back
    if f and f:IsShown() and type(modes) == "table" and modes.Buy then pcall(f.SetDisplayMode, f, modes.Buy) end
  else
    ownLook(false)
  end
  host:Hide()
  exitTab()
end

-- A key binding pressed at the AH while the window is hidden behind its tab: that press only opens the tab,
-- so nothing is bought, posted or cancelled from a page you can't see. True when the press was used.
function Sh.revealTab(page)
  if win and win:IsShown() then return false end
  if not Sh.selectTab() then return false end
  if page then Sh.go(page) end
  return true
end

local function openVisit(retried)
  Sh.atAH, Sh.tabVisit = nil, nil
  -- the setting is read once a visit: changing it in between applies from the next one
  if tabOn() then
    -- Blizzard loads its AH window on demand: if it isn't there yet, look once more on the next frame
    if AuctionHouseFrame == nil and not retried then
      C_Timer.After(0, function() if ns.scan.ahOpen then openVisit(true) end end)
      return
    end
    if Sh.makeTab() then
      Sh.tabVisit = true
      if win and win:IsShown() then Sh.refresh() end      -- a window you had open stays as it is
      return
    end
  elseif tab then tab:Hide() end
  if not GoldIntelDB.settings.ahPanel then return end
  Sh.atAH = true                         -- this visit opened / docked the window: closing the AH undoes it
  Sh.build()
  Sh.wasShown = win:IsShown()
  Sh.prevPage = cur
  dock()
  win:Show()
  Sh.go(S().ahPage or "Buy")
  Sh.maybeGuide()
end
ns.on("AUCTION_HOUSE_SHOW", function() openVisit(false) end)
ns.on("AUCTION_HOUSE_CLOSED", function()
  local was = Sh.tabWas
  Sh.tabVisit, Sh.tabWas = nil, nil
  if host then host:Hide() end              -- the next visit starts on Blizzard's page
  if not win then return end
  exitTab()
  -- own tab: Blizzard disables the selected tab's button, so it must not stay selected
  if tab and not tabLib and AuctionHouseFrame then ownLook(false, true) end
  if was and was.shown and not win:IsShown() then
    win:Show()
    if was.page and not BY[was.page].ah then Sh.go(was.page) else Sh.refresh() end
  end
  -- 'Open beside the AH' off: the AH never touched the window, so closing it doesn't either (GB-126)
  if not Sh.atAH then if win:IsShown() then Sh.refresh() end; return end
  Sh.atAH = nil
  local was = Sh.wasShown
  undock()
  if was then
    if Sh.prevPage and not BY[Sh.prevPage].ah then Sh.go(Sh.prevPage) else Sh.refresh() end
  else
    win:Hide()
  end
  Sh.wasShown = nil
end)

-- The Session badge counts from the login, not from the last /reload (GB-128): the login's gold is kept
-- per character. PLAYER_ENTERING_WORLD's isInitialLogin / isReloadingUi decide when the client sends them
-- (in-client check); without them, the same client run (GetTime() not gone back) counts as a reload.
local function noteLogin(initial)
  local money = GetMoney and GetMoney() or 0
  local now = GetTime and GetTime() or 0
  local c = GoldIntelCharDB
  local saved = c and type(c.loginMoney) == "table" and c.loginMoney or nil
  local keep = saved and type(saved.m) == "number" and
    (initial == false or (initial == nil and type(saved.at) == "number" and saved.at <= now))
  if keep then
    Sh.loginMoney = saved.m
  else
    Sh.loginMoney = money
    if c then c.loginMoney = { m = money, at = now } end
  end
end
ns.on("PLAYER_LOGIN", function() noteLogin(nil) end)
ns.on("PLAYER_ENTERING_WORLD", function(_, isInitialLogin, isReloadingUi)
  if isInitialLogin == true then noteLogin(true) elseif isReloadingUi == true then noteLogin(false) end
  Sh.refreshSoon()
end)

for _, m in ipairs({ "SCAN", "SESSION", "PROFESSIONS", "RECIPES", "DIAGNOSTICS", "LOGIN", "NAMES", "DIRTY", "AHPANEL", "ROUTE", "SOLD" }) do
  ns.listen(m, Sh.refreshSoon)
end
ns.on("PLAYER_MONEY", function() Sh.refreshSoon() end)

-- Game events that change what the window shows: one refresh 0.15 s after the first of a burst
-- (BAG_UPDATE fires per bag, the AH and mail several times per action), through the same debounce
-- as the addon's own messages and PLAYER_MONEY above. Registered one by one with pcall: an event this
-- client doesn't have is skipped instead of breaking the addon.
Sh.refreshEvent = function() if win and win:IsShown() then Sh.refreshSoon() end end
Sh.EVENTS = { "BAG_UPDATE", "BAG_UPDATE_DELAYED",
  "OWNED_AUCTIONS_UPDATED", "AUCTION_HOUSE_AUCTION_CREATED", "AUCTION_CANCELED", "AUCTION_HOUSE_PURCHASE_COMPLETED",
  "COMMODITY_SEARCH_RESULTS_UPDATED", "ITEM_SEARCH_RESULTS_UPDATED", "AUCTION_HOUSE_BROWSE_RESULTS_UPDATED",
  "COMMODITY_PURCHASE_SUCCEEDED", "COMMODITY_PURCHASE_FAILED", "AUCTION_HOUSE_THROTTLED_SYSTEM_READY",
  "MAIL_SHOW", "MAIL_INBOX_UPDATE", "MAIL_CLOSED", "MAIL_SEND_SUCCESS", "MERCHANT_SHOW", "MERCHANT_CLOSED" }
do
  local ef = CreateFrame("Frame")
  Sh.eventsRegistered = {}
  for _, e in ipairs(Sh.EVENTS) do
    if pcall(ef.RegisterEvent, ef, e) then Sh.eventsRegistered[#Sh.eventsRegistered + 1] = e end
  end
  ef:SetScript("OnEvent", function() Sh.refreshEvent() end)
end

-- ── first-run guide ────────────────────────────────────────────────────────
local GUIDE = {
  { target = "nav", title = "Everything in one place",
    text = "Pick a page here. Buy, Cart, Sell, My auctions and Snipe work at the Auction House: there, click the Gold Intel tab at the bottom of its window (without the tab, this window opens beside it). << hides the page names." },
  { target = "bar", title = "One button for the next thing",
    text = "The gold button always does the next useful thing on this page: buy, post, cancel, check or scan. One press, one action. Bind a key for it: Options > Key Bindings > AddOns > Gold Intel." },
  { target = "badges", title = "Your status at a glance",
    text = "The top line has your gold, how fresh this house's prices are and what is waiting to be saved; under it this session, sales today, undercuts and the cart. Click a badge to jump there. In the app, + Cart on any page and Send to game fills the Cart page after a /reload here. - in the header makes the window compact." },
}
local guideFrame
function Sh.guide(step)
  if not win then return end
  if not guideFrame then
    guideFrame = CreateFrame("Frame", nil, win)
    guideFrame:SetAllPoints()
    guideFrame:SetFrameLevel((win:GetFrameLevel() or 1) + 30)
    guideFrame:EnableMouse(true)
    local dim = guideFrame:CreateTexture(nil, "BACKGROUND")
    dim:SetAllPoints()
    ui.paint(dim, C.shade)
    guideFrame.ring = CreateFrame("Frame", nil, guideFrame)
    for _, side in ipairs({ "TOP", "BOTTOM", "LEFT", "RIGHT" }) do
      local t = guideFrame.ring:CreateTexture(nil, "OVERLAY")
      ui.paint(t, C.gold)
      if side == "TOP" or side == "BOTTOM" then t:SetPoint(side .. "LEFT"); t:SetPoint(side .. "RIGHT"); t:SetHeight(2)
      else t:SetPoint("TOP" .. side); t:SetPoint("BOTTOM" .. side); t:SetWidth(2) end
    end
    local box = CreateFrame("Frame", nil, guideFrame)
    box:SetSize(330, 120)
    box:SetPoint("CENTER", 40, 30)
    local bbg = box:CreateTexture(nil, "BACKGROUND")
    bbg:SetAllPoints()
    ui.paint(bbg, C.header)
    guideFrame.title = ui.text(box, "normal", C.gold)
    guideFrame.title:SetPoint("TOPLEFT", 12, -10)
    guideFrame.text = ui.text(box, "small", C.text)
    guideFrame.text:SetPoint("TOPLEFT", 12, -30)
    guideFrame.text:SetPoint("RIGHT", -12, 0)
    guideFrame.step = ui.text(box, "tiny", C.muted)
    guideFrame.step:SetPoint("BOTTOMLEFT", 12, 12)
    guideFrame.next = ui.button(box, "Next", 80, 22, "primary")
    guideFrame.next:SetPoint("BOTTOMRIGHT", -10, 8)
    guideFrame.skip = ui.button(box, "Skip", 60, 22, "ghost")
    guideFrame.skip:SetPoint("RIGHT", guideFrame.next, "LEFT", -6, 0)
    guideFrame.skip:SetScript("OnClick", function() S().guideDone = true; guideFrame:Hide() end)
    guideFrame.box = box
  end
  local g = GUIDE[step]
  if not g then S().guideDone = true; guideFrame:Hide(); return end
  if isCompact() and g.target == "nav" then S().compact = false; layout() end
  local target = g.target == "nav" and win.nav or g.target == "bar" and win.bar or win.badgeStrip
  guideFrame.ring:ClearAllPoints()
  guideFrame.ring:SetPoint("TOPLEFT", target, "TOPLEFT", -2, 2)
  guideFrame.ring:SetPoint("BOTTOMRIGHT", target, "BOTTOMRIGHT", 2, -2)
  guideFrame.title:SetText(g.title)
  guideFrame.text:SetText(g.text)
  guideFrame.step:SetText(step .. " of " .. #GUIDE)
  guideFrame.next:SetText(step == #GUIDE and "Done" or "Next")
  guideFrame.next:SetScript("OnClick", function() Sh.guide(step + 1) end)
  guideFrame.current = step
  guideFrame:Show()
end
function Sh.guideStep() return guideFrame and guideFrame:IsShown() and guideFrame.current or nil end

-- ── Settings page: look and feel ───────────────────────────────────────────
function ns.buildDisplaySettings(p, y)
  local u = S()
  -- every window's scale and size (Windows.lua): pick the window, slide; Reset window / Reset all below
  local wrow = Wn.settingsRow(p, y)
  local alpha = ui.slider(p, "Background", 150, Sh.ALPHA_MIN, 1, 0.05, "%.0f%%", function(v) S().alpha = v; Sh.layout() end)
  alpha:SetPoint("TOPLEFT", 300, y)
  alpha:SetValue(Sh.alpha())
  alpha.value:SetText(string.format("%d%%", math.floor(Sh.alpha() * 100 + 0.5)))
  alpha.slider:HookScript("OnValueChanged", function(_, v) alpha.value:SetText(string.format("%d%%", math.floor(v * 100 + 0.5))) end)
  local checks = {
    { "locked", "Lock the window in place" },
    { "compact", "Compact (badges and action bar only)" },
    { "navMini", "Icons only in the sidebar" },
    { "bagColors", "Colour bag items: green = auction, gold = vendor, purple = disenchant" },
    { "toasts", "Pop up when an auction sells" },
  }
  local cy = y - 44
  p.displayChecks = {}
  for i, c in ipairs(checks) do
    local cb = ui.check(p, c[2], function(on)
      S()[c[1]] = on
      Sh.layout()
      if c[1] == "bagColors" and ns.paintBags then ns.paintBags() end
    end)
    cb:SetWidth(460)
    cb:SetPoint("TOPLEFT", 0, cy - (i - 1) * 20)
    cb:SetChecked(u[c[1]])
    p.displayChecks[c[1]] = cb
  end
  cy = cy - #checks * 20 - 6
  local guideBtn = ui.button(p, "Show the guide", 110, 22)
  guideBtn:SetPoint("TOPLEFT", 0, cy)
  guideBtn:SetScript("OnClick", function() Sh.guide(1) end)
  local unhide = ui.button(p, "Show hidden items", 124, 22)
  unhide:SetPoint("LEFT", guideBtn, "RIGHT", 6, 0)
  wrow.reset:SetPoint("LEFT", unhide, "RIGHT", 6, 0)
  wrow.all:SetPoint("LEFT", wrow.reset, "RIGHT", 6, 0)
  unhide:SetScript("OnClick", function() S().ignore = {}; ns.print("Hidden list items are shown again."); Sh.refresh() end)
  p:HookScript("OnShow", function()
    for k, cb in pairs(p.displayChecks) do cb:SetChecked(S()[k]) end
  end)
  return cy - 28
end

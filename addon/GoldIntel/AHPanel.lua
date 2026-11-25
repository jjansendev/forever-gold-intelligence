-- The Gold Intel panel at the Auction House:
--   Deals / Flips / Vendor / Shopping / Mine lists from the app (GoldIntelData.lua); click a row to
--   search the AH for it and see how many are listed at or below the target price.
--   Prices from every AH search (yours or Blizzard's) count as this session's freshest data and are
--   saved with your next save as a partial scan, so the app learns them too.
--   Quick scan: searches your important items one after another (watchlist, shopping list, deals,
--   flips, undercuts) when the full scan is on its 15-minute cooldown.
--   Posting helper: a suggested price next to Blizzard's sell form; "Use" fills it in. You post.
--   Undercuts: after a full scan or search, your listings that are no longer the cheapest.
-- Never buys, posts or cancels anything itself.
local _, ns = ...
local D = ns.data

ns.ah = { results = {}, mine = {}, others = {}, undercuts = {}, quick = nil }
local A = ns.ah

-- ── listings seen (full scans and searches) ────────────────────────────────
local scanMine, scanOthers = {}, {}

function ns.beforeFullScan() wipe(scanMine); wipe(scanOthers) end

function ns.noteListing(itemID, unit, mine, kind)
  kind = kind or D.currentKind()
  if mine then
    if not scanMine[itemID] or unit < scanMine[itemID] then scanMine[itemID] = unit end
  else
    if not scanOthers[itemID] or unit < scanOthers[itemID] then scanOthers[itemID] = unit end
    D.seen(itemID, unit, kind)
  end
end

-- your listings priced above someone else's cheapest: { id, mine, lowest }
local function computeUndercuts(mine, others)
  local out = {}
  for id, m in pairs(mine) do
    local o = others[id]
    if o and o < m then table.insert(out, { id = id, mine = m, lowest = o }) end
  end
  table.sort(out, function(a, b) return (a.mine - a.lowest) > (b.mine - b.lowest) end)
  return out
end
ns.computeUndercuts = computeUndercuts

function ns.afterFullScan()
  A.mine, A.others = {}, {}
  for k, v in pairs(scanMine) do A.mine[k] = v end
  for k, v in pairs(scanOthers) do A.others[k] = v end
  A.undercuts = computeUndercuts(A.mine, A.others)
  if #A.undercuts > 0 and GoldIntelDB.settings.undercutWarning then
    ns.print(string.format("You've been undercut on %d item(s): see Mine in the Gold Intel panel.", #A.undercuts))
  end
  ns.emit("AHPANEL")
end

-- ── search results (any search, ours or Blizzard's) ────────────────────────
local searchRows = {}     -- itemID -> compact rows like the scanner's, for the save
local searchMeta = {}     -- itemID -> { t, neutral }

local function num(v) if type(v) == "number" and not ns.isSecret(v) then return v end end

local function summarise(itemID, listings)
  -- listings: { unit, qty, mine }
  local target = A.target and A.target.id == itemID and A.target.max or nil
  local lowest, under, cost, mineMin, otherMin = nil, 0, 0, nil, nil
  for _, l in ipairs(listings) do
    if not lowest or l.unit < lowest then lowest = l.unit end
    if l.mine then mineMin = math.min(mineMin or l.unit, l.unit) else otherMin = math.min(otherMin or l.unit, l.unit) end
    if target and l.unit <= target and not l.mine then under, cost = under + l.qty, cost + l.qty * l.unit end
  end
  local r = { id = itemID, lowest = lowest, target = target, under = under, cost = cost, count = #listings, t = ns.now() }
  A.results[itemID] = r
  local kind = D.currentKind()
  if otherMin then D.seen(itemID, otherMin, kind) end
  -- undercut state for this item from the search
  if mineMin then A.mine[itemID] = mineMin end
  if otherMin then A.others[itemID] = otherMin end
  A.undercuts = computeUndercuts(A.mine, A.others)
  local rows = {}
  for _, l in ipairs(listings) do
    rows[#rows + 1] = string.format("%d,%d,%d,0,,,", itemID, l.qty, math.floor(l.unit * l.qty + 0.5))
  end
  searchRows[itemID] = rows
  searchMeta[itemID] = { t = ns.now(), neutral = ns.scan.house and ns.scan.house.neutral or false }
  if A.quick and A.quick.waiting == itemID then A.quickNext() end
  ns.emit("AHPANEL")
  return r
end
A.summarise = summarise

ns.on("COMMODITY_SEARCH_RESULTS_UPDATED", function(_, itemID)
  itemID = num(itemID)
  if not itemID then return end
  local okN, n = ns.safe(C_AuctionHouse.GetNumCommoditySearchResults, itemID)
  if not okN or not num(n) then return end
  local list = {}
  for i = 1, math.min(n, 500) do
    local ok, info = ns.safe(C_AuctionHouse.GetCommoditySearchResultInfo, itemID, i)
    if ok and type(info) == "table" and num(info.unitPrice) and num(info.quantity) then
      local mine = (num(info.numOwnerItems) or 0) > 0 or info.containsOwnerItem == true
      list[#list + 1] = { unit = info.unitPrice, qty = info.quantity, mine = mine }
    end
  end
  summarise(itemID, list)
end)

ns.on("ITEM_SEARCH_RESULTS_UPDATED", function(_, itemKey)
  if type(itemKey) ~= "table" then return end
  local itemID = num(itemKey.itemID)
  if not itemID then return end
  local okN, n = ns.safe(C_AuctionHouse.GetNumItemSearchResults, itemKey)
  if not okN or not num(n) then return end
  local list = {}
  for i = 1, math.min(n, 500) do
    local ok, info = ns.safe(C_AuctionHouse.GetItemSearchResultInfo, itemKey, i)
    if ok and type(info) == "table" and num(info.buyoutAmount) and info.buyoutAmount > 0 then
      local qty = num(info.quantity) or 1
      list[#list + 1] = { unit = info.buyoutAmount / qty, qty = qty, mine = info.containsOwnerItem == true }
    end
  end
  summarise(itemID, list)
end)

-- Searches made this AH visit become one partial scan in the save (so the app learns them).
local function flushSearches()
  local n = 0
  for _ in pairs(searchRows) do n = n + 1 end
  if n == 0 then return 0 end
  local neutral = ns.scan.house and ns.scan.house.neutral or false
  local entries, t = {}, ns.now()
  for id, rows in pairs(searchRows) do
    for _, r in ipairs(rows) do entries[#entries + 1] = r end
    t = math.min(t, searchMeta[id].t)
  end
  local sc = { id = ns.charKey() .. "-s" .. tostring(ns.now()), t = t, tEnd = ns.now(), mode = "search",
               faction = string.lower(UnitFactionGroup("player") or "unknown"), neutral = neutral,
               houseBy = ns.scan.house and ns.scan.house.by, zone = GetZoneText(), subzone = GetSubZoneText(),
               entries = entries, status = "partial", complete = false, count = #entries, items = n }
  table.insert(GoldIntelDB.scans, sc)
  local keep = GoldIntelDB.settings.keepScans or 10
  while #GoldIntelDB.scans > keep do table.remove(GoldIntelDB.scans, 1) end
  wipe(searchRows); wipe(searchMeta)
  return n
end
A.flushSearches = flushSearches

-- ── searching ──────────────────────────────────────────────────────────────
-- Show the item in Blizzard's AH browser (text search) and ask for its listings so we can count
-- what's under the target. Called from a click, so the game sees a real key/mouse press.
function A.search(itemID, maxPrice)
  A.target = { id = itemID, max = maxPrice }
  local name = ns.itemName(itemID)
  local f = AuctionHouseFrame
  local shown = false
  if type(f) == "table" and type(f.SearchBar) == "table" and type(f.SearchBar.SearchBox) == "table" then
    shown = pcall(function()
      if f.SetDisplayMode and AuctionHouseFrameDisplayMode then f:SetDisplayMode(AuctionHouseFrameDisplayMode.Buy) end
      f.SearchBar.SearchBox:SetText(name)
      f.SearchBar:StartSearch()
    end)
  end
  if C_AuctionHouse.MakeItemKey and C_AuctionHouse.SendSearchQuery then
    local sorts = { { sortOrder = (Enum.AuctionHouseSortOrder and Enum.AuctionHouseSortOrder.Price) or 0, reverseSort = false } }
    ns.safe(function() C_AuctionHouse.SendSearchQuery(C_AuctionHouse.MakeItemKey(itemID), sorts, true) end)
  elseif not shown then
    ns.print("Search the AH for: " .. name)
  end
  ns.emit("AHPANEL")
end

-- ── quick scan ─────────────────────────────────────────────────────────────
local function addUnique(list, seen, id) if id and not seen[id] then seen[id] = true; list[#list + 1] = id end end

function A.quickList()
  local list, seen = {}, {}
  local here = D.currentKind()
  local m = D.market(here)
  local home = D.market(D.playerKind())
  for _, id in ipairs(m and m.watch or {}) do addUnique(list, seen, id) end
  for _, s in ipairs(home and home.shopping or {}) do if s.src == "AH" then addUnique(list, seen, s.id) end end
  for _, u in ipairs(A.undercuts) do addUnique(list, seen, u.id) end
  for _, d in ipairs(m and m.deals or {}) do addUnique(list, seen, d.id) end
  for _, c in ipairs(home and home.cross or {}) do
    if (here == "neutral") == (c.from == "n") then addUnique(list, seen, c.id) end   -- items you'd buy here
  end
  while #list > 40 do table.remove(list) end
  return list
end

local QUICK_WAIT = 4

function A.quickNext()
  local q = A.quick
  if not q then return end
  q.waiting = nil
  if q.timer then q.timer:Cancel(); q.timer = nil end
  if not ns.scan.ahOpen then A.quickStop("Auction House closed"); return end
  q.i = q.i + 1
  if q.i > #q.items then
    local n = flushSearches()
    A.quick = nil
    ns.print(string.format("Quick scan done: %d item(s) checked.", n))
    ns.emit("AHPANEL")
    if n > 0 then ns.offerSave(string.format("Quick scan: %d items checked.", n)) end
    return
  end
  local id = q.items[q.i]
  local ready = not C_AuctionHouse.IsThrottledMessageSystemReady or C_AuctionHouse.IsThrottledMessageSystemReady()
  if not ready then
    q.i = q.i - 1
    q.timer = C_Timer.NewTimer(0.5, A.quickNext)
    return
  end
  q.waiting = id
  local sorts = { { sortOrder = (Enum.AuctionHouseSortOrder and Enum.AuctionHouseSortOrder.Price) or 0, reverseSort = false } }
  ns.safe(function() C_AuctionHouse.SendSearchQuery(C_AuctionHouse.MakeItemKey(id), sorts, true) end)
  q.timer = C_Timer.NewTimer(QUICK_WAIT, function() if A.quick and A.quick.waiting == id then A.quickNext() end end)
  ns.emit("AHPANEL")
end

function A.quickStart()
  if A.quick then return end
  local items = A.quickList()
  if #items == 0 then ns.print("Nothing to quick-scan yet: add items to your watchlist or shopping list in the app."); return end
  A.quick = { items = items, i = 0 }
  A.quickNext()
end

function A.quickStop(why)
  if not A.quick then return end
  if A.quick.timer then A.quick.timer:Cancel() end
  A.quick = nil
  local n = flushSearches()
  ns.print("Quick scan stopped" .. (why and (": " .. why) or "") .. (n > 0 and string.format(" (%d item(s) kept).", n) or "."))
  ns.emit("AHPANEL")
end

-- If this client only allows searches on a click, the game blocks the chained ones: stop cleanly.
ns.on("ADDON_ACTION_BLOCKED", function(_, addon, fn)
  if addon ~= "GoldIntel" then return end
  if A.quick then
    A.quickStop("this client allows one search per click. Click the rows in the panel instead.")
    GoldIntelDB.settings.quickScanBlocked = true
  end
end)

ns.on("AUCTION_HOUSE_CLOSED", function()
  if A.quick then A.quickStop("Auction House closed") end
  flushSearches()
end)

-- ── posting helper ─────────────────────────────────────────────────────────
-- Suggested price for one unit at the current house: { price, why, warn }
function ns.postPrice(itemID, kind)
  kind = kind or D.currentKind()
  local e = D.item(itemID, kind) or {}
  local lowest = A.others[itemID] or (e.minLive and e.min) or e.min
  local ref = e.med or e.mv
  local cat = GoldIntelDB.items[itemID]
  local vendor = cat and cat.sell or 0
  local floor = math.max(vendor + 1, ref and math.floor(ref * 0.7) or 0)
  local out
  if lowest and lowest - 1 >= floor then
    out = { price = lowest - 1, why = "1c under the cheapest listing (" .. ns.money(lowest) .. ")" }
  elseif lowest and ref then
    out = { price = math.max(floor, ref), why = "the cheapest listing (" .. ns.money(lowest) .. ") is far below the usual price; posting at the 30-day level",
            warn = "Consider holding until the cheap listings sell." }
  elseif ref then
    out = { price = ref, why = "no current listings seen; market value" }
  elseif lowest then
    out = { price = math.max(lowest - 1, vendor + 1), why = "1c under the cheapest listing" }
  else
    return nil
  end
  if e.sig == "H" or e.sig == "A" then
    out.warn = (out.warn and (out.warn .. " ") or "") .. "Gold Intel's signal: " .. D.SIGNALS[e.sig] .. "."
  end
  if vendor > 0 and out.price <= vendor then out.warn = "A vendor pays " .. ns.money(vendor) .. "; consider vendoring." end
  return out
end

local helper
local function sellFrameItem(frame)
  local ok, loc = pcall(function() return frame:GetItem() end)
  if ok and loc and C_Item.GetItemID then
    local ok2, id = pcall(C_Item.GetItemID, loc)
    if ok2 and num(id) then return id end
  end
  return nil
end

local function showHelper(sellFrame, itemID)
  if not helper then
    helper = CreateFrame("Frame", "GoldIntelPostHelper", AuctionHouseFrame or UIParent, "BackdropTemplate")
    helper:SetSize(300, 64)
    helper:SetBackdrop({ bgFile = "Interface\\Buttons\\WHITE8x8", edgeFile = "Interface\\Buttons\\WHITE8x8", edgeSize = 1 })
    helper:SetBackdropColor(0.06, 0.07, 0.09, 0.95)
    helper:SetBackdropBorderColor(0.83, 0.69, 0.22, 0.8)
    helper.text = helper:CreateFontString(nil, "OVERLAY", "GameFontHighlightSmall")
    helper.text:SetPoint("TOPLEFT", 8, -6)
    helper.text:SetPoint("RIGHT", -78, 0)
    helper.text:SetJustifyH("LEFT")
    helper.use = CreateFrame("Button", nil, helper, "UIPanelButtonTemplate")
    helper.use:SetSize(64, 22)
    helper.use:SetPoint("RIGHT", -6, 0)
    helper.use:SetText("Use")
  end
  local s = itemID and ns.postPrice(itemID)
  if not s then helper:Hide(); return end
  helper:ClearAllPoints()
  if AuctionHouseFrame then helper:SetPoint("BOTTOMLEFT", AuctionHouseFrame, "BOTTOMRIGHT", 4, 4) else helper:SetPoint("CENTER") end
  helper.text:SetText("|cffd4af37Gold Intel|r: post at " .. ns.money(s.price) .. "\n|cffaaaaaa" .. s.why .. "|r" ..
    (s.warn and ("\n|cffffa040" .. s.warn .. "|r") or ""))
  helper.use:SetScript("OnClick", function()
    local ok = pcall(function() sellFrame.PriceInput:SetAmount(s.price) end)
    if not ok then ns.print("Couldn't fill in the price; enter " .. ns.money(s.price) .. " yourself.") end
  end)
  helper:Show()
end
ns.showPostHelper = showHelper

local hooked = false
local function hookSellFrames()
  if hooked or not AuctionHouseFrame then return end
  hooked = true
  for _, key in ipairs({ "CommoditiesSellFrame", "ItemSellFrame" }) do
    local sf = AuctionHouseFrame[key]
    if type(sf) == "table" and type(sf.SetItem) == "function" then
      hooksecurefunc(sf, "SetItem", function(self) C_Timer.After(0.2, function() showHelper(self, sellFrameItem(self)) end) end)
    end
  end
end

-- ── the panel ──────────────────────────────────────────────────────────────
local TABS = { "Deals", "Flips", "Vendor", "Shopping", "Mine" }
local ROWS, ROW_H = 14, 22
local panel, tab, offset = nil, 1, 0

local function rowsFor(which)
  local here, home = D.currentKind(), D.playerKind()
  local m, hm = D.market(here), D.market(home)
  local out = {}
  if which == "Deals" then
    for _, d in ipairs(m and m.deals or {}) do
      out[#out + 1] = { id = d.id, max = d.b, left = d.n, right = "buy <= " .. ns.money(d.b) .. "  +" .. ns.money(d.p) }
    end
  elseif which == "Flips" then
    for _, c in ipairs(hm and hm.cross or {}) do
      local buyHere = (here == "neutral") == (c.from == "n")
      local where = c.from == "n" and (home == "horde" and "Horde" or "Alliance") or "Neutral"
      if buyHere then
        out[#out + 1] = { id = c.id, max = c.b, left = c.n, right = "buy <= " .. ns.money(c.b) .. " -> " .. where .. " " .. ns.money(c.s) }
      end
    end
  elseif which == "Vendor" then
    for _, v in ipairs(m and m.toVendor or {}) do
      out[#out + 1] = { id = v.id, max = v.b, left = v.n, right = "buy <= " .. ns.money(v.b) .. ", vendor pays " .. ns.money(v.s) }
    end
    for _, v in ipairs(m and m.vendorFlips or {}) do
      out[#out + 1] = { id = v.id, left = v.n, right = "vendor " .. ns.money(v.c) .. " -> AH " .. ns.money(v.s), note = v.v }
    end
  elseif which == "Shopping" then
    for _, s in ipairs(hm and hm.shopping or {}) do
      out[#out + 1] = { id = s.id, max = s.max, left = s.q .. "x " .. ns.itemName(s.id),
                        right = (s.src == "vendor" and "vendor " or "<= ") .. ns.money(s.max) }
    end
  elseif which == "Mine" then
    for _, u in ipairs(A.undercuts) do
      out[#out + 1] = { id = u.id, left = ns.itemName(u.id), right = "yours " .. ns.money(u.mine) .. ", lowest " .. ns.money(u.lowest), warn = true }
    end
  end
  return out
end
ns.ahRows = rowsFor

local function status()
  if A.quick then
    return string.format("Quick scan: %d of %d (%s)…", A.quick.i, #A.quick.items, A.quick.waiting and ns.itemName(A.quick.waiting) or "waiting")
  end
  local r = A.target and A.results[A.target.id]
  if r and r.t and ns.now() - r.t < 120 then
    if r.target then
      return string.format("%s: %d at or under %s (cost %s); cheapest %s", ns.itemName(r.id), r.under, ns.money(r.target),
        ns.money(r.cost), ns.money(r.lowest))
    end
    return ns.itemName(r.id) .. ": cheapest " .. ns.money(r.lowest)
  end
  if not D.ok() then return "No price data yet: let the Gold Intel app run, then save (/gi save)." end
  local age = D.age()
  return (D.currentKind() == "neutral" and "Neutral AH" or "Your faction's AH") .. " data from " .. ns.ago(age)
end

local function refresh()
  if not panel or not panel:IsShown() then return end
  for i, b in ipairs(panel.tabs) do b:SetEnabled(i ~= tab) end
  local list = rowsFor(TABS[tab])
  offset = math.max(0, math.min(offset, #list - ROWS))
  for i = 1, ROWS do
    local row, d = panel.rows[i], list[i + offset]
    if d then
      row.left:SetText((d.warn and "|cffff8040" or "") .. (d.left or "?") .. (d.warn and "|r" or ""))
      row.right:SetText(d.right or "")
      row.data = d
      row:Show()
    else
      row.data = nil
      row:Hide()
    end
  end
  panel.empty:SetShown(#list == 0)
  panel.status:SetText(status())
  local q = #A.quickList()
  panel.quick:SetText(A.quick and "Stop" or ("Quick scan (" .. q .. ")"))
  panel.quick:SetEnabled(A.quick ~= nil or q > 0)
end
A.refresh = refresh
ns.listen("AHPANEL", refresh)
ns.listen("SCAN", refresh)

local function build()
  if panel then return panel end
  local parent = AuctionHouseFrame or UIParent
  local f = CreateFrame("Frame", "GoldIntelAHPanel", parent, "BackdropTemplate")
  f:SetSize(320, 64 + ROWS * ROW_H + 40)
  if AuctionHouseFrame then f:SetPoint("TOPLEFT", AuctionHouseFrame, "TOPRIGHT", 4, -56) else f:SetPoint("CENTER") end
  f:SetBackdrop({ bgFile = "Interface\\Buttons\\WHITE8x8", edgeFile = "Interface\\Buttons\\WHITE8x8", edgeSize = 1 })
  f:SetBackdropColor(0.06, 0.07, 0.09, 0.95)
  f:SetBackdropBorderColor(0.83, 0.69, 0.22, 0.8)
  f:EnableMouseWheel(true)
  f:SetScript("OnMouseWheel", function(_, delta) offset = math.max(0, offset - delta * 3); refresh() end)
  local title = f:CreateFontString(nil, "OVERLAY", "GameFontNormal")
  title:SetPoint("TOPLEFT", 8, -8)
  title:SetText("Gold Intel")
  local close = CreateFrame("Button", nil, f, "UIPanelCloseButton")
  close:SetPoint("TOPRIGHT", 2, 2)
  close:SetScript("OnClick", function() f:Hide(); f.closedThisVisit = true end)
  f.tabs = {}
  for i, name in ipairs(TABS) do
    local b = CreateFrame("Button", nil, f, "UIPanelButtonTemplate")
    b:SetSize(60, 20)
    b:SetPoint("TOPLEFT", 6 + (i - 1) * 62, -28)
    b:SetText(name)
    b:SetScript("OnClick", function() tab, offset = i, 0; refresh() end)
    f.tabs[i] = b
  end
  f.rows = {}
  for i = 1, ROWS do
    local r = CreateFrame("Button", nil, f)
    r:SetSize(308, ROW_H)
    r:SetPoint("TOPLEFT", 6, -52 - (i - 1) * ROW_H)
    r.left = r:CreateFontString(nil, "OVERLAY", "GameFontHighlightSmall")
    r.left:SetPoint("LEFT", 2, 0)
    r.left:SetWidth(130)
    r.left:SetJustifyH("LEFT")
    r.right = r:CreateFontString(nil, "OVERLAY", "GameFontHighlightSmall")
    r.right:SetPoint("RIGHT", -2, 0)
    r.right:SetJustifyH("RIGHT")
    r:SetScript("OnClick", function(self) if self.data then A.search(self.data.id, self.data.max) end end)
    r:SetScript("OnEnter", function(self)
      if not self.data then return end
      GameTooltip:SetOwner(self, "ANCHOR_LEFT")
      if C_Item and GameTooltip.SetItemByID then pcall(GameTooltip.SetItemByID, GameTooltip, self.data.id) end
      if self.data.note and self.data.note ~= "" then GameTooltip:AddLine(self.data.note, 0.8, 0.8, 0.8, true) end
      GameTooltip:AddLine("Click: search the Auction House", 0.6, 0.8, 1)
      GameTooltip:Show()
    end)
    r:SetScript("OnLeave", function() GameTooltip:Hide() end)
    f.rows[i] = r
  end
  f.empty = f:CreateFontString(nil, "OVERLAY", "GameFontDisableSmall")
  f.empty:SetPoint("TOP", 0, -80)
  f.empty:SetText("Nothing here right now.")
  f.status = f:CreateFontString(nil, "OVERLAY", "GameFontHighlightSmall")
  f.status:SetPoint("BOTTOMLEFT", 8, 34)
  f.status:SetPoint("RIGHT", -8, 0)
  f.status:SetJustifyH("LEFT")
  f.quick = CreateFrame("Button", nil, f, "UIPanelButtonTemplate")
  f.quick:SetSize(130, 22)
  f.quick:SetPoint("BOTTOMLEFT", 6, 8)
  f.quick:SetScript("OnClick", function() if A.quick then A.quickStop() else A.quickStart() end end)
  f.quick:SetScript("OnEnter", function(self)
    GameTooltip:SetOwner(self, "ANCHOR_TOP")
    GameTooltip:AddLine("Quick scan")
    GameTooltip:AddLine("Searches your watchlist, shopping list, deals, flips and undercut items one by one: fresh prices without waiting for the 15-minute full scan.", 1, 1, 1, true)
    GameTooltip:Show()
  end)
  f.quick:SetScript("OnLeave", function() GameTooltip:Hide() end)
  panel = f
  return f
end
A.build = build

ns.on("AUCTION_HOUSE_SHOW", function()
  hookSellFrames()
  A.mine, A.others = {}, {}
  if not GoldIntelDB.settings.ahPanel then return end
  local f = build()
  f.closedThisVisit = false
  f:Show()
  refresh()
end)

function A.toggle()
  local f = build()
  if f:IsShown() then f:Hide() else f:Show(); refresh() end
end

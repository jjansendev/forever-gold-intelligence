-- The Gold Intel panel at the Auction House:
--   Deals / Flips / Vendor / Shopping / Mine lists from the app (GoldIntelData.lua); click a row to
--   search the AH for it and see how many are listed at or below the target price.
--   Prices from every AH search (yours or Blizzard's) count as this session's freshest data and are
--   saved with your next save as a partial scan, so the app learns them too.
--   Quick scan: searches your important items one after another (watchlist, shopping list, deals,
--   flips, undercuts) when the full scan is on its 15-minute cooldown.
--   Posting helper: a suggested price next to Blizzard's sell form; "Use" fills it in. You post.
--   Undercuts: after a full scan or search, your listings that are no longer the cheapest.
-- Posting, cancelling and buying happen only on your press (Selling.lua: Post next, Cancel next, Buy).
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
-- Undercut: someone lists below you. Tied: someone lists at your price; on Forever the newest listing
-- at a price sells first, so a tie posted after yours is effectively ahead of you.
local function computeUndercuts(mine, others)
  local out = {}
  for id, m in pairs(mine) do
    local o = others[id]
    if o and o <= m then table.insert(out, { id = id, mine = m, lowest = o, tie = (o == m) or nil }) end
  end
  table.sort(out, function(a, b)
    if (a.mine - a.lowest) ~= (b.mine - b.lowest) then return (a.mine - a.lowest) > (b.mine - b.lowest) end
    return a.id < b.id
  end)
  return out
end
ns.computeUndercuts = computeUndercuts

function ns.afterFullScan()
  A.mine, A.others = {}, {}
  A.fullAt = ns.now()
  for k, v in pairs(scanMine) do A.mine[k] = v end
  for k, v in pairs(scanOthers) do A.others[k] = v end
  A.undercuts = computeUndercuts(A.mine, A.others)
  if #A.undercuts > 0 and GoldIntelDB.settings.undercutWarning then
    local ties = 0
    for _, u in ipairs(A.undercuts) do if u.tie then ties = ties + 1 end end
    local under = #A.undercuts - ties
    ns.print((under > 0 and string.format("You've been undercut on %d item(s)", under) or "Someone matched your price")
      .. (under > 0 and ties > 0 and string.format(" and matched on %d", ties) or (under == 0 and string.format(" on %d item(s)", ties) or ""))
      .. ": see Mine in the Gold Intel panel.")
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
  A.others[itemID] = otherMin            -- nil when nobody else lists it now (an old undercut sold or expired)
  if A.browseOnly then A.browseOnly[itemID] = nil end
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
  if ns.markDirty then ns.markDirty("searches", n) end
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

-- ── cart (app → Neutral ⇄ Faction → Add to cart → Send to game) ──────────────
-- GoldIntelData.cart = { { k, id, q, max, at = house to buy at, to = house to sell at, s = sell price } }
-- What you've bought of each entry is counted here (GoldIntelDB.cartBought[k]) and goes back to the app.
local HOUSE = { neutral = "Neutral", alliance = "Alliance", horde = "Horde", vendor = "a vendor" }
local CART_GROUPS = { cross = "Neutral <-> Faction", flip = "Resale flip", swing = "Swing trade", event = "Content event",
                      craft = "Crafting materials", shuffle = "Shuffle", vendor = "AH -> vendor", vendor_ah = "Vendor -> AH",
                      item = "Picked by hand" }
local CART_ORDER = { "cross", "flip", "swing", "event", "craft", "shuffle", "vendor", "vendor_ah", "item" }
local function cartList() return D.ok() and type(GoldIntelData.cart) == "table" and GoldIntelData.cart or {} end
local function boughtOf(k)
  GoldIntelDB.cartBought = GoldIntelDB.cartBought or {}
  return GoldIntelDB.cartBought[k] or 0
end
function ns.cartLeft(c) return math.max(0, (c.q or 0) - boughtOf(c.k)) end
function ns.cartHere(here)
  local out = {}
  for _, c in ipairs(cartList()) do if c.at == (here or D.currentKind()) then out[#out + 1] = c end end
  return out
end
-- a purchase of `qty` of `id` here fills this house's cart entries for it in order
function ns.cartNoteBought(id, qty)
  local left = qty or 0
  for _, c in ipairs(ns.cartHere()) do
    if left <= 0 then break end
    if c.id == id then
      local take = math.min(left, ns.cartLeft(c))
      if take > 0 then
        GoldIntelDB.cartBought[c.k] = boughtOf(c.k) + take
        left = left - take
      end
    end
  end
end
ns.on("PLAYER_LOGIN", function()
  if not GoldIntelDB.cartBought then return end
  local live = {}
  for _, c in ipairs(cartList()) do live[c.k] = true end
  for k in pairs(GoldIntelDB.cartBought) do if not live[k] then GoldIntelDB.cartBought[k] = nil end end
end)

function A.quickList()
  local list, seen = {}, {}
  local here = D.currentKind()
  local m = D.market(here)
  local home = D.market(D.playerKind())
  for _, id in ipairs(m and m.watch or {}) do addUnique(list, seen, id) end
  for _, c in ipairs(ns.cartHere(here)) do if ns.cartLeft(c) > 0 then addUnique(list, seen, c.id) end end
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
  local sp = ns.sellPrice(itemID, lowest)
  local out
  if sp.action == "post" then
    out = { price = sp.price, why = sp.why .. (lowest and (" (" .. ns.money(lowest) .. ")") or "") }
  else
    local usual = e.med or e.mv
    if not usual then return nil end
    local cat = GoldIntelDB.items[itemID]
    out = { price = math.max(usual, (cat and cat.sell or 0) + 1), why = "the cheapest listing is far below the usual price; posting at the 30-day level",
            warn = "Your rules say hold: consider waiting until the cheap listings sell." }
  end
  if e.dpd then
    out.why = out.why .. string.format("\nSells about %s a day here (estimate, upper bound)%s",
      e.dpd >= 10 and tostring(math.floor(e.dpd + 0.5)) or tostring(e.dpd),
      e.dpd < 1 and ": post a few at a time" or string.format(": up to ~%d covers 2 days", math.max(1, math.floor(e.dpd * 2 * 0.25 + 0.5))))
  end
  if e.sig == "H" or e.sig == "A" then
    out.warn = (out.warn and (out.warn .. " ") or "") .. "Gold Intel's signal: " .. D.SIGNALS[e.sig] .. "."
  end
  local cat = GoldIntelDB.items[itemID]
  local vendor = cat and cat.sell or 0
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
    local ui = ns.ui
    helper = ui.window("GoldIntelPostHelper", AuctionHouseFrame or UIParent, 340, 96, "Suggested price",
      { movable = false, escape = false })
    helper.price = ui.text(helper.body, "large", ui.C.text)
    helper.price:SetPoint("TOPLEFT", 0, 0)
    helper.text = ui.text(helper.body, "small", ui.C.muted)
    helper.text:SetPoint("TOPLEFT", 0, -22)
    helper.text:SetPoint("RIGHT", -84, 0)
    helper.use = ui.button(helper.body, "Use price", 76, 26, "primary")
    helper.use:SetPoint("RIGHT", 0, 4)
  end
  local s = itemID and ns.postPrice(itemID)
  if not s then helper:Hide(); return end
  helper:ClearAllPoints()
  if AuctionHouseFrame then helper:SetPoint("BOTTOMLEFT", AuctionHouseFrame, "BOTTOMRIGHT", 4, 0) else helper:SetPoint("CENTER") end
  helper.price:SetText(ns.money(s.price) .. ns.ui.hex(ns.ui.C.muted) .. " each|r")
  helper.text:SetText(s.why .. (s.warn and ("\n" .. ns.ui.hex(ns.ui.C.warn) .. s.warn .. "|r") or ""))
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
local TABS = { "Deals", "Flips", "Vendor", "Shopping", "Snipe", "Sell", "Mine" }
local panel, tab = nil, 1

local function rowsFor(which)
  local here, home = D.currentKind(), D.playerKind()
  local m, hm = D.market(here), D.market(home)
  local out = {}
  if which == "Deals" then
    for _, d in ipairs(m and m.deals or {}) do
      out[#out + 1] = { id = d.id, max = d.b, want = d.u, left = (d.pv and "~ " or "") .. d.n,
                        right = "buy <= " .. ns.money(d.b) .. "  +" .. ns.money(d.p),
                        note = d.pv and "Provisional: under 7 days of price history. Check the price before buying." or nil }
    end
  elseif which == "Flips" then
    for _, c in ipairs(hm and hm.cross or {}) do
      local buyHere = (here == "neutral") == (c.from == "n")
      local where = c.from == "n" and (home == "horde" and "Horde" or "Alliance") or "Neutral"
      if buyHere then
        out[#out + 1] = { id = c.id, max = c.b, want = c.u, left = c.n, right = "buy <= " .. ns.money(c.b) .. " -> " .. where .. " " .. ns.money(c.s) }
      end
    end
  elseif which == "Vendor" then
    for _, v in ipairs(m and m.toVendor or {}) do
      out[#out + 1] = { id = v.id, max = v.b, want = v.u, left = v.n, right = "buy <= " .. ns.money(v.b) .. ", vendor pays " .. ns.money(v.s) }
    end
    for _, v in ipairs(m and m.vendorFlips or {}) do
      out[#out + 1] = { id = v.id, left = v.n, right = "vendor " .. ns.money(v.c) .. " -> AH " .. ns.money(v.s), note = v.v }
    end
  elseif which == "Shopping" then
    local C = ns.ui.C
    local byGroup = {}
    for _, c in ipairs(cartList()) do
      local g = CART_GROUPS[c.g] and c.g or "cross"
      byGroup[g] = byGroup[g] or { now = {}, rest = {} }
      local left = ns.cartLeft(c)
      local name = ns.itemName(c.id)
      local why = c.w and c.w ~= "" and (" · " .. c.w) or ""
      local label = CART_GROUPS[g]
      if c.at == "vendor" then
        table.insert(byGroup[g].rest, { id = c.id, left = c.q .. "x " .. name, color = C.muted, right = "vendor " .. ns.money(c.max),
                                        note = label .. ": buy from a merchant" .. why .. "." })
      elseif c.at ~= here then
        table.insert(byGroup[g].rest, { id = c.id, left = c.q .. "x " .. name, color = C.muted, right = "buy at " .. (HOUSE[c.at] or c.at),
                                        note = label .. ": buy at the " .. (HOUSE[c.at] or c.at) .. " house" .. why .. "." })
      elseif left == 0 then
        table.insert(byGroup[g].rest, { id = c.id, left = c.q .. "x " .. name, color = C.good, right = "bought",
                                        note = label .. ": all " .. c.q .. " bought" .. why .. "." })
      else
        local right = "<= " .. ns.money(c.max)
        if g == "cross" then right = right .. " -> " .. (HOUSE[c.to] or c.to)
        elseif g == "vendor" then right = right .. ", vendor " .. ns.money(c.s or 0)
        elseif (c.s or 0) > 0 and g ~= "craft" and g ~= "shuffle" then right = right .. ", sell ~" .. ns.money(c.s) end
        table.insert(byGroup[g].now, { id = c.id, max = c.max, want = left, cart = true,
          left = left .. "x " .. name .. (left < c.q and (" (" .. (c.q - left) .. " bought)") or ""), right = right,
          note = label .. why .. ": buy up to " .. left .. " at " .. ns.money(c.max) .. " or less"
            .. (g == "cross" and (", then sell at " .. (HOUSE[c.to] or c.to) .. ((c.s or 0) > 0 and (" " .. ns.money(c.s)) or "")) or "")
            .. ". Click, then Buy." })
      end
    end
    for _, g in ipairs(CART_ORDER) do
      local b = byGroup[g]
      if b then
        out[#out + 1] = { header = true, left = CART_GROUPS[g], color = C.gold,
                          right = #b.now > 0 and (#b.now .. " to buy here") or "", note = "From the app's cart." }
        for _, r in ipairs(b.now) do out[#out + 1] = r end
        for _, r in ipairs(b.rest) do out[#out + 1] = r end
      end
    end
    if #out > 0 and hm and hm.shopping and #hm.shopping > 0 then
      out[#out + 1] = { header = true, left = "Shopping list", color = C.gold, right = "", note = "From the app's Shopping List page." }
    end
    for _, s in ipairs(hm and hm.shopping or {}) do
      out[#out + 1] = { id = s.id, max = s.src ~= "vendor" and s.max or nil, want = s.q, left = s.q .. "x " .. ns.itemName(s.id),
                        right = (s.src == "vendor" and "vendor " or "<= ") .. ns.money(s.max) }
    end
  elseif which == "Snipe" then
    return ns.sniperRows()
  elseif which == "Sell" then
    for _, r in ipairs(ns.sellRows()) do
      local p = r.plan
      local right = p.action == "post" and ("post " .. ns.money(p.price) .. (r.fresh and "" or " ?")) or "hold"
      out[#out + 1] = { id = r.id, left = r.qty .. "x " .. ns.itemName(r.id), right = right, sell = true,
                        color = (p.action ~= "post" or r.skipped) and ns.ui.C.muted or nil,
                        note = p.why .. (r.fresh and "" or " (price not checked in the last 2 minutes: Post next searches it first)")
                          .. (r.skipped and ". Skipped this visit." or "") }
    end
  elseif which == "Mine" then
    local planned = {}
    for _, c in ipairs(ns.cancelRows()) do planned[c.id] = c end
    local C = ns.ui.C
    local listed = {}
    for _, g in ipairs(ns.mineRows()) do listed[g.id] = true end
    -- undercuts a full scan found (by your name) before the AH sent your auction list
    for _, u in ipairs(A.undercuts) do
      if not listed[u.id] then
        out[#out + 1] = { id = u.id, left = ns.itemName(u.id), warn = true,
                          right = u.tie and ("matched at " .. ns.money(u.mine)) or ("yours " .. ns.money(u.mine) .. ", lowest " .. ns.money(u.lowest)),
                          note = "Found by the full scan." }
      end
    end
    for _, g in ipairs(ns.mineRows()) do
      local c = planned[g.id]
      local yours = (g.qty > 1 and (g.qty .. "x ") or "") .. ns.itemName(g.id)
      if g.state == "undercut" or g.state == "matched" then
        out[#out + 1] = { id = g.id, left = yours, warn = true,
                          right = (g.state == "matched" and ("matched at " .. ns.money(g.unit)) or ("yours " .. ns.money(g.unit) .. ", lowest " .. ns.money(g.lowest)))
                            .. (c and (" -> " .. ns.money(c.repost)) or ""),
                          note = (g.state == "matched" and "Another seller lists at your price. On Forever the newest listing at a price sells first. " or "")
                            .. (c and ("Cancel next cancels this auction; repost at " .. ns.money(c.repost) .. ".")
                                  or "Not offered for cancelling: your rules wouldn't repost it lower.") }
      elseif g.state == "unchecked" then
        out[#out + 1] = { id = g.id, left = yours, color = C.muted,
                          right = "yours " .. ns.money(g.unit) .. " · not checked",
                          note = (g.age and ("Last price read " .. ns.ago(g.age) .. ". ") or "Not searched or scanned this visit. ")
                            .. "Check next (or click the row) searches it; the sniper's rounds also catch undercuts." }
      else
        out[#out + 1] = { id = g.id, left = yours, color = C.good,
                          right = "yours " .. ns.money(g.unit) .. (g.lowest and (" · next " .. ns.money(g.lowest)) or " · only seller"),
                          note = "You're the cheapest" .. (g.browse and " (from a browse: a seller at exactly your price wouldn't show; click to search)" or "")
                            .. ", checked " .. ns.ago(g.age) .. "." }
      end
    end
  end
  return out
end
ns.ahRows = rowsFor

local function status()
  local C = ns.ui.C
  if ns.sell and ns.sell.message then return ns.sell.message end
  if TABS[tab] == "Snipe" then return ns.sniperStatus() end
  if A.quick then
    return string.format("Quick scan: %d of %d · %s", A.quick.i, #A.quick.items, A.quick.waiting and ns.itemName(A.quick.waiting) or "waiting…")
  end
  local r = A.target and A.results[A.target.id]
  if r and r.t and ns.now() - r.t < 120 then
    if r.target then
      local good = r.under > 0
      return string.format("%s: %s%d at or under %s|r (%s) · cheapest %s", ns.itemName(r.id),
        ns.ui.hex(good and C.good or C.warn), r.under, ns.money(r.target), ns.money(r.cost), ns.money(r.lowest))
    end
    return ns.itemName(r.id) .. ": cheapest " .. ns.money(r.lowest)
  end
  if not D.ok() then return ns.ui.hex(C.warn) .. "No price data yet|r: let the app run, then Save now." end
  return "Click a row to search for it at the Auction House."
end

function A.currentTab() return TABS[tab] end

function A.nextLabel(name)
  local S = ns.sell
  if name == "Sell" then return "Post next" end
  if name == "Mine" then return (#ns.cancelRows() == 0 and ns.uncheckedCount() > 0) and "Check next" or "Cancel next" end
  if name == "Snipe" then return ns.sniperLabel() end
  if S.buy and S.buy.state == "quoted" then return "Confirm buy" end
  if ns.buyPlan() then return "Buy" end
  return "Search next"
end

-- The target price and quantity for an item from the app's lists (for Search next and Buy).
function A.targetFor(id)
  for _, n in ipairs({ "Deals", "Flips", "Vendor", "Shopping" }) do
    for _, r in ipairs(rowsFor(n)) do if r.id == id and r.max then return r.max, r.want end end
  end
  return nil
end
function A.wantFor(id) local _, w = A.targetFor(id); return w end

local SUB = { Deals = "Buy signals from the app (~ = provisional)", Flips = "Buy here, sell at the other house", Vendor = "Vendor resale and vendor stock",
              Shopping = "Your cart (Neutral ⇄ Faction) and shopping list from the app", Sell = "Your bags, priced by your posting rules",
              Snipe = "Listings you can profit from now: vendor, flip to the other house, resale",
              Mine = "Your listings: undercut first, then ones not checked yet" }

local function refresh()
  if not panel or not panel:IsShown() then return end
  local name = TABS[tab]
  local list = rowsFor(name)
  for _, d in ipairs(list) do
    if d.warn then d.color = ns.ui.C.warn end
    if d.note and d.note ~= "" then d.tip = { d.note } end
  end
  panel.list:SetRows(list, panel.lastTab == tab)
  panel.lastTab = tab
  panel.list:SetEmptyText(name == "Mine" and "No auctions listed here (or the AH hasn't sent your list yet)."
    or name == "Sell" and "Nothing in your bags with a price here yet. Scan or search first."
    or name == "Snipe" and (ns.sniper.running and "Watching... hits appear here with a sound." or "Press Start sniper: it reads every listing round after round.")
    or name == "Shopping" and "Nothing to buy. In the app, add Neutral ⇄ Faction flips to the cart and press Send to game (or add crafts on the Shopping List page), then /gi save."
    or "Nothing here right now.")
  local here = D.currentKind()
  local age = D.age(here)
  panel.subtitle:SetText((here == "neutral" and "Neutral" or (here:sub(1, 1):upper() .. here:sub(2))) .. " AH" ..
    (age and (" · " .. ns.ago(age)) or ""))
  panel.hint:SetText(SUB[name] or "")
  panel.status:SetText(status())
  local q = #A.quickList()
  if name == "Sell" then
    panel.quick:SetText("Skip")
    panel.quick:SetEnabled(true)
  elseif name == "Snipe" then
    panel.quick:SetText(ns.sniper.running and "Stop sniper" or "Start sniper")
    panel.quick:SetEnabled(ns.features.sniper and true or false)
  else
    panel.quick:SetText(A.quick and "Stop" or ("Quick scan (" .. q .. ")"))
    panel.quick:SetEnabled(A.quick ~= nil or q > 0)
  end
  panel.next:SetText(A.nextLabel(name))
end
A.refresh = refresh
refresh = ns.timed("AH panel refresh", refresh)
A.refresh = refresh
local soon = ns.coalesce(refresh, 0.15)          -- the sniper and scans send many updates a second
ns.listen("AHPANEL", soon)
ns.listen("SCAN", soon)

local function build()
  if panel then return panel end
  local ui = ns.ui
  local f = ui.window("GoldIntelAHPanel", AuctionHouseFrame or UIParent, 392, 470, "Gold Intel",
    { movable = false, escape = false, onClose = function(self) self.closedThisVisit = true end })
  if AuctionHouseFrame then f:SetPoint("TOPLEFT", AuctionHouseFrame, "TOPRIGHT", 4, -56) else f:SetPoint("CENTER") end
  f.tabs = ui.tabs(f.body, TABS, function(i)
    tab = i
    GoldIntelDB.settings.ahTab = TABS[i]                -- open on the same tab next time
    if ns.sell then ns.sell.message = nil end
    refresh()
  end, 54)
  for i, n in ipairs(TABS) do if n == GoldIntelDB.settings.ahTab then tab = i end end
  f.tabs:SetPoint("TOPLEFT")
  f.tabs:SetPoint("TOPRIGHT")
  f.hint = ui.text(f.body, "tiny", ui.C.muted)
  f.hint:SetPoint("TOPLEFT", 2, -30)
  f.list = ui.list(f.body, 26, { onClick = function(d, mouse)
    if d.hit then
      if mouse == "RightButton" then return ns.sniperIgnore(d.hit.id) end
      return ns.sniperTake(d.hit)
    end
    if not d.id then return end                      -- a group heading
    A.search(d.id, d.max)
    if A.target then A.target.want = d.want end
    if ns.sell then ns.sell.message = nil end
  end, hint = "Click: search the Auction House" })
  f.list:SetPoint("TOPLEFT", 0, -46)
  f.list:SetPoint("BOTTOMRIGHT", 0, 64)
  f.status = ui.text(f.body, "small", ui.C.text)
  f.status:SetPoint("BOTTOMLEFT", 2, 36)
  f.status:SetPoint("RIGHT", -2, 0)
  f.next = ui.button(f.body, "Search next", 130, 26, "primary")
  f.next:SetPoint("BOTTOMLEFT", 0, 2)
  f.next:SetScript("OnClick", function() ns.nextAction() end)
  f.next:SetTip("Next action (one press each)", "Sell tab: post the next item. Mine: cancel the next undercut auction. Other tabs: buy what's under the target of the row you clicked (then Confirm), or search the next watched item. Bind a key: Options > Key Bindings > AddOns > Gold Intel.")
  f.quick = ui.button(f.body, "Quick scan", 110, 26)
  f.quick:SetPoint("LEFT", f.next, "RIGHT", 4, 0)
  f.quick:SetScript("OnClick", function()
    if TABS[tab] == "Sell" then ns.skipNext()
    elseif TABS[tab] == "Snipe" then ns.sniperToggle()
    elseif A.quick then A.quickStop() else A.quickStart() end
  end)
  f.quick:SetTip("Quick scan / Skip", "Quick scan: searches your watchlist, shopping list, deals, flips and undercut items one by one. On the Sell tab: skip the next item for this visit.")
  local open = ui.button(f.body, "Gold Intel", 90, 26)
  open:SetPoint("BOTTOMRIGHT", 0, 2)
  open:SetScript("OnClick", function() ns.toggleUI(1) end)
  f.tabs:Select(tab, true)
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

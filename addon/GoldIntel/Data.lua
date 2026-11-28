-- Price data from the Gold Intel app (GoldIntelData.lua, rewritten by the app and read by WoW at
-- login / UI reload), plus anything fresher seen this session (your scans and AH searches).
-- Read-only helpers used by tooltips, the AH panel and the profession panel.
local _, ns = ...

ns.data = {}
local D = ns.data
local cache = {}            -- kind -> itemID -> parsed entry
ns.live = { min = {}, t = {}, kind = {} }   -- itemID -> cheapest unit price seen this session (+ when, which house)

local SIGNALS = { B = "Buy", S = "Sell", K = "Stockpile", A = "Avoid", H = "Hold" }
D.SIGNALS = SIGNALS

local DEFAULTS = {
  tooltip = true, tooltipDemand = true, tooltipNeutral = true, tooltipCraft = true, tooltipVendor = true,
  sellJunk = true, neutralReminder = true, neutralStaleHours = 6, undercutWarning = true,
  tooltipVerdict = true, tooltipDisenchant = true, tooltipDrops = true, undercut1c = false, buyConfirmPct = 10,
  autoRescan = false, sniperPct = 40, sniperRoi = 20, sniperMinProfit = 2000, sniperSound = true,
  ahPanel = true, profPanel = true, minimap = { hide = false, angle = 205 },
}

ns.on("ADDON_LOADED", function(_, name)
  if name ~= "GoldIntel" then return end
  local s = GoldIntelDB.settings
  for k, v in pairs(DEFAULTS) do
    if s[k] == nil then
      if type(v) == "table" then local c = {}; for a, b in pairs(v) do c[a] = b end; s[k] = c else s[k] = v end
    end
  end
end)

-- GoldIntelData.lua formats this addon reads (the app's datafile.py FORMAT): 1, and 2 (ack with a
-- skip list, import receipt). A newer file is refused with a message rather than misread.
D.FORMATS = { [1] = true, [2] = true }
D.MAX_FORMAT = 2

function D.ok()
  return type(GoldIntelData) == "table" and D.FORMATS[GoldIntelData.v] == true and type(GoldIntelData.markets) == "table"
end

-- nil, or why the app's file can't be used (shown in Settings and once in chat)
function D.formatProblem()
  if type(GoldIntelData) ~= "table" then return nil end
  local v = GoldIntelData.v
  if type(v) == "number" and v > D.MAX_FORMAT then
    return "The app's data file is a newer format (" .. v .. ") than this addon reads: update the addon (the app installs it; restart WoW)."
  end
  if v ~= nil and not D.FORMATS[v] then return "The app's data file has an unknown format (" .. tostring(v) .. ")." end
  return nil
end

function D.playerKind()
  local f = UnitFactionGroup("player")
  return f and string.lower(f) or "horde"
end

-- The house that matters right now: the Neutral one while you stand at it, else your faction's.
function D.currentKind()
  local h = ns.scan and ns.scan.ahOpen and ns.scan.house
  if h and h.neutral then return "neutral" end
  return D.playerKind()
end

function D.market(kind)
  if not D.ok() then return nil end
  return GoldIntelData.markets[kind or D.currentKind()]
end

-- seconds since the market's newest price in the file (nil if no file/market)
function D.age(kind)
  local m = D.market(kind)
  if not m or not m.t or m.t == 0 then return nil end
  return math.max(0, ns.now() - m.t)
end

local function num(s) if s == nil or s == "" then return nil end; return tonumber(s) end

-- { mv, min, dpd, med, sig, minLive } or nil. min prefers what you saw this session on that house.
function D.item(itemID, kind)
  kind = kind or D.currentKind()
  local e
  local m = D.market(kind)
  if m and m.items then
    cache[kind] = cache[kind] or {}
    e = cache[kind][itemID]
    if e == nil then
      local raw = m.items[itemID] or m.items[tostring(itemID)]
      if raw then
        local mv, mn, dpd, med, sig = string.match(raw, "^([^,]*),([^,]*),([^,]*),([^,]*),([^,]*)")
        e = { mv = num(mv), min = num(mn), dpd = num(dpd), med = num(med), sig = (sig ~= "" and sig) or nil }
      else
        e = false
      end
      cache[kind][itemID] = e
    end
  end
  local live = ns.live.min[itemID]
  if live and ns.live.kind[itemID] == kind then
    local out = {}
    for k, v in pairs(e or {}) do out[k] = v end
    out.min, out.minLive, out.minT = live, true, ns.live.t[itemID]
    return out
  end
  return e or nil
end

-- Disenchanting: average materials per disenchant for the item's class/quality/item-level band
-- (Everloot's player-reported bands, sent by the app), valued at this house. { value, net, mats } or nil.
local deFor, deBands = nil, nil
local function bands()
  if deFor == GoldIntelData then return deBands end
  deFor, deBands = GoldIntelData, false
  local de = D.ok() and GoldIntelData.de
  if type(de) == "table" and type(de.bands) == "table" then
    deBands = {}
    for _, b in ipairs(de.bands) do
      local mats = {}
      for id, per in string.gmatch(b[5] or "", "(%d+):([%d%.]+)") do mats[#mats + 1] = { tonumber(id), tonumber(per) } end
      deBands[#deBands + 1] = { cls = b[1], q = b[2], lo = b[3], hi = b[4], mats = mats }
    end
  end
  return deBands
end

function D.isEnchanter()
  return D.ok() and type(GoldIntelData.de) == "table" and GoldIntelData.de.ench == true
end

-- The AH cut: the ONE table on the addon side (GI-061). The app ships its own (fees.py) in
-- GoldIntelData.fees = { cut = { alliance, horde, neutral }, default }; this built-in copy is only used
-- without an app file. An unknown house gets the highest rate, so a profit is never overstated.
local CUT = { neutral = 0.15, horde = 0.05, alliance = 0.05 }
local CUT_DEFAULT = 0.15
function D.cutRate(kind)
  local f = type(GoldIntelData) == "table" and type(GoldIntelData.fees) == "table" and GoldIntelData.fees or nil
  local t = f and type(f.cut) == "table" and f.cut or CUT
  local r = t[kind]
  if type(r) == "number" and r >= 0 and r < 1 then return r end
  local d = f and f.default
  if type(d) == "number" and d >= 0 and d < 1 then return d end
  return CUT_DEFAULT
end
-- "15%" for the house kind, for labels
function D.cutLabel(kind) return string.format("%d%%", math.floor(D.cutRate(kind) * 100 + 0.5)) end
function D.disenchant(itemID, kind)
  local bs = bands()
  if not bs then return nil end
  kind = kind or D.currentKind()
  local cat = GoldIntelDB.items and GoldIntelDB.items[itemID]
  if not (cat and cat.cls and cat.ilvl) and ns.catalogItem then
    ns.catalogItem(itemID)
    cat = GoldIntelDB.items[itemID]
  end
  if not cat or not cat.cls or not cat.q or not cat.ilvl then return nil end
  if cat.cls == 2 and GetItemInfoInstant then             -- wands can't be disenchanted on Forever
    local ok, _, _, _, _, _, _, sub = pcall(GetItemInfoInstant, itemID)
    if ok and sub == 19 then return nil end
  end
  for _, b in ipairs(bs) do
    if b.cls == cat.cls and b.q == cat.q and cat.ilvl >= b.lo and cat.ilvl <= b.hi then
      local total, priced = 0, false
      for _, m in ipairs(b.mats) do
        local e = D.item(m[1], kind)
        local v = e and (e.mv or e.med)
        if v then total, priced = total + m[2] * v, true end
      end
      if not priced then return nil end
      local value = math.floor(total + 0.5)
      return { value = value, net = math.floor(value * (1 - D.cutRate(kind))), mats = b.mats }
    end
  end
  return nil
end

-- Drops: what a mob ("n") or node ("o") drops, from your own loot and Everloot (via the app), and what
-- one kill/gather is worth on average here: each item's chance x stack x the better of AH (after
-- the cut) and vendor. { value, kills, items = { {id, rate, qty, unit} } } or nil.
local dropCache, dropFor = {}, nil
function D.drops(kind, id, house)
  if not D.ok() then return nil end
  if dropFor ~= GoldIntelData then dropCache, dropFor = {}, GoldIntelData end
  local fd = type(GoldIntelData.drops) == "table" and GoldIntelData.drops or {}
  local raw = fd[kind] and fd[kind][id]
  -- your own kills/gathers so far (recorded as you loot, before any save): used when there's no
  -- data from the app for this mob, or when you've now looted it more often than that data covers
  local own = GoldIntelDB.drops and GoldIntelDB.drops[(kind == "n" and "npc:" or "object:") .. id]
  local fileKills = type(raw) == "string" and tonumber(raw:match("^(%d+)|")) or 0
  local useOwn = own and (own.w or 0) > 0 and (own.w >= fileKills)
  local fileCoin = kind == "n" and type(fd.c) == "table" and fd.c[id]
  if type(raw) ~= "string" and not useOwn and not fileCoin then return nil end
  house = house or D.currentKind()
  local key = kind .. id .. house .. (useOwn and (":" .. own.w .. ":" .. (own.cw or 0)) or "")
  if dropCache[key] then return dropCache[key] end
  local cut = D.cutRate(house)
  local entries = {}
  local out
  if useOwn then
    out = { kills = own.w, own = true, early = own.w < 10, items = {}, value = 0, priced = 0 }
    for iid, it in pairs(own.items or {}) do
      if (it.d or 0) > 0 then entries[#entries + 1] = { iid, it.d / own.w, (it.q or 0) / it.d } end
    end
    table.sort(entries, function(a, b) if a[2] ~= b[2] then return a[2] > b[2] end return a[1] < b[1] end)
  else
    local kills, list = (raw or "0|"):match("^(%d+)|(.*)$")
    out = { kills = tonumber(kills) or 0, items = {}, value = 0, priced = 0 }
    for iid, rate, qty in (list or ""):gmatch("(%d+):([%d%.]+):([%d%.]+)") do
      entries[#entries + 1] = { tonumber(iid), tonumber(rate), tonumber(qty) }
    end
  end
  for _, en in ipairs(entries) do
    local iid, rate, qty = en[1], en[2], en[3]
    local q = (qty and qty > 0) and qty or 1
    local e = D.item(iid, house)
    local cat = GoldIntelDB.items and GoldIntelDB.items[iid]
    local ah = e and (e.mv or e.med) and math.floor((e.mv or e.med) * (1 - cut)) or 0
    local unit = math.max(ah, cat and cat.sell or 0)
    if unit > 0 then out.priced = out.priced + 1 end
    out.value = out.value + rate * q * unit
    out.items[#out.items + 1] = { id = iid, rate = rate, qty = qty, unit = unit }
    if not ns.itemName(iid) or ns.itemName(iid):match("^item ") then ns.catalogItem(iid) end
  end
  -- coins per kill: your own (live), else the app's
  local coin
  if own and (own.cw or 0) > 0 then coin = (own.c or 0) / own.cw
  elseif fileCoin then coin = fileCoin end
  if coin and kind == "n" then
    out.coin = math.floor(coin + 0.5)
    out.value = out.value + coin
  end
  out.value = math.floor(out.value + 0.5)
  dropCache[key] = out
  return out
end

-- Auction it or vendor it? { auction = bool, text } for one unit at this house, or nil with no prices.
-- Net AH value = market value (or 30-day median) after the house cut; deposit not included.
-- Disenchanting is an option only when one of your characters has Enchanting (from the app).
function D.verdict(itemID, kind)
  kind = kind or D.currentKind()
  local e = D.item(itemID, kind)
  local cat = GoldIntelDB.items and GoldIntelDB.items[itemID]
  local vendor = cat and cat.sell or 0
  local value = e and (e.mv or e.med)
  if not value then
    local de = D.isEnchanter() and D.disenchant(itemID, kind)
    if de and de.net > vendor then
      return { auction = false, disenchant = true, text = "Disenchant it (mats ~" .. ns.money(de.net) .. " after the cut)" }
    end
    if vendor > 0 then return { auction = false, text = "Vendor it (no AH price)" } end
    return nil
  end
  local net = math.floor(value * (1 - D.cutRate(kind)))
  local de = D.isEnchanter() and D.disenchant(itemID, kind)
  if de and de.net > net and de.net > vendor then
    return { auction = false, disenchant = true, text = "Disenchant it (mats ~" .. ns.money(de.net) .. " after the cut)" }
  end
  if vendor > 0 and net <= vendor then
    return { auction = false, text = "Vendor it (vendor pays " .. ns.money(vendor) .. ")" }
  end
  local text = "Auction it" .. (vendor > 0 and (" (+" .. ns.money(net - vendor) .. " over vendor)") or "")
  if e.dpd and e.dpd < 1 then text = text .. ", slow seller" end
  return { auction = true, text = text, net = net }
end

function D.vendorBuy(itemID)
  return D.ok() and GoldIntelData.vendor and (GoldIntelData.vendor[itemID] or GoldIntelData.vendor[tostring(itemID)]) or nil
end

-- crafting: recipeID -> { cost, profit, out }
function D.recipe(recipeID, kind)
  local m = D.market(kind)
  local raw = m and m.recipes and (m.recipes[recipeID] or m.recipes[tostring(recipeID)])
  if not raw then return nil end
  local c, p, o = string.match(raw, "^(-?%d+),(-?%d+),(%d+)")
  return { cost = tonumber(c), profit = tonumber(p), out = tonumber(o) }
end

-- best (most profitable) known recipe that makes itemID: { recipeID, cost, profit }
local byOutput = {}
function D.craftFor(itemID, kind)
  kind = kind or D.currentKind()
  local m = D.market(kind)
  if not m or not m.recipes then return nil end
  if not byOutput[kind] then
    local map = {}
    for rid in pairs(m.recipes) do
      local r = D.recipe(rid, kind)
      if r and r.out and r.out > 0 and (not map[r.out] or r.profit > map[r.out].profit) then
        map[r.out] = { recipeID = tonumber(rid) or rid, cost = r.cost, profit = r.profit }
      end
    end
    byOutput[kind] = map
  end
  return byOutput[kind][itemID]
end

-- Record a price seen this session (scan or AH search) so tooltips and panels use it at once.
function D.seen(itemID, unit, kind)
  if not itemID or not unit or unit <= 0 then return end
  kind = kind or D.currentKind()
  local cur = ns.live.min[itemID]
  local fresh = ns.live.t[itemID] and (ns.now() - ns.live.t[itemID] < 300) and ns.live.kind[itemID] == kind
  if not fresh or not cur or unit < cur then
    ns.live.min[itemID], ns.live.t[itemID], ns.live.kind[itemID] = unit, ns.now(), kind
  end
end

function D.resetSeen(itemID) ns.live.min[itemID], ns.live.t[itemID], ns.live.kind[itemID] = nil, nil, nil end

-- ── money text ─────────────────────────────────────────────────────────────
-- "1g 20s 5c", "20s", "1500" -> copper (nil if it doesn't read as money)
function ns.parseMoney(text)
  text = string.lower(tostring(text or "")):gsub("%s+", "")
  if text:match("^%d+$") then return tonumber(text) end
  local total, any = 0, false
  for n, unit in text:gmatch("(%d+)([gsc])") do
    total = total + tonumber(n) * (unit == "g" and 10000 or unit == "s" and 100 or 1)
    any = true
  end
  return any and total or nil
end

function ns.money(c)
  if not c then return "n/a" end
  c = math.floor(c + 0.5)
  local neg = c < 0
  if neg then c = -c end
  local g, s, cc = math.floor(c / 10000), math.floor(c / 100) % 100, c % 100
  local parts = {}
  if g > 0 then table.insert(parts, "|cffffd700" .. g .. "g|r") end
  if s > 0 then table.insert(parts, "|cffc7c7cf" .. s .. "s|r") end
  if cc > 0 or #parts == 0 then table.insert(parts, "|cffeda55f" .. cc .. "c|r") end
  return (neg and "-" or "") .. table.concat(parts, " ")
end

function ns.ago(sec)
  if not sec then return "unknown" end
  if sec < 90 then return "just now" end
  if sec < 5400 then return math.floor(sec / 60) .. " min ago" end
  if sec < 172800 then return math.floor(sec / 3600) .. " h ago" end
  return math.floor(sec / 86400) .. " days ago"
end

function ns.itemName(itemID)
  local e = GoldIntelDB.items[itemID]
  if e and e.name then return e.name end
  ns.catalogItem(itemID)
  e = GoldIntelDB.items[itemID]
  return e and e.name or ("item " .. tostring(itemID))
end

-- ── clean-up of data the app already imported ──────────────────────────────
-- GoldIntelData.ack[accountKey] says what the app stored from this account's saves:
--   format 2: { t = save stamp it covers, skip = { scan ids it could NOT store } }
--   format 1: a number (the save stamp)
-- Records up to t are in the app, so they can go: the saved file stays small, which keeps login,
-- /reload and every save fast. Scans named in skip stay (the app could not file them; you can delete
-- them in Settings), and anything newer than t stays. Cumulative records (drop counts, item names,
-- vendors, settings) are kept.
function ns.ackFor(db)
  local a = D.ok() and type(GoldIntelData.ack) == "table" and GoldIntelData.ack[db.accountKey]
  if type(a) == "number" then return a, {} end
  if type(a) == "table" and type(a.t) == "number" then
    local skip = {}
    for _, id in ipairs(type(a.skip) == "table" and a.skip or {}) do skip[tostring(id)] = true end
    return a.t, skip
  end
  return nil, {}
end

function ns.pruneImported()
  local db = GoldIntelDB
  local ack, skip = ns.ackFor(db)
  if type(ack) ~= "number" or ack <= 0 then return 0 end
  if db.savedAt and ack > db.savedAt then return 0 end     -- can't have imported a save we never made
  local n = 0
  local function keepNewer(list, field, alt, skipIds)
    if type(list) ~= "table" then return list end
    local out = {}
    for _, e in ipairs(list) do
      local t = type(e) == "table" and (e[field] or (alt and e[alt]))
      local keep = skipIds and type(e) == "table" and e.id ~= nil and skipIds[tostring(e.id)]
      if t and t <= ack and not keep then n = n + 1 else out[#out + 1] = e end
      if keep then e.notImported = true end
    end
    return out
  end
  db.scans = keepNewer(db.scans, "tEnd", "t", skip)
  db.sessions = keepNewer(db.sessions, "endT")
  for _, c in pairs(db.characters or {}) do
    c.moneyLog = keepNewer(c.moneyLog, "t")
    c.sales = keepNewer(c.sales, "rt")
    c.purchases = keepNewer(c.purchases, "rt")
    c.returns = keepNewer(c.returns, "rt")
  end
  for key, p in pairs(db.positions or {}) do
    if type(p) == "table" and (p.t or 0) <= ack then db.positions[key] = nil; n = n + 1 end
  end
  ns.positionCount = nil
  if n > 0 then db.account.pruned = { n = n, t = ns.now(), upTo = ack } end
  return n
end

-- The app's note on the last import of this account's save (format 2): what it stored and skipped.
function ns.importReceipt()
  local r = D.ok() and type(GoldIntelData.receipt) == "table" and GoldIntelData.receipt[GoldIntelDB.accountKey]
  return type(r) == "table" and r or nil
end

function ns.receiptText()
  local r = ns.importReceipt()
  if not r then return nil end
  local s = string.format("Last import by the app (%s): %d scan(s), %d listing(s), %d mail(s)",
    ns.ago(ns.now() - (tonumber(r.t) or 0)), tonumber(r.scans) or 0, tonumber(r.rows) or 0, tonumber(r.mail) or 0)
  if (tonumber(r.skipped) or 0) > 0 then
    s = s .. string.format(", |cffff8040%d scan(s) not imported (kept here)|r", r.skipped)
  end
  if r.ok == 0 then s = s .. " |cffff8040- incomplete, nothing was cleaned up|r" end
  if type(r.msg) == "string" and r.msg ~= "" then s = s .. "\n  " .. r.msg end
  return s
end

ns.on("ADDON_LOADED", function(_, name)
  if name ~= "GoldIntel" then return end
  local ok, err = pcall(ns.pruneImported)
  if not ok then ns.logError("prune", err) end
end)

ns.on("PLAYER_LOGIN", function()
  C_Timer.After(6, function()
    local p = D.formatProblem()
    if p then ns.print(p) end
    local r = ns.importReceipt()
    if r and ((tonumber(r.skipped) or 0) > 0 or r.ok == 0) then
      ns.print(ns.receiptText())
    end
  end)
end)

-- ── your own auctions: the one reading of their price (GI-031) ──────────────
-- OwnedAuctionInfo.buyoutAmount is per unit for a commodity and for the whole auction otherwise.
-- Whether the item is a commodity comes from the item key (C_AuctionHouse.GetItemKeyInfo().isCommodity;
-- GetItemCommodityStatus needs a bag slot, which a listed auction doesn't have). nil while the game
-- hasn't loaded the key yet: the caller then re-reads on ITEM_KEY_ITEM_INFO_RECEIVED instead of
-- guessing. UNVERIFIED on Forever (client check C-06).
function ns.auctionIsCommodity(itemKey)
  local A = C_AuctionHouse
  local id = type(itemKey) == "table" and itemKey.itemID
  if not A or not A.GetItemKeyInfo or type(id) ~= "number" or ns.isSecret(id) then return nil end
  local ok, info = ns.safe(A.GetItemKeyInfo, itemKey)
  if ok and type(info) == "table" and type(info.isCommodity) == "boolean" then return info.isCommodity end
  return nil
end

-- unit, total (whole auction), known (false: commodity status unknown; unit/total assume an item)
function ns.ownedAuctionPrice(a)
  local qty = tonumber(a and a.quantity) or 1
  local raw = tonumber(a and a.buyoutAmount)
  if not raw or raw <= 0 or ns.isSecret(raw) then return nil, nil, false end
  local commodity = ns.auctionIsCommodity(a.itemKey)
  if commodity == nil and qty > 1 and a.itemKey and GoldIntelDB and GoldIntelDB.items then
    local cat = GoldIntelDB.items[a.itemKey.itemID]                  -- catalogue stack size: stackable = commodity
    local st = cat and tonumber(cat.stack)
    if st then commodity = st > 1 end
  end
  if commodity then return raw, raw * qty, true end
  local unit = qty > 1 and math.floor(raw / qty) or raw
  return unit, raw, commodity ~= nil
end

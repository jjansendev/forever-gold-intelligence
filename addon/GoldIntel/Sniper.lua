-- Sniper: reads the Auction House's browse list (the cheapest listing of every item) round after
-- round while you stand at the AH, and flags listings you can profit from right now:
--   vendor  a vendor pays more than the listing costs (no risk, no waiting)
--   flip    the other house (your faction's <-> Neutral) sells it for more, after its cut
--   resale  this house's usual price is well above the listing, and the item sells here
-- Values come from the Gold Intel app's data (GoldIntelData.lua); the vendor price from the game.
-- Buying stays one press at a time: the top hit's row (or Next) searches it (the game re-checks the
-- price) and Buy then buys only what's still at or under the hit's max price.
-- If this client only lets an addon query the AH on a key/mouse press, the sniper switches to one
-- round per press (Next or the key binding) instead of running on its own.
local _, ns = ...
local D = ns.data
local A = ns.ah

local SN = { running = false, hits = {}, byId = {}, round = 0, done = 0, manual = false, lastSound = 0, seen = {},
             stats = { read = 0, priced = 0 } }
ns.sniper = SN

local CUT = { neutral = 0.15, horde = 0.05, alliance = 0.05 }
local ROUND_GAP = 3                          -- seconds between rounds
local function num(v) if type(v) == "number" and not ns.isSecret(v) then return v end end
local function setting(k, d) local v = GoldIntelDB.settings[k]; if v == nil then return d end; return v end

-- The best way to profit from one unit at `price` here: { kind, profit, max, sellAt, where } or nil.
function ns.snipeValue(itemID, price, qty)
  local here = D.currentKind()
  local minRoi = setting("sniperRoi", 20) / 100
  local minProfit = setting("sniperMinProfit", 2000)
  local best
  -- the minimum profit is for the whole hit (up to 100 units of what's listed), not per unit: cheap
  -- trade goods flip for copper a unit but by the stack
  local lot = math.max(1, math.min(qty or 1, 100))
  local function consider(kind, net, where, sellAt)
    if not net or net <= price then return end
    local profit = net - price
    if profit < 1 or profit / price < minRoi or profit * lot < minProfit then
      if SN.stats and (not SN.stats.bestRoi or profit / price > SN.stats.bestRoi) then
        SN.stats.bestRoi, SN.stats.bestId = profit / price, itemID
      end
      return
    end
    if not best or profit > best.profit then
      best = { kind = kind, profit = math.floor(profit), max = math.floor(net / (1 + minRoi)), where = where, sellAt = sellAt,
               lot = lot }
    end
  end
  local kinds = GoldIntelDB.settings.sniperKinds or {}
  local cat = GoldIntelDB.items[itemID]
  if not (cat and cat.sell) and ns.catalogItem then
    ns.catalogItem(itemID)                     -- the game loads its vendor price; next round knows it
    cat = GoldIntelDB.items[itemID]
  end
  if kinds.vendor ~= false and cat and cat.sell and cat.sell > price then
    -- a vendor flip has no risk: any profit counts, but the hit must be worth the trip
    local profit = cat.sell - price
    if profit * lot >= math.min(minProfit, 500) then
      best = { kind = "vendor", profit = profit, max = cat.sell - 1, where = "vendor", sellAt = cat.sell, lot = lot }
    end
  end
  local e = D.item(itemID, here)
  local usual = e and (e.med or e.mv)
  if kinds.resale ~= false and usual and e.dpd and e.dpd >= 1 and price <= usual * (1 - setting("sniperPct", 40) / 100) then
    consider("resale", usual * (1 - (CUT[here] or 0.05)), "here", usual)
  end
  local other = here == "neutral" and D.playerKind() or "neutral"
  local o = D.item(itemID, other)
  local ov = o and (o.med or o.mv)
  if kinds.flip ~= false and ov and o.dpd and o.dpd >= 0.5 then
    consider("flip", ov * (1 - (CUT[other] or 0.05)), other == "neutral" and "Neutral AH" or "faction AH", ov)
  end
  return best
end

local function alert(hit)
  hit = hit or {}
  if not setting("sniperSound", true) then return end
  if ns.now() - SN.lastSound < 10 then return end
  SN.lastSound = ns.now()
  if PlaySound and SOUNDKIT then ns.safe(PlaySound, SOUNDKIT.AUCTION_WINDOW_OPEN or SOUNDKIT.RAID_WARNING or 8959) end
  if FlashClientIcon then ns.safe(FlashClientIcon) end
  ns.print(string.format("Snipe: %s at %s (+%s, %s).", ns.itemName(hit.id), ns.money(hit.price), ns.money(hit.profit), hit.kind))
end

-- Evaluate browse results (list[from..]).
local readList
readList = function(list, from)
  local new = 0
  local st = SN.stats
  for i = from or 1, #list do
    local r = list[i]
    local key = type(r) == "table" and r.itemKey
    local id = key and num(key.itemID)
    local price = num(r and r.minPrice)
    if id and price and price > 0 then
      SN.seen[id] = true
      st.read = st.read + 1
      D.seen(id, price)
      if ns.noteBrowse then ns.noteBrowse(id, price, r.containsOwnerItem) end
      if D.item(id) then st.priced = st.priced + 1 end
      local mine = r.containsOwnerItem and A.mine[id] and A.mine[id] <= price
      local ignored = GoldIntelDB.settings.sniperIgnore and GoldIntelDB.settings.sniperIgnore[id]
      local qty = num(r.totalQuantity) or 1
      local v = not mine and not ignored and ns.snipeValue(id, price, qty)
      if v then
        local prev = SN.byId[id]
        local hit = { id = id, price = price, qty = qty, kind = v.kind, profit = v.profit,
                      max = v.max, where = v.where, sellAt = v.sellAt, t = ns.now(), key = key }
        if not prev or prev.price ~= price then
          new = new + 1
          if not prev or price < prev.price then alert(hit) end
        end
        SN.byId[id] = hit
      elseif SN.byId[id] and SN.byId[id].price < price then
        SN.byId[id] = nil                         -- the cheap one is gone
      end
    end
  end
  return new
end

-- All results so far (first page), from index `from`.
local function readResults(from)
  local ok, list = ns.safe(C_AuctionHouse.GetBrowseResults)
  if not ok or type(list) ~= "table" then return 0 end
  local n = readList(list, from)
  SN.done = #list
  return n
end

local function rebuild()
  local hits = {}
  for _, h in pairs(SN.byId) do hits[#hits + 1] = h end
  table.sort(hits, function(a, b)
    local pa, pb = a.profit * math.min(a.qty, 20), b.profit * math.min(b.qty, 20)
    if pa ~= pb then return pa > pb end
    return a.id < b.id
  end)
  while #hits > 60 do table.remove(hits) end
  SN.hits = hits
  ns.emit("AHPANEL")
end

local function ready() return not C_AuctionHouse.IsThrottledMessageSystemReady or C_AuctionHouse.IsThrottledMessageSystemReady() end

local function query()
  SN.done, SN.state, SN.seen = 0, "waiting", {}
  SN.last = SN.stats
  SN.stats = { read = 0, priced = 0 }
  local sorts = { { sortOrder = (Enum.AuctionHouseSortOrder and Enum.AuctionHouseSortOrder.Price) or 0, reverseSort = false } }
  local ok = ns.safe(C_AuctionHouse.SendBrowseQuery, { searchString = "", sorts = sorts, filters = {}, itemClassFilters = {} })
  if not ok then SN.state = "error" end
end

local function more()
  if C_AuctionHouse.HasFullBrowseResults and C_AuctionHouse.HasFullBrowseResults() then
    SN.state = "done"
    SN.round = SN.round + 1
    for id in pairs(SN.byId) do if not SN.seen[id] then SN.byId[id] = nil end end   -- sold out since
    rebuild()
    if SN.running and not SN.manual and not SN.paused then
      SN.timer = C_Timer.NewTimer(ROUND_GAP, function() SN.timer = nil; if SN.running and ns.scan.ahOpen then ns.sniperRound() end end)
    end
    return
  end
  if not ready() then SN.timer = C_Timer.NewTimer(0.3, more); return end
  SN.state = "paging"
  ns.safe(C_AuctionHouse.RequestMoreBrowseResults)
end

function ns.sniperRound()
  if not ns.scan.ahOpen or not ns.features.sniper then return end
  if ns.scan.state == "requesting" or ns.scan.state == "receiving" then
    SN.timer = C_Timer.NewTimer(2, ns.sniperRound); return            -- a full scan is running
  end
  if not ready() then SN.timer = C_Timer.NewTimer(0.3, ns.sniperRound); return end
  query()
end

local onResults
onResults = function(first, added)
  if not SN.running or SN.state == "idle" then return end
  if not first and type(added) == "table" then
    -- the event carries just the new page: no need to copy the whole (growing) list each time
    readList(added, 1)
    SN.done = SN.done + #added
  else
    readResults(first and 1 or (SN.done + 1))
  end
  rebuild()
  more()
end
onResults = ns.timed("sniper page", onResults)
ns.on("AUCTION_HOUSE_BROWSE_RESULTS_UPDATED", function() onResults(true) end)
ns.on("AUCTION_HOUSE_BROWSE_RESULTS_ADDED", function(_, added) onResults(false, added) end)
ns.on("AUCTION_HOUSE_BROWSE_FAILURE", function()
  if SN.running and not SN.manual then SN.timer = C_Timer.NewTimer(ROUND_GAP, ns.sniperRound) end
end)

function ns.sniperLabel()
  local S = ns.sell
  if S and S.buy and S.buy.state == "quoted" then return "Confirm buy" end
  if A.target and SN.byId[A.target.id] and ns.buyPlan() then return "Buy" end
  if SN.hits[1] then return "Take top hit" end
  if not SN.running then return "Start sniper" end
  if SN.manual then return "Next round" end
  return "Sniping..."
end

function ns.sniperRows()
  local out = {}
  for _, h in ipairs(SN.hits) do
    local label = h.kind == "vendor" and "vendor " .. ns.money(h.sellAt) or h.kind == "flip" and (h.where .. " " .. ns.money(h.sellAt))
      or ("usual " .. ns.money(h.sellAt))
    out[#out + 1] = { id = h.id, left = (h.qty > 1 and (h.qty .. "x ") or "") .. ns.itemName(h.id),
                      right = ns.money(h.price) .. " +" .. ns.money(h.profit), hit = h, profit = h.profit, price = h.price,
                      note = string.format("%s: %s. Buys at or under %s each. Seen %s.", h.kind, label, ns.money(h.max), ns.ago(ns.now() - h.t)),
                      hint = "Click: buy it (search first)   Right-click: never snipe this item",
                      color = h.kind == "vendor" and ns.ui.C.good or nil }
  end
  return out
end

function ns.sniperStatus()
  if not SN.running then return SN.round > 0 and string.format("Sniper stopped after %d round(s).", SN.round) or "Sniper off: Start it to watch every listing." end
  local st = (SN.state == "done" and SN.stats) or SN.last or SN.stats
  local best = st.bestRoi and string.format(" · best seen %d%% (%s)", math.floor(st.bestRoi * 100), ns.itemName(st.bestId)) or ""
  local line = string.format("Round %d: %d listings read, %d with Gold Intel prices, %d hit(s)%s%s.", SN.round + 1, st.read or 0,
    st.priced or 0, #SN.hits, best, SN.manual and " · one round per press" or "")
  if SN.round >= 1 and (st.read or 0) == 0 then
    line = line .. "\nThe AH returned no listings to the sniper's query: tell me, this client may need a search term."
  elseif SN.round >= 1 and (st.priced or 0) == 0 then
    line = line .. "\nNo prices to compare: let the app write its data file, then /reload."
  end
  return line
end

function ns.sniperStart()
  if not ns.features.sniper then return ns.print("This client's Auction House API doesn't support the sniper.") end
  if not ns.scan.ahOpen then return ns.print("Open the Auction House first.") end
  SN.running, SN.paused = true, false
  if ns.sell then ns.sell.message = "Sniper running: rounds every few seconds. Click a hit (or press Next) to buy." end
  ns.sniperRound()
  ns.emit("AHPANEL")
end

function ns.sniperStop(why)
  SN.running, SN.state = false, "idle"
  if SN.timer then SN.timer:Cancel(); SN.timer = nil end
  if why and ns.sell then ns.sell.message = "Sniper stopped: " .. why end
  ns.emit("AHPANEL")
end

function ns.sniperToggle() if SN.running then ns.sniperStop() else ns.sniperStart() end end

-- On the Snipe tab, Next: the top hit -> search it (press 1), buy (press 2), confirm (press 3 for
-- commodities). In manual mode with nothing to buy, Next runs the next round.
function ns.sniperNext()
  local S = ns.sell
  if S and (S.buy or (A.target and SN.byId[A.target.id] and ns.buyPlan())) then return ns.buyNext() end
  local hit = SN.hits[1]
  if hit and not (A.target and A.target.id == hit.id and A.results[hit.id] and ns.now() - A.results[hit.id].t < 30) then
    return ns.sniperTake(hit)
  end
  if hit and A.target and A.target.id == hit.id then
    SN.byId[hit.id] = nil                     -- searched, nothing left under its max: drop it
    rebuild()
    if SN.paused then ns.sniperResume() end
    return
  end
  if SN.manual and SN.running then
    if SN.state == "done" or SN.state == "idle" or SN.state == "error" then ns.sniperRound() else more() end
    return
  end
  if not SN.running then return ns.sniperStart() end
end

-- Take a hit: pause the rounds (our search replaces the browse list), search it with its max price.
function ns.sniperTake(hit)
  if SN.timer then SN.timer:Cancel(); SN.timer = nil end
  SN.paused = SN.running
  A.search(hit.id, hit.max)
  if A.target then A.target.want = hit.qty end
  if ns.sell then
    ns.sell.message = string.format("%s: buying up to %s each (%s). Press Buy when the listings show.", ns.itemName(hit.id),
      ns.money(hit.max), hit.kind == "vendor" and "a vendor pays " .. ns.money(hit.sellAt)
        or ("sells for ~" .. ns.money(hit.sellAt) .. " at the " .. hit.where))
  end
  ns.emit("AHPANEL")
end

-- After a purchase (or giving up on a hit), carry on with the rounds.
local function resume()
  if SN.paused and SN.running then
    SN.paused = false
    if not SN.manual and not SN.timer then SN.timer = C_Timer.NewTimer(ROUND_GAP, ns.sniperRound) end
  end
end
ns.sniperResume = resume
ns.on("COMMODITY_PURCHASE_SUCCEEDED", resume)
ns.on("COMMODITY_PURCHASE_FAILED", resume)
ns.on("AUCTION_HOUSE_PURCHASE_COMPLETED", resume)

ns.on("AUCTION_HOUSE_CLOSED", function() ns.sniperStop() end)
ns.on("AUCTION_HOUSE_SHOW", function() SN.byId, SN.hits, SN.round = {}, {}, 0 end)

-- If the client only allows AH queries on a press, the timer-driven rounds get blocked: switch to
-- one round per press.
ns.on("ADDON_ACTION_BLOCKED", function(_, addon, fn)
  if addon ~= "GoldIntel" or not SN.running then return end
  if type(fn) == "string" and (fn:find("BrowseQuery") or fn:find("MoreBrowseResults")) then
    SN.manual = true
    GoldIntelDB.settings.sniperManual = true
    if SN.timer then SN.timer:Cancel(); SN.timer = nil end
    if ns.sell then ns.sell.message = "This client allows one AH query per press: press Next (or your key) for each sniper round." end
    ns.emit("AHPANEL")
  end
end)
ns.on("ADDON_LOADED", function(_, name)
  if name ~= "GoldIntel" then return end
  local S = GoldIntelDB.settings
  SN.manual = S.sniperManual and true or false
  -- settings saved in the app (Posting Rules > Sniper) apply once each time they change there;
  -- /gi snipe ... changes them here until the app's are changed again
  local A = D.ok() and type(GoldIntelData.snipe) == "table" and GoldIntelData.snipe or nil
  if A and (A.t or 0) > (S.sniperAppliedT or 0) then
    S.sniperPct, S.sniperRoi, S.sniperMinProfit = A.pct or S.sniperPct, A.roi or S.sniperRoi, A.min_profit or S.sniperMinProfit
    if A.sound ~= nil then S.sniperSound = A.sound end
    S.sniperKinds = { vendor = A.vendor ~= false, flip = A.flip ~= false, resale = A.resale ~= false }
    S.sniperAppliedT = A.t or 0
  end
end)

-- Right-click a hit: never show this item again (/gi snipe clear brings them all back).
function ns.sniperIgnore(id)
  local S = GoldIntelDB.settings
  S.sniperIgnore = S.sniperIgnore or {}
  S.sniperIgnore[id] = true
  SN.byId[id] = nil
  rebuild()
  if ns.sell then ns.sell.message = ns.itemName(id) .. " won't be sniped again (/gi snipe clear to undo)." end
  ns.emit("AHPANEL")
end

function GoldIntel_SniperToggle() ns.sniperToggle() end
BINDING_NAME_GOLDINTEL_SNIPER = "Sniper on/off"

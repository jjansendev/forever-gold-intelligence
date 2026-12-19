-- Sniper: reads the Auction House's browse list (the cheapest listing of every item) while you
-- stand at the AH, and flags listings you can profit from right now:
--   vendor  a vendor pays more than the listing costs (no risk, no waiting)
--   flip    the other house (your faction's <-> Neutral) sells it for more, after its cut
--   resale  this house's usual price is well above the listing, and the item sells here
-- Values come from the Gold Intel app's data (GoldIntelData.lua); the vendor price from the game.
-- One press, one AH request (Press.lua): Start sniper sends the first browse query; each Next press
-- reads the next page (or starts the next round when the list is complete). Nothing runs on a timer.
-- Buying stays one press at a time: the top hit's row (or Next) searches it (the game re-checks the
-- price) and Buy then buys only what's still at or under the hit's max price.
local _, ns = ...
local D = ns.data
local A = ns.ah

local SN = { running = false, hits = {}, byId = {}, round = 0, done = 0, manual = true, lastSound = 0, seen = {},
             stats = { read = 0, priced = 0 } }
ns.sniper = SN

local SNIPER_ON = "Sniper on: each press of Next reads one page of listings. Click a hit (or press Next) to buy."
local SNIPER_WAIT = "Waiting for the AH's listings..."
local ANSWER_WAIT = 10                       -- seconds before a query without an answer counts as failed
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
  local function consider(kind, net, where, sellAt, trust)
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
               lot = lot, caution = trust and trust.trust and trust.vd == "caution" or nil, why = trust and trust.why or nil,
               conf = trust and trust.conf, age = trust and trust.age, basis = trust and trust.basis }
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
  -- resale and flips use the app's resale value and verdict (D.resale: its sell quote with the
  -- falling-market, stale and lone-listing guards; GI-004): a "don't" verdict is no recommendation, a
  -- caution one is marked "~". Demand: the low end of the app's 80% range when the file has it.
  local e = D.item(itemID, here)
  local r = D.resale(e, here)
  local demand = e and (e.lo or e.dpd)
  if kinds.resale ~= false and r and r.vd == "no" and SN.stats then SN.stats.guarded = (SN.stats.guarded or 0) + 1 end
  if kinds.resale ~= false and r and r.vd ~= "no" and demand and demand >= 1
     and price <= r.value * (1 - setting("sniperPct", 40) / 100) then
    consider("resale", r.value * (1 - D.cutRate(here)), "here", r.value, r)
  end
  local other = here == "neutral" and D.playerKind() or "neutral"
  local o = D.item(itemID, other)
  local ro = D.resale(o, other)
  local odemand = o and (o.lo or o.dpd)
  if kinds.flip ~= false and ro and ro.vd ~= "no" and odemand and odemand >= 0.5 then
    consider("flip", ro.value * (1 - D.cutRate(other)), other == "neutral" and "Neutral AH" or "faction AH", ro.value, ro)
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

-- GB-055 (V-01): a browse row's totalQuantity may count units at every price, so only one unit is known to
-- be at minPrice. The lot is 1 unless a search in the last 5 minutes showed more units at or under it.
local LOT_FRESH = 300
local function confirmedLot(id, price)
  local r = A.results[id]
  if not (r and r.t and r.others and ns.now() - r.t <= LOT_FRESH) then return 1 end
  local n = 0
  for _, l in ipairs(r.others) do if l.unit <= price then n = n + l.qty end end
  return math.max(1, n)
end
ns.sniperLot = confirmedLot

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
      -- your own listing is not the market's lowest (GB-056): a row holding yours whose cheapest is (or may
      -- be) yours is not recorded as the item's live lowest
      local ownMin = (ns.sell and ns.sell.ownedMin and ns.sell.ownedMin[id]) or A.mine[id]
      if not (r.containsOwnerItem and (not ownMin or ownMin <= price)) then D.seen(id, price) end
      if ns.noteBrowse then ns.noteBrowse(id, price, r.containsOwnerItem) end
      if D.item(id) then st.priced = st.priced + 1 end
      local mine = r.containsOwnerItem and A.mine[id] and A.mine[id] <= price
      local ignored = GoldIntelDB.settings.sniperIgnore and GoldIntelDB.settings.sniperIgnore[id]
      local qty = num(r.totalQuantity) or 1
      local lot = confirmedLot(id, price)
      local v = not mine and not ignored and ns.snipeValue(id, price, lot)
      if v then
        local prev = SN.byId[id]
        local hit = { id = id, price = price, qty = qty, lot = lot, kind = v.kind, profit = v.profit,
                      max = v.max, where = v.where, sellAt = v.sellAt, t = ns.now(), key = key,
                      caution = v.caution, why = v.why, conf = v.conf, age = v.age, basis = v.basis }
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
    local pa, pb = a.profit * math.min(a.lot or 1, 20), b.profit * math.min(b.lot or 1, 20)
    if pa ~= pb then return pa > pb end
    return a.id < b.id
  end)
  while #hits > 60 do table.remove(hits) end
  SN.hits = hits
  ns.emit("AHPANEL")
end

-- After a query: if the AH never answers (some clients drop restricted calls silently), say so; the
-- next press tries again. Nothing is re-sent from here.
local function watch(state)
  if SN.watch then SN.watch:Cancel() end
  SN.watch = C_Timer.NewTimer(ANSWER_WAIT, function()
    SN.watch = nil
    if SN.running and SN.state == state then
      SN.state = "error"
      if ns.sell then ns.sell.message = "The AH didn't answer the sniper's query. Press Next to try again." end
      ns.emit("AHPANEL")
    end
  end)
end

local function refused(why)
  -- a block already explained itself (ACTION_BLOCKED handler below)
  if ns.sell and why ~= "blocked by the client" then ns.sell.message = ns.refusalText(why) end
  ns.emit("AHPANEL")
  return false
end

local function query()
  if not ns.canRequest() then return refused(select(2, ns.ahRequest("SendBrowseQuery"))) end
  if not ns.ahReady() then return refused("busy") end
  local q = { searchString = "", sorts = { { sortOrder = (Enum.AuctionHouseSortOrder and Enum.AuctionHouseSortOrder.Price) or 0, reverseSort = false } },
              filters = {}, itemClassFilters = {} }
  local ok, err = ns.ahRequest("SendBrowseQuery", C_AuctionHouse.SendBrowseQuery, q)
  if not ok then SN.state = "error"; return refused(err) end
  SN.done, SN.state, SN.seen = 0, "waiting", {}
  SN.last = SN.stats
  SN.stats = { read = 0, priced = 0 }
  watch("waiting")
  return true
end

-- the next page of this round's browse list (one press)
local function more()
  if not ns.canRequest() then return refused(select(2, ns.ahRequest("RequestMoreBrowseResults"))) end
  if not ns.ahReady() then return refused("busy") end
  local ok, err = ns.ahRequest("RequestMoreBrowseResults", C_AuctionHouse.RequestMoreBrowseResults)
  if not ok then return refused(err) end
  SN.state = "paging"
  watch("paging")
  return true
end
ns.sniperMore = more

-- the round's list is complete (or the client has no paging): finish the round
local function roundDone()
  SN.state = "done"
  SN.round = SN.round + 1
  if SN.watch then SN.watch:Cancel(); SN.watch = nil end
  for id in pairs(SN.byId) do if not SN.seen[id] then SN.byId[id] = nil end end   -- sold out since
  rebuild()
end

local function full()
  return not C_AuctionHouse.HasFullBrowseResults or C_AuctionHouse.HasFullBrowseResults()
end

-- one press: a new round (browse query)
function ns.sniperRound()
  if not ns.scan.ahOpen or not ns.features.sniper then return false end
  return query()
end

local onResults
-- Results arrive: read them; the next page waits for your next press (state "more").
onResults = function(first, added)
  -- only the answer to the sniper's own query or page (GB-091): Blizzard's browse window shows its own
  -- searches through the same events, and those aren't the sniper's round
  if not SN.running then return end
  if first and SN.state ~= "waiting" then
    -- someone else's search replaced the client's browse list mid-round: the round ends with what it read
    if SN.state == "more" or SN.state == "paging" then roundDone(); ns.emit("AHPANEL") end
    return
  end
  if not first and SN.state ~= "paging" and SN.state ~= "more" then return end
  if not first and type(added) == "table" then
    -- the event carries just the new page: no need to copy the whole (growing) list each time
    readList(added, 1)
    SN.done = SN.done + #added
  else
    readResults(first and 1 or (SN.done + 1))
  end
  rebuild()
  if SN.watch then SN.watch:Cancel(); SN.watch = nil end
  if full() then roundDone() else SN.state = "more" end
  -- a page was read: the round's line (sniperStatus) replaces the sniper's own "on" / "waiting" notes (TAB-GAMEA-005)
  if ns.sell and (ns.sell.message == SNIPER_ON or ns.sell.message == SNIPER_WAIT) then ns.sell.message = nil end
  ns.emit("AHPANEL")
end
onResults = ns.timed("sniper page", onResults)
ns.on("AUCTION_HOUSE_BROWSE_RESULTS_UPDATED", function() onResults(true) end)
ns.on("AUCTION_HOUSE_BROWSE_RESULTS_ADDED", function(_, added) onResults(false, added) end)
ns.on("AUCTION_HOUSE_BROWSE_FAILURE", function()
  if not SN.running then return end
  SN.state = "error"
  if SN.watch then SN.watch:Cancel(); SN.watch = nil end
  if ns.sell then ns.sell.message = "The AH couldn't send the browse list. Press Next to try again." end
  ns.emit("AHPANEL")
end)

function ns.sniperLabel()
  local S = ns.sell
  if S and S.buy and S.buy.state == "quoted" then return "Confirm buy" end
  if A.target and SN.byId[A.target.id] and ns.buyPlan() then return "Buy " .. (ns.buyPlan().qty or 1) .. "x" end
  if SN.hits[1] then return "Take top hit" end
  if not SN.running then return "Start sniper" end
  if SN.state == "more" then return "Next page" end
  if SN.state == "waiting" or SN.state == "paging" then return "Reading..." end
  return "Next round"
end

function ns.sniperRows()
  local out = {}
  for _, h in ipairs(SN.hits) do
    local label = h.kind == "vendor" and "vendor " .. ns.money(h.sellAt) or h.kind == "flip" and (h.where .. " " .. ns.money(h.sellAt))
      or ("resale " .. ns.money(h.sellAt))
    local badge = h.kind ~= "vendor" and h.conf
      and ns.trustBadge({ conf = h.conf, age = h.age, basis = h.basis, vd = h.caution and "caution" or "ok" }) or ""
    out[#out + 1] = { id = h.id, left = (h.caution and "~ " or "") .. ((h.lot or 1) > 1 and (h.lot .. "x ") or "") .. ns.itemName(h.id),
                      right = ns.money(h.price) .. " +" .. ns.money(h.profit) .. (badge ~= "" and ("  " .. badge) or ""),
                      hit = h, profit = h.profit, price = h.price,
                      note = string.format("%s: %s. Buys at or under %s each. Seen %s.", h.kind, label, ns.money(h.max), ns.ago(ns.now() - h.t))
                        .. ((h.qty or 1) > (h.lot or 1) and string.format(" %d listed in all (not all at this price).", h.qty) or "")
                        .. (h.caution and (" Caution: " .. ((h.why and h.why ~= "") and h.why or "check the price") .. ".") or ""),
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
    st.priced or 0, #SN.hits, best, SN.state == "more" and " · Next reads the next page" or " · one page per press")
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
  if SN.blocked then return ns.print("This client blocked the sniper's AH query (see /gi diag): it can't run here.") end
  SN.running, SN.paused, SN.state = true, false, "idle"
  if ns.sell then ns.sell.message = SNIPER_ON end
  if not ns.sniperRound() then
    -- the first query didn't go (busy, or no press): the next press of Next sends it
    SN.state = "error"
  end
  ns.emit("AHPANEL")
end

function ns.sniperStop(why)
  SN.running, SN.state = false, "idle"
  if SN.watch then SN.watch:Cancel(); SN.watch = nil end
  if why and ns.sell then ns.sell.message = "Sniper stopped: " .. why end
  ns.emit("AHPANEL")
end

function ns.sniperToggle() if SN.running then ns.sniperStop() else ns.sniperStart() end end

-- On the Snipe tab, Next: the top hit -> search it (press 1), buy (press 2), confirm (press 3 for
-- commodities). With nothing to buy, Next reads the next page, or starts the next round.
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
  if SN.running then
    if SN.state == "more" then return more() end
    if SN.state == "waiting" or SN.state == "paging" then
      if ns.sell then ns.sell.message = SNIPER_WAIT end
      return ns.emit("AHPANEL")
    end
    return ns.sniperRound()
  end
  return ns.sniperStart()
end

-- Take a hit: search it with its max price (this press's one request).
function ns.sniperTake(hit)
  if not A.search(hit.id, hit.max) then return end
  SN.paused = SN.running
  if A.target then A.target.want = hit.qty end
  if ns.sell then
    ns.sell.message = string.format("%s: buying up to %s each (%s). Press Buy when the listings show.", ns.itemName(hit.id),
      ns.money(hit.max), hit.kind == "vendor" and "a vendor pays " .. ns.money(hit.sellAt)
        or ("sells for ~" .. ns.money(hit.sellAt) .. " at the " .. hit.where))
  end
  ns.emit("AHPANEL")
end

-- After a purchase (or giving up on a hit), Next carries on with the pages / rounds.
local function resume()
  if SN.paused and SN.running then SN.paused = false end
end
ns.sniperResume = resume
ns.on("COMMODITY_PURCHASE_SUCCEEDED", resume)
ns.on("COMMODITY_PURCHASE_FAILED", resume)
ns.on("AUCTION_HOUSE_PURCHASE_COMPLETED", resume)

ns.on("AUCTION_HOUSE_CLOSED", function() ns.sniperStop() end)
ns.on("AUCTION_HOUSE_SHOW", function() SN.byId, SN.hits, SN.round = {}, {}, 0 end)

-- The client refused the sniper's query even on a press (ADDON_ACTION_FORBIDDEN or _BLOCKED; which
-- one Forever raises is UNVERIFIED, C-02): stop and say so instead of erroring on every press.
ns.listen("ACTION_BLOCKED", function(fn)
  fn = tostring(fn)
  if not (fn:find("BrowseQuery") or fn:find("MoreBrowseResults")) then return end
  SN.blocked = true                          -- for this session (a /reload tries again)
  if SN.running then ns.sniperStop() end
  if ns.sell then ns.sell.message = "This client blocked the sniper's AH query (" .. fn .. "): the sniper can't run here. See /gi diag." end
  ns.emit("AHPANEL")
end)
ns.on("ADDON_LOADED", function(_, name)
  if name ~= ns.ADDON then return end
  local S = GoldIntelDB.settings
  SN.manual = true                           -- always one request per press (kept for older code)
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

GoldIntel_SniperToggle = ns.pressed(function()
  -- starting it from a hidden window: this press only opens the Gold Intel tab (Sh.revealTab); stopping always works
  if not SN.running and ns.shell and ns.shell.revealTab and ns.shell.revealTab("Snipe") then return end
  ns.sniperToggle()
end)
BINDING_NAME_GOLDINTEL_SNIPER = "Sniper on/off"

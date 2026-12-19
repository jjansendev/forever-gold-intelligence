-- The Gold Intel panel at the Auction House:
--   Deals / Flips / Vendor / Shopping / Mine lists from the app (GoldIntelData.lua); click a row to
--   search the AH for it and see how many are listed at or below the target price.
--   Prices from every AH search (yours or Blizzard's) count as this session's freshest data and are
--   saved with your next save as a partial scan, so the app learns them too.
--   Quick scan: your important items (watchlist, shopping list, deals, flips, undercuts), one search
--   per press (full scans are Auctionator's).
--   Posting helper: a suggested price next to Blizzard's sell form; "Use" fills it in. You post.
--   Undercuts: after a search, or Auctionator's scan, your listings that are no longer the cheapest.
-- Posting, cancelling and buying happen only on your press (Selling.lua: Post next, Cancel next, Buy).
local _, ns = ...
local D = ns.data

ns.ah = { results = {}, mine = {}, others = {}, undercuts = {}, quick = nil, othersLong = {}, othersShort = {} }
local A = ns.ah

-- your listings priced above someone else's cheapest: { id, mine, lowest }
-- Undercut: someone lists below you. Tied: someone lists at your price; on Forever the newest listing
-- at a price sells first, so a tie posted after yours is effectively ahead of you.
local function computeUndercuts(mine, others)
  A.gen = (A.gen or 0) + 1                 -- price state changed: cached Mine/cancel rows are stale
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

-- Auctionator's last scan (Auctionator.lua): `lowest` = { [itemID] = its lowest price } for items of yours listed
-- here, `mine` = your cheapest unit price of each. Only a price strictly UNDER yours is an undercut: Auctionator gives
-- one lowest price, which may be your own auction, so a match can't be told from your own listing and isn't flagged.
-- A search at the AH (summarise, below) gives the live picture and replaces this per item.
-- Undercuts found by searches Gold Intel didn't start, announced once per item per AH visit, a few seconds
-- after the last one (a cancel scan searches item after item)
local outside, outsideTimer, told = {}, nil, {}
function ns.noteOutsideUndercut(itemID, mine, lowest)
  if told[itemID] then return end
  told[itemID] = true
  outside[#outside + 1] = { id = itemID, mine = mine, lowest = lowest }
  if outsideTimer then outsideTimer:Cancel() end
  outsideTimer = C_Timer.NewTimer(3, function()
    outsideTimer = nil
    if #outside > 0 and GoldIntelDB.settings.undercutWarning then
      local names = {}
      for i = 1, math.min(3, #outside) do names[i] = ns.itemName(outside[i].id) or ("item " .. outside[i].id) end
      ns.print(string.format("Undercut on %d item(s) in the last search%s (%s%s): see Mine in the Gold Intel panel.",
        #outside, #outside > 1 and "es" or "", table.concat(names, ", "), #outside > 3 and ", ..." or ""))
    end
    wipe(outside)
    ns.emit("AHPANEL")
  end)
end
ns.on("AUCTION_HOUSE_CLOSED", function() wipe(told) end)

-- itemID -> when the kept price behind A.others[id] was seen. A warning that came from a kept price (not a search)
-- is ignored once that is over 15 minutes old, wherever it is read (ns.pruneKept); no timer.
A.keptAt = A.keptAt or {}
local function checkAge() return ns.CHECK_AGE or 900 end

function ns.pruneKept()
  if next(A.keptAt) == nil then return end
  local now, changed = ns.now(), false
  for id, at in pairs(A.keptAt) do
    if now - at > checkAge() then
      A.keptAt[id] = nil
      if A.others[id] ~= nil then A.others[id] = nil; changed = true end
    end
  end
  if changed then A.undercuts = computeUndercuts(A.mine, A.others) end
end

-- seen[id]: when the kept price was observed (nil: just now). Your own reading (a search, or a sniper browse:
-- ns.priceAge) always wins for 15 minutes, even over a newer kept price: posting and cancelling trust A.others by
-- ns.priceAge, so a kept price (which may be your own auction, and has no listings behind it) must never stand there
-- under a search's age. An older reading no longer blocks. No kept price within 15 minutes is unknown, not "not
-- undercut": a warning an earlier check raised from a kept price is dropped (the next fresh check raises it again);
-- an old live value is left as it is.
function ns.applyAuctionatorLowest(mine, lowest, seen)
  local n, now = 0, ns.now()
  for id, m in pairs(mine) do
    local o = lowest[id]
    if A.mine[id] == nil then A.mine[id] = m end
    local keptAge = o and (seen and seen[id] and (now - seen[id]) or 0)
    local live = ns.priceAge and ns.priceAge(id)
    local liveCurrent = live and live <= checkAge()
    if not liveCurrent then
      if o then
        A.othersLong[id], A.othersShort[id] = nil, nil          -- the kept price replaces what an old search said
        if o < m then A.others[id] = o; A.keptAt[id] = now - keptAge; n = n + 1
        else A.others[id] = nil; A.keptAt[id] = nil end
      elseif A.keptAt[id] then
        A.others[id] = nil; A.keptAt[id] = nil
      end
    end
  end
  A.undercuts = computeUndercuts(A.mine, A.others)
  local under = 0
  for _, u in ipairs(A.undercuts) do if not u.tie then under = under + 1 end end
  if under > 0 and n > 0 and GoldIntelDB.settings.undercutWarning then
    ns.print(string.format("Auctionator's scan shows you undercut on %d item(s): see Mine in the Gold Intel panel.", under))
  end
  ns.emit("AHPANEL")
  return n
end

-- ── search results (any search, ours or Blizzard's) ────────────────────────
local searchRows = {}     -- itemID -> compact rows like the scanner's, for the save
local searchMeta = {}     -- itemID -> { t, neutral }

local function num(v) if type(v) == "number" and not ns.isSecret(v) then return v end end
-- SHORT time left: under 30 minutes (Enum.AuctionHouseTimeLeftBand.Short; commodities give seconds)
local SHORT_BAND = (Enum and Enum.AuctionHouseTimeLeftBand and Enum.AuctionHouseTimeLeftBand.Short) or 0
local SHORT_SECS = 30 * 60

local function summarise(itemID, listings)
  -- listings: { unit, qty, mine }
  A.listingsSeen = A.listingsSeen or {}
  A.listingsSeen[itemID] = listings                 -- the last search's listings (ns.bestPostPrice)
  local target = A.target and A.target.id == itemID and A.target.max or nil
  local lowest, under, cost, mineMin, otherMin, otherLong, shortN = nil, 0, 0, nil, nil, nil, 0
  for _, l in ipairs(listings) do
    if not lowest or l.unit < lowest then lowest = l.unit end
    if l.mine then mineMin = math.min(mineMin or l.unit, l.unit) else otherMin = math.min(otherMin or l.unit, l.unit) end
    -- posting v2: other sellers' auctions about to expire (SHORT time left) don't set your price
    if not l.mine then
      if not l.short then otherLong = math.min(otherLong or l.unit, l.unit) end
    end
    if target and l.unit <= target and not l.mine then under, cost = under + l.qty, cost + l.qty * l.unit end
  end
  for _, l in ipairs(listings) do        -- auctions about to expire that are cheaper than the rest
    if l.short and not l.mine and (not otherLong or l.unit < otherLong) then shortN = shortN + 1 end
  end
  local others = {}                       -- other sellers' units by price (the sniper's confirmed lot, GB-055)
  for _, l in ipairs(listings) do if not l.mine then others[#others + 1] = { unit = l.unit, qty = l.qty } end end
  local r = { id = itemID, lowest = lowest, target = target, under = under, cost = cost, count = #listings, t = ns.now(), others = others }
  A.results[itemID] = r
  -- "the last search hasn't answered yet" no longer holds once one answers: the live status shows (TAB-GAMEA-005)
  local lr = A.lastRefused
  if ns.sell and lr and lr.why == "search in flight" and ns.sell.message == lr.text then ns.sell.message = nil end
  local ls = A.lastSearch
  if ls and ls.id == itemID then
    local units = 0
    for _, l in ipairs(listings) do if not l.mine then units = units + l.qty end end
    ls.answered, ls.count, ls.units, ls.lowest, ls.under = true, #listings, units, lowest, under
  end
  local kind = D.currentKind()
  if otherMin then D.seen(itemID, otherMin, kind) end
  -- undercut state for this item from the search
  if mineMin then A.mine[itemID] = mineMin end
  A.others[itemID] = otherMin            -- nil when nobody else lists it now (an old undercut sold or expired)
  A.keptAt[itemID] = nil                 -- a search reading, not a kept price, stands behind it now
  A.othersLong[itemID] = otherLong or false   -- false: only auctions about to expire (or nobody)
  A.othersShort[itemID] = shortN
  if A.browseOnly then A.browseOnly[itemID] = nil end
  A.undercuts = computeUndercuts(A.mine, A.others)
  -- a search Gold Intel didn't start (Blizzard's window, or another addon such as Auctionator's cancel scan,
  -- which searches each item you have listed): a newly undercut auction of yours is announced, batched
  if mineMin and otherMin and otherMin < mineMin and not (ls and ls.id == itemID) and ns.noteOutsideUndercut then
    ns.noteOutsideUndercut(itemID, mineMin, otherMin)
  end
  local rows = {}
  for _, l in ipairs(listings) do
    rows[#rows + 1] = string.format("%d,%d,%d,0,,,", itemID, l.qty, math.floor(l.unit * l.qty + 0.5))
  end
  searchRows[itemID] = rows
  searchMeta[itemID] = { t = ns.now(), neutral = ns.scan.house and ns.scan.house.neutral or false }
  if A.quick and A.quick.waiting == itemID then A.quickAnswered() end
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
      local secs = num(info.timeLeftSeconds)
      local short = secs ~= nil and secs < SHORT_SECS
      -- GB-015 (C-24): a row may group several sellers at one price (quantity = all units, numOwnerItems =
      -- yours) or be one seller's. Either way your units are numOwnerItems and the rest are other sellers'
      -- (a tie at your price, or units you can buy). containsOwnerItem without a count: all taken as yours.
      local q, own = info.quantity, num(info.numOwnerItems) or 0
      if own <= 0 and info.containsOwnerItem == true then own = q end
      if own > q then own = q end
      if own > 0 then list[#list + 1] = { unit = info.unitPrice, qty = own, mine = true, short = short } end
      if q - own > 0 then list[#list + 1] = { unit = info.unitPrice, qty = q - own, mine = false, short = short } end
      if own > 0 and q - own > 0 then A.mixedRows = (A.mixedRows or 0) + 1 end    -- seen: the grouping kind (/gi diag)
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
      list[#list + 1] = { unit = info.buyoutAmount / qty, qty = qty, mine = info.containsOwnerItem == true,
                          short = num(info.timeLeft) == SHORT_BAND }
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
  ns.storeScan(sc)                     -- kept until the app imported it (Scanner.lua)
  wipe(searchRows); wipe(searchMeta)
  if ns.markDirty then ns.markDirty("searches", n) end
  return n
end
A.flushSearches = flushSearches

-- ── searching ──────────────────────────────────────────────────────────────
-- Ask for the item's listings so we can count what's under the target: ONE query per press
-- (Press.lua), and only when the AH's message throttle is ready. Gold Intel no longer drives
-- Blizzard's AH window (SetDisplayMode / StartSearch: a second query and a taint risk, GI-071); with
-- the "fill Blizzard's search box" option it only types the item's name there for you.
-- Returns true when the search went; false and a reason ("busy", "no press", "one per press") if not.
-- Only a search that went sets the buy target (GB-003): a refused one leaves the previous target, its
-- quantity and the refusal message as they were. want = how many to buy (nil: every unit under max).
local HOUSE_NAMES = { neutral = "Neutral", alliance = "Alliance", horde = "Horde", vendor = "a vendor" }
local SORTS = { { sortOrder = (Enum and Enum.AuctionHouseSortOrder and Enum.AuctionHouseSortOrder.Price) or 0, reverseSort = false } }

-- The item's search key. A cart line for an item this session never loaded still searches: the client is
-- asked to load the item (no AH request), and a plain key (what MakeItemKey makes for any item ID) stands in
-- when MakeItemKey gives nothing for it yet.
local function itemKeyFor(itemID)
  local CI = C_Item
  if CI and CI.IsItemDataCachedByID and CI.RequestLoadItemDataByID then
    local ok, cached = pcall(CI.IsItemDataCachedByID, itemID)
    if ok and cached == false then pcall(CI.RequestLoadItemDataByID, itemID); A.loadRequested = (A.loadRequested or 0) + 1 end
  end
  local okK, key = ns.safe(C_AuctionHouse.MakeItemKey, itemID)
  if okK and type(key) == "table" then return key end
  A.keyFallback = (A.keyFallback or 0) + 1                 -- /gi diag
  return { itemID = itemID, itemLevel = 0, itemSuffix = 0, battlePetSpeciesID = 0 }
end
A.itemKeyFor = itemKeyFor

-- The "Show it in Blizzard's AH window" option (on by default since 0.15.0; in-client check C-44, C-77):
-- Blizzard's AH window lists only searches it made itself. With the option on, a click asks Blizzard's
-- window to open the item (AuctionHouseFrame:SelectBrowseResult, its own browse-row click): Blizzard's
-- code then sends ITS search, and that is the press's ONE request instead of Gold Intel's
-- SendSearchQuery. The results reach Gold Intel through the same events either way. If the client
-- blocks it (ADDON_ACTION_BLOCKED / FORBIDDEN, or an error), the option turns itself off and says so.
local function blizzShowFn()
  local f = AuctionHouseFrame
  if not GoldIntelDB.settings.blizzShow then return nil end
  if ns.shell and ns.shell.inTab then return nil end      -- it would leave the Gold Intel tab: our own search instead
  if not (type(f) == "table" and type(f.SelectBrowseResult) == "function" and f.IsShown and f:IsShown()) then return nil end
  return function(key)
    -- Blizzard's buy page searches only when it opens: on an item's page already, asking for another item
    -- changes its title and search box but sends no search (2026-12-07 report: the window "stays on the last
    -- searched item" until you back out). So first go back to the browse list, as Blizzard's Back button does
    -- (no request), then open the item: the page opens again and makes its one search.
    A.bzBackToBrowse(f)
    f:SelectBrowseResult({ itemKey = key, minPrice = 0, totalQuantity = 0, containsOwnerItem = false })
  end
end
A.blizzShowFn = blizzShowFn

-- Blizzard's window back to its browse list when it shows an item's buy page; true when it went back
function A.bzBackToBrowse(f)
  local modes = AuctionHouseFrameDisplayMode
  if type(f) ~= "table" or type(f.SetDisplayMode) ~= "function" or type(modes) ~= "table" or modes.Buy == nil then return false end
  local cur
  if type(f.GetDisplayMode) == "function" then
    local ok, m = pcall(f.GetDisplayMode, f)
    if ok then cur = m end
  end
  if cur == nil then
    local function shown(x) return type(x) == "table" and type(x.IsShown) == "function" and x:IsShown() end
    if not (shown(f.CommoditiesBuyFrame) or shown(f.ItemBuyFrame)) then return false end
  elseif cur ~= modes.CommoditiesBuy and cur ~= modes.ItemBuy then
    return false
  end
  local ok = pcall(f.SetDisplayMode, f, modes.Buy)
  if ok then A.bzBacks = (A.bzBacks or 0) + 1 end
  return ok
end

local function sendSearch(itemID)
  local show = type(itemID) == "number" and blizzShowFn() or nil
  if show and ns.canRequest() then
    local ok, a, b = ns.ahRequest("SendSearchQuery", show, itemKeyFor(itemID))
    if ok then A.lastVia = "blizzard"; return true end
    if b == false then                             -- the call was made and failed (an error, or blocked)
      GoldIntelDB.settings.blizzShow = false       -- tainted or refused: back to Gold Intel's own search (stays off)
      ns.print("Blizzard's AH window refused to show the item (" .. tostring(a) .. "): \"Show it in Blizzard's AH window\" is now off. Click again.")
    end
    if ns.press.lastRefusal and ns.press.lastRefusal.what == "SendSearchQuery" then ns.press.lastRefusal.id = itemID end
    return false, a, b
  end
  A.lastVia = "addon"
  if not (C_AuctionHouse.MakeItemKey and C_AuctionHouse.SendSearchQuery) then
    ns.noteRefusal("SendSearchQuery", "not available on this client", itemID)
    return false, "not available on this client"
  end
  if type(itemID) ~= "number" then ns.noteRefusal("SendSearchQuery", "no item key", itemID); return false, "no item key" end
  -- refused (no press, one per press, busy, a search still on its way): ahRequest says why, nothing is spent
  local ok, a, b
  if not ns.canRequest() then ok, a, b = ns.ahRequest("SendSearchQuery")
  else ok, a, b = ns.ahRequest("SendSearchQuery", C_AuctionHouse.SendSearchQuery, itemKeyFor(itemID), SORTS, true) end
  if not ok and ns.press.lastRefusal and ns.press.lastRefusal.what == "SendSearchQuery" then ns.press.lastRefusal.id = itemID end
  -- a search went through: the client lets addons search after all, so Quick scan is offered again (GB-125)
  if ok and GoldIntelDB.settings.quickScanBlocked then GoldIntelDB.settings.quickScanBlocked = nil end
  return ok, a, b
end
A.sendSearch = sendSearch

local function fillSearchBox(name)
  if not GoldIntelDB.settings.blizzSearchText then return end
  local f = AuctionHouseFrame
  if type(f) == "table" and type(f.SearchBar) == "table" and type(f.SearchBar.SearchBox) == "table" then
    pcall(function() f.SearchBar.SearchBox:SetText(name) end)
  end
end

-- A refused search is said where you are looking: the action bar, one chat line and the clicked row
-- (A.lastRefused: its tooltip and a short flash, Shell.lua). /gi diag shows it too (Press.lua).
local function sayRefused(itemID, why)
  local text = ns.refusalText(why)
  A.lastRefused = { id = itemID, why = why, text = text, t = GetTime() }
  if ns.sell and why ~= "blocked by the client" then ns.sell.message = text end
  if why == "not available on this client" then
    ns.print("Search the AH for: " .. ns.itemName(itemID))
  else
    ns.print(ns.itemName(itemID) .. ": not searched. " .. text)
  end
end

A.refuse = function(itemID, why) ns.noteRefusal("SendSearchQuery", why, itemID); sayRefused(itemID, why); ns.emit("AHPANEL") end
-- a cart line bought at another house: not searched here (no AH request); says where to buy it
function A.refuseElsewhere(itemID, house)
  local name = HOUSE_NAMES[house] or tostring(house)
  local hereName = HOUSE_NAMES[D.currentKind()] or D.currentKind()
  local text = "Bought at the " .. name .. " AH, not here (" .. hereName .. "): not searched. Go to the " .. name .. " Auction House."
  ns.noteRefusal("SendSearchQuery", "other house (" .. name .. ")", itemID)
  A.lastRefused = { id = itemID, why = "other house", text = text, t = GetTime() }
  if ns.sell then ns.sell.message = text end
  ns.print(ns.itemName(itemID) .. ": " .. text)
  ns.emit("AHPANEL")
  return false, "other house"
end

function A.search(itemID, maxPrice, want, sx, cartKey)
  -- the "type it into Blizzard's search box" option: on every click, sent or not (it is no AH request)
  if itemID then fillSearchBox(ns.itemName(itemID)) end
  local ok, why = sendSearch(itemID)
  if not ok then
    sayRefused(itemID, why)
    ns.emit("AHPANEL")
    return false, why
  end
  A.lastRefused = nil
  -- sx: buy only that suffix (a variant cart line); cart/k: from a cart row (Blizzard's window follows it, A.bz)
  A.target = { id = itemID, max = maxPrice, want = want, sx = sx, cart = cartKey ~= nil, k = type(cartKey) == "string" and cartKey or nil }
  A.noteSearchSent(itemID, maxPrice)
  ns.emit("AHPANEL")
  return true
end

-- ── what the last search did, where you are looking ────────────────────────
-- Blizzard's AH window doesn't show the results of a search an addon sends (it lists only its own), so a
-- click looked like nothing happened (the 2026-11-29 report). The clicked row says it instead:
-- "searching…", then "N listed · cheapest X" (and how many are under the line's limit), or "no answer"
-- when the AH sent nothing back in ANSWER_WAIT s; the action bar's status and Buy use the same result.
-- /gi diag prints it. (Gold Intel still doesn't drive Blizzard's window by default: GI-071, README.)
local ANSWER_WAIT = 6
A.ANSWER_WAIT = ANSWER_WAIT
function A.noteSearchSent(itemID, maxPrice)
  local seq = ((A.lastSearch and A.lastSearch.seq) or 0) + 1
  A.lastSearch = { id = itemID, max = maxPrice, t = GetTime(), at = ns.now(), seq = seq, house = D.currentKind(), via = A.lastVia }
  -- the row turns from "searching…" to "no answer" by itself (a redraw only: no request)
  if C_Timer and C_Timer.After then
    C_Timer.After(ANSWER_WAIT + 0.1, function() if A.lastSearch and A.lastSearch.seq == seq then ns.emit("AHPANEL") end end)
  end
end
-- state of the last search for an item: nil (not the last one), "searching", "none" (no answer), "done"
function A.searchState(itemID)
  local ls = A.lastSearch
  if not ls or ls.id ~= itemID then return nil end
  if ls.answered then return "done", ls end
  if GetTime() - ls.t >= ANSWER_WAIT then return "none", ls end
  return "searching", ls
end
-- units you just bought are no longer "under limit" on the row's badge (TAB-GAMEA-006)
function A.noteBoughtUnits(itemID, qty)
  local ls = A.lastSearch
  if ls and ls.id == itemID and ls.under then ls.under = math.max(0, ls.under - (qty or 0)) end
end
-- the short text a row shows for its last search (nil: none, or over 10 minutes old)
function A.searchBadge(itemID)
  local st, ls = A.searchState(itemID)
  if not st or ns.now() - (ls.at or 0) > 600 then return nil end
  if ls.house and ls.house ~= D.currentKind() then return nil end      -- another house's search (TAB-GAMEA-006)
  local C = ns.ui.C
  if st == "searching" then return ns.ui.hex(C.info) .. "searching…|r" end
  if st == "none" then return ns.ui.hex(C.warn) .. "no answer from the AH|r" end
  if (ls.count or 0) == 0 then return ns.ui.hex(C.warn) .. "none listed|r" end
  local t = ls.count .. " listed · cheapest " .. ns.money(ls.lowest)
  if ls.max then t = t .. " · " .. ns.ui.hex((ls.under or 0) > 0 and C.good or C.warn) .. (ls.under or 0) .. " under limit|r" end
  return t
end
function A.searchDiagLine()
  local ls = A.lastSearch
  if not ls then return "last search: none this session" end
  local st = A.searchState(ls.id)
  local res = st == "done" and string.format("answered: %d listing row(s), %d unit(s) under the limit, cheapest %s",
      ls.count or 0, ls.under or 0, ls.lowest and tostring(ls.lowest) .. "c" or "-")
    or st == "none" and "no answer (no search results event)" or "waiting for the answer"
  return string.format("last search: %s (item %d) at %s, %.1f s ago, via %s; %s", ns.itemName(ls.id), ls.id, tostring(ls.house),
    GetTime() - ls.t, ls.via == "blizzard" and "Blizzard's AH window" or "SendSearchQuery", res)
end

-- ── quick scan ─────────────────────────────────────────────────────────────
local function addUnique(list, seen, id) if id and not seen[id] then seen[id] = true; list[#list + 1] = id end end

-- ── cart (app → Neutral ⇄ Faction → Add to cart → Send to game) ──────────────
-- GoldIntelData.cart = { { k, id, q, max, at = house to buy at, to = house to sell at, s = sell price } }
-- What you've bought of each entry is counted here (GoldIntelDB.cartBought[k]) and goes back to the app.
local HOUSE = { neutral = "Neutral", alliance = "Alliance", horde = "Horde", vendor = "a vendor" }
local CART_GROUPS = { cross = "Neutral <-> Faction", flip = "Resale flip", swing = "Swing trade", event = "Content event",
                      craft = "Crafting materials", shuffle = "Shuffle", vendor = "AH -> vendor", vendor_ah = "Vendor -> AH",
                      disenchant = "To disenchant", item = "Picked by hand", upgrade = "Gear upgrade" }
local CART_ORDER = { "cross", "flip", "swing", "event", "craft", "shuffle", "disenchant", "vendor", "vendor_ah", "item", "upgrade" }
-- the app's cart plus items added in game (right-click > Add to cart) that the app hasn't sent back yet
-- GoldIntelData.cartDone: keys of in-game additions the app deleted or refused (cart full): dropped here (GI-068)
local function cartDone()
  local done = {}
  for _, k in ipairs(D.ok() and type(GoldIntelData.cartDone) == "table" and GoldIntelData.cartDone or {}) do done[k] = true end
  return done
end
-- GoldIntelDB.cartGone = { [key] = when }: lines removed in game (Clear cart, Remove from cart). The app's
-- data file is read-only here, so its lines are hidden by key; the save tells the app, whose importer
-- removes exactly these keys from its cart (companion/importer.py) and lists them in cartDone, and then
-- the key is forgotten here (PLAYER_LOGIN).
local function cartGone()
  local g = GoldIntelDB.cartGone
  return type(g) == "table" and g or nil
end
-- An app line changed in game (TAB-PAR-004/005) is a cartAdd entry with the line's own key and e = true:
-- it shows the line with the game's quantity and limit, and the importer takes it as an edit of that line.
local function cartList()
  local list = D.ok() and type(GoldIntelData.cart) == "table" and GoldIntelData.cart or {}
  local adds = GoldIntelDB.cartAdd
  local gone = cartGone()
  if (not adds or #adds == 0) and not (gone and next(gone)) then return list end
  local edits = {}
  for _, a in ipairs(adds or {}) do if type(a) == "table" and a.e == true and type(a.k) == "string" then edits[a.k] = a end end
  local seen, out = cartDone(), {}
  for _, c in ipairs(list) do
    seen[c.k] = true
    if not (gone and gone[c.k]) then
      local e = edits[c.k]
      if e then
        local x = {}
        for f, v in pairs(c) do x[f] = v end
        x.q, x.max = e.q, e.max
        c = x
      end
      out[#out + 1] = c
    end
  end
  for _, c in ipairs(adds or {}) do if not seen[c.k] and not (gone and gone[c.k]) then out[#out + 1] = c end end
  return out
end
ns.cartList = cartList
-- the cart's line for this item at this house (any source: the app's file or added here), or nil. v: the
-- variant of an app line (TAB-APPB-008); lines added in game are the plain item (v nil).
function ns.cartLineFor(id, at, v)
  at = at or D.currentKind()
  for _, c in ipairs(cartList()) do
    if c.id == id and c.at == at and c.v == v then return c end
  end
end
-- add to the cart in game; it goes to the app with your next save. at: the house to buy at (default here).
-- An item already in the cart for that house changes that line (the app's line too: GB-025 for every line,
-- TAB-PAR-004/005, TAB-GAMEA-007) and says so (TAB-GAMEB-012); a new line is added otherwise.
-- group: what the line is for (CART_GROUPS key, default "item" = Picked by hand); sell: the planned sell price;
-- to: where it is sold (a house kind, or "vendor"; a cross line needs the other house)
function ns.cartAddLocal(id, qty, max, at, group, sell, to)
  GoldIntelDB.cartAdd = GoldIntelDB.cartAdd or {}
  local here = D.currentKind()
  at = at or here
  local where = at ~= here and (" (buy at the " .. (HOUSE[at] or tostring(at)) .. " house)") or ""
  qty = math.max(1, qty or 1)
  local have = ns.cartLineFor(id, at)
  if have then
    local was, wasMax = have.q, have.max
    local c
    for _, a in ipairs(GoldIntelDB.cartAdd) do if type(a) == "table" and a.k == have.k then c = a end end
    if not c then                       -- the app's line: an edit by its key
      c = { k = have.k, id = id, at = at, to = have.to or "", e = true }
      table.insert(GoldIntelDB.cartAdd, c)
    end
    c.q, c.max, c.t = qty, max, ns.now()
    if was ~= qty or wasMax ~= max then
      ns.print(string.format("Cart: %s is now %dx up to %s each (was %dx up to %s)%s. It goes to the app with your next save.",
        ns.itemName(id), qty, ns.money(max), tonumber(was) or 0, ns.money(tonumber(wasMax) or 0), where))
    else
      ns.print(string.format("%s is already in your cart: %dx up to %s each%s.", ns.itemName(id), qty, ns.money(max), where))
    end
    if ns.markDirty then pcall(ns.markDirty, "cart") end
    ns.emit("AHPANEL")
    return c
  end
  local k = "g" .. tostring(ns.now()) .. tostring(id)
  if cartGone() and cartGone()[k] then k = k .. "b" end     -- removed and added again within a second
  local g = (type(group) == "string" and CART_GROUPS[group]) and group or "item"
  local c = { k = k, id = id, q = qty, max = max, at = at, to = (g ~= "item" and type(to) == "string") and to or "",
              g = g, w = g == "item" and "added in game" or (CART_GROUPS[g] .. ", added in game"),
              s = (type(sell) == "number" and sell > 0) and math.floor(sell) or nil }
  table.insert(GoldIntelDB.cartAdd, c)
  if ns.markDirty then pcall(ns.markDirty, "cart") end     -- unsaved until the next save (TAB-GAMEB-002)
  ns.print(string.format("Added %dx %s to your cart%s (up to %s each%s). It goes to the app with your next save.", c.q, ns.itemName(id), where, ns.money(max),
    g ~= "item" and (", " .. string.lower(CART_GROUPS[g])) or ""))
  ns.emit("AHPANEL")
  return c
end
local function boughtOf(k)
  GoldIntelDB.cartBought = GoldIntelDB.cartBought or {}
  return GoldIntelDB.cartBought[k] or 0
end
function ns.cartLeft(c) return math.max(0, (c.q or 0) - boughtOf(c.k)) end

-- Remove cart lines in game, by key: a line added here goes from cartAdd; every key (the app's lines too)
-- is remembered in cartGone, so it stays hidden after /reload and the app removes it on the next save.
-- Returns how many lines went.
function ns.cartRemove(keys)
  local want = {}
  for _, k in ipairs(type(keys) == "table" and keys or {}) do
    if type(k) == "string" and k ~= "" and not ns.isSecret(k) then want[k] = true end
  end
  local n = 0
  for _, c in ipairs(cartList()) do if want[c.k] then n = n + 1 end end
  if n == 0 then return 0 end
  if type(GoldIntelDB.cartGone) ~= "table" then GoldIntelDB.cartGone = {} end
  local now = ns.now()
  for k in pairs(want) do GoldIntelDB.cartGone[k] = GoldIntelDB.cartGone[k] or now end
  local adds = GoldIntelDB.cartAdd
  if type(adds) == "table" then
    for i = #adds, 1, -1 do if type(adds[i]) == "table" and want[adds[i].k] then table.remove(adds, i) end end
  end
  if ns.markDirty then pcall(ns.markDirty, "cart") end
  ns.emit("AHPANEL")
  return n
end

-- what Clear cart would remove: lines, and the gold still to spend on them (each line's limit x what's left)
function ns.cartSummary()
  local n, gold, keys = 0, 0, {}
  for _, c in ipairs(cartList()) do
    n = n + 1
    keys[#keys + 1] = c.k
    gold = gold + (tonumber(c.max) or 0) * ns.cartLeft(c)
  end
  return n, gold, keys
end

function ns.cartClear()
  local _, _, keys = ns.cartSummary()
  local n = ns.cartRemove(keys)
  if n > 0 then
    ns.print(string.format("Cart cleared: %d line%s removed here. The app's cart loses them with your next save.", n, n == 1 and "" or "s"))
  end
  return n
end

-- Clear cart asks first (our own confirm window, Core.lua ns.confirm): how many lines, how much gold
function ns.cartClearAsk()
  local n, gold = ns.cartSummary()
  if n == 0 then ns.print("Your cart is already empty."); return false end
  local text = string.format("Clear your cart? %d line%s, up to %s still to spend.", n, n == 1 and "" or "s", ns.money(gold))
  local note = "Removed here now; the app's cart loses the same lines with your next save. Lines added in the app since stay."
  if ns.confirm then
    ns.confirm(text, note, "Clear cart", function() ns.cartClear() end)
  else
    ns.cartClear()
  end
  return true
end
function ns.cartHere(here)
  local out = {}
  for _, c in ipairs(cartList()) do if c.at == (here or D.currentKind()) then out[#out + 1] = c end end
  return out
end
-- a purchase of `qty` of `id` here fills this house's cart entries for it in order. sx: the random suffix of
-- what was bought, when the listing's link told it: a line for another suffix isn't filled (TAB-APPB-008);
-- that suffix's own line first, then lines for the item without a variant
function ns.cartNoteBought(id, qty, sx)
  local left = qty or 0
  local lines, plain = {}, {}
  for _, c in ipairs(ns.cartHere()) do
    if c.id == id then
      if sx and c.sx == sx then lines[#lines + 1] = c
      elseif not (sx and c.sx) then plain[#plain + 1] = c end
    end
  end
  for _, c in ipairs(plain) do lines[#lines + 1] = c end
  for _, c in ipairs(lines) do
    if left <= 0 then break end
    local take = math.min(left, ns.cartLeft(c))
    if take > 0 then
      GoldIntelDB.cartBought[c.k] = boughtOf(c.k) + take
      left = left - take
    end
  end
  -- the Auctionator shopping list made from the cart follows: its line for this item is lowered or taken off
  if ns.atrCart and ns.atrCart.noteBought then pcall(ns.atrCart.noteBought, id) end
end
-- Units of an item bought on "To disenchant" cart lines that this character hasn't disenchanted yet (its
-- Disenchant Tracker records of that item): the Sell tab holds them back, tooltips and the cart say so.
function ns.deReserved(id)
  local bought = 0
  for _, c in ipairs(cartList()) do
    if c.id == id and c.g == "disenchant" then bought = bought + boughtOf(c.k) end
  end
  if bought <= 0 then return 0 end
  local done = 0
  local ch = ns.char and ns.char()
  for _, r in ipairs(type(ch) == "table" and type(ch.disenchants) == "table" and ch.disenchants or {}) do
    if type(r) == "table" and r.id == id then done = done + 1 end
  end
  return math.max(0, bought - done)
end
-- the purpose of an item's cart line here (the first line's group label), or nil
function ns.cartPurpose(id)
  for _, c in ipairs(cartList()) do
    if c.id == id and CART_GROUPS[c.g] then return c.g, CART_GROUPS[c.g] end
  end
end
ns.CART_GROUPS = CART_GROUPS

ns.on("PLAYER_LOGIN", function()
  -- in-game additions the app now sends back are the app's again
  if GoldIntelDB.cartAdd and D.ok() and (type(GoldIntelData.cart) == "table" or type(GoldIntelData.cartDone) == "table") then
    local inApp = cartDone()                -- and the ones the app deleted or refused
    local fileLine = {}
    for _, c in ipairs(type(GoldIntelData.cart) == "table" and GoldIntelData.cart or {}) do inApp[c.k] = true; fileLine[c.k] = c end
    for i = #GoldIntelDB.cartAdd, 1, -1 do
      local a = GoldIntelDB.cartAdd[i]
      local f = type(a) == "table" and fileLine[a.k]
      -- an edit of an app line (e): kept until the app's file has the game's quantity and limit (or the
      -- app removed the line), so an edit the app hasn't imported yet isn't lost at /reload
      local keep = type(a) == "table" and a.e == true and f and not (f.q == a.q and f.max == a.max)
      if type(a) == "table" and inApp[a.k] and not keep then table.remove(GoldIntelDB.cartAdd, i) end
    end
  end
  -- lines removed in game: forgotten once the app says it removed them too (cartDone), or after 60 days
  local gone = cartGone()
  if gone and D.ok() then
    local done = cartDone()
    local now = ns.now()
    for k, t in pairs(gone) do
      if done[k] or type(k) ~= "string" or type(t) ~= "number" or now - t > 60 * 86400 then gone[k] = nil end
    end
  end
  -- GB-006: without a usable data file (missing, the placeholder, a newer format) the app's cart lines
  -- are unknown, not gone: keep every counter (they are the game's only record of what it bought)
  if not D.ok() then return end
  -- a reset saved-data (no cartBought at all) still takes the app's counts from the cart rows (GB-006)
  if type(GoldIntelDB.cartBought) ~= "table" then GoldIntelDB.cartBought = {} end
  local live = {}
  for _, c in ipairs(cartList()) do
    live[c.k] = true
    -- reconcile with the app's own count when the file carries one: the larger is what was bought
    local b = type(c.bought) == "number" and not ns.isSecret(c.bought) and c.bought or nil
    if b and b > boughtOf(c.k) then GoldIntelDB.cartBought[c.k] = math.floor(b) end
  end
  for k in pairs(GoldIntelDB.cartBought) do if not live[k] then GoldIntelDB.cartBought[k] = nil end end
end)

function A.quickList()
  local list, seen = {}, {}
  local here = D.currentKind()
  local m = D.market(here)
  local home = D.market(D.playerKind())
  for _, id in ipairs(m and m.watch or {}) do addUnique(list, seen, id) end
  for _, c in ipairs(ns.cartHere(here)) do if ns.cartLeft(c) > 0 then addUnique(list, seen, c.id) end end
  -- this house's shopping list (the app writes one per house; TAB-GAMEA-001)
  for _, s in ipairs(m and m.shopping or {}) do if s.src == "AH" then addUnique(list, seen, s.id) end end
  ns.pruneKept()
  for _, u in ipairs(A.undercuts) do addUnique(list, seen, u.id) end
  for _, d in ipairs(m and m.deals or {}) do addUnique(list, seen, d.id) end
  for _, c in ipairs(home and home.cross or {}) do
    if (here == "neutral") == (c.from == "n") then addUnique(list, seen, c.id) end   -- items you'd buy here
  end
  while #list > 40 do table.remove(list) end
  return list
end

local QUICK_WAIT = 4           -- seconds to wait for an answer before the next press moves on

-- Quick scan: each press searches the next item on the list (no timers, no chaining). The last
-- answer (or a press after the last item) saves the searches as one partial scan.
local function quickFinish()
  local q = A.quick
  if not q then return end
  if q.timer then q.timer:Cancel() end
  local n = flushSearches()
  A.quick = nil
  ns.print(string.format("Quick scan done: %d item(s) checked%s.", n, (q.missed or 0) > 0 and string.format(", %d without an answer", q.missed) or ""))
  ns.emit("AHPANEL")
  if n > 0 then ns.offerSave(string.format("Quick scan: %d items checked.", n)) end
end

function A.quickAnswered()
  local q = A.quick
  if not q then return end
  q.waiting = nil
  if q.timer then q.timer:Cancel(); q.timer = nil end
  if q.i >= #q.items then quickFinish() end
end

function A.quickNext()
  local q = A.quick
  if not q then return A.quickStart() end
  if not ns.scan.ahOpen then A.quickStop("Auction House closed"); return end
  if q.i >= #q.items then return quickFinish() end
  local id = q.items[q.i + 1]
  local ok, why = sendSearch(id)
  if not ok then
    if ns.sell then ns.sell.message = ns.refusalText(why) end
    ns.emit("AHPANEL")
    return false
  end
  if q.waiting then q.missed = (q.missed or 0) + 1 end    -- the previous one never answered
  if q.timer then q.timer:Cancel() end
  q.i, q.waiting = q.i + 1, id
  if ns.sell then ns.sell.message = nil end
  -- no answer in time: count it as missed (the next press goes on; nothing is sent from here)
  q.timer = C_Timer.NewTimer(QUICK_WAIT, function()
    if A.quick == q and q.waiting == id then
      q.waiting, q.timer, q.missed = nil, nil, (q.missed or 0) + 1
      if q.i >= #q.items then quickFinish() else ns.emit("AHPANEL") end
    end
  end)
  ns.emit("AHPANEL")
  return true
end

function A.quickStart()
  if A.quick then return A.quickNext() end
  -- the client refused the addon's searches before (remembered): don't offer the same failure again (GB-125).
  -- A row's own search that goes through clears it.
  if GoldIntelDB.settings.quickScanBlocked then
    local msg = "Quick scan is off: this client blocked Gold Intel's searches last time. Click a row to try one search."
    if ns.sell then ns.sell.message = msg end
    ns.print(msg)
    ns.emit("AHPANEL")
    return
  end
  local items = A.quickList()
  if #items == 0 then ns.print("Nothing to quick-scan yet: add items to your watchlist or shopping list in the app."); return end
  A.quick = { items = items, i = 0, missed = 0 }
  if not A.quickNext() and A.quick and A.quick.i == 0 then A.quick = nil end
end

function A.quickStop(why)
  if not A.quick then return end
  if A.quick.timer then A.quick.timer:Cancel() end
  A.quick = nil
  local n = flushSearches()
  ns.print("Quick scan stopped" .. (why and (": " .. why) or "") .. (n > 0 and string.format(" (%d item(s) kept).", n) or "."))
  ns.emit("AHPANEL")
end

-- The client refused an addon search even on a press (ADDON_ACTION_FORBIDDEN or _BLOCKED): stop the
-- quick scan cleanly and say so (Blizzard's own search still works).
ns.listen("ACTION_BLOCKED", function(fn)
  if not tostring(fn):find("Search") then return end
  if A.quick then
    A.quickStop("this client doesn't let addons search the AH. Use Blizzard's search instead.")
    GoldIntelDB.settings.quickScanBlocked = true
  end
  if ns.sell then ns.sell.message = "The client blocked Gold Intel's search (" .. tostring(fn) .. "). See /gi diag." end
end)

ns.on("AUCTION_HOUSE_CLOSED", function()
  if A.quick then A.quickStop("Auction House closed") end
  flushSearches()
end)

-- ── posting helper ─────────────────────────────────────────────────────────
-- The price to post at for the most gold per day (the app's market/selling.best_post_price, same rule): buyers
-- take the cheapest first, so the other sellers' units below your price go first, then yours, at a quarter of
-- the item's sales (the low end of the app's range when the file has it). Candidates: 1c under each other
-- seller's price, and the usual price. Within 7 days to sell; the most gold per day wins, ties to the higher
-- price. Needs a search this visit (the listings) and the app's sales estimate; else nil.
function ns.bestPostPrice(itemID, units, kind)
  kind = kind or D.currentKind()
  local e = D.item(itemID, kind) or {}
  local rate = e.lo or e.dpd
  local ls = A.listingsSeen and A.listingsSeen[itemID]
  if not rate or rate <= 0 or type(ls) ~= "table" then return nil end
  units = math.max(1, units or 1)
  local others = {}
  for _, l in ipairs(ls) do if not l.mine and l.unit and l.unit > 0 then others[#others + 1] = l end end
  local cands, seen = {}, {}
  for _, l in ipairs(others) do
    local p = math.floor(l.unit) - 1
    if p > 0 and not seen[p] then seen[p] = true; cands[#cands + 1] = p end
  end
  local usual = e.med or e.mv
  if usual and not seen[usual] then cands[#cands + 1] = usual end
  local cut, mine = D.cutRate(kind), rate * 0.25
  local best
  for _, p in ipairs(cands) do
    local ahead = 0
    for _, l in ipairs(others) do if l.unit < p then ahead = ahead + l.qty end end
    local days = (ahead + units) / mine
    if days <= 7 then
      local perDay = p * (1 - cut) * units / math.max(days, 0.25)
      if not best or perDay > best.perDay or (perDay == best.perDay and p > best.price) then
        best = { price = p, days = days, ahead = ahead, perDay = perDay }
      end
    end
  end
  return best
end

-- Suggested price for one unit at the current house: { price, why, warn }
function ns.postPrice(itemID, kind)
  kind = kind or D.currentKind()
  local e = D.item(itemID, kind) or {}
  -- the cheapest other seller this visit, as the Sell page and Post next use it (TAB-GAMEA-002: the app's older
  -- lowest listing was matched even after a fresh search found nobody else). Only your own reading of the last 15
  -- minutes counts: a price kept from Auctionator's scan may be your own auction. Without one: the last known lowest
  -- listing (the app's, or an older search of yours), said so
  local lowest, age = ns.postLowest(itemID)
  local note = "\nThe app's lowest listing: not searched this visit (Post next searches it first)"
  if age and age > checkAge() then
    lowest, age = nil, nil
    note = "\nLast known lowest listing: not checked in the last 15 minutes (Post next searches it first)"
  elseif A.keptAt[itemID] then lowest, age = nil, nil end
  local fromApp = false
  if lowest == nil and age == nil and e.min then lowest, fromApp = e.min, true end
  local sp = ns.sellPrice(itemID, lowest)
  local out
  if sp.action == "post" then
    out = { price = sp.price, why = sp.why .. (lowest and (" (" .. ns.money(lowest) .. ")") or "")
              .. (fromApp and note or "") }
  else
    -- the usual price as the app's posting rules define it (posting.py: the median, else the market value)
    local usual = e.med or e.mv
    if not usual then return nil end
    local cat = GoldIntelDB.items[itemID]
    out = { price = math.max(usual, (cat and cat.sell or 0) + 1),
            why = "the cheapest listing is far below the usual price; posting at the " .. (e.med and string.lower(D.medianLabel(e)) or "market value") .. " level",
            warn = "Your rules say hold: consider waiting until the cheap listings sell." }
  end
  if ns.ignoredShort(itemID) then
    out.why = out.why .. string.format("\nIgnored %d cheaper auction(s) about to expire (under 30 min left)", A.othersShort[itemID] or 0)
  end
  local held = (C_Item and C_Item.GetItemCount) and (select(2, pcall(C_Item.GetItemCount, itemID)) or 1) or 1
  local bp = ns.bestPostPrice(itemID, type(held) == "number" and held or 1, kind)
  if bp and math.abs(bp.price - out.price) >= 1 then
    out.best = bp
    out.why = out.why .. string.format("\nMost gold per day: %s each (sells in ~%.1f days, %d listed below)", ns.money(bp.price), bp.days, bp.ahead)
  end
  if e.dpd then
    -- sizing on the low end of the app's 80% range when the file has it (TRU-009), else a quarter of the estimate
    local size = e.lo and math.max(1, math.floor(e.lo * 2 + 0.5)) or math.max(1, math.floor(e.dpd * 2 * 0.25 + 0.5))
    out.why = out.why .. string.format("\nSells about %s a day here (estimate%s)%s",
      e.dpd >= 10 and tostring(math.floor(e.dpd + 0.5)) or tostring(e.dpd), e.dt and (", trust " .. e.dt) or "",
      e.dpd < 1 and ": post a few at a time" or string.format(": up to ~%d covers 2 days", size))
  end
  local r = D.resale(e, kind)
  if r and r.trust and r.vd == "no" and r.why ~= "" then
    out.warn = (out.warn and (out.warn .. " ") or "") .. "Market: " .. r.why .. "."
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
    -- placed beside the AH (or under the docked window) each time: resizable and scalable, never moved
    helper = ui.window("GoldIntelPostHelper", AuctionHouseFrame or UIParent, 340, 96, "Suggested price",
      { movable = false, escape = false, win = { label = "Suggested price (AH)", minW = 260, minH = 90, maxW = 640, maxH = 240,
                                                  anchored = function() return true end } })
    helper.price = ui.text(helper.body, "large", ui.C.text)
    helper.price:SetPoint("TOPLEFT", 0, 0)
    helper.text = ui.text(helper.body, "small", ui.C.muted)
    helper.text:SetPoint("TOPLEFT", 0, -22)
    helper.text:SetPoint("BOTTOMRIGHT", -84, 0)
    helper.text:SetJustifyV("TOP")
    helper.use = ui.button(helper.body, "Use price", 76, 26, "primary")
    helper.use:SetPoint("RIGHT", 0, 4)
  end
  local s = itemID and ns.postPrice(itemID)
  if not s then helper:Hide(); return end
  helper:ClearAllPoints()
  -- beside the AH's bottom-right corner, unless the docked Gold Intel window is there: then under it,
  -- so it never covers the window's action bar (Post next) (GI-038; geometry UNVERIFIED, check C-09)
  local win = _G.GoldIntelFrame
  if win and win.IsShown and win:IsShown() and ns.shell and ns.shell.docked == "right" then
    helper:SetPoint("TOPLEFT", win, "BOTTOMLEFT", 0, -4)
  elseif AuctionHouseFrame then helper:SetPoint("BOTTOMLEFT", AuctionHouseFrame, "BOTTOMRIGHT", 4, 0) else helper:SetPoint("CENTER") end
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

-- ── the lists (shown by the Gold Intel window's Buy, Cart, Sell, My auctions and Snipe pages) ──

-- A row's trust note (deals, flips, cart, shopping): why it's marked "~", or nil when it's solid.
function ns.rowTrustNote(t, provisional)
  if not t then
    return provisional and "Provisional: under 7 days of price history. Check the price before buying." or nil
  end
  local why = D.why(t.flags, t.listings)
  if t.flags and t.flags.over_max then why = (why ~= "" and (why .. ", ") or "") .. "the cheapest now costs more than your max" end
  if t.vd == "ok" and why == "" then return nil end
  local head = t.vd == "no" and "Don't trust this price: " or "Check the price before buying: "
  return head .. (why ~= "" and why or "low confidence") .. string.format(" (confidence %d%%, %s).",
    math.floor((t.conf or 0) * 100 + 0.5), ns.ago(t.age))
end

-- ── the Cart page's lines, by house (the "data not sent to the cart" report, 2026-11-29) ──────────────
-- Every line of the app's cart is shown, never filtered out silently: the house you stand at first, with
-- its lines by group (what to buy now); then each other house under its own heading ("Buy at the Alliance
-- AH: 25 lines, up to 1,234g · you're at Neutral"), then vendor reminders. The "To buy here" chip hides
-- the other houses' rows, but their headings stay (and say so). A line at another house isn't searched
-- here (the price here isn't the one it was planned on): its click says where to buy it. A faction house
-- your character can't use (a Horde character, an Alliance line) is said in its heading.
local HOUSE_ORDER = { "neutral", "alliance", "horde" }

local function hereOnly()
  local u = GoldIntelDB.settings.ui
  local f = type(u) == "table" and type(u.filters) == "table" and u.filters.Shopping
  return type(f) == "table" and f.here and true or false
end
A.cartHereOnly = hereOnly

-- what the line asks the game to buy: q (the capital split's quantity when the app sent one) of q0
local function splitOf(c)
  local q0 = type(c.q0) == "number" and c.q0 > (c.q or 0) and c.q0 or nil
  return q0
end

local function cartRows(out, here, fit)
  local C = ns.ui.C
  local atAH = ns.scan.ahOpen and true or false
  local me = D.playerKind()
  local byHouse, order, seenHouse = {}, {}, {}
  local function addHouse(h) if not seenHouse[h] then seenHouse[h] = true; order[#order + 1] = h end end
  addHouse(here)
  for _, h in ipairs(HOUSE_ORDER) do addHouse(h) end
  local list = cartList()
  for _, c in ipairs(list) do
    local h = type(c.at) == "string" and c.at ~= "" and c.at or "?"
    if h ~= "vendor" then addHouse(h) end
    byHouse[h] = byHouse[h] or {}
    table.insert(byHouse[h], c)
  end
  addHouse("vendor")
  if #list == 0 then return end
  local nHere = #(byHouse[here] or {})
  local others = #list - nHere - #(byHouse.vendor or {})
  local hereName = HOUSE[here] or here
  local hidden = hereOnly()
  local function cost(lines)
    local t = 0
    for _, c in ipairs(lines) do t = t + (c.max or 0) * ns.cartLeft(c) end
    return t
  end
  if nHere == 0 and others > 0 then
    local where = {}
    for _, h in ipairs(order) do
      if h ~= here and h ~= "vendor" and byHouse[h] then where[#where + 1] = #byHouse[h] .. " at the " .. (HOUSE[h] or h) .. " AH" end
    end
    out[#out + 1] = { pin = true, color = C.warn,
      left = "Nothing in your cart to buy " .. (atAH and ("here at the " .. hereName .. " AH") or ("at your " .. hereName .. " AH")),
      right = table.concat(where, ", "),
      note = "Your cart's lines are bought at another house (listed below, by house): go to that Auction House"
        .. " with a character of its faction (Neutral: any). In the app, Buy at → sell on the Cart page says where each line is bought." }
  end
  for _, h in ipairs(order) do
    local lines = byHouse[h]
    if lines and #lines > 0 then
      local name = HOUSE[h] or h
      if h == here then
        if others > 0 or byHouse.vendor then
          out[#out + 1] = { pin = true, color = C.text,
            left = (atAH and "Buy here: " or "Your house: ") .. name .. " AH",
            right = #lines .. " line" .. (#lines == 1 and "" or "s") .. " · up to " .. ns.money(cost(lines)),
            note = "The cart's lines bought at the " .. name .. " Auction House. Click a row to search it, then Buy." }
        end
        local byGroup = {}
        for _, c in ipairs(lines) do
          local g = CART_GROUPS[c.g] and c.g or "cross"
          byGroup[g] = byGroup[g] or { now = {}, rest = {} }
          local left = ns.cartLeft(c)
          -- a line for one variant of the item (random-suffix gear, TAB-APPB-008)
          local iname = ns.itemName(c.id) .. (type(c.v) == "string" and c.v ~= "" and " (one variant)" or "")
          local why = c.w and c.w ~= "" and (" · " .. c.w) or ""
          local label = CART_GROUPS[g]
          local q0 = splitOf(c)
          local split = q0 and (" (capital split: " .. (c.q or 0) .. " of " .. q0 .. ")") or ""
          if left == 0 then
            local none = q0 and boughtOf(c.k) == 0
            table.insert(byGroup[g].rest, { id = c.id, k = c.k, left = (none and ("0 of " .. q0) or c.q) .. "x " .. iname,
              color = none and C.muted or C.good, right = none and "not in the capital split" or "bought",
              note = label .. (none and (": the app's Fit to my capital gave this line 0 of " .. q0 .. why .. ". Send to game with it off for the full quantity.")
                or (": all " .. c.q .. " bought" .. split .. why .. ".")) })
          else
            local t = D.rowTrust(c, here)
            local badge = t and ns.trustBadge(t) or ""
            local right = "<= " .. ns.money(c.max)
            if g == "cross" then right = right .. " -> " .. (HOUSE[c.to] or c.to)
            elseif g == "vendor" then right = right .. ", vendor " .. ns.money(c.s or 0)
            elseif (c.s or 0) > 0 and g ~= "craft" and g ~= "shuffle" then right = right .. ", sell ~" .. ns.money(c.s) end
            local tn = ns.rowTrustNote(t)
            local a = fit and fit.byKey[c.k]
            local want = a and a.n or left
            local qtyText = a and ("buy " .. a.n .. " of " .. left .. "  ") or (left .. (q0 and (" of " .. (q0 - (c.q - left))) or "") .. "x ")
            local fitNote = ""
            if a then
              fitNote = a.state == "all" and " Fits your gold." or a.state == "part" and (" Your gold covers " .. a.n .. " of " .. left .. ".")
                or " Doesn't fit your gold now (nothing to buy while Fit to my gold is on)."
            end
            if q0 then fitNote = " The app's capital split sent " .. c.q .. " of the line's " .. q0 .. "." .. fitNote end
            table.insert(byGroup[g].now, { id = c.id, max = c.max, want = want, cart = true, fit = a and a.state or nil, k = c.k, sx = c.sx,
              color = (a and a.n == 0) and C.muted or nil,
              left = ((t and t.vd ~= "ok") and "~ " or "") .. qtyText .. iname .. (left < c.q and (" (" .. (c.q - left) .. " bought)") or ""),
              right = (a and a.n == 0) and "doesn't fit" or (right .. (badge ~= "" and ("  " .. badge) or "")),
              note = label .. why .. ": buy up to " .. want .. " at " .. ns.money(c.max) .. " or less"
                .. (g == "cross" and (", then sell at " .. (HOUSE[c.to] or c.to) .. ((c.s or 0) > 0 and (" " .. ns.money(c.s)) or "")) or "")
                .. "." .. fitNote .. " Click, then Buy." .. (tn and (" " .. tn) or "") })
          end
        end
        for _, g in ipairs(CART_ORDER) do
          local b = byGroup[g]
          if b then
            out[#out + 1] = { header = true, left = CART_GROUPS[g], color = C.text,
                              right = #b.now > 0 and (#b.now .. " to buy here") or "", note = "From the app's cart." }
            for _, r in ipairs(b.now) do out[#out + 1] = r end
            for _, r in ipairs(b.rest) do out[#out + 1] = r end
          end
        end
      else
        local vendor = h == "vendor"
        local barred = (h == "alliance" or h == "horde") and h ~= me
        local left = 0
        for _, c in ipairs(lines) do if ns.cartLeft(c) > 0 then left = left + 1 end end
        local head = vendor and "Buy from a vendor" or ("Buy at the " .. name .. " AH")
        local right = #lines .. " line" .. (#lines == 1 and "" or "s")
          .. (vendor and "" or (" · up to " .. ns.money(cost(lines))))
          .. ((not vendor and atAH) and (" · you're at " .. hereName) or "")
        out[#out + 1] = { pin = true, color = barred and C.warn or C.text, left = head, right = right,
          note = (vendor and "Reminders: buy these from a merchant." or ("These lines are bought at the " .. name .. " Auction House"
              .. (atAH and (", not here at the " .. hereName .. " one") or "") .. ": they're searched and bought there."))
            .. (barred and (" Your character is " .. (HOUSE[me] or me) .. ": the " .. name .. " AH is for " .. name .. " characters (buy these on one, or change the line's house in the app).") or "")
            .. (hidden and (" Hidden by the \"To buy here\" filter: turn it off to see them (" .. left .. " still to buy).") or "") }
        for _, c in ipairs(lines) do
          local g = CART_GROUPS[c.g] and c.g or "cross"
          local why = c.w and c.w ~= "" and (" · " .. c.w) or ""
          local l = ns.cartLeft(c)
          local q0 = splitOf(c)
          local rest = { id = c.id, color = l == 0 and C.good or C.muted, elsewhere = h, k = c.k,
            left = (l == 0 and c.q or l) .. (q0 and (" of " .. q0) or "") .. "x " .. ns.itemName(c.id),
            right = l == 0 and "bought" or (vendor and ("vendor " .. ns.money(c.max)) or ("<= " .. ns.money(c.max) .. " at " .. name)),
            note = CART_GROUPS[g] .. why .. (vendor and ": buy from a merchant." or (": buy at the " .. name .. " house"
              .. (g == "cross" and c.to and c.to ~= "" and (", sell at " .. (HOUSE[c.to] or c.to)) or "") .. "."))
              .. (q0 and (" The app's capital split sent " .. c.q .. " of " .. q0 .. ".") or "") }
          if vendor then rest.elsewhere = nil end     -- a vendor reminder: a click still looks it up here
          out[#out + 1] = rest
        end
      end
    end
  end
end

-- a trade row's numbers for the list's columns: buy each, sell each, profit, cost, trust. The window turns
-- them into cells only for the list on screen (Shell.lua decorate -> Sh.tradeCells), not on every lookup.
local function tradeOf(buy, sell, profit, cost, t) return { buy = buy, sell = sell, profit = profit, cost = cost, t = t } end

local function rowsFor(which)
  local here, home = D.currentKind(), D.playerKind()
  local m, hm = D.market(here), D.market(home)
  local out = {}
  if which == "Deals" then
    for _, d in ipairs(m and m.deals or {}) do
      local t = D.rowTrust(d, here)
      local badge = t and ns.trustBadge(t) or ""
      local warn = t and t.vd ~= "ok"
      out[#out + 1] = { id = d.id, max = d.b, want = d.u, left = ((d.pv or warn) and "~ " or "") .. d.n, profit = d.p, price = d.b,
                        right = "buy <= " .. ns.money(d.b) .. "  " .. ns.ui.signed(d.p) .. (badge ~= "" and ("  " .. badge) or ""),
                        trade = tradeOf(d.b, d.s, d.p, (d.b or 0) * (d.u or 1), t),
                        note = ns.rowTrustNote(t, d.pv) }
    end
  elseif which == "Flips" then
    for _, c in ipairs(hm and hm.cross or {}) do
      local buyHere = (here == "neutral") == (c.from == "n")
      local where = c.from == "n" and (home == "horde" and "Horde" or "Alliance") or "Neutral"
      if buyHere then
        local t = D.rowTrust(c, here)
        local badge = t and ns.trustBadge(t) or ""
        out[#out + 1] = { id = c.id, max = c.b, want = c.u, left = ((t and t.vd ~= "ok") and "~ " or "") .. c.n, profit = c.p, price = c.b,
                          right = "buy <= " .. ns.money(c.b) .. " -> " .. where .. " " .. ns.money(c.s) .. (badge ~= "" and ("  " .. badge) or ""),
                          trade = tradeOf(c.b, c.s, c.p, (c.b or 0) * (c.u or 1), t),
                          note = ns.rowTrustNote(t) }
      end
    end
  elseif which == "Vendor" then
    for _, v in ipairs(m and m.toVendor or {}) do
      local profit = math.max(0, (v.s - v.b)) * (v.u or 1)
      out[#out + 1] = { id = v.id, max = v.b, want = v.u, left = v.n, price = v.b, profit = profit,
                        right = "buy <= " .. ns.money(v.b) .. ", vendor pays " .. ns.money(v.s),
                        trade = tradeOf(v.b, v.s, profit, (v.b or 0) * (v.u or 1)) }
    end
    for _, v in ipairs(m and m.vendorFlips or {}) do
      out[#out + 1] = { id = v.id, left = v.n, price = v.c, profit = v.p, right = "vendor " .. ns.money(v.c) .. " -> AH " .. ns.money(v.s), note = v.v,
                        trade = tradeOf(v.c, v.s, v.p, v.c) }         -- each: bought from the vendor, sold on the AH
    end
  elseif which == "Shopping" then
    local C = ns.ui.C
    -- "Fit to my gold" (CartFit.lua): the lines bought here get the units your gold covers; Buy stops there
    local fit = ns.cartFit and ns.cartFit(here)
    if fit then
      local over = fit.spent < fit.total
      out[#out + 1] = { pin = true, color = C.text,
        left = "Fit to your gold: " .. ns.CART_FIT_MODES[fit.mode],
        right = ns.money(fit.spent) .. " of " .. ns.money(fit.capital) .. (over and (" · full cart " .. ns.money(fit.total)) or " · all fits"),
        note = (fit.source == "typed" and "Gold typed in the box, less what you spent since. "
                 or ("Your gold" .. (fit.reserve > 0 and (" minus the app's reserve (" .. ns.money(fit.reserve) .. ")") or "") .. ". "))
          .. (fit.mode == "best" and "The lines that return the most per gold first; lines without a profit estimate last."
              or "Every line scaled by the same share.")
          .. " Buy stops at each line's N. Only lines bought at this house; turn it off for the full quantities." }
    end
    cartRows(out, here, fit)
    -- the shopping list priced at the house you stand at, not your faction's (TAB-GAMEA-001): its limits are
    -- that house's prices
    if #out > 0 and m and m.shopping and #m.shopping > 0 then
      out[#out + 1] = { header = true, left = "Shopping list", color = C.text, right = "", note = "From the app's Shopping List page." }
    end
    for _, s in ipairs(m and m.shopping or {}) do
      local t = s.src ~= "vendor" and D.rowTrust(s, here) or nil
      local badge = t and ns.trustBadge(t) or ""
      out[#out + 1] = { id = s.id, max = s.src ~= "vendor" and s.max or nil, want = s.q,
                        left = ((t and t.vd ~= "ok") and "~ " or "") .. s.q .. "x " .. ns.itemName(s.id),
                        right = (s.src == "vendor" and "vendor " or "<= ") .. ns.money(s.max) .. (badge ~= "" and ("  " .. badge) or ""),
                        note = ns.rowTrustNote(t) }
    end
  elseif which == "Snipe" then
    return ns.sniperRows()
  elseif which == "Sell" then
    for _, r in ipairs(ns.sellRows()) do
      local p = r.plan
      local right = p.action == "post" and ("post " .. ns.money(p.price) .. (r.fresh and "" or " ?"))
        or (p.action == "disenchant" and "to disenchant" or "hold")
      out[#out + 1] = { id = r.id, link = r.link, left = r.qty .. "x " .. ns.itemName(r.id), right = right, sell = true, postable = p.action == "post" and not r.skipped,
                        price = p.price, profit = p.action == "post" and (p.price or 0) * r.qty or nil,
                        color = (p.action ~= "post" or r.skipped) and ns.ui.C.muted or nil,
                        note = p.why .. ((r.fresh or p.action ~= "post") and "" or " (price not checked in the last 2 minutes: Post next searches it first)")
                          .. ((r.de or 0) > 0 and p.action == "post" and (" " .. r.de .. " more are held back: bought to disenchant (your cart).") or "")
                          .. (r.skipped and ". Skipped this visit." or "") }
    end
  elseif which == "Mine" then
    local planned = {}
    for _, c in ipairs(ns.cancelRows()) do planned[c.id] = c end
    local C = ns.ui.C
    local listed = {}
    for _, g in ipairs(ns.mineRows()) do listed[g.id] = true end
    -- undercuts found (a search, or Auctionator's scan) before the AH sent your auction list
    ns.pruneKept()
    for _, u in ipairs(A.undercuts) do
      if not listed[u.id] then
        out[#out + 1] = { id = u.id, left = ns.itemName(u.id), warn = true,
                          right = u.tie and ("matched at " .. ns.money(u.mine)) or ("yours " .. ns.money(u.mine) .. ", lowest " .. ns.money(u.lowest)),
                          note = "Found by a search or Auctionator's scan." }
      end
    end
    for _, g in ipairs(ns.mineRows()) do
      local c = planned[g.id]
      local yours = (g.qty > 1 and (g.qty .. "x ") or "") .. ns.itemName(g.id)
      if g.state == "undercut" or g.state == "matched" then
        out[#out + 1] = { id = g.id, left = yours, warn = true, price = g.unit,
                          right = (g.state == "matched" and ("matched at " .. ns.money(g.unit)) or ("yours " .. ns.money(g.unit) .. ", lowest " .. ns.money(g.lowest)))
                            .. (c and (" -> " .. ns.money(c.repost)) or ""),
                          note = (g.state == "matched" and "Another seller lists at your price. On Forever the newest listing at a price sells first. " or "")
                            .. (c and ("Cancel next cancels this auction; repost at " .. ns.money(c.repost) .. ".")
                                  or "Not offered for cancelling: your rules wouldn't repost it lower.") }
      elseif g.state == "unchecked" and A.keptAt[g.id] and g.lowest then
        -- the only reading is a price kept from Auctionator's scan (15 min at most): shown as that, never as a check
        out[#out + 1] = { id = g.id, left = yours, warn = g.lowest <= g.unit, color = g.lowest > g.unit and C.muted or nil,
                          unchecked = true, price = g.unit,
                          right = "yours " .. ns.money(g.unit) .. " · Auctionator scan " .. ns.ago(ns.now() - A.keptAt[g.id])
                            .. ": " .. ns.money(g.lowest) .. ", search to confirm",
                          note = "From the price Gold Intel kept from Auctionator's scan, not a search of yours. Check next (or click the row) searches it; nothing is cancelled from a kept price." }
      elseif g.state == "unchecked" then
        out[#out + 1] = { id = g.id, left = yours, color = C.muted, unchecked = true, price = g.unit,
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
  if A.currentTab() == "Snipe" then return ns.sniperStatus() end
  if A.quick then
    return string.format("Quick scan: %d of %d · %s", A.quick.i, #A.quick.items, A.quick.waiting and ns.itemName(A.quick.waiting) or "waiting…")
  end
  local st, ls = nil, nil
  if A.target and A.searchState then st, ls = A.searchState(A.target.id) end
  if st == "searching" then return "Searching " .. ns.itemName(ls.id) .. "… (results show here and on the row)" end
  if st == "none" then
    return ns.ui.hex(C.warn) .. ns.itemName(ls.id) .. ": no answer from the AH yet|r. Click the row again; /gi diag shows the last search."
  end
  local r = A.target and A.results[A.target.id]
  if r and r.t and ns.now() - r.t < 120 then
    if (r.count or 0) == 0 then return ns.ui.hex(C.warn) .. ns.itemName(r.id) .. ": none listed at this AH right now|r" end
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

-- the list on screen: Deals | Flips | Vendor | Shopping | Snipe | Sell | Mine
function A.currentTab() return ns.shell and ns.shell.listName() or "Deals" end

function A.nextLabel(name)
  local S = ns.sell
  if name == "Sell" then return ns.postNeedsConfirm() and "Confirm post" or "Post next" end
  if name == "Mine" then
    if not S.ownedAt then return "Read my auctions" end
    return (#ns.cancelRows() == 0 and ns.uncheckedCount() > 0) and "Check next" or "Cancel next"
  end
  if name == "Snipe" then return ns.sniperLabel() end
  if S.buy and S.buy.state == "quoted" then return "Confirm buy" end
  if S.buy and S.buy.state == "buying" then return "Buying..." end      -- confirmed: not a third press (TAB-GAMEA-005)
  local plan = ns.buyPlan()
  if plan then return "Buy " .. (plan.qty or 1) .. "x" end           -- exactly how many this press buys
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
              Shopping = "Your cart and shopping list from the app", Sell = "Your bags, priced by your posting rules",
              Snipe = "Listings you can profit from now: vendor, flip to the other house, resale",
              Mine = "Your listings: undercut first, then ones not checked yet" }

A.status = status
A.SUB = SUB
A.EMPTY = {
  Mine = "No auctions listed here (or the AH hasn't sent your list yet).",
  Sell = "Nothing in your bags with a price here yet. Scan or search first.",
  Shopping = "Your cart is empty in game. In the app: + Cart on any page, then Cart -> Send to game, then type /reload here: WoW reads the app's file only at login or /reload.",
  Deals = "No deals in the latest data. The app refreshes them as prices change.",
  Flips = "No flips to buy at this house right now.",
  Vendor = "Nothing to resell to a vendor right now.",
}
-- the Cart page's line under the search box: which cart file the game has, and that /reload loads a newer one
function A.subText(name)
  if name ~= "Shopping" then return SUB[name] end
  if not D.ok() then return "No data file from the app loaded: let the app run, then /reload" end
  local n = type(GoldIntelData.cart) == "table" and #GoldIntelData.cart or 0
  local t = tonumber(GoldIntelData.t)
  local when = t and type(date) == "function" and date("%H:%M", t) or (t and ns.ago(ns.now() - D.fileTime(t))) or "?"
  local fit = type(GoldIntelData.cartFit) == "table" and " · capital split" or ""
  -- lines removed here (Clear cart, Remove) are said, not counted as the app's cart (TAB-GAMEA-008)
  local inApp = {}
  for _, c in ipairs(type(GoldIntelData.cart) == "table" and GoldIntelData.cart or {}) do
    if type(c) == "table" and c.k ~= nil then inApp[c.k] = true end
  end
  local gone = 0
  for k in pairs(cartGone() or {}) do if inApp[k] then gone = gone + 1 end end
  local removed = gone > 0 and (", " .. gone .. " removed here (sent with your next save)") or ""
  return "App's cart: " .. n .. " line" .. (n == 1 and "" or "s") .. removed .. fit .. ", file of " .. when .. " · after Send to game: /reload"
end

function A.emptyText(name)
  if name == "Snipe" then
    return ns.sniper.running and "Watching... hits appear here with a sound." or "Press Start sniper: it reads every listing round after round."
  end
  if name == "Shopping" and not D.ok() then
    return "No data file from the app is loaded. Start the Gold Intel app (it writes the file), then /reload here."
  end
  return A.EMPTY[name] or "Nothing here right now."
end

-- /gi panel: the Gold Intel window at its AH page
function A.toggle() ns.shell.toggleAH() end

ns.on("AUCTION_HOUSE_SHOW", function()
  hookSellFrames()
  local here = D.currentKind()
  -- reopened at the same house: what your own searches found in the last 15 minutes still stands. Forgetting the
  -- price while ns.priceAge still calls the search current would read as "nobody else lists it".
  local still = {}
  if A.visitHouse == here then
    for id, o in pairs(A.others) do
      local age = not A.keptAt[id] and ns.priceAge(id)
      if age and age <= checkAge() then still[id] = o end
    end
  end
  A.mine, A.others, A.keptAt = {}, still, {}
  -- another house than the last visit's: its auctions, undercuts and search answers aren't this house's
  -- (TAB-GAMEA-006). My auctions is empty until "Read my auctions"; the Listed badge counts this house.
  if A.visitHouse and A.visitHouse ~= here then
    A.undercuts, A.results, A.lastSearch, A.othersLong, A.othersShort = {}, {}, nil, {}, {}
    A.browseAt, A.browseOnly = {}, {}                     -- nor are its sniper readings
    if ns.sell then ns.sell.owned, ns.sell.ownedMin, ns.sell.ownedUnsure = {}, nil, nil end
  end
  A.visitHouse = here
end)

-- ── Blizzard's AH window follows the cart ──────────────────────────────────
-- A cart row click opens the item in Blizzard's own AH window (A.blizzShowFn, now on by default), sets
-- Blizzard's quantity box to what the cart line still needs (commodities; gear is one auction at a time)
-- and shows a strip under Blizzard's window: how many are left to buy, the line's price limit, and a
-- warning when Blizzard's quantity is more than the cart needs or the cheapest is over the limit.
-- Purchases made with Blizzard's own Buy button count toward the cart line too (BZ.pending, set when
-- Blizzard's Buy button is pressed; AUCTION_HOUSE_PURCHASE_COMPLETED for gear). Nothing here sends an AH
-- request: Blizzard's window does that from your own press. Every Blizzard frame method is looked up and
-- called under pcall; /gi diag says which ones this client has (BZ.diagLine).
local BZ = { hooks = {} }
A.bz = BZ

local function bzFrame()
  local f = AuctionHouseFrame
  if type(f) == "table" and f.IsShown and f:IsShown() then return f end
end
local function commodityFrame()
  local f = bzFrame()
  local c = f and f.CommoditiesBuyFrame
  return type(c) == "table" and c or nil
end
local function buyDisplay(c)
  local b = c and (type(c.BuyDisplay) == "table" and c.BuyDisplay or nil)
  return b
end
local function quantityInput(c)
  local b = buyDisplay(c)
  local q = b and b.QuantityInput
  return type(q) == "table" and q or nil
end

-- Blizzard's commodity quantity box, or nil when it can't be read
function BZ.readQuantity()
  local c = commodityFrame()
  local q = quantityInput(c)
  if not q then return nil end
  if type(c.IsVisible) == "function" and not c:IsVisible() then return nil end      -- another page is open: an old number
  if type(q.GetQuantity) == "function" then
    local ok, n = pcall(q.GetQuantity, q)
    if ok and tonumber(n) then return tonumber(n) end
  end
  local box = type(q.InputBox) == "table" and q.InputBox or nil
  if box and type(box.GetNumber) == "function" then
    local ok, n = pcall(box.GetNumber, box)
    if ok and tonumber(n) then return tonumber(n) end
  end
  return nil
end

-- Set Blizzard's commodity quantity box; returns the way that worked (for /gi diag) or nil
function BZ.setQuantity(n)
  local c = commodityFrame()
  if not c or type(n) ~= "number" or n < 1 then return nil end
  local b, q = buyDisplay(c), quantityInput(c)
  local box = q and type(q.InputBox) == "table" and q.InputBox or nil
  local tries = {
    { "CommoditiesBuyFrame:SetQuantitySelected", c, c.SetQuantitySelected },
    { "BuyDisplay:SetQuantitySelected", b, b and b.SetQuantitySelected },
    { "QuantityInput:SetQuantity", q, q and q.SetQuantity },
  }
  for _, t in ipairs(tries) do
    if type(t[3]) == "function" then
      local ok = pcall(t[3], t[2], n)
      if ok and (BZ.readQuantity() == nil or BZ.readQuantity() == n) then BZ.qtyVia = t[1]; return t[1] end
    end
  end
  if box and type(box.SetNumber) == "function" then
    local ok = pcall(box.SetNumber, box, n)
    if ok then
      local h = type(box.GetScript) == "function" and box:GetScript("OnTextChanged")
      if h then pcall(h, box, true) end                  -- Blizzard's box recalculates the total on this
      BZ.qtyVia = "QuantityInput.InputBox:SetNumber"
      return BZ.qtyVia
    end
  end
  BZ.qtyVia = "none (this client's quantity box wasn't found)"
  return nil
end

-- The cart line the current target came from (a cart row click), or nil
function BZ.cartLine()
  local t = A.target
  if not t or not t.cart then return nil end
  local here = D.currentKind()
  if t.k then
    for _, c in ipairs(ns.cartHere(here)) do if c.k == t.k then return c end end
  end
  for _, c in ipairs(ns.cartHere(here)) do if c.id == t.id and (not t.sx or c.sx == t.sx) then return c end end
  return nil
end

-- How many Blizzard's box should show: what the line still needs, no more than what's listed at or under
-- its limit (when the AH said); nil: don't touch Blizzard's box
function BZ.wanted()
  local c = BZ.cartLine()
  if not c then return nil end
  local left = ns.cartLeft(c)
  local want = A.target.want and math.min(A.target.want, left) or left
  if want <= 0 then return 0 end
  local r = A.results and A.results[c.id]
  if r and r.target and r.under then return math.min(want, r.under) end
  return want
end

-- after Blizzard's window answered for our item: fill its quantity box (again a moment later: Blizzard's
-- own results handler may reset it after ours runs)
function BZ.fill(itemID)
  local t = A.target
  if not t or t.id ~= itemID or not BZ.cartLine() or A.lastVia ~= "blizzard" then return end
  local n = BZ.wanted()
  if n and n > 0 then
    BZ.setQuantity(n)
    if C_Timer and C_Timer.After then
      C_Timer.After(0.2, function() if A.target == t and BZ.readQuantity() ~= n then BZ.setQuantity(n) end; BZ.refresh() end)
    end
  end
  BZ.refresh()
end
ns.on("COMMODITY_SEARCH_RESULTS_UPDATED", function(_, itemID) if num(itemID) then BZ.fill(itemID) else BZ.refresh() end end)
ns.on("ITEM_SEARCH_RESULTS_UPDATED", function() BZ.refresh() end)

-- ── the strip under Blizzard's window ──────────────────────────────────────
local strip
local function makeStrip()
  local f = AuctionHouseFrame
  if strip or type(f) ~= "table" or type(CreateFrame) ~= "function" then return strip end
  strip = CreateFrame("Frame", "GoldIntelCartGuard", f)
  strip:SetHeight(42)
  local y = type(f.Tabs) == "table" and -36 or -2         -- under the row of tabs, so they stay clickable
  strip:SetPoint("TOPLEFT", f, "BOTTOMLEFT", 0, y)
  strip:SetPoint("TOPRIGHT", f, "BOTTOMRIGHT", 0, y)
  local bg = strip:CreateTexture(nil, "BACKGROUND")
  bg:SetAllPoints()
  ns.ui.paint(bg, ns.ui.tint(ns.ui.C.bg, 0.94))
  strip.line1 = ns.ui.text(strip, "normal", ns.ui.C.text)
  strip.line1:SetPoint("TOPLEFT", 8, -5)
  strip.line1:SetPoint("RIGHT", -8, 0)
  strip.line1:SetWordWrap(false)
  strip.line2 = ns.ui.text(strip, "small", ns.ui.C.muted)
  strip.line2:SetPoint("TOPLEFT", 8, -23)
  strip.line2:SetPoint("RIGHT", -8, 0)
  strip.line2:SetWordWrap(false)
  strip:Hide()
  return strip
end
BZ.strip = function() return strip end

-- the strip's two lines for the current target, or nil (no cart line clicked, or Blizzard's window closed)
function BZ.lines()
  local c = BZ.cartLine()
  if not c or not bzFrame() or (ns.shell and ns.shell.inTab) then return nil end
  local C = ns.ui.C
  local left, bought = ns.cartLeft(c), (c.q or 0) - ns.cartLeft(c)
  local name = ns.itemName(c.id) .. (type(c.v) == "string" and c.v ~= "" and " (one variant)" or "")
  local l1
  if left <= 0 then
    l1 = ns.ui.hex(C.good) .. "Cart: all " .. (c.q or 0) .. " " .. name .. " bought.|r " .. ns.ui.hex(C.bad) .. "Anything more is over your cart.|r"
  else
    l1 = string.format("Cart: buy %s%d|r more %s%s (%d of %d bought) · up to %s each", ns.ui.hex(C.gold), left, name,
      c.g == "disenchant" and (" " .. ns.ui.hex(C.gold) .. "to disenchant|r") or "", bought, c.q or 0, ns.money(c.max or 0))
  end
  local l2
  local r = A.results and A.results[c.id]
  local q = BZ.readQuantity()
  if left > 0 and q and q > left then
    l2 = ns.ui.hex(C.bad) .. "Blizzard's quantity is " .. q .. ": " .. (q - left) .. " more than your cart needs.|r"
  elseif left <= 0 and q and q > 0 and A.lastVia == "blizzard" then
    l2 = ns.ui.hex(C.bad) .. "Blizzard's quantity is " .. q .. ": your cart needs none.|r"
  elseif r and r.t and r.target and (r.count or 0) > 0 and (r.under or 0) == 0 then
    l2 = ns.ui.hex(C.bad) .. "Cheapest is " .. ns.money(r.lowest) .. ", over your limit of " .. ns.money(c.max or 0) .. ". Don't buy yet.|r"
  elseif r and r.t and r.target and (r.under or 0) > 0 and r.under < left then
    l2 = ns.ui.hex(C.warn) .. "Only " .. r.under .. " listed at or under your limit; the rest costs more.|r"
  elseif q and left > 0 then
    l2 = ns.ui.hex(C.good) .. "Blizzard's quantity is " .. q .. "." .. "|r Press Blizzard's Buy Now, or Gold Intel's Buy: either counts toward the cart."
  elseif left > 0 then
    l2 = "Pick auctions at or under " .. ns.money(c.max or 0) .. " each. Blizzard's Buy and Gold Intel's Buy both count toward the cart."
  else
    l2 = ""
  end
  return l1, l2
end

function BZ.refresh()
  local l1, l2 = BZ.lines()
  if not l1 then
    if strip then strip:Hide() end
    return
  end
  makeStrip()
  if not strip then return end
  strip.line1:SetText(l1)
  strip.line2:SetText(l2 or "")
  strip:Show()
end
ns.listen("AHPANEL", function() BZ.refresh() end)
ns.on("AUCTION_HOUSE_CLOSED", function() if strip then strip:Hide() end end)

-- ── Blizzard's Buy buttons: count those purchases toward the cart ──────────
local function hookOnce(name, btn, fn)
  if BZ.hooks[name] or type(btn) ~= "table" or type(btn.HookScript) ~= "function" then return end
  local ok = pcall(btn.HookScript, btn, "OnClick", fn)
  if ok then BZ.hooks[name] = true end
end
function BZ.hookFrames()
  local f = AuctionHouseFrame
  if type(f) ~= "table" then return end
  local c = type(f.CommoditiesBuyFrame) == "table" and f.CommoditiesBuyFrame or nil
  local b = buyDisplay(c)
  hookOnce("commodityBuy", b and b.BuyButton, function()
    local id
    if c and type(c.GetItemID) == "function" then
      local ok, v = pcall(c.GetItemID, c); if ok and num(v) then id = v end
    end
    id = id or (A.target and A.target.id)
    local q = BZ.readQuantity()
    if id and q and q > 0 then BZ.pending = { id = id, qty = q, t = GetTime(), via = "blizzard" } end
  end)
  local q = quantityInput(c)
  local box = q and type(q.InputBox) == "table" and q.InputBox or nil
  if box and not BZ.hooks.qtyBox and type(box.HookScript) == "function" then
    if pcall(box.HookScript, box, "OnTextChanged", function() BZ.refresh() end) then BZ.hooks.qtyBox = true end
  end
end
ns.on("AUCTION_HOUSE_SHOW", function() BZ.hookFrames() end)

-- Any commodity purchase confirmed outside Gold Intel's own Buy (Auctionator's buy dialog, Blizzard's confirm,
-- another addon) is noted here: a post-hook that only records the item and quantity confirmed. It sends nothing
-- and adds no request; COMMODITY_PURCHASE_SUCCEEDED (which carries no item) then counts it toward the cart through
-- BZ.commodityBought. Gold Intel's own confirm reaches this hook too: Selling.lua's handler clears it for its own buy.
if hooksecurefunc and type(C_AuctionHouse) == "table" and type(C_AuctionHouse.ConfirmCommoditiesPurchase) == "function" then
  if pcall(hooksecurefunc, C_AuctionHouse, "ConfirmCommoditiesPurchase", function(id, qty)
    id, qty = num(id), num(qty)
    if not id or not qty or qty <= 0 then return end
    local p = BZ.pending
    local via = (p and p.id == id and GetTime() - p.t <= 120 and p.via) or "other"
    BZ.pending = { id = id, qty = qty, t = GetTime(), via = via }
  end) then BZ.hooks.confirm = true end
end

-- a commodity bought with Blizzard's Buy button (Selling.lua's handler calls this when the purchase
-- wasn't Gold Intel's own): counted for a cart line at this house; true when counted
function BZ.commodityBought()
  local p = BZ.pending
  BZ.pending = nil
  if not p or GetTime() - p.t > 120 then return false end
  local line
  for _, c in ipairs(ns.cartHere(D.currentKind())) do if c.id == p.id then line = c; break end end
  if not line then return false end
  ns.cartNoteBought(p.id, p.qty)
  if A.noteBoughtUnits then A.noteBoughtUnits(p.id, p.qty) end
  if A.target and A.target.id == p.id and A.target.want then A.target.want = math.max(0, A.target.want - p.qty) end
  local left = ns.cartLeft(line)
  if ns.sell then
    ns.sell.message = string.format("Bought %dx %s %s: counted toward your cart (%s).", p.qty, ns.itemName(p.id),
      p.via == "blizzard" and "in Blizzard's window" or "outside Gold Intel (Auctionator or another window)",
      left > 0 and (left .. " left") or "line done")
  end
  if ns.markDirty then pcall(ns.markDirty, "cart") end
  ns.emit("AHPANEL")
  return true
end

-- a gear auction bought in Blizzard's window (no Gold Intel bid waiting for it): the listing is known from
-- the item search Blizzard's window made (Selling.lua's ITEM_SEARCH_RESULTS_UPDATED); true when counted
function BZ.itemBought(auctionID)
  if not num(auctionID) or not ns.sell or type(ns.sell.itemListings) ~= "table" then return false end
  for id, list in pairs(ns.sell.itemListings) do
    for _, l in ipairs(list) do
      if l.auctionID == auctionID and not l.bought then
        l.bought = true
        local line
        for _, c in ipairs(ns.cartHere(D.currentKind())) do if c.id == id then line = c; break end end
        if not line then return false end
        ns.cartNoteBought(id, l.qty, l.sx)
        if A.noteBoughtUnits then A.noteBoughtUnits(id, l.qty) end
        if A.target and A.target.id == id and A.target.want then A.target.want = math.max(0, A.target.want - l.qty) end
        ns.sell.message = string.format("Bought %s in Blizzard's window: counted toward your cart (%s).", ns.itemName(id),
          ns.cartLeft(line) > 0 and (ns.cartLeft(line) .. " left") or "line done")
        if ns.markDirty then pcall(ns.markDirty, "cart") end
        ns.emit("AHPANEL")
        return true
      end
    end
  end
  return false
end

function BZ.diagLine()
  local h = {}
  for k in pairs(BZ.hooks) do h[#h + 1] = k end
  table.sort(h)
  return string.format("Blizzard's window: %s; quantity via %s; hooks: %s", GoldIntelDB.settings.blizzShow and "follows the cart" or "off",
    BZ.qtyVia or "not set yet", #h > 0 and table.concat(h, ", ") or "none")
end

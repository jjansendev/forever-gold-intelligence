-- Auctionator as the in-game scan source (the owner's decision, 2026-12-13: "Auctionator only"). Gold Intel runs no
-- full scan of its own. SPEC-2: it does not trust Auctionator's price API for a price (that list is per player
-- faction, with no house and no per-item time: D.auctionator is for the /gi price diagnostic only). Instead it
-- listens to the browse results the game shares with every addon while Auctionator scans or searches, and keeps
-- each item's price with its own time per house (GoldIntelDB.atr[kind], below). Tooltips, professions and the
-- undercut check read that kept record (ns.auctionatorKept / ns.auctionatorNewer).
-- Everything is feature-detected and pcall-guarded: without Auctionator (or with one whose API differs on the Forever
-- client: NOT verified) nothing here runs and nothing errors. Reads only; never buys, posts or cancels.
local _, ns = ...
local D = ns.data

ns.auctionatorBridge = { registered = false, checks = 0 }
local B = ns.auctionatorBridge

local function api()
  local a = type(Auctionator) == "table" and type(Auctionator.API) == "table" and Auctionator.API.v1 or nil
  return type(a) == "table" and a or nil
end

-- the Scan page's and action bar's line: where full scans come from now
function ns.scanSourceText()
  if not ns.hasAuctionator() then
    return "Gold Intel doesn't scan the whole house. Install Auctionator for full scans: Gold Intel reads its prices."
  end
  local open = ns.scan and ns.scan.ahOpen
  return (open and "Full scans: use Auctionator's Full Scan; Gold Intel reads its prices and checks your auctions. "
    or "Full scans are Auctionator's. ") .. "Quick scan searches your important items, one per press."
end

function ns.hasAuctionator() return api() ~= nil and type(api().GetAuctionPriceByItemID) == "function" end

-- your cheapest unit price per item listed at the house that's open (the owned-auctions list AHButton.lua keeps)
local function myPrices()
  local c = ns.char and ns.char()
  local house = (ns.scan and ns.scan.house and ns.scan.house.neutral) and "n" or "f"
  local o = c and type(c.owned) == "table" and c.owned[house]
  local out = {}
  for _, row in ipairs(o and o.list or {}) do
    local id, _, _, status, _, _, unit = string.match(row, "^(%d+),(%d+),([%d.]+),(%d+),(%d+),([%d.]+),([%d.]*)$")
    id, status, unit = tonumber(id), tonumber(status), tonumber(unit)
    if id and unit and unit > 0 and status ~= 1 then out[id] = math.min(out[id] or unit, unit) end
  end
  return out
end

-- check your auctions here against Auctionator's prices; returns how many it found undercut (nil: no Auctionator)
function ns.checkWithAuctionator()
  if not ns.hasAuctionator() or not (ns.scan and ns.scan.ahOpen) then return nil end
  local mine, lowest, seen = myPrices(), {}, {}
  local now = ns.now()
  for id in pairs(mine) do
    -- this house's kept price (A4), never the live API's, and only a fresh one: the 15 min a search check stays
    -- current for (Selling.lua)
    local p, age = ns.auctionatorKept(id, D.currentKind(), ns.CHECK_AGE or 900)
    if p then lowest[id], seen[id] = p, now - age end
  end
  B.checks = B.checks + 1
  B.at = now
  return ns.applyAuctionatorLowest(mine, lowest, seen)
end

-- ── browse results kept per house, each item with its own time (SPEC-2 A1-A6) ──────────────────────────
-- GoldIntelDB.atr[kind] = { t = newest observation, n = items, p = { [itemID] = copper }, ts = { [itemID] = unix s } }.
-- Passive: AUCTION_HOUSE_BROWSE_RESULTS_UPDATED (read GetBrowseResults) and _ADDED (the page as argument) are read;
-- no auction house request is sent. Only while Auctionator's API is there and the open house is known (the kind
-- comes from where you stand, Scanner.lua). The newest observation of an item wins; items not in a page keep theirs.
local MAX_ROWS = 40000
local V                                           -- this AH visit: what was seen (reset when the house closes)
-- queried, at: a browse query was sent this visit (hooks below), and when. Until then a browse list in the client is
-- the last visit's, or an item search's, not a scan: its rows are not observations.
-- pending/old: the query has not been answered yet, and the list the client showed when it was sent.
-- searched[itemID]: an item search was sent for it this visit (it may refresh that item in the list shown).
local function newVisit()
  V = { p = {}, q = {}, first = {}, amb = {}, events = 0, atUpdate = 0, told = false, queried = false, pending = false, searched = {} }
end
newVisit()

local function num(v) if type(v) == "number" and not ns.isSecret(v) then return v end end

-- The house's record, made (and given its ts table) only when a first price is written: a search that stores nothing
-- leaves an older record exactly as it was (it keeps no ts, so its prices stay untrusted: A3), and makes no empty one.
local function openRecord(kind)
  GoldIntelDB.atr = type(GoldIntelDB.atr) == "table" and GoldIntelDB.atr or {}
  local r = GoldIntelDB.atr[kind]
  if type(r) ~= "table" then r = { t = 0, n = 0, p = {}, ts = {} }; GoldIntelDB.atr[kind] = r end
  if type(r.p) ~= "table" then r.p = {} end
  if type(r.ts) ~= "table" then r.ts = {} end
  r.n = tonumber(r.n) or 0
  return r
end

-- Take one page of browse rows. A row is a stale re-listing (an item search refreshing the list already shown)
-- when this visit already saw the same row (item, level, suffix) with the same price and quantity: it is not a new
-- observation and keeps its old time. Gear variants are separate rows of one item ID: a variant's price is never
-- filed as the item's (A5). A row with a suffix or pet is a variant; so is an ID seen with more than one key (item
-- level, suffix, pet) in the visit: dropped from the record. An item level alone says nothing: on the Forever client
-- every row has one, cloth and ore too (C-111).
function B.take(list)
  if not ns.hasAuctionator() or not (ns.scan and ns.scan.ahOpen and ns.scan.house) or type(list) ~= "table" then return 0 end
  if not V.queried then return 0 end                     -- no browse query this visit: a leftover list, not a scan
  local kind, now = D.currentKind(), ns.now()
  local r, changed = nil, 0                              -- r: opened on the first price written (openRecord)
  B.rows = (B.rows or 0) + #list
  for i = 1, #list do
    local row = list[i]
    local key = type(row) == "table" and row.itemKey
    local id = type(key) == "table" and num(key.itemID)
    local price = type(row) == "table" and num(row.minPrice)
    if id and id > 0 and price and price > 0 then
      price = math.floor(price)
      local lvl, suf, pet = num(key.itemLevel) or 0, num(key.itemSuffix) or 0, num(key.battlePetSpeciesID) or 0
      local k = lvl .. ":" .. suf .. ":" .. pet
      if V.first[id] == nil then V.first[id] = k elseif V.first[id] ~= k then V.amb[id] = true end
      if suf ~= 0 or pet ~= 0 then V.amb[id] = true end   -- any suffix (random-suffix gear has negative ones); not lvl
      local rk, qty = id .. ":" .. k, num(row.totalQuantity)
      if V.amb[id] then
        local old = type(GoldIntelDB.atr) == "table" and GoldIntelDB.atr[kind]
        if type(old) == "table" and type(old.p) == "table" and old.p[id] ~= nil then
          old.p[id] = nil
          if type(old.ts) == "table" then old.ts[id] = nil end
          old.n = math.max(0, (tonumber(old.n) or 1) - 1); changed = changed + 1
        end
        B.variantRows = (B.variantRows or 0) + 1
      elseif not qty or qty <= 0 then
        B.soldOutRows = (B.soldOutRows or 0) + 1          -- sold out, or no readable quantity: not a price
      elseif V.p[rk] == price and V.q[rk] == qty then
        B.staleRows = (B.staleRows or 0) + 1
      else
        V.p[rk], V.q[rk] = price, qty
        r = r or openRecord(kind)
        if r.p[id] ~= nil or r.n < MAX_ROWS then
          if r.p[id] == nil then r.n = r.n + 1 end
          r.p[id], r.ts[id] = price, now
          changed = changed + 1
        end
      end
    end
  end
  if r then                                               -- a price was written: t is the newest observation
    if now > (tonumber(r.t) or 0) then r.t = now end
    B.lastAt = now
  end
  -- (withdrawing a variant is no observation: t and ts of an older record stay as they were)
  if changed > 0 and ns.markDirty then ns.markDirty("auctionator", changed) end
  return changed
end

-- The list the client showed when a query was sent (item, price and quantity per row), to tell it from the answer.
local function parts(row)
  if type(row) ~= "table" then return 0, 0, 0 end
  local key = row.itemKey
  return type(key) == "table" and num(key.itemID) or 0, num(row.minPrice) or 0, num(row.totalQuantity) or 0
end
local function snapshot(list)
  local s = { n = #list, id = {}, p = {}, q = {} }
  for i = 1, #list do s.id[i], s.p[i], s.q[i] = parts(list[i]) end
  return s
end
-- "same": still the old list. "refresh": the old list in which only an item you searched for this visit changed (an
-- item search updates its price and quantity in the list shown). "answer": anything else.
local function compareList(list, old)
  if not old or #list ~= old.n then return "answer" end
  local changed
  for i = 1, #list do
    local id, p, q = parts(list[i])
    if id ~= old.id[i] then return "answer" end
    if p ~= old.p[i] or q ~= old.q[i] then
      if changed and changed ~= id then return "answer" end
      changed = id
    end
  end
  if not changed then return "same" end
  return V.searched[changed] and "refresh" or "answer"
end
local function shownList()
  if not (C_AuctionHouse and C_AuctionHouse.GetBrowseResults) then return nil end
  local ok, list = ns.safe(C_AuctionHouse.GetBrowseResults)
  return ok and type(list) == "table" and list or nil
end

-- Every browse event counts for the replicate notice below. Its rows are taken only after a browse query this visit,
-- and (UPDATED) only once the query is answered: until then the client still shows the list from before the query
-- (last visit's, or the other house's), and UPDATED also fires for item searches. The answer is a list that differs
-- from the one shown when the query was sent, or an ADDED page. ACCEPTED COST: a genuine repeat search whose answer
-- is identical to the list already shown, or differs only in one item you also searched for this visit, is not
-- recorded: its prices keep their older time (the list can't be told from a leftover).
ns.on("AUCTION_HOUSE_BROWSE_RESULTS_UPDATED", function()
  V.events = V.events + 1
  if not V.queried then return end
  local list = shownList()
  if not list then return end
  if V.pending then
    local what = compareList(list, V.old)
    if what ~= "answer" then
      B.unchangedLists = (B.unchangedLists or 0) + 1
      if what == "refresh" then V.old = snapshot(list) end      -- the next refresh is compared with this one
      return
    end
    V.pending, V.old = false, nil
  end
  pcall(B.take, list)
end)
ns.on("AUCTION_HOUSE_BROWSE_RESULTS_ADDED", function(_, page)
  V.events = V.events + 1
  if V.queried then V.pending, V.old = false, nil end
  pcall(B.take, page)
end)
ns.on("AUCTION_HOUSE_CLOSED", newVisit)
-- At SHOW a query sent just now is kept (another addon or Blizzard's window may send it before our handler runs); an
-- older one was sent before this visit.
local SHOW_GRACE = 5
ns.on("AUCTION_HOUSE_SHOW", function() if V.queried and ns.now() - (V.at or 0) > SHOW_GRACE then newVisit() end end)

-- A failed browse query: whatever list the client shows is not its answer. Rows are not accepted until the next
-- query. (ns.on registers in pcall: an event this client doesn't have can't error.)
-- AUCTION_HOUSE_THROTTLED_MESSAGE_DROPPED is not used: it doesn't say which request was dropped, so a dropped click
-- would end the recording of a scan that goes on. A dropped browse query just stays unanswered (compareList).
ns.on("AUCTION_HOUSE_BROWSE_FAILURE", function() V.queried, V.pending, V.old = false, false, nil end)

-- A browse query sent in this visit (by anyone: Auctionator's scan or search, Blizzard's window, Gold Intel's own
-- Sniper through the same C_AuctionHouse table) makes the browse results that follow real observations once it is
-- answered. Passive hooks: they send nothing. Each query remembers the list as it was (V.old) and clears what the visit
-- saw of the rows (V.p, V.q), so an identical row in a new scan is a new observation; V.first and V.amb (gear
-- variants) stay for the whole visit. An item search (SendSearchQuery) is no browse query: UPDATED also fires then,
-- for the list already shown. Without hooksecurefunc or these functions nothing is ever recorded, and nothing errors.
local function onBrowseQuery()
  local list = shownList()
  V.queried, V.at, V.pending, V.old = true, ns.now(), true, list and snapshot(list) or nil
  V.p, V.q = {}, {}
end
local function onItemSearch(key)
  local id = type(key) == "table" and num(key.itemID)
  if id then V.searched[id] = true end
end
B.hooks = 0
if hooksecurefunc and type(C_AuctionHouse) == "table" then
  for _, fn in ipairs({ "SendBrowseQuery", "SearchForFavorites", "SearchForItemKeys" }) do
    if type(C_AuctionHouse[fn]) == "function" and pcall(hooksecurefunc, C_AuctionHouse, fn, onBrowseQuery) then
      B.hooks = B.hooks + 1
    end
  end
  for _, fn in ipairs({ "SendSearchQuery", "SendSellSearchQuery" }) do     -- (not counted: they start no recording)
    if type(C_AuctionHouse[fn]) == "function" then pcall(hooksecurefunc, C_AuctionHouse, fn, onItemSearch) end
  end
end

-- what is kept for an item at house `kind` (A4: a price with a house and a time of its own): (copper, seconds since
-- it was seen) or nil. A record without `ts` (older save) has untrusted times and house: nil (A3).
-- maxAge (seconds, optional): an older price is nil. Used where the price decides something: 15 min for the undercut
-- check (ns.CHECK_AGE), 12 h (D.LIVE_MAX) for overriding the app, the net, craft costs and profits.
function ns.auctionatorKept(itemID, kind, maxAge)
  kind = kind or D.currentKind()
  local r = type(GoldIntelDB.atr) == "table" and GoldIntelDB.atr[kind]
  if type(r) ~= "table" or type(r.p) ~= "table" or type(r.ts) ~= "table" then return nil end
  local price, ts = r.p[itemID], r.ts[itemID]
  if type(price) ~= "number" or price <= 0 or type(ts) ~= "number" then return nil end
  local age = math.max(0, ns.now() - ts)
  if maxAge and age > maxAge then return nil end
  return price, age
end

-- ... when it is also newer than the app's prices for this house (or the app has none) and at most 12 h old:
-- (copper, seconds) or nil
function ns.auctionatorNewer(itemID, kind)
  kind = kind or D.currentKind()
  local price, age = ns.auctionatorKept(itemID, kind, D.LIVE_MAX)
  if not price then return nil end
  -- your own live search of this item at this house, made after the kept price was seen, is the newer word
  local lt = ns.live and ns.live.t[itemID]
  -- (and one of the last 15 minutes beats even a newer kept price: ADR-4)
  if lt and ns.live.kind[itemID] == kind and (ns.now() - lt < age or ns.now() - lt <= (ns.CHECK_AGE or 900)) then return nil end
  local appAge = D.age(kind)
  if appAge and appAge <= age then return nil end               -- the app's prices are at least as new
  return price, age
end

-- Auctionator's DB-update callback: check your auctions; and (A6) when no browse results came since its previous
-- update this visit (or since the house opened), its "replicate" scan (off by default) was used, which the game does
-- not share: say so once per visit. Counted per update, so browsing earlier in the visit doesn't hide a later one.
local function dbUpdated()
  pcall(ns.checkWithAuctionator)
  local none = V.events == V.atUpdate
  V.atUpdate = V.events
  if ns.scan and ns.scan.ahOpen and none and not V.told then
    V.told = true
    ns.print("Auctionator's replicate scan can't be read by Gold Intel: use its normal Full Scan to keep prices.")
  end
end

-- ask Auctionator to tell us when its database updates (a scan finished); once
function ns.auctionatorRegister()
  local a = api()
  if a and type(a.RegisterForDBUpdate) == "function" and not B.registered then
    local ok = pcall(a.RegisterForDBUpdate, ns.ADDON or "GoldIntel", dbUpdated)
    B.registered = ok and true or false
  end
  return B.registered
end
ns.on("PLAYER_LOGIN", function() ns.auctionatorRegister() end)
ns.on("AUCTION_HOUSE_SHOW", function() C_Timer.After(1, function() pcall(ns.checkWithAuctionator) end) end)
ns.on("OWNED_AUCTIONS_UPDATED", function() C_Timer.After(0, function() pcall(ns.checkWithAuctionator) end) end)

-- ── send the cart to an Auctionator shopping list (SPEC-2 A7) ───────────────────────────────────────────────
-- One press turns this house's cart lines (what is still left to buy) into the shopping list "Gold Intel":
-- an exact name search per item with its quantity and price limit. It is no auction house request: nothing here
-- calls ns.ahRequest, a search or any Blizzard AH function, so the press's one request stays free.
-- Auctionator facts (read in its source, 2026-12-17; the in-client check confirms them):
--  * ConvertToSearchString takes maxPrice in COPPER and writes it as copper / 10000 (gold); ConvertFromSearchString
--    multiplies back. So the limit round-trips exactly for any copper amount below ~1e13.
--  * CreateShoppingList(name) REPLACES a list of that name. Only "Gold Intel" is ever named here: other lists are
--    never read or changed.
--  * A list made while its Shopping tab is shown is opened by the tab (event ListImportFinished) and searched at
--    once when its "search when a list is opened" option is on (the default). The tab only hears that event while
--    shown, so a list made with the tab hidden starts nothing; Auctionator searches later, when the player opens the
--    list (or if it is Auctionator's default list, when the tab is first shown).
local CART_LIST, CART_CALLER = "Gold Intel", "GoldIntel"
ns.atrCart = { last = nil }
local AC = ns.atrCart
AC.LIST = CART_LIST

local LIST_FUNCS = { "ConvertToSearchString", "ConvertFromSearchString", "CreateShoppingList", "GetShoppingListItems" }
local function listApi()
  local a = api()
  if not a then return nil end
  for _, f in ipairs(LIST_FUNCS) do
    if type(a[f]) ~= "function" then return nil end
  end
  return a
end
-- the Cart page shows its button only when this is true
function ns.atrCartAvailable() return listApi() ~= nil end
-- Auctionator's functions to change one line of a list (AlterShoppingListItem / DeleteShoppingListItem in its API
-- v1): with them, purchases take their units off the "Gold Intel" list as they go through (AC.noteBought)
local function editApi()
  local a = listApi()
  if a and type(a.AlterShoppingListItem) == "function" and type(a.DeleteShoppingListItem) == "function" then return a end
end
function ns.atrCartFollows() return editApi() ~= nil end

-- true / false: Auctionator's Shopping tab is shown (IsShown or IsVisible); nil: the frame can't be found or asked
local function shoppingTabShown()
  local f = _G.AuctionatorShoppingFrame
  if type(f) ~= "table" or type(f.IsShown) ~= "function" then return nil end
  local ok1, shown = pcall(f.IsShown, f)
  local ok2, vis = pcall(f.IsVisible or function() return nil end, f)
  if not ok1 and not ok2 then return nil end
  if (ok1 and shown == true) or (ok2 and vis == true) then return true end
  return false
end

local function whole(n) return type(n) == "number" and not ns.isSecret(n) and n == math.floor(n) and n < 1e13 end

-- the exact item name for a search, or nil, reason ("unloaded": the game hasn't told it yet; "badname": it has a
-- character the search string can't carry: ; " ^ or a control character)
local function searchName(id)
  if type(id) ~= "number" or ns.isSecret(id) then return nil, "unloaded" end
  pcall(ns.catalogItem, id)
  local e = GoldIntelDB.items and GoldIntelDB.items[id]
  local n = type(e) == "table" and e.name or nil
  if type(n) ~= "string" or n == "" or ns.isSecret(n) then return nil, "unloaded" end
  if n:find('[;"^%c|]') then return nil, "badname" end
  return n
end

local REASON = {
  variant = "one gear variant: Auctionator can't search one variant, it would match any",
  unloaded = "name not loaded yet: look at the item in game, then press again",
  badname = "name Auctionator can't search for",
  nolimit = "no price limit",
  odd = "quantity or limit isn't a whole number",
  samename = "another cart item has the same name",
  refused = "Auctionator refused it",
}
local REASON_ORDER = { "variant", "unloaded", "badname", "nolimit", "odd", "samename", "refused" }

-- the lines to send for the open house: { lines = { { id, name, q, max } }, skipped = { reason = { names } } }
function AC.plan()
  local out, skipped = {}, {}
  local function skip(why, c, name) skipped[why] = skipped[why] or {}; table.insert(skipped[why], name or ns.itemName(c.id)) end
  local cand = {}
  for _, c in ipairs(ns.cartHere(D.currentKind())) do
    local left = ns.cartLeft(c)
    if left > 0 then
      -- a line for one variant of random-suffix gear (v / sx): its exact suffixed name isn't in the cart's data, and a
      -- search by the plain name would match every variant, so it is left out
      if (type(c.v) == "string" and c.v ~= "") or c.sx ~= nil then skip("variant", c)
      else
        local name, why = searchName(c.id)
        if not name then skip(why, c)
        elseif not (type(c.max) == "number" and not ns.isSecret(c.max) and c.max > 0) then skip("nolimit", c, name)   -- as CartFit: "no price"
        elseif not whole(c.max) or not whole(left) then skip("odd", c, name)
        else cand[#cand + 1] = { id = c.id, name = name, q = left, max = c.max } end
      end
    end
  end
  -- two cart items with one name would both match one exact search
  -- (also another item ID in the catalog the game told us about with the same name: one pass over it per press)
  local ids, want = {}, {}
  for _, l in ipairs(cand) do
    local k = string.lower(l.name)
    want[k] = true
    ids[k] = ids[k] or {}
    ids[k][l.id] = true
  end
  if next(want) then
    for id, e in pairs(type(GoldIntelDB.items) == "table" and GoldIntelDB.items or {}) do
      local n = type(e) == "table" and e.name
      if type(n) == "string" and not ns.isSecret(n) then
        local k = string.lower(n)
        if want[k] then ids[k][id] = true end
      end
    end
  end
  local byKey = {}
  for _, l in ipairs(cand) do
    local n = 0
    for _ in pairs(ids[string.lower(l.name)]) do n = n + 1 end
    if n > 1 then skip("samename", l, l.name)
    else
      -- equal item and equal limit: one line with the quantities added; a different limit stays a line of its own
      local key = l.id .. ":" .. l.max
      if byKey[key] then byKey[key].q = byKey[key].q + l.q
      else byKey[key] = l; out[#out + 1] = l end
    end
  end
  return { lines = out, skipped = skipped }
end

local function skippedText(skipped)
  local parts = {}
  for _, why in ipairs(REASON_ORDER) do
    local names = skipped[why]
    if names and #names > 0 then
      local shown = {}
      for i = 1, math.min(3, #names) do shown[i] = names[i] end
      parts[#parts + 1] = table.concat(shown, ", ") .. (#names > 3 and (" and " .. (#names - 3) .. " more") or "") .. " (" .. REASON[why] .. ")"
    end
  end
  return #parts > 0 and ("Left out: " .. table.concat(parts, "; ") .. ".") or nil
end

local function lineKey(name, q, max) return string.format("%s\1%s\1%s", tostring(name), tostring(q), tostring(max)) end

-- the list as Auctionator holds it, read back and converted: the items that differ from what was sent, or nil
-- when it can't be read. extra: lines nobody sent.
local function compare(a, sent)
  local ok, items = pcall(a.GetShoppingListItems, CART_CALLER, CART_LIST)
  if not ok or type(items) ~= "table" then return nil end
  local want, order = {}, {}
  for _, l in ipairs(sent) do want[lineKey(l.name, l.q, l.max)] = l; order[#order + 1] = l end
  local got, extra = {}, 0
  for _, s in ipairs(items) do
    local okc, t = false, nil
    if type(s) == "string" then okc, t = pcall(a.ConvertFromSearchString, CART_CALLER, s) end
    local k
    if okc and type(t) == "table" and t.isExact == true and type(t.searchString) == "string" then
      local mp = type(t.maxPrice) == "number" and math.floor(t.maxPrice + 0.5) or nil
      k = lineKey(t.searchString, t.quantity, mp)
    end
    if k and want[k] and not got[k] then got[k] = true else extra = extra + 1 end
  end
  local bad = {}
  for _, l in ipairs(order) do if not got[lineKey(l.name, l.q, l.max)] then bad[#bad + 1] = l.name end end
  return bad, extra
end

-- What this house's cart still needs of item `id`, per price limit (copper), counted the way AC.plan merges lines
-- (equal item and limit = one list line). Variant lines are never on the list, so they are not counted.
local function leftByLimit(id)
  local out = {}
  for _, c in ipairs(ns.cartHere(D.currentKind())) do
    if c.id == id and not ((type(c.v) == "string" and c.v ~= "") or c.sx ~= nil) and whole(c.max) then
      out[c.max] = (out[c.max] or 0) + ns.cartLeft(c)
    end
  end
  return out
end

-- A purchase of `id` was counted toward the cart (ns.cartNoteBought): lower that item's lines on the "Gold Intel"
-- list to what the cart still needs, and take a line off when nothing is left. Only lines this addon made (exact
-- name, a quantity and a limit), only while the open house is the one the list was made for, and never upwards.
-- No AH request: Auctionator's list functions only edit the saved list. Returns how many lines changed, or nil.
function AC.noteBought(id)
  local a = editApi()
  local made = GoldIntelDB.atrCartKind
  if not a or not made or made ~= D.currentKind() then return nil end
  local name = searchName(id)
  if not name then return nil end
  local ok, items = pcall(a.GetShoppingListItems, CART_CALLER, CART_LIST)
  if not ok or type(items) ~= "table" then return nil end
  local list = {}
  for i, s in ipairs(items) do list[i] = s end              -- a copy: the list is edited while it is walked
  local left, changed, lname = leftByLimit(id), 0, string.lower(name)
  for _, s in ipairs(list) do
    local okc, t = false, nil
    if type(s) == "string" then okc, t = pcall(a.ConvertFromSearchString, CART_CALLER, s) end
    if okc and type(t) == "table" and t.isExact == true and type(t.searchString) == "string"
      and string.lower(t.searchString) == lname and whole(t.quantity) and type(t.maxPrice) == "number" then
      local want = left[math.floor(t.maxPrice + 0.5)] or 0
      if want < t.quantity then
        local done
        if want <= 0 then
          done = pcall(a.DeleteShoppingListItem, CART_CALLER, CART_LIST, s)
          if done then ns.print(string.format("Auctionator list \"%s\": %s is bought, taken off the list.", CART_LIST, name)) end
        else
          local n = {}
          for k, v in pairs(t) do n[k] = v end
          n.quantity = want
          local okS, str = pcall(a.ConvertToSearchString, CART_CALLER, n)
          done = okS and type(str) == "string" and str ~= "" and pcall(a.AlterShoppingListItem, CART_CALLER, CART_LIST, s, str)
          if done then ns.print(string.format("Auctionator list \"%s\": %s now %d left to buy.", CART_LIST, name, want)) end
        end
        if done then changed = changed + 1 end
      end
    end
  end
  return changed
end

-- Press handler of the Cart page's button. Returns true when the list was made and read back equal.
function ns.atrCartSend()
  local function say(m) ns.print(m); return false end
  local a = listApi()
  if not a then return say("Auctionator's shopping list functions aren't available, so nothing was sent.") end
  if not (ns.scan and ns.scan.ahOpen) then
    return say("Open the Auction House first: the list is made for the house you have open. Nothing was sent.")
  end
  local shown = shoppingTabShown()
  if shown == nil then
    return say("Nothing sent: I can't tell whether Auctionator's Shopping tab is open, and a list made there starts searching at once. Open another Auctionator tab (Selling, Cancelling or Auctionator, not Shopping) and press again.")
  elseif shown then
    return say("Nothing sent: Auctionator's Shopping tab is open, and a new list there starts searching at once. Switch to another tab and press again.")
  end
  local plan = AC.plan()
  local skippedMsg = skippedText(plan.skipped)
  AC.last = { lines = plan.lines, skipped = plan.skipped }
  if #plan.lines == 0 then
    local kept = pcall(a.GetShoppingListItems, CART_CALLER, CART_LIST)
    say("Nothing to send: no cart line for this house can go to Auctionator." .. (kept and (" Your \"" .. CART_LIST .. "\" list is left as it was.") or "")
      .. (skippedMsg and (" " .. skippedMsg) or ""))
    if kept then
      ns.print("That list still holds earlier lines, so don't buy from it: it no longer matches your cart.")
    end
    return false
  end
  local strings = {}
  for _, l in ipairs(plan.lines) do
    local ok, s = pcall(a.ConvertToSearchString, CART_CALLER, { searchString = l.name, isExact = true, categoryKey = "",
                                                               maxPrice = l.max, quantity = l.q })
    if ok and type(s) == "string" and s ~= "" then strings[#strings + 1] = s; l.str = s
    else l.refused = true end
  end
  local sent = {}
  for _, l in ipairs(plan.lines) do
    if l.refused then plan.skipped.refused = plan.skipped.refused or {}; table.insert(plan.skipped.refused, l.name) else sent[#sent + 1] = l end
  end
  skippedMsg = skippedText(plan.skipped)
  if #sent == 0 then return say("Nothing sent: Auctionator refused every line. " .. (skippedMsg or "")) end
  local existed = pcall(a.GetShoppingListItems, CART_CALLER, CART_LIST)
  local ok, err = pcall(a.CreateShoppingList, CART_CALLER, CART_LIST, strings)
  if not ok then
    local why = tostring(err):gsub("^.-Details: ", ""):sub(1, 120)
    return say("Auctionator refused the list (" .. why .. "). Check your \"" .. CART_LIST .. "\" list before relying on it.")
  end
  GoldIntelDB.atrCartKind = D.currentKind()                -- the house the list is for: purchases elsewhere don't edit it
  local bad, extra = compare(a, sent)
  AC.last.sent, AC.last.bad, AC.last.extra = sent, bad, extra
  if bad == nil then
    return say("Made the list \"" .. CART_LIST .. "\" but couldn't read it back to check it. Look at it in Auctionator before buying." .. (skippedMsg and (" " .. skippedMsg) or ""))
  elseif #bad > 0 or extra > 0 then
    return say("Made the list \"" .. CART_LIST .. "\" but it doesn't match the cart"
      .. (#bad > 0 and (": " .. table.concat(bad, ", ") .. " came back different or missing") or "")
      .. (extra > 0 and ((#bad > 0 and "; " or ": ") .. extra .. " unexpected line" .. (extra == 1 and "" or "s")) or "")
      .. ". Check it in Auctionator before buying." .. (skippedMsg and (" " .. skippedMsg) or ""))
  end
  ns.print(string.format("Sent %d item%s to Auctionator's shopping list \"%s\"%s. Open it in Auctionator's Shopping tab: it searches when you open the list.%s",
    #sent, #sent == 1 and "" or "s", CART_LIST, existed and " (replaced the earlier one)" or "", skippedMsg and (" " .. skippedMsg) or ""))
  local kind = D.currentKind()
  ns.print("The list is for the " .. kind:sub(1, 1):upper() .. kind:sub(2) .. " house. The price limit is checked on the cheapest unit only, so check the total before buying.")
  if editApi() then
    ns.print("Units you buy at this house are taken off the Gold Intel cart and off this list as each purchase goes through.")
  else
    ns.print("Units you buy in Auctionator are not taken off the Gold Intel cart: lower the cart before you send again.")
  end
  return true
end

-- the button's tip (Shell.lua): what it does and the same warnings as the chat lines
function ns.atrCartTip()
  return "Make an Auctionator shopping list called \"" .. CART_LIST .. "\" from this house's cart lines still to buy: exact names, quantities left and your price limits. "
    .. "Nothing is searched or bought. Not while Auctionator's Shopping tab is open. "
    .. "The limit is checked on the cheapest unit only: check the total before buying. "
    .. (editApi() and "Units you buy at this house are taken off the cart and the list as each purchase goes through."
        or "Units bought in Auctionator are not taken off the cart: lower the cart before sending again.")
end

-- Learn the AH deposit in game. Read-only: asks the client what a posting would cost, and notes what
-- your gold dropped by right after you post. Never posts, never needs a key press.
--   * at the AH (once per visit, spread over frames): each item stack in your bags, duration codes 1/2/3
--   * when anything posts (this addon's Post next or Blizzard's own sell frame): that posting
--   * the money taken just after a single post ("paid": what the game really charged)
-- APIs are feature-detected: C_AuctionHouse.CalculateItemDeposit(itemLocation, duration, quantity)
-- and CalculateCommodityDeposit(itemID, duration, quantity) (modern AH, which Forever 1.60.1 uses
-- for posting). If neither exists nothing is quoted (old Classic's CalculateAuctionDeposit needs
-- Blizzard's sell slot, so it is only reported by /gi diag), and "paid" is still recorded.
-- Saved: GoldIntelDB.deposits["itemID:qty:duration:house"] = "deposit,source,time"
local _, ns = ...
local D = ns.data

local MAX_ROWS = 3000                -- a few hundred items x 3 durations; oldest dropped past this
local REQUOTE = 7 * 86400            -- the deposit rule rarely changes: re-ask after a week
local PER_VISIT = 150                -- items quoted per AH visit
local PAID_WINDOW = 5                -- seconds after a post in which a money drop counts as its deposit

local dep = { pending = nil, quoted = 0 }
ns.deposits = dep

local function num(v) if type(v) == "number" and not ns.isSecret(v) and v >= 0 then return v end end

local function store(itemID, qty, dur, deposit, src)
  if not (num(itemID) and num(qty) and qty > 0 and num(dur) and num(deposit)) then return end
  local db = GoldIntelDB
  db.deposits = db.deposits or {}
  local key = string.format("%d:%d:%d:%s", itemID, qty, dur, D.currentKind())
  local new = db.deposits[key] == nil
  db.deposits[key] = string.format("%d,%s,%d", deposit, src, ns.now())
  if new then
    if not dep.n then ns.pruneDeposits() end
    dep.n = (dep.n or 0) + 1
    -- over the cap: drop the oldest down to 95% of it (one sort now and then, not one per post)
    if dep.n > MAX_ROWS then ns.pruneDeposits(math.floor(MAX_ROWS * 0.95)) end
  end
end

-- Keep at most `cap` rows (default MAX_ROWS), oldest first out. Counts what's saved, so the cap holds
-- across sessions (GI-039: the count used to restart at 0 on every load). Returns rows removed.
function ns.pruneDeposits(cap)
  cap = cap or MAX_ROWS
  local db = GoldIntelDB
  if type(db.deposits) ~= "table" then dep.n = 0; return 0 end
  local rows = {}
  for k, v in pairs(db.deposits) do
    rows[#rows + 1] = { k = k, t = type(v) == "string" and tonumber(string.match(v, ",(%d+)$")) or 0 }
  end
  local removed = 0
  if #rows > cap then
    table.sort(rows, function(a, b) if a.t ~= b.t then return a.t < b.t end; return tostring(a.k) < tostring(b.k) end)
    removed = #rows - cap
    for i = 1, removed do db.deposits[rows[i].k] = nil end
  end
  dep.n = #rows - removed
  return removed
end
ns.on("ADDON_LOADED", function(_, name) if name == ns.ADDON then pcall(ns.pruneDeposits) end end)

-- What the game says posting `qty` of the item at `loc` for `dur` (1/2/3) costs; nil if it can't say.
function ns.quoteDeposit(loc, itemID, dur, qty, commodity)
  local A = C_AuctionHouse
  if not A then return nil end
  if commodity ~= false and A.CalculateCommodityDeposit and itemID then
    local ok, d = pcall(A.CalculateCommodityDeposit, itemID, dur, qty)
    if ok and num(d) then return d end
  end
  if A.CalculateItemDeposit and loc then
    local ok, d = pcall(A.CalculateItemDeposit, loc, dur, qty)
    if ok and num(d) then return d end
  end
  return nil
end

local function canQuote()
  local A = C_AuctionHouse
  return A and (A.CalculateItemDeposit or A.CalculateCommodityDeposit) and true or false
end

local function recent(itemID, qty, dur)
  local v = GoldIntelDB.deposits and GoldIntelDB.deposits[string.format("%d:%d:%d:%s", itemID, qty, dur, D.currentKind())]
  local t = v and tonumber(string.match(v, ",(%d+)$"))
  return t and ns.now() - t < REQUOTE
end

local function isCommodity(loc)
  local A = C_AuctionHouse
  if A and A.GetItemCommodityStatus and loc then
    local ok, st = pcall(A.GetItemCommodityStatus, loc)
    local unknown = (Enum.ItemCommodityStatus and Enum.ItemCommodityStatus.Unknown) or 0     -- not loaded: unknown (GB-054)
    if ok and num(st) and st ~= unknown then return st == ((Enum.ItemCommodityStatus and Enum.ItemCommodityStatus.Commodity) or 2) end
  end
  return nil
end

-- Quote every item stack in your bags (one per item, its biggest stack), a few per frame.
function ns.quoteBagDeposits()
  if not canQuote() or not ns.sellableBags or not (ItemLocation and ItemLocation.CreateFromBagAndSlot) then return 0 end
  local todo = {}
  for id, b in pairs(ns.sellableBags()) do
    local best
    for _, s in ipairs(b.slots) do if not best or s.count > best.count then best = s end end
    if best and not (recent(id, best.count, 1) and recent(id, best.count, 2) and recent(id, best.count, 3)) then
      todo[#todo + 1] = { id = id, bag = best.bag, slot = best.slot, count = best.count }
    end
    if #todo >= PER_VISIT then break end
  end
  local i = 0
  local function step()
    i = i + 1
    local t = todo[i]
    if not t or not (ns.scan and ns.scan.ahOpen) then return end
    local loc = ItemLocation:CreateFromBagAndSlot(t.bag, t.slot)
    local c = isCommodity(loc)
    if c == nil then                  -- status unknown (not loaded yet): the catalogue's stack size decides (GB-054)
      local cat = GoldIntelDB.items[t.id]
      if cat and (cat.stack or 1) > 1 then c = true end
    end
    for dur = 1, 3 do
      local d = ns.quoteDeposit(loc, t.id, dur, c and t.count or 1, c)
      if d then store(t.id, c and t.count or 1, dur, d, "quote"); dep.quoted = dep.quoted + 1 end
    end
    C_Timer.After(0.05, step)
  end
  if #todo > 0 then C_Timer.After(1, step) end
  return #todo
end

-- Any post (ours or Blizzard's): the quote, and remember the money to catch what was charged.
local function onPost(loc, dur, qty, commodity)
  local okI, id = pcall(C_Item.GetItemID, loc)
  id = okI and num(id) or nil
  if not id or not num(dur) then return end
  qty = num(qty) or 1
  local d = ns.quoteDeposit(loc, id, dur, qty, commodity)
  if d then store(id, qty, dur, d, "post") end
  if dur == 1 or dur == 2 or dur == 3 then
    -- the owned auction ids before this post: only an id absent here can be this post (GB-034)
    dep.lastPost = { id = id, dur = dur, at = GetTime(), before = ns.ownedAuctionIds and ns.ownedAuctionIds() }
  end
  local okM, money = pcall(GetMoney)
  if dep.pending and GetTime() - dep.pending.at < PAID_WINDOW then
    dep.pending.multiple = true                   -- two posts in a row: can't tell whose money is whose
  else
    dep.pending = { id = id, qty = qty, dur = dur, money = okM and num(money), at = GetTime() }
  end
end

if C_AuctionHouse and hooksecurefunc then
  if C_AuctionHouse.PostItem then
    hooksecurefunc(C_AuctionHouse, "PostItem", function(loc, dur, qty) pcall(onPost, loc, dur, qty, false) end)
  end
  if C_AuctionHouse.PostCommodity then
    hooksecurefunc(C_AuctionHouse, "PostCommodity", function(loc, dur, qty) pcall(onPost, loc, dur, qty, true) end)
  end
end

ns.on("PLAYER_MONEY", function()
  local p = dep.pending
  if not p then return end
  if GetTime() - p.at > PAID_WINDOW or p.multiple or not p.money then dep.pending = nil; return end
  local okM, now = pcall(GetMoney)
  local paid = okM and num(now) and p.money - now
  dep.pending = nil
  if paid and paid > 0 then store(p.id, p.qty, p.dur, paid, "paid") end
end)

-- ── Auction durations (GI-015, in-client check C-01) ───────────────────────
-- What the client's duration codes 1/2/3 mean in hours, so the app can stop assuming. Read-only:
--   label  the numbers in the client's own duration labels (AUCTION_DURATION_ONE/TWO/THREE), if any
--   owned  the seconds left on the auction you just posted with a code (rounded up to whole hours):
--          what the server actually gave the listing. Wins over the label in the app.
--   cand   a reading that contradicted label/owned, waiting for a second agreeing sample
-- Saved: GoldIntelDB.durations[code] = { label = hours, owned = hours, t = time, cand = hours }.
local DUR_GLOBALS = { "AUCTION_DURATION_ONE", "AUCTION_DURATION_TWO", "AUCTION_DURATION_THREE" }
local OWNED_WINDOW = 120                     -- seconds after a post in which the newest auction is that post

local function durRec(code)
  local db = GoldIntelDB
  db.durations = type(db.durations) == "table" and db.durations or {}
  db.durations[code] = type(db.durations[code]) == "table" and db.durations[code] or {}
  return db.durations[code]
end

function ns.hoursFromLabel(text)
  if type(text) ~= "string" or ns.isSecret(text) then return nil end
  local n = tonumber(string.match(text, "(%d+)"))
  if n and n >= 1 and n <= 168 then return n end
  return nil
end

function ns.readDurationLabels()
  local n = 0
  for code, g in ipairs(DUR_GLOBALS) do
    local h = ns.hoursFromLabel(_G[g])
    if h then
      local r = durRec(code)
      if r.label ~= h then r.label = h; r.t = ns.now() end
      n = n + 1
    end
  end
  return n
end

-- your owned auctions as the client lists them now: { [auctionID] = true, n = count }, or nil
local function ownedList()
  local A = C_AuctionHouse
  if not (A and A.GetNumOwnedAuctions and A.GetOwnedAuctionInfo) then return nil end
  local okN, n = pcall(A.GetNumOwnedAuctions)
  if not okN or not num(n) then return nil end
  local list = {}
  for i = 1, n do
    local ok, a = pcall(A.GetOwnedAuctionInfo, i)
    if ok and type(a) == "table" and num(a.auctionID) then list[#list + 1] = a end
  end
  return list
end
function ns.ownedAuctionIds()
  local list = ownedList()
  if not list then return nil end
  local ids = { n = #list }
  for _, a in ipairs(list) do ids[a.auctionID] = true end
  return ids
end

-- After a post: the auction that is that post gives the hours (its seconds left, rounded up). That is
-- the id AUCTION_HOUSE_AUCTION_CREATED named, else the one auction of the item that was not in the
-- owned list before the post (GB-034). An older auction, a rejected post or two new candidates measure
-- nothing. A reading that contradicts the label (or an earlier reading) needs a second agreeing sample.
function ns.learnDurationFromOwned()
  local p = dep.lastPost
  if not p or GetTime() - p.at > OWNED_WINDOW then return nil end
  local list = ownedList()
  if not list then return nil end
  local hit
  if p.created then
    for _, a in ipairs(list) do if a.auctionID == p.created then hit = a end end
  elseif p.before then
    for _, a in ipairs(list) do
      local item = a.itemKey and num(a.itemKey.itemID)
      if item == p.id and not p.before[a.auctionID] then
        if hit then return nil end                       -- two new auctions of the item: can't tell which
        hit = a
      end
    end
  end
  local secs = hit and num(hit.timeLeftSeconds)
  local item = hit and hit.itemKey and num(hit.itemKey.itemID)
  if not secs or secs <= 0 or item ~= p.id or hit.status == 1 then return nil end
  local h = math.ceil(secs / 3600)
  if h < 1 or h > 168 then return nil end
  local r = durRec(p.dur)
  dep.lastPost = nil
  local known = r.owned or r.label
  if known and known ~= h then
    if r.cand == h then r.cand = nil                     -- the second agreeing sample: accept it
    else r.cand = h; return nil end
  else
    r.cand = nil
  end
  r.owned, r.t = h, ns.now()
  return h
end
ns.on("OWNED_AUCTIONS_UPDATED", function() pcall(ns.learnDurationFromOwned) end)
-- the client names the new auction (retail passes its id; Forever's payload UNVERIFIED, C-01)
ns.on("AUCTION_HOUSE_AUCTION_CREATED", function(_, auctionID)
  local p = dep.lastPost
  if p and num(auctionID) and not p.created then p.created = auctionID end
end)
ns.on("ADDON_LOADED", function(_, name) if name == ns.ADDON then pcall(ns.readDurationLabels) end end)

-- the app's duration table (GoldIntelData.durations: { h = {..}, src }), else what was seen here
function ns.durationHours(code)
  local f = type(GoldIntelData) == "table" and type(GoldIntelData.durations) == "table" and GoldIntelData.durations
  local h = f and type(f.h) == "table" and f.h[code]
  if type(h) == "number" then return h, f.src ~= "assumed" end
  local r = GoldIntelDB.durations and GoldIntelDB.durations[code]
  if type(r) == "table" and (r.owned or r.label) then return r.owned or r.label, r.owned ~= nil end
  return nil, false
end

ns.on("AUCTION_HOUSE_SHOW", function()
  C_Timer.After(2, function() if ns.scan and ns.scan.ahOpen then pcall(ns.quoteBagDeposits) end end)
end)

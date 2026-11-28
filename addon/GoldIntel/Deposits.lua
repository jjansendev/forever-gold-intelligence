-- Learn the AH deposit in game. Read-only: asks the client what a posting would cost, and notes what
-- your gold dropped by right after you post. Never posts, never needs a key press.
--   * at the AH (once per visit, spread over frames): each item stack in your bags, 12/24/48 h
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
ns.on("ADDON_LOADED", function(_, name) if name == "GoldIntel" then pcall(ns.pruneDeposits) end end)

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
    if ok and num(st) then return st == ((Enum.ItemCommodityStatus and Enum.ItemCommodityStatus.Commodity) or 2) end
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

ns.on("AUCTION_HOUSE_SHOW", function()
  C_Timer.After(2, function() if ns.scan and ns.scan.ahOpen then pcall(ns.quoteBagDeposits) end end)
end)

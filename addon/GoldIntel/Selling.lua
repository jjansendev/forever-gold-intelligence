-- Working the Auction House: Post next, Cancel next, Buy, Search next.
-- Every action that changes anything is ONE press of a button or of your key binding (Blizzard
-- requires a key or mouse press for each post, buy and cancel, and so does Gold Intel: nothing here
-- runs on a timer). Prices follow your posting rules from the app (Posting Rules page, sent in
-- GoldIntelData.lua as `post`); without them the defaults below apply.
--   Post next    posts the next item in your bags at its rule price. If that item's price isn't
--                fresh (searched or scanned in the last 2 minutes), the press searches it first and
--                the next press posts.
--   Cancel next  cancels your next auction that someone undercut or matched, but only when your rules
--                would repost it lower (never below your min).
--   Buy          after you click a Deals/Flips/Shopping row (which searches it): buys what's listed at
--                or under the target. Commodities: a quote, then Confirm (the game re-checks the
--                price; a higher quote than your target is cancelled). Gear: one auction per press.
--                A buy over your confirm share of gold (default 10%) asks for one more press.
local _, ns = ...
local D = ns.data
local A = ns.ah

local S = { posted = {}, skipped = {}, pending = nil, buy = nil, owned = {}, cancelled = {}, used = {} }
ns.sell = S

local FRESH = 120                          -- seconds a search/scan price counts as current for posting
local DEFAULT_RULE = { min = 70, normal = 100, max = 300, mode = "match", below = "hold", keep = 0, cap = 0, dur = 2,
                       craft_floor = true, max_expires = 3, ignore_short = true, cost_floor = true }

local function num(v) if type(v) == "number" and not ns.isSecret(v) then return v end end

-- ── rules ──────────────────────────────────────────────────────────────────
function ns.ruleFor(itemID)
  local r = {}
  for k, v in pairs(DEFAULT_RULE) do r[k] = v end
  local P = D.ok() and type(GoldIntelData.post) == "table" and GoldIntelData.post or nil
  local function merge(t) if type(t) == "table" then for k, v in pairs(t) do r[k] = v end end end
  if GoldIntelDB.settings.undercut1c then r.mode = "undercut" end        -- until you set rules in the app
  if P then
    merge(P.d)
    local cat = GoldIntelDB.items[itemID]
    if cat and cat.cls and P.c then merge(P.c[cat.cls]) end
    if P.i then merge(P.i[itemID]) end
  end
  return r
end

local function step() return 1 end          -- undercut by 1 copper
local function silver(p) return math.max(1, math.floor(p)) end

-- Seconds since this item's price was last read at this house (a search, or a full scan this visit).
function ns.priceAge(itemID)
  local best
  local r = A.results[itemID]
  if r and r.t then best = ns.now() - r.t end
  local b = A.browseAt and A.browseAt[itemID]
  if b and (not best or ns.now() - b < best) then best = ns.now() - b end
  if A.fullAt then
    local a = ns.now() - A.fullAt
    if not best or a < best then best = a end
  end
  return best
end

-- Lowest price someone else lists the item at here (nil: nobody, or not read yet), and its age.
function ns.lowestOther(itemID)
  return A.others[itemID], ns.priceAge(itemID)
end

-- Posting v2: the price to match or undercut, ignoring other sellers' auctions with SHORT time left
-- when your rule says so (they expire before anyone buys yours). nil = nobody else, or not read.
function ns.postLowest(itemID, rule)
  rule = rule or ns.ruleFor(itemID)
  if rule.ignore_short and A.othersLong[itemID] ~= nil then
    return A.othersLong[itemID] or nil, ns.priceAge(itemID)
  end
  return A.others[itemID], ns.priceAge(itemID)
end

-- true when the last search's only cheaper competitors were about to expire (so they were ignored)
function ns.ignoredShort(itemID)
  local rule = ns.ruleFor(itemID)
  return rule.ignore_short and (A.othersShort[itemID] or 0) > 0 and A.others[itemID] ~= nil
     and (A.othersLong[itemID] == false or A.others[itemID] < A.othersLong[itemID]) or false
end

-- Expiries in a row since your last sale of the item: the app's count (all characters, as of its
-- data file) plus the auction mail this account read since then.
function ns.expireStreak(itemID)
  local base = D.ok() and type(GoldIntelData.xs) == "table" and tonumber(GoldIntelData.xs[itemID]) or 0
  local since = D.ok() and tonumber(GoldIntelData.t) or 0
  local ev = {}
  for _, c in pairs(GoldIntelDB.characters or {}) do
    for _, r in ipairs(type(c.returns) == "table" and c.returns or {}) do
      if r.id == itemID and r.why == "expired" and (r.t or 0) > since then ev[#ev + 1] = { t = r.t, x = true } end
    end
    for _, r in ipairs(type(c.sales) == "table" and c.sales or {}) do
      if r.id == itemID and (r.t or 0) > since then ev[#ev + 1] = { t = r.t, x = false } end
    end
  end
  table.sort(ev, function(a, b) return a.t < b.t end)
  local n = base
  for _, e in ipairs(ev) do if e.x then n = n + 1 else n = 0 end end
  return n
end

-- Your cost basis for the item (Flip/Craft Tracker, from the app): { cost, dep, src } per unit.
function ns.costBasis(itemID)
  local raw = D.ok() and type(GoldIntelData.cb) == "table" and GoldIntelData.cb[itemID]
  if type(raw) ~= "string" then return nil end
  local c, d, s = string.match(raw, "^(%d+),(%d+),(%a)")
  if not c then return nil end
  return { cost = tonumber(c), dep = tonumber(d), src = s == "c" and "craft" or "flip" }
end

local CUT = { neutral = 0.15, horde = 0.05, alliance = 0.05 }
-- Lowest unit price that returns the cost basis plus the deposit you paid after this house's cut.
function ns.costFloor(itemID, kind)
  local cb = ns.costBasis(itemID)
  if not cb or cb.cost <= 0 then return nil end
  local cut = CUT[kind or D.currentKind()] or 0.15
  return math.ceil((cb.cost + cb.dep) / (1 - cut)), cb
end

-- What to do with one unit of the item here: { action = "post"|"hold", price, why, rule }
function ns.sellPrice(itemID, lowest)
  local rule = ns.ruleFor(itemID)
  if rule.hold then return { action = "hold", why = "your rule: never post", rule = rule } end
  local streak = (rule.max_expires or 0) > 0 and ns.expireStreak(itemID) or 0
  if (rule.max_expires or 0) > 0 and streak >= rule.max_expires then
    return { action = "hold", rule = rule, expired = streak,
             why = string.format("expired %d times in a row: not reposting (your rule: stop after %d; a sale resets it)",
                                 streak, rule.max_expires) }
  end
  local e = D.item(itemID) or {}
  local usual = e.med or e.mv
  local cat = GoldIntelDB.items[itemID]
  local vendor = cat and cat.sell or 0
  local function amt(pct, c)
    if rule[c] then return rule[c] end
    return usual and math.floor(usual * rule[pct] / 100) or nil
  end
  local lo, normal, hi = amt("min", "min_c"), amt("normal", "normal_c"), amt("max", "max_c")
  local craft = rule.craft_floor and D.craftFor and D.craftFor(itemID) or nil
  local cf, cb = nil, nil
  if rule.cost_floor then cf, cb = ns.costFloor(itemID) end
  local floor = math.max(vendor + 1, craft and craft.cost or 0, lo or 0, cf or 0)
  if not lowest then
    if not normal then return { action = "hold", why = "no price to go on yet: search it first", rule = rule } end
    return { action = "post", price = math.max(floor, silver(normal)), why = "nobody else lists it: your normal price", rule = rule }
  end
  local target = rule.mode == "undercut" and (lowest - step(lowest)) or lowest
  if hi and target > hi then return { action = "post", price = math.max(floor, silver(hi)), why = "cheapest is above your max: max price", rule = rule } end
  if target < floor then
    if cf and cf >= floor then
      return { action = "hold", rule = rule, floor = cf,
               why = "cheapest (" .. ns.money(lowest) .. ") is under your " .. (cb.src == "craft" and "craft" or "buy")
                     .. " cost + fees (" .. ns.money(cf) .. "): hold. Turn off the cost floor in the app to override." }
    end
    if rule.below == "min" and lo then return { action = "post", price = floor, why = "cheapest is under your min: min price", rule = rule } end
    return { action = "hold", why = "cheapest (" .. ns.money(lowest) .. ") is under your min (" .. ns.money(floor) .. "): hold", rule = rule }
  end
  return { action = "post", price = target, rule = rule,
           why = rule.mode == "undercut" and "one step under the cheapest listing" or "matches the cheapest listing" }
end

-- ── your bags ──────────────────────────────────────────────────────────────
-- itemID -> { have, slots = { {bag, slot, count} } } for items you could sell
function ns.sellableBags()
  local out = {}
  for bag = 0, (NUM_BAG_SLOTS or 4) + 1 do
    local okN, slots = ns.safe(C_Container.GetContainerNumSlots, bag)
    if okN and num(slots) then
      for slot = 1, slots do
        local ok, info = ns.safe(C_Container.GetContainerItemInfo, bag, slot)
        if ok and type(info) == "table" and num(info.itemID) and not info.isBound and not info.hasNoValue
           and not info.isLocked and (info.quality or 1) > 0 and not S.used[bag * 100 + slot] then
          local e = out[info.itemID] or { have = 0, slots = {} }
          e.have = e.have + (info.stackCount or 1)
          table.insert(e.slots, { bag = bag, slot = slot, count = info.stackCount or 1 })
          out[info.itemID] = e
        end
      end
    end
  end
  return out
end

local function isCommodity(loc, itemID)
  if C_AuctionHouse.GetItemCommodityStatus and loc then
    local ok, st = ns.safe(C_AuctionHouse.GetItemCommodityStatus, loc)
    if ok and num(st) then return st == ((Enum.ItemCommodityStatus and Enum.ItemCommodityStatus.Commodity) or 2) end
  end
  local cat = GoldIntelDB.items[itemID]
  return cat and (cat.stack or 1) > 1
end

-- Rows for the Sell tab: what's in your bags, with what Post next would do.
function ns.sellRows()
  local rows = {}
  for id, b in pairs(ns.sellableBags()) do
    local e = D.item(id)
    if e or A.others[id] or A.results[id] then
      local rule = ns.ruleFor(id)
      local qty = b.have - (rule.keep or 0)
      if rule.cap and rule.cap > 0 then qty = math.min(qty, rule.cap - (S.posted[id] or 0)) end
      if qty > 0 then
        local lowest, age = ns.postLowest(id, rule)
        local p = ns.sellPrice(id, lowest)
        local fresh = age and age <= FRESH
        rows[#rows + 1] = { id = id, qty = qty, have = b.have, plan = p, fresh = fresh, skipped = S.skipped[id],
                            value = (p.price or 0) * qty }
      end
    end
  end
  table.sort(rows, function(a, b)
    if (a.plan.action == "post") ~= (b.plan.action == "post") then return a.plan.action == "post" end
    if a.value ~= b.value then return a.value > b.value end
    return a.id < b.id
  end)
  return rows
end

-- ── Post next ──────────────────────────────────────────────────────────────
local function postOne(row)
  local id = row.id
  local b = ns.sellableBags()[id]
  if not b then return false, "not in your bags any more" end
  local slot = b.slots[1]
  local loc = ItemLocation and ItemLocation.CreateFromBagAndSlot and ItemLocation:CreateFromBagAndSlot(slot.bag, slot.slot)
  if not loc then return false, "this client can't post from an addon" end
  local price = row.plan.price
  local dur = row.plan.rule.dur or 2
  local commodity = isCommodity(loc, id)
  local qty = commodity and math.min(row.qty, slot.count) or 1
  local ok, err
  if commodity then
    ok, err = ns.safe(C_AuctionHouse.PostCommodity, loc, dur, qty, price)
  else
    ok, err = ns.safe(C_AuctionHouse.PostItem, loc, dur, 1, nil, price)
  end
  if not ok then return false, tostring(err) end
  S.posted[id] = (S.posted[id] or 0) + qty
  S.used[slot.bag * 100 + slot.slot] = true      -- until the bags update, don't pick this slot again
  S.last = { what = "post", id = id, qty = qty, price = price, t = ns.now() }
  return true, string.format("Posted %dx %s at %s each.", qty, ns.itemName(id), ns.money(price))
end

function ns.postNext()
  if not ns.scan.ahOpen then return ns.print("Open the Auction House first.") end
  local rows = ns.sellRows()
  local row
  -- the Sell page's search and chips pick a group to post (ns.sellFilter); one press per post
  for _, r in ipairs(rows) do
    if r.plan.action == "post" and not r.skipped and (not ns.sellFilter or ns.sellFilter(r)) then row = r; break end
  end
  if not row then
    S.message = "Nothing to post: everything is posted, held by your rules or skipped."
    ns.emit("AHPANEL")
    return
  end
  if not row.fresh then
    S.pending = { what = "post", id = row.id }
    A.search(row.id)                       -- this press is the search; the next one posts
    S.message = "Checking " .. ns.itemName(row.id) .. "'s price... press again to post."
    ns.emit("AHPANEL")
    return
  end
  local ok, msg = postOne(row)
  S.pending = nil
  S.message = msg
  if not ok then S.message = "Couldn't post " .. ns.itemName(row.id) .. ": " .. msg end
  ns.emit("AHPANEL")
end

function ns.skipNext()
  for _, r in ipairs(ns.sellRows()) do
    if r.plan.action == "post" and not r.skipped and (not ns.sellFilter or ns.sellFilter(r)) then
      S.skipped[r.id] = true
      S.message = "Skipped " .. ns.itemName(r.id) .. " for this visit."
      break
    end
  end
  ns.emit("AHPANEL")
end

-- ── Cancel next ────────────────────────────────────────────────────────────
-- Your auctions with their ids (OWNED_AUCTIONS_UPDATED), for cancelling.
ns.on("OWNED_AUCTIONS_UPDATED", function()
  local okN, n = ns.safe(C_AuctionHouse.GetNumOwnedAuctions)
  if not okN or not num(n) then return end
  local list = {}
  for i = 1, n do
    local ok, a = ns.safe(C_AuctionHouse.GetOwnedAuctionInfo, i)
    if ok and type(a) == "table" and num(a.auctionID) and a.itemKey and num(a.itemKey.itemID) and a.status ~= 1 then
      local qty = num(a.quantity) or 1
      local total = num(a.buyoutAmount)
      if total and total > 0 then
        -- the item key's commodity flag says whether buyoutAmount is per unit or for the stack
        local unit = total
        local okK, info = ns.safe(C_AuctionHouse.GetItemKeyInfo, a.itemKey)
        if not (okK and type(info) == "table" and info.isCommodity) and qty > 1 then unit = math.floor(total / qty) end
        list[#list + 1] = { auctionID = a.auctionID, id = a.itemKey.itemID, qty = qty, unit = unit }
      end
    end
  end
  S.owned = list
  -- your cheapest listing of each item, from the auctions themselves (not only from searches/scans)
  local lowestMine = {}
  for _, a in ipairs(list) do
    if not lowestMine[a.id] or a.unit < lowestMine[a.id] then lowestMine[a.id] = a.unit end
  end
  S.ownedMin = lowestMine
  for id, u in pairs(lowestMine) do A.mine[id] = u end
  for id in pairs(A.mine) do if not lowestMine[id] then A.mine[id] = nil end end   -- sold, cancelled or expired
  A.undercuts = ns.computeUndercuts(A.mine, A.others)
  ns.emit("AHPANEL")
end)

-- Browsing (the sniper's rounds, or any browse) shows each item's cheapest price: enough to see
-- that someone went under you without a search. A tie at your exact price doesn't show this way.
A.browseAt, A.browseOnly = A.browseAt or {}, A.browseOnly or {}
function ns.noteBrowse(id, price, owner)
  local mine = S.ownedMin and S.ownedMin[id]
  if not mine then return end
  if price < mine then
    A.others[id], A.browseAt[id], A.browseOnly[id] = price, ns.now(), nil
    A.othersLong[id], A.othersShort[id] = nil, nil     -- a browse shows no time left: use its price
  elseif owner then
    A.others[id], A.browseAt[id], A.browseOnly[id] = nil, ns.now(), true
    A.othersLong[id], A.othersShort[id] = nil, nil
  else
    return
  end
  A.undercuts = ns.computeUndercuts(A.mine, A.others)
end

local CHECK_AGE = 15 * 60
-- Every item you have listed, with what's known about the competition:
-- state = "undercut" | "matched" | "lowest" | "unchecked"
function ns.mineRows()
  local by, order = {}, {}
  for _, a in ipairs(S.owned) do
    if not S.cancelled[a.auctionID] then
      local g = by[a.id]
      if not g then g = { id = a.id, qty = 0, unit = a.unit, auctions = 0 }; by[a.id] = g; order[#order + 1] = g end
      g.qty, g.auctions = g.qty + a.qty, g.auctions + 1
      if a.unit < g.unit then g.unit = a.unit end
    end
  end
  for _, g in ipairs(order) do
    local lowest, age = ns.lowestOther(g.id)
    g.lowest, g.age = lowest, age
    if not age or age > CHECK_AGE then g.state = "unchecked"
    elseif lowest and lowest < g.unit then g.state = "undercut"
    elseif lowest and lowest == g.unit then g.state = "matched"
    else g.state = "lowest"; g.browse = A.browseOnly[g.id] end
  end
  local rank = { undercut = 1, matched = 2, unchecked = 3, lowest = 4 }
  table.sort(order, function(a, b)
    if rank[a.state] ~= rank[b.state] then return rank[a.state] < rank[b.state] end
    if a.state == "unchecked" and (a.age or -1) ~= (b.age or -1) then return (a.age or math.huge) > (b.age or math.huge) end
    return a.id < b.id
  end)
  return order
end

-- One search per press: the listed item whose price was read longest ago (or never).
function ns.checkNext()
  if not ns.scan.ahOpen then return ns.print("Open the Auction House first.") end
  local todo = {}
  for _, g in ipairs(ns.mineRows()) do if g.state == "unchecked" then todo[#todo + 1] = g end end
  if #todo == 0 then
    S.message = #S.owned == 0 and "You have no auctions listed here." or "All your listings were checked in the last 15 minutes."
    return ns.emit("AHPANEL")
  end
  local g = todo[1]
  A.search(g.id)
  S.message = string.format("Checking %s (%d left to check).", ns.itemName(g.id), #todo - 1)
  ns.emit("AHPANEL")
end
function ns.uncheckedCount()
  local n = 0
  for _, g in ipairs(ns.mineRows()) do if g.state == "unchecked" then n = n + 1 end end
  return n
end

-- Your auctions worth cancelling now: undercut or matched, and your rules would repost lower (not
-- under min). Biggest gap first.
function ns.cancelRows()
  local rows = {}
  for _, a in ipairs(S.owned) do
    if not S.cancelled[a.auctionID] then
      local lowest, age = ns.postLowest(a.id)          -- auctions about to expire don't make you cancel
      if lowest and age and age <= 15 * 60 and lowest <= a.unit then   -- read in the last 15 minutes
        local p = ns.sellPrice(a.id, lowest)
        if p.action == "post" and p.price < a.unit then
          rows[#rows + 1] = { auctionID = a.auctionID, id = a.id, qty = a.qty, unit = a.unit, lowest = lowest, repost = p.price,
                              tie = lowest == a.unit }
        end
      end
    end
  end
  table.sort(rows, function(x, y)
    local gx, gy = (x.unit - x.lowest) * x.qty, (y.unit - y.lowest) * y.qty
    if gx ~= gy then return gx > gy end
    return x.auctionID < y.auctionID
  end)
  return rows
end

function ns.cancelCost(auctionID)
  if not C_AuctionHouse.GetCancelCost then return nil end
  local ok, c = ns.safe(C_AuctionHouse.GetCancelCost, auctionID)
  return ok and num(c) or nil
end

function ns.cancelNext()
  if not ns.scan.ahOpen then return ns.print("Open the Auction House first.") end
  local row = ns.cancelRows()[1]
  if not row and ns.uncheckedCount() > 0 then return ns.checkNext() end
  if not row then
    S.message = "Nothing to cancel: none of your auctions is undercut by a price your rules would follow."
    ns.emit("AHPANEL")
    return
  end
  local ok, err = ns.safe(C_AuctionHouse.CancelAuction, row.auctionID)
  if ok then
    S.cancelled[row.auctionID] = true
    local cost = ns.cancelCost(row.auctionID)
    S.message = string.format("Cancelled %s (%s each%s). It comes back by mail; repost at %s.", ns.itemName(row.id),
      ns.money(row.unit), cost and cost > 0 and (", cancel cost " .. ns.money(cost)) or "", ns.money(row.repost))
  else
    S.message = "Couldn't cancel: " .. tostring(err)
  end
  ns.emit("AHPANEL")
end

-- ── Buy ────────────────────────────────────────────────────────────────────
-- Gear listings from the last item search (auction ids), for buying one at a time.
S.itemListings = {}
ns.on("ITEM_SEARCH_RESULTS_UPDATED", function(_, itemKey)
  if type(itemKey) ~= "table" or not num(itemKey.itemID) then return end
  local okN, n = ns.safe(C_AuctionHouse.GetNumItemSearchResults, itemKey)
  if not okN or not num(n) then return end
  local list = {}
  for i = 1, math.min(n, 500) do
    local ok, info = ns.safe(C_AuctionHouse.GetItemSearchResultInfo, itemKey, i)
    if ok and type(info) == "table" and num(info.auctionID) and num(info.buyoutAmount) and info.buyoutAmount > 0
       and not info.containsOwnerItem then
      list[#list + 1] = { auctionID = info.auctionID, buyout = info.buyoutAmount, qty = num(info.quantity) or 1, key = itemKey }
    end
  end
  table.sort(list, function(a, b) return a.buyout / a.qty < b.buyout / b.qty end)
  S.itemListings[itemKey.itemID] = list
end)

local function confirmShare() return (GoldIntelDB.settings.buyConfirmPct or 10) / 100 end

-- What Buy would do for the current target: { kind, qty, cost, unit } or nil
function ns.buyPlan()
  local t = A.target
  if not t or not t.max then return nil end
  local r = A.results[t.id]
  if not r or not r.t or ns.now() - r.t > FRESH then return nil end
  local want = t.want
  if want and want <= 0 then return nil end           -- you have what you came for
  local items = S.itemListings[t.id]
  if items and #items > 0 then
    for _, l in ipairs(items) do
      if not l.bought and l.buyout / l.qty <= t.max then
        return { kind = "item", id = t.id, listing = l, qty = l.qty, cost = l.buyout, unit = math.floor(l.buyout / l.qty) }
      end
    end
    return nil
  end
  if r.under and r.under > 0 then
    local qty = want and math.min(want, r.under) or r.under
    local cost = qty < r.under and math.floor(r.cost * qty / r.under) or r.cost
    return { kind = "commodity", id = t.id, qty = qty, cost = cost, unit = math.floor(cost / qty) }
  end
  return nil
end

function ns.buyNext()
  if not ns.scan.ahOpen then return ns.print("Open the Auction House first.") end
  local b = S.buy
  -- second press for a commodity: confirm the quote
  if b and b.state == "quoted" then
    if b.needsOk and not b.ok then
      b.ok = true
      S.message = string.format("That's %s (%d%% of your gold). Press once more to buy.", ns.money(b.total), math.floor(b.total / math.max(1, GetMoney()) * 100))
      return ns.emit("AHPANEL")
    end
    local ok, err = ns.safe(C_AuctionHouse.ConfirmCommoditiesPurchase, b.id, b.qty)
    S.buy = { state = "buying", id = b.id, qty = b.qty, total = b.total }
    if not ok then S.buy = nil; S.message = "Couldn't buy: " .. tostring(err) end
    return ns.emit("AHPANEL")
  end
  if b and (b.state == "quoting" or b.state == "buying") then
    S.message = "Waiting for the Auction House..."
    return ns.emit("AHPANEL")
  end
  local plan = ns.buyPlan()
  if not plan then
    S.message = A.target and "Nothing listed at or under the target right now." or "Click a Deals, Flips or Shopping row first."
    return ns.emit("AHPANEL")
  end
  if plan.kind == "commodity" then
    local ok, err = ns.safe(C_AuctionHouse.StartCommoditiesPurchase, plan.id, plan.qty)
    if not ok then S.message = "Couldn't get a quote: " .. tostring(err); return ns.emit("AHPANEL") end
    S.buy = { state = "quoting", id = plan.id, qty = plan.qty, max = A.target.max, expect = plan.cost }
    S.message = "Getting the price for " .. plan.qty .. "x " .. ns.itemName(plan.id) .. "..."
    return ns.emit("AHPANEL")
  end
  -- gear: one auction per press; a big one needs an extra press
  local l = plan.listing
  if l.buyout >= GetMoney() * confirmShare() and S.confirmItem ~= l.auctionID then
    S.confirmItem = l.auctionID
    S.message = string.format("%s costs %s (%d%% of your gold). Press once more to buy.", ns.itemName(plan.id), ns.money(l.buyout),
      math.floor(l.buyout / math.max(1, GetMoney()) * 100))
    return ns.emit("AHPANEL")
  end
  local ok, err = ns.safe(C_AuctionHouse.PlaceBid, l.auctionID, l.buyout)
  if ok then
    l.bought = true
    S.confirmItem = nil
    if ns.cartNoteBought then ns.cartNoteBought(plan.id, l.qty) end
    if A.target and A.target.id == plan.id and A.target.want then A.target.want = math.max(0, A.target.want - l.qty) end
    S.message = string.format("Bought %s for %s.", ns.itemName(plan.id), ns.money(l.buyout))
  else
    S.message = "Couldn't buy: " .. tostring(err)
  end
  ns.emit("AHPANEL")
end

-- The game's quote for a commodity purchase: never accept more than the target allows.
ns.on("COMMODITY_PRICE_UPDATED", function(_, unitPrice, totalPrice)
  local b = S.buy
  if not b or b.state ~= "quoting" then return end
  unitPrice, totalPrice = num(unitPrice), num(totalPrice)
  if not unitPrice or not totalPrice then return end
  if unitPrice > b.max * 1.0001 and totalPrice > b.max * b.qty then
    ns.safe(C_AuctionHouse.CancelCommoditiesPurchase)
    S.buy = nil
    S.message = string.format("Cancelled: the price went up to %s each (your target %s). Someone bought the cheap ones.",
      ns.money(unitPrice), ns.money(b.max))
    return ns.emit("AHPANEL")
  end
  b.state, b.total, b.unit = "quoted", totalPrice, unitPrice
  b.needsOk = totalPrice >= GetMoney() * confirmShare()
  S.message = string.format("%dx %s for %s (%s each). Press Buy again to confirm.", b.qty, ns.itemName(b.id), ns.money(totalPrice), ns.money(unitPrice))
  ns.emit("AHPANEL")
end)

local function bought(ok)
  local b = S.buy
  if not b then return end
  S.buy = nil
  S.message = ok and string.format("Bought %dx %s.", b.qty, ns.itemName(b.id)) or "The purchase didn't go through (sold out or price changed)."
  if ok and A.target and A.target.id == b.id and A.target.want then A.target.want = math.max(0, A.target.want - b.qty) end
  if ok and ns.cartNoteBought then ns.cartNoteBought(b.id, b.qty) end
  ns.emit("AHPANEL")
end
ns.on("COMMODITY_PURCHASE_SUCCEEDED", function() bought(true) end)
ns.on("COMMODITY_PURCHASE_FAILED", function() bought(false) end)

-- ── Search next (one search per press, round your watch items) ─────────────
function ns.searchNext()
  if not ns.scan.ahOpen then return ns.print("Open the Auction House first.") end
  local items = A.quickList()
  if #items == 0 then S.message = "Nothing to search: add items to your watchlist or shopping list in the app."; return ns.emit("AHPANEL") end
  S.searchIdx = ((S.searchIdx or 0) % #items) + 1
  local id = items[S.searchIdx]
  local max = A.targetFor and A.targetFor(id) or nil
  A.search(id, max)
  if A.target then A.target.want = A.wantFor and A.wantFor(id) or nil end
  S.message = string.format("Searching %s (%d of %d)%s", ns.itemName(id), S.searchIdx, #items, max and (", target " .. ns.money(max)) or "")
  ns.emit("AHPANEL")
end

-- ── one key for everything: what "Next" does on the current tab ────────────
function ns.nextAction()
  local tab = A.currentTab and A.currentTab() or "Deals"
  if tab == "Sell" then return ns.postNext() end
  if tab == "Mine" then return ns.cancelNext() end
  if tab == "Snipe" then return ns.sniperNext() end
  if S.buy or ns.buyPlan() then return ns.buyNext() end
  return ns.searchNext()
end

-- Key bindings (Bindings.xml): each key press is a real hardware event.
function GoldIntel_NextAction() ns.nextAction() end
function GoldIntel_PostNext() ns.postNext() end
function GoldIntel_CancelNext() ns.cancelNext() end
function GoldIntel_BuyNext() ns.buyNext() end
function GoldIntel_SearchNext() ns.searchNext() end
BINDING_HEADER_GOLDINTEL = "Gold Intel"
BINDING_NAME_GOLDINTEL_NEXT = "Next action (post, cancel, buy or search)"
BINDING_NAME_GOLDINTEL_POST = "Post next"
BINDING_NAME_GOLDINTEL_CANCEL = "Cancel next undercut (or check your next listing)"
BINDING_NAME_GOLDINTEL_BUY = "Buy / confirm"
BINDING_NAME_GOLDINTEL_SEARCH = "Search next watched item"

ns.on("AUCTION_HOUSE_SHOW", function()
  S.posted, S.skipped, S.cancelled, S.used, S.pending, S.buy, S.message = {}, {}, {}, {}, nil, nil, nil
end)
ns.on("BAG_UPDATE_DELAYED", function() S.used = {} end)
ns.on("AUCTION_HOUSE_CLOSED", function()
  if S.buy and S.buy.state == "quoted" then ns.safe(C_AuctionHouse.CancelCommoditiesPurchase) end
  S.buy = nil
end)

-- A search we started for Post next came back: say so (the next press posts).
ns.listen("AHPANEL", function()
  local p = S.pending
  if p and p.what == "post" and A.results[p.id] and ns.now() - (A.results[p.id].t or 0) <= FRESH and not p.told then
    p.told = true
    local lowest = ns.lowestOther(p.id)
    local sp = ns.sellPrice(p.id, lowest)
    S.message = sp.action == "post" and string.format("%s: post at %s (%s). Press again.", ns.itemName(p.id), ns.money(sp.price), sp.why)
      or (ns.itemName(p.id) .. ": " .. sp.why .. ". Press again for the next item.")
  end
end)

-- Working the Auction House: Post next, Cancel next, Buy, Search next.
-- Every AH request is ONE press of a button or of your key binding, one request per press (Press.lua):
-- nothing here runs on a timer. Posts, cancels and gear buys count only when the AH confirms them
-- (AUCTION_HOUSE_AUCTION_CREATED, AUCTION_CANCELED, AUCTION_HOUSE_PURCHASE_COMPLETED); an error event or
-- no answer within 15 s says so and counts nothing. A post the AH asks you to confirm
-- (needsConfirmation / AUCTION_HOUSE_POST_WARNING) waits for one more press. Prices follow your posting rules from the app (Posting Rules page, sent in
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

local S = { posted = {}, skipped = {}, pending = nil, buy = nil, owned = {}, cancelled = {}, used = {}, acts = {}, gen = 0 }
ns.sell = S

local FRESH = 120                          -- seconds a search/scan price counts as current for posting
local DEFAULT_RULE = { min = 70, normal = 100, max = 300, mode = "match", below = "hold", keep = 0, cap = 0, dur = 2,
                       craft_floor = true, max_expires = 3, ignore_short = true, cost_floor = true, usual = "median" }

local function num(v) if type(v) == "number" and not ns.isSecret(v) then return v end end

-- ── rules ──────────────────────────────────────────────────────────────────
function ns.ruleFor(itemID)
  local r = {}
  for k, v in pairs(DEFAULT_RULE) do r[k] = v end
  local P = D.ok() and type(GoldIntelData.post) == "table" and GoldIntelData.post or nil
  local function merge(t) if type(t) == "table" then for k, v in pairs(t) do r[k] = v end end end
  if P then merge(P.d) end
  -- the game's "1c under" option until you save Posting Rules in the app (TAB-GAMEA-003: the file's default
  -- rule, written even with no rules saved, always overrode it). Type and item rules still win.
  if GoldIntelDB.settings.undercut1c and not (P and P.set == true) then r.mode = "undercut" end
  if P then
    local cat = GoldIntelDB.items[itemID]
    if cat and cat.cls and P.c then merge(P.c[cat.cls]) end
    if P.i then merge(P.i[itemID]) end
  end
  return r
end

local function step() return 1 end          -- undercut by 1 copper
local function silver(p) return math.max(1, math.floor(p)) end

-- Seconds since this item's price was last read at this house (a search this visit).
function ns.priceAge(itemID)
  local best
  local r = A.results[itemID]
  if r and r.t then best = ns.now() - r.t end
  local b = A.browseAt and A.browseAt[itemID]
  if b and (not best or ns.now() - b < best) then best = ns.now() - b end
  return best
end

-- Lowest price someone else lists the item at here (nil: nobody, or not read yet), and its age.
function ns.lowestOther(itemID)
  ns.pruneKept()                          -- a price kept from Auctionator's scan counts for 15 minutes only
  return A.others[itemID], ns.priceAge(itemID)
end

-- Posting v2: the price to match or undercut, ignoring other sellers' auctions with SHORT time left
-- when your rule says so (they expire before anyone buys yours). nil = nobody else, or not read.
function ns.postLowest(itemID, rule)
  rule = rule or ns.ruleFor(itemID)
  ns.pruneKept()
  if rule.ignore_short and A.othersLong[itemID] ~= nil then
    return A.othersLong[itemID] or nil, ns.priceAge(itemID)
  end
  return A.others[itemID], ns.priceAge(itemID)
end

-- true when the last search's only cheaper competitors were about to expire (so they were ignored)
function ns.ignoredShort(itemID)
  local rule = ns.ruleFor(itemID)
  ns.pruneKept()
  return rule.ignore_short and (A.othersShort[itemID] or 0) > 0 and A.others[itemID] ~= nil
     and (A.othersLong[itemID] == false or A.others[itemID] < A.othersLong[itemID]) or false
end

-- Expiries in a row since your last sale of the item: the app's count (all characters, as of its
-- last import of this account's saves) plus the auction mail this account read after that cut-off.
-- Memoised for every item in one pass over the mail history (GI-037): rebuilt only when the history
-- or the app's data changes (a cheap signature of each character's lists, plus mail events).
local streak = { sig = nil, by = {} }
local function historySig()
  local parts = { tostring(D.ok() and GoldIntelData.t or 0), tostring(D.ok() and GoldIntelData.xs),
                  tostring(ns.ackFor and ns.ackFor(GoldIntelDB) or "") }
  for k, c in pairs(GoldIntelDB.characters or {}) do
    local sl, rl = type(c.sales) == "table" and c.sales or nil, type(c.returns) == "table" and c.returns or nil
    local ls, lr = sl and sl[#sl], rl and rl[#rl]
    parts[#parts + 1] = table.concat({ tostring(k), tostring(sl), sl and #sl or 0, tostring(ls and (ls.rt or ls.t)),
      tostring(rl), rl and #rl or 0, tostring(lr and (lr.rt or lr.t)) }, ":")
  end
  table.sort(parts)
  return table.concat(parts, "|")
end
local function buildStreaks()
  -- the app's count covers this account's mail up to what it imported (the ack's save stamp, GI-069);
  -- the file's own time is the fallback for files without an ack for this account
  local acked = ns.ackFor and ns.ackFor(GoldIntelDB) or nil
  local since = tonumber(acked) or (D.ok() and tonumber(GoldIntelData.t)) or 0
  local ev = {}
  local function add(id, t, x)
    local l = ev[id]
    if not l then l = {}; ev[id] = l end
    l[#l + 1] = { t = t, x = x }
  end
  -- which side counts a mail is decided by when it was READ (rt, the time the save and so the ack are
  -- on), not by its estimated arrival t: an expiry that arrived before the save but was read after it
  -- was counted by neither side (GB-014). Ordered by arrival. Older records without rt: t.
  local function after(r) return (tonumber(r.rt) or tonumber(r.t) or 0) > since end
  for _, c in pairs(GoldIntelDB.characters or {}) do
    for _, r in ipairs(type(c.returns) == "table" and c.returns or {}) do
      if r.id and r.why == "expired" and after(r) then add(r.id, r.t or r.rt, true) end
    end
    for _, r in ipairs(type(c.sales) == "table" and c.sales or {}) do
      if r.id and after(r) then add(r.id, r.t or r.rt, false) end
    end
  end
  local by = {}
  for id, l in pairs(ev) do
    table.sort(l, function(a, b) return a.t < b.t end)
    local n, sold = 0, false
    for _, e in ipairs(l) do if e.x then n = n + 1 else n, sold = 0, true end end
    by[id] = { n = n, sold = sold }
  end
  return by
end
function ns.invalidateStreaks() streak.sig = nil end
function ns.expireStreak(itemID)
  local base = D.ok() and type(GoldIntelData.xs) == "table" and tonumber(GoldIntelData.xs[itemID]) or 0
  local sig = historySig()
  if sig ~= streak.sig then streak.by, streak.sig = buildStreaks(), sig end
  local e = streak.by[itemID]
  if not e then return base end
  return e.sold and e.n or base + e.n
end
for _, ev in ipairs({ "MAIL_INBOX_UPDATE", "MAIL_CLOSED", "MAIL_SHOW" }) do ns.on(ev, ns.invalidateStreaks) end

-- Your cost basis for the item (Flip/Craft Tracker, from the app): { cost, dep, src } per unit. cost and dep
-- may carry decimals (not rounded up to whole copper, GB-058); dep is the EXPECTED unrefunded deposit per unit
-- (deposit x P(expire), decision 6), not the deposit refunded with a sale.
function ns.costBasis(itemID)
  local raw = D.ok() and type(GoldIntelData.cb) == "table" and GoldIntelData.cb[itemID]
  if type(raw) ~= "string" then return nil end
  local c, d, s = string.match(raw, "^(%d+%.?%d*),(%d+%.?%d*),(%a)")
  if not c then return nil end
  return { cost = tonumber(c), dep = tonumber(d), src = s == "c" and "craft" or "flip" }
end

-- Lowest unit price that returns the cost basis after this house's cut, plus the expected deposit loss
-- (not grossed up by the cut: GB-057). Same formula as the app's posting.cost_floor.
function ns.costFloor(itemID, kind)
  local cb = ns.costBasis(itemID)
  if not cb or cb.cost <= 0 then return nil end
  local cut = D.cutRate(kind or D.currentKind())
  return math.ceil(cb.cost / (1 - cut) + cb.dep), cb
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
  -- "usual price": the median (default), or the app's resale value (its sell quote) when the rule
  -- says so and the data file has one for the item; the median otherwise (posting.usual_price)
  local rs = rule.usual == "resale" and e.trust and D.resale(e) or nil
  local usual = (rs and rs.value) or e.med or e.mv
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
  for bag = 0, ns.lastBag() do
    local okN, slots = ns.safe(C_Container.GetContainerNumSlots, bag)
    if okN and num(slots) then
      for slot = 1, slots do
        local ok, info = ns.safe(C_Container.GetContainerItemInfo, bag, slot)
        if ok and type(info) == "table" and num(info.itemID) and not info.isBound and not info.hasNoValue
           and not info.isLocked and (info.quality or 1) > 0 and not S.used[bag * 100 + slot] then
          local e = out[info.itemID] or { have = 0, slots = {} }
          e.have = e.have + (info.stackCount or 1)
          table.insert(e.slots, { bag = bag, slot = slot, count = info.stackCount or 1 })
          -- the bag item's own link (a random suffix shows in the row's tooltip; Tooltip.lua ns.itemTip)
          if not e.link and type(info.hyperlink) == "string" and not ns.isSecret(info.hyperlink) then e.link = info.hyperlink end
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
    -- Unknown (0: the item isn't loaded yet) says nothing: fall through to the catalogue (GB-054)
    local unknown = (Enum.ItemCommodityStatus and Enum.ItemCommodityStatus.Unknown) or 0
    if ok and num(st) and st ~= unknown then return st == ((Enum.ItemCommodityStatus and Enum.ItemCommodityStatus.Commodity) or 2) end
  end
  local cat = GoldIntelDB.items[itemID]
  return cat and (cat.stack or 1) > 1
end

-- Rows for the Sell tab: what's in your bags, with what Post next would do.
function ns.sellRows()
  local rows = {}
  for id, b in pairs(ns.sellableBags()) do
    local e = D.item(id)
    ns.pruneKept()
    if e or A.others[id] or A.results[id] then
      local rule = ns.ruleFor(id)
      local qty = b.have - (rule.keep or 0)
      -- bought to disenchant (a "To disenchant" cart line): never posted (TAB: cart purpose)
      local de = ns.deReserved and math.min(math.max(0, qty), ns.deReserved(id)) or 0
      qty = qty - de
      if rule.cap and rule.cap > 0 then qty = math.min(qty, rule.cap - (S.posted[id] or 0) - ns.pendingPostQty(id)) end
      if qty <= 0 and de > 0 then
        rows[#rows + 1] = { id = id, qty = de, have = b.have, de = de, link = b.link, value = 0, fresh = true,
                            plan = { action = "disenchant", rule = rule,
                                     why = "Bought to disenchant (your cart's To disenchant line): not posted. Disenchant it; the tracker counts it" } }
      end
      if qty > 0 then
        local lowest, age = ns.postLowest(id, rule)
        local p = ns.sellPrice(id, lowest)
        local fresh = age and age <= FRESH
        rows[#rows + 1] = { id = id, qty = qty, have = b.have, plan = p, fresh = fresh, skipped = S.skipped[id], link = b.link,
                            value = (p.price or 0) * qty, de = de > 0 and de or nil }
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

-- ── actions waiting for the server ─────────────────────────────────────────
-- Each sent post / cancel / gear buy waits here until its event confirms it (or an error event, or
-- 15 s without an answer). Only then do counts, the cart and the message change.
local ACT_WAIT = 15
local resolveAct

local function addAct(a)
  a.t = GetTime()
  S.acts[#S.acts + 1] = a
  a.timer = C_Timer.NewTimer(ACT_WAIT, function() a.timer = nil; resolveAct(a, false, "timeout") end)
  return a
end

-- the oldest waiting action that matches
local function findAct(match)
  for i, a in ipairs(S.acts) do if match(a) then return a, i end end
end

function ns.pendingPostQty(id)
  local n = 0
  for _, a in ipairs(S.acts) do if a.what == "post" and a.id == id then n = n + (a.qty or 0) end end
  return n
end

local function postCall(a, confirm)
  local A_ = C_AuctionHouse
  local fn
  if a.commodity then fn = confirm and A_.ConfirmPostCommodity or A_.PostCommodity
  else fn = confirm and A_.ConfirmPostItem or A_.PostItem end
  if confirm and not fn then return false, "this client has no confirm call: post it from Blizzard's sell window" end
  if a.commodity then return ns.ahRequest(confirm and "ConfirmPostCommodity" or "PostCommodity", fn, a.loc, a.dur, a.qty, a.price) end
  return ns.ahRequest(confirm and "ConfirmPostItem" or "PostItem", fn, a.loc, a.dur, 1, nil, a.price)
end

local function askConfirm(a)
  a.state = "confirm"
  S.message = string.format("The AH asks you to confirm %dx %s at %s each (far from the usual price?). Press Post next again to confirm.",
    a.qty, ns.itemName(a.id), ns.money(a.price))
  ns.emit("AHPANEL")
end

-- ── Post next ──────────────────────────────────────────────────────────────
local function postOne(row)
  local id = row.id
  local b = ns.sellableBags()[id]
  if not b then return false, "not in your bags any more" end
  local slot = b.slots[1]
  local loc = ItemLocation and ItemLocation.CreateFromBagAndSlot and ItemLocation:CreateFromBagAndSlot(slot.bag, slot.slot)
  if not loc then return false, "this client can't post from an addon" end
  local commodity = isCommodity(loc, id)
  local a = { what = "post", id = id, loc = loc, bag = slot.bag, slot = slot.slot, price = row.plan.price, dur = row.plan.rule.dur or 2,
              commodity = commodity and true or false, qty = commodity and math.min(row.qty, slot.count) or 1, state = "sent" }
  local ok, needsConfirmation, refused = postCall(a)
  if not ok then return false, refused and ns.refusalText(needsConfirmation) or tostring(needsConfirmation) end
  S.used[slot.bag * 100 + slot.slot] = true      -- until the bags update, don't pick this slot again
  addAct(a)
  if needsConfirmation == true then askConfirm(a); return true, S.message end
  return true, string.format("Posting %dx %s at %s each...", a.qty, ns.itemName(id), ns.money(a.price))
end

function ns.postNext()
  if not ns.scan.ahOpen then return ns.print("Open the Auction House first.") end
  -- a post the AH wants confirmed: this press confirms it
  local c = findAct(function(a) return a.what == "post" and a.state == "confirm" end)
  if c then
    local ok, err, refused = postCall(c, true)
    if ok then
      c.state = "sent"
      S.message = string.format("Confirmed %dx %s at %s each...", c.qty, ns.itemName(c.id), ns.money(c.price))
    else
      S.message = refused and ns.refusalText(err) or ("Couldn't confirm: " .. tostring(err))
    end
    return ns.emit("AHPANEL")
  end
  local rows = ns.sellRows()
  local row
  -- the Sell page's search and chips pick a group to post (ns.sellFilter); one press per post
  for _, r in ipairs(rows) do
    if r.plan.action == "post" and not r.skipped and (not ns.sellFilter or ns.sellFilter(r)) then row = r; break end
  end
  if not row then
    S.message = #S.acts > 0 and "Waiting for the AH to confirm your last action..." or "Nothing to post: everything is posted, held by your rules or skipped."
    ns.emit("AHPANEL")
    return
  end
  if not row.fresh then
    if A.search(row.id) then                -- this press is the search; the next one posts
      S.pending = { what = "post", id = row.id }
      S.message = "Checking " .. ns.itemName(row.id) .. "'s price... press again to post."
    end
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
-- One reader for an owned auction's unit price (ADD-006 / GI-031): for a commodity buyoutAmount is
-- per unit, for an item it is for the stack. Is it a commodity? The item key's info when the client
-- has it cached; else the catalogue's stack size (stackable = commodity); else unknown (nil) and the
-- auction is read again when ITEM_KEY_ITEM_INFO_RECEIVED arrives. (Per-unit vs total for commodities
-- on Forever is UNVERIFIED, C-06.)
function ns.ownedUnit(a)
  -- one reading of buyoutAmount (Data.lua ns.ownedAuctionPrice, GI-031); nil, true = commodity status unknown
  local qty = num(a.quantity) or 1
  local unit, _, known = ns.ownedAuctionPrice(a)
  if not unit then return nil end
  if qty > 1 and not known then return nil, true end
  return unit
end

-- Your auctions with their ids (OWNED_AUCTIONS_UPDATED), for cancelling.
local function readOwned()
  local okN, n = ns.safe(C_AuctionHouse.GetNumOwnedAuctions)
  if not okN or not num(n) then return end
  local list, unsure = {}, 0
  for i = 1, n do
    local ok, a = ns.safe(C_AuctionHouse.GetOwnedAuctionInfo, i)
    if ok and type(a) == "table" and num(a.auctionID) and a.itemKey and num(a.itemKey.itemID) and a.status ~= 1 then
      local unit, pending = ns.ownedUnit(a)
      if unit then
        list[#list + 1] = { auctionID = a.auctionID, id = a.itemKey.itemID, qty = num(a.quantity) or 1, unit = unit }
      elseif pending then
        unsure = unsure + 1                  -- left out until the client knows the item (never a wrong price)
        ns.catalogItem(a.itemKey.itemID)
      end
    end
  end
  S.owned, S.ownedAt, S.ownedUnsure = list, ns.now(), unsure
  S.gen = S.gen + 1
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
end
ns.on("OWNED_AUCTIONS_UPDATED", readOwned)
local rereadOwned = ns.coalesce(function() if (S.ownedUnsure or 0) > 0 then readOwned() end end, 0.3)
ns.on("ITEM_KEY_ITEM_INFO_RECEIVED", function() if (S.ownedUnsure or 0) > 0 then rereadOwned() end end)
ns.on("GET_ITEM_INFO_RECEIVED", function() if (S.ownedUnsure or 0) > 0 then rereadOwned() end end)

-- One press: ask the AH for your auction list (the first My auctions press of a visit).
function ns.queryOwned()
  local ok, err, refused = ns.ahRequest("QueryOwnedAuctions", C_AuctionHouse.QueryOwnedAuctions, {})
  S.message = ok and "Reading your auctions... press again." or (refused and ns.refusalText(err) or ("Couldn't read your auctions: " .. tostring(err)))
  ns.emit("AHPANEL")
  return ok
end

-- Browsing (the sniper's rounds, or any browse) shows each item's cheapest price: enough to see
-- that someone went under you without a search. A tie at your exact price doesn't show this way.
A.browseAt, A.browseOnly = A.browseAt or {}, A.browseOnly or {}
function ns.noteBrowse(id, price, owner)
  local mine = S.ownedMin and S.ownedMin[id]
  if not mine then return end
  if price < mine then
    A.others[id], A.browseAt[id], A.browseOnly[id] = price, ns.now(), nil
    A.keptAt[id] = nil                                 -- a browse reading, not a kept price, stands behind it
    A.othersLong[id], A.othersShort[id] = nil, nil     -- a browse shows no time left: use its price
  elseif owner then
    A.others[id], A.browseAt[id], A.browseOnly[id] = nil, ns.now(), true
    A.keptAt[id] = nil
    A.othersLong[id], A.othersShort[id] = nil, nil
  else
    return
  end
  A.undercuts = ns.computeUndercuts(A.mine, A.others)
end

local CHECK_AGE = 15 * 60
ns.CHECK_AGE = CHECK_AGE                  -- shared: the undercut check on Auctionator's kept prices uses it too
-- Every item you have listed, with what's known about the competition:
-- state = "undercut" | "matched" | "lowest" | "unchecked"
-- Mine and cancel rows are asked for several times per window refresh (list, action label, badges):
-- build each once per frame and price state (GI-037).
local rowCache = {}
local function cached(name, build)
  local key = tostring(GetTime()) .. ":" .. tostring(A.gen or 0) .. ":" .. tostring(S.gen)
  local c = rowCache[name]
  if c and c.key == key then return c.rows end
  local rows = build()
  rowCache[name] = { key = key, rows = rows }
  return rows
end

local function buildMineRows()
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
function ns.mineRows() return cached("mine", buildMineRows) end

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
  if A.search(g.id) then S.message = string.format("Checking %s (%d left to check).", ns.itemName(g.id), #todo - 1) end
  ns.emit("AHPANEL")
end
-- One undercut count for the badge, Home and My auctions (GB-134): your items at this house that another
-- seller is under (undercut) or at (matched). From your auction list once the AH sent it, else from the last
-- scan / searches. Returns undercut, matched, source ("live" | "scan").
function ns.undercutCount()
  ns.pruneKept()
  local u, m = 0, 0
  if S.ownedAt or #S.owned > 0 then
    for _, g in ipairs(ns.mineRows()) do
      if g.state == "undercut" then u = u + 1 elseif g.state == "matched" then m = m + 1 end
    end
    return u, m, "live"
  end
  for _, x in ipairs(A.undercuts) do if x.tie then m = m + 1 else u = u + 1 end end
  return u, m, "scan"
end

function ns.uncheckedCount()
  local n = 0
  for _, g in ipairs(ns.mineRows()) do if g.state == "unchecked" then n = n + 1 end end
  return n
end

-- "3 not checked" for the badge and Home, or nil when every listing was checked in the last 15 minutes (or you have
-- none). Before the AH sent your auction list, only the saved number of listings is known: "not checked".
function ns.uncheckedNote()
  if S.ownedAt or #S.owned > 0 then
    local n = ns.uncheckedCount()
    return n > 0 and (n .. " not checked") or nil
  end
  return ns.auctionsListed and ns.auctionsListed() > 0 and "not checked" or nil
end

-- Your auctions worth cancelling now: undercut or matched, and your rules would repost lower (not
-- under min). Biggest gap first.
local function buildCancelRows()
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
function ns.cancelRows() return cached("cancel", buildCancelRows) end

function ns.cancelCost(auctionID)
  if not C_AuctionHouse.GetCancelCost then return nil end
  local ok, c = ns.safe(C_AuctionHouse.GetCancelCost, auctionID)
  return ok and num(c) or nil
end

function ns.cancelNext()
  if not ns.scan.ahOpen then return ns.print("Open the Auction House first.") end
  if not S.ownedAt then return ns.queryOwned() end      -- the AH hasn't sent your auctions this visit
  local row = ns.cancelRows()[1]
  if not row and ns.uncheckedCount() > 0 then return ns.checkNext() end
  if not row then
    S.message = "Nothing to cancel: none of your auctions is undercut by a price your rules would follow."
    ns.emit("AHPANEL")
    return
  end
  local cost = ns.cancelCost(row.auctionID)            -- before cancelling: afterwards it's gone (GI-076)
  local ok, err, refused = ns.ahRequest("CancelAuction", C_AuctionHouse.CancelAuction, row.auctionID)
  if ok then
    S.cancelled[row.auctionID] = "pending"           -- not offered again while the AH answers
    S.gen = S.gen + 1
    addAct({ what = "cancel", auctionID = row.auctionID, id = row.id, unit = row.unit, repost = row.repost, cost = cost })
    S.message = string.format("Cancelling %s (%s each%s)... repost at %s once it's back.", ns.itemName(row.id),
      ns.money(row.unit), cost and cost > 0 and (", cancel cost " .. ns.money(cost)) or "", ns.money(row.repost))
  else
    S.message = refused and ns.refusalText(err) or ("Couldn't cancel: " .. tostring(err))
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
      -- sx: the listing's random suffix when its link says (a variant cart line buys only its own, TAB-APPB-008)
      local sx = type(info.itemLink) == "string" and ns.variantOf and ns.variantOf(info.itemLink) or nil
      list[#list + 1] = { auctionID = info.auctionID, buyout = info.buyoutAmount, qty = num(info.quantity) or 1, key = itemKey, sx = sx }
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
      -- a target for one suffix (a variant cart line) skips listings of another suffix; a listing whose
      -- suffix can't be read is offered as before
      local otherVariant = t.sx and l.sx and l.sx ~= t.sx
      if not l.bought and not l.pending and not l.unconfirmed and not otherVariant and l.buyout / l.qty <= t.max then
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
    local ok, err, refused = ns.ahRequest("ConfirmCommoditiesPurchase", C_AuctionHouse.ConfirmCommoditiesPurchase, b.id, b.qty)
    if not ok then
      if not refused then S.buy = nil end         -- refused: the quote stays; press again
      S.message = refused and ns.refusalText(err) or ("Couldn't buy: " .. tostring(err))
      return ns.emit("AHPANEL")
    end
    S.buy = { state = "buying", id = b.id, qty = b.qty, total = b.total }
    -- the quote's "Press Buy again to confirm" no longer applies (TAB-GAMEA-005)
    S.message = string.format("Buying %dx %s for %s...", b.qty, ns.itemName(b.id), ns.money(b.total))
    ns.buyTimeout()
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
    local ok, err, refused = ns.ahRequest("StartCommoditiesPurchase", C_AuctionHouse.StartCommoditiesPurchase, plan.id, plan.qty)
    if not ok then S.message = refused and ns.refusalText(err) or ("Couldn't get a quote: " .. tostring(err)); return ns.emit("AHPANEL") end
    S.buy = { state = "quoting", id = plan.id, qty = plan.qty, max = A.target.max, expect = plan.cost }
    ns.buyTimeout()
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
  local ok, err, refused = ns.ahRequest("PlaceBid", C_AuctionHouse.PlaceBid, l.auctionID, l.buyout)
  if ok then
    l.pending = true                               -- counted only when the AH confirms the purchase
    S.confirmItem = nil
    addAct({ what = "bid", auctionID = l.auctionID, id = plan.id, qty = l.qty, listing = l, cost = l.buyout })
    S.message = string.format("Buying %s for %s...", ns.itemName(plan.id), ns.money(l.buyout))
  else
    S.message = refused and ns.refusalText(err) or ("Couldn't buy: " .. tostring(err))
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
    ns.releaseQuote("price above your max")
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
  -- a success counts as ours only after our own confirm (state "buying"): the event carries no item, so one
  -- bought in Blizzard's AH window isn't ours (TAB-GAMEA-010). It counts toward the cart when it was bought
  -- with Blizzard's Buy button (A.bz.pending: the item and quantity Blizzard's window showed).
  if not b or (ok and b.state ~= "buying") then
    if ok and A.bz then A.bz.commodityBought()
    elseif A.bz then A.bz.pending = nil end              -- a failed purchase outside Gold Intel: nothing to count
    return
  end
  if A.bz then A.bz.pending = nil end                    -- our own confirm passed the Confirm hook too: not counted twice
  if b.timer then b.timer:Cancel() end
  S.buy = nil
  S.message = ok and string.format("Bought %dx %s.", b.qty, ns.itemName(b.id)) or "The purchase didn't go through (sold out or price changed)."
  if ok and A.target and A.target.id == b.id and A.target.want then A.target.want = math.max(0, A.target.want - b.qty) end
  if ok and ns.cartNoteBought then ns.cartNoteBought(b.id, b.qty) end
  if ok and A.noteBoughtUnits then A.noteBoughtUnits(b.id, b.qty) end
  ns.emit("AHPANEL")
end
ns.on("COMMODITY_PURCHASE_SUCCEEDED", function() bought(true) end)
ns.on("COMMODITY_PURCHASE_FAILED", function() bought(false) end)
ns.on("COMMODITY_PRICE_UNAVAILABLE", function()
  local b = S.buy
  if not b or b.state ~= "quoting" then return end
  if b.timer then b.timer:Cancel() end
  S.buy = nil
  S.message = "No price from the AH for " .. ns.itemName(b.id) .. " (sold out?). Nothing bought."
  ns.emit("AHPANEL")
end)

-- a quote or a purchase the AH never answers: give up after a while (nothing counted)
function ns.buyTimeout()
  local b = S.buy
  if not b then return end
  if b.timer then b.timer:Cancel() end
  b.timer = C_Timer.NewTimer(ACT_WAIT, function()
    if S.buy == b and (b.state == "quoting" or b.state == "buying") then
      if b.state == "quoting" then ns.releaseQuote("no answer") end
      S.buy = nil
      S.message = "No answer from the AH for " .. ns.itemName(b.id) .. ": nothing counted. Check your bags and mail."
      ns.emit("AHPANEL")
    end
  end)
end

-- ── the server's answers to posts, cancels and gear buys ───────────────────
resolveAct = function(a, ok, why)
  local _, i = findAct(function(x) return x == a end)
  if not i then return end
  table.remove(S.acts, i)
  if a.timer then a.timer:Cancel(); a.timer = nil end
  local name = ns.itemName(a.id)
  if a.what == "post" then
    if ok then
      S.posted[a.id] = (S.posted[a.id] or 0) + a.qty
      S.last = { what = "post", id = a.id, qty = a.qty, price = a.price, t = ns.now() }
      S.message = string.format("Posted %dx %s at %s each.", a.qty, name, ns.money(a.price))
    elseif why == "timeout" then
      S.message = a.state == "confirm" and ("Not confirmed: " .. name .. " wasn't posted.")
        or ("No answer from the AH for " .. name .. "'s post: not counted. Check My auctions.")
    else
      S.used[a.bag * 100 + a.slot] = nil
      S.message = "The AH didn't post " .. name .. (why and (" (" .. tostring(why) .. ")") or "") .. "."
    end
  elseif a.what == "cancel" then
    if ok then
      S.cancelled[a.auctionID] = true
      S.message = string.format("Cancelled %s (%s each%s). It comes back by mail; repost at %s.", name, ns.money(a.unit),
        a.cost and a.cost > 0 and (", cancel cost " .. ns.money(a.cost)) or "", ns.money(a.repost))
    elseif why == "timeout" then
      S.message = "No answer from the AH for the cancel of " .. name .. ". Check My auctions."
    else
      S.cancelled[a.auctionID] = nil
      S.message = "The AH didn't cancel " .. name .. (why and (" (" .. tostring(why) .. ")") or "") .. "."
    end
    S.gen = S.gen + 1
  elseif a.what == "bid" then
    local l = a.listing
    l.pending = nil
    if ok then
      l.bought = true
      if ns.cartNoteBought then ns.cartNoteBought(a.id, a.qty, l.sx) end
      if A.noteBoughtUnits then A.noteBoughtUnits(a.id, a.qty) end
      if A.target and A.target.id == a.id and A.target.want then A.target.want = math.max(0, A.target.want - a.qty) end
      S.message = string.format("Bought %s for %s.", name, ns.money(a.cost))
    elseif why == "timeout" then
      l.unconfirmed = true                          -- not offered again; not counted toward the cart
      S.message = "No answer from the AH for " .. name .. ": not counted toward your cart. Check your mail."
    else
      S.message = "The purchase of " .. name .. " didn't go through (sold, or not enough gold)" .. (why and (" (" .. tostring(why) .. ")") or "") .. "."
    end
  end
  ns.emit("AHPANEL")
end
ns.resolveAct = resolveAct

ns.on("AUCTION_HOUSE_AUCTION_CREATED", function()
  local a = findAct(function(x) return x.what == "post" and x.state == "sent" end)
  if a then resolveAct(a, true) end
end)
ns.on("AUCTION_HOUSE_POST_WARNING", function()
  local a = findAct(function(x) return x.what == "post" and x.state == "sent" end)
  if a then askConfirm(a) end
end)
ns.on("AUCTION_HOUSE_POST_ERROR", function()
  local a = findAct(function(x) return x.what == "post" end)
  if a then resolveAct(a, false, "post error") end
end)
ns.on("AUCTION_CANCELED", function(_, auctionID)
  local a = findAct(function(x) return x.what == "cancel" and (x.auctionID == auctionID or not num(auctionID)) end)
  if a then resolveAct(a, true) end
end)
ns.on("AUCTION_HOUSE_PURCHASE_COMPLETED", function(_, auctionID)
  local a = findAct(function(x) return x.what == "bid" and (x.auctionID == auctionID or not num(auctionID)) end)
  if a then resolveAct(a, true)
  elseif A.bz then A.bz.itemBought(auctionID) end         -- bought with Blizzard's Buy button
end)
-- the client refused the call itself (FORBIDDEN / BLOCKED): that action failed, say so now
ns.listen("ACTION_BLOCKED", function(fn)
  fn = tostring(fn)
  local what = (fn:find("Post") and "post") or (fn:find("CancelAuction") and "cancel") or (fn:find("PlaceBid") and "bid") or nil
  if what then
    local a = findAct(function(x) return x.what == what end)
    if a then resolveAct(a, false, "blocked by the client: " .. fn) end
  elseif fn:find("Commodit") and S.buy then
    if S.buy.timer then S.buy.timer:Cancel() end
    S.buy = nil
    S.message = "The client blocked the purchase (" .. fn .. "). Nothing bought."
    ns.emit("AHPANEL")
  end
end)

function ns.postNeedsConfirm() return findAct(function(a) return a.what == "post" and a.state == "confirm" end) ~= nil end

-- The AH dropped a message from its throttle queue (GB-089; AUCTION_HOUSE_THROTTLED_MESSAGE_DROPPED,
-- feature-detected: registered only where the client has it, in-client check): the request sent last
-- never reaches the server, so its action fails now instead of after 15 s.
local DROP_WINDOW = 3
local function onDropped()
  local last = ns.press and ns.press.last
  if not last or GetTime() - (last.t or 0) > DROP_WINDOW then return end
  local b = S.buy
  if b and (b.state == "quoting" or b.state == "buying") and (last.what == "StartCommoditiesPurchase" or last.what == "ConfirmCommoditiesPurchase") then
    if b.timer then b.timer:Cancel() end
    S.buy = b.state == "buying" and { state = "quoted", id = b.id, qty = b.qty, total = b.total, max = b.max } or nil
    S.message = "The AH dropped that request (too many at once): nothing bought. Press again."
    return ns.emit("AHPANEL")
  end
  local what = (last.what:find("^Post") or last.what:find("^ConfirmPost")) and "post" or (last.what == "CancelAuction" and "cancel")
    or (last.what == "PlaceBid" and "bid") or nil
  local newest
  for _, a in ipairs(S.acts) do if a.what == what and a.state ~= "confirm" then newest = a end end
  if newest then
    resolveAct(newest, false, "dropped by the AH's throttle: press again")
  elseif last.what == "QueryOwnedAuctions" or last.what == "SendSearchQuery" then
    S.message = "The AH dropped that request (too many at once). Press again."
    ns.emit("AHPANEL")
  end
end
ns.onThrottleDropped = onDropped
do
  local f = CreateFrame("Frame")
  if pcall(f.RegisterEvent, f, "AUCTION_HOUSE_THROTTLED_MESSAGE_DROPPED") then
    ns.throttleDropEvent = true
    f:SetScript("OnEvent", function() local ok, err = pcall(onDropped); if not ok then ns.logError("throttle dropped", err) end end)
  end
end

-- an AH error (not enough gold, item gone, database error...): the oldest waiting action failed
ns.on("AUCTION_HOUSE_SHOW_ERROR", function(_, code)
  local a = S.acts[1]
  if a and a.state ~= "confirm" then resolveAct(a, false, "error " .. tostring(num(code) or "?")) end
end)

-- ── Guided session (#12): the app's Opportunities board, one trade at a time ──
-- Start: the board's trades you can start at this house (bought here, with a buy limit and a quantity; not
-- crafts or vendor buys), at most GUIDE_STEPS, in the board's order (most gold per day first), go into your cart
-- (an item already in the cart keeps its line as it is). Then each press of Search next / Next searches the
-- current step with what's left to buy; Buy buys under its limit as always (one press each). A step is done when
-- its cart line is bought out, removed, or skipped. Stored in GoldIntelDB.guide; the cart goes to the app as usual.
local GUIDE_STEPS = 8
local GUIDE_LETTER = { neutral = "n", alliance = "a", horde = "h" }
local GUIDE_KINDS = { f = true, x = true, d = true, a = true, s = true, u = true }
-- the board's kind -> the cart group the line is labelled with in game and in the app
local GUIDE_GROUP = { f = "flip", x = "cross", d = "disenchant", a = "vendor", s = "swing", u = "shuffle" }
local GUIDE_TO = { n = "neutral", a = "alliance", h = "horde" }

local function guideBought(k) return (type(GoldIntelDB.cartBought) == "table" and GoldIntelDB.cartBought[k]) or 0 end
local function guideLine(k)
  for _, c in ipairs(ns.cartList and ns.cartList() or {}) do if c.k == k then return c end end
end

-- the steps a session would have here: { id, q, b, p, pl, n }
function ns.guidePlan(here)
  here = here or D.currentKind()
  local m = D.market(here)
  local out = {}
  for _, o in ipairs(m and type(m.opp) == "table" and m.opp or {}) do
    if #out >= GUIDE_STEPS then break end
    if type(o) == "table" and type(o.id) == "number" and o.at == GUIDE_LETTER[here] and GUIDE_KINDS[o.k]
        and type(o.b) == "number" and o.b > 0 and type(o.q) == "number" and o.q >= 1 then
      out[#out + 1] = { id = o.id, q = math.floor(o.q), b = o.b, p = tonumber(o.p) or 0, pl = tostring(o.pl or ""), n = o.n,
                        g = GUIDE_GROUP[o.k], to = o.k == "a" and "vendor" or (o.k == "d" and "" or GUIDE_TO[o.to or ""] or "") }
    end
  end
  return out
end

function ns.guideStart(here)
  here = here or D.currentKind()
  local plan = ns.guidePlan(here)
  if #plan == 0 then
    ns.print("No trades on the app's board to start at this house. Save now loads the newest board.")
    return nil
  end
  local steps = {}
  for _, st in ipairs(plan) do
    local c = ns.cartLineFor(st.id, here)
    if not c then c = ns.cartAddLocal(st.id, st.q, st.b, here, st.g, nil, st.to) end
    if c and c.k then
      st.k, st.b0 = c.k, guideBought(c.k)
      steps[#steps + 1] = st
    end
  end
  GoldIntelDB.guide = { t = ns.now(), kind = here, steps = steps }
  local spend = 0
  for _, st in ipairs(steps) do spend = spend + st.b * st.q end
  ns.print(string.format("Guided session: %d trade%s from the app's board, up to %s to spend. At the Auction House, press Search next (or your Next key) for each step, then Buy.",
    #steps, #steps == 1 and "" or "s", ns.money(spend)))
  ns.emit("AHPANEL")
  return GoldIntelDB.guide
end

-- the session's current step and its number, or nil when there is no session here or every step is done
function ns.guideCurrent()
  local g = GoldIntelDB.guide
  if type(g) ~= "table" or type(g.steps) ~= "table" or g.kind ~= D.currentKind() then return nil end
  for i, st in ipairs(g.steps) do
    local c = not st.skip and guideLine(st.k)
    if c and ns.cartLeft(c) > 0 then return st, i, ns.cartLeft(c) end
  end
  return nil
end

-- { n, done, spent (at the limits), profit (the board's expected profit of what you bought) }
function ns.guideProgress()
  local g = GoldIntelDB.guide
  if type(g) ~= "table" or type(g.steps) ~= "table" then return nil end
  local done, units, profit, spent = 0, 0, 0, 0
  for _, st in ipairs(g.steps) do
    local c = guideLine(st.k)
    local got = math.min(st.q, math.max(0, guideBought(st.k) - (st.b0 or 0)))
    units = units + got
    profit = profit + (st.q > 0 and st.p * got / st.q or 0)
    spent = spent + got * st.b
    if st.skip or not c or ns.cartLeft(c) <= 0 then done = done + 1 end
  end
  return { n = #g.steps, done = done, units = units, profit = math.floor(profit), spent = spent, kind = g.kind }
end

function ns.guideStop(quiet)
  local pr = ns.guideProgress()
  GoldIntelDB.guide = nil
  if pr and not quiet then
    ns.print(string.format("Session ended: %d of %d trade%s done, %d unit%s bought (up to %s), ~+%s expected profit once sold (the board's estimate).",
      pr.done, pr.n, pr.n == 1 and "" or "s", pr.units, pr.units == 1 and "" or "s", ns.money(pr.spent), ns.money(pr.profit)))
  end
  ns.emit("AHPANEL")
end

function ns.guideSkip()
  local st = ns.guideCurrent()
  if not st then return false end
  st.skip = true
  S.message = "Skipped " .. ns.itemName(st.id) .. "."
  ns.emit("AHPANEL")
  return true
end

-- one press: search the current step (true when a session step was handled)
local function guideSearch()
  local g = GoldIntelDB.guide
  if type(g) ~= "table" or g.kind ~= D.currentKind() then return false end
  local st, i, left = ns.guideCurrent()
  if not st then ns.guideStop(); return true end
  if not A.search(st.id, st.b, left, nil, st.k) then return true end
  if A.target then A.target.want = left end
  S.message = string.format("Session %d of %d: %s, %d to buy at up to %s each. %s",
    i, #g.steps, ns.itemName(st.id), left, ns.money(st.b), st.pl)
  ns.emit("AHPANEL")
  return true
end
ns.guideSearch = guideSearch

-- ── Search next (one search per press, round your watch items) ─────────────
function ns.searchNext()
  if not ns.scan.ahOpen then return ns.print("Open the Auction House first.") end
  if guideSearch() then return end
  local items = A.quickList()
  if #items == 0 then S.message = "Nothing to search: add items to your watchlist or shopping list in the app."; return ns.emit("AHPANEL") end
  S.searchIdx = ((S.searchIdx or 0) % #items) + 1
  local id = items[S.searchIdx]
  local max = A.targetFor and A.targetFor(id) or nil
  if not A.search(id, max) then S.searchIdx = S.searchIdx - 1; return ns.emit("AHPANEL") end
  if A.target then A.target.want = A.wantFor and A.wantFor(id) or nil end
  S.message = string.format("Searching %s (%d of %d)%s", ns.itemName(id), S.searchIdx, #items, max and (", target " .. ns.money(max)) or "")
  ns.emit("AHPANEL")
end

-- ── one key for everything: what "Next" does on the current tab ────────────
-- the AH list logic (the action bar's main button on a list page, and the key while the window is hidden)
function ns.listNextAction()
  local tab = A.currentTab and A.currentTab() or "Deals"
  if tab == "Sell" then return ns.postNext() end
  if tab == "Mine" then return ns.cancelNext() end
  if tab == "Snipe" then return ns.sniperNext() end
  if S.buy or ns.buyPlan() then return ns.buyNext() end
  return ns.searchNext()
end

-- The key (GB-002): while the window is shown it runs exactly what its action bar's main button would
-- (nothing while that button is disabled); only while the window is hidden does it fall back to the AH list logic.
function ns.nextAction()
  local run, enabled
  if ns.shell and ns.shell.barAction then run, enabled = ns.shell.barAction() end
  if run == nil and enabled == nil then return ns.listNextAction() end
  if not enabled or type(run) ~= "function" then return end
  return run()
end

-- Key bindings (Bindings.xml): each key press is a real hardware event, and one AH request.
-- At the AH with the window hidden behind its tab, the press opens the tab and does nothing else (Sh.revealTab).
local function seen(fn, page)
  return ns.pressed(function()
    if ns.shell and ns.shell.revealTab and ns.shell.revealTab(type(page) == "function" and page() or page) then return end
    fn()
  end)
end
GoldIntel_NextAction = seen(function() ns.nextAction() end)
GoldIntel_PostNext = seen(function() ns.postNext() end, "Sell")
GoldIntel_CancelNext = seen(function() ns.cancelNext() end, "Auctions")
-- the page that shows what the next press would buy
GoldIntel_BuyNext = seen(function() ns.buyNext() end, function() return A.target and A.target.cart and "Cart" or "Buy" end)
GoldIntel_SearchNext = seen(function() ns.searchNext() end, "Buy")
BINDING_HEADER_GOLDINTEL = "Gold Intel"
BINDING_NAME_GOLDINTEL_NEXT = "Next action (post, cancel, buy or search)"
BINDING_NAME_GOLDINTEL_POST = "Post next"
BINDING_NAME_GOLDINTEL_CANCEL = "Cancel next undercut (or check your next listing)"
BINDING_NAME_GOLDINTEL_BUY = "Buy / confirm"
BINDING_NAME_GOLDINTEL_SEARCH = "Search next watched item"

ns.on("AUCTION_HOUSE_SHOW", function()
  for _, a in ipairs(S.acts) do if a.timer then a.timer:Cancel() end end
  S.posted, S.skipped, S.cancelled, S.used, S.pending, S.buy, S.message = {}, {}, {}, {}, nil, nil, nil
  S.acts, S.ownedAt, S.gen = {}, nil, S.gen + 1
end)
ns.on("BAG_UPDATE_DELAYED", function() S.used = {} end)
ns.on("AUCTION_HOUSE_CLOSED", function()
  if S.buy and S.buy.state == "quoted" then ns.releaseQuote("Auction House closed") end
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

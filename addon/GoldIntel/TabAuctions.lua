-- My auctions & trackers (P5-05; contract: docs/INGAME_TABS.md; app side: companion/ingame/auctions.py).
-- Five views of GoldIntelData.ext.auctions, each next to what the game sees live:
--   Auctions   your auctions on every character and house as the app last saw them (undercut, pays after
--              the cut, expected profit), merged with the auctions the AH sent this visit (live: your price,
--              undercut or not from fresh searches, the cancel your rules suggest). Every row says where it
--              comes from: "live", the app's age ("3 h"), "gone" (listed in the app's data, no longer at the
--              AH: sold, expired or cancelled since) or "new" (posted since the app's data).
--   Sales      per item, 30 days of auction mail: sold, net, average, expired, sell-through (the app's)
--   History    the auction mail one by one (the app's), plus mail read in game since then ("game")
--   Trackers   Flip and Craft Tracker per item: realised profit next to the open stock's expected profit
--   Watchlist  value now with its trust; watch / stop watching from here
--   Disenchant the Disenchant Tracker per item: disenchants, cost, materials sold (realised) next to the
--              unsold materials at the sell quote (projected, with its trust), plus disenchants recorded
--              in game since the app's data (Disenchant.lua)
-- AH actions (Check, Cancel, the action bar) are one request per press (Press.lua) and reuse the core
-- one-press functions (ns.cancelNext, ns.checkNext, ns.queryOwned, ns.ah.search). Watch, stop watching
-- and tracker removals are queued in GoldIntelDB.tabReq and reach the app with the next save; the app
-- answers with the keys it applied (sec.done), which leave the queue.
local _, ns = ...
local T = ns.tabs
local ui, C = ns.ui, ns.ui.C
-- the palette as colour codes for the cells (Style.lua)
local GOOD, MUTED, BAD, WARN = ui.hex(C.good), ui.hex(C.muted), ui.hex(C.bad), ui.hex(C.warn)
local D = ns.data

local TA = { views = { "Auctions", "Sales", "History", "Trackers", "Watchlist", "Disenchant" } }
ns.tabAuctions = TA
local HOUSE = { horde = "Horde", alliance = "Alliance", neutral = "Neutral" }
local KIND = { sale = "sold", expired = "expired", cancelled = "cancelled", purchase = "bought" }
local REASONS = { { "used", "Used / consumed" }, { "disenchanted", "Disenchanted" }, { "vendored", "Sold to a vendor" },
                  { "gifted", "Given away / guild" }, { "crafted", "Used in a craft" }, { "lost", "Lost / deleted" },
                  { "other", "Other" } }
TA.MAX_REQ = 100

local function now() return ns.now() end
local function money(v) v = tonumber(v); return v and ns.money(v) or "" end
local function pct(v) v = tonumber(v); return v and (math.floor(v * 100 + 0.5) .. "%") or "" end
local function myName() local c = ns.char(); return c and c.info and c.info.name end
local function here() return D.currentKind() end
local function atHouse(r) return ns.scan.ahOpen and (r.h == nil or r.h == here()) end
local function rowsOf(part) return type(part) == "table" and type(part.rows) == "table" and part.rows or {}, part end

-- ── requests to the app (queued until the next save) ──────────────────────
local function queue() GoldIntelDB.tabReq = GoldIntelDB.tabReq or {}; return GoldIntelDB.tabReq end
TA.seq = 0
function TA.request(r)
  local q = queue()
  if #q >= TA.MAX_REQ then
    ns.print("Gold Intel: " .. #q .. " changes are waiting for the app already: Save now (/reload) first.")
    return nil
  end
  TA.seq = TA.seq + 1
  r.k = "t" .. tostring(now()) .. "-" .. TA.seq .. "-" .. tostring(r.id or "")
  r.t = now()
  q[#q + 1] = r
  TA.gen = (TA.gen or 0) + 1
  if ns.markDirty then pcall(ns.markDirty, "requests") end   -- waits for the next save (TAB-GAMEB-002)
  return r
end
function TA.pending(op, id, extra)
  for _, r in ipairs(GoldIntelDB.tabReq or {}) do
    if r.op == op and r.id == id and (not extra or extra(r)) then return r end
  end
end
-- the app applied these (sec.done): they leave the queue. Others stay, however old: never silently dropped.
local prunedFor
function TA.prune(sec)
  if prunedFor == sec or type(GoldIntelDB.tabReq) ~= "table" then return end
  prunedFor = sec
  local set = {}
  for _, k in ipairs(type(sec.done) == "table" and sec.done or {}) do set[k] = true end
  local q = GoldIntelDB.tabReq
  for i = #q, 1, -1 do if set[q[i].k] then table.remove(q, i) end end
  TA.gen = (TA.gen or 0) + 1
end
local function marketId(kind)
  local m = D.ok() and GoldIntelData.markets and GoldIntelData.markets[kind]
  return m and m.id
end
function TA.watch(id, kind)
  kind = kind or here()
  local m = marketId(kind)
  if not m then return ns.print("Gold Intel: the app has no data for the " .. (HOUSE[kind] or kind) .. " house yet.") end
  local r = TA.request({ op = "watch", id = id, m = m, at = kind })
  if r then ns.print(ns.itemName(id) .. " will be on your watchlist at the " .. (HOUSE[kind] or kind) .. " house after your next save.") end
  return r
end
function TA.unwatch(row)
  local r = TA.request({ op = "unwatch", id = row.item, m = row.m, at = row.h })
  if r then ns.print(ns.itemName(row.item) .. " leaves your watchlist with your next save.") end
  return r
end
function TA.removeFromTracker(row, why)
  local r = TA.request({ op = "remove", id = row.item, tr = row.k, q = row.q, why = why })
  if r then ns.print(string.format("%dx %s come off the %s tracker (%s) with your next save; undo it in the app.", row.q,
    ns.itemName(row.item), row.k == "craft" and "Craft" or "Flip", why)) end
  return r
end

local function appURL(path) return ((D.ok() and GoldIntelData.app) or "http://127.0.0.1:8765") .. "/#/" .. path end
local function watched(sec, id, kind)
  for _, w in ipairs((rowsOf(sec.watch))) do if w.item == id and w.h == kind then
    return not TA.pending("unwatch", id, function(r) return r.m == w.m end)
  end end
  return TA.pending("watch", id, function(r) return r.at == kind end) ~= nil
end
-- the row menu (a click: never an AH request)
function TA.menu(r, sec)
  if not r.item then return end
  local kind = here()
  local items = {}
  if watched(sec, r.item, kind) then
    items[#items + 1] = { text = "On your watchlist here", disabled = true }
  else
    items[#items + 1] = { text = "Watch at the " .. (HOUSE[kind] or kind) .. " house", onClick = function() TA.watch(r.item, kind) end }
  end
  items[#items + 1] = { text = "Show in the app", onClick = function() ns.shell.showURL(appURL("item/" .. r.item), ns.itemName(r.item)) end }
  return ui.menu(nil, items, ns.itemName(r.item))
end

-- ── Auctions: the app's rows merged with the live ones ─────────────────────
local STATE_RANK = { undercut = 0, matched = 1, unchecked = 2, active = 3, new = 3, gone = 4, sold = 5 }
local function copy(r) local o = {}; for k, v in pairs(r) do o[k] = v end; return o end

-- the live auctions of this character at this house (this visit), or nil
local function liveOwned()
  local S = ns.sell
  if not (ns.scan.ahOpen and S and S.ownedAt) then return nil end
  return S
end

-- Is an app row this character's? The app may store the name with a realm ("Name-Realm") or a
-- second name part ("Name Suffix"): compare the GUID when the row has one, else the bare name
-- (character names hold neither a hyphen nor a space).
local function bareName(n)
  if type(n) ~= "string" or n == "" then return nil end
  return string.lower(n:match("^[^%-%s]+") or n)
end
TA.bareName = bareName
function TA.isMine(r)
  local key = ns.charKey and ns.charKey()
  if r.g and type(key) == "string" and key:find("^Player%-") then return r.g == key end
  local me = bareName(myName())
  return me ~= nil and bareName(r.ch) == me
end

-- Which live auction each app row is (keys: index in `app`). By auction id first (an id names one
-- auction at one house, whatever house the app filed it under); only for app rows without an id (older
-- saves), the first unclaimed live auction of the same item, quantity and unit price (within a copper:
-- the app rounds, the game floors) at this house.
local function matchLive(app, byAid, kind)
  local match, used = {}, {}
  for i, r in ipairs(app) do
    local aid = tonumber(r.aid)
    if aid and r.st == "a" and byAid[aid] and not used[aid] and TA.isMine(r) then
      match[i], used[aid] = byAid[aid], true
    end
  end
  for i, r in ipairs(app) do
    if not r.aid and r.st == "a" and (r.h == nil or r.h == kind) and TA.isMine(r) then
      for aid, a in pairs(byAid) do
        if not used[aid] and a.id == r.item and a.qty == r.q and (not r.u or math.abs((a.unit or 0) - r.u) <= 1) then
          match[i], used[aid] = a, true
          break
        end
      end
    end
  end
  return match, used
end

local mineMemo = {}
function TA.mineRows(sec)
  local S = liveOwned()
  local key = table.concat({ tostring(sec), tostring(S and S.gen), tostring(ns.ah.gen or 0), tostring(ns.scan.ahOpen),
                             here(), tostring(myName()), tostring(math.floor(now() / 60)) }, "|")
  if mineMemo.key == key then return mineMemo.rows, mineMemo.total end
  local app, part = rowsOf(sec.mine)
  local me, kind = myName(), here()
  local out = {}
  local byAid, state, cancel = {}, {}, {}
  if S then
    for _, a in ipairs(S.owned or {}) do
      local aid = tonumber(a.auctionID)
      if aid and not S.cancelled[a.auctionID] then byAid[aid] = a end
    end
    for _, g in ipairs(ns.mineRows()) do state[g.id] = g end
    for _, c in ipairs(ns.cancelRows()) do cancel[c.auctionID] = c end
  end
  local match, used = {}, {}
  if S then match, used = matchLive(app, byAid, kind) end
  for i, r in ipairs(app) do
    local o = copy(r)
    local mineHere = S and r.st == "a" and r.h == kind and TA.isMine(r)
    local a = match[i]
    if a then
      o.src, o.au = "live", (r.u ~= a.unit) and r.u or nil      -- au: the app's unit when the two differ (GI-031)
      o.u, o.q = a.unit, a.qty
      local g = state[a.id]
      o.state = g and g.state or "unchecked"
      o.lowest = g and g.lowest
      local c = cancel[a.auctionID]
      if c then o.cancel, o.repost = true, c.repost end
    elseif mineHere then
      o.src, o.state = "gone", "gone"
    else
      o.src = "app"
      o.state = r.st == "s" and "sold" or (r.uc and "undercut") or "active"
    end
    out[#out + 1] = o
  end
  if S then
    for aid, a in pairs(byAid) do
      if not used[aid] then
        local g = state[a.id]
        local c = cancel[a.auctionID]
        out[#out + 1] = { id = "live:" .. aid, item = a.id, n = ns.itemName(a.id), ch = me, h = kind, aid = aid, q = a.qty,
                          u = a.unit, st = "a", src = "new", state = g and g.state or "unchecked", lowest = g and g.lowest,
                          cancel = c and true or nil, repost = c and c.repost }
      end
    end
  end
  local total = #out + math.max(0, (tonumber(part and part.total) or #app) - #app)
  mineMemo.key, mineMemo.rows, mineMemo.total = key, out, total
  return out, total
end

local function statusText(r)
  if r.state == "sold" then return GOOD .. "sold|r" end
  if r.state == "gone" then return MUTED .. "gone|r" end
  if r.state == "undercut" then
    local by = r.src == "app" and r.ub or (r.lowest and r.u and r.u - r.lowest)
    return BAD .. "undercut|r" .. (by and by > 0 and (" " .. ns.money(by)) or "")
  end
  if r.state == "matched" then return WARN .. "matched|r" end
  if r.state == "unchecked" then return "not checked" end
  if r.src == "app" then
    -- cn is the market's cheapest price, yours included: at your own price it can be another seller's tie,
    -- which the live logic calls "matched" (the newest listing sells first): never say "cheapest" then (GB-138)
    if r.cn and r.u and r.cn >= r.u then return r.cn > r.u and "cheapest" or "lowest/tie" end
    return "listed"
  end
  return "cheapest"
end
local function sourceText(r, sec)
  if r.src == "live" then return GOOD .. "live|r" end
  if r.src == "new" then return GOOD .. "new|r" end
  if r.src == "gone" then return "gone" end
  if not r.seen then return "app" end
  return T.old(math.max(0, now() - r.seen))
end
function TA.cancelTop(r)
  local c = ns.cancelRows()[1]
  return c and r.aid and c.auctionID == r.aid
end

-- ── History: the app's mail plus mail read in game since the app's data ────
local histMemo = {}
function TA.histRows(sec)
  local app, part = rowsOf(sec.hist)
  local since = T.secTime(sec) or 0           -- realm clock, as the mail records (TAB-GAMEB-001)
  local sig = { tostring(sec) }
  for k, c in pairs(GoldIntelDB.characters or {}) do
    sig[#sig + 1] = k .. ":" .. #(c.sales or {}) .. ":" .. #(c.purchases or {}) .. ":" .. #(c.returns or {})
  end
  table.sort(sig)
  local key = table.concat(sig, "|")
  if histMemo.key == key then return histMemo.rows, histMemo.total end
  local out = {}
  for _, r in ipairs(app) do local o = copy(r); o.src = "app"; out[#out + 1] = o end
  local extra = 0
  for ck, c in pairs(GoldIntelDB.characters or {}) do
    local name = c.info and c.info.name
    for _, list in ipairs({ "sales", "purchases", "returns" }) do
      local l = type(c[list]) == "table" and c[list] or {}
      for i = #l, 1, -1 do                         -- appended as recorded: newest last
        local m = l[i]
        if (m.rt or 0) <= since then break end
        extra = extra + 1
        out[#out + 1] = { id = "g:" .. ck .. ":" .. list .. ":" .. i, item = m.id, n = m.name or "", ch = name, src = "game",
                          k = list == "sales" and "sale" or list == "purchases" and "purchase" or m.why or "expired",
                          q = m.qty, g = m.gross or m.paid, net = m.net, cut = m.cut, at = m.t }
      end
    end
  end
  local total = #out + math.max(0, (tonumber(part and part.total) or #app) - #app)
  histMemo.key, histMemo.rows, histMemo.total, histMemo.extra = key, out, total, extra
  return out, total
end

-- ── Watchlist: the app's rows plus the changes waiting for the next save ───
local watchMemo = {}
function TA.watchRows(sec)
  local key = tostring(sec) .. "|" .. tostring(TA.gen or 0) .. "|" .. #(GoldIntelDB.tabReq or {})
  if watchMemo.key == key then return watchMemo.rows, watchMemo.total end
  local app, part = rowsOf(sec.watch)
  local out = {}
  for _, r in ipairs(app) do
    local o = copy(r)
    o.pend = TA.pending("unwatch", r.item, function(q) return q.m == r.m end) and "off" or nil
    out[#out + 1] = o
  end
  for _, q in ipairs(GoldIntelDB.tabReq or {}) do
    if q.op == "watch" then
      local dup = false
      for _, r in ipairs(app) do if r.item == q.id and r.m == q.m then dup = true end end
      if not dup then out[#out + 1] = { id = "pending:" .. q.k, item = q.id, n = ns.itemName(q.id), h = q.at, m = q.m, pend = "on" } end
    end
  end
  local total = #out + math.max(0, (tonumber(part and part.total) or #app) - #app)
  watchMemo.key, watchMemo.rows, watchMemo.total = key, out, total
  return out, total
end

-- ── the page ───────────────────────────────────────────────────────────────
local function checkAction(label)
  return { label = label or "Check", kind = "ah", width = 46, tip = "One AH search for this item (one press).",
           enabled = function(r) return r.item ~= nil and atHouse(r) end,
           run = function(r) ns.ah.search(r.item) end }
end

local function tables(pg, sec)
  local v = {}
  v[1] = T.table(pg.views, {
    sortId = "tab:TabAuctions:mine", sort = { key = "state", desc = false }, empty = "No auctions recorded yet: open each auction house once, then Save now.",
    -- narrow: Source goes first, then Profit (both stay in the row tooltip); Cancel shows only on the row
    -- Cancel next would cancel, Check on the others (oneAction), so no column of greyed-out buttons
    oneAction = true,
    columns = {
      T.col.item("Item"),
      T.col.number("q", "Qty", 34, 90),
      T.col.money("u", "Each", 70, 80),
      { key = "state", label = "Status", width = 96, min = 70, prio = 85, text = function(r) return statusText(r) end,
        short = function(r) return (string.gsub(statusText(r), " .*$", "")) end,
        value = function(r) return STATE_RANK[r.state] or 3 end },
      T.col.profit("ep", "Profit", 70, 60),
      { key = "src", label = "Source", width = 46, prio = 40, align = "RIGHT", text = sourceText,
        value = function(r) return r.src == "live" and 0 or r.src == "new" and 1 or r.src == "gone" and 3 or 2 end },
    },
    tooltip = function(r, s)
      local l = {}
      l[#l + 1] = { "Character", (r.ch or "?") .. (r.h and (" · " .. (HOUSE[r.h] or r.h)) or "") }
      if r.src == "live" or r.src == "new" then l[#l + 1] = "Live: the AH sent this auction this visit."
      elseif r.src == "gone" then l[#l + 1] = "Listed in the app's data, not at the AH any more: sold, expired or cancelled since (your mail says which)."
      elseif r.seen then l[#l + 1] = "From the app: as the addon saw it " .. ns.ago(math.max(0, now() - r.seen)) .. "." end
      if r.au then l[#l + 1] = { "The app's price each", ns.money(r.au) .. " (differs from the AH's)" } end
      if r.lowest then l[#l + 1] = { "Cheapest other (live)", ns.money(r.lowest) } end
      if r.cn then l[#l + 1] = { "Cheapest (app)", ns.money(r.cn) } end
      if r.ua then l[#l + 1] = { "Units cheaper (app)", tostring(r.ua) } end
      if r.net then l[#l + 1] = { r.st == "s" and "Paid (actual)" or "Pays after the cut (est.)", ns.money(r.net) } end
      if r.ce then l[#l + 1] = { "You paid each", ns.money(r.ce) } end
      if r.ep then l[#l + 1] = { r.st == "s" and "Profit (actual)" or "Expected profit (est.)", ui.pnl(r.ep) } end
      if r.dc then l[#l + 1] = { "Expected deposit cost", ns.money(r.dc) } end
      if r.tl then l[#l + 1] = { "Time left (app)", r.tl .. " h" } end
      if r.ds then l[#l + 1] = { "Days to sell (est.)", tostring(r.ds) } end
      if r.repost then l[#l + 1] = { "Your rules", "cancel, repost at " .. ns.money(r.repost) } end
      if r.cancel and not TA.cancelTop(r) then l[#l + 1] = "Cancel next goes biggest gap first: this one comes later." end
      return l
    end,
    actions = {
      { label = "Cancel", kind = "ah", width = 50,
        tip = "Cancel this undercut auction (one press); your rules would repost it lower. Cancel next goes biggest gap first.",
        enabled = function(r) return r.cancel and TA.cancelTop(r) or false end,
        run = function(r) if TA.cancelTop(r) then ns.cancelNext() end end },
      checkAction(),
    },
    onClick = function(r) TA.menu(r, pg.sec) end,
  })
  v[2] = T.table(pg.views, {
    sortId = "tab:TabAuctions:sales", sort = { key = "net", desc = true }, empty = "No auction mail in the last 30 days: open your mailbox, then Save now.",
    columns = {
      T.col.item("Item"),
      T.col.number("sold", "Sold", 36, 80),
      T.col.money("net", "Net", 70, 90),
      T.col.money("avg", "Avg", 66, 60),
      T.col.number("exp", "Exp.", 36, 40),
      { key = "st", label = "Sells", width = 42, prio = 50, align = "RIGHT", text = function(r) return pct(r.st) end },
    },
    tooltip = function(r)
      local l = { "From your auction mail (the app's, actual)." }
      if r.gross then l[#l + 1] = { "Gross", ns.money(r.gross) } end
      if r.cxl and r.cxl > 0 then l[#l + 1] = { "Cancelled", tostring(r.cxl) } end
      if r.bought and r.bought > 0 then l[#l + 1] = { "Bought", r.bought .. " for " .. ns.money(r.paid or 0) } end
      if r.last then l[#l + 1] = { "Last sale", ns.ago(math.max(0, now() - r.last)) } end
      if r.item and ns.expireStreak then
        local s = ns.expireStreak(r.item)
        if s and s > 0 then l[#l + 1] = { "Expired in a row (live)", tostring(s) } end
      end
      return l
    end,
    actions = { checkAction() },
    onClick = function(r) TA.menu(r, pg.sec) end,
  })
  v[3] = T.table(pg.views, {
    sortId = "tab:TabAuctions:hist", sort = { key = "at", desc = true }, empty = "No auction mail yet.",
    columns = {
      T.col.item("Item"),
      { key = "k", label = "What", width = 64, prio = 90, text = function(r)
          local w = KIND[r.k] or r.k or ""
          if r.k == "sale" then return GOOD .. w .. "|r" elseif r.k == "expired" then return WARN .. w .. "|r" end
          return w end },
      T.col.number("q", "Qty", 34, 70),
      { key = "amt", label = "Amount", width = 72, min = 46, prio = 85, align = "RIGHT",
        text = function(r) return money(r.k == "sale" and (r.net or r.g) or r.g) end,
        short = function(r) local v = tonumber(r.k == "sale" and (r.net or r.g) or r.g); return v and T.moneyShort(v) end,
        value = function(r) return tonumber(r.k == "sale" and (r.net or r.g) or r.g) end },
      { key = "at", label = "When", width = 52, prio = 80, align = "RIGHT", text = function(r) return r.at and T.old(math.max(0, now() - r.at)) or "" end },
      { key = "src", label = "Source", width = 46, prio = 30, align = "RIGHT", text = function(r) return r.src == "game" and GOOD .. "game|r" or "app" end },
    },
    tooltip = function(r)
      local l = { r.src == "game" and "Read from your mail in game since the app's data: it reaches the app with your next save." or "From the app (your auction mail)." }
      if r.ch then l[#l + 1] = { "Character", r.ch .. (r.h and (" · " .. (HOUSE[r.h] or r.h)) or "") } end
      if r.k == "sale" and r.g then l[#l + 1] = { "Price", ns.money(r.g) } end
      if r.cut then l[#l + 1] = { "AH cut", ns.money(r.cut) } end
      return l
    end,
    actions = { checkAction() },
    onClick = function(r) TA.menu(r, pg.sec) end,
  })
  v[4] = T.table(pg.views, {
    sortId = "tab:TabAuctions:track", sort = { key = "ep", desc = true }, empty = "Nothing tracked: buy or craft, sell through the AH and open the mail.",
    columns = {
      T.col.item("Item"),
      { key = "k", label = "From", width = 40, prio = 50 },
      T.col.number("q", "Held", 36, 80),
      { key = "rp", label = "Realised", width = 90, min = 60, prio = 70, align = "RIGHT",
        text = function(r) return r.rp and (ns.money(r.rp) .. " (" .. (r.ru or 0) .. ")") or (r.ru and ("? (" .. r.ru .. ")")) or "" end,
        short = function(r) return r.rp and (T.moneyShort(r.rp) .. " (" .. (r.ru or 0) .. ")") or nil end },
      T.col.profit("ep", "Projected", 70, 90),
    },
    tooltip = function(r)
      local l = { "Realised: what your sales made after the cut, minus what the units cost (actual). Projected: the open "
                  .. "units at the best house's usual (30-day median) price after its cut (an estimate)." }
      if r.c then l[#l + 1] = { "Cost each", ns.money(r.c) } end
      if r.nu then l[#l + 1] = { "Sells for (after the cut)", ns.money(r.nu) .. (r.sh and (" · " .. (HOUSE[r.sh] or r.sh)) or "") } end
      if r.dh then l[#l + 1] = { "Days held", tostring(r.dh) } end
      if r.oa and r.oa > 0 then l[#l + 1] = { "On the AH", tostring(r.oa) } end
      if r.rc then l[#l + 1] = { "Recipe", r.rc } end
      if TA.pending("remove", r.item, function(q) return q.tr == r.k end) then l[#l + 1] = "Removal waiting for your next save." end
      return l
    end,
    actions = {
      { label = "Remove", kind = "mark", width = 54, tip = "Take the held units off the tracker (used, disenchanted, vendored...). Undo it in the app.",
        enabled = function(r) return (r.q or 0) > 0 and not TA.pending("remove", r.item, function(q) return q.tr == r.k end) end,
        run = function(r)
          local items = {}
          for _, x in ipairs(REASONS) do items[#items + 1] = { text = x[2], onClick = function() TA.removeFromTracker(r, x[1]) end } end
          ui.menu(nil, items, r.q .. "x " .. ns.itemName(r.item) .. ": why?")
        end },
      checkAction(),
    },
    onClick = function(r) TA.menu(r, pg.sec) end,
  })
  v[5] = T.table(pg.views, {
    sortId = "tab:TabAuctions:watch", sort = { key = "n", desc = false }, empty = "Nothing watched yet: click a row on another view > Watch.",
    columns = {
      T.col.item("Item"),
      { key = "h", label = "House", width = 58, prio = 60, text = function(r) return HOUSE[r.h] or r.h or "" end },
      { key = "v", label = "Now", width = 72, min = 46, prio = 90, align = "RIGHT", text = function(r)
          if r.pend == "on" then return WARN .. "at save|r" end
          if r.v then return ns.money(r.v) end
          return r.last and (MUTED .. ns.money(r.last) .. "|r") or "" end,
        short = function(r)
          if r.v then return T.moneyShort(r.v) end
          return r.last and (MUTED .. T.moneyShort(r.last, true) .. "|r") or nil end,
        value = function(r) return tonumber(r.v or r.last) end },
      T.col.trust("Trust", 80, 70),
    },
    tooltip = function(r)
      local l = {}
      if r.pend == "on" then l[#l + 1] = "Added in game: on the app's watchlist after your next save." end
      if r.pend == "off" then l[#l + 1] = "Leaves the watchlist with your next save." end
      if not r.v and r.last then l[#l + 1] = { "Last seen (not current)", ns.money(r.last) } end
      if r.ob then l[#l + 1] = { "Price from", ns.ago(math.max(0, now() - r.ob)) } end
      return l
    end,
    actions = {
      { label = "Unwatch", kind = "mark", width = 56, tip = "Stop watching (the app updates with your next save).",
        enabled = function(r) return r.m ~= nil and r.pend == nil end, run = function(r) TA.unwatch(r) end },
      checkAction("Search"),
    },
    onClick = function(r) TA.menu(r, pg.sec) end,
  })
  v[6] = T.table(pg.views, {
    sortId = "tab:TabAuctions:de", sort = { key = "cnt", desc = true },
    empty = "No disenchants yet: disenchant in game, then Save now (/reload); the app fills this view.",
    columns = {
      T.col.item("Item"),
      T.col.number("cnt", "DE", 30, 80),
      T.col.money("c", "Cost", 66, 60),
      T.col.money("rv", "Sold", 66, 50),
      { key = "pv", label = "Unsold", width = 70, min = 46, prio = 70, align = "RIGHT",
        text = function(r) local v = tonumber(r.pv); return v and v > 0 and ("~" .. ns.money(v)) or "" end,
        short = function(r) local v = tonumber(r.pv); return v and v > 0 and ("~" .. T.moneyShort(v)) or nil end,
        value = function(r) return tonumber(r.pv) end },
      T.col.trust("Trust", 70, 40),
    },
    tooltip = function(r)
      local l = { "Sold: what the materials of these disenchants sold for after the cut (actual). Unsold: the rest at the "
                  .. "sell quote now after the cut (an estimate, not a guarantee)." }
      if r.c then l[#l + 1] = { "Cost" .. (r.ce and " (partly estimated)" or ""), ns.money(r.c) } end
      if r.cu then l[#l + 1] = { "Cost unknown", r.cu .. " disenchant" .. (r.cu == 1 and "" or "s") } end
      if r.rp then l[#l + 1] = { "Profit, realised (actual)", ui.pnl(r.rp) } end
      if r.pp then l[#l + 1] = { "Profit, projected (est.)", ui.pnl(r.pp) } end
      for _, m in ipairs(type(r.m) == "table" and r.m or {}) do
        if type(m) == "table" and m[1] then l[#l + 1] = { ns.itemName(m[1]), "x" .. tostring(m[2] or "?") } end
      end
      return l
    end,
    actions = { checkAction() },
    onClick = function(r) TA.menu(r, pg.sec) end,
  })
  return v
end

-- summary line for a view
local function plural(n, w) return n .. " " .. w .. (n == 1 and "" or "s") end
function TA.summary(i, sec)
  if i == 1 then
    local s = sec.sum or {}
    local t = { (s.active or 0) .. " active, " .. (s.undercut or 0) .. " undercut (app)" }
    -- the live part right after the app's counts: a narrow window drops parts from the end (GB-133)
    local S = liveOwned()
    if S then
      local n = 0
      for _, g in ipairs(ns.mineRows()) do n = n + g.auctions end
      local u, m = ns.undercutCount()
      local nc = ns.uncheckedCount()
      t[#t + 1] = "live here: " .. plural(n, "auction") .. ", " .. u .. " undercut" .. (m > 0 and (", " .. m .. " matched") or "")
        .. (nc > 0 and (", " .. nc .. " not checked") or "")
    elseif ns.scan.ahOpen then
      t[#t + 1] = "live: press Read my auctions"
    end
    if s.ep and s.ep ~= 0 then t[#t + 1] = "expected profit (est.) " .. ui.pnl(s.ep) end
    if s.lv then t[#t + 1] = "would pay " .. ns.money(s.lv) end
    if s.sw and s.sw > 0 then t[#t + 1] = "sold, in the mailbox " .. ns.money(s.sw) end
    return table.concat(t, " · ")
  elseif i == 2 then
    local s = sec.stot or {}
    return string.format("%d days: %d sold, %s net · %d expired · sell-through %s", s.days or 30, s.sold or 0, ns.money(s.net or 0),
      s.exp or 0, s.st and pct(s.st) or "n/a")
  elseif i == 3 then
    return "Your auction mail, newest first" .. ((histMemo.extra or 0) > 0 and (" · " .. histMemo.extra .. " read in game since the app's data") or "")
  elseif i == 4 then
    local s, t = sec.tsum or {}, {}
    if s.flip then t[#t + 1] = string.format("Flips: %s realised (%d), open %s expected", ui.pnl(s.flip.profit), s.flip.units or 0, ui.pnl(s.flip.oe)) end
    if s.craft then t[#t + 1] = string.format("Crafts: %s realised (%d), open %s expected", ui.pnl(s.craft.profit), s.craft.units or 0, ui.pnl(s.craft.oe)) end
    if #t == 0 then return "No tracker data yet." end
    return table.concat(t, " · ") .. " · " .. (s.days or 60) .. " days"
  elseif i == 6 then
    local s, t = sec.dsum or {}, {}
    local new = ns.de and ns.de.since and ns.de.since(T.secTime(sec) or 0) or 0
    if (s.n or 0) == 0 and new == 0 then return "No disenchants yet: disenchant in game, then Save now." end
    t[#t + 1] = string.format("%d disenchanted (%d days)", s.n or 0, s.days or 60)
    if new > 0 then t[#t + 1] = new .. " in game since the app's data" end
    if s.cost then t[#t + 1] = "cost " .. ns.money(s.cost) end
    t[#t + 1] = "sold " .. ns.money(s.rv or 0)
    if s.pv and s.pv > 0 then t[#t + 1] = "unsold ~" .. ns.money(s.pv) .. " (est.)" end
    if s.pp then t[#t + 1] = "profit ~" .. ui.pnl(s.pp) .. " (est.)" end
    if s.luck then t[#t + 1] = string.format("luck %.2fx typical", s.luck) end
    return table.concat(t, " · ")
  end
  local q, n = GoldIntelDB.tabReq or {}, 0
  for _, r in ipairs(q) do if r.op == "watch" or r.op == "unwatch" then n = n + 1 end end
  return plural(#rowsOf(sec.watch), "item") .. " watched" .. (n > 0 and (" · " .. plural(n, "change") .. " at your next save") or "")
end

function TA.select(i)
  local pg = TA.page
  if not pg then return end
  ns.shell.settings().tabAuctionsView = i
  pg.bar:Select(i, true)
  for j, tb in ipairs(pg.views.list) do tb:SetShown(j == i) end
  if ns.shell.refresh then ns.shell.refresh() end
end

T.register({
  key = "TabAuctions", label = "My auctions & trackers", nav = "Trackers", icon = "Interface\\Icons\\INV_Misc_Coin_02", order = 30,
  ext = "auctions", versions = { 1 },
  build = function(pg, tab)
    TA.page = pg
    pg.bar = ui.tabs(pg.body, TA.views, function(i) TA.select(i) end, 72)
    pg.bar:SetPoint("TOPLEFT")
    pg.bar:SetPoint("TOPRIGHT")
    -- the summary drops whole " · " parts that don't fit (never half a money value); the whole line on hover
    pg.sum = T.fitLine(pg.body, "tiny", C.muted)
    pg.sum:SetPoint("TOPLEFT", 0, -28)
    pg.sum:SetPoint("RIGHT")
    pg.views = CreateFrame("Frame", nil, pg.body)
    pg.views:SetPoint("TOPLEFT", 0, -44)
    pg.views:SetPoint("BOTTOMRIGHT")
    pg.views.list = tables(pg)
    for _, tb in ipairs(pg.views.list) do tb:SetPoint("TOPLEFT"); tb:SetPoint("BOTTOMRIGHT") end
    local i = tonumber(ns.shell.settings().tabAuctionsView) or 1
    if i < 1 or i > #TA.views then i = 1 end
    pg.view = i
    pg.bar:Select(i, true)
    for j, tb in ipairs(pg.views.list) do tb:SetShown(j == i) end
  end,
  refresh = function(pg, sec)
    TA.prune(sec)
    pg.sec = sec
    local i = pg.bar.selected or 1
    local rows, total
    if i == 1 then rows, total = TA.mineRows(sec)
    elseif i == 3 then rows, total = TA.histRows(sec)
    elseif i == 5 then rows, total = TA.watchRows(sec)
    else
      local part = i == 2 and sec.sales or i == 6 and sec.de or sec.track
      rows = rowsOf(part)
      total = tonumber(type(part) == "table" and part.total) or #rows
    end
    pg.views.list[i]:SetRows(rows, sec)
    pg.sum:SetText(TA.summary(i, sec))
    local extra = TA.views[i]
    if i == 1 then extra = liveOwned() and "live + app" or "app" end
    return #rows, total, extra
  end,
  -- the action bar: one AH request per press, through the core one-press functions
  action = function(pg, sec)
    local q = #(GoldIntelDB.tabReq or {})
    local waiting = q > 0 and (plural(q, "change") .. " go to the app with your next save. ") or ""
    local msg = ns.sell and ns.sell.message
    if ns.scan.ahOpen then
      if not ns.sell.ownedAt then
        return "Read my auctions", true, ns.queryOwned, "Save now", true, ns.askSave,
          waiting .. "One press asks the AH for your auctions here; the rows then show live."
      end
      local c = ns.cancelRows()[1]
      if c then
        return "Cancel " .. ns.itemName(c.id), true, ns.cancelNext, "Save now", true, ns.askSave,
          msg or (waiting .. "Undercut: your rules repost at " .. ns.money(c.repost) .. ".")
      end
      local n = ns.uncheckedCount()
      if n > 0 then
        return "Check next (" .. n .. ")", true, ns.checkNext, "Save now", true, ns.askSave,
          msg or (waiting .. "One search per press for your listings not checked in the last 15 minutes.")
      end
    end
    return "Save now", true, ns.askSave, nil, nil, nil,
      waiting .. (T.ageText(sec)) .. ". Save now (/reload) loads newer numbers from the app."
  end,
})

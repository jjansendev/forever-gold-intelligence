-- Auction mail: sales ("Auction successful"), purchases (won/bought), expired and cancelled auctions.
-- Read from the mailbox's invoice info when you open it; reading takes nothing (Collect all / Collect
-- cart items in Extras.lua take mail only when you press them). Each mail is
-- recorded once (fingerprint: kind, item, quantity, amount and when it arrived to the nearest 10 min,
-- plus #k: identical mails in one pass through the mailbox are the 1st, 2nd, ... of their kind, so three
-- identical sales are three records, and opening the mailbox again adds none).
-- The app turns sales into real sale prices and your auction profit.
local _, ns = ...

local MAX = 2000
local DAY = 86400
local MAIL_DAYS = 30              -- auction mail lasts 30 days, so arrival ~= now - (30 - daysLeft) days

-- "Auction expired: %s" -> "^Auction expired: (.+)$" (client's own localized strings when present)
local function subjectPattern(global, english)
  local s = type(global) == "string" and global or english
  s = s:gsub("([%(%)%.%+%-%*%?%[%]%^%$])", "%%%1")
  s = s:gsub("%%s", "(.+)")
  return "^" .. s .. "$"
end
local EXPIRED = subjectPattern(AUCTION_EXPIRED_MAIL_SUBJECT, "Auction expired: %s")
local CANCELLED = subjectPattern(AUCTION_REMOVED_MAIL_SUBJECT, "Auction cancelled: %s")

local nameIndex
local function idForName(name)
  if not name then return nil end
  if not nameIndex then
    nameIndex = {}
    for id, e in pairs(GoldIntelDB.items) do if e.name then nameIndex[e.name] = id end end
  end
  return nameIndex[name]
end
ns.listen("NAMES", function() nameIndex = nil end)
ns.idForName = idForName

-- Fingerprints from before #k (addon schema 1) stood for the first of their kind: they become #1.
function ns.migrateMailSeen(c)
  if not c or type(c.mailSeen) ~= "table" or c.mailSeenK then return end
  local moved = {}
  for k, t in pairs(c.mailSeen) do
    if type(k) == "string" and not string.find(k, "#", 1, true) then moved[k] = t end
  end
  for k, t in pairs(moved) do
    c.mailSeen[k] = nil
    if c.mailSeen[k .. "#1"] == nil then c.mailSeen[k .. "#1"] = t end
  end
  c.mailSeenK = 1
end

local function store(c, key, rec)
  c.mailSeen = c.mailSeen or {}
  if c.mailSeen[key] then return false end
  c.mailSeen[key] = rec.t
  local list = c[rec.list]
  rec.list = nil
  rec.rt = ns.now()                     -- when recorded (for clean-up after the app imported it)
  table.insert(list, rec)
  while #list > MAX do table.remove(list, 1) end
  return true
end

-- Read one mail; returns the record (not yet stored) or nil.
function ns.readMail(i)
  local ok, _, _, sender, subject, money, _, daysLeft, hasItem = pcall(GetInboxHeaderInfo, i)
  if not ok or not subject or ns.isSecret(subject) then return nil end
  local t = ns.now() - math.floor((MAIL_DAYS - (tonumber(daysLeft) or MAIL_DAYS)) * DAY)
  local okI, kind, itemName, other, bid, buyout, deposit, cut, _, _, _, count = pcall(GetInboxInvoiceInfo, i)
  if okI and kind and not ns.isSecret(kind) then
    count = tonumber(count) or 1
    if kind == "seller" then
      return { list = "sales", t = t, id = idForName(itemName), name = itemName, qty = count, gross = tonumber(bid) or 0,
               cut = tonumber(cut) or 0, deposit = tonumber(deposit) or 0, net = tonumber(money) or 0,
               buyer = other, house = sender, buyout = (tonumber(buyout) or 0) > 0 and (tonumber(bid) == tonumber(buyout)) or nil }
    elseif kind == "buyer" then
      local itemID
      if hasItem then
        local okA, _, aid = pcall(GetInboxItem, i, 1)
        if okA and type(aid) == "number" then itemID = aid end
      end
      return { list = "purchases", t = t, id = itemID or idForName(itemName), name = itemName, qty = count,
               paid = tonumber(bid) or 0, seller = other, house = sender }
    end
    return nil                                   -- e.g. "seller_temp_invoice": payment still on its way
  end
  local exp = string.match(subject, EXPIRED)
  local can = not exp and string.match(subject, CANCELLED)
  if exp or can then
    local itemID, qty
    if hasItem then
      local okA, _, aid, _, n = pcall(GetInboxItem, i, 1)
      if okA then itemID, qty = (type(aid) == "number") and aid or nil, tonumber(n) end
    end
    local name = exp or can
    return { list = "returns", t = t, id = itemID or idForName(name), name = name, qty = qty or 1,
             why = exp and "expired" or "cancelled", house = sender }
  end
  return nil
end

function ns.scanMailbox()
  local c = ns.char()
  if not c then return 0 end
  c.sales, c.purchases, c.returns = c.sales or {}, c.purchases or {}, c.returns or {}
  local okN, n = pcall(GetInboxNumItems)
  if not okN or type(n) ~= "number" then return 0 end
  local added, gold = { sales = 0, purchases = 0, returns = 0 }, 0
  local occurrences = {}
  ns.migrateMailSeen(c)
  for i = 1, n do
    local rec = ns.readMail(i)
    if rec then
      local base = table.concat({ rec.list, tostring(rec.name), tostring(rec.qty), tostring(rec.gross or rec.paid or 0),
                                  tostring(math.floor(rec.t / 600)) }, "|")
      local k = (occurrences[base] or 0) + 1
      occurrences[base] = k
      rec.k = k                                   -- the app's fingerprint tells identical mails apart by k
      local key = base .. "#" .. k
      local list = rec.list
      if store(c, key, rec) then
        added[list] = added[list] + 1
        if list == "sales" then gold = gold + (rec.net or 0) end
      end
    end
  end
  -- forget fingerprints of mail that can no longer be in the box (older than 31 days)
  for k, t in pairs(c.mailSeen or {}) do if ns.now() - t > 31 * DAY then c.mailSeen[k] = nil end end
  local total = added.sales + added.purchases + added.returns
  if total > 0 and ns.markDirty then ns.markDirty("sales", total) end
  if total > 0 then
    ns.print(string.format("Recorded %d sale(s)%s, %d purchase(s), %d expired/cancelled from your mail.",
      added.sales, added.sales > 0 and (" (" .. ns.money(gold) .. ")") or "", added.purchases, added.returns))
  end
  return total
end

local pendingScan
ns.on("MAIL_INBOX_UPDATE", function()
  if pendingScan then return end                  -- the event fires in bursts; read once it settles
  pendingScan = true
  C_Timer.After(0.5, function() pendingScan = nil; ns.scanMailbox() end)
end)

-- Small helpers around the edges:
--   Sold toasts    "A buyer has been found for your auction of X" pops up with what you listed it
--                  at, and counts toward today's sales (the window's Sold badge).
--   Mail helper    two buttons on the mailbox: Collect all (gold and items) and Collect cart items
--                  (only items on your Gold Intel cart). One press starts it; it takes one thing every
--                  0.35 s, skips cash-on-delivery mail and stops when your bags are full or you close
--                  the mailbox.
--   Send crafting  "Send to <crafter>" on the mailbox: mails the materials your saved crafting plan
--   materials      needs on the character that crafts them, from this character's bags. Press 1
--                  attaches (up to 12 stacks), press 2 sends that one mail. Only what the game shows
--                  attached when it sends (GetSendMailItem) is remembered as sent, per plan.
--   Bag colours    a small mark on bag items: green = auction it, gold = vendor it, purple =
--                  disenchant it (same verdict as the tooltip). Settings > Colour bag items.
local _, ns = ...
local ui, C = ns.ui, ns.ui.C
local D = ns.data

local function UIS() return ns.shell and ns.shell.settings() or {} end
local function today()
  if type(date) == "function" then return date("%Y-%m-%d") end
  return tostring(math.floor(ns.now() / 86400))
end

-- ── sold toasts ────────────────────────────────────────────────────────────
local function pattern(global, english)
  local s = type(global) == "string" and global or english
  s = s:gsub("([%(%)%.%+%-%*%?%[%]%^%$])", "%%%1")
  s = s:gsub("%%s", "(.+)")
  return "^" .. s .. "$"
end

local function soldBook()
  local b = GoldIntelDB.sold
  if not b or b.day ~= today() then
    b = { day = today(), n = 0, gold = 0, items = {} }
    GoldIntelDB.sold = b
  end
  return b
end
-- Sales today: the game's "A buyer has been found" messages; when none were seen (the message may differ on
-- Forever, or the sales happened offline) the sales read from this character's mail today instead (GB-158).
-- Returns count, gold, source ("chat": listed price before the cut | "mail": what the mail paid).
local function dayStart()
  local now = ns.now()
  if type(date) == "function" then
    local ok, d = pcall(date, "*t", now)
    if ok and type(d) == "table" and d.hour then return now - (d.hour * 3600 + d.min * 60 + d.sec) end
  end
  return math.floor(now / 86400) * 86400
end
function ns.soldToday()
  local b = GoldIntelDB.sold
  if b and b.day == today() and b.n > 0 then return b.n, b.gold, "chat" end
  local c = ns.char()
  local from, n, gold = dayStart(), 0, 0
  for _, s in ipairs(c and c.sales or {}) do
    if (s.t or 0) >= from then n, gold = n + 1, gold + (s.net or 0) end
  end
  if n > 0 then return n, gold, "mail" end
  return 0, 0, "chat"
end

-- what you had it listed at: your cheapest listing of the item (it sells first)
local function listedAt(id)
  local best
  for _, a in ipairs(ns.sell and ns.sell.owned or {}) do
    if a.id == id then
      local total = (a.unit or 0) * (a.qty or 1)
      if not best or a.unit < best.unit then best = { unit = a.unit, total = total, qty = a.qty } end
    end
  end
  if best then return best.total, best.qty end
  local c = ns.char()
  for _, line in ipairs(c and c.inventory and c.inventory.auctions and c.inventory.auctions.list or {}) do
    local total, qty = ns.ownedLineTotal(line, id)
    if total then return total, qty end
  end
  return nil
end

local toast
local function showToast(title, text)
  if not toast then
    toast = CreateFrame("Frame", "GoldIntelToast", UIParent)
    toast:SetSize(300, 46)
    toast:SetPoint("TOP", 0, -150)
    toast:SetFrameStrata("HIGH")
    local bg = toast:CreateTexture(nil, "BACKGROUND")
    bg:SetAllPoints()
    ui.paint(bg, C.header)
    local edge = toast:CreateTexture(nil, "ARTWORK")
    edge:SetPoint("TOPLEFT")
    edge:SetPoint("BOTTOMLEFT")
    edge:SetWidth(3)
    ui.paint(edge, C.good)
    toast.icon = toast:CreateTexture(nil, "ARTWORK")
    toast.icon:SetSize(30, 30)
    toast.icon:SetPoint("LEFT", 10, 0)
    toast.icon:SetTexture("Interface\\Icons\\INV_Misc_Coin_01")
    toast.title = ui.text(toast, "normal", C.good)
    toast.title:SetPoint("TOPLEFT", 48, -7)
    toast.title:SetPoint("RIGHT", -8, 0)
    toast.title:SetWordWrap(false)
    toast.text = ui.text(toast, "small", C.text)
    toast.text:SetPoint("TOPLEFT", 48, -26)
    toast.text:SetPoint("RIGHT", -8, 0)
    toast.text:SetWordWrap(false)
    -- scalable from Settings > Windows (it never takes the mouse, so no grip and no title bar)
    if ns.windows then ns.windows.register(toast, "GoldIntelToast", { label = "Sale pop-up", resize = false, w = 300, h = 46 }) end
  end
  toast.title:SetText(title)
  toast.text:SetText(text)
  toast:Show()
  if toast.timer then toast.timer:Cancel() end
  toast.timer = C_Timer.NewTimer(5, function() toast:Hide() end)
end
ns.showToast = showToast

local SOLD
ns.on("CHAT_MSG_SYSTEM", function(_, msg)
  if type(msg) ~= "string" or ns.isSecret(msg) then return end
  SOLD = SOLD or pattern(ERR_AUCTION_SOLD_S, "A buyer has been found for your auction of %s.")
  local name = string.match(msg, SOLD)
  if not name then return end
  local id = ns.idForName and ns.idForName(name)
  local amount = id and listedAt(id)
  local b = soldBook()
  b.n = b.n + 1
  b.gold = b.gold + (amount or 0)
  table.insert(b.items, { name = name, id = id, gold = amount, t = ns.now() })
  while #b.items > 30 do table.remove(b.items, 1) end
  if UIS().toasts ~= false then
    showToast("Sold: " .. name, (amount and ("Listed at " .. ns.money(amount) .. " (before the AH cut). ") or "")
      .. "Today: " .. b.n .. " sale" .. (b.n == 1 and "" or "s"))
  end
  ns.emit("SOLD")
end)

-- ── mail helper ────────────────────────────────────────────────────────────
local M = { running = false }
ns.mail = M
local GAP = 0.35
-- the "Send crafting materials" state (below), declared before the MAIL_CLOSED handler that clears it
-- (GB-072: it used to clear a global): prep = attached, not sent yet; pending = sent, waiting for the server
local pending, prep

local function cartIds()
  local ids = {}
  for _, c in ipairs(ns.cartList and ns.cartList() or {}) do ids[c.id] = true end
  return ids
end

local function setStatus(t)
  M.status = t
  if M.bar then M.bar.status:SetText(t or "") end
end

-- What was taken is what arrived, not what was asked for (GB-073): gold is the money gained since the start,
-- items the attachments gone from the mailbox. A take the server hasn't answered yet is waited for (up to
-- WAIT s) instead of being sent again, so a slow server neither doubles the count nor the requests.
local WAIT = 2
local function attachments(want)
  local okN, n = pcall(GetInboxNumItems)
  if not okN or type(n) ~= "number" then return nil end
  local total = 0
  for i = 1, n do
    local ok, _, _, _, _, _, cod, _, hasItem = pcall(GetInboxHeaderInfo, i)
    if ok and hasItem and not (cod and cod > 0) then
      local left = type(hasItem) == "number" and hasItem or 1
      for a = 1, (ATTACHMENTS_MAX_RECEIVE or 12) do
        if left <= 0 then break end
        local okI, name, itemID = pcall(GetInboxItem, i, a)
        if okI and name then
          left = left - 1
          if not want or (itemID and want[itemID]) then total = total + 1 end
        end
      end
    end
  end
  return total
end

local function tally()
  local money = GetMoney and GetMoney() or 0
  M.gold = math.max(0, money - (M.money0 or money))
  local now = attachments(M.want)
  if now and M.items0 then M.items = math.max(0, M.items0 - now) end
end

local function stopText(why)
  return string.format("%s Took %s and %d item%s.", why or "Done.", ns.money(M.gold), M.items, M.items == 1 and "" or "s")
end

local function stop(why)
  if not M.running then return end
  M.running = false
  if M.timer then M.timer:Cancel(); M.timer = nil end
  if why ~= "Mailbox closed." then tally() end
  M.why, M.settleUntil = why, GetTime() + WAIT     -- answers still arriving update the figure for a moment
  setStatus(stopText(why))
  if M.bar then M.bar.all:SetText("Collect all"); M.bar.cart:SetText("Collect cart items") end
end
local function settle()
  if M.running or not M.settleUntil or GetTime() > M.settleUntil or M.why == "Mailbox closed." then return end
  tally()
  setStatus(stopText(M.why))
end
ns.on("PLAYER_MONEY", settle)
ns.on("MAIL_INBOX_UPDATE", settle)

local function step()
  M.timer = nil
  if not M.running then return end
  local okN, n = pcall(GetInboxNumItems)
  if not okN or type(n) ~= "number" then return stop("Couldn't read the mailbox.") end
  tally()
  local want = M.want
  local f = M.flight
  for i = n, 1, -1 do
    local ok, _, _, _, _, money, cod, _, hasItem = pcall(GetInboxHeaderInfo, i)
    if ok and not (cod and cod > 0) then
      if M.mode == "all" and money and money > 0 and not M.skip["m" .. i .. ":" .. money] then
        local key = "m" .. i .. ":" .. money
        if f and f.key == key and GetTime() - f.at < WAIT then          -- still in flight: wait for it
          M.timer = C_Timer.NewTimer(GAP, step)
          return
        end
        M.tries[key] = (M.tries[key] or 0) + 1
        if M.tries[key] > 3 then M.skip[key] = true
        else
          M.flight = { key = key, at = GetTime() }
          pcall(TakeInboxMoney, i)
          M.timer = C_Timer.NewTimer(GAP, step)
          return
        end
      end
      if hasItem then
        for a = 1, (ATTACHMENTS_MAX_RECEIVE or 12) do
          local okI, name, itemID = pcall(GetInboxItem, i, a)
          if okI and name and (not want or (itemID and want[itemID])) then
            local key = i .. ":" .. a .. ":" .. tostring(itemID)
            if f and f.key == key and GetTime() - f.at < WAIT then
              M.timer = C_Timer.NewTimer(GAP, step)
              return
            end
            M.tries[key] = (M.tries[key] or 0) + 1
            if M.tries[key] <= 3 then
              M.flight = { key = key, at = GetTime() }
              pcall(TakeInboxItem, i, a)
              M.timer = C_Timer.NewTimer(GAP, step)
              return
            end
          end
        end
      end
    end
  end
  stop("Done.")
end

function ns.mailCollect(mode)
  if M.running then return stop("Stopped.") end
  M.running, M.mode, M.gold, M.items, M.tries, M.skip, M.flight = true, mode, 0, 0, {}, {}, nil
  M.want = mode == "cart" and cartIds() or nil
  M.money0 = GetMoney and GetMoney() or 0
  M.items0 = attachments(M.want)
  if M.bar then
    if mode == "all" then M.bar.all:SetText("Stop") else M.bar.cart:SetText("Stop") end
  end
  setStatus(mode == "cart" and "Collecting cart items..." or "Collecting...")
  step()
end

-- bags full: the game's own message (the English "full" match only where the client has no ERR_INV_FULL)
ns.on("UI_ERROR_MESSAGE", function(_, _, msg)
  if not M.running or type(msg) ~= "string" or ns.isSecret(msg) then return end
  local full = (ERR_INV_FULL and msg == ERR_INV_FULL) or (ERR_BAG_FULL and msg == ERR_BAG_FULL)
    or (not ERR_INV_FULL and msg:find("full"))
  if full then stop("Your bags are full.") end
end)
ns.on("MAIL_CLOSED", function() stop("Mailbox closed.") end)

-- closing the mailbox puts the attachments back: a prepared mail is gone. A sent one still waits for its
-- answer (it may come after the close); a stale one is dropped at the next visit.
ns.on("MAIL_CLOSED", function()
  prep = nil
  if M.bar and M.bar.send and ns.paintSendButton then ns.paintSendButton() end
end)
ns.on("MAIL_SHOW", function() if pending and GetTime() - (pending.at or 0) > 10 then pending = nil end end)
ns.on("MAIL_SHOW", function()
  if not M.bar and MailFrame then
    local bar = CreateFrame("Frame", "GoldIntelMailBar", MailFrame)
    bar:SetSize(338, 30)
    bar:SetPoint("TOPLEFT", MailFrame, "BOTTOMLEFT", 0, -2)
    local bg = bar:CreateTexture(nil, "BACKGROUND")
    bg:SetAllPoints()
    ui.paint(bg, C.bg)
    bar.all = ui.button(bar, "Collect all", 100, 22, "primary")
    bar.all:SetPoint("LEFT", 4, 0)
    bar.all:SetScript("OnClick", ns.pressed(function() ns.mailCollect("all") end))
    bar.all:SetTip("Collect all", "Takes the gold and items from every mail (not cash on delivery). Stops when your bags are full.")
    bar.cart = ui.button(bar, "Collect cart items", 120, 22)
    bar.cart:SetPoint("LEFT", bar.all, "RIGHT", 4, 0)
    bar.cart:SetScript("OnClick", ns.pressed(function() ns.mailCollect("cart") end))
    bar.cart:SetTip("Collect cart items", "Takes only items on your Gold Intel cart (what you bought for it arrives here).")
    bar.send = ui.button(bar, "Send", 130, 22, "primary")
    bar.send:SetPoint("LEFT", bar.cart, "RIGHT", 4, 0)
    bar.send:SetScript("OnClick", ns.pressed(function() ns.sendNextMaterials() end))
    bar.send:Hide()
    bar.status = ui.text(bar, "tiny", C.muted)
    bar.status:SetPoint("LEFT", bar.send, "RIGHT", 6, 0)
    bar.status:SetPoint("RIGHT", -4, 0)
    bar.status:SetWordWrap(false)
    M.bar = bar
  end
  if M.bar then
    -- sit right under the Inbox / Send Mail tabs (anchored to the tab itself, so it never covers them)
    M.bar:ClearAllPoints()
    local tab = _G.MailFrameTab1
    if tab then
      M.bar:SetPoint("TOPLEFT", tab, "BOTTOMLEFT", 0, -2)
    else
      M.bar:SetPoint("TOPLEFT", MailFrame, "BOTTOMLEFT", 0, -36)
    end
    M.bar:SetWidth(480)
    M.bar:Show()
    setStatus(nil)
    if ns.paintSendButton then ns.paintSendButton() end
  end
end)

-- ── send crafting materials to the crafters ────────────────────────────────
-- GoldIntelData.mailPlan = { id = plan, items = { { to = "Gearhead", id = itemID, q = qty }, ... } }
local SEND_MAX = ATTACHMENTS_MAX_SEND or 12
local function sentBook(planId)
  local b = GoldIntelDB.mailSent
  if not b or b.plan ~= planId then b = { plan = planId, sent = {} }; GoldIntelDB.mailSent = b end
  return b
end

local function bagStacks(id)
  local out = {}
  for bag = 0, ns.lastBag() do
    local ok, n = pcall(C_Container.GetContainerNumSlots, bag)
    for slot = 1, (ok and n or 0) do
      local okI, info = pcall(C_Container.GetContainerItemInfo, bag, slot)
      if okI and type(info) == "table" and info.itemID == id and not info.isLocked then
        out[#out + 1] = { bag = bag, slot = slot, count = info.stackCount or 1 }
      end
    end
  end
  table.sort(out, function(a, b) return a.count > b.count end)
  return out
end

-- what this character can mail now: { { to, items = { { id, qty } }, total } } in recipient order
function ns.materialsToSend()
  local mp = D.ok() and type(GoldIntelData.mailPlan) == "table" and GoldIntelData.mailPlan
  if not mp or type(mp.items) ~= "table" then return {} end
  local book = sentBook(mp.id)
  local by, order = {}, {}
  for _, it in ipairs(mp.items) do
    if it.to and not ns.isMyCharacter(it.to, it.g) then           -- "Name Surname" is still me (GB-031)
      local left = (it.q or 0) - (book.sent[it.to .. ":" .. it.id] or 0)
      local have = 0
      for _, st in ipairs(bagStacks(it.id)) do have = have + st.count end
      local qty = math.min(left, have)
      if qty > 0 then
        if not by[it.to] then by[it.to] = { to = it.to, items = {}, total = 0 }; order[#order + 1] = by[it.to] end
        table.insert(by[it.to].items, { id = it.id, qty = qty })
        by[it.to].total = by[it.to].total + qty
      end
    end
  end
  return order
end

-- What the Send Mail frame really holds now: itemID -> count (nil if the client can't say).
local function attachedNow()
  if not GetSendMailItem then return nil end
  local out = {}
  for slot = 1, SEND_MAX do
    local ok, name, itemID, _, count = pcall(GetSendMailItem, slot)
    if ok and name and type(itemID) == "number" and not ns.isSecret(itemID) then
      out[itemID] = (out[itemID] or 0) + (tonumber(count) or 1)
    end
  end
  return out
end

-- Press 1 attaches (prep), press 2 sends: the client confirms attachments asynchronously
-- (MAIL_SEND_INFO_UPDATE), so the mail never goes out with a half-done split (GI-036; timing on
-- Forever UNVERIFIED, C-21). Still one press per mail sent.
function ns.sendNextMaterials()
  if pending then return setStatus("Waiting for the last mail to go...") end
  if prep then
    local now = attachedNow()
    local items, n = {}, 0
    if now then
      for id, q in pairs(now) do if prep.want[id] then items[id] = math.min(q, prep.want[id]); n = n + items[id] end end
    else
      items, n = prep.items, prep.n                    -- no read-back on this client: what was attached
    end
    if n == 0 then prep = nil; return setStatus("Nothing is attached any more (items locked or moved?). Press Send to try again.") end
    local subject = "Gold Intel: crafting materials"
    if SendMailNameEditBox then SendMailNameEditBox:SetText(ns.mailName(prep.to)) end
    if SendMailSubjectEditBox then SendMailSubjectEditBox:SetText(subject) end
    pending = { to = prep.to, items = items, plan = prep.plan, readBack = now ~= nil, at = GetTime() }
    local to = ns.mailName(prep.to)                     -- the game's name, without the app's surname (GB-031)
    prep = nil
    local ok = pcall(SendMail, to, subject, "")
    if not ok then pending = nil; return setStatus("Couldn't send the mail.") end
    return setStatus("Sending " .. n .. " item" .. (n == 1 and "" or "s") .. " to " .. to .. "...")
  end
  local todo = ns.materialsToSend()[1]
  if not todo then setStatus("Nothing to send from this character for your crafting plan."); return end
  if MailFrameTab_OnClick and MailFrameTab2 then pcall(MailFrameTab_OnClick, MailFrameTab2, 2) end
  if ClearSendMail then pcall(ClearSendMail) end
  local slot, attached, want, n = 1, {}, {}, 0
  for _, it in ipairs(todo.items) do
    local left = it.qty
    want[it.id] = it.qty
    for _, st in ipairs(bagStacks(it.id)) do
      if left <= 0 or slot > SEND_MAX then break end
      local take = math.min(left, st.count)
      if take < st.count then pcall(C_Container.SplitContainerItem, st.bag, st.slot, take)
      else pcall(C_Container.PickupContainerItem, st.bag, st.slot) end
      pcall(ClickSendMailItemButton, slot)
      attached[it.id] = (attached[it.id] or 0) + take
      slot, left, n = slot + 1, left - take, n + take
    end
  end
  -- anything still on the cursor (a split that didn't attach) goes back
  if CursorHasItem and ClearCursor then local okC, has = pcall(CursorHasItem); if okC and has then pcall(ClearCursor) end end
  if slot == 1 then return setStatus("Couldn't attach anything (items locked?).") end
  prep = { to = todo.to, items = attached, want = want, n = n, plan = GoldIntelData.mailPlan.id }
  setStatus(string.format("Attached %d item%s for %s: press Send again to mail them.", n, n == 1 and "" or "s", todo.to))
  if M.bar and M.bar.send then M.bar.send:SetText("Mail it to " .. todo.to) end
end

local function paintSendButton()
  if not M.bar or not M.bar.send then return end
  if prep then return end                          -- "Mail it to ..." until that press
  local todo = ns.materialsToSend()
  local first = todo[1]
  if first then M.bar.send:Show() else M.bar.send:Hide() end
  if first then
    M.bar.send:SetText("Send to " .. first.to .. (#todo > 1 and (" (+" .. (#todo - 1) .. ")") or ""))
    local lines = {}
    for _, it in ipairs(first.items) do lines[#lines + 1] = it.qty .. "x " .. ns.itemName(it.id) end
    M.bar.send.tipText = "Mails your crafting plan's materials to " .. first.to .. ": " .. table.concat(lines, ", ")
      .. ". One press, one mail (up to 12 stacks); postage applies."
    M.bar.send:SetTip("Send crafting materials", M.bar.send.tipText)
  end
end
ns.paintSendButton = paintSendButton

ns.on("MAIL_SEND_SUCCESS", function()
  if not pending then return end                 -- a mail you sent by hand: nothing to credit
  local book = sentBook(pending.plan)
  for id, q in pairs(pending.items) do             -- what the game showed attached as it sent
    local k = pending.to .. ":" .. id
    book.sent[k] = (book.sent[k] or 0) + q
  end
  setStatus("Sent to " .. pending.to .. ".")
  pending = nil
  C_Timer.After(0.5, paintSendButton)
end)
ns.on("MAIL_FAILED", function()
  prep = nil
  if pending then setStatus("The mail to " .. pending.to .. " didn't go (check the name, postage or attachments)."); pending = nil end
  if ClearSendMail then pcall(ClearSendMail) end
end)
ns.on("BAG_UPDATE_DELAYED", function() if M.bar and M.bar:IsShown() then paintSendButton() end end)

-- ── bag colours ────────────────────────────────────────────────────────────
-- auction: the palette's good; vendor: its gold; disenchant: the game's epic purple (the enchanting colour)
local MARK = { auction = ui.tint(C.good, 0.95), vendor = ui.tint(C.gold, 0.95), disenchant = ui.tint(ui.qualityColor(4), 0.95) }

local function markFor(bag, slot)
  local ok, info = pcall(C_Container.GetContainerItemInfo, bag, slot)
  if not ok or type(info) ~= "table" or not info.itemID or ns.isSecret(info.itemID) then return nil end
  if info.quality == 0 then return nil end                         -- junk: sold for you anyway
  local v = D.verdict(info.itemID)
  if not v then return nil end
  if v.disenchant then return "disenchant" end
  if v.auction then return (not info.isBound) and "auction" or nil end
  return "vendor"
end
ns.bagMarkFor = markFor

local function paint(btn, bag, slot)
  if not btn or not btn.CreateTexture then return end
  local kind = UIS().bagColors ~= false and bag and slot and markFor(bag, slot) or nil
  if not btn.giMark then
    if not kind then return end
    local t = btn:CreateTexture(nil, "OVERLAY")
    t:SetSize(8, 8)
    t:SetPoint("TOPLEFT", 3, -3)
    btn.giMark = t
  end
  if kind then ui.paint(btn.giMark, MARK[kind]); btn.giMark:Show() else btn.giMark:Hide() end
  btn.giKind = kind
end

local function paintFrame(f)
  if not f or not f.IsShown or not f:IsShown() then return end
  if f.EnumerateValidItems then
    for _, btn in f:EnumerateValidItems() do
      local bag = btn.GetBagID and btn:GetBagID() or (f.GetID and f:GetID())
      paint(btn, bag, btn:GetID())
    end
  elseif f.GetName and f:GetName() then
    local bag = f:GetID()
    for j = 1, (f.size or 36) do
      local btn = _G[f:GetName() .. "Item" .. j]
      if btn and btn:IsShown() then paint(btn, bag, btn:GetID()) end
    end
  end
end

function ns.paintBags()
  for i = 1, 13 do paintFrame(_G["ContainerFrame" .. i]) end
  paintFrame(_G.ContainerFrameCombinedBags)
end
local paintSoon = ns.coalesce(function() ns.paintBags() end, 0.2)

ns.on("PLAYER_LOGIN", function()
  for i = 1, 13 do
    local f = _G["ContainerFrame" .. i]
    if f and f.HookScript then f:HookScript("OnShow", paintSoon) end
  end
  if ContainerFrameCombinedBags and ContainerFrameCombinedBags.HookScript then ContainerFrameCombinedBags:HookScript("OnShow", paintSoon) end
  if type(ContainerFrame_Update) == "function" then hooksecurefunc("ContainerFrame_Update", function() paintSoon() end) end
end)
ns.on("BAG_UPDATE_DELAYED", paintSoon)
ns.listen("LOGIN", paintSoon)

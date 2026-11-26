-- Small helpers around the edges:
--   Sold toasts    "A buyer has been found for your auction of X" pops up with what you listed it
--                  at, and counts toward today's sales (the window's Sold badge).
--   Mail helper    two buttons on the mailbox: Collect all (gold and items) and Collect cart items
--                  (only items on your Gold Intel cart). One press starts it; it takes one thing every
--                  0.35 s, skips cash-on-delivery mail and stops when your bags are full or you close
--                  the mailbox.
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
function ns.soldToday()
  local b = GoldIntelDB.sold
  if not b or b.day ~= today() then return 0, 0 end
  return b.n, b.gold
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
    local lid, qty, buyout = string.match(line, "^(%d+),(%d+),(%d+)")
    if tonumber(lid) == id and tonumber(buyout) and tonumber(buyout) > 0 then return tonumber(buyout), tonumber(qty) end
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

local function cartIds()
  local ids = {}
  for _, c in ipairs(ns.cartList and ns.cartList() or {}) do ids[c.id] = true end
  return ids
end

local function setStatus(t)
  M.status = t
  if M.bar then M.bar.status:SetText(t or "") end
end

local function stop(why)
  if not M.running then return end
  M.running = false
  if M.timer then M.timer:Cancel(); M.timer = nil end
  setStatus(string.format("%s Took %s and %d item%s.", why or "Done.", ns.money(M.gold), M.items, M.items == 1 and "" or "s"))
  if M.bar then M.bar.all:SetText("Collect all"); M.bar.cart:SetText("Collect cart items") end
end

local function step()
  M.timer = nil
  if not M.running then return end
  local okN, n = pcall(GetInboxNumItems)
  if not okN or type(n) ~= "number" then return stop("Couldn't read the mailbox.") end
  local want = M.mode == "cart" and cartIds() or nil
  for i = n, 1, -1 do
    local ok, _, _, _, _, money, cod, _, hasItem = pcall(GetInboxHeaderInfo, i)
    if ok and not (cod and cod > 0) then
      if M.mode == "all" and money and money > 0 and not M.skip["m" .. i .. ":" .. money] then
        M.tries["m" .. i] = (M.tries["m" .. i] or 0) + 1
        if M.tries["m" .. i] > 3 then M.skip["m" .. i .. ":" .. money] = true
        else
          M.gold = M.gold + money
          pcall(TakeInboxMoney, i)
          M.timer = C_Timer.NewTimer(GAP, step)
          return
        end
      end
      if hasItem then
        for a = 1, (ATTACHMENTS_MAX_RECEIVE or 12) do
          local okI, name, itemID, _, count = pcall(GetInboxItem, i, a)
          if okI and name and (not want or (itemID and want[itemID])) then
            local key = i .. ":" .. a .. ":" .. tostring(itemID)
            M.tries[key] = (M.tries[key] or 0) + 1
            if M.tries[key] <= 3 then
              M.items = M.items + 1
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
  M.running, M.mode, M.gold, M.items, M.tries, M.skip = true, mode, 0, 0, {}, {}
  if M.bar then
    if mode == "all" then M.bar.all:SetText("Stop") else M.bar.cart:SetText("Stop") end
  end
  setStatus(mode == "cart" and "Collecting cart items..." or "Collecting...")
  step()
end

ns.on("UI_ERROR_MESSAGE", function(_, _, msg)
  if M.running and msg and (msg == ERR_INV_FULL or (type(msg) == "string" and msg:find("full"))) then stop("Your bags are full.") end
end)
ns.on("MAIL_CLOSED", function() stop("Mailbox closed.") end)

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
    bar.all:SetScript("OnClick", function() ns.mailCollect("all") end)
    bar.all:SetTip("Collect all", "Takes the gold and items from every mail (not cash on delivery). Stops when your bags are full.")
    bar.cart = ui.button(bar, "Collect cart items", 120, 22)
    bar.cart:SetPoint("LEFT", bar.all, "RIGHT", 4, 0)
    bar.cart:SetScript("OnClick", function() ns.mailCollect("cart") end)
    bar.cart:SetTip("Collect cart items", "Takes only items on your Gold Intel cart (what you bought for it arrives here).")
    bar.status = ui.text(bar, "tiny", C.muted)
    bar.status:SetPoint("LEFT", bar.cart, "RIGHT", 6, 0)
    bar.status:SetPoint("RIGHT", -4, 0)
    bar.status:SetWordWrap(false)
    M.bar = bar
  end
  if M.bar then M.bar:Show(); setStatus(nil) end
end)

-- ── bag colours ────────────────────────────────────────────────────────────
local MARK = { auction = { 0.30, 0.80, 0.48, 0.95 }, vendor = { 0.83, 0.69, 0.22, 0.95 }, disenchant = { 0.64, 0.21, 0.93, 0.95 } }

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

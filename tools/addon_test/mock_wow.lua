-- A small stand-in for the WoW API, enough to load Gold Intel and drive its logic offline.
-- Tests set mock state (MOCK.*) and fire events with fire(event, ...).
MOCK = {
  time = 1795600000, gametime = 1000, player = "Tester", faction = "Horde", zone = "Orgrimmar", subzone = "",
  money = 1000000, bags = {}, items = {}, merchant = nil, inbox = {}, owned = {}, replicate = {},
  commodity = {}, itemResults = {}, calls = {}, printed = {}, blocked = {}, combat = false, npcFaction = "Horde",
  -- MOCK.forbid[name] = true: calling C_AuctionHouse[name] / UseContainerItem fires ADDON_ACTION_FORBIDDEN
  -- (what the client raises for a call addons may not make); MOCK.blockBrowse / blockUse fire _BLOCKED.
  -- MOCK.keyUncached[itemID]: GetItemKeyInfo returns nil (the client hasn't loaded the item yet).
  -- MOCK.needsConfirm: PostItem / PostCommodity return needsConfirmation = true.
  -- MOCK.attachFails[slot]: ClickSendMailItemButton leaves the item on the cursor.
  forbid = {}, keyUncached = {}, attachFails = {},
}
local frames, timers = {}, {}

-- ── generic UI objects ────────────────────────────────────────────────────
local Obj = {}
Obj.__index = function(t, k)
  if MOCK.missingApi and MOCK.missingApi[k] then return nil end   -- a method this client doesn't have
  local v = rawget(Obj, k)
  if v then return v end
  if type(k) == "string" and (k:sub(1, 1) == "_" or not k:match("^%u")) then return nil end   -- data fields
  return function() return nil end            -- any other widget method (Capitalised): harmless no-op
end
function Obj.new(kind, name, parent)
  local o = setmetatable({ _kind = kind, _name = name, _parent = parent, _scripts = {}, _events = {},
                           _shown = true, _text = nil, _children = {} }, Obj)
  if name then _G[name] = o end
  return o
end
function Obj:SetScript(s, fn) self._scripts[s] = fn end
function Obj:GetScript(s) return self._scripts[s] end
function Obj:HookScript(s, fn)
  local old = self._scripts[s]
  self._scripts[s] = function(...) if old then old(...) end; fn(...) end
end
function Obj:RegisterEvent(e) self._events[e] = true; frames[self] = true end
function Obj:RegisterUnitEvent(e, ...)
  self._events[e] = true; frames[self] = true
  self._unitsFor = self._unitsFor or {}
  self._unitsFor[e] = { ... }
  MOCK.unitEvents = MOCK.unitEvents or {}
  MOCK.unitEvents[e] = table.concat({ ... }, ",")
end
function Obj:UnregisterEvent(e) self._events[e] = nil end
function Obj:UnregisterAllEvents() self._events = {} end
function Obj:RegisterForClicks() end
function Obj:Show() self._shown = true end
function Obj:Hide() self._shown = false; if self._scripts.OnHide then self._scripts.OnHide(self) end end
function Obj:IsShown() return self._shown end
function Obj:IsVisible() return self._shown end
function Obj:SetShown(v) if v then self:Show() else self:Hide() end end
-- like the client: SetText takes a string, a number or nothing ("bad argument #1 to 'SetText'" otherwise;
-- a function label once broke the Cart page in game while every test passed)
function Obj:SetText(t)
  if t ~= nil and type(t) ~= "string" and type(t) ~= "number" then
    error("bad argument #1 to 'SetText' (Usage: self:SetText([text])) [mock: got " .. type(t) .. "]", 2)
  end
  self._text = t
  -- the client fires OnTextChanged (userInput false) when code sets an edit box's text (TAB-GAMEA-011)
  if self._kind == "EditBox" and self._scripts.OnTextChanged then self._scripts.OnTextChanged(self, false) end
end
function Obj:GetText() return self._text end
function Obj:SetFormattedText(f, ...) self._text = string.format(f, ...) end
function Obj:SetChecked(v) self._checked = v and true or false end
function Obj:GetChecked() return self._checked end
-- geometry: a set size is remembered (SetWidth / SetHeight / SetSize fire OnSizeChanged when it changes);
-- unset, a frame is 100 x 20 as before. A font string measures MOCK.charW (6) px per visible character
-- (colour codes and textures don't count), so text fitting and truncation are deterministic.
MOCK.charW = 6
local function sized(self, w, h)
  local ow, oh = rawget(self, "_w"), rawget(self, "_h")
  if w then self._w = w end
  if h then self._h = h end
  if (w and w ~= ow) or (h and h ~= oh) then
    local fn = self._scripts and self._scripts.OnSizeChanged
    if fn then fn(self, self._w or 100, self._h or 20) end
  end
end
function Obj:SetWidth(w) sized(self, w, nil) end
function Obj:SetHeight(h) sized(self, nil, h) end
function Obj:SetSize(w, h) sized(self, w, h) end
function Obj:GetWidth() return rawget(self, "_w") or 100 end
function Obj:GetHeight() return rawget(self, "_h") or 20 end
function Obj:GetSize() return self:GetWidth(), self:GetHeight() end
function MOCK.visibleText(t)
  return (tostring(t or ""):gsub("|c%x%x%x%x%x%x%x%x", ""):gsub("|r", ""):gsub("|T.-|t", "#"))
end
function Obj:GetStringWidth() return #MOCK.visibleText(self._text) * MOCK.charW end
function Obj:GetUnboundedStringWidth() return self:GetStringWidth() end
function Obj:SetWordWrap(v) self._wrap = v and true or false end
function Obj:GetWordWrap() return self._wrap end
-- scale, resizing, mouse wheel (the client's frame API; MOCK.noResizeBounds: an older client with
-- SetMinResize / SetMaxResize only)
function Obj:SetColorTexture(r, g, b, a) self._color = { r, g, b, a or 1 } end
-- a font string's colour (the client's FontString:SetTextColor / GetTextColor): remembered so tests can
-- check what a status is drawn in
function Obj:SetTextColor(r, g, b, a) self._textColor = { r, g, b, a or 1 } end
function Obj:GetTextColor() local c = rawget(self, "_textColor") or { 1, 1, 1, 1 }; return c[1], c[2], c[3], c[4] end
function Obj:SetScale(s) self._scale = s end
function Obj:GetScale() return rawget(self, "_scale") or 1 end
function Obj:GetEffectiveScale()
  local p = rawget(self, "_parent")
  return self:GetScale() * (p and p.GetEffectiveScale and p:GetEffectiveScale() or 1)
end
function Obj:SetResizable(v) self._resizable = v and true or false end
function Obj:IsResizable() return self._resizable or false end
function Obj:SetMovable(v) self._movable = v and true or false end
function Obj:IsMovable() return self._movable or false end
function Obj:SetResizeBounds(a, b, c, d) self._resizeBounds = { a, b, c, d } end
function Obj:SetMinResize(w, h) self._minResize = { w, h } end
function Obj:SetMaxResize(w, h) self._maxResize = { w, h } end
function Obj:StartSizing(corner) self._sizing = corner or "BOTTOMRIGHT"; MOCK.sizing = self end
function Obj:StartMoving() self._moving = true end
function Obj:StopMovingOrSizing() self._sizing, self._moving = nil, nil; if MOCK.sizing == self then MOCK.sizing = nil end end
function Obj:EnableMouseWheel(v) self._wheel = v and true or false end
function Obj:SetEnabled(v) self._enabled = v and true or false end
function Obj:IsEnabled() return self._enabled ~= false end
-- a frame anchored by one point to UIParent (or nothing) knows where it is, in its own (scaled) units
local PT = { TOPLEFT = { 0, 1 }, TOP = { 0.5, 1 }, TOPRIGHT = { 1, 1 }, LEFT = { 0, 0.5 }, CENTER = { 0.5, 0.5 },
             RIGHT = { 1, 0.5 }, BOTTOMLEFT = { 0, 0 }, BOTTOM = { 0.5, 0 }, BOTTOMRIGHT = { 1, 0 } }
local function rect(self)
  local p = rawget(self, "_point")
  if not p then return nil end
  local a, rel, ra, x, y = p[1], p[2], p[3], p[4], p[5]
  if type(rel) ~= "table" then rel, ra, x, y = UIParent, a, rel, ra end
  if type(ra) ~= "string" then ra, x, y = a, ra, x end
  if rel ~= UIParent or not PT[a] or not PT[ra] then return nil end
  local s = self:GetScale()
  local pw, ph = UIParent:GetWidth() / s, UIParent:GetHeight() / s
  local w, h = self:GetWidth(), self:GetHeight()
  local ax, ay = PT[ra][1] * pw + (x or 0), PT[ra][2] * ph + (y or 0)
  local l, b = ax - PT[a][1] * w, ay - PT[a][2] * h
  return l, b, w, h
end
function Obj:GetLeft() local l = rect(self); return l end
function Obj:GetRight() local l, _, w = rect(self); return l and l + w end
function Obj:GetBottom() local _, b = rect(self); return b end
function Obj:GetTop() local _, b, _, h = rect(self); return b and b + h end
function Obj:GetName() return self._name end
function Obj:GetParent() return self._parent end
function Obj:CreateFontString(name) local o = Obj.new("FontString", name, self); table.insert(self._children, o); return o end
function Obj:CreateTexture(name) return Obj.new("Texture", name, self) end
function Obj:CreateAnimationGroup() return Obj.new("AnimationGroup") end
function Obj:IsOwned(o) return self._owner == o end
function Obj:SetOwner(o, anchor) self._owner = o; self._anchor = anchor; self._lines = {}; self._item, self._link = nil, nil end
function Obj:GetOwner() return self._owner end
-- like SetText: a tooltip line takes a string or a number (a table or a function is the client's error)
local function tipText(v, what)
  if v ~= nil and type(v) ~= "string" and type(v) ~= "number" then
    error("bad argument to '" .. what .. "' [mock: got " .. type(v) .. "]", 3)
  end
end
function Obj:AddLine(t) tipText(t, "AddLine"); self._lines = self._lines or {}; table.insert(self._lines, t) end
function Obj:AddDoubleLine(l, r)
  tipText(l, "AddDoubleLine"); tipText(r, "AddDoubleLine")
  self._lines = self._lines or {}; table.insert(self._lines, tostring(l) .. " = " .. tostring(r))
end
function Obj:NumLines() return #(self._lines or {}) end
function Obj:GetMinimapShape() return "ROUND" end
function Obj:GetCenter() return 50, 50 end
function Obj:Click() if self._scripts.OnClick then self._scripts.OnClick(self, "LeftButton") end end
function Obj:SetAmount(v) self._amount = v end
function Obj:GetFrameLevel() return self._level or 1 end
function Obj:SetFrameLevel(l) self._level = l end
function Obj:CreateLine() local o = Obj.new("Line", nil, self); self._lines2 = (self._lines2 or 0) + 1; return o end
function Obj:SetStartPoint(_, _, x, y) self._start = { x, y } end
function Obj:SetEndPoint(_, _, x, y) self._end = { x, y } end
function Obj:SetRotation(r) self._rotation = r end
function Obj:SetPoint(a, b, c, d, e) self._point = { a, b, c, d, e }; self._points = self._points or {}; self._points[a] = self._point end
function Obj:ClearAllPoints() self._point = nil; self._points = nil end
function Obj:GetPoint() local p = self._point; if p then return p[1], p[2], p[3], p[4], p[5] end end
function Obj:GetNumPoints() local n = 0; for _ in pairs(self._points or {}) do n = n + 1 end; return n end
function Obj:GetAmount() return self._amount end

function Obj:SetAttribute(k, v) self._attrs = self._attrs or {}; self._attrs[k] = v end
function Obj:GetAttribute(k) return self._attrs and self._attrs[k] end
function CreateFrame(kind, name, parent, template)
  local o = Obj.new(kind, name, parent)
  o._template = template
  if template and template:find("EditBox") then o._kind = "EditBox" end
  return o
end

MockObj = Obj
UIParent = Obj.new("Frame", "UIParent")
UIParent._w, UIParent._h = 1920, 1080
Minimap = Obj.new("Frame", "Minimap")
GameTooltip = Obj.new("GameTooltip", "GameTooltip")
ItemRefTooltip = Obj.new("GameTooltip", "ItemRefTooltip")
DEFAULT_CHAT_FRAME = { AddMessage = function(_, m) table.insert(MOCK.printed, m) end }
UIErrorsFrame = { AddMessage = function(_, m) table.insert(MOCK.printed, "[err] " .. m) end }

-- fire an event at every frame that registered it
function fire(event, ...)
  -- like the client: Blizzard's AH frame is shown with the AH and hidden when it closes (a mock frame that
  -- stayed shown let "AH closed" paths pass or fail for the wrong reason, TAB-GAMEA-011)
  if AuctionHouseFrame and event == "AUCTION_HOUSE_SHOW" then AuctionHouseFrame:Show() end
  if AuctionHouseFrame and event == "AUCTION_HOUSE_CLOSED" then AuctionHouseFrame:Hide() end
  for f in pairs(frames) do
    local units = f._unitsFor and f._unitsFor[event]
    local unitOk = true
    if units then
      unitOk = false
      local u = ...
      for _, x in ipairs(units) do if x == u then unitOk = true end end
    end
    if unitOk and f._events[event] and f._scripts.OnEvent then f._scripts.OnEvent(f, event, ...) end
  end
end

-- ── timers ────────────────────────────────────────────────────────────────
local function addTimer(delay, fn, iterations)
  local t = { at = MOCK.gametime + delay, fn = fn, every = delay, left = iterations, cancelled = false }
  function t:Cancel() self.cancelled = true end
  function t:IsCancelled() return self.cancelled end
  table.insert(timers, t)
  return t
end
C_Timer = {
  After = function(d, fn) addTimer(d, fn, 1) end,
  NewTimer = function(d, fn) return addTimer(d, fn, 1) end,
  NewTicker = function(d, fn, n) return addTimer(d, fn, n or math.huge) end,
}
-- run timers due within `seconds` of mock time (also advances server time)
function advance(seconds)
  local stop = MOCK.gametime + seconds
  while true do
    table.sort(timers, function(a, b) return a.at < b.at end)
    local t = timers[1]
    if not t or t.at > stop then break end
    table.remove(timers, 1)
    MOCK.time = math.floor((MOCK.time + (t.at - MOCK.gametime)) * 1000 + 0.5) / 1000
    MOCK.gametime = t.at
    if not t.cancelled then
      t.fn(t)
      t.left = t.left - 1
      if t.left > 0 and not t.cancelled then t.at = MOCK.gametime + math.max(t.every, 0.001); table.insert(timers, t) end
    end
  end
  MOCK.time = MOCK.time + (stop - MOCK.gametime)
  MOCK.time = math.floor(MOCK.time * 1000 + 0.5) / 1000     -- no float drift from sub-second timers
  MOCK.gametime = stop
end

-- ── globals and helpers WoW provides ──────────────────────────────────────
unpack = unpack or table.unpack          -- WoW's Lua 5.1 global (table.unpack is 5.2+)
function wipe(t) for k in pairs(t) do t[k] = nil end; return t end
tinsert, tremove = table.insert, table.remove
format = string.format
function strsplit(sep, s)
  local out = {}
  for part in string.gmatch(s .. sep, "(.-)" .. sep:gsub("%p", "%%%0")) do table.insert(out, part) end
  return unpack(out)
end
function strtrim(s) return (s:gsub("^%s+", ""):gsub("%s+$", "")) end
function hooksecurefunc(a, b, c)
  if type(a) == "table" then
    local old = a[b]; a[b] = function(...) local r = { old(...) }; c(...); return unpack(r) end
  else
    local old = _G[a]; _G[a] = function(...) local r = { old(...) }; b(...); return unpack(r) end
  end
end
function debugprofilestop() return os.clock() * 1000 end
function GetTime() return MOCK.gametime end
function GetServerTime() return math.floor(MOCK.time) end
function time() return math.floor(MOCK.time) end
function GetBuildInfo() return "1.60.1", "99999" end
function GetCurrentRegion() return 1 end
function GetRealmName() return "Forever" end
function UnitName(u) if u == "player" then return MOCK.player end; return MOCK.npcName end
function UnitGUID(u) if u == "player" then return "Player-1-00000001" end; return MOCK.npcGUID end
function UnitClass() return "Mage", "MAGE" end
function UnitRace() return "Orc", "Orc" end
function UnitLevel(u) if u == "player" then return 60 end; return MOCK.npcLevel or 60 end
function UnitCanAttack() return MOCK.npcHostile ~= false end
function UnitIsPlayer(u) return u == "player" end
function UnitExists(u) return u == "player" or MOCK.npcGUID ~= nil end
function UnitFactionGroup(u) if u == "player" then return MOCK.faction end; return MOCK.npcFaction end
function GetZoneText() return MOCK.zone end
function GetSubZoneText() return MOCK.subzone end
function GetRealZoneText() return MOCK.zone end
function GetMoney() return MOCK.money end
function InCombatLockdown() return MOCK.combat end
function IsShiftKeyDown() return MOCK.shift end
function IsControlKeyDown() return MOCK.ctrl end
function GetCursorPosition() return 0, 0 end
function ReloadUI() MOCK.reloaded = true end
C_UI = { Reload = function() MOCK.reloaded = true end }
issecretvalue = function(v) return type(v) == "table" and v.__secret == true end
function GetMoneyString(c) return string.format("%dg %ds %dc", math.floor(c / 10000), math.floor(c / 100) % 100, c % 100) end
NUM_BAG_SLOTS = 4
Enum = { TooltipDataType = { Item = 0 }, ItemCommodityStatus = { Unknown = 0, Item = 1, Commodity = 2 }, AuctionHouseSortOrder = { Price = 0 }, ItemQuality = { Poor = 0 },
         BagIndex = { CharacterBankTab_1 = 6 } }
SOUNDKIT = {}
function PlaySound() end

-- items: MOCK.items[id] = { name, quality, sell, stack, classID }
local function itemInfo(id)
  local str = type(id) == "string" and id:match("item:[%-%d:]+") or nil     -- a link or item string
  local full = type(id) == "string" and id:find("|H") and id or nil
  if type(id) == "string" then id = tonumber(id:match("item:(%d+)")) end
  local i = id and MOCK.items[id]
  if not i or i.uncached then return nil end
  return i.name, full or ("|cffffffff|H" .. (str or ("item:" .. id)) .. "|h[" .. i.name .. "]|h|r"), i.quality or 1, i.ilvl or 10, i.req or 1, "", "", i.stack or 20,
         i.equipLoc or "", 134400, i.sell or 0, i.classID or 7, i.subclassID or 0
end
C_Item = { GetItemInfo = itemInfo, GetItemID = function(loc) return loc and loc.itemID end,
           GetItemInfoInstant = function(id)
             if type(id) == "string" then id = tonumber(id:match("item:(%d+)")) end
             local i = id and MOCK.items[id]
             return id, nil, nil, i and i.equipLoc or "", 134400, i and i.classID, i and i.subclassID
           end, RequestLoadItemDataByID = function() end }

-- bags: MOCK.bags[bag][slot] = { itemID, stackCount, quality, hasNoValue }
C_Container = {
  GetContainerNumSlots = function(bag) return MOCK.bags[bag] and 16 or 0 end,
  GetContainerItemInfo = function(bag, slot) return MOCK.bags[bag] and MOCK.bags[bag][slot] end,
  UseContainerItem = function(bag, slot)
    table.insert(MOCK.calls, "UseContainerItem " .. bag .. "," .. slot)
    if MOCK.blockUse then fire("ADDON_ACTION_BLOCKED", "GoldIntel", "UseContainerItem()"); return end
    if MOCK.forbid.UseContainerItem then fire("ADDON_ACTION_FORBIDDEN", "GoldIntel", "UseContainerItem()"); return end
    -- a spell being aimed (MOCK.spellTargeting, e.g. Disenchant): the click casts it on this item, which stays
    -- in its slot until the cast succeeds
    if MOCK.spellTargeting then MOCK.spellTargeting = false; return end
    local it = MOCK.bags[bag] and MOCK.bags[bag][slot]
    if it then MOCK.money = MOCK.money + (MOCK.items[it.itemID].sell or 0) * (it.stackCount or 1); MOCK.bags[bag][slot] = nil end
  end,
}

-- merchant
function GetMerchantNumItems() return MOCK.merchant and #MOCK.merchant or 0 end
function GetMerchantItemID(i) return MOCK.merchant and MOCK.merchant[i] and MOCK.merchant[i].itemID end
C_MerchantFrame = { GetItemInfo = function(i) local m = MOCK.merchant and MOCK.merchant[i]; return m and { price = m.price, stackCount = 1, numAvailable = -1 } end }
MerchantFrame = Obj.new("Frame", "MerchantFrame")

-- mail: MOCK.inbox[i] = { sender, subject, money, daysLeft, invoice = { type, itemName, buyer, bid, buyout, deposit, cut, count } }
function GetInboxNumItems() return #MOCK.inbox, #MOCK.inbox end
function GetInboxHeaderInfo(i)
  local m = MOCK.inbox[i]
  if not m then return nil end
  --       packageIcon, stationeryIcon, sender, subject, money, CODAmount, daysLeft, hasItem, wasRead, wasReturned, textCreated, canReply, isGM
  return nil, nil, m.sender, m.subject, m.money or 0, 0, m.daysLeft or 29.9, m.hasItem, false, false, true, false, false
end
function GetInboxInvoiceInfo(i)
  local inv = MOCK.inbox[i] and MOCK.inbox[i].invoice
  if not inv then return nil end
  return inv.type, inv.itemName, inv.buyer, inv.bid, inv.buyout, inv.deposit, inv.cut, 0, 0, 0, inv.count
end
function GetInboxItem(i) local m = MOCK.inbox[i]; if m and m.item then return m.item.name, m.item.itemID, nil, m.item.count end end
local function mailGone(i)
  local m = MOCK.inbox[i]
  if m and (m.money or 0) == 0 and not m.item then table.remove(MOCK.inbox, i) end
end
function TakeInboxMoney(i)
  table.insert(MOCK.calls, "TakeInboxMoney " .. i)
  local m = MOCK.inbox[i]
  if m then MOCK.money = MOCK.money + (m.money or 0); m.money = 0; mailGone(i) end
end
function TakeInboxItem(i, a)
  table.insert(MOCK.calls, "TakeInboxItem " .. i .. " " .. tostring(a))
  local m = MOCK.inbox[i]
  if m and MOCK.bagsFull then fire("UI_ERROR_MESSAGE", 0, ERR_INV_FULL); return end
  if m then m.item, m.hasItem = nil, false; mailGone(i) end
end
ERR_INV_FULL = "Inventory is full."
-- sending mail: the cursor holds what you picked up; attach puts it in a slot; SendMail sends
MOCK.sendSlots = {}
local cursor
C_Container.PickupContainerItem = function(bag, slot)
  local it = MOCK.bags[bag] and MOCK.bags[bag][slot]
  cursor = it and { bag = bag, slot = slot, id = it.itemID, n = it.stackCount or 1 }
end
C_Container.SplitContainerItem = function(bag, slot, n)
  local it = MOCK.bags[bag] and MOCK.bags[bag][slot]
  cursor = it and { bag = bag, slot = slot, id = it.itemID, n = n }
end
function ClickSendMailItemButton(i) if cursor and not MOCK.attachFails[i] then MOCK.sendSlots[i] = cursor; cursor = nil end end
function GetSendMailItem(i) local c = MOCK.sendSlots[i]; if c then return MOCK.items[c.id] and MOCK.items[c.id].name or "x", c.id, 0, c.n, 1 end end
function CursorHasItem() return cursor ~= nil end
function ClearCursor() if cursor then table.insert(MOCK.calls, "ClearCursor"); cursor = nil end end
function ClearSendMail() MOCK.sendSlots = {} end
function SendMail(to, subject, body)
  local items = {}
  for _, c in pairs(MOCK.sendSlots) do
    items[#items + 1] = c.id .. "x" .. c.n
    local it = MOCK.bags[c.bag][c.slot]
    it.stackCount = (it.stackCount or 1) - c.n
    if it.stackCount <= 0 then MOCK.bags[c.bag][c.slot] = nil end
  end
  table.sort(items)
  table.insert(MOCK.calls, "SendMail " .. to .. " " .. table.concat(items, ","))
  MOCK.sendSlots = {}
end
ERR_AUCTION_SOLD_S = "A buyer has been found for your auction of %s."
MailFrame = Obj.new("Frame", "MailFrame")

-- auction house
-- loot window: MOCK.loot = { { itemID = n or nil, money = true|nil, qty = n (default 1), sources = { guid, qty, guid, qty ... } } }
function GetNumLootItems() return #(MOCK.loot or {}) end
function GetLootSourceInfo(slot) local l = MOCK.loot[slot]; return unpack(l.sources) end
function GetLootSlotLink(slot) local l = MOCK.loot[slot]; return l.itemID and ("|Hitem:" .. l.itemID .. "|h") or nil end
function GetLootSlotType(slot) return MOCK.loot[slot].money and 2 or 1 end
function GetLootSlotInfo(slot) local l = MOCK.loot[slot]; return 0, l.money and "Coins" or "Thing", l.qty or 1 end
ItemLocation = {}
function ItemLocation:CreateFromBagAndSlot(bag, slot) return { bag = bag, slot = slot } end
AuctionHouseFrameDisplayMode = { Buy = "Buy", ItemSell = "ItemSell", CommoditiesSell = "CommoditiesSell", CommoditiesBuy = "CommoditiesBuy", ItemBuy = "ItemBuy" }
C_AuctionHouse = {
  ReplicateItems = function() table.insert(MOCK.calls, "ReplicateItems") end,
  GetNumReplicateItems = function() return #MOCK.replicate end,
  GetReplicateItemInfo = function(i)
    local r = MOCK.replicate[i + 1]
    -- name, texture, count, quality, usable, level, levelType, minBid, minIncrement, buyout, bidAmount,
    -- highBidder, bidderFullName, owner, ownerFullName, saleStatus, itemID, hasAllInfo
    return r.name, 0, r.count, r.quality or 1, true, 1, "", 0, 0, r.buyout, 0, false, nil, r.owner, r.owner, 0, r.itemID, true
  end,
  GetReplicateItemLink = function() return nil end,
  QueryOwnedAuctions = function() table.insert(MOCK.calls, "QueryOwnedAuctions") end,
  GetNumOwnedAuctions = function() return #MOCK.owned end,
  GetOwnedAuctionInfo = function(i) return MOCK.owned[i] end,
  MakeItemKey = function(id) return { itemID = id, itemLevel = 0, itemSuffix = 0, battlePetSpeciesID = 0 } end,
  SendSearchQuery = function(key) table.insert(MOCK.calls, "SendSearchQuery " .. key.itemID); MOCK.lastSearch = key.itemID end,
  SendBrowseQuery = function(q)
    table.insert(MOCK.calls, "SendBrowseQuery " .. tostring(q.searchString))
    if MOCK.blockBrowse then fire("ADDON_ACTION_BLOCKED", "GoldIntel", "C_AuctionHouse.SendBrowseQuery()") return end
    -- MOCK.holdBrowse: the client keeps showing the OLD list until the answer arrives (a test then sets MOCK.browse and
    -- MOCK.browseShown and fires the events); MOCK.browsePending says a query is waiting for its answer
    if MOCK.holdBrowse then MOCK.browsePending = true return end
    MOCK.browseShown = math.min(#(MOCK.browse or {}), 2)
  end,
  GetBrowseResults = function()
    local out = {}
    for i = 1, (MOCK.browseShown or 0) do out[i] = MOCK.browse[i] end
    return out
  end,
  HasFullBrowseResults = function() return (MOCK.browseShown or 0) >= #(MOCK.browse or {}) end,
  RequestMoreBrowseResults = function()
    table.insert(MOCK.calls, "RequestMoreBrowseResults")
    MOCK.browseShown = math.min(#(MOCK.browse or {}), (MOCK.browseShown or 0) + 2)
  end,
  IsThrottledMessageSystemReady = function() return true end,
  -- selling, cancelling, buying (each records its call; tests fire the result events)
  PostItem = function(loc, dur, qty, bid, buyout) table.insert(MOCK.calls, string.format("PostItem %d,%d %d %d %d", loc.bag, loc.slot, dur, qty, buyout)); return MOCK.needsConfirm == true end,
  PostCommodity = function(loc, dur, qty, unit) table.insert(MOCK.calls, string.format("PostCommodity %d,%d %d %d %d", loc.bag, loc.slot, dur, qty, unit)); return MOCK.needsConfirm == true end,
  ConfirmPostItem = function(loc, dur, qty, bid, buyout) table.insert(MOCK.calls, string.format("ConfirmPostItem %d,%d %d %d %d", loc.bag, loc.slot, dur, qty, buyout)) end,
  ConfirmPostCommodity = function(loc, dur, qty, unit) table.insert(MOCK.calls, string.format("ConfirmPostCommodity %d,%d %d %d %d", loc.bag, loc.slot, dur, qty, unit)) end,
  GetItemCommodityStatus = function(loc)
    local it = MOCK.bags[loc.bag] and MOCK.bags[loc.bag][loc.slot]
    local i = it and MOCK.items[it.itemID]
    return (i and (i.stack or 20) > 1) and 2 or 1
  end,
  GetItemKeyInfo = function(key)
    if MOCK.keyUncached[key.itemID] then return nil end
    local i = MOCK.items[key.itemID]; return { isCommodity = (i and (i.stack or 20) > 1) or false }
  end,
  CancelAuction = function(id) table.insert(MOCK.calls, "CancelAuction " .. id) end,
  GetCancelCost = function() return 50 end,
  StartCommoditiesPurchase = function(id, qty) table.insert(MOCK.calls, "StartCommoditiesPurchase " .. id .. " " .. qty) end,
  ConfirmCommoditiesPurchase = function(id, qty) table.insert(MOCK.calls, "ConfirmCommoditiesPurchase " .. id .. " " .. qty) end,
  CancelCommoditiesPurchase = function() table.insert(MOCK.calls, "CancelCommoditiesPurchase") end,
  PlaceBid = function(id, amount) table.insert(MOCK.calls, "PlaceBid " .. id .. " " .. amount) end,
  GetNumCommoditySearchResults = function(id) return #(MOCK.commodity[id] or {}) end,
  GetCommoditySearchResultInfo = function(id, i) return MOCK.commodity[id] and MOCK.commodity[id][i] end,
  HasFullCommoditySearchResults = function() return true end,
  GetNumItemSearchResults = function(key) return #(MOCK.itemResults[key.itemID] or {}) end,
  GetItemSearchResultInfo = function(key, i) return MOCK.itemResults[key.itemID] and MOCK.itemResults[key.itemID][i] end,
}

for name, fn in pairs(C_AuctionHouse) do
  C_AuctionHouse[name] = function(...)
    if MOCK.forbid[name] then
      table.insert(MOCK.calls, "FORBIDDEN " .. name)
      fire("ADDON_ACTION_FORBIDDEN", "GoldIntel", "C_AuctionHouse." .. name .. "()")
      return
    end
    return fn(...)
  end
end

-- tooltips (modern data-driven API)
TooltipDataProcessor = { calls = {} }
function TooltipDataProcessor.AddTooltipPostCall(kind, fn) TooltipDataProcessor.calls[kind] = fn end
function showItemTooltip(itemID)
  GameTooltip:SetOwner(UIParent)
  local fn = TooltipDataProcessor.calls[Enum.TooltipDataType.Item]
  if fn then fn(GameTooltip, { type = 0, id = itemID }) end
  return GameTooltip._lines or {}
end
-- The client's item tooltip: SetItemByID / SetHyperlink put the item's own lines (its name, or
-- "Retrieving item information" while the client hasn't loaded it), then the item post-calls run
-- (Tooltip.lua adds Gold Intel's price lines there). Recorded: _item (id), _link, MOCK.tipSets.
-- MOCK.tipFails = true: the call raises (a client without the item / a bad link).
local function tipItem(self, id, link)
  if MOCK.tipFails then error("mock: tooltip refused the item") end
  self._lines = {}
  self._item, self._link = id, link
  MOCK.tipSets = (MOCK.tipSets or 0) + 1
  local i = id and MOCK.items[id]
  if i and not i.uncached then
    local name = i.name
    if link and link:match("item:[%-%d]+:[^:]*:[^:]*:[^:]*:[^:]*:[^:]*:(%-?%d+)") and MOCK.suffixNames then
      local s = link:match("item:[%-%d]+:[^:]*:[^:]*:[^:]*:[^:]*:[^:]*:(%-?%d+)")
      if MOCK.suffixNames[s] then name = name .. " " .. MOCK.suffixNames[s] end
    end
    table.insert(self._lines, name)
  else
    table.insert(self._lines, "Retrieving item information")
  end
  local fn = TooltipDataProcessor.calls[Enum.TooltipDataType.Item]
  if fn then fn(self, { type = 0, id = id, hyperlink = link }) end
end
function MockObj:SetItemByID(id) tipItem(self, id, nil) end
function MockObj:SetHyperlink(link)
  local id = type(link) == "string" and tonumber(link:match("item:(%d+)")) or nil
  if not id then error("mock: SetHyperlink got no item link") end
  tipItem(self, id, link)
end
function MockObj:GetItem()
  local i = self._item and MOCK.items[self._item]
  return i and i.name, self._link or (self._item and ("item:" .. self._item))
end
function MockObj:ClearLines() self._lines = {} end
-- the comparison tooltips (Shift over gear): recorded
function GameTooltip_ShowCompareItem(tt) MOCK.compared = (MOCK.compared or 0) + 1; MOCK.comparedItem = tt and tt._item end
function GameTooltip_HideShoppingTooltips() MOCK.shoppingHidden = (MOCK.shoppingHidden or 0) + 1 end

-- settings panel API
Settings = { categories = {} }
function Settings.RegisterCanvasLayoutCategory(frame, name) local c = { frame = frame, name = name, ID = name }; return c end
function Settings.RegisterAddOnCategory(c) table.insert(Settings.categories, c) end
function Settings.OpenToCategory(id) MOCK.openedSettings = id end

-- trade skills
C_TradeSkillUI = {
  GetAllRecipeIDs = function() return MOCK.recipeIDs or {} end,
  GetRecipeInfo = function(id) return MOCK.recipeInfo and MOCK.recipeInfo[id] end,
  GetRecipeSchematic = function() return nil end,
  GetBaseProfessionInfo = function() return MOCK.openProfession end,
  GetChildProfessionInfo = function() return MOCK.openProfession end,
  OpenRecipe = function(id) table.insert(MOCK.calls, "OpenRecipe " .. id) end,
  GetAllProfessionTradeSkillLines = function() return {} end,
}
EventRegistry = { callbacks = {} }
function EventRegistry:RegisterCallback(ev, fn, owner) self.callbacks[ev] = function(...) fn(owner, ...) end end
function EventRegistry:TriggerEvent(ev, ...) if self.callbacks[ev] then self.callbacks[ev](...) end end
SlashCmdList = {}
BANK_CONTAINER, NUM_BANKBAGSLOTS = -1, 6
AuctionHouseFrame = Obj.new("Frame", "AuctionHouseFrame")
-- world map + waypoints
WorldMapFrame = Obj.new("Frame", "WorldMapFrame")
WorldMapFrame._shown = false
WorldMapFrame.ScrollContainer = { Child = Obj.new("Frame") }
function WorldMapFrame.ScrollContainer.Child:GetWidth() return 1000 end
function WorldMapFrame.ScrollContainer.Child:GetHeight() return 660 end
function WorldMapFrame:GetMapID() return MOCK.worldMapID end
function WorldMapFrame:OnMapChanged() end
UiMapPoint = { CreateFromCoordinates = function(m, x, y) return { m = m, x = x, y = y } end }
C_Map = {
  SetUserWaypoint = function(p) MOCK.waypoint = p end,
  ClearUserWaypoint = function() MOCK.waypoint = nil end,
  GetPlayerMapPosition = function(map)
    if not MOCK.pos or MOCK.pos.map ~= map then return nil end
    return { GetXY = function() return MOCK.pos.x / 100, MOCK.pos.y / 100 end }
  end,
  GetBestMapForUnit = function() return MOCK.bestMap or (MOCK.pos and MOCK.pos.map) end,
  GetMapInfo = function(id) return { name = "Map " .. id, parentMapID = MOCK.mapParents and MOCK.mapParents[id] } end,
  -- world-coordinate conversion: MOCK.convert = { from = map, to = map, x, y } (0..1 on `to`)
  GetWorldPosFromMapPos = function(map, pos) if MOCK.convert and MOCK.convert.from == map then return 0, { world = true } end end,
  GetMapPosFromWorldPos = function(cont, world, map)
    if MOCK.convert and MOCK.convert.to == map then
      return map, { GetXY = function() return MOCK.convert.x, MOCK.convert.y end }
    end
  end,
}
C_Navigation = { GetDistance = function() return MOCK.navDist end }
C_SuperTrack = { SetSuperTrackedUserWaypoint = function(v) MOCK.supertrack = v end }
function GetPlayerFacing() return MOCK.facing or 0 end
function OpenWorldMap(id) MOCK.openedMap = id; WorldMapFrame:Show(); MOCK.worldMapID = id end

-- Write a table the way WoW writes SavedVariables (used by the export round-trip test).
function serializeSV(name, v)
  local out = {}
  local function key(k)
    if type(k) == "number" then return "[" .. string.format("%.14g", k) .. "]" end
    return "[" .. string.format("%q", k):gsub("\\\n", "\\n") .. "]"
  end
  local function val(x, ind)
    local t = type(x)
    if t == "string" then return (string.format("%q", x):gsub("\\\n", "\\n")) end
    if t == "number" then
      if x ~= x then return "nan" end
      if x == math.huge then return "inf" elseif x == -math.huge then return "-inf" end
      if math.type and math.type(x) == "integer" then return tostring(x) end
      return string.format("%.14g", x)
    end
    if t == "boolean" then return tostring(x) end
    if t ~= "table" then return "nil" end
    local lines, n = { "{" }, #x
    for i = 1, n do table.insert(lines, ind .. "\t" .. val(x[i], ind .. "\t") .. ", -- [" .. i .. "]") end
    local keys = {}
    for k in pairs(x) do
      if not (type(k) == "number" and k >= 1 and k <= n and k % 1 == 0) and (type(k) == "string" or type(k) == "number") then
        table.insert(keys, k)
      end
    end
    table.sort(keys, function(a, b) return tostring(a) < tostring(b) end)
    for _, k in ipairs(keys) do
      local s = val(x[k], ind .. "\t")
      if s ~= "nil" then table.insert(lines, ind .. "\t" .. key(k) .. " = " .. s .. ",") end
    end
    table.insert(lines, ind .. "}")
    return table.concat(lines, "\n")
  end
  return name .. " = " .. val(v, "") .. "\n"
end

-- gear and talents (Gear.lua): MOCK.equipped[slot] = link, MOCK.linkStats[link] = { ITEM_MOD_..._SHORT = n },
-- MOCK.talentTabs = { { name, ranks = { r1, r2, ... } } }
MOCK.equipped, MOCK.linkStats, MOCK.talentTabs = {}, {}, nil
function GetInventoryItemLink(unit, slot) if unit == "player" then return MOCK.equipped[slot] end end
C_Item.GetItemStats = function(link)
  MOCK.statsCalls = (MOCK.statsCalls or 0) + 1
  return MOCK.linkStats[link] or (MOCK.statsByString and type(link) == "string" and MOCK.statsByString[link:match("item:[%-%d:]+")])
end
function GetNumTalentTabs() return MOCK.talentTabs and #MOCK.talentTabs or 0 end
function GetTalentTabInfo(tab) local t = MOCK.talentTabs[tab]; return t.name, 132222, 0, "Background" end
function GetNumTalents(tab) return #MOCK.talentTabs[tab].ranks end
function GetTalentInfo(tab, i) return "Talent" .. i, 1, 1, 1, MOCK.talentTabs[tab].ranks[i], 5 end

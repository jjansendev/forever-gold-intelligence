-- Disenchant Tracker (the app's Disenchant Tracker page; app side: core/goldintel/disenchanting/records.py).
-- Every successful Disenchant cast is recorded on the character, with the item it targeted and the
-- materials it gave:
--   c.disenchants = { { k = "<t>.<n>", t = cast time, id = item, l = item string, q = quality, il = item level,
--                       m = { [material] = qty }, src = "loot" | "chat", o = 1 while open, cut = 1 }, ... }
-- Which spell: Disenchant's id (13262 in Classic) and, for any other id, its name compared with
-- Disenchant's name (the id that matched is remembered and noted in GoldIntelDB.diagnostics.de).
-- Which item (feature-detected; the first that answers wins):
--   1. the bag slot used while the cast was being aimed: a post-hook on C_Container.UseContainerItem /
--      UseContainerItem (the item stays in the slot until the cast succeeds) and on SpellTargetItem;
--   2. the cast's target name from UNIT_SPELLCAST_SENT, looked up in your bags;
--   3. otherwise unknown: the materials are still recorded, with no item.
-- Which materials: the loot window that opens right after the cast (GetLootSlotLink / GetLootSlotInfo; an
-- item source GUID "Item-..." from GetLootSourceInfo confirms it when the client gives one); if no loot
-- window comes, your own loot messages (CHAT_MSG_LOOT) in the seconds after the cast.
-- Never twice: a loot window opened again (same source GUID, or no new cast waiting) only raises a
-- material to the larger count seen; a /reload closes open records (cut = 1, kept as they are); the app
-- stores each record once by its key and updates it in place. Records the app has imported go at the next
-- login (Data.lua ns.pruneImported), like mail. Event-driven only: nothing runs on a timer but the short
-- close of a record that got no loot window.
local _, ns = ...

local DE = { ids = { [13262] = true }, notDE = {}, notDECount = 0, open = {}, byGuid = {}, guidOrder = {},
             WINDOW = 10,          -- seconds from the cast in which its loot window or messages count
             CHAT_WAIT = 6,        -- a record with no loot window closes this long after the cast
             HARD_CAP = 1000 }     -- records kept per character when the app hasn't imported them (oldest go, counted)
ns.de = DE

local function plain(v) return v ~= nil and not ns.isSecret(v) end
local function diag()
  local db = GoldIntelDB
  db.diagnostics = db.diagnostics or {}
  local d = db.diagnostics.de
  if type(d) ~= "table" then d = {}; db.diagnostics.de = d end
  d.target = d.target or {}
  d.mats = d.mats or {}
  return d
end
local function count(tbl, key) tbl[key] = (tbl[key] or 0) + 1 end

-- ── which spell is Disenchant ──────────────────────────────────────────────
local function spellName(id)
  if C_Spell and C_Spell.GetSpellInfo then
    local ok, info = pcall(C_Spell.GetSpellInfo, id)
    if ok and type(info) == "table" and plain(info.name) and type(info.name) == "string" then return info.name end
    if ok and type(info) == "string" and plain(info) then return info end
  end
  if GetSpellInfo then
    local ok, name = pcall(GetSpellInfo, id)
    if ok and type(name) == "string" and plain(name) then return name end
  end
end

function DE.isDisenchant(spellID)
  if type(spellID) ~= "number" or not plain(spellID) then return false end
  if DE.ids[spellID] then return true end
  if DE.notDE[spellID] then return false end
  DE.name = DE.name or spellName(13262) or "Disenchant"
  local n = spellName(spellID)
  if n and n == DE.name then
    DE.ids[spellID] = true
    local d = diag()
    d.ids = d.ids or {}
    d.ids[tostring(spellID)] = "name"
    return true
  end
  if DE.notDECount < 500 then DE.notDE[spellID] = true; DE.notDECount = DE.notDECount + 1 end
  return false
end

-- ── which item ─────────────────────────────────────────────────────────────
local function itemAt(bag, slot)
  local link, id
  if C_Container and C_Container.GetContainerItemLink then
    local ok, l = pcall(C_Container.GetContainerItemLink, bag, slot)
    if ok and type(l) == "string" and plain(l) then link = l end
  end
  if not link and GetContainerItemLink then
    local ok, l = pcall(GetContainerItemLink, bag, slot)
    if ok and type(l) == "string" and plain(l) then link = l end
  end
  if C_Container and C_Container.GetContainerItemInfo then
    local ok, info = pcall(C_Container.GetContainerItemInfo, bag, slot)
    if ok and type(info) == "table" then
      if plain(info.itemID) and type(info.itemID) == "number" then id = info.itemID end
      if not link and type(info.hyperlink) == "string" and plain(info.hyperlink) then link = info.hyperlink end
    end
  end
  if not id and link then id = tonumber(link:match("item:(%d+)")) end
  return id, link
end

local function nameOf(link) return type(link) == "string" and link:match("%[(.-)%]") or nil end

-- an item in your bags by its name (the cast's target name); nil when none or the name is ambiguous
local function findInBags(name)
  if type(name) ~= "string" or name == "" or not plain(name) then return nil end
  if not (C_Container and C_Container.GetContainerNumSlots) then return nil end
  local found
  for bag = 0, (ns.lastBag and ns.lastBag() or 4) do
    local ok, slots = pcall(C_Container.GetContainerNumSlots, bag)
    if ok and type(slots) == "number" then
      for slot = 1, slots do
        local id, link = itemAt(bag, slot)
        local n = nameOf(link)
        if id and not n and C_Item and C_Item.GetItemInfo then
          local okI, nm = pcall(C_Item.GetItemInfo, link or id)
          if okI and type(nm) == "string" then n = nm end
        end
        if id and n == name then
          if found and found.id ~= id then return nil end      -- two different items of that name: can't tell
          found = found or { id = id, link = link }
        end
      end
    end
  end
  return found
end

local lastUse, pending
local function onUse(bag, slot)
  if type(bag) ~= "number" or type(slot) ~= "number" then return end
  local id, link = itemAt(bag, slot)
  if id then lastUse = { id = id, link = link, at = GetTime(), how = "use" } end
end
local function onSpellTarget(item)
  local id, link
  if type(item) == "number" then id = item
  elseif type(item) == "string" and plain(item) then
    id = tonumber(item:match("item:(%d+)"))
    if id and item:find("|H") then link = item end
    if not id then
      local f = findInBags(item)
      if f then id, link = f.id, f.link end
    end
  end
  if id then lastUse = { id = id, link = link, at = GetTime(), how = "spelltarget" } end
end
DE.hooks = {}
if hooksecurefunc then
  if C_Container and type(C_Container.UseContainerItem) == "function" then
    hooksecurefunc(C_Container, "UseContainerItem", onUse); DE.hooks.containerUse = true
  end
  if type(UseContainerItem) == "function" then hooksecurefunc("UseContainerItem", onUse); DE.hooks.useItem = true end
  if type(SpellTargetItem) == "function" then hooksecurefunc("SpellTargetItem", onSpellTarget); DE.hooks.spellTarget = true end
end

-- ── the record ─────────────────────────────────────────────────────────────
local seqT, seq = 0, 0
local function newKey(t)
  if t == seqT then seq = seq + 1 else seqT, seq = t, 1 end
  return string.format("%d.%d", t, seq)
end

local function itemString(link)
  return type(link) == "string" and link:match("item:[%-%d:]+") or nil
end

local function close(entry)
  for i = #DE.open, 1, -1 do if DE.open[i] == entry then table.remove(DE.open, i) end end
  entry.rec.o = nil
  if not entry.rec.src then count(diag().mats, "none") end
end

local function record(spellID, castGUID)
  local c = ns.char()
  if not c then return end
  local now, gt = ns.now(), GetTime()
  local cand = pending
  if cand and cand.guid and castGUID and cand.guid ~= castGUID then cand = nil end
  if cand and gt - cand.at > DE.WINDOW then cand = nil end
  if not (cand and cand.id) and lastUse and gt - lastUse.at <= DE.WINDOW then cand = lastUse end
  pending, lastUse = nil, nil
  local rec = { k = newKey(now), t = now, m = {}, o = 1 }
  local d = diag()
  d.casts = (d.casts or 0) + 1
  d.last = { t = now, spell = spellID, how = cand and cand.id and cand.how or "none" }
  count(d.target, cand and cand.id and cand.how or "none")
  if cand and cand.id then
    rec.id = cand.id
    rec.l = itemString(cand.link)
    if C_Item and C_Item.GetItemInfo then
      local ok, _, _, q, il = pcall(C_Item.GetItemInfo, cand.link or cand.id)
      if ok and plain(q) and type(q) == "number" then rec.q = q end
      if ok and plain(il) and type(il) == "number" and il > 0 then rec.il = il end
    end
  end
  c.disenchants = c.disenchants or {}
  local list = c.disenchants
  list[#list + 1] = rec
  if #list > DE.HARD_CAP then        -- not imported for a long time: the oldest go, counted (the app warns)
    table.remove(list, 1)
    c.deDropped = (c.deDropped or 0) + 1
  end
  local entry = { rec = rec, at = gt }
  DE.open[#DE.open + 1] = entry
  if ns.markDirty then ns.markDirty("disenchants", 1) end
  C_Timer.After(DE.CHAT_WAIT, function()
    if entry.rec.o and not entry.looting then close(entry) end
  end)
  return rec
end

-- ── the loot ───────────────────────────────────────────────────────────────
-- the loot window's source when the client says: false for a corpse, a node or a container in the world
-- (never a disenchant), else true / nil (an item, or not told), with the GUID
local NOT_DE = { Creature = true, GameObject = true, Vehicle = true, Pet = true, Player = true }
local function lootSource()
  if not GetLootSourceInfo then return nil end
  local ok, guid = pcall(GetLootSourceInfo, 1)
  if ok and type(guid) == "string" and plain(guid) and guid ~= "" then
    return not NOT_DE[guid:match("^(%a+)%-") or ""], guid
  end
  return nil
end

local function waiting()
  local gt = GetTime()
  for _, e in ipairs(DE.open) do
    if not e.looting and not e.looted and gt - e.at <= DE.WINDOW then return e end
  end
end

local function readLoot(entry)
  local okN, n = pcall(GetNumLootItems)
  if not okN or type(n) ~= "number" or not plain(n) then return end
  local rec = entry.rec
  if rec.src ~= "loot" then rec.m = {} end            -- the loot window replaces what the messages said
  for slot = 1, n do
    local isMoney = false
    if GetLootSlotType then
      local okT, st = pcall(GetLootSlotType, slot)
      isMoney = okT and plain(st) and st == ((Enum and Enum.LootSlotType and Enum.LootSlotType.Money) or 2)
    end
    if not isMoney and GetLootSlotLink then
      local okL, link = pcall(GetLootSlotLink, slot)
      local id = okL and type(link) == "string" and plain(link) and tonumber(link:match("item:(%d+)"))
      if id then
        local qty = 1
        if GetLootSlotInfo then
          local okI, _, _, q = pcall(GetLootSlotInfo, slot)
          if okI and type(q) == "number" and plain(q) and q > 0 then qty = q end
        end
        rec.m[id] = math.max(rec.m[id] or 0, qty)      -- a window opened again never adds twice
      end
    end
  end
  rec.src = "loot"
end

ns.on("LOOT_OPENED", function()
  if not GetNumLootItems then return end
  local isItem, guid = lootSource()
  if isItem == false then return end                  -- a corpse or a node: not a disenchant
  local entry = guid and DE.byGuid[guid]              -- the same item's loot opened again
  if not entry then
    entry = waiting()
    if not entry then return end
    if guid then
      DE.byGuid[guid] = entry
      DE.guidOrder[#DE.guidOrder + 1] = guid
      if #DE.guidOrder > 50 then DE.byGuid[table.remove(DE.guidOrder, 1)] = nil end
    end
    if not entry.looted then count(diag().mats, "loot") end
  end
  entry.looting = true
  readLoot(entry)
end)

ns.on("LOOT_CLOSED", function()
  for i = #DE.open, 1, -1 do
    local e = DE.open[i]
    if e.looting then e.looting, e.looted = nil, true; close(e) end
  end
end)

-- your own loot messages: "You receive loot: [Strange Dust]x2." (the client's format strings when it has them)
local function toPattern(fmt)
  if type(fmt) ~= "string" then return nil end
  local p = fmt:gsub("([%(%)%.%%%+%-%*%?%[%]%^%$])", "%%%1")
  p = p:gsub("%%%%s", "(.+)"):gsub("%%%%d", "(%%d+)")
  return "^" .. p .. "$"
end
local SELF_MULTI = { "LOOT_ITEM_SELF_MULTIPLE", "LOOT_ITEM_PUSHED_SELF_MULTIPLE" }
local SELF_ONE = { "LOOT_ITEM_SELF", "LOOT_ITEM_PUSHED_SELF" }
local FALLBACK_MULTI, FALLBACK_ONE = "You receive loot: %sx%d.", "You receive loot: %s."
function DE.parseLootMessage(msg)
  if type(msg) ~= "string" or not plain(msg) then return nil end
  for i, name in ipairs(SELF_MULTI) do
    local p = toPattern(_G[name] or (i == 1 and FALLBACK_MULTI or nil))
    local link, n
    if p then link, n = msg:match(p) end
    if link then return tonumber(link:match("item:(%d+)")), tonumber(n) or 1 end
  end
  for i, name in ipairs(SELF_ONE) do
    local p = toPattern(_G[name] or (i == 1 and FALLBACK_ONE or nil))
    local link = p and msg:match(p)
    if link then return tonumber(link:match("item:(%d+)")), 1 end
  end
end

ns.on("CHAT_MSG_LOOT", function(_, msg)
  local gt, entry = GetTime(), nil
  for i = #DE.open, 1, -1 do
    local e = DE.open[i]
    if gt - e.at <= DE.WINDOW and e.rec.src ~= "loot" and not e.looting then entry = e; break end
  end
  if not entry then return end
  local id, qty = DE.parseLootMessage(msg)
  if not id then return end
  local rec = entry.rec
  if rec.src ~= "chat" then count(diag().mats, "chat") end
  rec.src = "chat"
  rec.m[id] = (rec.m[id] or 0) + (qty or 1)          -- one message per receipt
end)

-- ── the casts ──────────────────────────────────────────────────────────────
local function onEvent(event, unit, a, b, c)
  if unit ~= "player" then return end
  if event == "UNIT_SPELLCAST_SENT" then
    -- (unit, target name, castGUID, spellID)
    if not DE.isDisenchant(c) then return end
    local gt = GetTime()
    local p = { guid = plain(b) and b or nil, at = gt, target = plain(a) and a or nil }
    if lastUse and gt - lastUse.at <= 3 and (not p.target or p.target == "" or nameOf(lastUse.link) == nil
                                              or nameOf(lastUse.link) == p.target) then
      p.id, p.link, p.how = lastUse.id, lastUse.link, lastUse.how
    elseif p.target then
      local f = findInBags(p.target)
      if f then p.id, p.link, p.how = f.id, f.link, "sent" end
    end
    pending = p
  elseif event == "UNIT_SPELLCAST_SUCCEEDED" then
    -- (unit, castGUID, spellID)
    if DE.isDisenchant(b) then record(b, plain(a) and a or nil) end
  elseif event == "UNIT_SPELLCAST_FAILED" or event == "UNIT_SPELLCAST_INTERRUPTED" then
    if DE.isDisenchant(b) then pending = nil end
  end
end
do
  local f = CreateFrame("Frame")
  for _, ev in ipairs({ "UNIT_SPELLCAST_SENT", "UNIT_SPELLCAST_SUCCEEDED", "UNIT_SPELLCAST_FAILED", "UNIT_SPELLCAST_INTERRUPTED" }) do
    local ok = pcall(function()
      if f.RegisterUnitEvent then f:RegisterUnitEvent(ev, "player") else f:RegisterEvent(ev) end
    end)
    if not ok then ns.logError("RegisterEvent " .. ev, "not on this client") end
  end
  f:SetScript("OnEvent", function(_, event, ...)
    local ok, err = pcall(onEvent, event, ...)
    if not ok then ns.logError(event, err) end
  end)
end

-- a /reload or logout ends what was open: kept as it is, marked (the loot can't be read any more)
ns.on("ADDON_LOADED", function(_, name)
  if name ~= ns.ADDON or type(GoldIntelDB) ~= "table" then return end
  for _, c in pairs(GoldIntelDB.characters or {}) do
    for _, r in ipairs(type(c) == "table" and type(c.disenchants) == "table" and c.disenchants or {}) do
      if type(r) == "table" and r.o then r.o, r.cut = nil, 1 end
    end
  end
  local d = diag()
  d.hooks = { containerUse = DE.hooks.containerUse, useItem = DE.hooks.useItem, spellTarget = DE.hooks.spellTarget,
              lootSource = GetLootSourceInfo ~= nil, spellInfo = (C_Spell and C_Spell.GetSpellInfo) and "C_Spell" or
              (GetSpellInfo and "GetSpellInfo") or "none" }
end)

-- in-game records the app hasn't seen yet (the Trackers tab's Disenchant view): newer than the app's data
function DE.since(t)
  local n = 0
  for _, c in pairs(GoldIntelDB.characters or {}) do
    for _, r in ipairs(type(c) == "table" and type(c.disenchants) == "table" and c.disenchants or {}) do
      if type(r) == "table" and (tonumber(r.t) or 0) > (t or 0) then n = n + 1 end
    end
  end
  return n
end

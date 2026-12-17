-- Collectors: money, professions, recipes (with exact reagent quantities), inventory, vendors.
-- Every observation carries a server timestamp `t`.
local _, ns = ...

-- ── item catalogue ─────────────────────────────────────────────────────────
local function getItemInfo(itemID)
  local fn = (C_Item and C_Item.GetItemInfo) or GetItemInfo
  local ok, name, _, quality, itemLevel, reqLevel, _, _, stackCount, _, _, sellPrice, classID, subclassID =
    ns.safe(fn, itemID)
  if not ok or not name then return nil end
  return name, quality, itemLevel, reqLevel, stackCount, sellPrice, classID, subclassID
end

-- Returns true when the item is (now) named in the catalogue. If the client doesn't have the
-- item cached yet, GetItemInfo starts loading it and GET_ITEM_INFO_RECEIVED fires later.
-- An entry is read again once it is CATALOG_REFRESH_S old: the game can change an item's vendor price in a
-- hotfix (2026-12: Lich's Index Finger went from 2g 50s to 50s), and the app trusts the newest reading.
-- `t` is when the client last said it. A changed vendor price keeps the old one as `sellWas` (and when, `sellWasT`).
local CATALOG_REFRESH_S = 86400
ns.CATALOG_REFRESH_S = CATALOG_REFRESH_S
local function stale(e) return not e.t or ns.now() - e.t >= CATALOG_REFRESH_S end
ns.catalogStale = function(id) local e = GoldIntelDB.items[id]; return e ~= nil and e.name ~= nil and stale(e) end

function ns.catalogItem(itemID)
  if not itemID or ns.isSecret(itemID) then return false end
  local items = GoldIntelDB.items
  local e = items[itemID]
  if e and e.name and e.sell and not stale(e) then return true end
  local name, quality, ilvl, req, stack, sell, cls, sub = getItemInfo(itemID)
  if type(name) == "string" and not ns.isSecret(name) then
    local n = { name = name, q = quality, ilvl = ilvl, req = req, stack = stack, sell = sell,
                cls = cls, sub = sub, t = ns.now() }
    if e and type(e.sell) == "number" and type(sell) == "number" and not ns.isSecret(sell) and e.sell ~= sell then
      n.sellWas, n.sellWasT = e.sell, e.t
    elseif e then
      n.sellWas, n.sellWasT = e.sellWas, e.sellWasT
    end
    items[itemID] = n
    return true
  end
  return e and e.name and true or false
end

-- Background name loader: works through a queue of item ids at a gentle pace and collects
-- answers as the client receives them. ns.namesPending() reports what's left.
local nameQueue, queued, pending, ticker = {}, {}, {}, nil
local pendingCount, onDrained = 0, {}
local PER_TICK, TICK = 25, 0.1
local lastAnswerAt = 0

local function drained()
  return #nameQueue == 0 and (pendingCount == 0 or GetTime() - lastAnswerAt > 20)
end

local function tick()
  local n = 0
  while #nameQueue > 0 and n < PER_TICK do
    local id = table.remove(nameQueue)
    queued[id] = nil
    if not ns.catalogItem(id) and not pending[id] then
      pending[id] = true
      pendingCount = pendingCount + 1
    end
    n = n + 1
  end
  ns.emit("NAMES")
  if drained() then
    if ticker then ticker:Cancel(); ticker = nil end
    wipe(pending); pendingCount = 0
    local cbs = onDrained
    onDrained = {}
    for _, cb in ipairs(cbs) do local ok, err = pcall(cb); if not ok then ns.logError("names loaded", err) end end
  end
end

function ns.queueName(id)
  if not id or queued[id] or pending[id] then return end
  local e = GoldIntelDB.items[id]
  if e and e.name and not stale(e) then return end
  queued[id] = true
  table.insert(nameQueue, id)
  if not ticker then lastAnswerAt = GetTime(); ticker = C_Timer.NewTicker(TICK, tick) end
end

function ns.namesPending() return #nameQueue + pendingCount end

-- Run cb once the queue is empty (or immediately if nothing is loading). Every caller's callback
-- runs (a list, GI-075: a second caller no longer drops the first, e.g. the scan's save prompt).
function ns.whenNamesLoaded(cb)
  if not ticker and #nameQueue == 0 then return cb() end
  onDrained[#onDrained + 1] = cb
end

ns.on("GET_ITEM_INFO_RECEIVED", function(_, itemID, success)
  if not itemID or not pending[itemID] then return end
  pending[itemID] = nil
  pendingCount = math.max(0, pendingCount - 1)
  lastAnswerAt = GetTime()
  if success then ns.catalogItem(itemID) end
end)

-- ── money (with context so the companion can categorise transactions) ───────
local context, contextUntil = "unknown", 0
local openFrames = {}
local function setOpen(name, open) openFrames[name] = open or nil end

local function currentContext()
  if ns.now() <= contextUntil then return context end
  if openFrames.auction then return "auction" end
  if openFrames.mail then return "mail" end
  if openFrames.merchant then return "vendor" end
  if openFrames.trainer then return "trainer" end
  if openFrames.loot then return "loot" end
  if openFrames.trade then return "trade" end
  return "unknown"
end

local function pulse(ctx, seconds) context, contextUntil = ctx, ns.now() + (seconds or 2) end

ns.on("AUCTION_HOUSE_SHOW", function() setOpen("auction", true) end)
ns.on("AUCTION_HOUSE_CLOSED", function() setOpen("auction", false) end)
ns.on("MAIL_SHOW", function() setOpen("mail", true) end)
ns.on("MAIL_CLOSED", function() setOpen("mail", false) end)
ns.on("MERCHANT_SHOW", function() setOpen("merchant", true) end)
ns.on("MERCHANT_CLOSED", function() setOpen("merchant", false) end)
ns.on("TRAINER_SHOW", function() setOpen("trainer", true) end)
ns.on("TRAINER_CLOSED", function() setOpen("trainer", false) end)
ns.on("LOOT_OPENED", function() setOpen("loot", true) end)
ns.on("LOOT_CLOSED", function() setOpen("loot", false); pulse("loot", 1) end)
ns.on("TRADE_SHOW", function() setOpen("trade", true) end)
ns.on("TRADE_CLOSED", function() setOpen("trade", false) end)
ns.on("QUEST_TURNED_IN", function() pulse("quest", 3) end)
if hooksecurefunc and RepairAllItems then
  hooksecurefunc("RepairAllItems", function() pulse("repair", 2) end)   -- post-hook only; no taint
end
-- a post (this addon's or Blizzard's sell frame): the money that goes right after is the deposit (GI-094)
if hooksecurefunc and C_AuctionHouse then
  for _, fn in ipairs({ "PostItem", "PostCommodity" }) do
    if C_AuctionHouse[fn] then hooksecurefunc(C_AuctionHouse, fn, function() pulse("auction_post", 3) end) end
  end
end

-- ── action times (the app's time model: core/goldintel/timing.py, docs/TIME_MODEL.md) ─────────────────
-- One entry per AH post, AH buy, mail take, and AH window opened / closed, as "seconds,code" in the
-- character's `acts` (newest ACTS_MAX kept). Codes: p post, b buy, m mail take, on / of / o AH opened at a
-- neutral / faction / not yet known house, x AH closed. Recorded from post-hooks and events only: nothing is
-- sent, no press is added or taken, and the app reads only the times (gaps within one sitting).
local ACTS_MAX = 500
ns.ACTS_MAX = ACTS_MAX
function ns.act(code, t)
  local c = ns.char()
  if not c then return end
  local list = c.acts
  if type(list) ~= "table" then list = {}; c.acts = list end
  list[#list + 1] = tostring(t or ns.now()) .. "," .. code
  while #list > ACTS_MAX do table.remove(list, 1) end
end
local function act(code) return function() pcall(ns.act, code) end end
if hooksecurefunc and C_AuctionHouse then
  for fn, code in pairs({ PostItem = "p", PostCommodity = "p", PlaceBid = "b", ConfirmCommoditiesPurchase = "b" }) do
    if C_AuctionHouse[fn] then hooksecurefunc(C_AuctionHouse, fn, act(code)) end
  end
end
if hooksecurefunc then
  for _, fn in ipairs({ "TakeInboxMoney", "TakeInboxItem", "AutoLootMailItem" }) do
    if type(_G[fn]) == "function" then hooksecurefunc(fn, act("m")) end
  end
end
ns.on("AUCTION_HOUSE_SHOW", function()
  local t = ns.now()
  -- the house is detected by Scanner.lua's handler of the same event (it loads later): read it a frame on
  C_Timer.After(0, function()
    local h = ns.scan and ns.scan.ahOpen and ns.scan.house
    pcall(ns.act, h and (h.neutral and "on" or "of") or "o", t)
  end)
end)
ns.on("AUCTION_HOUSE_CLOSED", act("x"))

local lastMoney
local function readMoney()
  local ok, m = ns.safe(GetMoney)
  if ok and type(m) == "number" and not ns.isSecret(m) then return m end
  return nil
end

ns.on("PLAYER_LOGIN", function()
  lastMoney = readMoney()
  local c = ns.char()
  if lastMoney and c then c.money = { copper = lastMoney, t = ns.now() } end
end)

ns.on("PLAYER_MONEY", function()
  local m = readMoney()
  if not m then return end
  local c = ns.char()
  if not c then return end            -- before PLAYER_LOGIN (GB-086): the login reads the money
  if lastMoney and m ~= lastMoney then
    c.moneyLog = c.moneyLog or {}
    c.seq = (c.seq or 0) + 1
    table.insert(c.moneyLog, { seq = c.seq, t = ns.now(), delta = m - lastMoney, bal = m, ctx = currentContext() })
    while #c.moneyLog > 5000 do table.remove(c.moneyLog, 1) end
    ns.emit("MONEY", m - lastMoney, currentContext())
  end
  lastMoney = m
  c.money = { copper = m, t = ns.now() }
end)

-- ── professions ────────────────────────────────────────────────────────────
local function collectProfessions()
  local c = ns.char()
  if not c then return end            -- SKILL_LINES_CHANGED during loading (GB-086): read again at login
  local profs, t = {}, ns.now()
  -- did every reader the client has answer? Only a complete read may say a profession was dropped
  local complete = (ns.features.professions or ns.features.professionLines) and true or false
  if ns.features.professions then
    local ok, p1, p2, arch, fish, cook = ns.safe(GetProfessions)
    if not ok then complete = false end
    if ok then
      for _, idx in ipairs({ p1 or false, p2 or false, arch or false, fish or false, cook or false }) do
        if idx then
          local ok2, name, _, rank, maxRank, _, _, skillLine = ns.safe(GetProfessionInfo, idx)
          if not (ok2 and name) then complete = false end
          if ok2 and name then
            profs[name] = { skill = rank, max = maxRank, skillLine = skillLine, t = t, via = "GetProfessionInfo" }
          end
        end
      end
    end
  end
  -- Modern profession lines (present in Forever): catches First Aid and other secondaries that
  -- Mainline's GetProfessions no longer returns.
  if ns.features.professionLines then
    local okL, lines = ns.safe(C_TradeSkillUI.GetAllProfessionTradeSkillLines)
    if not (okL and type(lines) == "table") then complete = false end
    if okL and type(lines) == "table" then
      for _, sl in ipairs(lines) do
        local okI, info = ns.safe(C_TradeSkillUI.GetProfessionInfoBySkillLineID, sl)
        if not (okI and type(info) == "table") then complete = false end
        if okI and type(info) == "table" and info.professionName and type(info.skillLevel) == "number"
            and not ns.isSecret(info.skillLevel) and info.skillLevel > 0 and not profs[info.professionName] then
          profs[info.professionName] = { skill = info.skillLevel, max = info.maxSkillLevel, skillLine = sl,
            parent = info.parentProfessionName, t = t, via = "GetProfessionInfoBySkillLineID" }
        end
      end
    end
  end
  -- Classic-style skill list (absent on Forever; kept only as a harmless fallback).
  if ns.features.skillLines then
    local ok, n = ns.safe(GetNumSkillLines)
    if ok and type(n) == "number" then
      for i = 1, n do
        local ok2, name, isHeader, _, rank, _, _, maxRank = ns.safe(GetSkillLineInfo, i)
        if ok2 and name and not isHeader and not profs[name] and maxRank and maxRank > 1 then
          profs[name] = { skill = rank, max = maxRank, t = t, via = "GetSkillLineInfo" }
        end
      end
    end
  end
  local okD, errD = pcall(ns.noteDroppedProfessions, c, profs, complete, t)
  if not okD then ns.logError("professions", errD) end
  c.professions = profs
  ns.emit("PROFESSIONS")
end

-- A profession you dropped entirely (GB-035): its recipes go, for this character only. The drop is
-- taken from the skill lines the client reports, and only from complete reads: a profession missing
-- from one read is noted (profGone); missing again in a read at least DROP_CONFIRM_S later (realm
-- time), it is dropped: its recipes are removed and profDropped[name] = t tells the app to do the same.
-- Seen again at any time: the note is cleared.
local DROP_CONFIRM_S = 60
function ns.noteDroppedProfessions(c, profs, complete, t)
  if not complete then return 0 end
  if type(c.profGone) ~= "table" then c.profGone = {} end
  if type(c.profDropped) ~= "table" then c.profDropped = {} end
  for name in pairs(profs) do c.profGone[name] = nil; c.profDropped[name] = nil end
  for name in pairs(type(c.professions) == "table" and c.professions or {}) do
    if not profs[name] and not c.profGone[name] then c.profGone[name] = t end
  end
  local removed = 0
  for name, since in pairs(c.profGone) do
    if type(since) ~= "number" then since = t; c.profGone[name] = t end
    if t - since >= DROP_CONFIRM_S then
      for id, rec in pairs(type(c.recipes) == "table" and c.recipes or {}) do
        if type(rec) == "table" and (rec.prof == name or rec.profParent == name) then
          c.recipes[id] = nil; removed = removed + 1
        end
      end
      c.profGone[name] = nil
      c.profDropped[name] = t
    end
  end
  if removed > 0 and ns.markDirty then ns.markDirty("recipes", removed) end
  return removed
end

ns.on("PLAYER_LOGIN", collectProfessions)
ns.on("SKILL_LINES_CHANGED", collectProfessions)

-- ── recipes: exact reagents from the client's own schematic ─────────────────
-- The profession is asked PER RECIPE (see ns.recipeProfession).
local function plainName(v) return type(v) == "string" and v ~= "" and not ns.isSecret(v) end

-- Returns name, parentName, via. The recipe's OWN profession name comes first: on Forever the
-- "parent"/"base" profession fields point elsewhere for some trades (Blacksmithing recipes report
-- Mining as parent, First Aid reports Fishing...), which mislabelled recipes in <=0.5.2. The
-- companion only falls back to the parent name when it doesn't recognise the own name.
function ns.recipeProfession(id, fallback)
  local T = C_TradeSkillUI
  if T.GetProfessionInfoByRecipeID then
    local ok, info = ns.safe(T.GetProfessionInfoByRecipeID, id)
    if ok and type(info) == "table" and plainName(info.professionName) then
      return info.professionName, plainName(info.parentProfessionName) and info.parentProfessionName or nil, "recipe"
    end
  end
  if T.GetTradeSkillLineForRecipe then
    local ok, skillLineID, skillLineName = ns.safe(T.GetTradeSkillLineForRecipe, id)
    if ok then
      if type(skillLineID) == "number" and T.GetProfessionInfoBySkillLineID then
        local ok2, info = ns.safe(T.GetProfessionInfoBySkillLineID, skillLineID)
        if ok2 and type(info) == "table" and plainName(info.professionName) then
          return info.professionName, plainName(info.parentProfessionName) and info.parentProfessionName or nil, "skillLine"
        end
      end
      if plainName(skillLineName) then return skillLineName, nil, "skillLine" end
    end
  end
  return fallback, nil, "window"
end

-- /gi recipe <text>: show what the game reports for matching known recipes (for bug reports).
function ns.debugRecipe(text)
  local c = ns.char()
  text = string.lower(text or "")
  local shown = 0
  for id, rec in pairs(c and c.recipes or {}) do
    if type(rec) == "table" and rec.name and string.find(string.lower(rec.name), text, 1, true) then
      local T = C_TradeSkillUI
      local ok, info = ns.safe(T.GetProfessionInfoByRecipeID or function() end, id)
      local okL, slID, slName, parentID = ns.safe(T.GetTradeSkillLineForRecipe or function() end, id)
      ns.print(string.format("%s (%d): saved as %s via %s | byRecipe: %s / parent %s | skillLine: %s %s parent %s",
        rec.name, id, tostring(rec.prof), tostring(rec.profVia),
        ok and type(info) == "table" and tostring(info.professionName) or "n/a",
        ok and type(info) == "table" and tostring(info.parentProfessionName) or "n/a",
        okL and tostring(slID) or "n/a", okL and tostring(slName) or "", okL and tostring(parentID) or ""))
      shown = shown + 1
      if shown >= 5 then break end
    end
  end
  if shown == 0 then ns.print("No saved recipe matches '" .. text .. "'.") end
end

-- Is the open profession window someone else's (a recipe link from chat, a guild member's, an NPC's
-- crafting)? Then its "learned" recipes are not this character's (GB-035). Each check is used only
-- where the client has it (Forever's set UNVERIFIED); an error counts as "not".
local function foreignWindow()
  local T = C_TradeSkillUI
  for _, fn in ipairs({ T.IsTradeSkillLinked, T.IsTradeSkillGuild, T.IsTradeSkillGuildMember, T.IsNPCCrafting }) do
    if type(fn) == "function" then
      local ok, v = ns.safe(fn)
      if ok and v == true then return true end
    end
  end
  return false
end
ns.foreignTradeSkillWindow = foreignWindow

local function collectRecipes()
  if not ns.features.recipes then return end
  if foreignWindow() then return end
  local okIds, ids = ns.safe(C_TradeSkillUI.GetAllRecipeIDs)
  if not okIds or type(ids) ~= "table" then return end
  local c, t = ns.char(), ns.now()
  if not c then return end            -- GB-086
  local profName
  -- last-resort label: the open window's own profession (GetChildProfessionInfo), not its "base"
  for _, fn in ipairs({ C_TradeSkillUI.GetChildProfessionInfo, C_TradeSkillUI.GetBaseProfessionInfo }) do
    if not profName and fn then
      local okP, info = ns.safe(fn)
      if okP and type(info) == "table" and plainName(info.professionName) then profName = info.professionName end
    end
  end
  local n, changed = 0, 0
  local listed, learnedProfs, unlearned = {}, {}, {}
  for _, id in ipairs(ids) do
    listed[id] = true
    local okI, info = ns.safe(C_TradeSkillUI.GetRecipeInfo, id)
    if okI and type(info) == "table" and info.learned == false then unlearned[#unlearned + 1] = id end
    if okI and type(info) == "table" and info.learned then
      local prof, parent, via = ns.recipeProfession(id, profName)
      local rec = { name = info.name, prof = prof, profParent = parent, profVia = via, profFix = 2,
                    diff = info.relativeDifficulty, t = t, reagents = {} }
      local okS, sch = ns.safe(C_TradeSkillUI.GetRecipeSchematic, id, false)
      if okS and type(sch) == "table" then
        rec.out = sch.outputItemID
        rec.qmin, rec.qmax = sch.quantityMin, sch.quantityMax
        for _, slot in ipairs(sch.reagentSlotSchematics or {}) do
          local r1 = slot.reagents and slot.reagents[1]
          if r1 and r1.itemID and slot.quantityRequired and slot.quantityRequired > 0 then
            table.insert(rec.reagents, { r1.itemID, slot.quantityRequired })
            ns.catalogItem(r1.itemID)
          end
        end
        if rec.out then ns.catalogItem(rec.out) end
      end
      if not c.recipes[id] then changed = changed + 1 end
      c.recipes[id] = rec
      if prof then learnedProfs[prof] = (learnedProfs[prof] or 0) + 1 end
      n = n + 1
    end
  end
  -- Rebuild this window's professions instead of only adding (GB-035): a recipe the window lists as
  -- not learned goes, and so does a saved recipe of a profession this window shows that the window
  -- no longer lists. The second rule only when the window lists at least as many recipes (learned or
  -- not) as were saved for that profession (a half-loaded list never empties the saved set).
  local removed = 0
  for _, id in ipairs(unlearned) do
    if c.recipes[id] then c.recipes[id] = nil; removed = removed + 1 end
  end
  local saved = {}
  for id, rec in pairs(c.recipes) do
    if type(rec) == "table" and rec.profFix == 2 and rec.prof and learnedProfs[rec.prof] and not listed[id] then
      saved[rec.prof] = saved[rec.prof] or {}
      table.insert(saved[rec.prof], id)
    end
  end
  for prof, gone in pairs(saved) do
    if #ids >= #gone + learnedProfs[prof] then
      for _, id in ipairs(gone) do c.recipes[id] = nil; removed = removed + 1 end
    end
  end
  changed = changed + removed
  if changed > 0 and ns.markDirty then ns.markDirty("recipes", changed) end
  ns.emit("RECIPES", n)
end

-- TRADE_SKILL_LIST_UPDATE fires in bursts while the window fills or filters change: read once it settles.
local recipeTimer
local function collectSoon()
  if recipeTimer then recipeTimer:Cancel() end
  recipeTimer = C_Timer.NewTimer(0.4, function() recipeTimer = nil; collectRecipes() end)
end
ns.on("TRADE_SKILL_SHOW", collectSoon)
ns.on("TRADE_SKILL_LIST_UPDATE", collectSoon)

-- Fix professions on recipes saved by older versions (no profession window needs to be open).
ns.on("PLAYER_LOGIN", function()
  C_Timer.After(8, function()
    local c = ns.char()
    if not (c and c.recipes and ns.features.recipes) then return end
    local fixed = 0
    for id, rec in pairs(c.recipes) do
      if type(rec) == "table" and rec.profFix ~= 2 then
        local prof, parent, via = ns.recipeProfession(id, nil)
        if prof then
          if prof ~= rec.prof then fixed = fixed + 1 end
          rec.prof, rec.profParent, rec.profVia, rec.profFix = prof, parent, via, 2
        end
      end
    end
    if fixed > 0 then ns.print(fixed .. " recipe(s) re-labelled with the correct profession. Save (/gi save) to update Gold Intel.") end
  end)
end)

-- ── inventory ──────────────────────────────────────────────────────────────
-- Returns counts, slots, and where a read failed ("bag 2 slot 5"). slots = containers' readable slots in total: 0 means the client returned
-- nothing (login too early, logout: UNVERIFIED which moments) = unknown, not empty (SPEC-1 A2). A slot
-- that can't be read (an error, a secret value) makes the whole read unknown too: never a false "empty".
local function readContainers(indexes)
  local counts, total = {}, 0
  for _, bag in ipairs(indexes) do
    local okN, slots = ns.safe(C_Container.GetContainerNumSlots, bag)
    -- a hidden count is a failed read; an error or no number is a bag this client doesn't have: skipped
    if okN and ns.isSecret(slots) then return counts, 0, "bag " .. bag end
    if okN and type(slots) == "number" then
      total = total + math.max(0, slots)
      for slot = 1, slots do
        local okI, info = ns.safe(C_Container.GetContainerItemInfo, bag, slot)
        if not okI or (type(info) == "table" and (ns.isSecret(info.itemID) or ns.isSecret(info.stackCount))) then
          return counts, 0, "bag " .. bag .. " slot " .. slot
        end
        if type(info) == "table" and info.itemID then
          counts[info.itemID] = (counts[info.itemID] or 0) + (info.stackCount or 1)
          if ns.noteItemLink and type(info.hyperlink) == "string" then pcall(ns.noteItemLink, info.hyperlink) end
        end
      end
    end
  end
  return counts, total
end

-- The last equipped bag's id: Mainline counts the reagent bag (NUM_TOTAL_EQUIPPED_BAG_SLOTS = 5);
-- old Classic has none, and its id 5 is the first bank bag (GI-070; Forever's layout UNVERIFIED, C-12).
function ns.lastBag() return NUM_TOTAL_EQUIPPED_BAG_SLOTS or NUM_BAG_SLOTS or 4 end

-- Counts of what the bags hold, or nil when the bags can't be read (feature off, or 0 readable slots).
-- Callers keep their last good value on nil (Farming's baseline).
function ns.readBags()
  if not ns.features.bags then return nil end
  local idx = {}
  for b = 0, ns.lastBag() do table.insert(idx, b) end
  local counts, slots, bad = readContainers(idx)
  if slots <= 0 then return nil, 0, bad end
  return counts, slots
end
function ns.bagCounts() return (ns.readBags()) end

local function bankIndexes()
  local idx = {}
  if ns.features.bankTabs then
    local first = Enum.BagIndex.CharacterBankTab_1
    for i = 0, 5 do table.insert(idx, first + i) end
  else
    table.insert(idx, BANK_CONTAINER or -1)
    -- the bank bags follow the last equipped bag (the reagent bag, when the client has one), so a bag
    -- is never counted as both a bag and a bank bag and the last bank bag isn't missed (GB-085, C-12).
    -- Enum.BagIndex.BankBag_1 names the first one where the client has it.
    local nbank = NUM_BANKBAGSLOTS or 6
    local first = type(Enum) == "table" and type(Enum.BagIndex) == "table" and tonumber(Enum.BagIndex.BankBag_1)
    first = first or (ns.lastBag() + 1)
    for b = first, first + nbank - 1 do table.insert(idx, b) end
  end
  return idx
end

-- Store a location's snapshot. No readable slots = unknown: the last record stays (SPEC-1 A2).
-- Empty with slots > 0 is a real empty and is stored. Items are catalogued once per session.
local cataloged = {}
local function store(c, where, counts, slots)
  if not (c and c.inventory) or not counts or not slots or slots <= 0 then return false end   -- GB-086
  c.inventory[where] = { t = ns.now(), items = counts, slots = slots }
  for id in pairs(counts) do
    if not cataloged[id] and ns.catalogItem(id) then cataloged[id] = true end   -- not cached yet: again next read
  end
  return true
end

local bankOpen = false

-- Bags and (when open) bank are read in one pass and stored as a pair, so a stack moved between them is never
-- counted twice or lost: when one can't be read and has an older record, both old records stay.
-- Never at PLAYER_LOGOUT: the client no longer returns the bags then (SPEC-1 A1).
-- Returns { ok, counts, bad } for the bags and for the bank (nil: closed), and whether they were stored.
local function readInventory()
  local c = ns.char()
  local inv = c and c.inventory
  if not inv then return nil, nil, false end
  local counts, slots, bad = ns.readBags()
  local bags, bank = { ok = counts ~= nil, counts = counts, bad = bad }, nil
  local bankCounts, bankSlots, bankBad
  if bankOpen and ns.features.bags then
    bankCounts, bankSlots, bankBad = readContainers(bankIndexes())
    bank = { ok = bankSlots > 0, counts = bankCounts, bad = bankBad }
    if (not bags.ok and inv.bags) or (not bank.ok and inv.bank) then return bags, bank, false end
  end
  store(c, "bags", counts, slots)
  if bank then store(c, "bank", bankCounts, bankSlots) end
  return bags, bank, true
end
local readSoon = ns.coalesce(readInventory, 0.5)
local readNext = ns.coalesce(readInventory, 0)      -- next frame: one read for a burst (sorting the bank)
-- Not at once: at login the slots may be there before their items are (UNVERIFIED), which would look empty.
ns.on("PLAYER_LOGIN", readSoon)
ns.on("BANKFRAME_OPENED", function() bankOpen = true; readSoon() end)
ns.on("BANKFRAME_CLOSED", function() bankOpen = false end)
-- BAG_UPDATE_DELAYED: always (bags); the bank's own events only while it is open (GI-070). While it is open
-- each change is also read on the next frame: closing the bank right after a move must not leave fresh bags beside an
-- old bank (the stack counted twice or lost). Not read at BANKFRAME_CLOSED: what the client returns then is
-- UNVERIFIED, and slots without items would be stored as an empty bank.
for _, ev in ipairs({ "PLAYERBANKSLOTS_CHANGED", "PLAYERBANKBAGSLOTS_CHANGED", "BAG_UPDATE_DELAYED" }) do
  local f = CreateFrame("Frame")
  if pcall(f.RegisterEvent, f, ev) then
    f:SetScript("OnEvent", function()
      if bankOpen then readNext() end
      if ev == "BAG_UPDATE_DELAYED" or bankOpen then readSoon() end
    end)
  end
end

-- /gi scan and the "Scan inventory" button: read now, say what was found (SPEC-1 A5). No AH request.
function ns.scanInventory()
  if not ns.features.bags then return ns.print("Bag API unavailable (see /gi diag).") end
  local bags, bank, stored = readInventory()
  if not bags then return end
  local function line(what, r)
    if not r.ok then
      return what .. ": could not be read right now" .. (r.bad and " (" .. r.bad .. ")" or "") .. ", kept the last record"
    elseif not stored then
      return what .. ": kept the last record, so nothing moved between bags and bank counts twice"
    end
    local n = 0
    for _ in pairs(r.counts) do n = n + 1 end
    return what .. ": " .. n .. " item types"
  end
  local parts = { line("Bags", bags) }
  if bank then parts[2] = line("Bank", bank)
  else
    local b = ns.char().inventory.bank
    parts[2] = (b and b.t) and ("Bank: closed, last read " .. ns.ago(ns.now() - b.t)) or "Bank: never read (open it once)"
  end
  ns.print("Inventory scan. " .. table.concat(parts, ". ") .. ".")
  ns.offerSave("Inventory scanned.")
end

-- ── vendor prices ──────────────────────────────────────────────────────────
local function npcIdFromGUID(guid)
  if not guid or ns.isSecret(guid) then return nil end
  local kind, _, _, _, _, npcId = strsplit("-", guid)
  if kind == "Creature" or kind == "Vehicle" then return tonumber(npcId) end
  return nil
end

local function merchantItem(i)
  if ns.features.merchantInfo2 then
    local ok, info = ns.safe(C_MerchantFrame.GetItemInfo, i)
    -- field names UNVERIFIED on Forever; fall through to the classic API if price is absent
    if ok and type(info) == "table" and type(info.price) == "number" then
      return info.price, info.stackCount, info.numAvailable, info.hasExtendedCost
    end
  end
  if ns.features.merchantInfo then
    local ok, _, _, price, qty, numAvail, _, _, extCost = ns.safe(GetMerchantItemInfo, i)
    if ok then return price, qty, numAvail, extCost end
  end
  return nil
end

ns.on("MERCHANT_SHOW", function()
  if not ns.features.merchant then return end
  C_Timer.After(0.3, function()
    local npcId = npcIdFromGUID(UnitGUID("npc"))
    if not npcId then return end
    local okN, n = ns.safe(GetMerchantNumItems)
    if not okN or type(n) ~= "number" then return end
    local v = { name = UnitName("npc"), zone = GetZoneText(), sub = GetSubZoneText(), t = ns.now(), items = {} }
    for i = 1, n do
      local okId, itemID = ns.safe(GetMerchantItemID, i)
      local price, qty, avail, ext = merchantItem(i)
      if okId and itemID and price and not ext then
        v.items[itemID] = { price, qty or 1, (avail and avail >= 0) and 1 or 0 }   -- numAvailable -1 = unlimited
        ns.catalogItem(itemID)
      end
    end
    GoldIntelDB.vendors[npcId] = v
  end)
end)

-- ── crafts you make (Craft Tracker in the app) ─────────────────────────────
-- A successful cast of one of your saved recipes is a craft. Back-to-back crafts of the same recipe
-- (Create All) are kept as one batch: { r = recipe, t = first, t2 = last, n = crafts }.
local function onCast(_, unit, _, spellID)
  if unit ~= "player" or type(spellID) ~= "number" or ns.isSecret(spellID) then return end
  local c = ns.char()
  if not c or not c.recipes or not c.recipes[spellID] then return end
  c.crafts = c.crafts or {}
  local t = ns.now()
  local last = c.crafts[#c.crafts]
  if last and last.r == spellID and t - (last.t2 or last.t) <= 20 then
    last.n, last.t2 = last.n + 1, t
  else
    table.insert(c.crafts, { r = spellID, t = t, t2 = t, n = 1 })
    while #c.crafts > 400 do table.remove(c.crafts, 1) end
  end
  if ns.markDirty then ns.markDirty("crafts", 1) end
end
-- only your own casts (GI-074): RegisterUnitEvent where the client has it, else every unit (filtered)
do
  local f = CreateFrame("Frame")
  if f.RegisterUnitEvent then f:RegisterUnitEvent("UNIT_SPELLCAST_SUCCEEDED", "player") else f:RegisterEvent("UNIT_SPELLCAST_SUCCEEDED") end
  f:SetScript("OnEvent", function(_, event, ...)
    local ok, err = pcall(onCast, event, ...)
    if not ok then ns.logError(event, err) end
  end)
end

-- ── profession trainers (Profession Planner in the app) ────────────────────
-- What a trainer teaches, the skill and level each needs and its cost: the game data the app has
-- doesn't include these for trainer recipes. All services are read (unavailable ones too), then the
-- trainer window's filters are put back as they were.
local function readTrainer()
  if not GetNumTrainerServices or not GetTrainerServiceInfo then return end
  local filters = {}
  if GetTrainerServiceTypeFilter and SetTrainerServiceTypeFilter then
    for _, f in ipairs({ "available", "unavailable", "used" }) do
      local ok, on = ns.safe(GetTrainerServiceTypeFilter, f)
      filters[f] = ok and on
      if ok and not on then ns.safe(SetTrainerServiceTypeFilter, f, 1) end
    end
  end
  local okN, n = ns.safe(GetNumTrainerServices)
  local out, prof = {}, nil
  if okN and type(n) == "number" then
    for i = 1, n do
      local okI, name, _, category = ns.safe(GetTrainerServiceInfo, i)
      if okI and name and category ~= "header" then
        local _, skill, rank = ns.safe(GetTrainerServiceSkillReq, i)
        local _, cost = ns.safe(GetTrainerServiceCost, i)
        local _, level = ns.safe(GetTrainerServiceLevelReq, i)
        if type(skill) == "string" and skill ~= "" then prof = prof or skill end
        out[name] = { s = tonumber(rank), c = tonumber(cost), l = tonumber(level), p = type(skill) == "string" and skill or nil }
      end
    end
  end
  for f, was in pairs(filters) do
    if not was then ns.safe(SetTrainerServiceTypeFilter, f, 0) end
  end
  if not prof then return end                       -- a class trainer, not a profession one
  GoldIntelDB.trainers = GoldIntelDB.trainers or {}
  local book = GoldIntelDB.trainers[prof] or {}
  local t = ns.now()
  for name, e in pairs(out) do
    if not e.p or e.p == prof then book[name] = { s = e.s, c = e.c, l = e.l, t = t } end
  end
  GoldIntelDB.trainers[prof] = book
  if ns.markDirty then ns.markDirty("trainer", 1) end
end
ns.on("TRAINER_SHOW", function() C_Timer.After(0.3, readTrainer) end)

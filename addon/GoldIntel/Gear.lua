-- Gear: what each character wears and how its talent points are spent, for the app's "Upgrades for
-- you" page (AH items that beat what you wear, for your class and build). Read-only: it only looks at
-- your own character. Every API is feature-detected and called through pcall, so a client without
-- one of them just records less.
--
-- GoldIntelDB.characters[key].gear    = { t, level, items = { { s = slot, id, link, stats = {...} } } }
-- GoldIntelDB.characters[key].talents = { t, level, via, tabs = { { i, name, points } } }
local _, ns = ...

local SLOT_FIRST, SLOT_LAST = 1, 19

local function plain(v)
  return v ~= nil and not ns.isSecret(v)
end

-- the item's stats as the client reports them for this exact link (random suffix included)
local function linkStats(link)
  local fn = (C_Item and C_Item.GetItemStats) or GetItemStats
  if type(fn) ~= "function" then return nil end
  local ok, st = pcall(fn, link)
  if not ok or type(st) ~= "table" then return nil end
  local out, n = {}, 0
  for k, v in pairs(st) do
    if type(k) == "string" and type(v) == "number" and plain(v) and v ~= 0 then out[k] = v; n = n + 1 end
  end
  return n > 0 and out or nil
end

function ns.collectGear()
  local c = ns.char and GoldIntelDB and GoldIntelDB.characters and ns.char()
  if not c then return nil end
  if type(GetInventoryItemLink) ~= "function" then return nil end
  local items = {}
  for slot = SLOT_FIRST, SLOT_LAST do
    local ok, link = pcall(GetInventoryItemLink, "player", slot)
    if ok and type(link) == "string" and plain(link) then
      local id = tonumber(link:match("item:(%d+)"))
      if id then
        items[#items + 1] = { s = slot, id = id, link = link, stats = linkStats(link) }
        if ns.catalogItem and not ns.catalogItem(id) and ns.queueName then ns.queueName(id) end
      end
    end
  end
  local okL, level = pcall(UnitLevel, "player")
  level = okL and type(level) == "number" and plain(level) and level or nil
  c.gear = { t = ns.now(), level = level, items = items }
  if level and c.info then c.info.level = level end
  return c.gear
end

-- points per talent tree. Summing each talent's rank works on every client that has GetTalentInfo;
-- GetTalentTabInfo's own "points spent" moved position between clients, so it's only the fallback.
local function tabPoints(tab)
  if type(GetNumTalents) == "function" and type(GetTalentInfo) == "function" then
    local ok, n = pcall(GetNumTalents, tab)
    if ok and type(n) == "number" and n > 0 then
      local sum = 0
      for i = 1, n do
        local okI, _, _, _, _, rank = pcall(GetTalentInfo, tab, i)
        if okI and type(rank) == "number" and plain(rank) then sum = sum + rank end
      end
      return sum, "GetTalentInfo"
    end
  end
  return nil
end

function ns.collectTalents()
  local c = ns.char and GoldIntelDB and GoldIntelDB.characters and ns.char()
  if not c or type(GetNumTalentTabs) ~= "function" then return nil end
  local ok, tabs = pcall(GetNumTalentTabs)
  if not ok or type(tabs) ~= "number" or tabs < 1 then return nil end
  local out, via = {}, nil
  for tab = 1, math.min(tabs, 5) do
    local name, spent
    if type(GetTalentTabInfo) == "function" then
      local r = { pcall(GetTalentTabInfo, tab) }
      if r[1] then
        -- Classic 1.x: name, icon, pointsSpent, background; newer: id, name, description, icon, pointsSpent, ...
        if type(r[2]) == "string" then name, spent = r[2], r[4]
        elseif type(r[3]) == "string" then name, spent = r[3], r[6] end
      end
    end
    local pts, how = tabPoints(tab)
    if pts == nil and type(spent) == "number" and plain(spent) then pts, how = spent, "GetTalentTabInfo" end
    via = via or how
    out[#out + 1] = { i = tab, name = plain(name) and name or nil, points = pts }
  end
  local okL, level = pcall(UnitLevel, "player")
  c.talents = { t = ns.now(), level = okL and plain(level) and level or nil, via = via, tabs = out }
  return c.talents
end

local refreshGear = ns.coalesce(function() pcall(ns.collectGear) end, 0.5)
local refreshTalents = ns.coalesce(function() pcall(ns.collectTalents) end, 0.5)
local function refreshAll() refreshGear(); refreshTalents() end

-- own frame with pcall'd RegisterEvent: an event this client doesn't know must not break the addon
local ef = CreateFrame("Frame")
for _, e in ipairs({ "PLAYER_ENTERING_WORLD", "PLAYER_EQUIPMENT_CHANGED", "CHARACTER_POINTS_CHANGED",
                     "PLAYER_LEVEL_UP", "PLAYER_TALENT_UPDATE" }) do
  pcall(ef.RegisterEvent, ef, e)
end
ef:SetScript("OnEvent", function(_, event)
  if not (GoldIntelDB and GoldIntelDB.characters and ns.char and ns.char()) then return end
  if event == "PLAYER_EQUIPMENT_CHANGED" then refreshGear()
  elseif event == "CHARACTER_POINTS_CHANGED" or event == "PLAYER_TALENT_UPDATE" then refreshTalents()
  else refreshAll() end
end)
ns.listen("LOGIN", refreshAll)

-- ── item stats from the game (for the app's Upgrades for you) ──────────────────────────────────
-- The client files the app reads lack many items, and random-suffix variants ("…of the Bear") have no
-- fixed stats there. So for every weapon/armour link the AH scan, your bags/bank or your gear show us,
-- we ask the client once for its stats (GetItemStats) and keep them, keyed by the variant:
--   GoldIntelDB.itemStats["<itemID>:<suffix>:<bonus ids>"] =
--     { t = read at, u = last seen, s = { ITEM_MOD_..._SHORT = n }, a = armour, d = { min, max }, sp = speed (s),
--       e = equip loc, c = class, sc = subclass, q = quality, r = required level, l = item level }
-- suffix = the link's random suffix id (negative ones keep their scaling factor: "-19.1234"), bonus ids
-- sorted and joined by "."; enchant, gems, link level and spec don't change an item's own stats and are
-- dropped. Work is queued and done PER_FRAME links per frame, so a full AH scan never stalls the game.
-- Read-only: only item info calls, nothing hardware-press gated, no AH actions.
--
-- Export format 3 (Core.lua EXPORT_SCHEMA): the stats in `s` are saved under short codes (ns.STAT_CODES:
-- ITEM_MOD_INTELLECT_SHORT -> "INT", RESISTANCE0_NAME -> "ARM"; a key without a code stays as the game
-- gave it). New readings are written that way; entries saved by an older version are converted a few
-- hundred per frame after login (ns.convertItemStatsStep) or when they are seen again. Readers take both
-- forms: ns.itemStatValue / ns.itemStatsLong here, statcodes.py in the app.
--
-- How long an entry stays (sync Y3; the numbers behind it are in the addon README): the app keeps every
-- reading it imported (item_link_stats, never pruned), and Upgrades for you reads it there; in game an
-- entry only saves asking the client again for STATS_REREAD_S after its reading. So
--   * an entry the app has imported (t <= the app's ack) whose reading is older than STATS_REREAD_S has
--     no use left (its next sighting reads it again either way): dropped;
--   * over the cap, the newest by last seen stay (down to 95 % of ns.itemStatsCap, so the sort is rare),
--     but what the app hasn't imported yet is kept before what it has, and the variants your
--     characters wear are never evicted.
--
-- Stubs (format 3): once the app has imported an entry (t <= its ack) the game needs only "read at t,
-- seen at u" to know not to ask the client again, so the entry is cut down to { t =, u = } (no `s`): a
-- stub. Nothing in game reads the other fields (only this file touches the cache); what your characters
-- wear is kept whole anyway. The app's database is then the only full copy, so stubs are made only
-- under an ack that names its database (ack.db: only an app that knows stubs writes it), and they are
-- trusted only while the ack still comes from that database, has not gone back in time and does not ask
-- for a resend (ack.rs: the app found stubs it has no reading for - a new or restored database).
-- Otherwise every stub is deleted at load, so the next sighting reads the item again and the next save
-- carries it whole (ns.verifyItemStubs). Never in read-only mode; without the app nothing is stubbed.
local STATS_PER_FRAME, STATS_TRIES, STATS_RETRY_S, STATS_REREAD_S = 50, 5, 3, 7 * 86400
local CONVERT_PER_FRAME, CONVERT_DELAY_S = 250, 20
ns.itemStatsCap = 20000
ns.itemStatsRereadS = STATS_REREAD_S

-- GetItemStats key -> short code (export format 3). Keep identical to core/goldintel/companion/statcodes.py
-- (core/tests/test_sync_statcodes.py compares them).
ns.STAT_CODES = {
  ITEM_MOD_STRENGTH_SHORT = "STR", ITEM_MOD_AGILITY_SHORT = "AGI", ITEM_MOD_STAMINA_SHORT = "STA",
  ITEM_MOD_INTELLECT_SHORT = "INT", ITEM_MOD_SPIRIT_SHORT = "SPI", RESISTANCE0_NAME = "ARM",
  ITEM_MOD_EXTRA_ARMOR_SHORT = "XARM", ITEM_MOD_HEALTH_SHORT = "HP", ITEM_MOD_MANA_SHORT = "MANA",
  ITEM_MOD_HEALTH_REGEN_SHORT = "HP5", ITEM_MOD_HEALTH_REGENERATION_SHORT = "HP5B", ITEM_MOD_MANA_REGENERATION_SHORT = "MP5",
  ITEM_MOD_POWER_REGEN0_SHORT = "MP5B", ITEM_MOD_DAMAGE_PER_SECOND_SHORT = "DPS", ITEM_MOD_ATTACK_POWER_SHORT = "AP",
  ITEM_MOD_RANGED_ATTACK_POWER_SHORT = "RAP", ITEM_MOD_FERAL_ATTACK_POWER_SHORT = "FAP", ITEM_MOD_MELEE_ATTACK_POWER_SHORT = "MAP",
  ITEM_MOD_ATTACK_POWER_VS_BEAST_SHORT = "APBE", ITEM_MOD_ATTACK_POWER_VS_DEMON_SHORT = "APDE", ITEM_MOD_ATTACK_POWER_VS_DRAGONKIN_SHORT = "APDR",
  ITEM_MOD_ATTACK_POWER_VS_ELEMENTAL_SHORT = "APEL", ITEM_MOD_ATTACK_POWER_VS_GIANT_SHORT = "APGI", ITEM_MOD_ATTACK_POWER_VS_HUMANOID_SHORT = "APHU",
  ITEM_MOD_ATTACK_POWER_VS_MECHANICAL_SHORT = "APME", ITEM_MOD_ATTACK_POWER_VS_UNDEAD_SHORT = "APUN", ITEM_MOD_EXPERTISE_RATING_SHORT = "EXP",
  ITEM_MOD_ARMOR_PENETRATION_RATING_SHORT = "ARPEN", ITEM_MOD_HASTE_RATING_SHORT = "HASTE", ITEM_MOD_RESILIENCE_RATING_SHORT = "RESIL",
  ITEM_MOD_SPELL_POWER_SHORT = "SP", ITEM_MOD_SPELL_DAMAGE_DONE_SHORT = "SD", ITEM_MOD_SPELL_HEALING_DONE_SHORT = "HEAL",
  ITEM_MOD_SPELL_PENETRATION_SHORT = "SPEN", ITEM_MOD_HOLY_DAMAGE_DONE_SHORT = "SDHO", ITEM_MOD_FIRE_DAMAGE_DONE_SHORT = "SDFI",
  ITEM_MOD_NATURE_DAMAGE_DONE_SHORT = "SDNA", ITEM_MOD_FROST_DAMAGE_DONE_SHORT = "SDFR", ITEM_MOD_SHADOW_DAMAGE_DONE_SHORT = "SDSH",
  ITEM_MOD_ARCANE_DAMAGE_DONE_SHORT = "SDAR", ITEM_MOD_PHYSICAL_DAMAGE_DONE_SHORT = "SDPH", ITEM_MOD_SPELL_DAMAGE_VS_BEAST_SHORT = "SDVBE",
  ITEM_MOD_SPELL_DAMAGE_VS_DEMON_SHORT = "SDVDE", ITEM_MOD_SPELL_DAMAGE_VS_DRAGONKIN_SHORT = "SDVDR", ITEM_MOD_SPELL_DAMAGE_VS_ELEMENTAL_SHORT = "SDVEL",
  ITEM_MOD_SPELL_DAMAGE_VS_GIANT_SHORT = "SDVGI", ITEM_MOD_SPELL_DAMAGE_VS_HUMANOID_SHORT = "SDVHU", ITEM_MOD_SPELL_DAMAGE_VS_MECHANICAL_SHORT = "SDVME",
  ITEM_MOD_SPELL_DAMAGE_VS_UNDEAD_SHORT = "SDVUN", ITEM_MOD_HIT_RATING_SHORT = "HIT", ITEM_MOD_HIT_MELEE_RATING_SHORT = "HITM",
  ITEM_MOD_HIT_RANGED_RATING_SHORT = "HITR", ITEM_MOD_HIT_SPELL_RATING_SHORT = "HITS", ITEM_MOD_SPELL_HIT_RATING_SHORT = "SPHIT",
  ITEM_MOD_CRIT_RATING_SHORT = "CRIT", ITEM_MOD_CRIT_MELEE_RATING_SHORT = "CRITM", ITEM_MOD_CRIT_RANGED_RATING_SHORT = "CRITR",
  ITEM_MOD_CRIT_SPELL_RATING_SHORT = "CRITS", ITEM_MOD_SPELL_CRIT_RATING_SHORT = "SPCRIT", ITEM_MOD_DEFENSE_SKILL_RATING_SHORT = "DEF",
  ITEM_MOD_DODGE_RATING_SHORT = "DODGE", ITEM_MOD_PARRY_RATING_SHORT = "PARRY", ITEM_MOD_BLOCK_RATING_SHORT = "BLK",
  ITEM_MOD_BLOCK_CHANCE_SHORT = "BLKC", ITEM_MOD_BLOCK_VALUE_SHORT = "BV", RESISTANCE1_NAME = "R1",
  RESISTANCE2_NAME = "R2", RESISTANCE3_NAME = "R3", RESISTANCE4_NAME = "R4",
  RESISTANCE5_NAME = "R5", RESISTANCE6_NAME = "R6", ITEM_MOD_HOLY_RESISTANCE_SHORT = "RHO",
  ITEM_MOD_FIRE_RESISTANCE_SHORT = "RFI", ITEM_MOD_NATURE_RESISTANCE_SHORT = "RNA", ITEM_MOD_FROST_RESISTANCE_SHORT = "RFR",
  ITEM_MOD_SHADOW_RESISTANCE_SHORT = "RSH", ITEM_MOD_ARCANE_RESISTANCE_SHORT = "RAR", ITEM_MOD_AXES_SHORT = "WAXE",
  ITEM_MOD_TWOHANDED_AXES_SHORT = "WAXE2", ITEM_MOD_SWORDS_SHORT = "WSWD", ITEM_MOD_TWOHANDED_SWORDS_SHORT = "WSWD2",
  ITEM_MOD_MACES_SHORT = "WMACE", ITEM_MOD_TWOHANDED_MACES_SHORT = "WMACE2", ITEM_MOD_DAGGERS_SHORT = "WDAG",
  ITEM_MOD_FIST_WEAPONS_SHORT = "WFIST", ITEM_MOD_POLEARMS_SHORT = "WPOLE", ITEM_MOD_STAVES_SHORT = "WSTAFF",
  ITEM_MOD_BOWS_SHORT = "WBOW", ITEM_MOD_GUNS_SHORT = "WGUN", ITEM_MOD_CROSSBOWS_SHORT = "WXBOW",
  ITEM_MOD_THROWN_SHORT = "WTHR", ITEM_MOD_WANDS_SHORT = "WWAND", ITEM_MOD_UNARMED_SHORT = "WUNARM",
  ITEM_MOD_FISHING_SHORT = "FISH", ITEM_MOD_MINING_SHORT = "MINE", ITEM_MOD_HERBALISM_SHORT = "HERB",
  ITEM_MOD_SKINNING_SHORT = "SKIN",
}
local STAT_CODES, STAT_LONG = ns.STAT_CODES, {}
for k, v in pairs(STAT_CODES) do STAT_LONG[v] = k end
ns.STAT_LONG = STAT_LONG

local function hasLong(s)
  for k in pairs(s) do
    if STAT_CODES[k] then return true end
  end
  return false
end

-- stats -> short codes; a key without a code is kept. If both forms of one stat are there the long one
-- wins (it is what the game said; the app reads it the same way).
function ns.shortStats(s)
  local out = {}
  for k, v in pairs(s) do
    if not STAT_CODES[k] then out[k] = v end
  end
  for k, v in pairs(s) do
    local c = STAT_CODES[k]
    if c then out[c] = v end
  end
  return out
end

-- one stat of a cached entry, under the game's key, whichever form the entry was saved in
function ns.itemStatValue(e, key)
  local s = type(e) == "table" and e.s
  if type(s) ~= "table" then return nil end
  if s[key] ~= nil then return s[key] end
  local c = STAT_CODES[key]
  if c then return s[c] end
  return nil
end

-- a cached entry's stats under the game's keys (a new table)
function ns.itemStatsLong(e)
  local s = type(e) == "table" and e.s
  local out = {}
  if type(s) ~= "table" then return out end
  for k, v in pairs(s) do
    local long = STAT_LONG[k]
    if long == nil then out[k] = v elseif s[long] == nil then out[long] = v end
  end
  return out
end

local function statsDB()
  if not GoldIntelDB then return nil end
  GoldIntelDB.itemStats = GoldIntelDB.itemStats or {}
  return GoldIntelDB.itemStats
end

local function fields(s)
  local f = {}
  for v in (s .. ":"):gmatch("([^:]*):") do f[#f + 1] = v end
  return f
end

-- "<itemID>:<suffix>:<bonus ids>", itemID  (nil for something that isn't an item link)
function ns.itemStatKey(link)
  if type(link) ~= "string" then return nil end
  local s = link:match("item:([%-%d:]+)")
  if not s then return nil end
  local f = fields(s)
  local id = tonumber(f[1])
  if not id or id <= 0 then return nil end
  local suffix, unique = tonumber(f[7] or ""), tonumber(f[8] or "")
  local sfx = ""
  if suffix and suffix ~= 0 then
    sfx = tostring(suffix)
    if suffix < 0 and unique and unique ~= 0 then sfx = sfx .. "." .. tostring(unique) end
  end
  local bonus = {}
  local n = tonumber(f[13] or "")
  if n and n > 0 then
    for i = 14, 13 + n do
      local b = tonumber(f[i] or "")
      if b and b ~= 0 then bonus[#bonus + 1] = b end
    end
    table.sort(bonus)
  end
  return id .. ":" .. sfx .. ":" .. table.concat(bonus, "."), id
end

local function instantClass(id)
  local fn = (C_Item and C_Item.GetItemInfoInstant) or GetItemInfoInstant
  if type(fn) ~= "function" then return nil end
  local ok, _, _, _, _, _, cls = pcall(fn, id)
  if ok and type(cls) == "number" and plain(cls) then return cls end
  return nil
end

local statQ, statQueued, statTries, statLater = {}, {}, {}, {}
local qHead, qTail, laterTimer = 1, 0, nil
local seenRaw, seenCount = {}, 0
local statsFrame = CreateFrame("Frame")
statsFrame:Hide()
ns.itemStats = { read = 0, gaveUp = 0, queued = 0 }

local function push(key)
  qTail = qTail + 1
  statQ[qTail] = key
  statsFrame:Show()
end

-- note one link (or item string). Cheap: it dedups and queues; the reading happens later, per frame.
function ns.noteItemLink(raw)
  if type(raw) ~= "string" or raw == "" or not plain(raw) or seenRaw[raw] then return end
  if seenCount > 50000 then wipe(seenRaw); seenCount = 0 end
  seenRaw[raw] = true
  seenCount = seenCount + 1
  local key, id = ns.itemStatKey(raw)
  if not key or statQueued[key] then return end
  local db = statsDB()
  if not db then return end
  local e = db[key]
  local now = ns.now()
  if e then
    e.u = now
    if type(e.s) == "table" and hasLong(e.s) then e.s = ns.shortStats(e.s) end     -- format 3, as it's seen
    if now - (e.t or 0) < STATS_REREAD_S then return end
  end
  local cls = instantClass(id)
  if cls ~= nil and cls ~= 2 and cls ~= 4 then return end    -- weapons and armour only
  statQueued[key] = raw
  ns.itemStats.queued = ns.itemStats.queued + 1
  push(key)
end

-- weapon damage / speed and armour from the tooltip data API, only where the client has it (no frames)
local function tooltipBits(link, wantDmg, wantArmor)
  local api = C_TooltipInfo and C_TooltipInfo.GetHyperlink
  if type(api) ~= "function" then return nil end
  local ok, data = pcall(api, link)
  if not ok or type(data) ~= "table" or type(data.lines) ~= "table" then return nil end
  local out = {}
  local armorPat
  if wantArmor and type(ARMOR_TEMPLATE) == "string" and ARMOR_TEMPLATE:find("%%s") then
    armorPat = "^" .. ARMOR_TEMPLATE:gsub("([%(%)%.%+%-%*%?%[%]%^%$])", "%%%1"):gsub("%%s", "(%%d+)") .. "$"
  end
  for _, ln in ipairs(data.lines) do
    local left, right = ln.leftText, ln.rightText
    if type(left) == "string" and plain(left) then
      if wantDmg and not out.dmin then
        local lo, hi = left:match("^(%d+)%s*%-%s*(%d+)%s")
        if lo then
          out.dmin, out.dmax = tonumber(lo), tonumber(hi)
          if type(right) == "string" and plain(right) then
            local sp = right:match("(%d+[%.,]%d+)")
            if sp then out.speed = tonumber((sp:gsub(",", "."))) end
          end
        end
      end
      if armorPat and not out.armor then
        local a = left:match(armorPat)
        if a then out.armor = tonumber(a) end
      end
    end
  end
  return out
end

-- -> "ok" | "retry" (item data not loaded yet) | "skip" (not gear / no API)
local function readOne(key, raw)
  local statsFn = (C_Item and C_Item.GetItemStats) or GetItemStats
  local infoFn = (C_Item and C_Item.GetItemInfo) or GetItemInfo
  if type(statsFn) ~= "function" or type(infoFn) ~= "function" then return "skip" end
  local ok, name, link, q, ilvl, req, _, _, _, equipLoc, _, _, cls, sub = pcall(infoFn, raw)
  if not ok or type(name) ~= "string" or not plain(name) then return "retry" end
  if cls ~= 2 and cls ~= 4 then return "skip" end
  if type(link) ~= "string" or not plain(link) then link = raw end
  local okS, st = pcall(statsFn, link)
  if not okS then return "skip" end
  if type(st) ~= "table" then return "retry" end
  local s = {}
  for k, v in pairs(st) do
    if type(k) == "string" and type(v) == "number" and plain(v) and v ~= 0 then s[k] = v end
  end
  local e = { t = ns.now(), s = s, c = cls, sc = plain(sub) and sub or nil, q = plain(q) and q or nil,
              r = plain(req) and req or nil, l = plain(ilvl) and ilvl or nil }
  e.u = e.t
  if type(equipLoc) == "string" and equipLoc ~= "" and plain(equipLoc) then e.e = equipLoc end
  if s.RESISTANCE0_NAME then e.a = s.RESISTANCE0_NAME end
  e.s = ns.shortStats(s)                                  -- export format 3
  local tip = tooltipBits(link, cls == 2, cls == 4 and not e.a)
  if tip then
    if tip.dmin then e.d = { tip.dmin, tip.dmax } end
    if tip.speed then e.sp = tip.speed end
    if tip.armor and not e.a then e.a = tip.armor end
  end
  statsDB()[key] = e
  ns.itemStats.read = ns.itemStats.read + 1
  return "ok"
end

-- the variant keys your characters wear (account-wide): never evicted by the cap
local function wornKeys()
  local out = {}
  for _, c in pairs(GoldIntelDB and type(GoldIntelDB.characters) == "table" and GoldIntelDB.characters or {}) do
    local items = type(c) == "table" and type(c.gear) == "table" and c.gear.items
    for _, it in ipairs(type(items) == "table" and items or {}) do
      local k = type(it) == "table" and ns.itemStatKey(it.link)
      if k then out[k] = true end
    end
  end
  return out
end

-- Drop what has no use left, then keep at most ns.itemStatsCap (see the top of this section).
-- -> entries removed. One pass over the cache; the sort only when it is over the cap.
function ns.pruneItemStats()
  local db = statsDB()
  if not db then return 0 end
  local ack = ns.ackTime and ns.ackTime() or nil
  local now = ns.now()
  local n, removed = 0, 0
  for k, e in pairs(db) do
    local t = type(e) == "table" and tonumber(e.t) or nil
    if ack and t and t <= ack and now - t > STATS_REREAD_S then
      db[k] = nil                                         -- clearing a field while traversing is allowed
      removed = removed + 1
    else
      n = n + 1
    end
  end
  ns.itemStats.aged = (ns.itemStats.aged or 0) + removed
  local cap = ns.itemStatsCap
  if n <= cap then return removed end
  local worn, list = wornKeys(), {}
  for k, e in pairs(db) do
    if not worn[k] then
      local t = type(e) == "table" and tonumber(e.t) or nil
      -- { key, imported (0: not yet, 1: in the app), last seen }: evicted from the end of the sorted list
      list[#list + 1] = { k, (ack and t and t <= ack) and 1 or 0, type(e) == "table" and tonumber(e.u or e.t) or 0 }
    end
  end
  table.sort(list, function(a, b)
    if a[2] ~= b[2] then return a[2] < b[2] end
    if a[3] ~= b[3] then return a[3] > b[3] end
    return tostring(a[1]) < tostring(b[1])
  end)
  -- down to 95 % of the cap, so the sort runs once per ~1,000 new readings, not after every read burst
  local over = math.min(n - (cap - math.floor(cap / 20)), #list)
  for i = #list - over + 1, #list do db[list[i][1]] = nil end
  return removed + over
end

-- ── stubs: may entries the app has be cut down, and are the ones already cut still safe? ─────────
-- -> ack time, database id when stubbing is allowed right now; nil otherwise
local function stubAck()
  if ns.readOnly or not GoldIntelDB then return nil end
  local info = ns.ackInfo and ns.ackInfo(GoldIntelDB)
  local ack = ns.ackTime and ns.ackTime() or nil
  if not info or not ack or (info.rs and info.rs ~= 0) then return nil end
  if type(info.db) ~= "string" or info.db == "" then return nil end
  return ack, info.db
end

-- At load: stubs are kept only while the ack comes from the database they were made under, covers at
-- least the time they were made at, and doesn't ask for a resend. Otherwise they all go (re-read on the
-- next sighting). -> stubs deleted
function ns.verifyItemStubs()
  local db = statsDB()
  local acc = GoldIntelDB and GoldIntelDB.account
  if not db or type(acc) ~= "table" or ns.readOnly or acc.statsDb == nil then return 0 end
  local ack, id = stubAck()
  if ack and id == acc.statsDb and ack >= (tonumber(acc.statsT) or 0) then return 0 end
  local n = 0
  for k, e in pairs(db) do
    if type(e) == "table" and e.s == nil then db[k] = nil; n = n + 1 end
  end
  acc.statsDb, acc.statsT = nil, nil
  ns.itemStats.unstubbed = (ns.itemStats.unstubbed or 0) + n
  return n
end

-- ── format 3: convert entries saved with the game's long keys, and stub what the app has, a few
-- hundred per frame ──────────────────────────────────────────────────────────────────────────────
-- Walks the cache with next() from a saved key. Changing an entry's own `s` doesn't disturb the walk;
-- if the cache itself changed so that the key is no longer valid (an entry pruned, the table grown),
-- the walk starts over (bounded): an entry it misses is converted when it is next seen or next session.
local conv = { key = nil, active = false, done = 0, restarts = 0, complete = false, stubbed = 0 }
ns.itemStatsConv = conv
local convFrame = CreateFrame("Frame")
convFrame:Hide()

function ns.convertItemStatsStep(n)
  local db = GoldIntelDB and GoldIntelDB.itemStats
  if type(db) ~= "table" or ns.readOnly then
    conv.active = false
    convFrame:Hide()
    return 0
  end
  local visited, changed, key = 0, 0, conv.key
  if key == nil then                                   -- a walk starts: what may be stubbed during it
    conv.ack, conv.db = stubAck()
    conv.worn = conv.ack and wornKeys() or nil
  end
  local ack, worn = conv.ack, conv.worn
  while visited < (n or CONVERT_PER_FRAME) do
    local ok, k, e = pcall(next, db, key)
    if not ok then
      conv.restarts = conv.restarts + 1
      if conv.restarts > 3 then conv.active = false; convFrame:Hide(); break end
      key = nil
    elseif k == nil then
      conv.key, conv.active, conv.complete = nil, false, true
      convFrame:Hide()
      return changed
    else
      key = k
      visited = visited + 1
      if type(e) == "table" and e.s ~= nil then
        local t = tonumber(e.t)
        if ack and t and t <= ack and not worn[k] then
          -- the app has it: a stub (an existing key gets a new value, which a next() walk allows)
          db[k] = { t = t, u = tonumber(e.u) or t }
          local acc = GoldIntelDB.account
          if type(acc) == "table" and (acc.statsDb ~= conv.db or (tonumber(acc.statsT) or 0) < ack) then
            acc.statsDb, acc.statsT = conv.db, ack
          end
          changed = changed + 1
          conv.stubbed = conv.stubbed + 1
        elseif type(e.s) == "table" and hasLong(e.s) then
          e.s = ns.shortStats(e.s)
          changed = changed + 1
          conv.done = conv.done + 1
        end
      end
    end
  end
  conv.key = key
  return changed
end

function ns.startItemStatsConversion()
  if conv.active or conv.complete or ns.readOnly then return end
  conv.active = true
  convFrame:Show()
end

convFrame:SetScript("OnUpdate", function() pcall(ns.convertItemStatsStep, CONVERT_PER_FRAME) end)
ns.listen("LOGIN", function()
  if C_Timer and C_Timer.After then C_Timer.After(CONVERT_DELAY_S, ns.startItemStatsConversion) end
end)

local function retryLater()
  laterTimer = nil
  local later = statLater
  statLater = {}
  for _, key in ipairs(later) do push(key) end
end

function ns.itemStatsStep(n)
  local done = 0
  while done < (n or STATS_PER_FRAME) and qHead <= qTail do
    local key = statQ[qHead]
    statQ[qHead] = nil
    qHead = qHead + 1
    local raw = statQueued[key]
    if raw then
      local ok, res = pcall(readOne, key, raw)
      if ok and res == "retry" then
        statTries[key] = (statTries[key] or 0) + 1
        if statTries[key] < STATS_TRIES then
          statLater[#statLater + 1] = key
        else
          statQueued[key], statTries[key] = nil, nil
          ns.itemStats.gaveUp = ns.itemStats.gaveUp + 1
        end
      else
        statQueued[key], statTries[key] = nil, nil
      end
    end
    done = done + 1
  end
  if qHead > qTail then
    statQ, qHead, qTail = {}, 1, 0
    statsFrame:Hide()
    if #statLater > 0 and not laterTimer then laterTimer = C_Timer.NewTimer(STATS_RETRY_S, retryLater) end
    if #statLater == 0 and not laterTimer then pcall(ns.pruneItemStats) end
  end
  return done
end

function ns.itemStatsPending() return (qTail - qHead + 1) + #statLater end

statsFrame:SetScript("OnUpdate", function() pcall(ns.itemStatsStep, STATS_PER_FRAME) end)

-- what you wear goes into the cache too (its stats are also kept per slot above)
local baseCollect = ns.collectGear
function ns.collectGear()
  local g = baseCollect()
  if g and g.items then
    for _, it in ipairs(g.items) do pcall(ns.noteItemLink, it.link) end
  end
  return g
end

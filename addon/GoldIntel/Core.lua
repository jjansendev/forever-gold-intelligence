-- Gold Intel: core namespace, saved data, events, safe-call helpers.
-- Target: WoW: Forever 1.60.1 (TOC 16001). Lua 5.1. No network. Every Auction House request (search,
-- scan, sniper round, post, cancel, buy) and every vendor sale or mail it sends happens on your own
-- press, one per press (Press.lua); nothing runs on a timer.
local ADDON, ns = ...
ns.ADDON = ADDON          -- the addon's folder name as WoW loaded it (GB-087: never assume "GoldIntel")
ns.VERSION = "0.28.0"
-- SavedVariables export schema (the app's importer reads 1, 2 and 3):
--   2: mail records carry k (occurrence in one mailbox pass), owned-auction lines a unit price, and
--      scans stay until the app acknowledged them.
--   3: itemStats entries keep their stats under short codes (Gear.lua ns.STAT_CODES: "INT", "ARM", ...;
--      a key without a code as the game gave it); entries an older version saved are converted over
--      time, so both forms can be in one file. An entry the app acknowledged may be a stub { t, u }
--      with no stats (Gear.lua; only under an ack that names the app's database). Everything else as 2. (An app that reads only 1-2 says
--      "update the app"; an older addon opens a format-3 save read-only, GB-146.)
ns.EXPORT_SCHEMA = 3

local frame = CreateFrame("Frame")
ns.frame = frame
local handlers = {}

-- ── helpers ────────────────────────────────────────────────────────────────
function ns.now()
  -- Server time (seconds) is comparable across characters; companion converts to ms.
  if GetServerTime then return GetServerTime() end
  return time()
end

-- Midnight-style "secret" values (active in Forever) must never be stored or compared.
function ns.isSecret(v)
  if issecretvalue then
    local ok, res = pcall(issecretvalue, v)
    return ok and res and true or false
  end
  return false
end

-- Call fn safely; returns ok, results... Unsupported/erroring APIs never break the addon.
function ns.safe(fn, ...)
  if type(fn) ~= "function" then return false end
  return pcall(fn, ...)
end

function ns.keyEntropy()
  local src = tostring(UnitGUID and UnitGUID("player") or "") .. ":" ..
              tostring(debugprofilestop and debugprofilestop() or 0) .. ":" .. tostring(math.random(0, 0x7fffffff))
  local h = 5381
  for i = 1, #src do h = (h * 33 + string.byte(src, i)) % 2147483647 end
  return h
end

-- A palette colour (Style.lua ui.C: "gold", "good", "bad", "warn", "muted", "info"...) as a chat colour
-- code, for every file's chat lines, also the files loaded before Style.lua. Before the palette exists
-- (a line printed while the addon is still loading) it is plain white.
function ns.col(name)
  local u = ns.ui
  return (u and u.C[name]) and u.hex(u.C[name]) or "|cffffffff"
end

function ns.print(msg)
  DEFAULT_CHAT_FRAME:AddMessage(ns.col("gold") .. "Gold Intel|r: " .. tostring(msg))
end

function ns.on(event, fn)
  if not handlers[event] then
    handlers[event] = {}
    -- an event this client doesn't have raises in RegisterEvent: recorded, never an addon load error (GI-104)
    local ok, err = pcall(frame.RegisterEvent, frame, event)
    if not ok then ns.logError("RegisterEvent " .. tostring(event), err) end
  end
  table.insert(handlers[event], fn)
end

frame:SetScript("OnEvent", function(_, event, ...)
  local list = handlers[event]
  if not list then return end
  for i = 1, #list do
    local ok, err = pcall(list[i], event, ...)
    if not ok then ns.logError(event, err) end
  end
  -- read-only mode (GB-146): WoW writes the SavedVariables right after PLAYER_LOGOUT, so put the newer
  -- version's data back, untouched, after every handler ran on this session's working copy
  if event == "PLAYER_LOGOUT" and ns.readOnly then
    GoldIntelDB, GoldIntelCharDB = ns.frozenDB, ns.frozenCharDB
  end
end)

function ns.logError(where, err)
  local db = GoldIntelDB
  if type(db) ~= "table" then return end
  if type(db.errors) ~= "table" then db.errors = {} end
  table.insert(db.errors, { t = ns.now(), where = tostring(where), err = tostring(err) })
  while #db.errors > 50 do table.remove(db.errors, 1) end
  -- never silent (2026-11-29: the Cart page failed with no sign): say it once per session per place
  ns.errorsSaid = ns.errorsSaid or {}
  local msg = tostring(err):gsub("^.-AddOns[/\\]GoldIntel[/\\]", "")
  if not ns.errorsSaid[msg] and ns.print then      -- one line per distinct error, wherever it came from
    ns.errorsSaid[msg] = true
    ns.print(ns.col("bad") .. "Error (" .. tostring(where) .. "):|r " .. msg:sub(1, 200) .. "  /gi errors lists them; a screenshot helps.")
  end
end

-- Listeners for internal messages (UI refresh etc.)
local listeners = {}
function ns.listen(msg, fn) listeners[msg] = listeners[msg] or {}; table.insert(listeners[msg], fn) end
function ns.emit(msg, ...)
  for _, fn in ipairs(listeners[msg] or {}) do
    local ok, err = pcall(fn, ...)
    if not ok then ns.logError(msg, err) end
  end
end

-- Collapse bursts of calls into one, `delay` seconds after the first (e.g. a window refresh when a
-- scan or the sniper sends dozens of updates a second).
-- Timing for /gi perf: how long each window refresh and sniper page takes (ms; last and worst).
ns.perf = {}
function ns.timed(name, fn)
  return function(...)
    local clock = debugprofilestop
    if not clock then return fn(...) end
    local t0 = clock()
    local a, b, c = fn(...)
    local ms = clock() - t0
    local p = ns.perf[name] or { n = 0, total = 0, worst = 0 }
    p.n, p.total, p.last, p.worst = p.n + 1, p.total + ms, ms, math.max(p.worst, ms)
    ns.perf[name] = p
    return a, b, c
  end
end

function ns.coalesce(fn, delay)
  local pending = false
  return function()
    if pending then return end
    pending = true
    C_Timer.After(delay or 0.15, function() pending = false; fn() end)
  end
end

-- ── saved data ─────────────────────────────────────────────────────────────
-- A plain copy of saved data (tables, strings, numbers, booleans; SavedVariables hold no cycles)
function ns.deepCopy(v, seen)
  if type(v) ~= "table" then return v end
  seen = seen or {}
  if seen[v] then return seen[v] end
  local out = {}
  seen[v] = out
  for k, x in pairs(v) do out[ns.deepCopy(k, seen)] = ns.deepCopy(x, seen) end
  return out
end

local REGIONS = { [1] = "us", [2] = "kr", [3] = "eu", [4] = "tw", [5] = "cn" }

function ns.charKey()
  local guid = UnitGUID("player")
  if guid and not ns.isSecret(guid) then return guid end
  return (UnitName("player") or "unknown")
end

function ns.char()
  return GoldIntelDB.characters[ns.charKey()]
end

-- Character identity in what the app sends (GB-031): the app may name a character "Name Surname"
-- (the game's name plus its suffix) or "Name-Realm"; character names hold neither a space nor a
-- hyphen. Same rule as TabAuctions' TA.isMine: the GUID when the app sent one, else the bare name.
function ns.bareCharName(n)
  if type(n) ~= "string" or n == "" or ns.isSecret(n) then return nil end
  return string.lower(n:match("^[^%-%s]+") or n)
end

-- the name to type into the mail recipient box: without the surname, keeping a "-Realm"
function ns.mailName(n)
  if type(n) ~= "string" then return n end
  return n:match("^(%S+)") or n
end

-- is (name, guid) this character? guid wins when both sides have one
function ns.isMyCharacter(name, guid)
  local key = ns.charKey and ns.charKey()
  if type(guid) == "string" and guid ~= "" and type(key) == "string" and key:find("^Player%-") then return guid == key end
  local okN, un = pcall(UnitName, "player")
  local me = ns.bareCharName(okN and un or nil)
  return me ~= nil and ns.bareCharName(name) == me
end

-- A field of the saved data with the wrong type (a damaged file, a hand edit: GB-148 S5) never breaks
-- the load: it is replaced with an empty table and its old value kept under GoldIntelDB.damaged
-- (short scalars as they are), so nothing is silently lost and the app's importer can still see it.
local function keepDamaged(db, path, v)
  if type(db.damaged) ~= "table" then db.damaged = {} end
  if type(v) == "string" and #v > 200 then v = v:sub(1, 200) end
  if type(v) ~= "function" and type(v) ~= "userdata" and type(v) ~= "thread" then db.damaged[path] = v end
  ns.svRepaired = (ns.svRepaired or 0) + 1
end
function ns.tableField(db, owner, key, path, default)
  local v = owner[key]
  if type(v) == "table" then return v end
  if v ~= nil then keepDamaged(db, path or key, v) end
  owner[key] = default or {}
  return owner[key]
end

ns.on("ADDON_LOADED", function(_, name)
  if name ~= ADDON then return end
  if type(GoldIntelDB) ~= "table" then
    local old = GoldIntelDB
    GoldIntelDB = {}
    if old ~= nil then keepDamaged(GoldIntelDB, "root", old) end
  end
  local db = GoldIntelDB
  local T = function(key, default) return ns.tableField(db, db, key, key, default) end
  if db.damaged ~= nil and type(db.damaged) ~= "table" then db.damaged = nil end
  if db.errors ~= nil and type(db.errors) ~= "table" then keepDamaged(db, "errors", db.errors); db.errors = nil end
  if type(db.schema) == "number" and db.schema > ns.EXPORT_SCHEMA then
    -- written by a newer Gold Intel (GB-146): this older version does not understand that format, so it
    -- never re-labels it as its own nor rewrites its structures. Read-only mode: the addon works on a
    -- copy for this session, and the newer data (schema stamp included) is what WoW saves at logout.
    ns.readOnly = db.schema
    ns.frozenDB, ns.frozenCharDB = db, GoldIntelCharDB
    db = ns.deepCopy(db)
    GoldIntelDB = db
    if type(GoldIntelCharDB) == "table" then GoldIntelCharDB = ns.deepCopy(GoldIntelCharDB) end
    ns.schemaNote = "Your saved data was written by a newer Gold Intel (format " .. db.schema .. "). " ..
      "This older version only reads it: nothing from this session is saved, so the newer data stays intact. Update the addon."
  else
    -- never downgrade the stamp: max(own, stored)
    db.schema = ns.EXPORT_SCHEMA
  end
  db.addonVersion = ns.VERSION
  T("characters")
  T("items")                         -- item catalogue (name/quality/sellPrice) seen by this account
  T("vendors")                       -- npcID -> { name, zone, t, items = { [itemID] = {price, qty, limited} } }
  T("scans")                         -- AH scans (compact entry strings)
  T("sessions")                      -- farming sessions
  T("diagnostics")
  T("settings", {})
  -- other account-wide tables the modules read with `or {}` / `if db.x then`: a scalar there is damage
  for _, k in ipairs({ "durations", "cartBought", "cartAdd", "cartGone", "positions", "deposits", "errors", "tabReq", "atr" }) do
    if db[k] ~= nil then T(k) end
  end
  -- the lists' elements too (TAB-GAMEB-006): an entry that isn't a table (or a scan / session without its
  -- time, a cart add without its key) is moved to GoldIntelDB.damaged, so Home, Farm, Trackers and the
  -- login cart reconcile keep working; the good entries stay, in order
  local function cleanList(key, ok)
    local list = db[key]
    if type(list) ~= "table" then return end
    local idx, bad = {}, false
    for k, v in pairs(list) do
      if type(k) == "number" then
        idx[#idx + 1] = k
        if not ok(v) then bad = true end
      end
    end
    if not bad then return end
    table.sort(idx)
    local out = {}
    for _, k in ipairs(idx) do
      local v = list[k]
      if ok(v) then out[#out + 1] = v else keepDamaged(db, key .. "[" .. k .. "]", v) end
    end
    for _, k in ipairs(idx) do list[k] = nil end
    for i, v in ipairs(out) do list[i] = v end
  end
  cleanList("scans", function(v) return type(v) == "table" and type(v.t) == "number" end)
  cleanList("sessions", function(v) return type(v) == "table" and type(v.startT) == "number" end)
  cleanList("cartAdd", function(v) return type(v) == "table" and type(v.k) == "string" end)
  cleanList("tabReq", function(v) return type(v) == "table" end)
  if db.savedAt ~= nil and type(db.savedAt) ~= "number" then keepDamaged(db, "savedAt", db.savedAt); db.savedAt = nil end
  -- scans are no longer dropped by count (keepScans, from older versions, is not used): a scan stays
  -- until the app imported it, within a size limit (Scanner.lua ns.storeScan)
  db.settings.keepScans = nil
  -- never read by any version (GB-164): dropped from older saves
  db.settings.sessionAutoStop, db.settings.autoRescan = nil, nil
  if db.settings.promptSave == nil then db.settings.promptSave = true end
  if db.settings.farmAutoStart == nil then db.settings.farmAutoStart = false end   -- SPEC-3: never auto-start a session unless asked
  -- autoScan now only reminds you that a full scan is available (you press to scan): off by default,
  -- and switched off once for saves from before the one-press rule
  if db.settings.pressRule ~= 1 then db.settings.autoScan, db.settings.pressRule = false, 1 end
  T("account")                       -- account-wide state, e.g. lastReplicateT
  -- identifies this WoW account's saved data, so the app's "imported" note never prunes another account's
  -- The random part was always 0 on this client (math.random unseeded there, GI-067/C-15): mix in the
  -- character's GUID and the high-resolution timer, so two accounts made in the same second differ.
  if type(db.accountKey) == "number" then db.accountKey = tostring(db.accountKey) end
  if db.accountKey ~= nil and (type(db.accountKey) ~= "string" or db.accountKey == "") then
    keepDamaged(db, "accountKey", db.accountKey); db.accountKey = nil
  end
  if not db.accountKey then db.accountKey = string.format("%x-%x", ns.now(), ns.keyEntropy()) end
  if type(GoldIntelCharDB) ~= "table" then
    if GoldIntelCharDB ~= nil then keepDamaged(db, "charDB", GoldIntelCharDB) end
    GoldIntelCharDB = {}
  end
  local version, build = GetBuildInfo()
  db.clientBuild = tostring(version) .. "." .. tostring(build)
end)

ns.on("PLAYER_LOGIN", function()
  local db = GoldIntelDB
  local key = ns.charKey()
  local c = ns.tableField(db, db.characters, key, "characters." .. tostring(key))
  for _, k in ipairs({ "moneyLog", "professions", "recipes", "inventory" }) do
    ns.tableField(db, c, k, "characters." .. tostring(key) .. "." .. k)
  end
  local name, surname = UnitName("player")
  local _, classFile = UnitClass("player")
  local _, raceFile = UnitRace("player")
  local faction = UnitFactionGroup("player")
  local regionId = GetCurrentRegion and GetCurrentRegion() or nil
  c.info = {
    name = name, nameSuffix = surname, guid = key, class = classFile, race = raceFile,
    level = UnitLevel("player"), faction = faction and string.lower(faction) or nil,
    region = REGIONS[regionId or 0], realm = GetRealmName and GetRealmName() or nil, t = ns.now(),
  }
  if ns.svRepaired and not ns.svRepairedSaid then
    ns.svRepairedSaid = true
    ns.print(ns.svRepaired .. " damaged field(s) in Gold Intel's saved data were reset (the old values are kept "
      .. "in GoldIntelDB.damaged).")
  end
  ns.emit("LOGIN")
end)

-- WoW writes SavedVariables right after PLAYER_LOGOUT (logout, exit or reload): stamp the save so the
-- app can say "imported everything up to here" and the addon can drop what the app already has.
-- First keep what is only in memory (GB-033): searches made at the AH (stored on AH close, which a
-- /reload or logout at the AH may never fire).
ns.on("PLAYER_LOGOUT", function()
  if ns.ah and ns.ah.flushSearches then
    local ok, err = pcall(ns.ah.flushSearches)
    if not ok then ns.logError("logout searches", err) end
  end
  GoldIntelDB.savedAt = ns.now()
end)

-- ── slash command ──────────────────────────────────────────────────────────
SLASH_GOLDINTEL1 = "/gi"
SLASH_GOLDINTEL2 = "/goldintel"
SlashCmdList.GOLDINTEL = function(msg)
  msg = msg or ""
  local cmd, rest = msg:match("^(%S*)%s*(.-)$")
  if string.lower(cmd or "") == "recipe" then return ns.debugRecipe(rest) end
  if string.lower(cmd or "") == "price" then return ns.debugPrice(rest) end
  if string.lower(cmd or "") == "demand" then return ns.printDemand() end
  msg = string.lower(msg)
  if msg == "diag" then
    ns.runDiagnostics(true)
  elseif msg == "start" then
    ns.startSession()
  elseif msg == "stop" then
    ns.stopSession()
  elseif msg == "save" then
    ns.saveNow()
  else
    ns.toggleUI()
  end
end

-- /gi demand: the app's demand jumps at the house you're at (open AH, else your faction's), best first
function ns.printDemand(limit)
  local D = ns.data
  if not D.ok() then return ns.print("No data from the app yet: let the app run, then Save now (/reload).") end
  local kind = D.currentKind()
  local house = kind:sub(1, 1):upper() .. kind:sub(2)
  local rows, total, sec = D.demandRows(kind)
  if not sec then return ns.print("The app hasn't written demand signals yet: update the app, then Save now.") end
  if #rows == 0 then return ns.print("No demand jumps at the " .. house .. " house in the app's last data.") end
  ns.print(string.format("Demand rising at the %s house (%d item%s; estimates: they include some cancellations and relists):",
    house, total, total == 1 and "" or "s"))
  for i = 1, math.min(limit or 8, #rows) do
    local r = rows[i]
    if type(r) == "table" and type(r.id) == "number" and type(r.r) == "number" and type(r.b) == "number" then
      -- the app's name with no escape codes (|), else the game's
      local name = type(r.n) == "string" and r.n ~= "" and (r.n:gsub("|c%x%x%x%x%x%x%x%x", ""):gsub("|r", ""):gsub("|", "")) or ns.itemName(r.id)
      ns.print(string.format("  %s: %s", tostring(name), D.demandText(r)))
    end
  end
  if total > (limit or 8) then ns.print("  ... the app's Signals page has the rest.") end
end

-- ── one-click save ─────────────────────────────────────────────────────────
-- WoW writes SavedVariables only on reload/logout/exit, so "save" means a UI reload.
-- The popup is shown only after a finished scan or farming session, and only reloads
-- when the player clicks the button (never automatically).
function ns.saveNow()
  if C_UI and C_UI.Reload then C_UI.Reload() else ReloadUI() end
end

-- Esc closes our windows without touching Blizzard's shared UI tables (UISpecialFrames,
-- StaticPopupDialogs). Writing to those taints Blizzard's Escape handling, and the game then
-- blames GoldIntel for "an action only available to the Blizzard UI".
function ns.closeOnEscape(f, onEscape)
  if InCombatLockdown() then                  -- keyboard settings can't change in combat; do it afterwards
    local w = CreateFrame("Frame")
    w:RegisterEvent("PLAYER_REGEN_ENABLED")
    w:SetScript("OnEvent", function(self) self:UnregisterAllEvents(); ns.closeOnEscape(f, onEscape) end)
    return
  end
  f:EnableKeyboard(true)
  f:SetPropagateKeyboardInput(true)
  f:SetScript("OnKeyDown", function(self, key)
    if key == "ESCAPE" and not InCombatLockdown() then
      self:SetPropagateKeyboardInput(false)   -- keep this Esc from also opening the game menu
      if onEscape then onEscape(self) else self:Hide() end
    end
  end)
  f:HookScript("OnHide", function(self)
    if not InCombatLockdown() then self:SetPropagateKeyboardInput(true) end
  end)
end

-- Our own small "Save now?" window (Blizzard's StaticPopup system is shared, secure UI).
local prompt
local function savePrompt()
  if prompt then return prompt end
  local ui = ns.ui
  local f = ui.window("GoldIntelSavePrompt", UIParent, 380, 128, "Gold Intel", { movable = true, strata = "DIALOG",
    win = { label = "Save prompt", minW = 300, minH = 120, maxW = 720, maxH = 320 } })
  f:SetPoint("TOP", 0, -160)
  f.text = ui.text(f.body, "normal", ui.C.text, "CENTER")
  f.text:SetPoint("TOPLEFT", 0, -2)
  f.text:SetPoint("TOPRIGHT", 0, -2)
  f.note = ui.text(f.body, "tiny", ui.C.muted, "CENTER")
  f.note:SetPoint("TOPLEFT", 0, -26)
  f.note:SetPoint("TOPRIGHT", 0, -26)
  f.note:SetText("Your UI reloads for a moment. You also get the app's newest prices.")
  local yes = ui.saveButton(f.body, "Save now", 130, 26)
  yes:SetPoint("BOTTOMRIGHT", f.body, "BOTTOM", -4, 0)
  f.yes = yes
  local later = ui.button(f.body, "Later", 130, 26)
  later:SetPoint("BOTTOMLEFT", f.body, "BOTTOM", 4, 0)
  later:SetScript("OnClick", function() f:Hide() end)
  prompt = f
  return f
end

local function showPrompt(text)
  if InCombatLockdown and InCombatLockdown() then
    ns.print(text .. " Save after combat (or type /reload).")
    return
  end
  local f = savePrompt()
  f.text:SetText(text)
  f:Show()
end

-- After a scan or farming session (can be turned off in Options).
function ns.offerSave(summary)
  if ns.readOnly then return end      -- read-only (newer saved data): nothing would be kept (TAB-GAMEB-003)
  if not GoldIntelDB.settings.promptSave then return end
  showPrompt(summary .. " Save it to Gold Intel now?")
end

-- The "Save now" buttons in our windows: same prompt, whatever the setting. The prompt's button is
-- the secure /reload; the windows themselves stay free of secure buttons so they can open and
-- close in combat.
function ns.askSave()
  if ns.readOnly then
    -- a reload still loads the app's newest prices, but saves nothing from this session (TAB-GAMEB-003)
    showPrompt("Read-only: your saved data is from a newer Gold Intel, so nothing from this session is saved. "
      .. "Update the addon. Reload anyway to load the app's newest prices?")
    return
  end
  local n, what = 0, ""
  if ns.dirtySummary then n, what = ns.dirtySummary() end
  showPrompt(n > 0 and ("New since your last save: " .. what .. ".") or "Save your data for Gold Intel and load the app's newest prices?")
end

-- A yes/no question in our own window (not Blizzard's StaticPopup, for the same reason as above):
-- ns.confirm(text, note, yesLabel, onYes). Nothing happens unless you press the yes button.
local ask
function ns.confirm(text, note, yesLabel, onYes)
  local ui = ns.ui
  if not ask then
    ask = ui.window("GoldIntelConfirm", UIParent, 380, 128, "Gold Intel", { movable = true, strata = "DIALOG",
      win = { label = "Confirm", minW = 300, minH = 120, maxW = 720, maxH = 320 } })
    ask:SetPoint("TOP", 0, -160)
    ask.text = ui.text(ask.body, "normal", ui.C.text, "CENTER")
    ask.text:SetPoint("TOPLEFT", 0, -2)
    ask.text:SetPoint("TOPRIGHT", 0, -2)
    ask.note = ui.text(ask.body, "tiny", ui.C.muted, "CENTER")
    ask.note:SetPoint("TOPLEFT", 0, -40)
    ask.note:SetPoint("TOPRIGHT", 0, -40)
    ask.yes = ui.button(ask.body, "Yes", 130, 26, "primary")
    ask.yes:SetPoint("BOTTOMRIGHT", ask.body, "BOTTOM", -4, 0)
    ask.no = ui.button(ask.body, "Cancel", 130, 26)
    ask.no:SetPoint("BOTTOMLEFT", ask.body, "BOTTOM", 4, 0)
    ask.no:SetScript("OnClick", function() ask:Hide() end)
  end
  ask.text:SetText(type(text) == "string" and text or "")
  ask.note:SetText(type(note) == "string" and note or "")
  if ask.yes.label then ask.yes.label:SetText(type(yesLabel) == "string" and yesLabel or "Yes") end
  ask.yes:SetScript("OnClick", function()
    ask:Hide()
    local ok, err = pcall(onYes)
    if not ok then ns.logError("confirm", err) end
  end)
  ask:Show()
  return ask
end

-- A window holding a secure button can't be shown or hidden during combat: close the prompt as
-- combat starts (this event fires just before the lockdown begins).
ns.on("PLAYER_REGEN_DISABLED", function() if prompt and prompt:IsShown() then prompt:Hide() end end)

-- A newer addon the app has installed: does it need a /reload or a full restart of WoW?
-- WoW reads the list of addon files only at launch (the TOC), but the files themselves on every /reload.
function ns.addonUpdateNote()
  if ns.readOnly then
    -- the window's badge says it as long as it lasts, not one chat line at login (TAB-GAMEB-003)
    return { short = "Read-only: update Gold Intel", long = ns.schemaNote or "Read-only: nothing from this session is saved. Update the addon." }
  end
  local a = GoldIntelData and type(GoldIntelData.addon) == "table" and GoldIntelData.addon or {}
  local meta = (C_AddOns and C_AddOns.GetAddOnMetadata or GetAddOnMetadata)
  -- pcall's first value says whether the second is the version or an error message (GB-155)
  local launched
  if meta then
    local okM, v = pcall(meta, ADDON, "Version")
    if okM then launched = v end
  end
  if a.v and ns.VERSION ~= a.v then
    if a.restart then return { short = "Restart WoW for " .. a.v, long = "Gold Intel " .. a.v .. " is installed and adds new files: quit and restart WoW to load it." } end
    return { short = "/reload for " .. a.v, long = "Gold Intel " .. a.v .. " is installed: type /reload (or press Save now) to load it." }
  end
  -- the files running are newer than the file list WoW read at launch (an update, then only /reload):
  -- files the update added are missing until a restart, whatever the app says (2026-11-29: CartFit.lua)
  if type(launched) == "string" and launched ~= ns.VERSION then
    return { short = "Restart WoW", long = "Gold Intel " .. ns.VERSION .. " was installed after WoW started (" .. launched
      .. " then): quit and restart WoW so its new files load. Until then some features (the cart's Fit to my gold) are missing." }
  end
  if a.restart and type(launched) == "string" and launched ~= a.v then
    return { short = "Restart WoW", long = "Gold Intel " .. a.v .. " adds new files that load only when WoW starts: quit and restart WoW." }
  end
  return nil
end

ns.on("PLAYER_LOGIN", function()
  C_Timer.After(5, function()
    local n = ns.addonUpdateNote()
    if n then ns.print(n.long) end
    if ns.schemaNote and not (n and n.long == ns.schemaNote) then ns.print(ns.schemaNote) end
  end)
end)

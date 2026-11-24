-- Gold Intel: core namespace, saved data, events, safe-call helpers.
-- Target: WoW: Forever 1.60.1 (TOC 16001). Lua 5.1. No network, no automation, records only.
local ADDON, ns = ...
ns.VERSION = "0.3.0"
ns.EXPORT_SCHEMA = 1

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

function ns.print(msg)
  DEFAULT_CHAT_FRAME:AddMessage("|cffd4af37Gold Intel|r: " .. tostring(msg))
end

function ns.on(event, fn)
  if not handlers[event] then
    handlers[event] = {}
    frame:RegisterEvent(event)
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
end)

function ns.logError(where, err)
  local db = GoldIntelDB
  if not db then return end
  db.errors = db.errors or {}
  table.insert(db.errors, { t = ns.now(), where = tostring(where), err = tostring(err) })
  while #db.errors > 50 do table.remove(db.errors, 1) end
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

-- ── saved data ─────────────────────────────────────────────────────────────
local REGIONS = { [1] = "us", [2] = "kr", [3] = "eu", [4] = "tw", [5] = "cn" }

function ns.charKey()
  local guid = UnitGUID("player")
  if guid and not ns.isSecret(guid) then return guid end
  return (UnitName("player") or "unknown")
end

function ns.char()
  return GoldIntelDB.characters[ns.charKey()]
end

ns.on("ADDON_LOADED", function(_, name)
  if name ~= ADDON then return end
  GoldIntelDB = GoldIntelDB or {}
  local db = GoldIntelDB
  db.schema = ns.EXPORT_SCHEMA
  db.addonVersion = ns.VERSION
  db.characters = db.characters or {}
  db.items = db.items or {}          -- item catalogue (name/quality/sellPrice) seen by this account
  db.vendors = db.vendors or {}      -- npcID -> { name, zone, t, items = { [itemID] = {price, qty, limited} } }
  db.scans = db.scans or {}          -- AH scans (compact entry strings)
  db.sessions = db.sessions or {}    -- farming sessions
  db.diagnostics = db.diagnostics or {}
  db.settings = db.settings or { keepScans = 10, scanBatch = 500, sessionAutoStop = false }
  if db.settings.promptSave == nil then db.settings.promptSave = true end
  db.account = db.account or {}      -- account-wide state, e.g. lastReplicateT
  GoldIntelCharDB = GoldIntelCharDB or {}
  local version, build = GetBuildInfo()
  db.clientBuild = tostring(version) .. "." .. tostring(build)
end)

ns.on("PLAYER_LOGIN", function()
  local db = GoldIntelDB
  local key = ns.charKey()
  db.characters[key] = db.characters[key] or { moneyLog = {}, professions = {}, recipes = {}, inventory = {} }
  local c = db.characters[key]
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
  ns.emit("LOGIN")
end)

-- ── slash command ──────────────────────────────────────────────────────────
SLASH_GOLDINTEL1 = "/gi"
SLASH_GOLDINTEL2 = "/goldintel"
SlashCmdList.GOLDINTEL = function(msg)
  msg = string.lower(msg or "")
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

-- ── one-click save ─────────────────────────────────────────────────────────
-- WoW writes SavedVariables only on reload/logout/exit, so "save" means a UI reload.
-- The popup is shown only after a finished scan or farming session, and only reloads
-- when the player clicks the button (never automatically).
function ns.saveNow()
  if C_UI and C_UI.Reload then C_UI.Reload() else ReloadUI() end
end

StaticPopupDialogs = StaticPopupDialogs or {}
StaticPopupDialogs["GOLDINTEL_SAVE"] = {
  text = "%s\n\nSave it to Gold Intel now? Your UI will reload for a moment.",
  button1 = "Save now",
  button2 = "Later",
  OnAccept = function() ns.saveNow() end,
  timeout = 0,
  whileDead = true,
  hideOnEscape = true,
  preferredIndex = 3,
}

function ns.offerSave(summary)
  if not (GoldIntelDB.settings.promptSave and StaticPopup_Show) then return end
  if InCombatLockdown and InCombatLockdown() then
    ns.print(summary .. " Type /gi save to send it to Gold Intel.")
    return
  end
  StaticPopup_Show("GOLDINTEL_SAVE", summary)
end

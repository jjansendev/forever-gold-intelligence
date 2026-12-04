-- Extension harness (docs/INGAME_TABS.md): boots the addon in the mock client with a data file the
-- app really wrote, loads extra tab files, opens one tab and writes what it shows as JSON.
-- Driven by core/tests/ingame_harness.py through tools/luarun.py. Globals set by the caller:
--   ADDON_DIR, TEST_DIR, DATA_PATH (a GoldIntelData.lua), EXTRA (list of extra Lua files), TAB (key),
--   OUT_PATH (JSON out), NOW (unix s, optional), FACTION (optional), AH_OPEN (bool), SCRIPT (Lua source
--   run after the first render as function(ns, snap) returning a table merged into the output as "script")
dofile(TEST_DIR .. "/mock_wow.lua")
-- on Lua 5.2+ ingame_harness.py sets LUA51_EMULATE, so this harness meets WoW's 5.1 library as run.lua does (GB-173)
if LUA51_EMULATE then dofile(TEST_DIR .. "/compat51.lua") end
GoldIntelDB, GoldIntelCharDB, GoldIntelData = nil, nil, nil
if NOW then MOCK.time = NOW end
if FACTION then MOCK.faction = FACTION end

local ns = {}
for line in io.lines(ADDON_DIR .. "/GoldIntel.toc") do
  line = line:gsub("\r", "")
  if line ~= "" and not line:match("^#") then
    local path = ADDON_DIR .. "/" .. line
    if line == "GoldIntelData.lua" and DATA_PATH then path = DATA_PATH end     -- the app's file, as WoW loads it
    local chunk, err = loadfile(path)
    if not chunk then error("load " .. line .. ": " .. tostring(err)) end
    chunk("GoldIntel", ns)
  end
end
for _, f in ipairs(EXTRA or {}) do
  local chunk, err = loadfile(f)
  if not chunk then error("load " .. f .. ": " .. tostring(err)) end
  chunk("GoldIntel", ns)
end
press = function(fn, ...) return ns.pressed(fn)(...) end
fire("ADDON_LOADED", "GoldIntel")
-- as run.lua: the mock's frames answer every method, so tests use Gold Intel's own search
GoldIntelDB.settings.blizzShow, GoldIntelDB.settings.blizzSearchText = false, false
fire("PLAYER_LOGIN")
advance(10)
GoldIntelDB.settings.ui = GoldIntelDB.settings.ui or {}
GoldIntelDB.settings.ui.guideDone = true
if AH_OPEN then fire("AUCTION_HOUSE_SHOW") end
ns.toggleUI(TAB)
local snap = ns.tabs.snapshot(TAB) or { missing = true }
snap.nav = ns.shell.navKeys()
snap.errors = {}
for _, e in ipairs(GoldIntelDB.errors or {}) do snap.errors[#snap.errors + 1] = tostring(e.where or "") .. ": " .. tostring(e.err or e.msg or "") end
if SCRIPT then
  local fn = assert((loadstring or load)(SCRIPT, "script"))()   -- 5.1: loadstring (GB-173)
  snap.script = fn(ns, snap)
end

-- ── a small JSON writer (strings, numbers, booleans, arrays, objects) ─────
local function esc(s)
  return '"' .. s:gsub('[%c"\\]', function(c)
    if c == '"' then return '\\"' elseif c == "\\" then return "\\\\" end
    return string.format("\\u%04x", c:byte())
  end) .. '"'
end
local function enc(v)
  local t = type(v)
  if t == "nil" then return "null" end
  if t == "boolean" then return tostring(v) end
  if t == "number" then return (v ~= v or v == math.huge or v == -math.huge) and "null" or string.format("%.14g", v) end
  if t == "string" then return esc(v) end
  if t == "table" then
    local n = #v
    local isArray = n > 0 or next(v) == nil
    if isArray then for k in pairs(v) do if type(k) ~= "number" then isArray = false break end end end
    local out = {}
    if isArray then
      for i = 1, n do out[i] = enc(v[i]) end
      return "[" .. table.concat(out, ",") .. "]"
    end
    for k, x in pairs(v) do if type(x) ~= "function" and type(x) ~= "userdata" then out[#out + 1] = esc(tostring(k)) .. ":" .. enc(x) end end
    table.sort(out)
    return "{" .. table.concat(out, ",") .. "}"
  end
  return "null"
end
local f = assert(io.open(OUT_PATH, "w"))
f:write(enc(snap))
f:close()

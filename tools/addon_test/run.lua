-- Offline test driver for the Gold Intel addon. Loads mock_wow.lua, then the addon's files in TOC
-- order (as WoW does: each file gets the addon name and a shared namespace table), then every
-- test_*.lua here. Each test file returns a table of name -> function(ns). Errors abort with a
-- summary that tools/luarun.py reports.
-- On Lua 5.2+ luarun.py sets LUA51_EMULATE: compat51.lua then makes the runtime behave like WoW's 5.1
local function loadMock()
  dofile(TEST_DIR .. "/mock_wow.lua")
  if LUA51_EMULATE then dofile(TEST_DIR .. "/compat51.lua") end
end
loadMock()

local function tocFiles()
  local files = {}
  for line in io.lines(ADDON_DIR .. "/GoldIntel.toc") do
    line = line:gsub("\r", "")
    if line ~= "" and not line:match("^##") and not line:match("^#") then table.insert(files, line) end
  end
  return files
end

local function boot()
  local ns = {}
  for _, f in ipairs(tocFiles()) do
    local chunk, err = loadfile(ADDON_DIR .. "/" .. f)
    if not chunk then error("load " .. f .. ": " .. err) end
    chunk("GoldIntel", ns)
  end
  -- press(fn, ...): run fn as one hardware press (a click or key), as the game would
  press = function(fn, ...) return ns.pressed(fn)(...) end
  fire("ADDON_LOADED", "GoldIntel")
  -- the mock's frames answer every method, so Blizzard's AH window would always "take" the search: tests
  -- run with Gold Intel's own search unless they turn these on (the shipped defaults are on: test_blizz_cart)
  GoldIntelDB.settings.blizzShow, GoldIntelDB.settings.blizzSearchText = false, false
  fire("PLAYER_LOGIN")
  advance(10)
  return ns
end

function expect(cond, msg) if not cond then error(msg or "expectation failed", 2) end end
function expectEq(a, b, msg)
  if a ~= b then error((msg or "values differ") .. ": expected " .. tostring(b) .. ", got " .. tostring(a), 2) end
end
function contains(list, pattern)
  for _, l in ipairs(list) do if tostring(l):find(pattern) then return true end end
  return false
end

local passed, failed, failures = 0, 0, {}
local tests = {}
local p = io.popen('ls "' .. TEST_DIR .. '"')
-- GI_TEST_ONLY=pattern runs only the test files whose name matches (while iterating)
local only = os.getenv and os.getenv("GI_TEST_ONLY")
for name in p:lines() do
  if name:match("^test_.*%.lua$") and (not only or only == "" or name:find(only, 1, true)) then table.insert(tests, name) end
end
p:close()
table.sort(tests)

for _, file in ipairs(tests) do
  local suite = dofile(TEST_DIR .. "/" .. file)
  local names = {}
  for n in pairs(suite) do if not n:match("^_") then table.insert(names, n) end end
  table.sort(names)
  for _, n in ipairs(names) do
    -- fresh mock world + fresh addon for every test
    GoldIntelDB, GoldIntelCharDB, GoldIntelData = nil, nil, nil
    loadMock()
    if suite._data then GoldIntelData = suite._data() end
    local ok, err = pcall(function() suite[n](boot()) end)
    if ok then passed = passed + 1 else failed = failed + 1; table.insert(failures, file .. " :: " .. n .. ": " .. tostring(err)) end
  end
end

print(string.format("addon tests: %d passed, %d failed", passed, failed))
if failed > 0 then error(table.concat(failures, "\n")) end

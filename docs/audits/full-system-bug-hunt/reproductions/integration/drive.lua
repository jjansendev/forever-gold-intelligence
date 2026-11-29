-- Integration driver (copy of src/tools/addon_test/run.lua's boot; tests from MY_DIR; optional DATA_PATH
-- replaces the addon's GoldIntelData.lua, as WoW would load the app-written file).
local function loadMock()
  dofile(TEST_DIR .. "/mock_wow.lua")
  if LUA51_EMULATE then dofile(TEST_DIR .. "/compat51.lua") end
end
loadMock()
local function tocFiles()
  local files = {}
  for line in io.lines(ADDON_DIR .. "/GoldIntel.toc") do
    line = line:gsub("\r", "")
    if line ~= "" and not line:match("^#") then table.insert(files, line) end
  end
  return files
end
function boot(dataPath)
  local ns = {}
  for _, f in ipairs(tocFiles()) do
    local path = ADDON_DIR .. "/" .. f
    if f == "GoldIntelData.lua" and dataPath then path = dataPath end
    local chunk, err = loadfile(path)
    if not chunk then error("load " .. f .. ": " .. err) end
    chunk("GoldIntel", ns)
  end
  press = function(fn, ...) return ns.pressed(fn)(...) end
  fire("ADDON_LOADED", "GoldIntel")
  fire("PLAYER_LOGIN")
  advance(10)
  return ns
end
function expect(cond, msg) if not cond then error(msg or "expectation failed", 2) end end
function fresh() GoldIntelDB, GoldIntelCharDB, GoldIntelData = nil, nil, nil; loadMock() end
local suite = dofile(MY_TEST)
local names = {}
for n in pairs(suite) do if not n:match("^_") then table.insert(names, n) end end
table.sort(names)
for _, n in ipairs(names) do
  fresh()
  local ok, err = pcall(suite[n])
  print((ok and "PASS " or "FAIL ") .. n .. (ok and "" or (": " .. tostring(err))))
end

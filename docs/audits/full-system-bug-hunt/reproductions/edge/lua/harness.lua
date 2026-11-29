-- edge harness: mock + addon boot; Show fires OnShow like WoW; errors collected
function loadMock()
  dofile(TEST_DIR .. "/mock_wow.lua")
  if LUA51_EMULATE then dofile(TEST_DIR .. "/compat51.lua") end
  local Obj = MockObj
  Obj.Show = function(self)
    local was = self._shown
    self._shown = true
    if not was and self._scripts.OnShow then
      local ok, err = pcall(self._scripts.OnShow, self)
      if not ok then SCRIPT_ERRORS = SCRIPT_ERRORS or {}; table.insert(SCRIPT_ERRORS, tostring(err)) end
    end
  end
  Obj.SetShown = function(self, v) if v then self:Show() else self:Hide() end end
end
local function tocFiles()
  local files = {}
  for line in io.lines(ADDON_DIR .. "/GoldIntel.toc") do
    line = line:gsub("\r", "")
    if line ~= "" and not line:match("^#") then table.insert(files, line) end
  end
  return files
end
-- dataTable: the GoldIntelData global as the data file would set it (nil = shipped placeholder)
function boot(dataTable, dataPath)
  local ns = {}
  for _, f in ipairs(tocFiles()) do
    local path = ADDON_DIR .. "/" .. f
    if f == "GoldIntelData.lua" and dataPath then path = dataPath end
    local chunk, err = loadfile(path)
    if not chunk then error("load " .. f .. ": " .. err) end
    chunk("GoldIntel", ns)
    if f == "GoldIntelData.lua" and dataTable ~= nil then GoldIntelData = dataTable end
  end
  press = function(fn, ...) return ns.pressed(fn)(...) end
  fire("ADDON_LOADED", "GoldIntel")
  BOOTNS = ns
  fire("PLAYER_LOGIN")
  advance(10)
  return ns
end
function out(...) local t = {} for i = 1, select("#", ...) do t[#t+1] = tostring(select(i, ...)) end print(table.concat(t, " ")) end
function errs()
  local e = {}
  for _, x in ipairs(SCRIPT_ERRORS or {}) do e[#e+1] = "script: " .. x end
  for _, x in ipairs((GoldIntelDB and GoldIntelDB.errors) or {}) do e[#e+1] = x.where .. ": " .. x.err end
  return e
end
function reset() GoldIntelDB, GoldIntelCharDB, GoldIntelData, SCRIPT_ERRORS = nil, nil, nil, nil; loadMock() end
loadMock()

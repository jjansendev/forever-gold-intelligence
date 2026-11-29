-- harness: mock + addon boot (copy of run.lua's boot), plus OnShow firing on Show like WoW
dofile(TEST_DIR .. "/mock_wow.lua")
if LUA51_EMULATE then dofile(TEST_DIR .. "/compat51.lua") end
local Obj = MockObj
if FIRE_ONSHOW ~= false then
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
function boot()
  local ns = {}
  for _, f in ipairs(tocFiles()) do
    local chunk, err = loadfile(ADDON_DIR .. "/" .. f)
    if not chunk then error("load " .. f .. ": " .. err) end
    chunk("GoldIntel", ns)
  end
  press = function(fn, ...) return ns.pressed(fn)(...) end
  fire("ADDON_LOADED", "GoldIntel")
  fire("PLAYER_LOGIN")
  advance(10)
  return ns
end
function out(...) local t = {} for i = 1, select("#", ...) do t[#t+1] = tostring(select(i, ...)) end print(table.concat(t, " ")) end

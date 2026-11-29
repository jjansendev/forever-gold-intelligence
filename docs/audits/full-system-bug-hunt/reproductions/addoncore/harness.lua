-- boot the addon in TOC order against the mock client; GoldIntelData.lua is DATA_FILE
dofile(TEST_DIR .. "/mock_wow.lua")
if LUA51_EMULATE then dofile(TEST_DIR .. "/compat51.lua") end
function tocFiles()
  local files = {}
  for line in io.lines(ADDON_DIR .. "/GoldIntel.toc") do
    line = line:gsub("\r", "")
    if line ~= "" and not line:match("^#") then table.insert(files, line) end
  end
  return files
end
function boot(opts)
  opts = opts or {}
  local ns = {}
  for _, f in ipairs(tocFiles()) do
    local path = (f == "GoldIntelData.lua") and DATA_FILE or (ADDON_DIR .. "/" .. f)
    local chunk, err = loadfile(path)
    if not chunk then error("load " .. f .. ": " .. err) end
    chunk("GoldIntel", ns)
  end
  press = function(fn, ...) return ns.pressed(fn)(...) end
  if opts.beforeLoad then opts.beforeLoad(ns) end
  fire("ADDON_LOADED", "GoldIntel")
  fire("PLAYER_LOGIN")
  if not opts.noAdvance then advance(10) end
  return ns
end
function p(...) local t = {} for i = 1, select("#", ...) do t[#t+1] = tostring((select(i, ...))) end print(table.concat(t, "\t")) end

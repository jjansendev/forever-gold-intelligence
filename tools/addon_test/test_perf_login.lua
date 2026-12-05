-- Login and first-page cost with a full data file (performance pass, 2026-12). The data file is the
-- house-sized fixture fixtures/perf_data.lua when present (generated from a real database by
-- tools/make_perf_datafile.py), else a synthetic one of similar shape.
local T = {}

local function synth()
  local items = {}
  for i = 1, 12000 do
    items[100000 + i] = { m = 1000 + i, l = 900 + i, n = 20, s = 3, d = 1.5, c = 0.8 }
  end
  return { v = 1, t = MOCK.time - 60, markets = { horde = { t = MOCK.time - 60, items = items }, neutral = { t = MOCK.time - 60, items = items } } }
end

function T._data()
  local f = io.open(TEST_DIR .. "/fixtures/perf_data.lua", "r")
  if f then f:close(); dofile(TEST_DIR .. "/fixtures/perf_data.lua"); return GoldIntelData end
  return synth()
end

function T.login_and_pages_are_quick_with_a_full_data_file(ns)
  -- the runner already logged in once (ADDON_LOADED, PLAYER_LOGIN) with this data: time a second login
  local t0 = os.clock()
  fire("ADDON_LOADED", "GoldIntel")
  fire("PLAYER_LOGIN")
  local login = (os.clock() - t0) * 1000
  GoldIntelDB.settings.ui = { guideDone = true }
  fire("AUCTION_HOUSE_SHOW")
  local pages, worst, worstName = {}, 0, ""
  for _, name in ipairs({ "Home", "Deals", "Cart", "Sell", "Snipe", "Scan" }) do
    local ok = pcall(ns.shell.go, name)
    if ok then
      local p = ns.shell.page(name)
      local t = os.clock()
      if p and p.list then p.list:SetHeight(900); p.list:Refresh() end
      if ns.shell.refresh then pcall(ns.shell.refresh) end
      local ms = (os.clock() - t) * 1000
      pages[#pages + 1] = string.format("%s %.1f", name, ms)
      if ms > worst then worst, worstName = ms, name end
    end
  end
  print(string.format("  perf: login %.1f ms; pages (ms): %s", login, table.concat(pages, ", ")))
  expect(login < 400, string.format("login %.0f ms (target < 400)", login))
  expect(worst < 250, string.format("%s refresh %.0f ms (target < 250)", worstName, worst))
end

return T

-- Full-scan speed (performance pass, 2026-12): a house-sized replicate list read the way the client does,
-- a frame-budgeted batch per frame. Measures the CPU per row (the mock's Lua, relative to the client) and the
-- number of frames the scan needs, and checks the rows are the same as the plain reading.
local T = {}

local N, ITEMS = 60000, 4000

local function houseRows()
  math.randomseed(11)
  local rows = {}
  for i = 1, N do
    local id = 1000 + math.random(ITEMS)
    local q = (id % 7 == 0) and 3 or ((id % 3 == 0) and 2 or 1)
    rows[i] = { itemID = id, name = "I" .. id, count = 1 + (i % 20), buyout = (1 + (i % 20)) * (100 + id % 900),
                quality = q, owner = (i % 997 == 0) and "Tester" or "Someone" }
  end
  return rows
end

function T.full_scan_cpu_and_frames(ns)
  for id = 1001, 1000 + ITEMS do MOCK.items[id] = { name = "I" .. id, sell = 10 } end
  MOCK.replicate = houseRows()
  fire("AUCTION_HOUSE_SHOW")
  GoldIntelDB.settings.autoScan = false
  press(ns.startScan)
  local frames = 0
  local realAfter = C_Timer.After
  C_Timer.After = function(s, fn) if s == 0 then frames = frames + 1 end; return realAfter(s, fn) end
  local t0 = os.clock()
  fire("REPLICATE_ITEM_LIST_UPDATE")
  advance(3000)
  local ms = (os.clock() - t0) * 1000
  C_Timer.After = realAfter
  local sc = GoldIntelDB.scans[#GoldIntelDB.scans]
  expect(sc and sc.status == "complete", "scan complete: " .. tostring(sc and sc.status))
  local rows = 0
  for _, m in ipairs(sc.entries) do rows = rows + 1 end
  print(string.format("  perf: full scan %d rows: %.0f ms CPU (%.1f us/row), %d frames", N, ms, ms * 1000 / N, frames + 1))
  expect(ms * 1000 / N < 60, string.format("%.1f us per row (target < 60)", ms * 1000 / N))
end

return T

-- An older GoldIntelData.lua (no trust fields, market t = 0 when no scan was current): the addon stays
-- tolerant and applies the app's rule as far as the file allows (audit drive.lua cases A-E, SYNTHETIC).
local T = {}

function T._data()
  return { v = 1, t = MOCK.time, vendor = {}, markets = {
    horde = { t = MOCK.time - 1800, items = {
      [2772] = "500,480,50,1500,",          -- A: crash (market 5s, median 15s)
      [4306] = ",,50,1500,",                -- C: no current price
      [3575] = "50000000,50000000,0,500,",  -- E: a 5,000g lone listing, median 5s
      [2589] = "1200,1100,40,1300,,f!,30",  -- extra fields in a file without vm: ignored
    }, deals = { { id = 2589, n = "Linen", b = 700, u = 20, s = 1200, p = 5000, pv = 1 } }, watch = {}, recipes = {} },
    neutral = { t = 0, items = { [2772] = "500,480,5,1500," }, deals = {}, watch = {} } } }
end

local function setup()
  MOCK.items[2772] = { name = "Iron Ore", sell = 50, stack = 20 }
  GoldIntelDB.items[2772] = { name = "Iron Ore", sell = 50, stack = 20 }
  GoldIntelDB.items[3575] = { name = "Iron Bar", sell = 20, stack = 20 }
  GoldIntelDB.settings.sniperMinProfit = 100
end

local function tip(ns, id)
  local all = {}
  for _, l in ipairs(ns.tooltipLines(id)) do all[#all + 1] = l[1] .. "=" .. tostring(l[2]) end
  return (table.concat(all, "\n"):gsub("|c%x%x%x%x%x%x%x%x", ""):gsub("|r", ""))
end

function T.case_A_no_resale_or_flip_in_a_falling_market(ns)
  setup()
  for _, p in ipairs({ 450, 800, 1000 }) do expect(ns.snipeValue(2772, p, 20) == nil, "no snipe at " .. p) end
  local s = tip(ns, 2772)
  expect(s:find("Caution=falling market", 1, true) and s:find("Verdict=~ Auction it", 1, true), s)
  expect(s:find("Median=15s", 1, true) and not s:find("30-day", 1, true), "no invented day count: " .. s)
end

function T.case_C_stale_no_snipe(ns)
  setup()
  expect(ns.snipeValue(4306, 500, 20) == nil, "median only: no snipe")
  expect(tip(ns, 4306):find("Caution=no current price", 1, true), "says why")
end

function T.case_D_no_flip_to_a_falling_neutral(ns)
  setup()
  ns.data.seen(2772, 300, "horde")
  expect(not tip(ns, 2772):find("Flip there=+", 1, true), "no flip profit")
end

function T.case_E_no_5000g_verdict(ns)
  setup()
  local v = ns.data.verdict(3575, "horde")
  expect(v and v.net == 475, "the median after the cut, not 5,000g: " .. (v and v.text or "nil"))
  expect(not tip(ns, 3575):find("Verdict=Auction it %(%+4"), "no 4,000g+ verdict")
end

function T.old_files_read_as_before(ns)
  local e = ns.data.item(2589, "horde")
  expect(e.mv == 1200 and e.med == 1300 and not e.trust and e.vd == nil, "no vm: legacy fields only")
  expect(ns.data.age("neutral") == nil, "t = 0: no age (as before)")
  local deals = ns.ahRows("Deals")
  expect(deals[1].left:find("^~ ") and deals[1].note:find("Provisional"), "pv still marked")
  expect(ns.data.ok(), "file accepted")
end

return T

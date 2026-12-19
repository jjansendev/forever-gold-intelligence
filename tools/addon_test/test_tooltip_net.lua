-- Tooltip: what a sale here nets after the house's cut, the deposit at risk (your quote, an estimate only where the
-- formula fits your deposits, or "not known yet"), Auctionator's price for items the app has no price for, and the
-- credits in the options panel. Numbers are synthetic.
local T = {}

function T._data()
  return { v = 2, vm = 1, t = 1000, fees = { cut = { alliance = 0.05, horde = 0.05, neutral = 0.15 }, default = 0.15 },
           dep = { r = { ["2"] = 0.05, ["8"] = 0.2, ["24"] = 0.6 }, nx = 5, min = 1, fit = { faction = { 24 }, neutral = {} } },
           markets = { horde = { t = 1000, cur = 1, items = { [2589] = "1000,900,50,1100," } } } }
end

local function line(lines, label)
  for _, l in ipairs(lines) do if l[1] and l[1]:find(label, 1, true) then return l end end
end

function T.net_after_the_cut_and_an_estimated_deposit_where_the_formula_fits(ns)
  GoldIntelDB.items[2589] = { name = "Linen Cloth", sell = 13 }
  local lines = ns.tooltipLines(2589, 1)
  local net = line(lines, "Net if sold here")
  expect(net and net[2]:find(ns.money(950), 1, true) and net[2]:find("5% cut", 1, true), net and net[2] or "no net line")
  local dep = line(lines, "Deposit")
  -- 60% of 13c for 24 h at a faction house, rounded up: 8c, an estimate
  expect(dep and dep[1] == "Deposit (24 h)" and dep[2]:find(ns.money(8), 1, true) and dep[2]:find("est.", 1, true), dep and dep[2] or "no deposit")
  -- a stack of 20: the deposit scales with the units
  local d20 = line(ns.tooltipLines(2589, 20), "Deposit")
  expect(d20[2]:find(ns.money(156), 1, true), d20[2])
end

function T.your_quoted_deposit_wins(ns)
  GoldIntelDB.items[2589] = { name = "Linen Cloth", sell = 13 }
  GoldIntelDB.deposits = { ["2589:1:3:horde"] = "11,quote," .. ns.now() }
  local dep = line(ns.tooltipLines(2589, 1), "Deposit")
  expect(dep and dep[2]:find(ns.money(11), 1, true) and dep[2]:find("your quote", 1, true), dep and dep[2] or "none")
end

function T.no_estimate_where_the_formula_is_not_confirmed(ns)
  GoldIntelDB.items[2589] = { name = "Linen Cloth", sell = 13 }
  GoldIntelData.dep.fit.faction = {}
  local dep = line(ns.tooltipLines(2589, 1), "Deposit")
  expect(dep and dep[2]:find("not known yet", 1, true), dep and dep[2] or "none")
  GoldIntelDB.items[2589].sell = 0
  expect(line(ns.tooltipLines(2589, 1), "Deposit") == nil, "no vendor price: no deposit line")
  GoldIntelDB.settings.tooltipNet = false
  expect(line(ns.tooltipLines(2589, 1), "Net if sold here") == nil, "the option turns it off")
end

local function kept(ns, id, price, ageSec, kind)
  GoldIntelDB.atr = GoldIntelDB.atr or {}
  GoldIntelDB.atr[kind or "horde"] = { t = ns.now() - ageSec, n = 1, p = { [id] = price }, ts = { [id] = ns.now() - ageSec } }
end

function T.auctionator_fills_in_for_items_the_app_has_no_price_for(ns)
  kept(ns, 4306, 777, 5 * 86400)
  local lines = ns.tooltipLines(4306, 1)
  local p = line(lines, "Auctionator price")
  expect(p and p[2]:find(ns.money(777), 1, true) and p[2]:find("old", 1, true), p and p[2] or "none")
  expect(lines[1][2]:find("Auctionator scan 5 days ago", 1, true), lines[1][2])
  -- changed with the review fixes: 5 days is over the 12 h a price may decide anything: shown with its age, no net
  expect(line(lines, "Net if sold here") == nil, "no net from a price over 12 h old")
  kept(ns, 4306, 777, 3600)
  expect(line(ns.tooltipLines(4306, 1), "Net if sold here"), "net after the cut on a price 1 h old")
  kept(ns, 4306, 777, 5 * 86400)
  -- an item the app prices: the app's price, not Auctionator's
  expect(line(ns.tooltipLines(2589, 1), "Auctionator price") == nil, "the app's own price comes first")
  GoldIntelDB.settings.tooltipAuctionator = false
  expectEq(#ns.tooltipLines(4306, 1), 0, "the option turns it off")
  GoldIntelDB.settings.tooltipAuctionator = true
  GoldIntelDB.atr = nil
  expectEq(#ns.tooltipLines(4306, 1), 0, "nothing kept: nothing")
end

function T.the_options_panel_names_the_sources(ns)
  expectEq(ns.creditText(), "Prices: Gold Intel app")
  GoldIntelData.src = { id = "umbral", t = "Data by Umbral Market", u = "umbralmarket.com/forever" }
  Auctionator = { API = { v1 = {} } }
  local t = ns.creditText()
  Auctionator = nil
  GoldIntelData.src = nil
  expect(t:find("Data by Umbral Market (umbralmarket.com/forever)", 1, true) and t:find("Auctionator", 1, true), t)
end

return T

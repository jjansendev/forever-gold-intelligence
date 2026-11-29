-- GB-148 (EDGE-015, repro e01 scenario S4): one wrong-typed field in the app's file must not break
-- pages and tooltips: Data.lua gives every field the type its readers expect, and says so in the log.
local T = {}

function T._data()
  return { v = 2, vm = 1, t = "now", markets = { horde = { t = "x", cur = "y", items = { [2589] = 120, ["abc"] = "1,2", [2590] = {} },
             deals = { { id = "x" }, 5, { id = 2589, n = 7, b = "100", u = 1, s = 200, p = 50 } }, watch = "w", shopping = { 5 } },
             alliance = "x" },
           cart = { { k = 1, id = "abc", q = "many" }, { k = "2589:horde", id = 2589, q = 3, max = 100, at = "horde", to = "neutral", g = "cross", s = 150 } },
           cartDone = "x", ack = { ["x"] = "123" }, receipt = 5,
           ext = { v = 1, crafting = { v = 1, chars = "x" }, auctions = { v = 1, mine = { { id = "a" } } }, deals = { v = 2 }, intel = { v = 1, rows = 7 } },
           fees = "x", durations = { h = "x" }, vendor = { [1] = "a", [2] = 5 }, post = 5, snipe = "x", mailPlan = { items = "x" } }
end

function T.wrong_types_are_dropped_or_converted_and_logged(ns)
  local d = GoldIntelData
  expect(d.t == nil and d.markets.horde.t == nil and d.markets.horde.cur == nil, "non-numeric times dropped")
  expect(d.markets.alliance == nil, "a market that isn't a table is gone")
  expectEq(d.markets.horde.items[2589], "120", "a number row becomes its string")
  expect(d.markets.horde.items[2590] == nil, "a table row is dropped")
  expectEq(#d.markets.horde.deals, 1, "rows without a numeric id or not tables go")
  local deal = d.markets.horde.deals[1]
  expect(deal.n == "7" and deal.b == 100, "row fields typed")
  expect(d.markets.horde.watch == nil and #d.markets.horde.shopping == 0, "lists typed")
  expectEq(#d.cart, 1, "the cart row with q='many' and id='abc' is dropped")
  expect(d.ack.x == nil, "a wrong-typed ack is dropped, never converted")
  expect(d.receipt == nil and d.fees == nil and d.post == nil and d.snipe == nil and d.cartDone == nil, "tables")
  expect(d.durations.h == nil and d.mailPlan.items == nil, "nested tables")
  expect(d.vendor[1] == nil and d.vendor[2] == 5, "vendor prices are numbers")
  expect(d.ext.crafting.chars == nil and d.ext.intel.rows == nil, "ext lists")
  local logged = false
  for _, e in ipairs(GoldIntelDB.errors or {}) do if e.where == "data file" then logged = true end end
  expect(logged, "said in the error log, not silent")
end

function T.pages_and_tooltips_work_with_the_odd_file(ns)
  local fails = {}
  local function try(what, fn) local ok, e = pcall(fn); if not ok then fails[#fails + 1] = what .. ": " .. tostring(e) end end
  try("toggleUI", function() ns.toggleUI() end)
  for _, k in ipairs(ns.shell.navKeys()) do try("go " .. k, function() ns.shell.go(k) end) end
  try("AH", function() fire("AUCTION_HOUSE_SHOW"); advance(2) end)
  for _, k in ipairs(ns.shell.navKeys()) do try("go(ah) " .. k, function() ns.shell.go(k) end) end
  try("AH close", function() fire("AUCTION_HOUSE_CLOSED"); advance(1) end)
  try("tooltip", function() ns.tooltipLines(2589, 1) end)
  try("data age", function() return ns.data.fileAge() + (ns.data.age("horde") or 0) end)
  expect(#fails == 0, table.concat(fails, " | "))
  local other = {}
  for _, e in ipairs(GoldIntelDB.errors or {}) do if e.where ~= "data file" then other[#other + 1] = e.where .. ": " .. e.err end end
  expect(#other == 0, "errors caught inside pages: " .. table.concat(other, " | "))
end

return T

-- CraftProfit-style recipes in game (Professions.lua): reagent prices with their source (vendor when cheaper, the
-- app's AH price, else Auctionator), craft cost, sale value and net after the cut, profit only when every reagent has
-- a price; the app's own recipe profit wins when the file has it; profit tags on Blizzard's recipe rows.
local T = {}

function T._data()
  return { v = 2, vm = 1, t = 1000, fees = { cut = { alliance = 0.05, horde = 0.05, neutral = 0.15 }, default = 0.15 },
           vendor = { [2320] = 10 },
           markets = { horde = { t = 1000, cur = 1, items = { [2589] = "120,100,40,130,", [2996] = "900,850,6,950,", [2320] = "30,25,9,30," },
                                 recipes = { [9999] = "500,300,2996," } } } }
end

local function rec(ns, rid, reagents, out, qmin, qmax)
  local c = ns.char()
  c.recipes = c.recipes or {}
  c.recipes[rid] = { name = "R" .. rid, reagents = reagents, out = out, qmin = qmin or 1, qmax = qmax or qmin or 1 }
end

function T.breakdown_prices_each_reagent_from_the_cheapest_known_source(ns)
  GoldIntelDB.items[2996] = { name = "Bolt of Linen Cloth", sell = 40 }
  rec(ns, 2963, { { 2589, 2 }, { 2320, 1 } }, 2996)           -- Bolt of Linen: 2 linen + 1 thread
  local b = ns.recipeBreakdown(2963, "horde")
  expectEq(b.lines[1].unit, 100, "linen: the lowest listed here")
  expectEq(b.lines[1].src:find("^AH, ") ~= nil, true, "the app's price names its age (round 2): " .. b.lines[1].src)
  expectEq(b.lines[2].unit, 10, "thread: the vendor's 10c beats the AH's 25c")
  expectEq(b.lines[2].src, "vendor")
  expectEq(b.cost, 210)
  expectEq(b.value, 900, "the output's market value")
  expectEq(b.net, math.floor(900 * 0.95))
  expectEq(b.profit, math.floor(900 * 0.95) - 210)
  expectEq(b.vendor, 40, "what a vendor pays for the output")
  expectEq(b.dpd, 6)
  local text = table.concat(ns.breakdownText(b, "horde"), "\n")
  expect(text:find("each, vendor)", 1, true) and text:find("each, AH, ", 1, true), text)   -- (round 2: the app's age is in the label)
  expect(text:find("Net after the 5% cut", 1, true) and text:find("Profit if it sells", 1, true), text)
end

function T.a_reagent_without_a_price_means_no_profit(ns)
  rec(ns, 3000, { { 2589, 1 }, { 77777, 1 } }, 2996)
  local b = ns.recipeBreakdown(3000, "horde")
  expect(b.complete == false and b.cost == nil and b.profit == nil, "incomplete: no cost, no profit")
  expectEq(b.lines[2].unit, nil, "never priced at 0")
  expect(table.concat(ns.breakdownText(b), "\n"):find("unknown (a reagent has no price)", 1, true), "said so")
  expectEq(ns.recipeProfit(3000), nil)
end

function T.auctionator_fills_in_and_the_apps_profit_wins(ns)
  rec(ns, 3001, { { 55555, 3 } }, 66666)
  -- SPEC-2 A4: from the record kept for this house (the live API price has no house)
  local t = ns.now() - 7200
  GoldIntelDB.atr = { horde = { t = t, n = 2, p = { [55555] = 20, [66666] = 200 }, ts = { [55555] = t, [66666] = t } } }
  local b = ns.recipeBreakdown(3001, "horde")
  -- the label now carries the price's age (review fix)
  expectEq(b.lines[1].src, "your Auctionator scan, 2 h ago")
  expectEq(b.valueSrc, "your Auctionator scan, 2 h ago")
  local p, est = ns.recipeProfit(3001)
  expectEq(p, math.floor(200 * 0.95) - 60)
  expect(est, "marked as worked out in game")
  GoldIntelDB.atr = nil
  local ap, aest = ns.recipeProfit(9999)
  expect(ap == 300 and not aest, "the app's profit for a recipe it priced")
end

function T.rows_and_tags(ns)
  rec(ns, 2963, { { 2589, 2 }, { 2320, 1 } }, 2996)
  local rows = ns.profRows({ 2963, 9999, 4242 }, { [2963] = "Bolt", [9999] = "Applied", [4242] = "Unknown" })
  expectEq(#rows, 2, "only recipes with a profit")
  expect(rows[1].id == 2963 and rows[1].est and rows[2].id == 9999 and not rows[2].est, "most profitable first")
  -- a Blizzard recipe row gets a tag (the app's profit here); the option clears it
  local row = CreateFrame("Button")
  local node = { GetData = function() return { recipeInfo = { recipeID = 9999 } } end }
  local tag = ns.tagRecipeRow(row, node)
  expect(tag and tag:GetText() == ns.ui.pnl(300), tag and tag:GetText() or "no tag")
  local est = ns.tagRecipeRow(CreateFrame("Button"), { GetData = function() return { recipeInfo = { recipeID = 2963 } } end })
  expect(est:GetText():sub(1, 1) == "~", "in-game estimate marked: " .. est:GetText())
  expectEq(ns.tagRecipeRow(CreateFrame("Button"), { GetData = function() return {} end }):GetText(), "", "no recipe: no tag")
  GoldIntelDB.settings.profTags = false
  expectEq(ns.tagRecipeRow(row, node):GetText(), "", "the option clears it")
end

function T.the_hook_is_feature_detected(ns)
  ProfessionsRecipeListRecipeMixin = nil
  expect(not ns.hookRecipeRows(), "no modern list: nothing hooked, no error")
  local inits = 0
  ProfessionsRecipeListRecipeMixin = { Init = function() inits = inits + 1 end }
  expect(ns.hookRecipeRows(), "hooked")
  ProfessionsRecipeListRecipeMixin = nil
end

return T

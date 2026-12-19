-- One profit per recipe: the Crafting tab shows what the profession window shows (your Auctionator scan when it is
-- newer than the app's prices, else the app's), and a right-click there puts a recipe's materials in the cart.
local T = {}

local function strip(s) return (tostring(s or ""):gsub("|c%x%x%x%x%x%x%x%x", ""):gsub("|r", "")) end

-- recipes: 1 in both app lists; 2 known here, in the app's price file but not in the tab's list; 3 known here, never priced
function T._data()
  return { v = 2, vm = 1, t = MOCK.time - 3600, vendor = { [30] = 5 }, app = "http://127.0.0.1:9999",
    fees = { cut = { alliance = 0.05, horde = 0.05, neutral = 0.15 }, default = 0.15 },
    markets = { horde = { t = MOCK.time - 3600, cur = 1, items = { [10] = "100,100,9,100,", [11] = "1000,900,9,1000,", [12] = "500,500,9,500," },
                          recipes = { [1] = "200,700,11,80,S!,5", [2] = "100,300,12,60,?,7" } } },
    ext = { v = 1, crafting = { v = 1, t = MOCK.time - 3600, chars = { { n = "Tester" } }, plans = {},
      houses = { horde = { rc = 2, prof = { { pr = "Alchemy", ok = 1, bad = 0, miss = 0 } }, miss = {}, rows = {
        { id = "craft:1", rid = 1, n = "App Elixir", pr = "Alchemy", item = 11, c = 200, r = 950, p = 700, k = { 1 },
          m = { { 10, 2, 105, 0 }, { 30, 1, 5, 1 } }, cf = 80, fl = "", ag = 5 } } } } } } }
end

local function setup(ns)
  for id, n in pairs({ [10] = "Herb", [11] = "Elixir", [12] = "Other Elixir", [13] = "Rare Herb", [30] = "Vial" }) do
    MOCK.items[id] = { name = n, sell = 1, stack = 20, classID = 7 }
  end
  GoldIntelDB.settings.ui = { guideDone = true }
  ns.char().recipes = {
    [1] = { name = "App Elixir", prof = "Alchemy", reagents = { { 10, 2 }, { 30, 1 } }, out = 11, qmin = 1, qmax = 1 },
    [2] = { name = "Left Out", prof = "Alchemy", reagents = { { 10, 1 } }, out = 12, qmin = 1, qmax = 1 },
    [3] = { name = "No Price", prof = "Alchemy", reagents = { { 13, 1 }, { 10, 3 } }, out = 12, qmin = 1, qmax = 1 },
  }
end
local function kept(ns, p, age)
  local t = ns.now() - age
  local ts = {}
  for id in pairs(p) do ts[id] = t end
  GoldIntelDB.atr = { horde = { t = t, n = 1, p = p, ts = ts } }
end
local function page(ns)
  advance(11)
  ns.toggleUI("TabCraft")
  ns.shell.refresh()
  local pg = ns.shell.page("TabCraft")
  local by = {}
  for _, r in ipairs(pg.craftList) do by[r.rid] = r end
  return by, pg
end

function T.the_app_stands_without_a_newer_scan(ns)
  setup(ns)
  local by, pg = page(ns)
  expectEq(by[1].p, 700)
  expect(not by[1].scan and by[1].cf == 80, "the app's row, with its confidence")
  expect(by[2] and by[2].p == 300 and by[2].cf == 60 and by[2].vd == "?", "a known recipe the app's list left out is here, with the app's caution")
  expect(by[3] == nil, "a reagent without a price: no profit, no row")
  expect(not strip(pg.summary:GetText()):find("Auctionator", 1, true))
end

function T.a_newer_scan_prices_both_windows_alike(ns)
  setup(ns)
  kept(ns, { [10] = 60, [11] = 800 }, 300)
  local by, pg = page(ns)
  -- the app keeps 900 of a full sale's 950 (unsold items, deposit): so does the scan's number
  local want = math.floor(760 * 900 / 950) - (2 * 60 + 5)
  expectEq(ns.recipeProfit(1), want, "the profession window")
  expectEq(by[1].p, want, "the Crafting tab")
  expectEq(by[1].c, 125); expectEq(by[1].r, 720)
  expect(by[1].cf == nil, "the app's confidence is not shown for a number that isn't the app's")
  local snap = strip(table.concat(pg.crafts:Snapshot().rows[1], " "))
  expect(snap:find("Scan", 1, true), "marked: " .. snap)
  expect(strip(pg.summary:GetText()):find("2 priced from your Auctionator scan or your own searches", 1, true), pg.summary:GetText())
  local tip = {}
  for _, l in ipairs(pg.crafts.opts.tooltip(by[1])) do tip[#tip + 1] = type(l) == "table" and table.concat(l, " ") or l end
  tip = strip(table.concat(tip, "\n"))
  expect(tip:find("the app expects 95% of the sale", 1, true) and tip:find("Profit if it sells", 1, true), tip)
end

-- a slow seller the app scores as a loss doesn't become a top craft because a scan priced it
function T.a_slow_seller_stays_a_loss(ns)
  setup(ns)
  GoldIntelData.markets.horde.recipes[1] = "200,-60,11"                 -- 140 of a full sale's 950 expected
  kept(ns, { [10] = 60, [11] = 1000 }, 300)
  local b = ns.recipeBreakdown(1, "horde")
  expectEq(b.ifSells, 950 - 125)
  expectEq(b.profit, 140 - 125)
  kept(ns, { [10] = 80, [11] = 1000 }, 300)
  expect(page(ns)[1].p < 0, "still a loss at these prices")
  -- no app number: "if it sells", and it says so
  GoldIntelData.markets.horde.recipes[1] = nil
  b = ns.recipeBreakdown(1, "horde")
  expect(b.sell == nil and b.profit == b.ifSells)
  expect(table.concat(ns.breakdownText(b, "horde"), "\n"):find("Not counted: the deposit", 1, true), "said")
end

-- the output: the app's capped price, and never more than your own newer search found it for
function T.output_price_is_never_one_known_to_be_wrong(ns)
  setup(ns)
  GoldIntelData.markets.horde.items[11] = "6000,6000,9,1000,,,,,,,1000"
  kept(ns, { [10] = 60 }, 300)
  expectEq(ns.recipeBreakdown(1, "horde").value, 1000, "a lone high listing is capped")
  GoldIntelData.markets.horde.items[11] = "500,500,9,500,"
  kept(ns, { [10] = 60, [11] = 900 }, 7200)
  ns.data.seen(11, 110, "horde")
  local b = ns.recipeBreakdown(1, "horde")
  expect(b.value == 110 and b.valueSrc:find("your search", 1, true), b.value .. " " .. b.valueSrc)
  -- ADR-4: your search of the last 15 minutes beats a kept price made after it
  advance(120)
  kept(ns, { [10] = 60, [11] = 900 }, 1)
  expectEq(ns.recipeBreakdown(1, "horde").value, 110)
end

-- a recipe you know that the app lists for someone else only: in "My recipes", and the same number in every view
function T.newly_learned_recipe_shows_the_windows_number(ns)
  setup(ns)
  GoldIntelData.ext.crafting.houses.horde.rows[1].k = { 2 }
  GoldIntelData.markets.horde.recipes[1] = nil
  local by, pg = page(ns)
  expect(by[1] and by[1].p == ns.recipeProfit(1), "my recipes")
  pg.mineChip:Click()
  by = page(ns)
  expectEq(by[1].p, (ns.recipeProfit(1)), "everyone's")
  ns.shell.settings().tabCraft = nil
  ns.tabCraft.state.mine = true
end

function T.old_prices_look_old(ns)
  setup(ns)
  GoldIntelData.markets.horde.recipes = {}
  GoldIntelData.markets.horde.t = MOCK.time - 5 * 86400
  GoldIntelData.ext.crafting.houses.horde.rows = {}
  kept(ns, { [11] = 800 }, 60)
  local by, pg = page(ns)
  expect(by[1].st == 1 and not by[1].fromScan and pg.craftScans == 0, "one new price among old ones isn't a scan row")
  local text = strip(table.concat(pg.crafts:Snapshot().rows[1], " "))
  expect(text:find("In game", 1, true) and not text:find("Scan", 1, true), text)
  ns.craftMatsToCart("x", by[1].m, by[1].unpriced, 1, "horde")
  expect(contains(MOCK.printed, "Limits set from old prices, check them first: Herb"), "the cart says so")
end

function T.a_scan_over_12_hours_old_changes_nothing(ns)
  setup(ns)
  GoldIntelData.markets.horde.t = MOCK.time - 48 * 3600
  kept(ns, { [10] = 1, [11] = 9000 }, 13 * 3600)
  expectEq(page(ns)[1].p, 700)
end

-- random prices, ages and gaps: the two windows never disagree
function T.the_two_windows_never_disagree(ns)
  setup(ns)
  local seed = 7
  local function rnd(n) seed = (seed * 1103515245 + 12345) % 2147483648; return math.floor(seed / 65536) % n + 1 end
  local scans = 0
  for _ = 1, 150 do
    local p = {}
    for _, id in ipairs({ 10, 11, 12, 13 }) do if rnd(3) > 1 then p[id] = rnd(2000) end end
    kept(ns, p, rnd(15) * 3600 - 3000)
    local by, pg = page(ns)
    for rid = 1, 3 do
      local profit, _, cost = ns.recipeProfit(rid, "horde")
      expectEq(by[rid] and by[rid].p, profit, "recipe " .. rid)
      if profit then expectEq(by[rid].c, cost, "cost " .. rid) end
    end
    scans = scans + pg.craftScans
    ns.toggleUI()
  end
  expect(scans > 20, "the random runs did use scan prices: " .. scans)
end

local function cart()
  local q = {}
  for _, c in ipairs(GoldIntelDB.cartAdd or {}) do q[c.id] = c end
  return q
end
local function pick(n) _G.GoldIntelMenu.rows[n + 1]:Click() end       -- row 1 is the title

function T.right_click_on_blizzards_row_fills_the_cart(ns)
  setup(ns)
  kept(ns, { [10] = 60, [11] = 800 }, 300)
  local row = CreateFrame("Button")
  local rid = 1
  local node = { GetData = function() return { recipeInfo = { recipeID = rid, name = rid == 1 and "App Elixir" or "No Price" } } end }
  GoldIntelDB.settings.profTags = false                                  -- works with the profit tags off too
  ns.tagRecipeRow(row, node)
  local calls = #MOCK.calls
  row._scripts.OnMouseUp(row, "LeftButton"); advance(0.1)
  expect(not (_G.GoldIntelMenu and _G.GoldIntelMenu.items and _G.GoldIntelMenu:IsShown()), "left click: Blizzard's")
  row._scripts.OnMouseUp(row, "RightButton"); advance(0.1)
  expectEq(_G.GoldIntelMenu.items[1].text, "App Elixir")
  pick(2)                                                                -- 5 crafts
  local c = cart()
  expect(c[10].q == 10 and c[10].max == 63 and c[10].at == "horde" and c[10].g == "craft", "10 herbs, at most 5% over the scan's price")
  expect(c[30] and c[30].q == 5 and c[30].max == 5 and c[30].g == "craft", "the vendor's vial too, at up to the vendor's price")
  expect(contains(MOCK.printed, "Vendor materials for 5x App Elixir, in your cart at up to the vendor's price; if the AH has none that cheap, buy them from a vendor %(then remove their cart lines%): 5x Vial"), "and where else to get it")
  row._scripts.OnMouseUp(row, "RightButton"); advance(0.1); pick(1)
  expectEq(cart()[10].q, 12, "a second add goes on top")
  expectEq(#MOCK.calls, calls, "no AH request")
  -- the row is reused for another recipe: the click reads the new one; its unpriced material is named, not bought blind
  rid = 3
  ns.tagRecipeRow(row, node)
  row._scripts.OnMouseUp(row, "RightButton"); advance(0.1); pick(1)
  c = cart()
  expect(c[13] == nil and c[10].q == 15, "only the priced one")
  expect(contains(MOCK.printed, "Not added, no current price known for them here: Rare Herb"), "and it says so")
  -- a category header in the same row: nothing
  ns.tagRecipeRow(row, { GetData = function() return {} end })
  _G.GoldIntelMenu:Hide()
  row._scripts.OnMouseUp(row, "RightButton"); advance(0.1)
  expect(not _G.GoldIntelMenu:IsShown(), "no recipe: no menu")
end

-- Blizzard's own right-click menu (favorites) stays usable: ours opens under it and covers nothing
function T.blizzards_menu_is_not_covered(ns)
  setup(ns)
  local theirs = CreateFrame("Frame")
  theirs.GetLeft = function() return 400 end
  theirs.GetBottom = function() return 300 end
  Menu = { GetManager = function() return { GetOpenMenu = function() return theirs end } end }
  local row = CreateFrame("Button")
  ns.tagRecipeRow(row, { GetData = function() return { recipeInfo = { recipeID = 1, name = "App Elixir" } } end })
  row._scripts.OnMouseUp(row, "RightButton"); advance(0.1)
  local p, rel, rp, x, y = _G.GoldIntelMenu:GetPoint()
  -- under Blizzard's, but placed on the screen: when a press closes Blizzard's menu, ours doesn't move with it
  expect(rel == UIParent and p == "TOPLEFT" and rp == "BOTTOMLEFT" and x == 400 and y == 298 and _G.GoldIntelMenu:IsShown(), "under Blizzard's")
  expect(ns.recipeMenuDiag.blizzard, "noted for /gi diag")
  -- the press on our line: Blizzard's menu closes (its frame moves away), ours stays and adds the materials
  theirs.GetLeft, theirs.GetBottom = function() return nil end, function() return nil end
  function _G.GoldIntelMenu:IsMouseOver() return true end
  fire("GLOBAL_MOUSE_DOWN")
  _G.GoldIntelMenu.rows[2]:Click()
  expect(GoldIntelDB.cartAdd and #GoldIntelDB.cartAdd == 2 and ns.recipeMenuDiag.clicks == 1, "added: herb and vial")
  row._scripts.OnMouseUp(row, "RightButton"); advance(0.1)
  Menu = nil
  function _G.GoldIntelMenu:IsMouseOver() return true end
  fire("GLOBAL_MOUSE_DOWN")
  expect(_G.GoldIntelMenu:IsShown(), "a press on it keeps it")
  function _G.GoldIntelMenu:IsMouseOver() return false end
  fire("GLOBAL_MOUSE_DOWN")
  expect(not _G.GoldIntelMenu:IsShown(), "a press elsewhere closes it")
end

-- the tab's Mats button and the window's menu add the same thing
function T.both_places_add_the_same_materials(ns)
  setup(ns)
  for _, scan in ipairs({ false, true }) do
    if scan then kept(ns, { [10] = 60, [11] = 800 }, 300) end
    GoldIntelDB.cartAdd = nil
    ns.craftMatsToCart("x", page(ns)[1].m, nil, 5, "horde")
    local a = cart()[10]
    GoldIntelDB.cartAdd = nil
    ns.craftMatsToCart("x", (ns.recipeMats(1, "horde")), nil, 5, "horde")
    local b = cart()[10]
    expect(a.q == b.q and a.max == b.max and a.max == (scan and 63 or 105), "same line: " .. a.max .. " / " .. b.max)
    ns.toggleUI()
  end
end

-- one cart line, one limit: neither a flip nor another craft ends up paying more than it was worked out at
function T.a_shared_material_keeps_the_lower_limit(ns)
  setup(ns)
  ns.cartAddLocal(10, 20, 60, "horde", "flip", 100)
  ns.cartAddForCraft(10, 10, 105, "horde")
  local c = cart()[10]
  expect(c.q == 30 and c.max == 60 and c.g == "flip", "the flip's limit stands")
  expect(contains(MOCK.printed, "The lower limit, "), "and chat says so")
  ns.cartAddForCraft(10, 5, 53, "horde")
  expect(cart()[10].q == 35 and cart()[10].max == 53, "a lower one wins")
end

-- the app priced it with a part you make, which its capped list doesn't carry: not "no price known"
function T.a_part_to_make_is_named_as_one(ns)
  setup(ns)
  GoldIntelData.markets.horde.recipes[3] = "400,50,12"
  ns.char().recipes[3].reagents[1][2] = 2
  local mats, unpriced = ns.recipeMats(3, "horde")
  expect(#unpriced == 1 and unpriced[1] == 13, "nothing of yours makes it: no price known, not a part to make")
  ns.char().recipes[4] = { name = "Rare Herb Maker", prof = "Alchemy", reagents = { { 10, 1 } }, out = 13 }
  mats, unpriced = ns.recipeMats(3, "horde")
  expectEq(#unpriced, 0)
  ns.craftMatsToCart("No Price", mats, unpriced, 5, "horde")
  expect(contains(MOCK.printed, "Make these yourself first: 10x Rare Herb") and cart()[13] == nil)
end

-- searching an item yourself never brings the app's older profit back over what you just saw
function T.your_own_search_counts_like_a_scan(ns)
  setup(ns)
  kept(ns, { [11] = 450 }, 300)
  ns.data.seen(11, 90, "horde")
  local p, est = ns.recipeProfit(1)
  expect(est and p < 0, "the output sells for 90c: " .. tostring(p))
  GoldIntelDB.atr = nil
  expect((ns.recipeProfit(1)) == p, "with no scan at all too")
  expect(strip(table.concat((select(2, page(ns))).crafts:Snapshot().rows[1], " ")) ~= "", "drawn")
  ns.live.min[11] = nil
  ns.data.seen(10, 300, "horde")
  p, est = ns.recipeProfit(1)
  expectEq(est and p, math.floor(950 * 900 / 950) - (2 * 300 + 5), "a dearer material")
  ns.toggleUI()
  local by, pg = page(ns)
  expectEq(by[1].p, p)
  local all = {}
  for _, r in ipairs(pg.crafts:Snapshot().rows) do all[#all + 1] = table.concat(r, " ") end
  expect(strip(table.concat(all, "\n")):find("Search", 1, true), "marked Search")
end

-- the output is sold out (only a median in the app's file): the app's sell chance still counts
function T.sold_out_output_keeps_the_sell_chance(ns)
  setup(ns)
  GoldIntelData.markets.horde.items[11] = ",,9,1000,,M"
  GoldIntelData.markets.horde.recipes[1] = "200,-60,11"
  kept(ns, { [10] = 60, [11] = 1000 }, 300)
  local b = ns.recipeBreakdown(1, "horde")
  expect(b.sell and b.sell < 0.2, "sell " .. tostring(b.sell))
end

function T.a_finished_cart_line_takes_the_new_limit(ns)
  setup(ns)
  local c = ns.cartAddForCraft(10, 10, 53, "horde")
  GoldIntelDB.cartBought = { [c.k] = 10 }
  ns.cartAddForCraft(10, 10, 105, "horde")
  expect(cart()[10].q == 20 and cart()[10].max == 105)
end

function T.tooltip_net_uses_your_own_search(ns)
  setup(ns)
  GoldIntelData.markets.horde.items[11] = "500,500,9,500,"
  ns.data.seen(11, 110, "horde")
  advance(60)
  kept(ns, { [11] = 105 }, 5)
  local text = {}
  for _, l in ipairs(ns.tooltipLines(11, 1)) do text[#text + 1] = type(l) == "table" and (tostring(l[1]) .. " " .. tostring(l[2])) or tostring(l) end
  text = strip(table.concat(text, "\n"))
  expect(text:find("your search", 1, true) and not text:find("4s 75c", 1, true), text)
end

-- 800 known recipes, all priced from the scan: one recount stays cheap, and a refresh in between costs nothing
function T.many_recipes_stay_fast(ns)
  setup(ns)
  kept(ns, { [10] = 60, [11] = 800 }, 300)
  local recs = ns.char().recipes
  for i = 1000, 1799 do recs[i] = { name = "R" .. i, prof = "Alchemy", reagents = { { 10, 2 }, { 30, 1 }, { 10, 1 }, { 10, 4 } }, out = 11 } end
  local _, pg = page(ns)
  local list = pg.craftList
  ns.shell.refresh()
  expect(pg.craftList == list, "cached")
  advance(11)
  local t0 = os.clock()
  ns.shell.refresh()
  print(string.format("  perf: Crafting tab recount, 800 recipes: %.1f ms CPU", (os.clock() - t0) * 1000))
  expect(pg.craftList ~= list)
end

-- A vendor also sells a material the AH is pricing: the cart never pays more than the vendor would
function T.ah_material_limit_never_above_the_vendor(ns)
  setup(ns)
  GoldIntelData.vendor[10] = 62                                 -- the herb: AH 60 (limit 63), a vendor sells it at 62
  local mats = ns.recipeMats(1, "horde")
  ns.craftMatsToCart("App Elixir", mats, {}, 1, "horde")
  local c = {}
  for _, l in ipairs(GoldIntelDB.cartAdd or {}) do c[l.id] = l end
  expectEq(c[10].max, 62, "capped at the vendor's price")
  -- a vendor material whose price is unknown is named, never added without a limit
  GoldIntelDB.cartAdd = {}
  ns.craftMatsToCart("Test", { { 99, 2, nil, 1 } }, {}, 1, "horde")
  expect(#GoldIntelDB.cartAdd == 0 and contains(MOCK.printed, "buy them from a vendor %(then remove their cart lines%): 2x"), "named, not added")
end

return T

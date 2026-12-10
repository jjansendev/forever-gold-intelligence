-- In-game trust (GI-004, GI-040; audit trust.md TRU-006..009, 014, 016): the addon uses the app's
-- exported resale value, verdict, confidence, age, basis and flags instead of its own median logic.
-- Cases A-E from the audit's scratch/trust/lua/drive.lua, in the new file format (vm = 1) and in an
-- older file without trust fields. All prices SYNTHETIC.
local T = {}

-- new-format rows: mv,min,dpd,med,sig,code,lo,cf,days,ag,rs (blank code/cf/days/demand letter = markets.tr)
function T._data()
  return { v = 2, vm = 1, t = MOCK.time - 60, vendor = {},
    cart = { { k = "c1", id = 2772, q = 5, max = 450, at = "horde", to = "neutral", s = 1500, g = "cross",
               cf = 40, ag = 30, fl = "fo", vd = "!" } },
    markets = {
      horde = { t = MOCK.time - 1800, cur = 1, tr = { c = "", cf = 60, days = 10, dt = "r" },
        items = {
          [2772] = "500,480,50,1500,,f!,40",                 -- A: crash, market 5s, 10-day median 15s
          [2589] = "1200,1100,40,1300,,,30",                 -- a healthy item
          [4306] = ",,50,1500,,Ms!,40,20,10,840,1500",        -- C: no current price, median 15s, 14 h old
          [3575] = "500,500,0,500,A,Mt2l?,,20",               -- E: 2 listings at 5,000g -> the median (5s)
          [2318] = "1100,950,12,1000,,t2p?,6g,45,3",          -- thin, 3 days of history
        },
        deals = { { id = 2589, n = "Linen Cloth", b = 700, u = 20, s = 1200, p = 5000, pv = 1, cf = 31, ag = 30, fl = "p", vd = "?" },
                  { id = 2318, n = "Leather", b = 600, u = 5, s = 1000, p = 1500, cf = 70, ag = 30, fl = "" } },
        cross = {}, watch = {},
        shopping = { { id = 2772, q = 10, max = 500, src = "AH", cf = 40, ag = 30, fl = "f", vd = "!" } },
        recipes = { [100] = "1000,500,2318,45,Mp?,30", [101] = "200,50,2589" } },
      neutral = { t = MOCK.time - 3600, cur = 1, tr = { c = "", cf = 55, days = 10, dt = "r" },
        items = {
          [2772] = "2000,1900,5,3000,,f!,3",                 -- D: Neutral falling (2000 vs a 30s median)
          [2589] = "2000,1900,8,2100,,,5",
        }, deals = {}, watch = {} },
    } }
end

local function setup()
  for id, i in pairs({ [2772] = { "Iron Ore", 50 }, [2589] = { "Linen Cloth", 13 }, [4306] = { "Silk Cloth", 150 },
                       [3575] = { "Iron Bar", 20 }, [2318] = { "Light Leather", 10 } }) do
    MOCK.items[id] = { name = i[1], sell = i[2], stack = 20 }
    GoldIntelDB.items[id] = { name = i[1], sell = i[2], stack = 20 }
  end
  GoldIntelDB.settings.sniperMinProfit = 100
end

local function tip(ns, id)
  local all = {}
  for _, l in ipairs(ns.tooltipLines(id)) do all[#all + 1] = l[1] .. "=" .. tostring(l[2]) end
  return (table.concat(all, "\n"):gsub("|c%x%x%x%x%x%x%x%x", ""):gsub("|r", ""))
end

function T.parses_trust_fields_with_house_defaults(ns)
  local D = ns.data
  local e = D.item(2772, "horde")
  expect(e.trust and e.basis == "live" and e.flags.falling and e.vd == "no", "crash row: live, falling, don't")
  expectEq(e.lo, 40); expectEq(e.dt, "rough", "default demand trust"); expectEq(e.conf, 0.6, "default confidence")
  expectEq(e.days, 10, "default days")
  local c = D.item(4306, "horde")
  expect(c.basis == "median" and c.flags.stale and c.rs == 1500 and c.ag == 840 and c.conf == 0.2, "stale row")
  local t = D.item(2318, "horde")
  expect(t.flags.thin and t.listings == 2 and t.flags.provisional and t.days == 3 and t.dt == "good", "thin, 3 days")
  local ok = D.item(2589, "horde")
  expect(ok.vd == "ok" and ok.basis == "live" and next(ok.flags) == nil, "blank code = the house default (live, ok)")
end

-- A: a falling market gives no resale snipe (it used to be "resale profit" on the 15s median)
function T.case_A_falling_market_no_snipe(ns)
  setup()
  expect(ns.snipeValue(2772, 250, 20) == nil, "falling here and at Neutral: no snipe")
  local s = tip(ns, 2772)
  expect(s:find("Caution=falling market", 1, true) and s:find("no resale advice", 1, true), s)
  expect(s:find("10-day median=", 1, true), "N-day median label: " .. s)
  expect(not s:find("30-day", 1, true), "never '30-day': " .. s)
end

-- C: no current price: no snipe, the tooltip says so and shows the median's real age
function T.case_C_stale_no_snipe_and_labels(ns)
  setup()
  expect(ns.snipeValue(4306, 500, 20) == nil, "median-only (stale) price: no snipe")
  local s = tip(ns, 4306)
  expect(s:find("Market value=no current price", 1, true), s)
  expect(s:find("Resale value=~", 1, true) and s:find("Caution=no current price", 1, true), s)
  expect(s:find("Confidence=Low 20% · stale · median 14h", 1, true), "per-row confidence and age: " .. s)
end

-- the house's newest scan is always shown, with a warning when it isn't current (TRU-014)
function T.stale_house_header_always_has_the_scan_time(ns)
  setup()
  GoldIntelData.markets.horde.cur = 0
  GoldIntelData.markets.horde.t = MOCK.time - 14 * 3600
  local s = tip(ns, 2589)
  expect(s:find("Horde AH, 14 h ago (no current scan)", 1, true), s)
  expect(ns.data.noCurrentScan("horde"), "flag")
end

-- D: the other house is falling: no flip snipe, and "Flip there" says why instead of a profit
function T.case_D_other_house_falling_no_flip(ns)
  setup()
  ns.data.seen(2772, 300, "horde")
  local s = tip(ns, 2772)
  expect(s:find("Flip there=not advised: falling market", 1, true), s)
  expect(not s:find("Flip there=+", 1, true), "no profit shown: " .. s)
  local v = ns.snipeValue(2772, 300, 20)
  expect(v == nil, "no flip to a falling Neutral market")
end

-- E: a lone sky-high listing is never the value: the verdict and the snipe use the median, "(2 listings)"
function T.case_E_lone_listing_guarded(ns)
  setup()
  local s = tip(ns, 3575)
  expect(s:find("Market value=5s (2 listings)", 1, true), s)
  local v = ns.data.verdict(3575, "horde")
  expect(v.auction and v.net == 475 and v.text:find("^~ Auction it") and v.text:find("lone high listing", 1, true), v.text)
  expect(ns.snipeValue(3575, 200, 20) == nil, "no sales: no snipe")
end

function T.caution_snipe_is_marked_with_reason(ns)
  setup()
  local v = ns.snipeValue(2318, 500, 20)
  expect(v and v.kind == "resale" and v.profit == math.floor(1100 * 0.95 - 500) and v.caution, "resale on the app's value, caution")
  expect(v.why:find("thin market (2 listings)", 1, true) and v.why:find("only 3 days of history", 1, true), v.why)
  local ok = ns.snipeValue(2589, 600, 20)
  expect(ok.kind == "flip" and ok.profit == math.floor(2000 * 0.85 - 600) and not ok.caution, "a solid flip")
  local s = tip(ns, 2318)
  expect(s:find("3-day median=", 1, true) and s:find("Est. sales=~12/day (at least ~6, trust good)", 1, true), s)
end

function T.sniper_rows_show_badge_and_caution(ns)
  setup()
  ns.sniper.byId[2318] = { id = 2318, price = 500, qty = 3, kind = "resale", profit = 545, max = 800, where = "here", sellAt = 1100,
                           t = ns.now(), caution = true, why = "thin market (2 listings)", conf = 0.45, age = 1800, basis = "live" }
  ns.sniper.hits = { ns.sniper.byId[2318] }
  local r = ns.sniperRows()[1]
  expect(r.left:find("^~ ") and r.right:find("45%", 1, true) and r.note:find("Caution: thin market", 1, true), r.left .. " | " .. r.right .. " | " .. r.note)
end

function T.buy_lists_carry_confidence_and_age(ns)
  setup()
  local deals = ns.ahRows("Deals")
  expect(deals[1].left:find("^~ ") and deals[1].right:find("31%", 1, true) and deals[1].note:find("short price history", 1, true),
         deals[1].left .. " | " .. deals[1].right .. " | " .. tostring(deals[1].note))
  expect(not deals[2].left:find("^~") and deals[2].right:find("High 70% · live 31m", 1, true) and deals[2].note == nil, deals[2].right)
  local shop = ns.ahRows("Shopping")
  local cart, list
  for _, r in ipairs(shop) do
    if r.cart then cart = r elseif r.id and not r.header then list = r end
  end
  expect(cart and cart.left:find("^~ ") and cart.note:find("Don't trust this price: falling market", 1, true)
         and cart.note:find("costs more than your max", 1, true), cart and cart.note)
  expect(list and list.left:find("^~ ") and list.right:find("40%", 1, true), list and list.right)
end

function T.recipe_rows_carry_confidence(ns)
  local r = ns.data.recipe(100, "horde")
  expect(r.conf == 0.45 and r.basis == "median" and r.vd == "caution" and r.flags.provisional, "recipe trust")
  local old = ns.data.recipe(101, "horde")
  expect(old.cost == 200 and old.conf == nil, "older recipe rows still read")
end

function T.resale_decisions_use_the_apps_cut(ns)
  setup()
  GoldIntelData.fees = { cut = { horde = 0.1, neutral = 0.15, alliance = 0.05 } }
  local v = ns.snipeValue(2318, 500, 20)
  expectEq(v.profit, math.floor(1100 * 0.9 - 500), "resale after the app's cut (fees.py via D.cutRate)")
  expectEq(ns.data.verdict(3575, "horde").net, 450, "verdict after the app's cut")
end

function T.badge_colours(ns)
  local D = ns.data
  local _, plain, col = ns.trustBadge({ conf = 0.8, age = 600, basis = "live", vd = "ok" })
  expect(plain == "High 80% · live 10m" and col == D.BADGE_GOOD, plain)
  _, plain, col = ns.trustBadge({ conf = 0.4, age = 13 * 3600, basis = "median", vd = "caution" })
  expect(plain == "Medium 40% · stale · median 13h" and col == D.BADGE_WARN, plain)  -- past 12 h: keeps its word, "stale"
  _, plain, col = ns.trustBadge({ conf = 0.9, age = 3 * 86400, basis = "live", vd = "ok" })
  expect(plain == "High 90% · stale · last scan 3d" and col == D.BADGE_WARN, plain) -- stale live data: "last scan", capped amber
  _, plain, col = ns.trustBadge({ conf = 0.2, age = 3 * 86400, basis = "live", vd = "ok" })
  expect(plain == "Low 20% · stale · last scan 3d" and col == D.BADGE_BAD, plain)   -- a stale Low stays red (M1)
  _, plain, col = ns.trustBadge({ age = 3 * 86400, basis = "median", vd = "ok" })
  expect(plain == "stale · median 3d" and col == D.BADGE_WARN, plain)               -- no figure: no word, still stale
  _, plain, col = ns.trustBadge({ conf = 0.5, age = 600, basis = "live", vd = "ok" })
  expect(plain == "Medium 50% · live 10m" and col == D.BADGE_WARN, plain)         -- the dashboard's Medium (0.40-0.69)
  _, plain, col = ns.trustBadge({ conf = 0.36, age = 600, basis = "live", vd = "ok" })
  expect(plain == "Low 36% · live 10m" and col == D.BADGE_BAD, plain)             -- Low reads red, as on the web
  _, _, col = ns.trustBadge({ conf = 0.4, age = 60, basis = "live", vd = "no" })
  expectEq(col, D.BADGE_BAD)
end

return T

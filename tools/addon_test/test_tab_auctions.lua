-- My auctions & trackers tab (TabAuctions.lua, P5-05): the app's rows merged with the live AH state,
-- labelled by source; one AH request per press; watch / unwatch / tracker removals queued for the app.
local T = {}

local function sec()
  local t = MOCK.time - 1800
  return { v = 1, t = t,
    mine = { rows = {
      { id = "a:1:501", item = 2589, n = "Linen Cloth", ch = "Tester", h = "horde", aid = 501, q = 20, u = 150, b = 3000,
        st = "a", seen = t - 3600, cn = 140, ep = 400, net = 2850, cf = 80, fl = "" },
      { id = "a:1:509", item = 2772, n = "Iron Ore", ch = "Tester", h = "horde", aid = 509, q = 5, u = 520, st = "a", seen = t - 3600 },
      { id = "a:2:700", item = 2772, n = "Iron Ore", ch = "Alt", h = "neutral", aid = 700, q = 1, u = 600, st = "a", uc = 1, ub = 50,
        seen = t - 7200, cf = 40, fl = "Mt2" },
      { id = "a:1:503", item = 4306, n = "Silk Cloth", ch = "Tester", h = "horde", aid = 503, q = 2, u = 900, st = "s", net = 1710,
        seen = t - 600 },
    }, total = 6 },
    sum = { active = 4, undercut = 1, lv = 9000, sw = 1710, ep = 400 },
    sales = { rows = { { id = "s:2589", item = 2589, n = "Linen Cloth", sold = 40, net = 5000, avg = 130, exp = 2, st = 0.95 } } },
    stot = { sold = 40, net = 5000, exp = 2, st = 0.95, days = 30 },
    hist = { rows = { { id = "m:1", item = 2589, n = "Linen Cloth", k = "sale", q = 20, g = 2600, net = 2470, at = t - 86400, ch = "Tester" } } },
    track = { rows = { { id = "f:2772", item = 2772, n = "Iron Ore", k = "flip", q = 6, c = 400, ep = 300, rp = 120, ru = 4 } } },
    tsum = { flip = { profit = 120, units = 4, oe = 300 }, days = 60 },
    watch = { rows = { { id = "w:forever.us.pvp.horde:4306", item = 4306, n = "Silk Cloth", m = "forever.us.pvp.horde", h = "horde",
                         v = 880, lv = 1, ob = t - 600, cf = 70, fl = "" } } },
    done = { "old-1" } }
end

function T._data()
  return { v = 2, vm = 1, t = MOCK.time, vendor = {}, app = "http://127.0.0.1:9999",
    markets = { horde = { id = "forever.us.pvp.horde", t = MOCK.time - 600, cur = 1,
                          items = { [2589] = "120,110,40,130,", [2772] = "500,480,10,520,", [4306] = "900,880,5,900," },
                          deals = {}, cross = {}, toVendor = {}, vendorFlips = {}, shopping = {}, watch = {}, recipes = {} } },
    ext = { v = 1, auctions = sec() } }
end

local function setup()
  MOCK.items[2589] = { name = "Linen Cloth", sell = 13, stack = 20 }
  MOCK.items[2772] = { name = "Iron Ore", sell = 50, stack = 20 }
  MOCK.items[4306] = { name = "Silk Cloth", sell = 150, stack = 20 }
  GoldIntelDB.settings.ui = { guideDone = true }
end
local function strip(s) return (tostring(s or ""):gsub("|c%x%x%x%x%x%x%x%x", ""):gsub("|r", "")) end
local function page(ns) return ns.shell.page("TabAuctions") end
-- the mock shows one line per table (GetHeight is 20): scroll the row with this id into it
local function lineFor(ns, view, id)
  local tb = page(ns).views.list[view]
  if tb.dirty then tb:Rebuild() end
  for i, d in ipairs(tb.view) do
    if d.id == id then tb.offset = i - 1; tb:Refresh(); return tb.lines[1] end
  end
end
local function rowsById(ns)
  local out = {}
  for _, r in ipairs((ns.tabAuctions.mineRows(GoldIntelData.ext.auctions))) do out[r.id] = r end
  return out
end
local function count(prefix)
  local n = 0
  for _, c in ipairs(MOCK.calls) do if c:sub(1, #prefix) == prefix then n = n + 1 end end
  return n
end

function T.app_rows_alone_are_labelled_by_their_age(ns)
  setup()
  ns.toggleUI("TabAuctions")
  local snap = ns.tabs.snapshot("TabAuctions")
  expectEq(snap.state, "ok")
  expect(snap.header:find("top 4 of 6", 1, true) and snap.header:find("app$"), snap.header)
  local t = snap.tables[1]
  expectEq(strip(t.rows[1][1]), "Iron Ore", "undercut first (the app's)")
  expect(strip(t.rows[1][4]):find("^undercut"), t.rows[1][4])
  expectEq(strip(t.rows[#t.rows][4]), "sold", "sold last")
  for _, r in ipairs(t.rows) do expect(not strip(r[6]):find("live"), "nothing is live with the AH closed") end
  expectEq(snap.bar.main, "Save now", "AH closed: Save now")
  expect(strip(page(ns).sum:GetText()):find("4 active, 1 undercut %(app%)"), page(ns).sum:GetText())
end

function T.live_auctions_merge_with_the_app_and_say_so(ns)
  setup()
  fire("AUCTION_HOUSE_SHOW")
  ns.toggleUI("TabAuctions")
  expectEq(ns.tabs.snapshot("TabAuctions").bar.main, "Read my auctions", "first: ask the AH for your auctions")
  local n = #MOCK.calls
  _G.GoldIntelFrame.bar.main:Click()
  expectEq(#MOCK.calls - n, 1, "one request")
  expectEq(MOCK.calls[#MOCK.calls], "QueryOwnedAuctions")
  -- the AH answers: 501 (still listed, at another price than the app had), 502 (posted since the app's data);
  -- 509 is gone (sold, expired or cancelled since)
  MOCK.owned = { { auctionID = 501, itemKey = { itemID = 2589 }, quantity = 20, buyoutAmount = 145, status = 0 },
                 { auctionID = 502, itemKey = { itemID = 2772 }, quantity = 5, buyoutAmount = 520, status = 0 } }
  fire("OWNED_AUCTIONS_UPDATED")
  ns.shell.refresh()
  local r = rowsById(ns)
  expect(r["a:1:501"].src == "live" and r["a:1:501"].u == 145 and r["a:1:501"].au == 150, "live price, the app's kept for the tooltip")
  expectEq(r["a:1:501"].ep, 400, "the app's numbers stay on the merged row")
  expectEq(r["a:1:509"].src, "gone")
  expect(r["live:502"] and r["live:502"].src == "new" and r["live:502"].ch == "Tester", "posted since: new")
  expectEq(r["a:2:700"].src, "app", "another character's auction stays the app's")
  expectEq(r["a:1:503"].state, "sold")
  local snap = ns.tabs.snapshot("TabAuctions")
  expect(snap.header:find("live %+ app"), snap.header)
  expect(strip(page(ns).sum:GetText()):find("live here: 2 auctions"), page(ns).sum:GetText())
  expect(snap.bar.main:find("^Check next"), "nothing checked yet: " .. tostring(snap.bar.main))
end

function T.cancel_only_the_row_cancel_next_would_and_one_request(ns)
  setup()
  fire("AUCTION_HOUSE_SHOW")
  ns.toggleUI("TabAuctions")
  MOCK.owned = { { auctionID = 501, itemKey = { itemID = 2589 }, quantity = 20, buyoutAmount = 150, status = 0 } }
  fire("OWNED_AUCTIONS_UPDATED")
  press(ns.ah.search, 2589)
  MOCK.commodity[2589] = { { unitPrice = 120, quantity = 10 }, { unitPrice = 150, quantity = 20, numOwnerItems = 1 } }
  fire("COMMODITY_SEARCH_RESULTS_UPDATED", 2589)
  ns.shell.refresh()
  local r = rowsById(ns)["a:1:501"]
  expect(r.cancel and r.repost == 120 and r.state == "undercut", "undercut live, your rules repost at 120")
  expect(strip(ns.tabs.snapshot("TabAuctions").bar.main):find("^Cancel Linen Cloth"), "the bar offers Cancel next")
  local gone = lineFor(ns, 1, "a:1:509")                 -- (the mock has one line: each lineFor scrolls it)
  expect(gone and not gone.buttons[1].enabled, "nothing to cancel on a gone row")
  local line = lineFor(ns, 1, "a:1:501")
  expect(line and line.buttons[1].enabled, "Cancel enabled on that row")
  MOCK.calls = {}
  line.buttons[1]:Click()
  expectEq(#MOCK.calls, 1, "one press, one request")
  expectEq(MOCK.calls[1], "CancelAuction 501")
  ns.shell.refresh()
  line = lineFor(ns, 1, "a:1:501")
  expect(not line or not line.buttons[1].enabled, "not offered again while the AH answers")
  line = line or lineFor(ns, 1, "a:1:509")
  line.buttons[1]:Click()
  expectEq(count("CancelAuction"), 1, "a disabled Cancel sends nothing")
  -- a row click opens the menu: never an AH request
  local n = #MOCK.calls
  local any = lineFor(ns, 1, "a:2:700")
  any:GetScript("OnClick")(any, "LeftButton")
  expectEq(#MOCK.calls, n, "row click: no AH request")
end

function T.check_is_one_search_and_only_at_the_rows_house(ns)
  setup()
  fire("AUCTION_HOUSE_SHOW")
  ns.toggleUI("TabAuctions")
  local other = lineFor(ns, 1, "a:2:700")
  expect(not other.buttons[2].enabled, "Check: only for rows at the house you stand at (this one is Neutral)")
  local here = lineFor(ns, 1, "a:1:509")
  expect(here.buttons[2].enabled, "a Horde row at the Horde AH")
  MOCK.calls = {}
  here.buttons[2]:Click()
  expectEq(count("SendSearchQuery"), 1, "one search")
  expectEq(#MOCK.calls, 1, "and nothing else")
end

function T.watch_unwatch_and_tracker_removal_are_queued_then_pruned(ns)
  setup()
  ns.toggleUI("TabAuctions")
  local TA = ns.tabAuctions
  TA.select(5)
  local w = lineFor(ns, 5, "w:forever.us.pvp.horde:4306")
  local n = #MOCK.calls
  w.buttons[1]:Click()                                    -- Unwatch: a mark, queued
  expectEq(#MOCK.calls, n, "no AH request")
  local q = GoldIntelDB.tabReq
  expect(#q == 1 and q[1].op == "unwatch" and q[1].id == 4306 and q[1].m == "forever.us.pvp.horde" and q[1].k, "queued")
  ns.shell.refresh()
  w = lineFor(ns, 5, "w:forever.us.pvp.horde:4306")
  expect(not w.buttons[1].enabled, "not twice")
  TA.watch(2589)                                          -- from a row menu: Watch at this house
  ns.shell.refresh()
  local snap = ns.tabs.snapshot("TabAuctions").tables[5]
  local pend
  for _, r in ipairs(snap.rows) do if r[1] == "Linen Cloth" then pend = strip(r[3]) end end
  expectEq(pend, "at save", "a pending watch shows until the app has it")
  expect(strip(page(ns).sum:GetText()):find("2 changes at your next save"), page(ns).sum:GetText())
  -- tracker: Remove -> a reason -> queued (all the held units)
  TA.select(4)
  local tr = lineFor(ns, 4, "f:2772")
  tr.buttons[1]:Click()
  expect(GoldIntelMenu and GoldIntelMenu:IsShown(), "the reasons menu")
  TA.removeFromTracker(tr.data, "used")
  local last = GoldIntelDB.tabReq[#GoldIntelDB.tabReq]
  expect(last.op == "remove" and last.tr == "flip" and last.q == 6 and last.why == "used", "removal queued")
  ns.shell.refresh()
  expect(not lineFor(ns, 4, "f:2772").buttons[1].enabled, "one removal at a time")
  -- the app applied two of them: they leave the queue; the third stays (never silently dropped)
  local k1, k3 = GoldIntelDB.tabReq[1].k, GoldIntelDB.tabReq[3].k
  local s = sec()
  s.done = { k1, k3 }
  GoldIntelData.ext.auctions = s
  ns.shell.refresh()
  expectEq(#GoldIntelDB.tabReq, 1, "applied requests pruned")
  expectEq(GoldIntelDB.tabReq[1].op, "watch")
end

function T.history_adds_mail_read_in_game_since_the_apps_data(ns)
  setup()
  local c = ns.char()
  c.sales = { { t = MOCK.time - 4000, rt = MOCK.time - 5000, id = 2589, name = "Linen Cloth", qty = 20, gross = 2600, net = 2470 },   -- before: the app has it
              { t = MOCK.time - 300, rt = MOCK.time - 200, id = 2772, name = "Iron Ore", qty = 5, gross = 2600, cut = 130, net = 2470 } }
  c.returns = { { t = MOCK.time - 100, rt = MOCK.time - 100, id = 4306, name = "Silk Cloth", qty = 2, why = "expired" } }
  ns.toggleUI("TabAuctions")
  ns.tabAuctions.select(3)
  local t = ns.tabs.snapshot("TabAuctions").tables[3]
  expectEq(#t.rows, 3, "the app's row plus two read since")
  local src = {}
  for _, r in ipairs(t.rows) do src[r[1]] = strip(r[6]) .. "/" .. strip(r[2]) end
  expectEq(src["Iron Ore"], "game/sold")
  expectEq(src["Silk Cloth"], "game/expired")
  expectEq(src["Linen Cloth"], "app/sold")
  expect(page(ns).sum:GetText():find("2 read in game"), page(ns).sum:GetText())
end

function T.states_and_a_newer_section(ns)
  setup()
  GoldIntelData.ext.auctions = nil
  ns.toggleUI("TabAuctions")
  expectEq(ns.tabs.snapshot("TabAuctions").state, "missing")
  GoldIntelData.ext.auctions = sec()
  GoldIntelData.ext.auctions.v = 2
  ns.shell.refresh()
  local snap = ns.tabs.snapshot("TabAuctions")
  expect(snap.state == "version" and snap.message:find("update the addon"), tostring(snap.message))
  GoldIntelData.ext.auctions = { v = 1, t = MOCK.time, err = "build failed" }
  ns.shell.refresh()
  expectEq(ns.tabs.snapshot("TabAuctions").state, "error")
end

function T.refresh_reuses_the_rows_until_something_changes(ns)
  setup()
  ns.toggleUI("TabAuctions")
  local s = GoldIntelData.ext.auctions
  local a = ns.tabAuctions.mineRows(s)
  expect(ns.tabAuctions.mineRows(s) == a, "same table: no re-sort")
  fire("AUCTION_HOUSE_SHOW")
  expect(ns.tabAuctions.mineRows(s) ~= a, "rebuilt when the AH opens")
end

return T

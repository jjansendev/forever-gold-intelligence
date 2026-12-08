-- Item stats stubs (format 3): an entry the app acknowledged is cut down to { t, u }; only under an ack
-- that names its database, never what is worn, never in read-only mode, a bounded number per frame; and
-- stubs are dropped when the ack comes from another database, went back in time or asks for a resend.
-- All ids and stats are synthetic.
local T = {}

local function count(t) local n = 0; for _ in pairs(t or {}) do n = n + 1 end; return n end

local function ack(t, dbid, rs)
  GoldIntelDB.savedAt = MOCK.time
  GoldIntelData = GoldIntelData or {}
  GoldIntelData.v, GoldIntelData.markets = 1, GoldIntelData.markets or {}
  GoldIntelData.ack = { [GoldIntelDB.accountKey] = { t = t, skip = {}, db = dbid, rs = rs } }
end

local function entry(i, t)
  return { t = t, u = t + 5, q = 2, c = 4, sc = 2, r = 20, l = 25, e = "INVTYPE_WRIST", a = 40 + i,
           s = { STA = i % 9 + 1, ARM = 40 + i } }
end

local function fill(n, t)
  GoldIntelDB.itemStats = {}
  for i = 1, n do GoldIntelDB.itemStats[(7000 + i) .. "::"] = entry(i, t) end
end

local function walk(ns, per)
  ns.startItemStatsConversion()
  local frames = 0
  while ns.itemStatsConv.active and frames < 200 do ns.convertItemStatsStep(per or 250); frames = frames + 1 end
  return frames
end

local function stubs()
  local n = 0
  for _, e in pairs(GoldIntelDB.itemStats) do if e.s == nil then n = n + 1 end end
  return n
end

function T.only_acked_entries_become_stubs_and_worn_ones_stay_whole(ns)
  local now = MOCK.time
  fill(600, now - 1000)
  for i = 601, 650 do GoldIntelDB.itemStats[(7000 + i) .. "::"] = entry(i, now - 10) end      -- read after the ack
  ns.char().gear = { t = now, items = { { s = 1, id = 7001, link = "|cff1eff00|Hitem:7001::::::::20|h[Helm]|h|r" } } }
  ack(now - 500, "db-A")
  -- a bounded number per frame
  ns.startItemStatsConversion()
  local changed = ns.convertItemStatsStep(250)
  expect(changed <= 250, "bounded per frame")
  expect(stubs() <= 250 and stubs() > 0, "some stubbed in the first frame: " .. stubs())
  walk(ns)
  expectEq(stubs(), 599, "every acknowledged entry but the worn one")
  local e = GoldIntelDB.itemStats["7002::"]
  expectEq(e.t, now - 1000); expectEq(e.u, now - 995)
  expectEq(count(e), 2, "a stub is { t, u }")
  expect(GoldIntelDB.itemStats["7001::"].s and GoldIntelDB.itemStats["7001::"].a == 41, "worn: whole")
  expect(GoldIntelDB.itemStats["7620::"].s, "not acknowledged yet: whole")
  expectEq(GoldIntelDB.account.statsDb, "db-A", "the database the stubs were acknowledged by is remembered")
  expectEq(GoldIntelDB.account.statsT, now - 500)
end

function T.a_stub_still_stops_the_reread_until_the_7_day_rule(ns)
  local now = MOCK.time
  MOCK.items[6100] = { name = "Gear", classID = 4, subclassID = 2, equipLoc = "INVTYPE_WRIST", quality = 2 }
  MOCK.statsByString = { ["item:6100"] = { ITEM_MOD_STAMINA_SHORT = 3 } }
  GoldIntelDB.itemStats = { ["6100::"] = { t = now - 3600, u = now - 3600 } }
  ns.noteItemLink("item:6100")
  expectEq(ns.itemStatsPending(), 0, "fresh stub: not read again")
  expectEq(GoldIntelDB.itemStats["6100::"].u, now, "seen")
  expectEq(ns.itemStatValue(GoldIntelDB.itemStats["6100::"], "ITEM_MOD_STAMINA_SHORT"), nil, "readers cope with a stub")
  expectEq(count(ns.itemStatsLong(GoldIntelDB.itemStats["6100::"])), 0)
  -- older than the re-read window: read again, whole
  GoldIntelDB.itemStats["6101::"] = { t = now - ns.itemStatsRereadS - 5, u = now - 100 }
  MOCK.items[6101] = MOCK.items[6100]
  MOCK.statsByString["item:6101"] = { ITEM_MOD_STAMINA_SHORT = 4 }
  ns.noteItemLink("item:6101")
  expectEq(ns.itemStatsPending(), 1)
  ns.itemStatsStep(50)
  expectEq(GoldIntelDB.itemStats["6101::"].s.STA, 4, "whole again")
end

function T.nothing_is_stubbed_without_an_app_that_names_its_database(ns)
  local now = MOCK.time
  fill(100, now - 1000)
  -- no ack at all (no app)
  walk(ns)
  expectEq(stubs(), 0, "no ack: unchanged")
  -- an older app: the ack has no database id (table form), or is a plain number
  ns.itemStatsConv.complete = false
  ack(now - 500, nil)
  walk(ns)
  expectEq(stubs(), 0, "an ack without a database id: unchanged")
  ns.itemStatsConv.complete = false
  GoldIntelData.ack = { [GoldIntelDB.accountKey] = now - 500 }
  walk(ns)
  expectEq(stubs(), 0, "a number ack: unchanged")
  -- the app asks for a resend: nothing new is stubbed either
  ns.itemStatsConv.complete = false
  ack(now - 500, "db-A", 1)
  walk(ns)
  expectEq(stubs(), 0)
  expectEq(GoldIntelDB.account.statsDb, nil)
end

function T.read_only_mode_stubs_and_drops_nothing(ns)
  local now = MOCK.time
  fill(50, now - 1000)
  GoldIntelDB.itemStats["1::"] = { t = now - 1000, u = now - 900 }
  GoldIntelDB.account.statsDb, GoldIntelDB.account.statsT = "db-OLD", now - 600
  ack(now - 500, "db-A")
  ns.readOnly = 9
  walk(ns)
  expectEq(stubs(), 1, "nothing stubbed")
  expectEq(ns.verifyItemStubs(), 0, "nothing dropped")
  expect(GoldIntelDB.itemStats["1::"])
  ns.readOnly = nil
end

function T.another_database_or_a_missing_ack_drops_the_stubs(ns)
  local now = MOCK.time
  local function made()
    fill(40, now - 1000)
    for i = 1, 30 do GoldIntelDB.itemStats[(7000 + i) .. "::"] = { t = now - 1000, u = now - 900 } end
    GoldIntelDB.account.statsDb, GoldIntelDB.account.statsT = "db-A", now - 500
  end
  -- same database, same or later ack: kept
  made(); ack(now - 500, "db-A")
  expectEq(ns.verifyItemStubs(), 0)
  ack(now - 100, "db-A")
  expectEq(ns.verifyItemStubs(), 0)
  expectEq(stubs(), 30)
  -- another database (a new one, another install)
  ack(now - 100, "db-B")
  expectEq(ns.verifyItemStubs(), 30, "all stubs dropped")
  expectEq(count(GoldIntelDB.itemStats), 10, "the whole entries stay")
  expectEq(GoldIntelDB.account.statsDb, nil)
  expectEq(ns.verifyItemStubs(), 0, "once")
  -- the same database, but its ack went back in time (a restored backup)
  made(); ack(now - 900, "db-A")
  expectEq(ns.verifyItemStubs(), 30)
  -- the app says it lacks readings (rs)
  made(); ack(now - 100, "db-A", 1)
  expectEq(ns.verifyItemStubs(), 30)
  -- no ack any more / an older app's ack without an id / a number ack
  made(); GoldIntelData.ack = nil
  expectEq(ns.verifyItemStubs(), 30)
  made(); ack(now - 100, nil)
  expectEq(ns.verifyItemStubs(), 30)
  made(); GoldIntelData.ack = { [GoldIntelDB.accountKey] = now - 100 }
  expectEq(ns.verifyItemStubs(), 30)
  -- and it runs at load, before anything is pruned or stubbed
  made(); ack(now - 100, "db-B")
  local out = ns.applyBounds()
  expectEq(out.itemStubs, 30)
  -- a dropped stub's item is read again at its next sighting
  MOCK.items[7001] = { name = "Gear", classID = 4, subclassID = 2, equipLoc = "INVTYPE_WRIST", quality = 2 }
  MOCK.statsByString = { ["item:7001"] = { ITEM_MOD_STAMINA_SHORT = 6 } }
  ns.noteItemLink("item:7001")
  expectEq(ns.itemStatsPending(), 1, "read again")
  ns.itemStatsStep(50)
  expectEq(GoldIntelDB.itemStats["7001::"].s.STA, 6)
end

function T.stubs_and_conversion_share_one_bounded_walk(ns)
  local now = MOCK.time
  GoldIntelDB.itemStats = {}
  for i = 1, 400 do          -- long keys, half acknowledged
    GoldIntelDB.itemStats[(7000 + i) .. "::"] = { t = (i % 2 == 0) and now - 1000 or now - 10, u = now,
                                                  s = { ITEM_MOD_STAMINA_SHORT = 2 } }
  end
  ack(now - 500, "db-A")
  local frames = walk(ns, 100)
  expectEq(frames, 5, "400 entries at 100 a frame")
  expectEq(stubs(), 200)
  expectEq(GoldIntelDB.itemStats["7001::"].s.STA, 2, "the rest converted to short codes")
  expectEq(ns.itemStatsConv.stubbed, 200); expectEq(ns.itemStatsConv.done, 200)
end

return T

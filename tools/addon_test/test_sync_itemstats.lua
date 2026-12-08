-- Sync Y2/Y3: itemStats in export format 3 (short stat codes, converted gradually, read in both forms)
-- and what the cache keeps (imported + stale readings dropped; the cap evicts imported before pending,
-- never what you wear). All ids and stats are synthetic.
local T = {}

local function count(t) local n = 0; for _ in pairs(t or {}) do n = n + 1 end; return n end

local function ack(t)
  GoldIntelDB.savedAt = MOCK.time
  GoldIntelData = GoldIntelData or {}
  GoldIntelData.v, GoldIntelData.markets = 1, GoldIntelData.markets or {}
  GoldIntelData.ack = { [GoldIntelDB.accountKey] = { t = t, skip = {} } }
end

local function longEntry(i, t)
  return { t = t or MOCK.time, u = (t or MOCK.time) + 5, q = 2, c = 4, sc = 2, r = 20, l = 25, e = "INVTYPE_WRIST",
           a = 40 + i, s = { ITEM_MOD_STAMINA_SHORT = i % 9 + 1, RESISTANCE0_NAME = 40 + i, ITEM_MOD_NEW_THING_SHORT = 3 } }
end

function T.codes_round_trip_and_unknown_keys_pass_through(ns)
  local s = { ITEM_MOD_INTELLECT_SHORT = 6, RESISTANCE0_NAME = 678, ITEM_MOD_NEW_THING_SHORT = 1 }
  local short = ns.shortStats(s)
  expectEq(short.INT, 6); expectEq(short.ARM, 678)
  expectEq(short.ITEM_MOD_NEW_THING_SHORT, 1, "no code: kept as the game gave it")
  expectEq(short.ITEM_MOD_INTELLECT_SHORT, nil)
  local e = { s = short }
  expectEq(ns.itemStatValue(e, "ITEM_MOD_INTELLECT_SHORT"), 6, "read through the code")
  expectEq(ns.itemStatValue({ s = s }, "ITEM_MOD_INTELLECT_SHORT"), 6, "long form read as before")
  expectEq(ns.itemStatValue(e, "ITEM_MOD_NEW_THING_SHORT"), 1)
  expectEq(ns.itemStatValue({}, "ITEM_MOD_INTELLECT_SHORT"), nil)
  local back = ns.itemStatsLong(e)
  expectEq(count(back), 3)
  for k, v in pairs(s) do expectEq(back[k], v, k) end
  -- both forms of one stat: the long one (what the game said) wins, both ways
  expectEq(ns.shortStats({ INT = 1, ITEM_MOD_INTELLECT_SHORT = 2 }).INT, 2)
  expectEq(ns.itemStatsLong({ s = { INT = 1, ITEM_MOD_INTELLECT_SHORT = 2 } }).ITEM_MOD_INTELLECT_SHORT, 2)
  -- codes are distinct and never a game key
  local seen = {}
  for k, c in pairs(ns.STAT_CODES) do
    expect(not seen[c], "code used twice: " .. c); seen[c] = true
    expect(ns.STAT_CODES[c] == nil, "a code that is also a key: " .. c)
    expectEq(ns.STAT_LONG[c], k)
  end
end

function T.new_readings_are_written_short(ns)
  MOCK.items[6001] = { name = "Gear", classID = 4, subclassID = 2, equipLoc = "INVTYPE_WRIST", quality = 2, req = 10, ilvl = 15 }
  MOCK.statsByString = { ["item:6001"] = { ITEM_MOD_INTELLECT_SHORT = 6, RESISTANCE0_NAME = 50, ITEM_MOD_NEW_THING_SHORT = 2 } }
  ns.noteItemLink("item:6001")
  ns.itemStatsStep(50)
  local e = GoldIntelDB.itemStats["6001::"]
  expect(e, "read")
  expectEq(e.s.INT, 6); expectEq(e.s.ARM, 50); expectEq(e.s.ITEM_MOD_NEW_THING_SHORT, 2)
  expectEq(e.s.ITEM_MOD_INTELLECT_SHORT, nil, "no long key")
  expectEq(e.a, 50, "armour still taken from the game's RESISTANCE0_NAME")
end

function T.old_entries_are_converted_a_bounded_number_per_frame(ns)
  GoldIntelDB.itemStats = {}
  local t0 = MOCK.time
  for i = 1, 1000 do GoldIntelDB.itemStats[(7000 + i) .. "::"] = longEntry(i, t0 - i) end
  expect(not ns.itemStatsConv.active, "nothing at load")
  -- the walk starts a while after login, never at it
  ns.emit("LOGIN")
  expect(not ns.itemStatsConv.active, "not at login")
  advance(25)
  expect(ns.itemStatsConv.active, "started after the delay")
  local MAXF = 250
  local frames = 0
  repeat
    local changed = ns.convertItemStatsStep(MAXF)
    expect(changed <= MAXF, "bounded per frame")
    frames = frames + 1
  until not ns.itemStatsConv.active or frames > 20
  expectEq(frames, 5, "1,000 entries at 250 a frame (and the last call sees the end)")
  expect(ns.itemStatsConv.complete, "complete")
  for i = 1, 1000 do
    local e = GoldIntelDB.itemStats[(7000 + i) .. "::"]
    expectEq(e.s.STA, i % 9 + 1); expectEq(e.s.ARM, 40 + i); expectEq(e.s.ITEM_MOD_NEW_THING_SHORT, 3)
    expectEq(e.s.ITEM_MOD_STAMINA_SHORT, nil)
    expectEq(e.t, t0 - i, "reading time untouched (the app writes nothing for a conversion)")
  end
  expectEq(ns.convertItemStatsStep(MAXF), 0, "done: no more work this session")
end

function T.conversion_survives_the_cache_changing_under_it(ns)
  GoldIntelDB.itemStats = {}
  for i = 1, 600 do GoldIntelDB.itemStats[(8000 + i) .. "::"] = longEntry(i) end
  ns.startItemStatsConversion()
  ns.convertItemStatsStep(100)
  -- the entry under the cursor is pruned and the table grows (a rehash) between two frames
  GoldIntelDB.itemStats[ns.itemStatsConv.key] = nil
  for i = 1, 2000 do GoldIntelDB.itemStats[(90000 + i) .. "::"] = longEntry(i) end
  local frames = 0
  while ns.itemStatsConv.active and frames < 100 do ns.convertItemStatsStep(250); frames = frames + 1 end
  expect(not ns.itemStatsConv.active, "the walk ends")
  expect(ns.itemStatsConv.restarts <= 4, "restarts are bounded")
  -- whatever a restart missed is converted when seen again
  local left = 0
  for _, e in pairs(GoldIntelDB.itemStats) do if e.s.ITEM_MOD_STAMINA_SHORT then left = left + 1 end end
  expect(left < 2600, "most converted")
end

function T.an_entry_seen_again_is_converted_then(ns)
  MOCK.items[6002] = { name = "Gear", classID = 4, subclassID = 2, equipLoc = "INVTYPE_WRIST", quality = 2 }
  GoldIntelDB.itemStats = { ["6002::"] = longEntry(1, MOCK.time - 60) }
  ns.noteItemLink("item:6002")
  local e = GoldIntelDB.itemStats["6002::"]
  expectEq(e.s.STA, 2); expectEq(e.s.ITEM_MOD_STAMINA_SHORT, nil); expectEq(e.u, MOCK.time)
  expectEq(ns.itemStatsPending(), 0, "still fresh: not read again")
end

function T.read_only_mode_converts_nothing(ns)
  GoldIntelDB.itemStats = { ["1::"] = longEntry(1) }
  ns.readOnly = 9
  ns.startItemStatsConversion()
  expectEq(ns.convertItemStatsStep(250), 0)
  expectEq(GoldIntelDB.itemStats["1::"].s.ITEM_MOD_STAMINA_SHORT, 2)
  ns.readOnly = nil
end

function T.imported_and_stale_readings_go_the_rest_stays(ns)
  local now, week = MOCK.time, ns.itemStatsRereadS
  GoldIntelDB.itemStats = {
    ["1::"] = { t = now - week - 100, u = now - 50, s = {} },   -- imported, reading older than the re-read window
    ["2::"] = { t = now - 3600, u = now - 50, s = {} },         -- imported, recent: saves a re-read
    ["3::"] = { t = now - week - 50, u = now - 10, s = {} },    -- old but NOT imported yet (after the ack)
    ["4::"] = { u = now, s = {} },                              -- no time: kept
  }
  ack(now - week - 60)
  local gone = ns.pruneItemStats()
  expectEq(gone, 1)
  expect(GoldIntelDB.itemStats["1::"] == nil, "no use left: the app has it, the next sighting reads it again anyway")
  expect(GoldIntelDB.itemStats["2::"] and GoldIntelDB.itemStats["3::"] and GoldIntelDB.itemStats["4::"])
  -- without an app (no ack) nothing goes by age
  GoldIntelData.ack = nil
  GoldIntelDB.itemStats["5::"] = { t = now - 90 * 86400, u = now - 90 * 86400, s = {} }
  expectEq(ns.pruneItemStats(), 0)
  -- and at load (Bounds.lua), before play
  ack(now - 1)
  local out = ns.applyBounds()
  expectEq(out.itemStats, 2, "5 and, now that the app has it, 3")
  expect(GoldIntelDB.itemStats["5::"] == nil and GoldIntelDB.itemStats["3::"] == nil and GoldIntelDB.itemStats["2::"])
end

function T.cap_evicts_imported_before_pending_and_never_worn(ns)
  local now = MOCK.time
  GoldIntelDB.itemStats = {}
  for i = 1, 6 do GoldIntelDB.itemStats[i .. "::"] = { t = now - 100, u = now - 100 + i, s = {} } end      -- imported
  for i = 11, 16 do GoldIntelDB.itemStats[i .. "::"] = { t = now - 10, u = now - 200 + i, s = {} } end     -- pending (older u!)
  -- worn: the oldest of all, imported
  GoldIntelDB.itemStats["99::"] = { t = now - 100, u = 1, s = {} }
  ns.char().gear = { t = now, items = { { s = 1, id = 99, link = "|cff1eff00|Hitem:99::::::::20|h[Helm]|h|r" } } }
  ack(now - 50)
  ns.itemStatsCap = 8
  local gone = ns.pruneItemStats()
  ns.itemStatsCap = 20000
  expectEq(gone, 5)
  expectEq(count(GoldIntelDB.itemStats), 8)
  expect(GoldIntelDB.itemStats["99::"], "what you wear stays")
  for i = 11, 16 do expect(GoldIntelDB.itemStats[i .. "::"], "not yet in the app: kept " .. i) end
  expect(GoldIntelDB.itemStats["6::"] and not GoldIntelDB.itemStats["5::"], "of the imported, the most recently seen stays")
  -- no ack: plain newest-by-last-seen, as before
  GoldIntelData.ack = nil
  GoldIntelDB.itemStats = {}
  for i = 1, 8 do GoldIntelDB.itemStats[i .. "::"] = { t = 100, u = 1000 + i, s = {} } end
  ns.itemStatsCap = 5
  expectEq(ns.pruneItemStats(), 3)
  ns.itemStatsCap = 20000
  expect(GoldIntelDB.itemStats["1::"] == nil and GoldIntelDB.itemStats["8::"] and GoldIntelDB.itemStats["4::"])
end

function T.over_the_cap_trims_to_95_percent_so_the_sort_is_rare(ns)
  GoldIntelDB.itemStats = {}
  for i = 1, 101 do GoldIntelDB.itemStats[i .. "::"] = { t = 100, u = 1000 + i, s = {} } end
  ns.itemStatsCap = 100
  expectEq(ns.pruneItemStats(), 6, "101 -> 95")
  expectEq(ns.pruneItemStats(), 0, "then nothing until the cap is passed again")
  ns.itemStatsCap = 20000
  expect(GoldIntelDB.itemStats["6::"] == nil and GoldIntelDB.itemStats["7::"], "oldest went")
end

function T.prune_is_one_pass_when_under_the_cap(ns)
  GoldIntelDB.itemStats = {}
  for i = 1, 20000 do GoldIntelDB.itemStats[i .. "::"] = { t = MOCK.time, u = MOCK.time, s = { STA = 1 } } end
  local t0 = os.clock()
  expectEq(ns.pruneItemStats(), 0)
  local ms = (os.clock() - t0) * 1000
  expect(ms < 200, "20,000 entries in " .. ms .. " ms")
end

return T

-- GB-014 (INT-006 + ADD-011): the expire streak's boundary is the time a mail was read (rt), the time
-- the app's ack is on. From the bug hunt's t_streak_boundary.lua.
local T = {}

function T._data()
  return { v = 2, t = MOCK.time, vendor = {},
    markets = { horde = { t = MOCK.time, items = {}, deals = {}, shopping = {}, watch = {}, recipes = {} } } }
end

function T.expiries_read_after_the_save_are_counted_once(ns)
  local since = MOCK.time - 3600                       -- the app imported the save made an hour ago
  GoldIntelData.xs = {}
  GoldIntelData.ack = { [GoldIntelDB.accountKey] = { t = since, skip = {} } }
  local c = ns.char()
  c.returns, c.sales = {}, {}
  -- three expiries that arrived 2 h ago (while offline), read from the mailbox just now
  for i = 1, 3 do
    table.insert(c.returns, { t = MOCK.time - 7200 + i, rt = MOCK.time, id = 2772, name = "Iron Ore", qty = 1, why = "expired" })
  end
  ns.invalidateStreaks()
  expectEq(ns.expireStreak(2772), 3, "counted here: the app's save didn't have them")
  -- one read before the save (so in the app's count, xs) is not counted again here
  GoldIntelData.xs = { [2772] = 1 }
  table.insert(c.returns, 1, { t = since - 600, rt = since - 10, id = 2772, name = "Iron Ore", qty = 1, why = "expired" })
  ns.invalidateStreaks()
  expectEq(ns.expireStreak(2772), 4, "the app's 1 + the 3 read after its save")
  -- a sale read after the save resets the streak (ordered by arrival)
  table.insert(c.sales, { t = MOCK.time - 100, rt = MOCK.time, id = 2772, name = "Iron Ore", qty = 1, gross = 50 })
  ns.invalidateStreaks()
  expectEq(ns.expireStreak(2772), 0, "a later sale resets it")
  c.returns, c.sales = {}, {}
  GoldIntelData.xs, GoldIntelData.ack = nil, nil
  ns.invalidateStreaks()
end

return T

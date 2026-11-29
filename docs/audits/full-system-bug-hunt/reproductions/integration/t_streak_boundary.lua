-- INT: expire-streak boundary compares the mail's estimated ARRIVAL time with the ack's save stamp;
-- a mail that arrived before the save but was read after it is counted by neither side.
local T = {}
function T.mail_read_after_save_but_arrived_before_is_lost()
  local ns = boot()
  local since = MOCK.time - 3600                       -- the app imported the save made an hour ago
  GoldIntelDB.savedAt = since
  GoldIntelData = { v = 2, t = since, markets = {}, xs = {}, ack = { [GoldIntelDB.accountKey] = { t = since, skip = {} } } }
  local c = ns.char()
  c.returns = {}
  -- three expiries of item 2772 that arrived 2 h ago (while offline), read from the mailbox just now
  for i = 1, 3 do
    table.insert(c.returns, { t = MOCK.time - 7200 + i, rt = MOCK.time, id = 2772, name = "Iron Ore", qty = 1, why = "expired" })
  end
  ns.invalidateStreaks()
  local s = ns.expireStreak(2772)
  print("  app's xs (not imported yet) = 0; mail read after the save: 3 expiries; ns.expireStreak =", s)
  expect(s == 0, "bug not reproduced")
end
return T

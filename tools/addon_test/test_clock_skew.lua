-- GB-149 (EDGE-016): the app's file carries the computer's clock, the game the realm's. A file time
-- ahead of the realm's clock at load shows the skew and is taken off the ages (not "just now" for hours).
local T = {}

function T._data()
  return { v = 2, vm = 1, t = MOCK.time + 3600, markets = { horde = { t = MOCK.time + 3600 - 600, cur = 1, items = {} } },
           receipt = { ["acct-skew"] = { t = MOCK.time + 3600 - 60, scans = 1, rows = 2, mail = 0 } } }
end

function T.computer_ahead_is_detected_and_ages_corrected(ns)
  GoldIntelDB.accountKey = "acct-skew"
  local ahead = ns.data.clockAhead()
  expect(ahead and ahead >= 3500 and ahead <= 3600, "about an hour ahead: " .. tostring(ahead))
  advance(300)
  local age = ns.data.fileAge()
  expect(age >= 300 and age < 400, "file age grows from load instead of staying 0: " .. age)
  local h = ns.data.age("horde")
  expect(h and h >= 900 and h < 1000, "market age keeps the 10 min between scan and file: " .. tostring(h))
  local txt = ns.receiptText()
  expect(txt:find("clock is about 60 min ahead", 1, true) and txt:find("(6 min ago)", 1, true), txt)
end

function T.no_skew_no_note(ns)
  GoldIntelData = { v = 2, vm = 1, t = MOCK.time - 50, markets = {} }
  ns.data.measureClock()
  expect(ns.data.clockAhead() == nil, "a normal file: nothing")
  expectEq(ns.data.clockNote(), "")
end

return T

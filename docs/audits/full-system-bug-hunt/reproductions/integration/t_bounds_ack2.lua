-- INT: Bounds.lua reads the ack as a number; the app writes format 2 ({t=, skip=}) only.
local T = {}
local function setup(ns, ackValue)
  local now = MOCK.time
  GoldIntelDB.items = {}
  for i = 1, 5 do GoldIntelDB.items[i] = { name = "old" .. i, sell = 1, t = now - 40 * 86400 } end  -- 40 days old
  GoldIntelDB.savedAt = now
  GoldIntelData = { v = 2, t = now, markets = {}, ack = { [GoldIntelDB.accountKey] = ackValue } }
  return ns.applyBounds()
end
function T.format1_number_ack_trims()
  local ns = boot()
  local out = setup(ns, MOCK.time)
  print("  format 1 (number) ack: items removed =", out.items)
  expect(out.items == 5)
end
function T.format2_table_ack_trims_nothing()
  local ns = boot()
  local out = setup(ns, { t = MOCK.time, skip = {} })
  local left = 0; for _ in pairs(GoldIntelDB.items) do left = left + 1 end
  print("  format 2 (table) ack, as the app writes it: items removed =", out.items, " left =", left)
  print("  ns.ackFor (Data.lua) for the same file returns", ns.ackFor(GoldIntelDB))
  expect(out.items == 0, "expected the bug: nothing trimmed")
end
return T

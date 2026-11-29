-- INT: mail identity = 10-minute bucket of an ESTIMATED arrival time (now - (30 - daysLeft) days).
local T = {}
local function sale(daysLeft)
  return { sender = "Alliance Auction House", subject = "Auction successful: Iron Ore", money = 1900, daysLeft = daysLeft,
           invoice = { type = "seller", itemName = "Iron Ore", buyer = "Bob", bid = 2000, buyout = 2000, deposit = 30, cut = 100, count = 20 } }
end
-- (a) the same mail read on two mailbox visits; the arrival estimate moves 2 s across a 10-min boundary
function T.same_mail_two_visits_two_records()
  local ns = boot()
  MOCK.time = 1795600000 - (1795600000 % 600) + 599     -- just before a 10-minute boundary
  local dl = 30
  MOCK.inbox = { sale(dl) }
  ns.scanMailbox()
  advance(3600)                                          -- an hour later the mail is still there
  -- daysLeft fell by 3600 s, minus 2 s of rounding / clock jitter in the client's value
  MOCK.inbox = { sale(dl - (3600 - 2) / 86400) }
  ns.scanMailbox()
  local c = ns.char()
  print("  sales records after two visits to ONE mail:", #c.sales)
  for i, r in ipairs(c.sales) do print("    ", i, "t=" .. r.t, "bucket=" .. math.floor(r.t / 600), "k=" .. r.k) end
  expect(#c.sales == 2, "not reproduced")
end
-- (b) two identical sales in one 10-minute bucket; the first is collected before the second arrives
function T.identical_second_sale_after_first_collected_is_lost()
  local ns = boot()
  MOCK.time = 1795600000 - (1795600000 % 600) + 60
  MOCK.inbox = { sale(30) }                              -- sale #1 just arrived
  ns.scanMailbox()
  MOCK.inbox = {}                                        -- you take its gold (the mail is deleted)
  ns.scanMailbox()
  advance(240)                                           -- 4 minutes later sale #2 (same item, qty, price) arrives
  MOCK.inbox = { sale(30) }
  ns.scanMailbox()
  local c = ns.char()
  print("  identical sales that arrived 4 min apart, the first collected first: records =", #c.sales, "(2 real sales)")
  expect(#c.sales == 1, "not reproduced")
end
return T

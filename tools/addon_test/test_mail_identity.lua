-- GB-013 (ADD-002 + INT-004), GB-021 (INT-005), GB-082 (ADD-015): stable mail identity.
-- From the bug hunt's t03_mail_k_collect.lua and t_mail_dupes.lua.
local T = {}

local function sale(daysLeft, name, amount)
  name, amount = name or "Iron Ore", amount or 2000
  return { sender = "Alliance Auction House", subject = "Auction successful: " .. name, money = amount * 0.95, daysLeft = daysLeft,
           invoice = { type = "seller", itemName = name, buyer = "Bob", bid = amount, buyout = amount, deposit = 30, cut = amount * 0.05, count = 20 } }
end

local function fresh(ns)
  local c = ns.char()
  c.sales, c.purchases, c.returns, c.mailSeen, c.mailArr = {}, {}, {}, {}, {}
  return c
end

function T.identical_sale_after_the_first_was_collected_is_recorded(ns)
  -- t_mail_dupes (b): the second identical sale (same 10 minutes) arrives after you took the first
  local c = fresh(ns)
  MOCK.time = 1795600000 - (1795600000 % 600) + 60
  MOCK.inbox = { sale(30) }
  expectEq(ns.scanMailbox(), 1)
  MOCK.inbox = {}
  ns.scanMailbox()
  advance(240)
  MOCK.inbox = { sale(30) }
  expectEq(ns.scanMailbox(), 1, "the second sale is a new record")
  expectEq(#c.sales, 2, "two real sales, two records")
  expect(c.sales[1].u ~= c.sales[2].u, "each has its own identity")
end

function T.three_sales_two_visits_collected_between(ns)
  -- t03_mail_k_collect: two identical stacks a minute apart, collected, then a third
  local c = fresh(ns)
  MOCK.inbox = { sale(29.999, "Linen Cloth", 1000), sale(29.9985, "Linen Cloth", 1000) }
  expectEq(ns.scanMailbox(), 2)
  MOCK.inbox = {}
  advance(120)
  MOCK.inbox = { sale(29.9995, "Linen Cloth", 1000) }
  expectEq(ns.scanMailbox(), 1, "the third sale is recorded")
  expectEq(#c.sales, 3, "three distinct sales")
end

function T.one_mail_across_a_bucket_boundary_is_one_record(ns)
  -- t_mail_dupes (a): the arrival estimate moves 2 s across a 10-minute boundary between visits
  local c = fresh(ns)
  MOCK.time = 1795600000 - (1795600000 % 600) + 599
  MOCK.inbox = { sale(30) }
  ns.scanMailbox()
  advance(3600)
  MOCK.inbox = { sale(30 - (3600 - 2) / 86400) }
  expectEq(ns.scanMailbox(), 0, "same mail, not recorded again")
  expectEq(#c.sales, 1)
  -- and many visits over a day add nothing (in-client check INT-005 in the mock)
  local t0 = c.sales[1].t
  for i = 1, 20 do
    advance(1800)
    local jitter = (i % 2 == 0) and 2 or -2                -- the estimate wobbles by a couple of seconds
    MOCK.inbox = { sale(30 - (MOCK.time - t0 + jitter) / 86400) }
    ns.scanMailbox()
  end
  expectEq(#c.sales, 1, "20 more visits: still one record")
end

function T.old_keys_are_honoured_no_double_count(ns)
  -- decision 4: a mail recorded by an older version (bucket#k key) is not recorded again
  local c = fresh(ns)
  c.mailSeenK = 1
  MOCK.inbox = { sale(29.9) }
  local rec = ns.readMail(1)
  c.mailSeen[table.concat({ "sales", "Iron Ore", "20", "2000", tostring(math.floor(rec.t / 600)) }, "|") .. "#1"] = rec.t
  expectEq(ns.scanMailbox(), 0, "already recorded by the old identity")
  advance(600)
  MOCK.inbox = { sale(29.9 - 600 / 86400) }
  expectEq(ns.scanMailbox(), 0, "and on later visits")
  expectEq(#c.sales, 0)
end

function T.name_index_picks_up_items_catalogued_later(ns)
  -- GB-082: the name -> item id index went stale; a sale of an item first seen after it was built had no id
  local c = fresh(ns)
  MOCK.inbox = { sale(29.9, "Linen Cloth", 1000) }
  ns.scanMailbox()                                   -- builds the index
  GoldIntelDB.items[9123456] = { name = "Shiny New Thing" }       -- catalogued since (a scan), no NAMES event
  MOCK.inbox = { sale(29.8, "Shiny New Thing", 500) }
  ns.scanMailbox()
  expectEq(c.sales[#c.sales].id, 9123456, "item id found")
end

return T

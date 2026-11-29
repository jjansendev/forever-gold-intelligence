-- Mail.lua #k occurrence keys: a new identical sale that arrives after you collected an earlier one
-- in the same 10-minute arrival bucket gets an index that is already "seen" and is never recorded.
local ns = boot()
local function sale(amount, daysLeft)
  return { sender = "Horde Auction House", subject = "Auction successful: Linen Cloth", money = amount * 0.95, daysLeft = daysLeft,
           invoice = { type = "seller", itemName = "Linen Cloth", buyer = "Someone", bid = amount, buyout = amount,
                       deposit = 10, cut = amount * 0.05, count = 20 } }
end
-- two identical stacks sold a minute apart (daysLeft is the mail's remaining life: ~30 - age)
MOCK.inbox = { sale(1000, 29.999), sale(1000, 29.9985) }
p("visit 1: recorded", ns.scanMailbox())
-- you take the gold from both (Collect all); a minute later the third identical stack sells
MOCK.inbox = {}
advance(120)
-- third sale arrives (same 10-minute bucket as the first two, by its daysLeft)
local now = MOCK.time
MOCK.inbox = { sale(1000, 29.9995) }
p("visit 2: recorded", ns.scanMailbox(), "(expected 1)")
p("sales on record", #ns.char().sales, "(expected 3 distinct sales)")
for k in pairs(ns.char().mailSeen) do p("seen key", k) end

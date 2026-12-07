-- The item catalogue is read again once a day: a vendor price changed in a hotfix reaches the app.
local T = {}

function T.a_day_old_entry_is_read_again_and_keeps_the_old_price(ns)
  MOCK.items[273131] = { name = "Bottled Screams", sell = 5000, stack = 20 }
  GoldIntelDB.items[273131] = { name = "Bottled Screams", sell = 25000, t = ns.now() - 2 * 86400 }
  expect(ns.catalogStale(273131))
  expect(ns.catalogItem(273131))
  local e = GoldIntelDB.items[273131]
  expectEq(e.sell, 5000)
  expectEq(e.sellWas, 25000)
  expect(e.t >= ns.now() - 5, "read now")
  expect(not ns.catalogStale(273131))
  -- a fresh entry isn't read again
  MOCK.items[273131].sell = 1
  ns.catalogItem(273131)
  expectEq(GoldIntelDB.items[273131].sell, 5000)
end

return T

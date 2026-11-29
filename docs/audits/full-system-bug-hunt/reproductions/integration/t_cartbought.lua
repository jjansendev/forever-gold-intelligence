-- INT: cartBought (the game's only record of what it bought of each app cart line) is pruned against a
-- cart list that is EMPTY whenever the data file can't be used (missing / placeholder / newer format).
local T = {}
function T.unreadable_data_file_wipes_bought_counts()
  -- session 1: a readable file with an app cart line; the game bought 15 of 20
  GoldIntelData = { v = 2, t = MOCK.time, markets = {}, cart = { { k = "cA", id = 2772, q = 20, max = 150, at = "horde", to = "", s = 0, g = "item" } } }
  local ns = boot()
  GoldIntelDB.cartBought = { cA = 15 }
  print("  session 1: left to buy of cA =", ns.cartLeft(GoldIntelData.cart[1]))
  local saved = GoldIntelDB
  -- session 2 (/reload): the data file is a newer format this addon refuses (or the placeholder / missing)
  fresh(); GoldIntelDB = saved
  GoldIntelData = { v = 3, t = MOCK.time, markets = {}, cart = { { k = "cA", id = 2772, q = 20, max = 150, at = "horde" } } }
  boot()
  print("  session 2 (file refused): cartBought.cA =", tostring(GoldIntelDB.cartBought.cA))
  -- session 3: a readable file again (cart unchanged in the app): the game says buy all 20 again
  fresh(); GoldIntelDB = saved
  GoldIntelData = { v = 2, t = MOCK.time, markets = {}, cart = { { k = "cA", id = 2772, q = 20, max = 150, at = "horde", to = "", s = 0, g = "item" } } }
  local ns3 = boot()
  print("  session 3: left to buy of cA =", ns3.cartLeft(GoldIntelData.cart[1]), "(15 already bought)")
  expect(GoldIntelDB.cartBought.cA == nil)
end
return T

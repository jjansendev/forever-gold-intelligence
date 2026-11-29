function items(ns)
  MOCK.items[2589] = { name = "Linen Cloth", sell = 13, stack = 20, classID = 7 }
  MOCK.items[2772] = { name = "Iron Ore", sell = 50, stack = 20, classID = 7 }
  MOCK.items[6000] = { name = "Green Bracers", sell = 400, stack = 1, classID = 4 }
  MOCK.items[4306] = { name = "Silk Cloth", sell = 150, stack = 20, classID = 7 }
  for _, id in ipairs({ 2589, 2772, 6000, 4306 }) do ns.catalogItem(id) end
end
function baseData()
  return { v = 1, t = MOCK.time, vendor = {}, app = "http://127.0.0.1:9999",
    markets = { horde = { t = MOCK.time - 600,
      items = { [2589] = "120,110,40,130,B", [2772] = "500,480,10,520,", [6000] = "5000,4800,2,5200,", [4306] = "300,290,5,310," },
      deals = { { id = 2589, n = "Linen Cloth", b = 100, u = 20, s = 130, p = 400 }, { id = 2772, n = "Iron Ore", b = 300, u = 10, s = 600, p = 250000 } },
      cross = {}, toVendor = {}, vendorFlips = {}, shopping = {}, watch = {}, recipes = {} } } }
end

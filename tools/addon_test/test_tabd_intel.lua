-- Batch D of the tab audit: /gi item <name> finds an item the app exported even when the client hasn't
-- cached it (TAB-GAMEB-010).
local T = {}

function T._data()
  return { v = 2, vm = 1, t = MOCK.time, vendor = {}, app = "http://127.0.0.1:9999",
    markets = { horde = { t = MOCK.time - 600, cur = 1, items = {}, deals = {}, cross = {}, toVendor = {},
                          vendorFlips = {}, shopping = {}, watch = {}, recipes = {} } },
    ext = { v = 1, intel = { v = 1, t = MOCK.time - 300, houses = { horde = { total = 1, rows = {
      { id = "9600001", item = 9600001, n = "Sample Herb", w = "i", s = 740, cf = 62, fl = "", ag = 30 } } } } } } }
end

function T.resolve_by_the_exported_name(ns)
  -- the mock's GetItemInfo knows ids only: a name is "not cached"
  expectEq(ns.intel.resolve("Sample Herb"), 9600001)
  expectEq(ns.intel.resolve("  sample herb "), 9600001, "case and spaces don't matter")
  expect(ns.intel.resolve("Nothing Like It") == nil, "an unknown name still isn't found")
end

return T

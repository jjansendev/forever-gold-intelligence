-- market.source = "umbral" (0.27): the app's file names the third party its prices were built from (src), and the
-- addon prints that credit wherever those prices show. Without src nothing changes.
local T = {}

function T._data()
  return { v = 2, vm = 1, t = 1000, src = { id = "umbral", t = "Data by Umbral Market", u = "umbralmarket.com/forever" },
           markets = { horde = { t = 1000, cur = 1, items = { [2589] = "120,100,5,110," } } } }
end

function T.the_credit_is_read_from_the_file(ns)
  local t, u = ns.data.sourceCredit()
  expectEq(t, "Data by Umbral Market", "credit text")
  expectEq(u, "umbralmarket.com/forever", "site")
  expectEq(ns.data.creditSuffix(), " · Data by Umbral Market (umbralmarket.com/forever)", "suffix")
end

function T.every_price_tooltip_block_ends_with_the_credit(ns)
  local lines = ns.tooltipLines(2589, 1)
  expect(#lines >= 2, "the item has price lines")
  local last = lines[#lines]
  expectEq(last[1], "Data by Umbral Market", "the last line is the credit")
  expectEq(last[2], "umbralmarket.com/forever", "with the site")
  -- an item the file has nothing for gets no block, so no credit either
  expectEq(#ns.tooltipLines(999999, 1), 0, "no lines, no credit")
end

function T.the_house_status_line_carries_it(ns)
  local rows = ns.houseFreshness()
  expect(#rows >= 1, "one line per house in the file")
  local seen = false
  for _, h in ipairs(rows) do
    for _, v in pairs(h) do
      if type(v) == "string" and v:find("Data by Umbral Market", 1, true) then seen = true end
    end
  end
  expect(seen, "the house line says where the prices are from")
end

function T.a_malformed_src_is_ignored(ns)
  local keep = GoldIntelData.src
  for _, bad in ipairs({ "x", 5, {}, { t = 7 }, { t = "" } }) do
    GoldIntelData.src = bad
    expect(ns.data.sourceCredit() == nil, "no credit from a malformed src")
    expectEq(ns.data.creditSuffix(), "", "no suffix")
  end
  GoldIntelData.src = nil
  expect(ns.data.sourceCredit() == nil, "no src: no credit")
  local lines = ns.tooltipLines(2589, 1)
  expect(lines[#lines][1] ~= "Data by Umbral Market", "and no credit line")
  GoldIntelData.src = keep
end

return T

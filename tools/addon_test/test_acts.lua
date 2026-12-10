-- The time model's action times (Collectors.lua ns.act; the app's core/goldintel/timing.py): one "seconds,code"
-- entry per post, buy, mail take and AH visit, recorded from post-hooks only (no press added, nothing sent).
local T = {}

local function acts(ns) return ns.char().acts or {} end

local function codes(ns)
  local out = {}
  for _, e in ipairs(acts(ns)) do out[#out + 1] = e:match(",(%w+)$") end
  return table.concat(out, " ")
end

function T.posts_buys_and_mail_takes_are_timed(ns)
  ns.char().acts = nil
  local before = #MOCK.calls
  C_AuctionHouse.PostItem({ bag = 0, slot = 1 }, 1, 1, 0, 500)
  advance(4)
  C_AuctionHouse.PostCommodity({ bag = 0, slot = 2 }, 1, 20, 90)
  C_AuctionHouse.PlaceBid(77, 1000)
  C_AuctionHouse.ConfirmCommoditiesPurchase(2589, 5)
  TakeInboxMoney(1)
  TakeInboxItem(1, 1)
  expectEq(codes(ns), "p p b b m m")
  local t = tonumber(acts(ns)[1]:match("^(%d+),"))
  expectEq(t, time() - 4, "whole seconds of the realm clock")
  expectEq(#MOCK.calls - before, 6, "the hooks call nothing themselves: one call per call made")
end

function T.ah_visits_carry_the_kind_of_house(ns)
  ns.char().acts = nil
  MOCK.zone, MOCK.subzone = "Tanaris", "Gadgetzan"
  fire("AUCTION_HOUSE_SHOW")
  advance(1)
  fire("AUCTION_HOUSE_CLOSED")
  MOCK.zone, MOCK.subzone = "Stormwind City", "Trade District"
  advance(300)
  fire("AUCTION_HOUSE_SHOW")
  advance(1)
  fire("AUCTION_HOUSE_CLOSED")
  expectEq(codes(ns), "on x of x")
end

function T.the_list_is_bounded(ns)
  ns.char().acts = nil
  for _ = 1, ns.ACTS_MAX + 25 do ns.act("p") end
  expectEq(#acts(ns), ns.ACTS_MAX, "the newest ACTS_MAX entries are kept")
  for _, e in ipairs(acts(ns)) do expect(#e <= 14, "lean: " .. e) end
end

function T.a_damaged_list_is_replaced_not_an_error(ns)
  ns.char().acts = "junk"
  ns.act("b")
  expectEq(codes(ns), "b")
end

return T

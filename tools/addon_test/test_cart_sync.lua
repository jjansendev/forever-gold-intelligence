-- GI-068: in-game cart additions the app deleted or refused (cart full) are dropped in game, not
-- re-sent forever or brought back.
local T = {}

function T._data()
  return { v = 2, t = MOCK.time, vendor = {}, cartDone = { "g1" },
    markets = { horde = { t = MOCK.time, items = {}, deals = {}, shopping = {}, watch = {}, recipes = {} } } }
end

function T.deleted_or_refused_additions_are_dropped(ns)
  GoldIntelDB.cartAdd = { { k = "g1", id = 2589, q = 5, max = 100, at = "horde", to = "", g = "item" },
                          { k = "g2", id = 2772, q = 5, max = 100, at = "horde", to = "", g = "item" } }
  local ks = {}
  for _, c in ipairs(ns.cartList()) do ks[#ks + 1] = c.k end
  expectEq(table.concat(ks, ","), "g2", "g1 was deleted in the app: not shown")
  fire("PLAYER_LOGIN")
  expectEq(#GoldIntelDB.cartAdd, 1, "and dropped at login (no app cart in the file at all)")
  expectEq(GoldIntelDB.cartAdd[1].k, "g2", "the one the app hasn't seen yet stays")
end

return T

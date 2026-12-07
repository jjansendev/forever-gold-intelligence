-- Cart lines bought to disenchant: labelled as such in game, and never offered for posting.
local T = {}

function T._data()
  return { v = 1, t = MOCK.time, vendor = {},
    markets = {
      horde = { t = MOCK.time - 600, items = { [6000] = "5000,4800,2,5200,", [2589] = "120,110,40,130," }, recipes = {},
                opp = { { k = "d", id = 6000, n = "Green Bracers", pl = "Buy 3 and disenchant", p = 900, g = 900, dy = 1, w = 100,
                          cf = 60, at = "h", to = "h", q = 3, b = 4000 } } },
    },
    cart = { { k = "cDE1", id = 6000, q = 3, max = 4000, at = "horde", to = "", s = 4500, g = "disenchant", w = "disenchant (skill 150)" } } }
end

local function setup()
  MOCK.faction = "Horde"
  MOCK.zone, MOCK.subzone = "Orgrimmar", "Valley of Strength"
  MOCK.items[6000] = { name = "Green Bracers", sell = 400, stack = 1, classID = 4 }
  MOCK.items[2589] = { name = "Linen Cloth", sell = 13, stack = 20 }
  MOCK.bags[0] = { [1] = { itemID = 6000, stackCount = 1, quality = 2 }, [2] = { itemID = 6000, stackCount = 1, quality = 2 },
                   [3] = { itemID = 6000, stackCount = 1, quality = 2 }, [4] = { itemID = 6000, stackCount = 1, quality = 2 } }
  fire("AUCTION_HOUSE_SHOW")
end

function T.bought_to_disenchant_is_held_back_from_posting(ns)
  setup()
  ns.cartNoteBought(6000, 3)
  expectEq(ns.deReserved(6000), 3)
  local rows = ns.sellRows()
  local post, de
  for _, r in ipairs(rows) do
    if r.plan.action == "post" then post = r elseif r.plan.action == "disenchant" then de = r end
  end
  expect(post and post.qty == 1, "the 4th bracer (not from the cart) can still be posted")
  expectEq(post.de, 3, "and says 3 are held back")
  -- once 3 are disenchanted the hold goes
  local c = ns.char()
  c.disenchants = { { k = "a", t = 1, id = 6000 }, { k = "b", t = 2, id = 6000 }, { k = "c", t = 3, id = 6000 } }
  expectEq(ns.deReserved(6000), 0)
  -- with only the cart's units in the bags, the row says "to disenchant" and Post next skips it
  c.disenchants = {}
  MOCK.bags[0][4] = nil
  rows = ns.sellRows()
  expectEq(#rows, 1)
  expectEq(rows[1].plan.action, "disenchant")
  MOCK.printed = {}
  press(function() ns.postNext() end)
  local posted = false
  for _, x in ipairs(MOCK.calls) do if x:find("^PostItem") or x:find("^PostCommodity") then posted = true end end
  expect(not posted, "never posted")
end

function T.the_tooltip_and_the_cart_say_to_disenchant(ns)
  setup()
  local lines = ns.tooltipLines(6000)
  local found
  for _, l in ipairs(lines) do if l[1] == "Your cart" then found = l[2] end end
  expect(found and found:find("to disenchant"), tostring(found))
  local g, label = ns.cartPurpose(6000)
  expectEq(g, "disenchant"); expectEq(label, "To disenchant")
end

function T.a_disenchant_trade_added_in_game_keeps_its_purpose(ns)
  setup()
  GoldIntelData.cart = {}
  local c = ns.cartAddLocal(2589, 5, 100, "horde", "disenchant")
  expectEq(c.g, "disenchant")
  expect(c.w:find("To disenchant"), c.w)
  -- the guided session labels a board 'd' row the same way
  local g = ns.guideStart("horde")
  local line = ns.cartLineFor(6000, "horde")
  expectEq(line.g, "disenchant")
  expect(g and #g.steps == 1)
end

return T

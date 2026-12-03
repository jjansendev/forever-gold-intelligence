-- Cart line identity in game (tab audit batch B). Adding an item that is already in the cart for that house
-- changes that line, also an app line and also after a /reload (TAB-PAR-004/005, TAB-GAMEA-007), and says so
-- (TAB-GAMEB-012). A variant line from the app (random-suffix gear, TAB-APPB-008) is its own line, buys only
-- its suffix and is the one a purchase of that suffix fills.
local T = {}

function T._data()
  return { v = 2, t = MOCK.time, vendor = {},
    markets = { horde = { t = MOCK.time - 600, items = { [2589] = "120,110,40,130,B", [6000] = "5000,4800,2,5200," }, deals = {}, cross = {},
                          toVendor = {}, vendorFlips = {}, shopping = {}, watch = {}, recipes = {} } },
    cart = { { k = "cA", id = 2589, q = 10, max = 100, at = "horde", to = "", s = 0, g = "flip" },
             { k = "cM", id = 6000, q = 1, max = 5000, at = "horde", to = "", s = 0, g = "flip", v = "sfx:1017", sx = 1017 },
             { k = "cE", id = 6000, q = 1, max = 9000, at = "horde", to = "", s = 0, g = "flip", v = "sfx:1050", sx = 1050 } } }
end

local function setup()
  MOCK.items[2589] = { name = "Linen Cloth", sell = 13, stack = 20 }
  MOCK.items[4306] = { name = "Silk Cloth", sell = 150, stack = 20 }
  MOCK.items[6000] = { name = "Green Bracers", sell = 400, stack = 1, classID = 4 }
  GoldIntelDB.settings.ui = { guideDone = true }
end

local function linesFor(ns, id)
  local n, q = 0, {}
  for _, c in ipairs(ns.cartList()) do if c.id == id then n = n + 1; q[#q + 1] = c.q end end
  return n, q
end

local function reload()
  local db, data = GoldIntelDB, GoldIntelData
  local ns = {}
  GoldIntelDB, GoldIntelData = db, data
  for line in io.lines(ADDON_DIR .. "/GoldIntel.toc") do
    line = line:gsub("\r", "")
    if line ~= "" and not line:match("^#") then assert(loadfile(ADDON_DIR .. "/" .. line))("GoldIntel", ns) end
  end
  fire("ADDON_LOADED", "GoldIntel")
  fire("PLAYER_LOGIN")
  return ns
end

function T.adding_an_item_the_app_cart_has_changes_that_line(ns)
  setup()
  MOCK.printed = {}
  ns.cartAddLocal(2589, 5, 120)
  local n, q = linesFor(ns, 2589)
  expectEq(n, 1, "one line for Linen Cloth at Horde (TAB-PAR-004), not a second one")
  expectEq(q[1], 5, "the line shows what was asked")
  local e = GoldIntelDB.cartAdd[1]
  expect(e.k == "cA" and e.e == true and e.q == 5 and e.max == 120 and type(e.t) == "number", "an edit of the app's line, by its key")
  expect(contains(MOCK.printed, "now 5x"), "says the line changed (TAB-GAMEB-012): " .. table.concat(MOCK.printed, " | "))
end

function T.the_edit_survives_a_reload_until_the_app_file_has_it(ns)
  setup()
  ns.cartAddLocal(2589, 5, 120)
  ns = reload()
  local n, q = linesFor(ns, 2589)
  expect(n == 1 and q[1] == 5, "not imported yet: the edit stays after /reload")
  GoldIntelData.cart[1].q, GoldIntelData.cart[1].max = 5, 120   -- the app imported it and wrote the file
  ns = reload()
  expectEq(#GoldIntelDB.cartAdd, 0, "the app's file has the edit: the copy here goes")
  n, q = linesFor(ns, 2589)
  expect(n == 1 and q[1] == 5, "one line, the app's")
end

function T.a_round_tripped_game_line_is_edited_not_duplicated(ns)
  setup()
  local c = ns.cartAddLocal(4306, 2, 700)
  -- the app imports it and sends it back in its file; at login the cartAdd copy goes (PAR-005)
  table.insert(GoldIntelData.cart, { k = c.k, id = 4306, q = 2, max = 700, at = "horde", to = "", g = "item" })
  ns = reload()
  expectEq(#GoldIntelDB.cartAdd, 0)
  ns.cartAddLocal(4306, 8, 750)
  local n, q = linesFor(ns, 4306)
  expect(n == 1 and q[1] == 8, "8 wanted: one line of 8, not 2 + 8 (TAB-PAR-005)")
  expectEq(GoldIntelDB.cartAdd[1].k, c.k, "the edit carries the line's key")
end

function T.cart_lines_dont_offer_add_to_cart(ns)
  setup()
  local items
  local real = ns.ui.menu
  ns.ui.menu = function(_, list) items = list end
  ns.shell.rowMenu("Cart", { id = 2589, k = "cA", max = 100, want = 10, cart = true })
  ns.ui.menu = real
  local texts = {}
  for _, it in ipairs(items or {}) do texts[#texts + 1] = it.text end
  local all = table.concat(texts, ",")
  expect(not all:find("Add to cart", 1, true), "a cart line isn't offered Add to cart (TAB-GAMEA-007): " .. all)
  expect(all:find("Remove from cart", 1, true), all)
end

function T.variant_lines_are_separate_and_buy_only_their_suffix(ns)
  setup()
  local n = linesFor(ns, 6000)
  expectEq(n, 2, "two variants, two lines")
  ns.cartAddLocal(6000, 1, 4000)          -- the plain item added in game: a line of its own
  expectEq(linesFor(ns, 6000), 3)
  fire("AUCTION_HOUSE_SHOW")
  press(ns.ah.search, 6000, 9000, 1, 1050)
  MOCK.itemResults[6000] = { { auctionID = 81, buyoutAmount = 4500, quantity = 1, itemLink = "|cff1eff00|Hitem:6000:0:0:0:0:0:1017:0:60|h[Green Bracers of the Monkey]|h|r" },
                             { auctionID = 82, buyoutAmount = 8800, quantity = 1, itemLink = "|cff1eff00|Hitem:6000:0:0:0:0:0:1050:0:60|h[Green Bracers of the Eagle]|h|r" } }
  fire("ITEM_SEARCH_RESULTS_UPDATED", { itemID = 6000 })
  local plan = ns.buyPlan()
  expect(plan and plan.listing.auctionID == 82, "the Eagle line buys the Eagle, not the cheaper Monkey")
  press(ns.buyNext)
  fire("AUCTION_HOUSE_PURCHASE_COMPLETED", 82)
  expectEq(GoldIntelDB.cartBought.cE or 0, 1, "the Eagle line is filled")
  expectEq(GoldIntelDB.cartBought.cM or 0, 0, "not the Monkey line")
end

return T

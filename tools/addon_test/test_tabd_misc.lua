-- Batch D of the tab audit (no data file needed): farming vs your own items' loot (TAB-GAMEB-005), damaged
-- list entries in the saved data (TAB-GAMEB-006), the mail cap (TAB-GAMEB-009), a purchase bought in
-- Blizzard's window during our quote (TAB-GAMEA-010), the mock's AH frame (TAB-GAMEA-011), the main
-- window's Scale slider (TAB-GAMEB-013).
local T = {}

function T.farming_ignores_loot_from_your_own_items(ns)
  MOCK.items[10940] = { name = "Strange Dust", sell = 1 }
  MOCK.items[2589] = { name = "Linen Cloth", sell = 13 }
  MOCK.bags[0] = { [1] = { itemID = 2589, stackCount = 2 } }
  ns.startSession()
  -- a disenchant: the loot window's source is an item
  MOCK.loot = { [1] = { sources = { "Item-5555-0-4000000012345678", 2 } } }
  fire("LOOT_OPENED")
  MOCK.bags[0][2] = { itemID = 10940, stackCount = 2 }
  fire("BAG_UPDATE_DELAYED")
  fire("LOOT_CLOSED")
  fire("BAG_UPDATE_DELAYED")
  expect(ns.session.items[10940] == nil, "disenchant materials aren't farmed loot")
  -- a mob's corpse still counts
  advance(10)
  MOCK.loot = { [1] = { sources = { "Creature-0-1-2-3-4-5", 3 } } }
  fire("LOOT_OPENED")
  MOCK.bags[0][1].stackCount = 5
  fire("LOOT_CLOSED")
  fire("BAG_UPDATE_DELAYED")
  expectEq(ns.session.items[2589], 3, "mob loot counts")
end

function T.damaged_list_entries_are_moved_aside_not_crashing(ns)
  GoldIntelDB.scans = { { t = MOCK.time - 60, mode = "full", entries = {} }, 7, { mode = "full" } }
  GoldIntelDB.sessions = { 5, { startT = MOCK.time - 100, endT = MOCK.time, items = {} } }
  GoldIntelDB.cartAdd = { 4, { k = "g1", id = 2589, q = 1, max = 10, at = "horde" } }
  GoldIntelDB.tabReq = { "x", { op = "watch", id = 2589, k = "r1" } }
  GoldIntelDB.errors = {}
  fire("ADDON_LOADED", "GoldIntel")
  fire("PLAYER_LOGIN")
  advance(10)
  expectEq(#GoldIntelDB.scans, 1, "the good scan stays")
  expectEq(#GoldIntelDB.sessions, 1)
  expectEq(#GoldIntelDB.cartAdd, 1)
  expectEq(#GoldIntelDB.tabReq, 1)
  expectEq(GoldIntelDB.damaged["scans[2]"], 7, "kept, not silently lost")
  expectEq(GoldIntelDB.damaged["sessions[1]"], 5)
  GoldIntelDB.settings.ui = { guideDone = true }
  for _, page in ipairs({ "Home", "Farm", "TabAuctions" }) do ns.toggleUI(page); ns.shell.refresh() end
  for _, e in ipairs(GoldIntelDB.errors) do error("page error: " .. tostring(e.where) .. ": " .. tostring(e.err)) end
end

function T.mail_over_the_cap_is_counted_and_said(ns)
  local c = ns.char()
  c.sales, c.purchases, c.returns, c.mailSeen, c.mailArr = {}, {}, {}, {}, {}
  for i = 1, 2000 do c.sales[i] = { t = i, name = "Old", qty = 1, net = 1 } end
  MOCK.inbox = { { sender = "Horde Auction House", subject = "Auction successful: Iron Ore", money = 1900, daysLeft = 30,
                   invoice = { type = "seller", itemName = "Iron Ore", buyer = "Bob", bid = 2000, buyout = 2000, deposit = 30,
                               cut = 100, count = 20 } } }
  expectEq(ns.scanMailbox(), 1)
  expectEq(#c.sales, 2000, "still capped")
  expectEq(((GoldIntelDB.account or {}).capped or {}).mail, 1, "the dropped record is counted")
  expect(contains(MOCK.printed, "Mail: over 2000"), "said once in chat")
end

function T.a_purchase_during_our_quote_is_not_ours(ns)
  MOCK.items[2589] = { name = "Linen Cloth", sell = 13, stack = 20 }
  fire("AUCTION_HOUSE_SHOW")
  ns.sell.buy = { state = "quoted", id = 2589, qty = 12, total = 1200, max = 100 }
  fire("COMMODITY_PURCHASE_SUCCEEDED")              -- bought in Blizzard's own window
  expect(ns.sell.buy and ns.sell.buy.state == "quoted", "our quote still waits for the confirm press")
  expect(not (ns.sell.message or ""):find("Bought"), tostring(ns.sell.message))
  ns.sell.buy.state = "buying"                      -- our own confirm went out
  fire("COMMODITY_PURCHASE_SUCCEEDED")
  expect((ns.sell.message or ""):find("Bought 12x"), tostring(ns.sell.message))
end

function T.mock_ah_frame_follows_the_ah(ns)
  fire("AUCTION_HOUSE_SHOW")
  expect(AuctionHouseFrame:IsShown(), "shown with the AH")
  fire("AUCTION_HOUSE_CLOSED")
  expect(not AuctionHouseFrame:IsShown(), "hidden when it closes, as in the client")
end

function T.scale_slider_scales_its_own_window_on_release(ns)
  GoldIntelDB.settings.ui = { guideDone = true }
  ns.toggleUI("Home")
  local win = _G.GoldIntelFrame
  local p = CreateFrame("Frame", nil, win)
  local row = ns.windows.settingsRow(p, 0)
  expect(row.holdsSlider("GoldIntelFrame"), "the main window holds this slider")
  local before = ns.windows.scale("GoldIntelFrame")
  local knob = row.slider.slider
  knob:GetScript("OnMouseDown")(knob)
  knob:GetScript("OnValueChanged")(knob, 1.3)
  expectEq(ns.windows.scale("GoldIntelFrame"), before, "not while dragging")
  knob:GetScript("OnMouseUp")(knob)
  expect(math.abs(ns.windows.scale("GoldIntelFrame") - 1.3) < 1e-6, "applied on release: " .. tostring(ns.windows.scale("GoldIntelFrame")))
end

return T

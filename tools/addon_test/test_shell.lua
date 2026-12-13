-- The Gold Intel window: pages, docking, filters, action bar, badges, guide, menus, extras.
local T = {}

function T._data()
  return { v = 1, t = MOCK.time, vendor = {}, app = "http://127.0.0.1:9999",
    markets = {
      horde = { t = MOCK.time - 600,
                items = { [2589] = "120,110,40,130,B", [2772] = "500,480,10,520,", [6000] = "5000,4800,2,5200,", [4306] = "300,290,5,310," },
                deals = { { id = 2589, n = "Linen Cloth", b = 100, u = 20, s = 130, p = 400 },
                          { id = 2772, n = "Iron Ore", b = 300, u = 10, s = 600, p = 250000 } },
                cross = {}, toVendor = {}, vendorFlips = {}, shopping = {}, watch = {}, recipes = {} },
    } }
end

local function items(ns)
  MOCK.items[2589] = { name = "Linen Cloth", sell = 13, stack = 20, classID = 7 }
  MOCK.items[2772] = { name = "Iron Ore", sell = 50, stack = 20, classID = 7 }
  MOCK.items[6000] = { name = "Green Bracers", sell = 400, stack = 1, classID = 4 }
  MOCK.items[4306] = { name = "Silk Cloth", sell = 150, stack = 20, classID = 7 }
  for _, id in ipairs({ 2589, 2772, 6000, 4306 }) do ns.catalogItem(id) end
end

local function calls(prefix)
  local n = {}
  for _, c in ipairs(MOCK.calls) do if c:sub(1, #prefix) == prefix then n[#n + 1] = c end end
  return n
end

function T.docks_at_the_ah_and_goes_back(ns)
  items(ns)
  GoldIntelDB.settings.ui = { guideDone = true }
  fire("AUCTION_HOUSE_SHOW")
  expect(GoldIntelFrame:IsShown() and ns.shell.docked, "opens docked beside the AH")
  expectEq(ns.shell.current(), "Buy")
  ns.shell.go("Sell")
  fire("AUCTION_HOUSE_CLOSED")
  expect(not GoldIntelFrame:IsShown() and not ns.shell.docked, "closes with the AH when it wasn't open before")
  ns.toggleUI("Farm")
  fire("AUCTION_HOUSE_SHOW")
  expectEq(ns.shell.current(), "Sell", "the AH page you used last")
  fire("AUCTION_HOUSE_CLOSED")
  expect(GoldIntelFrame:IsShown() and ns.shell.current() == "Farm", "stays open, back on Farm")
end

function T.filters_sort_and_hide(ns)
  items(ns)
  GoldIntelDB.settings.ui = { guideDone = true }
  fire("AUCTION_HOUSE_SHOW")
  local rows = ns.shell.filterRows("Deals", ns.ahRows("Deals"))
  expectEq(#rows, 2)
  GoldIntelDB.settings.ui.filters.Deals = { ["10g"] = true }
  rows = ns.shell.filterRows("Deals", ns.ahRows("Deals"))
  expect(#rows == 1 and rows[1].id == 2772, "10g+ profit only")
  GoldIntelDB.settings.ui.filters.Deals = nil
  GoldIntelDB.settings.ui.sort.Deals = "name"
  rows = ns.shell.filterRows("Deals", ns.ahRows("Deals"))
  expect(rows[1].left == "Iron Ore", "sorted by name")
  -- right-click > Hide on this list
  local m = ns.shell.rowMenu("Deals", ns.ahRows("Deals")[1])
  for _, it in ipairs(m.items) do if it.text == "Hide on this list" then it.onClick() end end
  rows = ns.shell.filterRows("Deals", ns.ahRows("Deals"))
  expectEq(#rows, 1, "hidden")
  -- right-click > Add to cart (in game) shows on the Cart page and is saved for the app
  for _, it in ipairs(m.items) do if it.text == "Add to cart (buy here)" then it.onClick() end end
  expect(GoldIntelDB.cartAdd and GoldIntelDB.cartAdd[1].id == 2589, "added in game")
  local cart = ns.ahRows("Shopping")
  local found
  for _, r in ipairs(cart) do if r.id == 2589 and r.cart then found = r end end
  expect(found and found.want == 20 and found.max == 100, "on the Cart page with its target")
  for _, it in ipairs(m.items) do if it.text == "Show in the app" then it.onClick() end end
  expect(GoldIntelLink:IsShown(), "link window")
end

function T.post_next_posts_only_the_filtered_group(ns)
  items(ns)
  GoldIntelDB.settings.ui = { guideDone = true, filters = { Sell = { gear = true } } }
  MOCK.bags[0] = { [1] = { itemID = 2589, stackCount = 20, quality = 1 }, [2] = { itemID = 6000, stackCount = 1, quality = 2 } }
  fire("AUCTION_HOUSE_SHOW")
  ns.shell.go("Sell")
  local shown = ns.shell.filterRows("Sell", ns.ahRows("Sell"))
  expect(#shown == 1 and shown[1].id == 6000, "only gear shown")
  press(ns.postNext)
  expect(contains(MOCK.calls, "SendSearchQuery 6000"), "gear first (search)")
  expect(not contains(MOCK.calls, "SendSearchQuery 2589"), "never the cloth")
  expect(ns.shell.sellGroupLabel() == "Gear", tostring(ns.shell.sellGroupLabel()))
end

function T.action_bar_follows_the_page(ns)
  items(ns)
  GoldIntelDB.settings.ui = { guideDone = true }
  fire("AUCTION_HOUSE_SHOW")
  local bar = GoldIntelFrame.bar
  ns.shell.go("Sell"); expect(bar.main:GetText():find("Post next"), bar.main:GetText())
  expectEq(bar.alt:GetText(), "Skip")
  MOCK.owned = { { auctionID = 9, itemKey = { itemID = 2589 }, quantity = 5, buyoutAmount = 150, status = 0 } }
  fire("OWNED_AUCTIONS_UPDATED")
  ns.shell.go("Auctions"); expect(bar.main:GetText():find("Check next"), bar.main:GetText())
  bar.main:Click()
  expect(contains(MOCK.calls, "SendSearchQuery 2589"), "the bar's button does the action")
  ns.shell.go("Scan"); expect(bar.main:GetText():find("Quick scan", 1, true), bar.main:GetText())
  expect(bar.status:GetText():find("Auctionator", 1, true), bar.status:GetText())
  ns.shell.go("Farm"); expectEq(bar.main:GetText(), "Start session")
  bar.main:Click(); expect(ns.session ~= nil, "session started from the bar")
  ns.shell.go("Home"); expectEq(bar.main:GetText(), "Save now")
end

function T.badges_and_sold_toast(ns)
  items(ns)
  GoldIntelDB.settings.ui = { guideDone = true }
  fire("AUCTION_HOUSE_SHOW")
  MOCK.owned = { { auctionID = 9, itemKey = { itemID = 2589 }, quantity = 5, buyoutAmount = 150, status = 0 } }
  fire("OWNED_AUCTIONS_UPDATED")
  ns.idForName = function(n) return n == "Linen Cloth" and 2589 or nil end
  fire("CHAT_MSG_SYSTEM", "A buyer has been found for your auction of Linen Cloth.")
  local n, gold = ns.soldToday()
  expect(n == 1 and gold == 750, "one sale at 5 x 150: " .. tostring(gold))
  expect(GoldIntelToast:IsShown() and GoldIntelToast.title:GetText():find("Linen Cloth"), "toast")
  ns.shell.refresh()
  local b = GoldIntelFrame.badges
  expect(b.sold.label:GetText():find("Sold 1"), b.sold.label:GetText())
  expect(b.listed.label:GetText() == "Listed 1", b.listed.label:GetText())
  advance(6)
  expect(not GoldIntelToast:IsShown(), "toast goes away")
end

function T.compact_sidebar_and_guide(ns)
  items(ns)
  ns.toggleUI("Home")
  advance(1)
  expectEq(ns.shell.guideStep(), 1, "guide on the first open")
  for _ = 1, 3 do
    local f = GoldIntelFrame
    -- press Next / Done
    local g = ns.shell.guideStep()
    if g then ns.shell.guide(g + 1) end
  end
  expect(GoldIntelDB.settings.ui.guideDone and not ns.shell.guideStep(), "guide done")
  GoldIntelFrame.compactBtn:Click()
  expect(GoldIntelDB.settings.ui.compact and not GoldIntelFrame.nav:IsShown(), "compact hides the sidebar and page")
  GoldIntelFrame.compactBtn:Click()
  expect(GoldIntelFrame.nav:IsShown(), "back")
  GoldIntelFrame.navToggle:Click()
  expect(GoldIntelDB.settings.ui.navMini and not GoldIntelFrame.nav.buttons[1].label:IsShown(), "icons only")
  ns.toggleUI("More")
  expect(ns.shell.current() == "More", "settings page builds")
end

function T.mail_helper(ns)
  items(ns)
  MOCK.inbox = {
    { sender = "Horde Auction House", subject = "Auction successful: Linen Cloth", money = 1900 },
    { sender = "Horde Auction House", subject = "Auction won: Iron Ore", hasItem = true, item = { name = "Iron Ore", itemID = 2772, count = 10 } },
    { sender = "Bob", subject = "hi", hasItem = true, item = { name = "Silk Cloth", itemID = 4306, count = 5 } },
  }
  fire("MAIL_SHOW")
  expect(GoldIntelMailBar, "buttons on the mailbox")
  -- cart only: just the ore (it's in the cart)
  GoldIntelData.cart = { { k = "c1", id = 2772, q = 10, max = 300, at = "horde", to = "", g = "craft" } }
  ns.mailCollect("cart")
  advance(3)
  expectEq(#calls("TakeInboxItem"), 1, "only the cart item")
  expectEq(#calls("TakeInboxMoney"), 0, "no gold in cart mode")
  ns.mailCollect("all")
  advance(3)
  expectEq(#calls("TakeInboxMoney"), 1)
  expectEq(#calls("TakeInboxItem"), 2, "and the rest")
  expectEq(#MOCK.inbox, 0, "empty")
  -- bags full stops it
  MOCK.inbox = { { sender = "Bob", subject = "x", hasItem = true, item = { name = "Silk Cloth", itemID = 4306, count = 5 } } }
  MOCK.bagsFull = true
  ns.mailCollect("all")
  advance(3)
  expect(not ns.mail.running and ns.mail.status:find("full"), tostring(ns.mail.status))
end

function T.send_crafting_materials_to_the_crafter(ns)
  items(ns)
  MOCK.player = "Mainguy"
  GoldIntelData.mailPlan = { id = 111, items = { { to = "Gearhead", id = 2589, q = 25 }, { to = "Gearhead", id = 2772, q = 3 },
                                                 { to = "Mainguy", id = 4306, q = 5 }, { to = "Smith", id = 2772, q = 1 } } }
  MOCK.bags[0] = { [1] = { itemID = 2589, stackCount = 20 }, [2] = { itemID = 2589, stackCount = 20 },
                   [3] = { itemID = 2772, stackCount = 10 }, [4] = { itemID = 4306, stackCount = 20 } }
  fire("MAIL_SHOW")
  local todo = ns.materialsToSend()
  expect(#todo == 2 and todo[1].to == "Gearhead" and todo[1].total == 28, "Gearhead: 25 linen + 3 ore; not to myself")
  expect(GoldIntelMailBar.send:IsShown(), "shown"); expect(tostring(GoldIntelMailBar.send:GetText()):find("Gearhead"), tostring(GoldIntelMailBar.send:GetText()))
  press(ns.sendNextMaterials)                                -- press 1: attach
  expect(not contains(MOCK.calls, "SendMail"), "nothing sent on the attach press")
  expect(tostring(ns.mail.status):find("press Send again"), tostring(ns.mail.status))
  fire("MAIL_SEND_INFO_UPDATE")
  press(ns.sendNextMaterials)                                -- press 2: send what's attached
  expect(contains(MOCK.calls, "SendMail Gearhead 2589x20,2589x5,2772x3"), table.concat(MOCK.calls, " | "))
  fire("MAIL_SEND_SUCCESS")
  expectEq(GoldIntelDB.mailSent.sent["Gearhead:2589"], 25)
  todo = ns.materialsToSend()
  expect(#todo == 1 and todo[1].to == "Smith", "next press: the other crafter")
  press(ns.sendNextMaterials); press(ns.sendNextMaterials)
  fire("MAIL_FAILED")
  expect(not GoldIntelDB.mailSent.sent["Smith:2772"], "a failed mail isn't counted")
  -- a new plan starts over
  GoldIntelData.mailPlan.id = 222
  expect(ns.materialsToSend()[1].to == "Gearhead", "new plan")
end

function T.bag_marks(ns)
  items(ns)
  MOCK.bags[0] = { [1] = { itemID = 6000, stackCount = 1, quality = 2 }, [2] = { itemID = 2589, stackCount = 1, quality = 1 },
                   [3] = { itemID = 4306, stackCount = 1, quality = 0 } }
  expectEq(ns.bagMarkFor(0, 1), "auction")
  expectEq(ns.bagMarkFor(0, 3), nil, "junk: no mark")
  MOCK.items[2589].sell = 500                       -- vendor pays more than the AH after the cut
  GoldIntelDB.items[2589].sell = 500
  expectEq(ns.bagMarkFor(0, 2), "vendor")
end

function T.crafts_are_logged_in_batches(ns)
  local c = ns.char()
  c.recipes = c.recipes or {}
  c.recipes[3922] = { name = "Handful of Copper Bolts", reagents = {} }
  fire("UNIT_SPELLCAST_SUCCEEDED", "player", "cast-1", 3922)
  advance(3)
  fire("UNIT_SPELLCAST_SUCCEEDED", "player", "cast-2", 3922)      -- Create All: same batch
  fire("UNIT_SPELLCAST_SUCCEEDED", "player", "cast-3", 133)       -- a spell that isn't a recipe: ignored
  fire("UNIT_SPELLCAST_SUCCEEDED", "target", "cast-4", 3922)      -- not you: ignored
  expect(c.crafts and #c.crafts == 1 and c.crafts[1].n == 2, "one batch of 2")
  advance(60)
  fire("UNIT_SPELLCAST_SUCCEEDED", "player", "cast-5", 3922)
  expect(#c.crafts == 2 and c.crafts[2].n == 1, "a later craft starts a new batch")
end

function T.minimap_menu(ns)
  items(ns)
  local m = ns.minimapMenu()
  local texts = {}
  for _, it in ipairs(m.items) do texts[#texts + 1] = it.text end
  local all = table.concat(texts, "|")
  expect(all:find("Open Gold Intel") and all:find("Cart") and all:find("sniper") and all:find("farming"), all)
  for _, it in ipairs(m.items) do if it.text == "Cart" then it.onClick() end end
  expectEq(ns.shell.current(), "Cart")
end

return T

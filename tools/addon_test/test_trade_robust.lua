-- Bug hunt remediation (addontrade), roadmap 6.2 addon robustness:
--   GB-072 MAIL_CLOSED clears the local prepared mail (no global)   GB-073 Collect all counts what arrived
--   GB-086 Collectors before PLAYER_LOGIN                           GB-087 a renamed addon folder
--   GB-089 the AH message throttle for every request                GB-090 quote release outside a press
--   GB-091 the sniper ignores Blizzard's own browse results         GB-155 addonUpdateNote's pcall
-- (GB-125 quickScanBlocked: test_ahpanel / test_press)
local T = {}

function T._data()
  return { v = 1, t = MOCK.time, vendor = {}, app = "http://127.0.0.1:9999",
    markets = { horde = { t = MOCK.time - 600, items = { [2589] = "120,110,40,130,", [2772] = "1200,1100,40,1300," },
      deals = {}, cross = {}, toVendor = {}, vendorFlips = {}, shopping = {}, watch = {}, recipes = {} } } }
end

local function items(ns)
  MOCK.items[2589] = { name = "Linen Cloth", sell = 13, stack = 20, classID = 7 }
  MOCK.items[2772] = { name = "Iron Ore", sell = 50, stack = 20, classID = 7 }
  ns.catalogItem(2589); ns.catalogItem(2772)
  GoldIntelDB.settings.ui = { guideDone = true }
end
local function calls(prefix)
  local n = {}
  for _, c in ipairs(MOCK.calls) do if c:sub(1, #prefix) == prefix then n[#n + 1] = c end end
  return n
end

-- GB-072 (r06): closing the mailbox drops the prepared mail; no global is written
function T.gb072_mail_closed_clears_the_prepared_mail(ns)
  items(ns)
  MOCK.player = "Mainguy"
  GoldIntelData.mailPlan = { id = 111, items = { { to = "Gearhead", id = 2589, q = 25 } } }
  MOCK.bags[0] = { [1] = { itemID = 2589, stackCount = 20 }, [2] = { itemID = 2589, stackCount = 20 } }
  fire("MAIL_SHOW")
  press(ns.sendNextMaterials)
  expectEq(GoldIntelMailBar.send:GetText(), "Mail it to Gearhead")
  rawset(_G, "prep", nil)
  fire("MAIL_CLOSED")
  MOCK.sendSlots = {}
  expectEq(rawget(_G, "prep"), nil, "no global prep")
  fire("MAIL_SHOW")
  expect(GoldIntelMailBar.send:GetText() ~= "Mail it to Gearhead", "not the stale prepared mail: " .. tostring(GoldIntelMailBar.send:GetText()))
  press(ns.sendNextMaterials)
  expect(ns.mail.status:find("^Attached"), "the next press prepares it again: " .. tostring(ns.mail.status))
  expectEq(#calls("SendMail"), 0, "nothing sent without the second press")
end

-- GB-073 (e11): a slow server: one take, the gold that arrived
function T.gb073_collect_all_counts_what_arrived(ns)
  items(ns)
  MOCK.inbox = { { sender = "Auction House", subject = "Auction successful", money = 100000 } }
  local pending = {}
  TakeInboxMoney = function(i) table.insert(MOCK.calls, "TakeInboxMoney " .. i); pending[#pending + 1] = i end
  fire("MAIL_SHOW"); advance(0.1)
  local start = MOCK.money
  ns.mailCollect("all")
  for _ = 1, 3 do advance(0.36) end                     -- 1 s of server lag
  for _, i in ipairs(pending) do local m = MOCK.inbox[i]; if m and m.money > 0 then MOCK.money = MOCK.money + m.money; m.money = 0 end end
  table.remove(MOCK.inbox, 1)
  fire("PLAYER_MONEY"); fire("MAIL_INBOX_UPDATE")
  advance(3)
  expectEq(#calls("TakeInboxMoney"), 1, "not taken again while the first take is in flight")
  expectEq(MOCK.money - start, 100000)
  local status = (GoldIntelMailBar.status:GetText():gsub("|c%x%x%x%x%x%x%x%x", ""):gsub("|r", ""))
  expect(status:find("Took 10g and 0 items"), status)
end

function T.gb073_items_are_counted_when_they_leave_the_mailbox(ns)
  items(ns)
  MOCK.inbox = { { sender = "Bob", subject = "x", hasItem = 1, item = { name = "Linen Cloth", itemID = 2589, count = 5 } },
                 { sender = "Ann", subject = "y", hasItem = 1, item = { name = "Iron Ore", itemID = 2772, count = 5 } } }
  fire("MAIL_SHOW")
  ns.mailCollect("all")
  advance(3)
  expect(GoldIntelMailBar.status:GetText():find("2 items"), GoldIntelMailBar.status:GetText())
end

-- GB-086: money and profession events before PLAYER_LOGIN log no error
function T.gb086_collectors_before_login(ns)
  local char = ns.char
  ns.char = function() return nil end
  local before = #(GoldIntelDB.errors or {})
  fire("PLAYER_MONEY"); fire("SKILL_LINES_CHANGED")
  ns.char = char
  expectEq(#(GoldIntelDB.errors or {}), before, "no errors recorded")
end

-- GB-087: a renamed folder still gets its ADDON_LOADED work (the name WoW passed to every file)
function T.gb087_addon_name_is_not_hard_coded(ns)
  expectEq(ns.ADDON, "GoldIntel")
  local src = {}
  for _, f in ipairs({ "Data.lua", "Deposits.lua", "Bounds.lua", "Sniper.lua", "Windows.lua", "Core.lua" }) do
    local h = io.open(ADDON_DIR .. "/" .. f); src[f] = h:read("*a"); h:close()
    expect(not src[f]:find('name [~=]= "GoldIntel"'), f .. " compares the loaded addon with a fixed name")
  end
  expect(not src["Core.lua"]:find('meta, "GoldIntel"'), "the version lookup uses the loaded name")
end

-- GB-089: post, cancel, buy and Read my auctions wait for the AH's message throttle
function T.gb089_every_request_respects_the_throttle(ns)
  items(ns)
  fire("AUCTION_HOUSE_SHOW")
  C_AuctionHouse.IsThrottledMessageSystemReady = function() return false end
  fire("AUCTION_HOUSE_THROTTLED_MESSAGE_SENT")          -- in flight (a "not ready" alone is advisory)
  press(ns.queryOwned)
  expectEq(#calls("QueryOwnedAuctions"), 0, "not sent while busy")
  expect(ns.sell.message:find("busy"), ns.sell.message)
  expectEq(ns.press.sent, 0, "the press's request isn't spent")
  C_AuctionHouse.IsThrottledMessageSystemReady = function() return true end
  press(ns.queryOwned)
  expectEq(#calls("QueryOwnedAuctions"), 1, "the next press sends it")
end

function T.gb089_a_dropped_message_fails_the_action_now(ns)
  items(ns)
  fire("AUCTION_HOUSE_SHOW")
  MOCK.owned = { { auctionID = 501, itemKey = { itemID = 2589 }, quantity = 20, buyoutAmount = 150, status = 0 } }
  fire("OWNED_AUCTIONS_UPDATED")
  ns.sell.ownedAt = ns.now()
  press(function() ns.ah.search(2589) end)
  MOCK.commodity[2589] = { { unitPrice = 95, quantity = 10 } }
  fire("COMMODITY_SEARCH_RESULTS_UPDATED", 2589)
  press(ns.cancelNext)
  expect(#calls("CancelAuction") == 1 and #ns.sell.acts == 1, "a cancel waiting for its answer")
  ns.onThrottleDropped()                                 -- what AUCTION_HOUSE_THROTTLED_MESSAGE_DROPPED runs
  expectEq(#ns.sell.acts, 0, "resolved now, not after 15 s")
  expect(ns.sell.message:find("throttle"), ns.sell.message)
  expectEq(ns.sell.cancelled[501], nil, "offered again")
end

-- GB-090: a quote is released through the one documented path, outside a press too
function T.gb090_quote_release_is_the_only_cancel_purchase(ns)
  items(ns)
  fire("AUCTION_HOUSE_SHOW")
  local released = 0
  C_AuctionHouse.CancelCommoditiesPurchase = function() released = released + 1 end
  press(function() ns.ah.search(2589, 100) end)
  MOCK.commodity[2589] = { { unitPrice = 90, quantity = 10 } }
  fire("COMMODITY_SEARCH_RESULTS_UPDATED", 2589)
  press(ns.buyNext)
  expect(ns.sell.buy and ns.sell.buy.state == "quoting", "quoting")
  fire("COMMODITY_PRICE_UPDATED", 200, 2000)            -- the price went up past the max: released (an event, no press)
  expectEq(released, 1)
  expectEq(ns.press.released, 1, "counted apart from the requests")
  expect(ns.press.lastRelease.why:find("max") and not ns.press.lastRelease.press, "outside a press, with its reason")
  local h = io.open(ADDON_DIR .. "/Selling.lua"); local src = h:read("*a"); h:close()
  expect(not src:find("CancelCommoditiesPurchase"), "Selling never calls it directly")
end

-- GB-091: Blizzard's own browse list isn't a sniper page
function T.gb091_sniper_ignores_foreign_browse_results(ns)
  items(ns)
  fire("AUCTION_HOUSE_SHOW")
  ns.features.sniper = true
  GoldIntelDB.settings.sniperMinProfit = 100
  ns.sniper.running, ns.sniper.state = true, "done"     -- a round finished; the user searches in Blizzard's window
  local read = ns.sniper.stats and ns.sniper.stats.read or 0
  MOCK.browse = { { itemKey = { itemID = 2772 }, minPrice = 100, totalQuantity = 1 } }
  MOCK.browseShown = 1
  fire("AUCTION_HOUSE_BROWSE_RESULTS_UPDATED")
  expectEq(#ns.sniper.hits, 0, "no hit from someone else's search")
  expectEq(ns.sniper.stats and ns.sniper.stats.read or 0, read)
  ns.sniper.state = "waiting"                            -- the sniper's own query
  fire("AUCTION_HOUSE_BROWSE_RESULTS_UPDATED")
  expectEq(#ns.sniper.hits, 1, "its own answer is read")
end

-- GB-155: a failing metadata lookup isn't the launched version ("Restart WoW" for nothing)
function T.gb155_update_note_checks_pcall(ns)
  GoldIntelData.addon = { v = ns.VERSION, restart = true }
  C_AddOns = C_AddOns or {}
  local real = C_AddOns.GetAddOnMetadata
  C_AddOns.GetAddOnMetadata = function() error("no such addon") end
  expectEq(ns.addonUpdateNote(), nil, "no restart note from an error message")
  C_AddOns.GetAddOnMetadata = function() return "0.0.1" end
  expect(ns.addonUpdateNote() and ns.addonUpdateNote().short == "Restart WoW", "a real older launched version still says so")
  C_AddOns.GetAddOnMetadata = real
end

-- GB-164: settings no version reads are no longer defaulted, and old saves drop them
function T.gb164_unread_setting_defaults_are_gone(ns)
  expectEq(GoldIntelDB.settings.autoRescan, nil)
  expectEq(GoldIntelDB.settings.sessionAutoStop, nil)
  GoldIntelDB.settings.autoRescan, GoldIntelDB.settings.sessionAutoStop = false, true
  fire("ADDON_LOADED", "GoldIntel")                    -- the next load of that save
  expect(GoldIntelDB.settings.autoRescan == nil and GoldIntelDB.settings.sessionAutoStop == nil, "dropped from an older save")
end

-- GB-165: dead functions removed; the list refresh has no never-defined cache branch
function T.gb165_dead_code_is_gone(ns)
  expect(ns.data.value == nil and ns.data.resetSeen == nil and ns.sessionVendorValue == nil and ns.inPress == nil, "removed")
  expect(ns.ah.refresh == nil and ns.ah.build == nil and type(ns.ah.toggle) == "function", "only /gi panel's shim stays")
  local h = io.open(ADDON_DIR .. "/Shell.lua"); local src = h:read("*a"); h:close()
  expect(not src:find("ahRowsCached"), "no call to an undefined cache")
end

return T

local T = {}

function T._data()
  return { v = 1, t = MOCK.time - 10 * 3600, vendor = {},
    markets = {
      horde = { t = MOCK.time - 600, items = {}, recipes = { [101] = "500,250,9001", [102] = "300,-20,9002", [103] = "100,900,9003" } },
      neutral = { t = MOCK.time - 10 * 3600, items = {} },
    } }
end

-- ── mail ──────────────────────────────────────────────────────────────────
function T.sales_purchases_and_returns_recorded_once(ns)
  MOCK.items[2589] = { name = "Linen Cloth", sell = 13 }
  ns.catalogItem(2589)
  MOCK.inbox = {
    { sender = "Horde Auction House", subject = "Auction successful: Linen Cloth", money = 1900, daysLeft = 29.5,
      invoice = { type = "seller", itemName = "Linen Cloth", buyer = "Bob", bid = 2000, buyout = 2000, deposit = 0, cut = 100, count = 20 } },
    { sender = "Blackwater Auction House", subject = "Auction won: Iron Ore", daysLeft = 28, hasItem = true,
      item = { name = "Iron Ore", itemID = 2772, count = 5 },
      invoice = { type = "buyer", itemName = "Iron Ore", buyer = "Sue", bid = 2500, buyout = 2500, count = 5 } },
    { sender = "Horde Auction House", subject = "Auction expired: Linen Cloth", daysLeft = 29.9, hasItem = true,
      item = { name = "Linen Cloth", itemID = 2589, count = 10 } },
    { sender = "Someone", subject = "hello", daysLeft = 3 },
    { sender = "Horde Auction House", subject = "Sale pending: Linen Cloth", daysLeft = 29.99,
      invoice = { type = "seller_temp_invoice", itemName = "Linen Cloth", bid = 500, count = 5 } },
  }
  expectEq(ns.scanMailbox(), 3)
  local c = ns.char()
  local s = c.sales[1]
  expect(s.id == 2589 and s.qty == 20 and s.gross == 2000 and s.cut == 100 and s.net == 1900 and s.buyer == "Bob", "sale fields")
  expect(math.abs(s.t - (MOCK.time - 0.5 * 86400)) < 2, "arrival time from days left")
  expect(c.purchases[1].id == 2772 and c.purchases[1].paid == 2500 and c.purchases[1].house:find("Blackwater"), "purchase")
  expect(c.returns[1].why == "expired" and c.returns[1].qty == 10, "expired auction")
  expect(contains(MOCK.printed, "Recorded 1 sale"), "summary printed")
  expectEq(ns.scanMailbox(), 0, "nothing twice")
  fire("MAIL_INBOX_UPDATE"); fire("MAIL_INBOX_UPDATE"); advance(1)
  expectEq(#c.sales, 1)
end

-- ── professions ───────────────────────────────────────────────────────────
function T.profession_rows_sorted_by_profit(ns)
  MOCK.recipeInfo = { [101] = { name = "Bolt", learned = true }, [102] = { name = "Shirt", learned = true },
                      [103] = { name = "Cloak", learned = true }, [104] = { name = "Unpriced", learned = true } }
  local rows = ns.profRows({ 101, 102, 103, 104 })
  expectEq(#rows, 3, "only priced recipes")
  expect(rows[1].name == "Cloak" and rows[3].name == "Shirt", "most profitable first")
  MOCK.recipeIDs = { 101, 102, 103, 104 }
  fire("TRADE_SKILL_SHOW"); advance(0.5)
  expect(GoldIntelProfPanel and GoldIntelProfPanel:IsShown(), "panel shown")
  expectEq(GoldIntelProfPanel.list.data[1].left, "Cloak", "list sorted by profit")
  GoldIntelProfPanel.list.rows[1]:Click()
  expect(contains(MOCK.calls, "OpenRecipe 103"), "click opens recipe")
  EventRegistry:TriggerEvent("ProfessionsRecipeList.SelectionChanged", {}, { data = { recipeInfo = { recipeID = 101 } } })
  expect(GoldIntelProfPanel.selected:GetText():find("profit"), "selected recipe numbers")
end

-- ── neutral reminder ──────────────────────────────────────────────────────
function T.neutral_reminder_when_stale(ns)
  MOCK.subzone = "Gadgetzan"
  expect(ns.checkNeutralReminder(), "10 h old: reminded")
  expect(contains(MOCK.printed, "Neutral AH prices are 10 h old"), tostring(MOCK.printed[#MOCK.printed]))
  expect(not ns.checkNeutralReminder(), "not again within 30 min")
end

function T.no_reminder_when_fresh_or_elsewhere(ns)
  MOCK.subzone = "Valley of Strength"
  expect(not ns.checkNeutralReminder(), "not in a neutral town")
  MOCK.subzone = "Booty Bay"
  table.insert(GoldIntelDB.scans, { neutral = true, t = MOCK.time - 600, tEnd = MOCK.time - 600, entries = {} })
  expect(not ns.checkNeutralReminder(), "fresh scan: no nag")
end

-- ── junk ──────────────────────────────────────────────────────────────────
function T.sells_grey_items_with_total(ns)
  MOCK.items[2589] = { name = "Linen Cloth", quality = 1, sell = 13 }
  MOCK.items[4865] = { name = "Ruined Pelt", quality = 0, sell = 5 }
  MOCK.items[3300] = { name = "Rabbit Foot", quality = 0, sell = 100 }
  MOCK.bags[0] = { { itemID = 4865, stackCount = 4, quality = 0 }, { itemID = 2589, stackCount = 20, quality = 1 },
                   { itemID = 3300, stackCount = 1, quality = 0 } }
  for i = 4, 16 do MOCK.bags[0][i] = { itemID = 4865, stackCount = 1, quality = 0 } end
  MerchantFrame:Show()
  fire("MERCHANT_SHOW")
  advance(60)
  local function sold() local n = 0; for _, c in ipairs(MOCK.calls) do if c:find("UseContainerItem") then n = n + 1 end end; return n end
  expectEq(sold(), 0, "nothing sold without a press")
  ns.sellJunk(true)                                  -- the button's press (Helpers.lua wires it with ns.pressed)
  expectEq(sold(), 10, "one press: up to 10")
  expect(contains(MOCK.printed, "Sold 10 junk item%(s%) for .* 5 more: press again"), "says what's left")
  advance(60)
  expectEq(sold(), 10, "the rest waits for the next press")
  ns.sellJunk(true)
  expectEq(sold(), 15, "2 + 13 grey stacks, not the linen")
  expect(MOCK.bags[0][2] ~= nil, "linen kept")
end

function T.junk_selling_turns_off_if_blocked(ns)
  MOCK.items[4865] = { name = "Ruined Pelt", quality = 0, sell = 5 }
  MOCK.bags[0] = { { itemID = 4865, stackCount = 1, quality = 0 }, { itemID = 4865, stackCount = 1, quality = 0 } }
  MOCK.forbid.UseContainerItem = true                 -- the client raises ADDON_ACTION_FORBIDDEN
  MerchantFrame:Show()
  fire("MERCHANT_SHOW"); advance(2)
  ns.sellJunk(true)
  expect(GoldIntelDB.settings.sellJunkBlocked, "remembered")
  expect(contains(MOCK.printed, "doesn't let addons sell"), "explained")
  local n = 0
  for _, c in ipairs(MOCK.calls) do if c:find("UseContainerItem") then n = n + 1 end end
  expectEq(n, 1, "stopped at the first refusal")
  expect(GoldIntelDB.diagnostics.blocked[1].event == "ADDON_ACTION_FORBIDDEN", "recorded for /gi diag")
end

-- ── options + minimap + slash ─────────────────────────────────────────────
function T.options_registered_and_toggle(ns)
  expectEq(#Settings.categories, 1, "options page registered")
  ns.openOptions()
  expectEq(MOCK.openedSettings, "Gold Intel")
  SlashCmdList.GOLDINTEL("tooltip")
  expectEq(GoldIntelDB.settings.tooltip, false)
  SlashCmdList.GOLDINTEL("minimap")
  expect(GoldIntelDB.settings.minimap.hide and not GoldIntelMinimapButton:IsShown(), "minimap hidden")
  SlashCmdList.GOLDINTEL("save")
  expect(MOCK.reloaded, "old commands still work")
end

function T.minimap_drag_angle(ns)
  local a = ns.minimapAngleFromCursor(150, 50, 50, 50, 1)
  expect(math.abs(a - 0) < 0.01, "right of centre = 0 degrees")
  a = ns.minimapAngleFromCursor(50, 150, 50, 50, 1)
  expect(math.abs(a - 90) < 0.01, "above = 90")
end

function T.save_prompt_uses_secure_reload_button(ns)
  ns.offerSave("Auction scan complete: 10 listings.")
  local f = GoldIntelSavePrompt
  expect(f and f:IsShown(), "prompt shown")
  expect(f.yes.secure and f.yes._attrs.type == "macro" and f.yes._attrs.macrotext == "/reload", "secure /reload")
  expect(f.yes._template == "SecureActionButtonTemplate", "secure template")
  fire("PLAYER_REGEN_DISABLED")
  expect(not f:IsShown(), "closed as combat starts")
  MOCK.combat = true
  ns.askSave()
  expect(not f:IsShown() and contains(MOCK.printed, "Save after combat"), "never shown in combat")
end

function T.window_save_buttons_open_the_prompt(ns)
  ns.toggleUI(5)
  ns.markDirty("scans")
  ns.askSave()
  expect(GoldIntelSavePrompt:IsShown() and GoldIntelSavePrompt.text:GetText():find("1 scan"), "prompt with what's new")
end

function T.reset_and_errors_commands(ns)
  GoldIntelDB.settings.pos = { GoldIntelFrame = { "TOPLEFT", "TOPLEFT", 9999, 9999 } }
  ns.toggleUI(1)
  SlashCmdList.GOLDINTEL("reset")
  expect(GoldIntelDB.settings.pos == nil and not GoldIntelFrame:IsShown(), "positions cleared, window closed")
  expect(contains(MOCK.printed, "Windows reset"), "told")
  ns.logError("TEST", "boom")
  SlashCmdList.GOLDINTEL("errors")
  expect(contains(MOCK.printed, "TEST: boom"), "errors listed")
end

function T.trainer_services_recorded_with_filters_restored(ns)
  local filters = { available = 1, unavailable = 0, used = 0 }
  local svc = {
    { "Enchanting", "", "header" },
    { "Runed Silver Rod", "", "unavailable", "Enchanting", 100, 2500, 15 },
    { "Greater Magic Wand", "", "available", "Enchanting", 70, 600, 10 },
  }
  _G.GetTrainerServiceTypeFilter = function(f) return filters[f] == 1 end
  _G.SetTrainerServiceTypeFilter = function(f, on) filters[f] = on end
  _G.GetNumTrainerServices = function() return #svc end
  _G.GetTrainerServiceInfo = function(i) return svc[i][1], svc[i][2], svc[i][3] end
  _G.GetTrainerServiceSkillReq = function(i) return svc[i][4], svc[i][5], true end
  _G.GetTrainerServiceCost = function(i) return svc[i][6] end
  _G.GetTrainerServiceLevelReq = function(i) return svc[i][7] end
  fire("TRAINER_SHOW"); advance(1)
  local book = GoldIntelDB.trainers and GoldIntelDB.trainers.Enchanting
  expect(book and book["Runed Silver Rod"].s == 100 and book["Runed Silver Rod"].c == 2500, "unavailable service recorded")
  expect(book["Greater Magic Wand"].l == 10, "level")
  expect(book["Enchanting"] == nil, "header skipped")
  expectEq(filters.unavailable, 0, "filter restored")
  expectEq(filters.available, 1, "filter kept")
end

return T

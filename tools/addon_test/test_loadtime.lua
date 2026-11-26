-- Clean-up of data the app already imported, and the new windows.
local T = {}
local NOW = 1795600000

local function seed()
  GoldIntelDB = { accountKey = "acct-1", savedAt = NOW - 100, settings = {}, items = {}, vendors = {}, account = {},
    scans = { { id = "a", t = NOW - 5000, tEnd = NOW - 4900, entries = { "1,1,1,0,,," } },
              { id = "b", t = NOW - 50, tEnd = NOW - 40, entries = { "1,1,1,0,,," } } },
    sessions = { { id = "s1", startT = NOW - 9000, endT = NOW - 8000, items = {} } },
    positions = { old = { k = "npc", id = 1, map = 1, x = 1, y = 1, t = NOW - 3000 },
                  new = { k = "npc", id = 2, map = 1, x = 1, y = 1, t = NOW - 10 } },
    characters = { ["Player-1-00000001"] = { info = { name = "Tester" }, professions = {}, recipes = {}, inventory = {},
      moneyLog = { { seq = 1, t = NOW - 2000, delta = 5 }, { seq = 2, t = NOW - 20, delta = 5 } },
      sales = { { t = NOW - 90000, rt = NOW - 1000, name = "x" }, { t = NOW - 90000, rt = NOW - 5, name = "y" }, { t = NOW - 1 } } } },
  }
end

function T._data()
  seed()
  return { v = 1, t = NOW, markets = {}, ack = { ["acct-1"] = NOW - 100, other = NOW } }
end

function T.imported_records_dropped_newer_kept(ns)
  local db = GoldIntelDB
  expectEq(#db.scans, 1, "imported scan dropped")
  expectEq(db.scans[1].id, "b")
  expectEq(#db.sessions, 0)
  expect(db.positions.old == nil and db.positions.new ~= nil, "positions")
  local c = db.characters["Player-1-00000001"]
  expectEq(#c.moneyLog, 1)
  expectEq(#c.sales, 2, "kept: recorded after the import, and an old record without rt")
  expect(db.account.pruned and db.account.pruned.n == 5, "noted: " .. tostring(db.account.pruned and db.account.pruned.n))
end

function T.other_accounts_ack_is_ignored(ns)
  seed()
  GoldIntelDB.accountKey = "acct-2"
  GoldIntelData.ack = { ["acct-1"] = NOW }
  expectEq(ns.pruneImported(), 0)
end

function T.ack_newer_than_our_last_save_is_ignored(ns)
  seed()
  GoldIntelData.ack = { ["acct-1"] = NOW + 999 }
  expectEq(ns.pruneImported(), 0, "never trust an ack for a save we didn't make")
end

function T.logout_stamps_the_save(ns)
  fire("PLAYER_LOGOUT")
  expectEq(GoldIntelDB.savedAt, MOCK.time)
  expect(type(GoldIntelDB.accountKey) == "string", "account key")
end

function T.main_window_tabs_and_save_banner(ns)
  ns.toggleUI(1)
  expect(GoldIntelFrame:IsShown(), "window shown")
  ns.markDirty("scans")
  ns.markDirty("sales", 3)
  local n, what = ns.dirtySummary()
  expectEq(n, 4)
  expect(what:find("1 scan") and what:find("3 mail records"), what)
  for i = 1, 5 do ns.toggleUI(i) end
  expectEq(GoldIntelDB.settings.ui.page, "More", "remembers the page")
  for _, k in ipairs({ "Buy", "Cart", "Sell", "Auctions", "Snipe", "Scan", "Farm", "Route", "Home" }) do ns.shell.go(k) end
  expectEq(ns.shell.current(), "Home")
  ns.toggleUI()
  expect(not GoldIntelFrame:IsShown(), "toggled off")
end

function T.recipe_collection_debounced(ns)
  local calls = 0
  local real = C_TradeSkillUI.GetAllRecipeIDs
  C_TradeSkillUI.GetAllRecipeIDs = function() calls = calls + 1; return {} end
  for _ = 1, 20 do fire("TRADE_SKILL_LIST_UPDATE") end
  advance(1)
  expectEq(calls, 1, "20 bursts -> one read")
  C_Timer.After(0, function() end)
  C_TradeSkillUI.GetAllRecipeIDs = real
end

return T

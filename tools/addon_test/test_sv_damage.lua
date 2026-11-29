-- GB-148 S5 (EDGE-015): wrong types inside the SavedVariables themselves (a hand edit, a damaged file, a
-- tool). The addon's own load / migration (Core.lua) must never throw at login: a damaged field is
-- replaced with an empty one, its old value kept under GoldIntelDB.damaged, and the addon works.
local T = {}

function T._data()
  GoldIntelDB = { schema = "2", accountKey = { 1 }, characters = "x", items = 5, vendors = true, scans = "s",
                  sessions = 7, diagnostics = "d", settings = 3, account = false, errors = "e", savedAt = "x",
                  durations = 5, cartBought = "x", cartAdd = 4, tabReq = 2 }
  GoldIntelCharDB = "broken"
  return nil
end

function T.damaged_fields_do_not_throw_at_login(ns)
  local db = GoldIntelDB
  expect(type(db.errors) == "table" or db.errors == nil, "errors usable: " .. type(db.errors))
  for _, e in ipairs(type(db.errors) == "table" and db.errors or {}) do
    error("an error at load: " .. tostring(e.where) .. ": " .. tostring(e.err))
  end
  for _, k in ipairs({ "characters", "items", "vendors", "scans", "sessions", "diagnostics", "settings", "account" }) do
    expectEq(type(db[k]), "table", k)
  end
  expectEq(type(db.accountKey), "string", "a usable account key")
  expectEq(type(db.tabReq), "table", "tabReq")
  expectEq(type(GoldIntelCharDB), "table", "per-character data")
  expect(type(ns.char()) == "table" and type(ns.char().recipes) == "table", "this character's record")
  expectEq(db.damaged.characters, "x", "the damaged value is kept, not silently dropped")
  expectEq(db.damaged.settings, 3)
  expectEq(db.settings.promptSave, true, "defaults applied")
  expect(contains(MOCK.printed, "damaged field"), "said at login")
  -- the addon works after it: a log line, a save stamp
  ns.logError("test", "x")
  fire("PLAYER_LOGOUT")
  expectEq(type(db.savedAt), "number")
end

function T.damaged_character_record_is_repaired(ns)
  local key = ns.charKey()
  GoldIntelDB.characters[key] = { info = "x", recipes = 5, professions = "p", inventory = true, moneyLog = 3 }
  GoldIntelDB.errors = {}
  fire("PLAYER_LOGIN")
  advance(10)
  local c = ns.char()
  for _, k in ipairs({ "recipes", "professions", "inventory", "moneyLog" }) do expectEq(type(c[k]), "table", k) end
  for _, e in ipairs(GoldIntelDB.errors) do error("an error at login: " .. tostring(e.where) .. ": " .. tostring(e.err)) end
end

function T.not_a_table_at_all(ns)
  GoldIntelDB, GoldIntelCharDB = 42, nil
  fire("ADDON_LOADED", "GoldIntel")
  fire("PLAYER_LOGIN")
  advance(10)
  expectEq(type(GoldIntelDB), "table")
  expectEq(GoldIntelDB.damaged.root, 42)
  expectEq(type(GoldIntelDB.characters[ns.charKey()]), "table")
end

-- a damaged window setting (the sub-list saved as a name, a filters table as a number) never breaks a page
function T.damaged_window_settings_do_not_break_pages(ns)
  GoldIntelDB.settings.ui = 5                                -- repro e01 S5: the whole window setting a number
  GoldIntelDB.errors = {}
  local ok0, err0 = pcall(ns.toggleUI)
  expect(ok0, tostring(err0))
  ns.toggleUI()
  GoldIntelDB.settings.ui = { guideDone = true, sub = { Buy = "Deals" }, filters = 5 }
  GoldIntelDB.errors = {}
  ns.toggleUI()
  local ok, err = pcall(ns.shell.go, "Buy", "Deals")
  expect(ok, tostring(err))
  expectEq(ns.shell.listName(), "Deals")
  for _, e in ipairs(GoldIntelDB.errors) do error("an error: " .. tostring(e.where) .. ": " .. tostring(e.err)) end
end

return T

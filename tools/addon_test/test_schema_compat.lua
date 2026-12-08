-- GB-146 (INT-019): saved data written by a newer Gold Intel (a higher export schema) is never re-labelled
-- as this version's format nor rewritten: the addon runs read-only on a copy and WoW saves the newer
-- data untouched. The stamp is never downgraded.
local T = {}

-- a format newer than this version's own (set from ns.EXPORT_SCHEMA by each test)
local own = 3

local function newer()
  return { schema = own + 1, accountKey = "acc-new", addonVersion = "9.0.0", savedAt = 1795000000,
           settings = "packed-by-v3",                 -- a type this version would 'repair'
           scans = { { id = "s1", t = 1795000000, entries = "v3-format" } },
           futureThing = { a = { 1, 2, 3 } }, characters = {} }
end

local function same(a, b, path)
  path = path or "GoldIntelDB"
  if type(a) ~= type(b) then error(path .. ": " .. type(a) .. " vs " .. type(b), 2) end
  if type(a) ~= "table" then
    if a ~= b then error(path .. ": " .. tostring(a) .. " vs " .. tostring(b), 2) end
    return
  end
  for k, v in pairs(a) do same(v, b[k], path .. "." .. tostring(k)) end
  for k in pairs(b) do if a[k] == nil then error(path .. "." .. tostring(k) .. " added", 2) end end
end

local function load(sv, charDB)
  GoldIntelDB, GoldIntelCharDB = sv, charDB
  fire("ADDON_LOADED", "GoldIntel")
  fire("PLAYER_LOGIN")
  advance(10)
end

function T.gb146_newer_schema_is_kept_and_never_rewritten(ns)
  MOCK.printed = {}
  own = ns.EXPORT_SCHEMA
  load(newer(), { ui = "v3" })
  expectEq(ns.readOnly, ns.EXPORT_SCHEMA + 1, "read-only mode")
  expectEq(GoldIntelDB.schema, ns.EXPORT_SCHEMA + 1, "the stamp is not downgraded, even in the working copy")
  expect(contains(MOCK.printed, "only reads it"), "a chat notice")
  -- the session works on the copy: errors, a scan, logout stamping
  ns.logError("test", "x")
  expectEq(type(GoldIntelDB.settings), "table", "the working copy is usable")
  fire("PLAYER_LOGOUT")
  same(GoldIntelDB, newer())
  same(GoldIntelCharDB, { ui = "v3" })
end

function T.gb146_reload_stays_read_only(ns)
  own = ns.EXPORT_SCHEMA
  load(newer(), nil)
  fire("PLAYER_LOGOUT")
  load(GoldIntelDB, GoldIntelCharDB)
  fire("PLAYER_LOGOUT")
  same(GoldIntelDB, newer())
  expectEq(GoldIntelCharDB, nil)
end

function T.gb146_own_and_older_schemas_are_stamped_as_own(ns)
  load({ schema = 1, accountKey = "a" }, nil)
  expectEq(ns.readOnly, nil)
  expectEq(GoldIntelDB.schema, ns.EXPORT_SCHEMA)
  fire("PLAYER_LOGOUT")
  expectEq(GoldIntelDB.schema, ns.EXPORT_SCHEMA)
  expectEq(type(GoldIntelDB.savedAt), "number", "normal mode saves")
  load({ schema = ns.EXPORT_SCHEMA, accountKey = "a" }, nil)
  expectEq(ns.readOnly, nil)
  expectEq(GoldIntelDB.schema, ns.EXPORT_SCHEMA)
end

return T

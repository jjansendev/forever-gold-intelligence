-- My auctions: one row per auction when the app's rows and the AH's live list are the same auctions
-- (2026-11-28 in-game report at the Neutral AH: every auction twice, "4 h"/"cheapest" from the app and
-- "new"/"not checked" live), and the owned-auction unit price (GI-031: a commodity's per-unit
-- buyoutAmount divided by the quantity a second time). Items, ids and prices are synthetic.
local T = {}

local FISH, DIAMOND, THREAD, SWORD = 6533, 11754, 2320, 9001

local function row(id, item, aid, q, u, extra)
  local r = { id = id, item = item, n = "item " .. item, ch = "Tester-Forever", h = "neutral", aid = aid, q = q, u = u,
              st = "a", seen = MOCK.time - 4 * 3600, cn = u }
  for k, v in pairs(extra or {}) do r[k] = v end
  return r
end

function T._data()
  return { v = 2, vm = 1, t = MOCK.time, vendor = {}, app = "http://127.0.0.1:9999",
    markets = { horde = { id = "forever.us.pvp.horde", t = MOCK.time - 600, cur = 1, items = {}, deals = {}, cross = {},
                          toVendor = {}, vendorFlips = {}, shopping = {}, watch = {}, recipes = {} },
                neutral = { id = "forever.us.pvp.neutral", t = MOCK.time - 600, cur = 1, items = {}, deals = {}, cross = {},
                            toVendor = {}, vendorFlips = {}, shopping = {}, watch = {}, recipes = {} } },
    ext = { v = 1, auctions = { v = 1, t = MOCK.time - 300, mine = { rows = {} }, sum = {}, done = {} } } }
end

local function setup(rows)
  MOCK.items[FISH] = { name = "Aquadynamic Fish Attractor", stack = 20 }
  MOCK.items[DIAMOND] = { name = "Black Diamond", stack = 20 }
  MOCK.items[THREAD] = { name = "Coarse Thread", stack = 20 }
  MOCK.items[SWORD] = { name = "Test Sword", stack = 1 }
  MOCK.subzone = "Booty Bay"                                  -- the Neutral AH
  GoldIntelDB.settings.ui = { guideDone = true }
  GoldIntelData.ext.auctions.mine.rows = rows
  fire("AUCTION_HOUSE_SHOW")
end

local function live(list)
  MOCK.owned = {}
  for _, a in ipairs(list) do
    MOCK.owned[#MOCK.owned + 1] = { auctionID = a[1], itemKey = { itemID = a[2] }, quantity = a[3], buyoutAmount = a[4], status = 0 }
  end
  fire("OWNED_AUCTIONS_UPDATED")
end

local function merged(ns)
  local out, n = {}, 0
  for _, r in ipairs((ns.tabAuctions.mineRows(GoldIntelData.ext.auctions))) do out[r.id] = r; n = n + 1 end
  return out, n
end

function T.realm_suffixed_name_at_the_neutral_house_merges_by_auction_id(ns)
  -- the app's rows as in the report: its unit 1c (454 / 326); live: 4s 54c each
  setup({ row("a:1:9001", FISH, 9001, 326, 1), row("a:1:9002", DIAMOND, 9002, 79, 1), row("a:1:9003", DIAMOND, 9003, 320, 0),
          row("a:1:9004", THREAD, 9004, 46, 1, { ch = "Tester Smith" }) })
  expectEq(ns.data.currentKind(), "neutral")
  live({ { 9001, FISH, 326, 454 }, { 9002, DIAMOND, 79, 100 }, { 9003, DIAMOND, 320, 100 }, { 9004, THREAD, 46, 45 } })
  local r, n = merged(ns)
  expectEq(n, 4, "one row per auction, nothing twice")
  for _, id in ipairs({ "a:1:9001", "a:1:9002", "a:1:9003", "a:1:9004" }) do
    expectEq(r[id].src, "live", id .. " is the live auction")
  end
  expectEq(r["a:1:9001"].u, 454, "the live unit price (per unit for a commodity)")
  expectEq(r["a:1:9001"].au, 1, "the app's differing unit kept for the tooltip")
  expectEq(r["a:1:9004"].u, 45)
end

function T.guid_decides_when_the_row_has_one(ns)
  -- same bare name on another realm (another GUID): not this character's auction, never "gone"
  setup({ row("a:1:1", FISH, 1, 326, 454, { g = "Player-1-00000001", ch = "Somebody" }),
          row("a:2:2", FISH, 2, 10, 454, { g = "Player-2-00000099", ch = "Tester-Otherrealm" }) })
  live({ { 1, FISH, 326, 454 } })
  local r, n = merged(ns)
  expectEq(n, 2)
  expectEq(r["a:1:1"].src, "live", "the GUID matches even if the stored name doesn't")
  expectEq(r["a:2:2"].src, "app", "another character with the same name stays the app's")
end

function T.rows_without_ids_match_item_qty_and_unit_once(ns)
  setup({ row("x1", DIAMOND, nil, 79, 100), row("x2", DIAMOND, nil, 320, 100), row("x3", THREAD, nil, 62, 45),
          row("x4", SWORD, nil, 1, 5000, { h = "horde" }) })
  live({ { 31, DIAMOND, 320, 100 }, { 32, DIAMOND, 79, 100 }, { 33, THREAD, 46, 45 } })
  local r, n = merged(ns)
  expectEq(r.x1.src, "live"); expectEq(r.x1.q, 79)
  expectEq(r.x2.src, "live"); expectEq(r.x2.q, 320)
  expectEq(r.x3.src, "gone", "62 thread: no live auction of that size here")
  expectEq(r.x4.src, "app", "another house's row is left alone")
  expect(r["live:33"] and r["live:33"].src == "new", "46 thread posted since")
  expectEq(n, 5)
end

function T.an_id_match_never_claims_two_rows(ns)
  setup({ row("a", FISH, 7, 326, 454), row("b", FISH, nil, 326, 454) })
  live({ { 7, FISH, 326, 454 } })
  local r = merged(ns)
  expectEq(r.a.src, "live")
  expectEq(r.b.src, "gone", "the id-less row can't take an auction an id already matched")
end

function T.bare_names(ns)
  local b = ns.tabAuctions.bareName
  expectEq(b("Jarragar-Forever"), "jarragar")
  expectEq(b("Jarragar Smith"), "jarragar")
  expectEq(b("jarragar"), "jarragar")
  expectEq(b(nil), nil)
end

-- the saved line (the app's input): a commodity whose item key isn't cached still gets its unit,
-- from the client's item cache when the catalogue has no stack size yet
function T.export_line_has_the_unit_when_the_key_is_not_cached(ns)
  setup({})
  MOCK.keyUncached[FISH] = true
  GoldIntelDB.items[FISH] = { name = "Aquadynamic Fish Attractor", sell = 5 }     -- catalogue without a stack size
  live({ { 4000000001, FISH, 326, 454 } })
  local line = ns.char().owned.n.list[1]
  expectEq(line, "6533,326,148004,0,0,4000000001,454", "whole auction, id past 2^31, unit")
  expectEq(ns.ownedLineTotal(line, FISH), 148004)
  -- an older line without the unit: the raw amount, read the same way
  expectEq(ns.ownedLineTotal("6533,326,454,0,0,5", FISH), 148004)
  expectEq(ns.ownedLineTotal("9001,2,9000,0,0,6", SWORD), 9000, "not stackable: already the whole auction")
  expectEq(ns.ownedLineTotal("9001,2,9000,0,0,6", FISH), nil, "another item")
end

return T

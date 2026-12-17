-- SPEC-1 (A1-A5): bags are read after login / bag changes, never at logout; an unreadable read keeps the
-- last record, a real empty is stored with slots > 0; bags + bank are read together; /gi scan.
local T = {}

local function setup(ns)
  MOCK.items[2589] = { name = "Linen Cloth" }
  ns.features.bankTabs = false
  ns.features.bags = true
end

function T.logout_keeps_the_bag_record(ns)
  setup(ns)
  MOCK.bags[0] = { [1] = { itemID = 2589, stackCount = 5 } }
  fire("BAG_UPDATE_DELAYED"); advance(1)
  local rec = ns.char().inventory.bags
  expectEq(rec.items[2589], 5)
  expect(rec.slots and rec.slots > 0, "slots stored")
  local t = rec.t
  MOCK.bags[0] = nil                               -- the client returns nothing at logout
  fire("PLAYER_LOGOUT"); advance(1)
  expectEq(ns.char().inventory.bags.items[2589], 5, "not erased")
  expectEq(ns.char().inventory.bags.t, t, "not re-stamped")
end

function T.unreadable_read_keeps_last_record_real_empty_is_stored(ns)
  setup(ns)
  MOCK.bags[0] = { [1] = { itemID = 2589, stackCount = 5 } }
  fire("BAG_UPDATE_DELAYED"); advance(1)
  MOCK.bags[0] = nil
  fire("BAG_UPDATE_DELAYED"); advance(1)           -- login too early / bags not there: 0 slots
  expectEq(ns.char().inventory.bags.items[2589], 5, "unknown keeps the record")
  MOCK.bags[0] = {}                                -- slots readable, nothing in them
  fire("BAG_UPDATE_DELAYED"); advance(1)
  local rec = ns.char().inventory.bags
  expect(next(rec.items) == nil, "real empty stored")
  expect(rec.slots > 0, "with slots > 0")
end

function T.unreadable_bank_keeps_record(ns)
  setup(ns)
  MOCK.bags[-1] = { [1] = { itemID = 2589, stackCount = 9 } }
  fire("BANKFRAME_OPENED"); advance(1)
  expectEq(ns.char().inventory.bank.items[2589], 9)
  expect(ns.char().inventory.bank.slots > 0)
  MOCK.bags[-1] = nil
  fire("PLAYERBANKSLOTS_CHANGED", 1); advance(1)
  expectEq(ns.char().inventory.bank.items[2589], 9, "kept")
  MOCK.bags[-1] = {}
  fire("PLAYERBANKSLOTS_CHANGED", 1); advance(1)
  expect(next(ns.char().inventory.bank.items) == nil, "real empty bank stored")
end

function T.bags_to_bank_move_keeps_total(ns)
  setup(ns)
  MOCK.bags[0] = { [1] = { itemID = 2589, stackCount = 20 } }
  MOCK.bags[-1] = {}
  fire("BANKFRAME_OPENED"); advance(1)
  local function total() local i = ns.char().inventory
    return (i.bags.items[2589] or 0) + (i.bank.items[2589] or 0) end
  expectEq(total(), 20)
  MOCK.bags[0][1] = nil                            -- moved to the bank
  MOCK.bags[-1][1] = { itemID = 2589, stackCount = 20 }
  fire("BAG_UPDATE_DELAYED"); fire("PLAYERBANKSLOTS_CHANGED", 1); advance(1)
  expectEq(total(), 20, "read together: not lost, not doubled")
  expectEq(ns.char().inventory.bank.items[2589], 20)
end

function T.scan_with_bank_closed_leaves_bank_alone(ns)
  setup(ns)
  MOCK.bags[0] = { [1] = { itemID = 2589, stackCount = 3 } }
  ns.char().inventory.bank = { t = 1000, items = { [2589] = 7 }, slots = 28 }
  MOCK.bags[-1] = { [1] = { itemID = 2589, stackCount = 99 } }   -- would show if wrongly read
  ns.scanInventory()
  expectEq(ns.char().inventory.bags.items[2589], 3, "bags read")
  expectEq(ns.char().inventory.bank.t, 1000, "bank untouched")
  expectEq(ns.char().inventory.bank.items[2589], 7)
end

function T.scan_via_slash_command(ns)
  setup(ns)
  MOCK.bags[0] = { [1] = { itemID = 2589, stackCount = 3 } }
  SlashCmdList.GOLDINTEL("scan")
  expectEq(ns.char().inventory.bags.items[2589], 3)
end

function T.farming_baseline_survives_an_unreadable_read(ns)
  setup(ns)
  MOCK.bags[0] = { [1] = { itemID = 2589, stackCount = 5 } }
  ns.startSession()
  MOCK.bags[0] = nil
  fire("BAG_UPDATE_DELAYED")                       -- unreadable: baseline must stay
  MOCK.bags[0] = { [1] = { itemID = 2589, stackCount = 5 } }
  fire("LOOT_OPENED")
  fire("BAG_UPDATE_DELAYED")
  expect((ns.session.items[2589] or 0) == 0, "the whole bag is not loot")
  ns.stopSession()
end

-- Amendment 1 and the code review: bank closed right after a move, unreadable slots, late item names.
local function total(ns)
  local i = ns.char().inventory
  return ((i.bags or { items = {} }).items[2589] or 0) + ((i.bank or { items = {} }).items[2589] or 0)
end

local function moveAndClose(ns, from, to)
  setup(ns)
  MOCK.bags[0], MOCK.bags[-1] = {}, {}
  MOCK.bags[from][1] = { itemID = 2589, stackCount = 20 }
  fire("BANKFRAME_OPENED"); advance(1)
  expectEq(total(ns), 20)
  MOCK.bags[from][1] = nil
  MOCK.bags[to][1] = { itemID = 2589, stackCount = 20 }
  fire("PLAYERBANKSLOTS_CHANGED", 1); fire("BAG_UPDATE_DELAYED"); advance(0.2)
  fire("BANKFRAME_CLOSED"); advance(5)
  expectEq(total(ns), 20, "neither doubled nor lost")
end
function T.withdraw_then_close_the_bank_at_once(ns) moveAndClose(ns, -1, 0) end
function T.deposit_then_close_the_bank_at_once(ns) moveAndClose(ns, 0, -1) end

function T.slots_that_cannot_be_read_are_not_an_empty_bag(ns)
  setup(ns)
  MOCK.bags[0] = { [1] = { itemID = 2589, stackCount = 20 } }
  fire("BAG_UPDATE_DELAYED"); advance(1)
  MOCK.bags[0] = { [1] = { itemID = { __secret = true }, stackCount = 20 } }
  fire("BAG_UPDATE_DELAYED"); advance(1)
  expectEq(total(ns), 20, "secret id: unknown")
  MOCK.bags[0] = { [1] = { itemID = 2589, stackCount = { __secret = true } } }
  fire("BAG_UPDATE_DELAYED"); advance(1)
  expectEq(total(ns), 20, "secret count: unknown")
  local old = C_Container.GetContainerItemInfo
  C_Container.GetContainerItemInfo = function() error("x") end
  fire("BAG_UPDATE_DELAYED"); advance(1)
  C_Container.GetContainerItemInfo = old
  expectEq(total(ns), 20, "an error: unknown")
end

function T.login_alone_fills_the_record(ns)
  setup(ns)
  MOCK.bags[0] = { [1] = { itemID = 2589, stackCount = 5 } }
  ns.char().inventory.bags = nil
  fire("PLAYER_LOGIN"); advance(1)
  expectEq(ns.char().inventory.bags.items[2589], 5)
end

function T.logout_does_not_read_even_with_slots_readable(ns)
  setup(ns)
  MOCK.bags[0] = { [1] = { itemID = 2589, stackCount = 5 } }
  fire("BAG_UPDATE_DELAYED"); advance(1)
  MOCK.bags[0] = {}                                -- slots still there, items gone
  fire("PLAYER_LOGOUT")
  expectEq(ns.char().inventory.bags.items[2589], 5)
end

function T.an_item_named_late_is_catalogued_on_a_later_read(ns)
  setup(ns)
  MOCK.items[777] = nil
  MOCK.bags[0] = { [1] = { itemID = 777, stackCount = 1 } }
  fire("BAG_UPDATE_DELAYED"); advance(1)
  MOCK.items[777] = { name = "Late", sell = 5 }
  fire("BAG_UPDATE_DELAYED"); advance(1)
  expect(GoldIntelDB.items[777] and GoldIntelDB.items[777].name == "Late", "asked again")
end

function T.mail_taken_with_unreadable_bags_is_not_loot(ns)
  setup(ns)
  MOCK.bags[0] = { [1] = { itemID = 2589, stackCount = 1 } }
  ns.startSession(); fire("MAIL_SHOW")
  MOCK.bags[0] = nil; fire("MAIL_CLOSED")
  MOCK.bags[0] = { [1] = { itemID = 2589, stackCount = 21 } }
  fire("LOOT_OPENED"); fire("BAG_UPDATE_DELAYED")
  expectEq(ns.session.items[2589] or 0, 0)
  ns.stopSession()
end

function T.scan_with_the_bank_open_reads_it_reports_and_offers_to_save(ns)
  setup(ns)
  MOCK.bags[0] = { [1] = { itemID = 2589, stackCount = 3 } }
  MOCK.bags[-1] = {}
  fire("BANKFRAME_OPENED"); advance(1)
  MOCK.bags[-1] = { [1] = { itemID = 2589, stackCount = 8 } }
  MOCK.printed, MOCK.calls = {}, {}
  ns.scanInventory()
  expectEq(ns.char().inventory.bank.items[2589], 8, "bank read")
  local said = table.concat(MOCK.printed, " ")
  expect(said:find("Bags: 1 item types", 1, true) and said:find("Bank: 1 item types", 1, true), said)
  expect(GoldIntelSavePrompt and GoldIntelSavePrompt:IsShown(), "offers to save")
  expectEq(#MOCK.calls, 0, "no auction house request")
end

function T.the_farm_page_has_the_scan_button(ns)
  setup(ns)
  GoldIntelDB.settings.ui = { guideDone = true }
  ns.toggleUI("Farm")
  local bar = GoldIntelFrame.bar
  expectEq(bar.alt:GetText(), "Scan inventory")
  MOCK.bags[0] = { [1] = { itemID = 2589, stackCount = 4 } }
  bar.alt:Click()
  expectEq(ns.char().inventory.bags.items[2589], 4)
end

function T.bank_open_but_unreadable_keeps_both_old_records(ns)
  setup(ns)
  MOCK.bags[0], MOCK.bags[-1] = {}, { [1] = { itemID = 2589, stackCount = 20 } }
  fire("BANKFRAME_OPENED"); advance(1)
  expectEq(total(ns), 20)
  MOCK.bags[0] = { [1] = { itemID = 2589, stackCount = 20 } }
  MOCK.bags[-1] = { [1] = { itemID = { __secret = true }, stackCount = 1 } }
  fire("BAG_UPDATE_DELAYED"); advance(1)
  expectEq(total(ns), 20, "not fresh bags beside an old bank")
end

function T.a_burst_of_bank_events_is_one_read_per_frame(ns)
  setup(ns)
  MOCK.bags[0], MOCK.bags[-1] = {}, { [1] = { itemID = 2589, stackCount = 2 } }
  fire("BANKFRAME_OPENED"); advance(1)
  local old, n = C_Container.GetContainerNumSlots, 0
  C_Container.GetContainerNumSlots = function(bag) if bag == -1 then n = n + 1 end; return old(bag) end
  for i = 1, 28 do fire("PLAYERBANKSLOTS_CHANGED", i) end
  advance(1)
  C_Container.GetContainerNumSlots = old
  expect(n >= 1 and n <= 2, "bank read " .. n .. " times")
end

function T.scan_names_the_slot_it_could_not_read(ns)
  setup(ns)
  MOCK.bags[0] = { [1] = { itemID = 2589, stackCount = 1 }, [2] = { itemID = { __secret = true }, stackCount = 1 } }
  MOCK.printed = {}
  ns.scanInventory()
  local said = table.concat(MOCK.printed, " ")
  expect(said:find("bag 0 slot 2", 1, true), said)
end

-- Both reviews: bags and bank are stored as a pair, by the events and by /gi scan.
function T.one_side_unreadable_keeps_both_old_records(ns)
  local function bad() return { [1] = { itemID = { __secret = true }, stackCount = 1 } } end
  local function linen() return { [1] = { itemID = 2589, stackCount = 20 } } end
  for _, scan in ipairs({ false, true }) do
    for _, case in ipairs({ { linen(), {}, bad(), linen() }, { {}, linen(), linen(), bad() } }) do
      setup(ns)
      fire("BANKFRAME_CLOSED")
      MOCK.bags[0], MOCK.bags[-1] = case[1], case[2]
      fire("BANKFRAME_OPENED"); advance(1)
      expectEq(total(ns), 20)
      MOCK.bags[0], MOCK.bags[-1] = case[3], case[4]
      if scan then ns.scanInventory() else fire("BAG_UPDATE_DELAYED"); advance(1) end
      expectEq(total(ns), 20, scan and "scan" or "event")
    end
  end
end

function T.a_hidden_slot_count_is_unknown_but_a_bag_the_client_lacks_is_skipped(ns)
  setup(ns)
  MOCK.bags[0] = { [1] = { itemID = 2589, stackCount = 5 } }
  MOCK.bags[1] = { [1] = { itemID = 2589, stackCount = 7 } }
  fire("BAG_UPDATE_DELAYED"); advance(1)
  expectEq(total(ns), 12)
  local old = C_Container.GetContainerNumSlots
  C_Container.GetContainerNumSlots = function(b) if b == 1 then return { __secret = true } end; return old(b) end
  fire("BAG_UPDATE_DELAYED"); advance(1)
  expectEq(total(ns), 12, "hidden: the last record stays")
  C_Container.GetContainerNumSlots = function(b) if b == 1 then error("no such bag") end; return old(b) end
  fire("BAG_UPDATE_DELAYED"); advance(1)
  C_Container.GetContainerNumSlots = old
  expectEq(total(ns), 5, "rejected: the other bags are still recorded")
end

return T

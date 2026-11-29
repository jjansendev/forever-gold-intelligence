-- GB-085 (ADD-021): bank bags follow the last equipped bag. With a reagent bag (5) and a classic bank,
-- bag 5 was counted as both a bag and a bank bag and the last bank bag (11) was missed.
local T = {}

local function bankWith(ns)
  MOCK.items[2589] = { name = "Linen Cloth" }
  ns.features.bankTabs = false
  MOCK.bags[-1] = {}
  MOCK.bags[5] = { [1] = { itemID = 2589, stackCount = 1 } }      -- the reagent bag
  MOCK.bags[11] = { [1] = { itemID = 2589, stackCount = 100 } }   -- the 6th bank bag
  fire("BANKFRAME_OPENED"); advance(1)
  return ns.char().inventory.bank.items[2589]
end

function T.reagent_bag_layout(ns)
  NUM_TOTAL_EQUIPPED_BAG_SLOTS = 5
  expectEq(bankWith(ns), 100, "bank = bags 6..11 only")
  NUM_TOTAL_EQUIPPED_BAG_SLOTS = nil
end

function T.classic_layout_unchanged(ns)
  MOCK.items[2589] = { name = "Linen Cloth" }
  ns.features.bankTabs = false
  MOCK.bags[-1] = {}
  MOCK.bags[5] = { [1] = { itemID = 2589, stackCount = 7 } }      -- first bank bag on old Classic
  fire("BANKFRAME_OPENED"); advance(1)
  expectEq(ns.char().inventory.bank.items[2589], 7)
end

function T.enum_bank_bag_index_wins(ns)
  Enum.BagIndex.BankBag_1 = 11
  MOCK.items[2589] = { name = "Linen Cloth" }
  ns.features.bankTabs = false
  MOCK.bags[-1] = {}
  MOCK.bags[5] = { [1] = { itemID = 2589, stackCount = 7 } }
  MOCK.bags[11] = { [1] = { itemID = 2589, stackCount = 3 } }
  fire("BANKFRAME_OPENED"); advance(1)
  expectEq(ns.char().inventory.bank.items[2589], 3, "the client's own index")
end

return T

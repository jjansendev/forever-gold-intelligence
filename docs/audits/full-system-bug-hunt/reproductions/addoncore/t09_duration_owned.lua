-- Deposits.learnDurationFromOwned: "the newest of your auctions is that post" - not checked against the
-- post itself. An OWNED_AUCTIONS_UPDATED that arrives before the new auction is listed (or after the
-- post failed) measures an OLDER auction of the same item.
local ns = boot()
MOCK.items[2589] = { name = "Linen Cloth", sell = 13, stack = 20 }
MOCK.bags[0] = { [1] = { itemID = 2589, stackCount = 20, quality = 1 } }
fire("AUCTION_HOUSE_SHOW")
-- an older Linen auction posted ~4.5 h ago with code 2 (8 h if Forever is 2/8/24) has 3.5 h left
MOCK.owned = { { auctionID = 900, itemKey = { itemID = 2589 }, quantity = 20, buyoutAmount = 30, timeLeftSeconds = 3.5 * 3600, status = 0 } }
-- you post another stack with code 2 (Blizzard's sell frame or Post next): the hook records lastPost
C_AuctionHouse.PostCommodity({ bag = 0, slot = 1, itemID = 2589 }, 2, 20, 30)
-- the owned list refreshes before the new auction appears in it (or the post was rejected)
fire("OWNED_AUCTIONS_UPDATED")
p("durations[2] recorded:", GoldIntelDB.durations and GoldIntelDB.durations[2] and GoldIntelDB.durations[2].owned, "h (the post was code 2)")

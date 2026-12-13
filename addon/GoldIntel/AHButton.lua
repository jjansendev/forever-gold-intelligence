-- A record of your own auctions (the AH's owned-auctions list), read when the game sends it. Reads only; never
-- buys, posts or cancels anything. (The "Gold Intel scan" button that used to live here is gone: full scans are
-- Auctionator's now, see Auctionator.lua.)
local _, ns = ...

-- ── your own auctions ──────────────────────────────────────────────────────
local unknownKey = false
local function readOwned()
  unknownKey = false
  local A = C_AuctionHouse
  if not (A and A.GetNumOwnedAuctions and A.GetOwnedAuctionInfo) then return end
  local okN, n = ns.safe(A.GetNumOwnedAuctions)
  if not okN or type(n) ~= "number" or ns.isSecret(n) then return end
  local items, list = {}, {}
  for i = 1, n do
    local ok, a = ns.safe(A.GetOwnedAuctionInfo, i)
    if ok and type(a) == "table" and a.itemKey and type(a.itemKey.itemID) == "number" and not ns.isSecret(a.itemKey.itemID) then
      local id, qty = a.itemKey.itemID, tonumber(a.quantity) or 1
      if a.status ~= 1 then                         -- 1 = sold (waiting in the mailbox)
        items[id] = (items[id] or 0) + qty
      end
      -- item, qty, buyout of the whole auction, status (1 = sold), seconds left, auction id, unit price
      -- (empty while the game doesn't say whether it's a commodity: then re-read when it does; the buyout
      -- is then the game's raw buyoutAmount, which the app reads with its own item data)
      local unit, total, known = ns.ownedAuctionPrice(a)
      if not known and (tonumber(a.buyoutAmount) or 0) > 0 then unknownKey = true end
      -- (%.0f: a whole auction's copper and the auction id can pass 2^31, where %d overflows on clients
      -- whose C long is 32 bits)
      table.insert(list, string.format("%d,%d,%.0f,%d,%d,%.0f,%s", id, qty, total or 0,
        tonumber(a.status) or 0, tonumber(a.timeLeftSeconds) or 0, tonumber(a.auctionID) or 0,
        (known and unit) and string.format("%.0f", unit) or ""))
      ns.catalogItem(id)
    end
  end
  local c = ns.char()
  if not c then return end
  -- this house's auctions (the neutral and faction houses each list only their own)
  local house = (ns.detectHouse and ns.detectHouse() or {}).neutral and "n" or "f"
  c.owned = c.owned or {}
  c.owned[house] = { t = ns.now(), list = list, items = items }
  -- your auctions as an inventory place: both houses together
  local all = {}
  for _, h in pairs(c.owned) do
    for iid, q in pairs(h.items or {}) do all[iid] = (all[iid] or 0) + q end
  end
  c.inventory.auctions = { t = ns.now(), items = all, list = list }
end

ns.on("OWNED_AUCTIONS_UPDATED", readOwned)
-- the game learned an item key's details (commodity or not): read your auctions again (no server call)
if C_AuctionHouse and C_AuctionHouse.GetItemKeyInfo then
  pcall(ns.on, "ITEM_KEY_ITEM_INFO_RECEIVED", function() if unknownKey then readOwned() end end)
end

-- The AH sends your auction list when you open its Auctions tab, post or cancel; Gold Intel asks for
-- it only on a press (My auctions: the first Cancel/Check next press of a visit).

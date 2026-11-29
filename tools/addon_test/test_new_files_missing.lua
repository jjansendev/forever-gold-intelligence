-- 2026-11-29 report: after updating to 0.13.x with only /reload (no WoW restart), "nothing happens":
-- the Cart page empty, a cart click doesn't search, Add to cart does nothing, while the Buy tab works.
-- WoW reads the TOC (the file list) only at launch, so CartFit.lua (new in 0.13.0) wasn't loaded and the
-- Cart page called ns.cartFitOn() (nil) -> a Lua error on every refresh. The Cart page must work without
-- it, and the addon must say "Restart WoW" when the running files are newer than the launched TOC.
local T = {}

function T._data() dofile(TEST_DIR .. "/fixtures/cart_houses_data.lua"); return GoldIntelData end

local function searches()
  local n = 0
  for _, c in ipairs(MOCK.calls) do if c:find("^SendSearchQuery") then n = n + 1 end end
  return n
end

local function withoutCartFit(ns)
  ns.cartFitOn, ns.cartFitToggle, ns.cartFitCycleMode, ns.cartFitMode, ns.cartFit = nil, nil, nil, nil, nil
  ns.cartFitSettings, ns.cartFitSetOverride, ns.CART_FIT_MODES = nil, nil, nil
end

function T.cart_page_works_without_cartfit(ns)
  withoutCartFit(ns)
  MOCK.faction = "Alliance"
  MOCK.zone, MOCK.subzone = "Tanaris", "Gadgetzan"
  MOCK.items[2772] = { name = "Iron Ore", sell = 50 }
  GoldIntelDB.settings.ui = { guideDone = true }
  fire("AUCTION_HOUSE_SHOW")
  ns.shell.go("Cart")
  local p = ns.shell.page("Cart")
  p.list:SetHeight(900)
  p.list:Refresh()
  ns.shell.refresh()
  expect(#(p.list.data or {}) > 0, "the cart lines are listed")
  for _, r in ipairs(p.list.rows) do
    if r.data and r.data.id == 2772 and r:IsShown() then r:Click() end
  end
  expectEq(searches(), 1, "a click on this house's line searches")
  -- right-click > Add to cart (another item) still works
  ns.cartAddLocal(2589, 3, 120)
  ns.shell.refresh()
  local found = false
  for _, r in ipairs(p.list.data or {}) do if r.id == 2589 then found = true end end
  expect(found, "an item added in game shows on the Cart page")
end

function T.files_newer_than_the_launched_toc_say_restart(ns)
  C_AddOns = C_AddOns or {}
  local real = C_AddOns.GetAddOnMetadata
  C_AddOns.GetAddOnMetadata = function() return "0.12.0" end     -- WoW launched with 0.12.0's file list
  GoldIntelData.addon = { v = ns.VERSION, restart = false }       -- the app's last update added no files
  local n = ns.addonUpdateNote()
  expect(n and n.short == "Restart WoW" and n.long:find("0.12.0"), n and n.long)
  GoldIntelData.addon = nil                                       -- no data file: still told
  n = ns.addonUpdateNote()
  expect(n and n.short == "Restart WoW", "without the app's file too")
  C_AddOns.GetAddOnMetadata = function() return ns.VERSION end
  expectEq(ns.addonUpdateNote(), nil, "launched with these files: nothing to say")
  C_AddOns.GetAddOnMetadata = real
end

return T

-- A page that fails while building shows the error on the page and once in chat (2026-11-29: the Cart
-- page failed in the client with only "Nothing here yet." and no sign of why).
local T = {}
function T.a_failing_list_page_says_why(ns)
  MOCK.printed = {}
  GoldIntelDB.settings.ui = { guideDone = true }
  local real = ns.ahRows
  ns.ahRows = function() error("boom at the cart") end
  MOCK.zone, MOCK.subzone = "Stormwind City", "Trade District"
  fire("AUCTION_HOUSE_SHOW")
  ns.shell.go("Cart")
  ns.shell.refresh()
  ns.shell.refresh()
  local p = ns.shell.page("Cart")
  expect(p.list.empty:GetText():find("hit an error on this page: .*boom at the cart"), p.list.empty:GetText())
  local n = 0
  for _, l in ipairs(MOCK.printed) do if l:find("boom at the cart") then n = n + 1 end end
  expectEq(n, 1, "said once in chat")
  ns.ahRows = real
end
return T

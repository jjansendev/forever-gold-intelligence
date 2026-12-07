-- The in-game Cart page with the data file the app really writes (2026-11-29 report: "data does not seem
-- to be sent to the cart, only the buy tab"). The user stood at the Neutral AH with 25 cart lines all
-- bought at the Alliance AH (Neutral <-> Faction, buy Alliance, sell Neutral): they were muted "buy at
-- Alliance" rows, and with the "To buy here" chip on the page was empty ("Nothing matches the search or
-- filters"). Now every line is shown by house (here first), other houses under a heading that says where
-- and that you're elsewhere, the chip keeps the headings, a click on another house's line doesn't search
-- here, and the empty state says Send to game + /reload.
-- fixtures/cart_houses_data.lua is GoldIntelData.lua as the app wrote it: core/tests/test_cart_game.py
-- (POST /api/cart send=true -> DataFileWorker full build + quick write) regenerates and checks it.
-- Also the click's visible confirmation (searching… -> N listed · cheapest; /gi diag), the opt-in
-- "Show it in Blizzard's AH window" (Blizzard's search as the press's one request) and the app's capital
-- split (q of q0) shown and bought in game.
local T = {}

function T._data() dofile(TEST_DIR .. "/fixtures/cart_houses_data.lua"); return GoldIntelData end

local function searches()
  local n = 0
  for _, c in ipairs(MOCK.calls) do if c:find("^SendSearchQuery") then n = n + 1 end end
  return n
end

local function at(where)
  if where == "neutral" then MOCK.zone, MOCK.subzone = "Tanaris", "Gadgetzan"
  else MOCK.zone, MOCK.subzone = "Stormwind City", "Trade District" end
end

local function openCart(ns, where)
  MOCK.faction = "Alliance"
  at(where or "neutral")
  MOCK.items[2589] = { name = "Linen Cloth", sell = 13 }
  MOCK.items[2592] = { name = "Wool Cloth", sell = 33 }
  MOCK.items[2772] = { name = "Iron Ore", sell = 50 }
  MOCK.items[2771] = { name = "Tin Ore", sell = 25 }
  MOCK.items[2320] = { name = "Coarse Thread", sell = 2 }
  GoldIntelDB.settings.ui = { guideDone = true }
  fire("AUCTION_HOUSE_SHOW")
  ns.shell.go("Cart")
  local p = ns.shell.page("Cart")
  p.list:SetHeight(900)
  p.list:Refresh()
  return p
end

local function shown(p)
  local out = {}
  for _, r in ipairs(p.list.data or {}) do out[#out + 1] = r end
  return out
end
local function find(rows, pat)
  for _, r in ipairs(rows) do if tostring(r.left):find(pat) then return r end end
end
local function rowFor(p, id)
  for _, r in ipairs(p.list.rows) do if r.data and r.data.id == id and r:IsShown() then return r end end
  error("no row on screen for " .. tostring(id))
end

function T.fixture_is_what_the_app_writes(ns)
  expect(ns.data.ok(), "the app's file loads")
  expectEq(#GoldIntelData.cart, 5)
  expect(type(GoldIntelData.cartRev) == "number" and GoldIntelData.cartRev > 0, "the cart revision is in the file")
  local at = {}
  for _, c in ipairs(GoldIntelData.cart) do at[c.k] = c.at end
  expect(at.cA1 == "alliance" and at.cN1 == "neutral" and at.cH1 == "horde" and at.cV1 == "vendor", "houses as the app names them")
end

function T.every_line_is_shown_by_house_at_the_neutral_ah(ns)
  local p = openCart(ns, "neutral")
  local rows = shown(p)
  local keys = {}
  for _, r in ipairs(rows) do if r.id then keys[r.id] = (keys[r.id] or 0) + 1 end end
  for _, id in ipairs({ 2589, 2592, 2772, 2771, 2320 }) do expectEq(keys[id], 1, "line for item " .. id .. " shown once") end
  -- here first, then the other houses under headings, vendor last
  local hereH = find(rows, "^Buy here: Neutral AH")
  local allyH, hordeH, vendH = find(rows, "^Buy at the Alliance AH"), find(rows, "^Buy at the Horde AH"), find(rows, "^Buy from a vendor")
  expect(hereH and allyH and hordeH and vendH, "a heading per house")
  expect(allyH.right:find("2 lines") and allyH.right:find("you're at Neutral"), allyH.right)
  local idx = {}
  for i, r in ipairs(rows) do idx[r] = i end
  expect(idx[hereH] < idx[allyH] and idx[allyH] < idx[hordeH] and idx[hordeH] < idx[vendH], "here first, vendor last")
  -- the Neutral line is buyable here; the Alliance lines aren't offered for Buy here
  local iron = find(rows, "Iron Ore")
  expect(iron.max == 300 and iron.want == 5 and iron.cart, "Iron Ore: buy 5 under 3s here")
  local linen = find(rows, "Linen Cloth")
  expect(linen.elsewhere == "alliance" and linen.want == nil and linen.right:find("at Alliance"), "Linen: bought at Alliance")
  -- an Alliance character can't use the Horde AH: its heading says so
  expectEq(hordeH.color, ns.ui.C.warn)
  expect(hordeH.note:find("Your character is Alliance"), hordeH.note)
end

function T.the_users_case_all_lines_at_alliance_while_at_neutral(ns)
  for i = #GoldIntelData.cart, 1, -1 do if GoldIntelData.cart[i].at ~= "alliance" then table.remove(GoldIntelData.cart, i) end end
  local p = openCart(ns, "neutral")
  local rows = shown(p)
  local warn = find(rows, "^Nothing in your cart to buy here at the Neutral AH")
  expect(warn and warn.right:find("2 at the Alliance AH"), "says where the lines are: " .. tostring(warn and warn.right))
  expect(find(rows, "Linen Cloth") and find(rows, "Wool Cloth"), "and lists them")
  -- the "To buy here" chip: the rows go, the headings stay and say they're hidden
  GoldIntelDB.settings.ui.filters.Shopping = { here = true }
  ns.shell.refresh()
  rows = shown(p)
  expect(#rows >= 2, "never an empty page")
  local h = find(rows, "^Buy at the Alliance AH")
  expect(h and h.note:find("Hidden by the \"To buy here\" filter") and h.note:find("2 still to buy"), h and h.note)
  expect(find(rows, "^Nothing in your cart to buy here"), "the explanation stays")
end

function T.a_click_on_another_houses_line_does_not_search_here(ns)
  local p = openCart(ns, "neutral")
  rowFor(p, 2589):Click()
  expectEq(searches(), 0, "no search at the wrong house")
  expect(ns.press.lastRefusal.why:find("other house"), ns.press.lastRefusal.why)
  expect(contains(MOCK.printed, "Linen Cloth: Bought at the Alliance AH, not here %(Neutral%)"), "said in chat")
  expect(ns.sell.message:find("Go to the Alliance Auction House"), "and on the bar")
  rowFor(p, 2772):Click()
  expectEq(searches(), 1, "this house's line searches")
end

function T.at_the_alliance_ah_the_alliance_lines_are_to_buy(ns)
  local p = openCart(ns, "alliance")
  local rows = shown(p)
  local linen = find(rows, "Linen Cloth")
  expect(linen and linen.max == 120 and linen.want == 20 and not linen.elsewhere, "buy 20 under 1s 20c")
  expect(find(rows, "^Your house: Alliance AH") == nil and find(rows, "^Buy here: Alliance AH"), "heading for here")
  rowFor(p, 2589):Click()
  expectEq(searches(), 1)
  expect(ns.ah.target.id == 2589 and ns.ah.target.want == 20, "Buy target = the cart line")
end

function T.the_hint_says_which_file_and_reload(ns)
  local p = openCart(ns, "neutral")
  local t = p.hint:GetText()
  expect(t:find("App's cart: 5 lines") and t:find("/reload"), t)
end

function T.empty_cart_says_send_to_game_then_reload(ns)
  GoldIntelData.cart = nil
  local p = openCart(ns, "neutral")
  expectEq(#shown(p), 0)
  local e = p.list.empty:GetText()
  expect(e:find("Send to game") and e:find("/reload"), e)
end

function T.no_data_file_says_so(ns)
  GoldIntelData.v = nil
  local p = openCart(ns, "neutral")
  expect(p.list.empty:GetText():find("No data file from the app"), p.list.empty:GetText())
end

-- ── B: the click's result is visible in our window ─────────────────────────
function T.the_clicked_row_shows_searching_then_what_the_ah_answered(ns)
  local p = openCart(ns, "neutral")
  rowFor(p, 2772):Click()
  expectEq(searches(), 1)
  ns.shell.refresh()
  local r = find(shown(p), "Iron Ore")
  expect(r.right:find("searching"), r.right)
  expect(ns.ah.status():find("Searching Iron Ore"), ns.ah.status())
  MOCK.commodity[2772] = { { unitPrice = 250, quantity = 3 }, { unitPrice = 400, quantity = 10 } }
  fire("COMMODITY_SEARCH_RESULTS_UPDATED", 2772)
  ns.shell.refresh()
  r = find(shown(p), "Iron Ore")
  expect(r.right:find("2 listed") and r.right:find("cheapest") and r.right:find("3 under limit"), r.right)
  expect(ns.ah.nextLabel("Shopping"):find("^Buy %d+x$"), "the action bar's Buy target is the clicked line")
  local n = #MOCK.printed
  SlashCmdList.GOLDINTEL("diag")
  local last = MOCK.printed[#MOCK.printed]
  expect(#MOCK.printed > n and last:find("last search: Iron Ore %(item 2772%)") and last:find("2 listing row"), last)
end

function T.no_answer_is_said_on_the_row(ns)
  local p = openCart(ns, "neutral")
  rowFor(p, 2772):Click()
  advance(7)
  ns.shell.refresh()
  local r = find(shown(p), "Iron Ore")
  expect(r.right:find("no answer"), r.right)
  expect(ns.ah.searchDiagLine():find("no answer"), ns.ah.searchDiagLine())
end

function T.blizzard_window_option_uses_blizzards_search_as_the_one_request(ns)
  local shownKey
  AuctionHouseFrame.SelectBrowseResult = function(_, res) shownKey = res.itemKey; table.insert(MOCK.calls, "SelectBrowseResult") end
  GoldIntelDB.settings.blizzShow = true
  local p = openCart(ns, "neutral")
  rowFor(p, 2772):Click()
  expectEq(searches(), 0, "no second query of our own")
  expect(shownKey and shownKey.itemID == 2772, "Blizzard's window opened the item")
  expectEq(ns.press.sent, 1, "counted as the press's one request")
  MOCK.commodity[2772] = { { unitPrice = 250, quantity = 3 } }
  fire("COMMODITY_SEARCH_RESULTS_UPDATED", 2772)
  ns.shell.refresh()
  expect(find(shown(p), "Iron Ore").right:find("1 listed"), "results read from the same events")
  expect(ns.ah.searchDiagLine():find("via Blizzard's AH window"), ns.ah.searchDiagLine())
end

-- 2026-12-07 report: the first click opened the item in Blizzard's window, later clicks only changed its search
-- box. Blizzard's buy page searches when it opens; Gold Intel now goes back to the browse list first.
function T.blizzard_window_opens_each_clicked_item_not_only_the_first(ns)
  local modes = AuctionHouseFrameDisplayMode
  local mode, shownItem, blizzSearches = modes.Buy, nil, 0
  AuctionHouseFrame.GetDisplayMode = function() return mode end
  AuctionHouseFrame.SetDisplayMode = function(_, m) mode = m; table.insert(MOCK.calls, "SetDisplayMode:" .. tostring(m)) end
  AuctionHouseFrame.SelectBrowseResult = function(_, res)
    table.insert(MOCK.calls, "SelectBrowseResult")
    local opening = mode ~= modes.CommoditiesBuy             -- the page's OnShow is what sends its search
    mode = modes.CommoditiesBuy
    if opening then shownItem = res.itemKey.itemID; blizzSearches = blizzSearches + 1 end
  end
  GoldIntelDB.settings.blizzShow = true
  local p = openCart(ns, "alliance")
  rowFor(p, 2589):Click()
  expect(shownItem == 2589 and blizzSearches == 1, "first click: Linen opened")
  fire("COMMODITY_SEARCH_RESULTS_UPDATED", 2589)               -- the answer arrives: the next press may search
  rowFor(p, 2592):Click()
  expectEq(shownItem, 2592, "second click: Wool opened, not still Linen")
  expectEq(blizzSearches, 2, "Blizzard's window searched again")
  expect(contains(MOCK.calls, "SetDisplayMode:Buy"), "back to the browse list first (no request)")
  AuctionHouseFrame.GetDisplayMode, AuctionHouseFrame.SetDisplayMode = nil, nil
end

function T.blizzard_window_option_turns_itself_off_when_it_fails(ns)
  AuctionHouseFrame.SelectBrowseResult = function() error("blocked") end
  GoldIntelDB.settings.blizzShow = true
  local p = openCart(ns, "neutral")
  rowFor(p, 2772):Click()
  expect(GoldIntelDB.settings.blizzShow == false, "turned off (and stays off: the default doesn't turn it back on)")
  expect(contains(MOCK.printed, "is now off"), "and said")
  rowFor(p, 2772):Click()
  expectEq(searches(), 1, "the next click uses Gold Intel's own search")
end

function T.blizzard_window_option_on_by_default_unless_turned_off(ns)
  GoldIntelDB.settings.blizzShow, GoldIntelDB.settings.blizzSearchText = nil, nil
  fire("ADDON_LOADED", "GoldIntel")
  expect(GoldIntelDB.settings.blizzShow == true and GoldIntelDB.settings.blizzSearchText == true, "on by default (0.15.0)")
  GoldIntelDB.settings.blizzShow = false
  fire("ADDON_LOADED", "GoldIntel")
  expect(GoldIntelDB.settings.blizzShow == false, "a choice to turn it off is kept")
  AuctionHouseFrame.SelectBrowseResult = function() table.insert(MOCK.calls, "SelectBrowseResult") end
  local p = openCart(ns, "neutral")
  rowFor(p, 2772):Click()
  expect(not contains(MOCK.calls, "SelectBrowseResult") and searches() == 1, "off: Blizzard's window untouched")
end

-- ── C: the app's capital split reaches the game ────────────────────────────
function T.capital_split_quantities_are_shown_and_bought(ns)
  local iron
  for _, c in ipairs(GoldIntelData.cart) do if c.k == "cN1" then iron = c end end
  iron.q, iron.q0 = 2, 5                    -- what the app writes with Fit to my capital on (q of q0)
  local p = openCart(ns, "neutral")
  local r = find(shown(p), "Iron Ore")
  expect(r.want == 2 and r.left:find("2 of 5x"), r.left)
  expect(r.note:find("capital split sent 2 of the line's 5"), r.note)
  rowFor(p, 2772):Click()
  expectEq(ns.ah.target.want, 2, "Buy buys the split's 2")
  -- in-game Fit to my gold on top divides what's left of the sent 2
  ns.cartFitToggle()
  local fit = ns.cartFit()
  expectEq(fit.byKey.cN1.q, 2, "Fit to my gold starts from the sent quantity")
end

function T.a_line_the_split_gave_nothing_is_said(ns)
  for _, c in ipairs(GoldIntelData.cart) do if c.k == "cN1" then c.q, c.q0 = 0, 5 end end
  local p = openCart(ns, "neutral")
  local r = find(shown(p), "Iron Ore")
  expect(r and r.right == "not in the capital split" and r.want == nil, tostring(r and r.right))
end

return T

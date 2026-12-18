-- The Gold Intel tab in Blizzard's Auction House window: hidden until clicked, one page at a time with
-- Blizzard's and other addons' tabs, no AH request from a tab click, nothing done blind from a key binding.
local T = {}

-- the mock's Show fires no OnShow and Hide fires on every call: here both fire on a change, as in the client
local function realShowHide()
  function MockObj:Show()
    if self._shown then return end
    self._shown = true
    if self._scripts.OnShow then self._scripts.OnShow(self) end
  end
  function MockObj:Hide()
    if not self._shown then return end
    self._shown = false
    if self._scripts.OnHide then self._scripts.OnHide(self) end
  end
  function MockObj:IsObjectType(k) return k == "Frame" end
end

local function blizzard()
  realShowHide()
  local f = AuctionHouseFrame
  f._shown = false
  f.Tabs = { CreateFrame("Button", nil, f), CreateFrame("Button", nil, f), CreateFrame("Button", nil, f) }
  f.selectedTab, f.mode = 1, "Buy"
  f.SetTitle = function(_, t) f.title = t end
  f.UpdateTitle = function() f.title = "Blizzard" end
  f.GetDisplayMode = function() return f.displayMode end
  f.modes = {}
  AuctionHouseFrameDisplayMode = { Buy = { "BrowseResultsFrame" }, Auctions = { "AuctionsFrame" }, ItemBuy = { "ItemBuyFrame" } }
  f.SetDisplayMode = function(_, m) f.modes[#f.modes + 1] = m; f.displayMode = m end
  -- Blizzard's window opens on its Buy page each time
  f:SetScript("OnShow", function() f:SetDisplayMode(AuctionHouseFrameDisplayMode.Buy) end)
  -- like Blizzard's: the selected tab's button is disabled, and a disabled button takes no clicks
  PanelTemplates_SelectTab = function(t) t.on = true; t:SetEnabled(false) end
  PanelTemplates_DeselectTab = function(t) t.on = false; t:SetEnabled(true) end
  function MockObj:Click() if self:IsEnabled() and self._scripts.OnClick then self._scripts.OnClick(self, "LeftButton") end end
  PanelTemplates_TabResize = function() end
  PanelTemplates_GetSelectedTab = function(x) return x.selectedTab end
  local create = CreateFrame
  CreateFrame = function(kind, name, parent, template)
    local o = create(kind, name, parent, template)
    if name == "GoldIntelAHHost" then o._w, o._h = 792, 489; o._shown = true end
    return o
  end
  return f
end

-- a stand-in for the shared tab library, with the same three functions and the same order of calls
local function library(f)
  local lib = { tabs = {}, ids = {} }
  local hooked
  function lib:CreateTab(id, frame, text, header)
    assert(not self.ids[id], "The tab id already exists")
    if not hooked then
      hooked = true
      hooksecurefunc(f, "SetDisplayMode", function(_, mode)
        if mode ~= nil and #mode > 0 then for _, t in ipairs(lib.tabs) do t.frame:Hide(); PanelTemplates_DeselectTab(t) end end
      end)
    end
    local b = CreateFrame("Button", nil, f)
    b.frame, b.header = frame, header
    b:SetText(text)
    frame:Hide()
    b:SetScript("OnClick", function() lib:SetSelected(id) end)
    self.ids[id] = b
    self.tabs[#self.tabs + 1] = b
  end
  function lib:GetButton(id) return self.ids[id] end
  function lib:SetSelected(id)
    f:SetDisplayMode({})
    f.displayMode = nil
    for _, t in ipairs(self.tabs) do t.frame:Hide(); PanelTemplates_DeselectTab(t) end
    for _, t in ipairs(f.Tabs) do PanelTemplates_DeselectTab(t) end
    local b = self.ids[id]
    PanelTemplates_SelectTab(b)
    f:SetTitle(b.header)
    b.frame:Show()
  end
  LibStub = function(name) return name == "LibAHTab-1-0" and lib or nil end
  return lib
end

local function setup(withLib)
  GoldIntelFrame, GoldIntelAHHost, GoldIntelAHTab = nil, nil, nil      -- globals an earlier test left
  local f = blizzard()
  LibStub = nil
  local lib = withLib and library(f) or nil
  GoldIntelDB.settings.ui = { guideDone = true }
  local other
  if lib then
    other = CreateFrame("Frame", nil, f)
    lib:CreateTab("Other", other, "Shopping", "Shopping")
  end
  return f, lib, other
end
local function button(lib)
  if lib then return lib:GetButton("GoldIntel") end
  return GoldIntelAHTab
end
local function shown() return GoldIntelFrame ~= nil and GoldIntelFrame:IsShown() end
local function both(fn) return function(ns) fn(ns, true) end, function(ns) fn(ns, false) end end

T.hidden_until_clicked_lib, T.hidden_until_clicked_own = both(function(ns, withLib)
  local f, lib = setup(withLib)
  fire("AUCTION_HOUSE_SHOW")
  expect(button(lib), "a Gold Intel tab is there")
  expect(not shown(), "nothing shows when the AH opens")
  local calls = #MOCK.calls
  button(lib):Click()
  expect(shown() and ns.shell.inTab, "the click opens it")
  expect(not ns.shell.docked, "not beside the AH")
  expectEq(#MOCK.calls, calls, "a tab click sends nothing to the AH")
  expect(button(lib).on and not f.Tabs[1].on, "our tab is the selected one")
  expectEq(f.title, "Gold Intel")
  -- it fills the inside of the AH window
  local s = GoldIntelFrame:GetScale()
  expect(math.abs(GoldIntelFrame:GetWidth() * s - 792) < 0.01 and math.abs(GoldIntelFrame:GetHeight() * s - 489) < 0.01, "fills the host")
  expect(GoldIntelFrame:isLocked(), "can't be dragged out of the AH window")
  -- closing the AH on our tab: the next visit starts hidden
  fire("AUCTION_HOUSE_CLOSED")
  expect(not shown() and not ns.shell.inTab, "closed with the AH")
  expect(not GoldIntelAHHost:IsShown(), "its page is put away too (the client shows it again with the AH otherwise)")
  fire("AUCTION_HOUSE_SHOW")
  expect(not shown(), "hidden again on the next visit")
  expect(not button(lib).on, "and not selected")
  button(lib):Click()
  expect(shown(), "the tab still takes a click (GI tab review D1)")
end)

T.blizzards_tabs_put_it_away_lib, T.blizzards_tabs_put_it_away_own = both(function(ns, withLib)
  local f, lib = setup(withLib)
  fire("AUCTION_HOUSE_SHOW")
  button(lib):Click()
  f:SetDisplayMode(AuctionHouseFrameDisplayMode.Auctions)
  expect(not shown() and not ns.shell.inTab and not button(lib).on, "Blizzard's Auctions tab hides ours")
  button(lib):Click()
  expect(shown(), "and it opens again")
end)

function T.another_addons_tab_puts_it_away(ns)
  local _, lib, other = setup(true)
  fire("AUCTION_HOUSE_SHOW")
  button(lib):Click()
  lib:SetSelected("Other")
  expect(other:IsShown() and not shown() and not ns.shell.inTab, "one page at a time")
  button(lib):Click()
  expect(shown() and not other:IsShown(), "and back")
end

-- without the library Blizzard's display mode is never written by Gold Intel (taint)
function T.own_tab_never_sets_blizzards_mode(ns)
  local f = setup(false)
  fire("AUCTION_HOUSE_SHOW")
  local before = #f.modes                                 -- Blizzard's own, on opening
  GoldIntelAHTab:Click()
  GoldIntelFrame:Hide()
  expect(not ns.shell.inTab, "left")
  GoldIntelAHTab:Click()
  ns.toggleUI()
  expectEq(#f.modes, before, "SetDisplayMode calls")
  expect(f.Tabs[1].on and not GoldIntelAHTab.on, "Blizzard's tab looks selected again")
  expectEq(f.title, "Blizzard")
end

T.close_button_goes_back_lib, T.close_button_goes_back_own = both(function(ns, withLib)
  local f, lib = setup(withLib)
  ns.toggleUI("Farm")                                    -- open as a window before the visit
  fire("AUCTION_HOUSE_SHOW")
  expect(shown() and not ns.shell.inTab, "your open window is left alone")
  button(lib):Click()
  expect(ns.shell.inTab, "moved into the tab")
  GoldIntelFrame:Hide()                                  -- x / Esc
  expect(not shown() and not ns.shell.inTab and not button(lib).on, "closed, tab left")
  if withLib then expect(f.displayMode == AuctionHouseFrameDisplayMode.Buy, "back on Buy, not an empty page") end
end)

-- a window that was open before the visit goes back to its place, size and page afterwards
function T.the_window_you_had_open_comes_back(ns)
  local _, lib = setup(true)
  GoldIntelDB.settings.pos = { GoldIntelFrame = { "CENTER", "CENTER", 10, 20 } }
  GoldIntelDB.settings.ui.compact = true
  ns.toggleUI("Farm")
  local w, h = GoldIntelFrame:GetWidth(), GoldIntelFrame:GetHeight()
  fire("AUCTION_HOUSE_SHOW")
  button(lib):Click()
  expect(GoldIntelFrame:GetHeight() > h, "full size on the tab, though compact elsewhere")
  fire("AUCTION_HOUSE_CLOSED")
  expect(shown(), "open again")
  expectEq(ns.shell.current(), "Farm")
  expect(GoldIntelFrame:GetWidth() == w and GoldIntelFrame:GetHeight() == h and GoldIntelFrame:GetScale() == 1, "its own size")
  local p, _, _, x, y = GoldIntelFrame:GetPoint()
  expect(p == "CENTER" and x == 10 and y == 20, "its own place")
  expect(next((GoldIntelDB.settings.windows.frames.GoldIntelFrame) or {}) == nil, "no size saved from the tab")
end

function T.slash_and_minimap_use_the_tab(ns)
  local _, lib = setup(true)
  fire("AUCTION_HOUSE_SHOW")
  ns.toggleUI()
  expect(ns.shell.inTab, "/gi opens the tab")
  ns.toggleUI("Cart")
  expect(ns.shell.inTab and ns.shell.current() == "Cart", "a page opens on the tab")
  ns.toggleUI()
  expect(not shown() and not ns.shell.inTab, "/gi again leaves it")
  ns.ah.toggle()
  expect(ns.shell.inTab, "/gi panel too")
  ns.ah.toggle()
  expect(not ns.shell.inTab)
  expect(not button(lib).on)
  fire("AUCTION_HOUSE_CLOSED")
  ns.toggleUI()
  expect(shown() and not ns.shell.inTab, "away from the AH: a window")
end

-- a key binding while hidden: the first press only opens the tab
function T.a_key_never_acts_from_a_hidden_window(ns)
  setup(true)
  fire("AUCTION_HOUSE_SHOW")
  local did = {}
  for _, n in ipairs({ "nextAction", "postNext", "cancelNext", "buyNext", "searchNext", "sniperToggle" }) do
    ns[n] = function() did[#did + 1] = n end
  end
  for key, want in pairs({ GoldIntel_NextAction = "nextAction", GoldIntel_PostNext = "postNext", GoldIntel_CancelNext = "cancelNext",
                           GoldIntel_BuyNext = "buyNext", GoldIntel_SearchNext = "searchNext", GoldIntel_SniperToggle = "sniperToggle" }) do
    did = {}
    expect(not shown(), "hidden before " .. key)
    local calls = #MOCK.calls
    _G[key]()
    expect(#did == 0 and shown(), key .. ": the first press opens the tab only")
    expectEq(#MOCK.calls, calls, key .. " sent nothing")
    _G[key]()
    expect(#did == 1 and did[1] == want, key .. ": the second press acts")
    ns.shell.leaveTab()
  end
  ns.sniper.running, did = true, {}
  GoldIntel_SniperToggle()
  expect(did[1] == "sniperToggle" and not shown(), "stopping the sniper works at once")
end

-- a search from the tab stays on the tab, and is still one request
function T.a_search_stays_on_the_tab(ns)
  local f, lib = setup(true)
  MOCK.items[2589] = { name = "Linen Cloth", sell = 13 }
  GoldIntelDB.settings.blizzShow = true
  local picked = 0
  f.SelectBrowseResult = function() picked = picked + 1; f:SetDisplayMode(AuctionHouseFrameDisplayMode.ItemBuy) end
  fire("AUCTION_HOUSE_SHOW")
  button(lib):Click()
  local calls = #MOCK.calls
  press(ns.ah.search, 2589, 100)
  expect(ns.shell.inTab and picked == 0, "still on the tab")
  expectEq(#MOCK.calls, calls + 1, "one request")
  ns.shell.leaveTab()
  expect(ns.ah.blizzShowFn() ~= nil, "off the tab the option works as before")
end

function T.turned_off_docks_as_before(ns)
  local _, lib = setup(true)
  GoldIntelDB.settings.ahTab = false
  fire("AUCTION_HOUSE_SHOW")
  expect(shown() and ns.shell.docked and not button(lib), "beside the AH, no tab")
  fire("AUCTION_HOUSE_CLOSED")
  GoldIntelDB.settings.ahTab = true
  fire("AUCTION_HOUSE_SHOW")
  expect(not shown() and button(lib):IsShown(), "on again: the tab")
  fire("AUCTION_HOUSE_CLOSED")
  GoldIntelDB.settings.ahTab = false
  fire("AUCTION_HOUSE_SHOW")
  expect(shown() and not button(lib):IsShown(), "off: the tab is gone")
end

-- a client or library that can't add the tab: docked beside the AH, never unreachable
function T.no_tab_possible_falls_back(ns)
  local f, lib = setup(true)
  lib.CreateTab = function() error("no") end
  fire("AUCTION_HOUSE_SHOW")
  expect(shown() and ns.shell.docked, "docked when the library refuses")
  fire("AUCTION_HOUSE_CLOSED")
  f.Tabs = nil
  fire("AUCTION_HOUSE_SHOW")
  expect(shown(), "docked when there is no tab row")
end

function T.reset_while_on_the_tab(ns)
  local _, lib = setup(true)
  fire("AUCTION_HOUSE_SHOW")
  button(lib):Click()
  ns.windows.setScale("GoldIntelFrame", 0.8)
  expect(math.abs(GoldIntelFrame:GetWidth() * GoldIntelFrame:GetScale() - 792) < 0.01, "a smaller scale still fills the tab")
  ns.windows.setScale("GoldIntelFrame", 1.5)
  expect(GoldIntelFrame:GetWidth() >= 599.9, "a big scale never squeezes the page under its minimum")
  ns.resetUI()
  expect(not ns.shell.inTab and not shown())
end

-- D2: the Buy key opens the page that shows what it would buy, whatever page the tab was left on
function T.buy_key_opens_the_targets_page(ns)
  setup(true)
  fire("AUCTION_HOUSE_SHOW")
  ns.buyNext = function() end
  GoldIntelDB.settings.ui.ahPage = "Sell"
  ns.ah.target = { id = 2589, max = 100 }
  GoldIntel_BuyNext()
  expectEq(ns.shell.current(), "Buy")
  ns.shell.leaveTab()
  GoldIntelDB.settings.ui.ahPage = "Sell"
  ns.ah.target = { id = 2589, max = 100, cart = true }
  GoldIntel_BuyNext()
  expectEq(ns.shell.current(), "Cart")
end

-- D3: without the library: after other addons' tabs, and out of the way when one of them is clicked
function T.own_tab_stands_after_other_addons_tabs(ns)
  local f = setup(false)
  local function at(b, l, r) b.GetTop = function() return 100 end; b.GetLeft = function() return l end; b.GetRight = function() return r end end
  for i, t in ipairs(f.Tabs) do at(t, i * 100, i * 100 + 90) end
  local root, theirs = CreateFrame("Frame", nil, f), nil
  fire("AUCTION_HOUSE_SHOW")
  theirs = CreateFrame("Button", nil, root)                -- made after ours, in a holder of its own
  at(theirs, 393, 480)
  theirs:SetScript("OnClick", function() end)
  function MockObj:IsObjectType(k) return self._kind == k end
  f.GetChildren = function() return f.Tabs[1], f.Tabs[2], f.Tabs[3], root, GoldIntelAHTab, GoldIntelAHHost end
  root.GetChildren = function() return theirs end
  advance(0.1)
  local _, rel = GoldIntelAHTab:GetPoint()
  expect(rel == theirs, "after their tab, not on it")
  GoldIntelAHTab:Click()
  expect(shown())
  theirs:Click()
  expect(not shown() and not GoldIntelAHTab.on, "their click puts ours away")
  -- theirs, ours, theirs: their button must take the click again (Blizzard's look disables a selected tab)
  PanelTemplates_SelectTab(theirs)
  GoldIntelAHTab:Click()
  expect(shown() and theirs:IsEnabled(), "their tab isn't left selected under ours")
  theirs:Click()
  expect(not shown(), "and it works")
  -- theirs, ours, x: back on theirs, not on a Blizzard tab whose page isn't showing
  PanelTemplates_SelectTab(theirs)
  for _, t in ipairs(f.Tabs) do PanelTemplates_DeselectTab(t) end
  GoldIntelAHTab:Click()
  GoldIntelFrame:Hide()
  expect(theirs.on and not f.Tabs[1].on, "x goes back to their tab")
  -- one that comes later still, and one that can't be an anchor
  local late = CreateFrame("Button", nil, root)
  at(late, 483, 560)
  root.GetChildren = function() return theirs, late end
  local set = MockObj.SetPoint
  GoldIntelAHTab.SetPoint = function(s, a, r, ...) if r == late then error("anchor cycle") end return set(s, a, r, ...) end
  fire("AUCTION_HOUSE_CLOSED"); fire("AUCTION_HOUSE_SHOW")
  advance(0.3)
  _, rel = GoldIntelAHTab:GetPoint()
  expect(rel == f.Tabs[3], "never left without a place")
  GoldIntelAHTab.SetPoint = nil
  fire("AUCTION_HOUSE_CLOSED"); fire("AUCTION_HOUSE_SHOW")
  advance(0.3)
  _, rel = GoldIntelAHTab:GetPoint()
  expect(rel == late)
end

-- D4: a window open before the visit waits for the AH to close; closing Gold Intel yourself keeps it closed
function T.the_old_window_never_pops_up_over_the_ah(ns)
  local f, lib = setup(true)
  ns.toggleUI("Farm")
  fire("AUCTION_HOUSE_SHOW")
  button(lib):Click()
  f:SetDisplayMode(AuctionHouseFrameDisplayMode.Auctions)
  expect(not shown(), "not back over Blizzard's page")
  button(lib):Click()
  f:SetDisplayMode(AuctionHouseFrameDisplayMode.Buy)
  fire("AUCTION_HOUSE_SHOW")                              -- the event coming twice loses nothing
  fire("AUCTION_HOUSE_CLOSED")
  expect(shown() and ns.shell.current() == "Farm", "back when the AH closes")
  fire("AUCTION_HOUSE_SHOW")
  button(lib):Click()
  ns.toggleUI()
  expect(not shown(), "/gi closes it with one press")
  fire("AUCTION_HOUSE_CLOSED")
  expect(not shown(), "and it stays closed")
end

-- D5: compact is for the free window; the tab is full size and leaves the setting alone
function T.compact_setting_does_not_touch_the_tab(ns)
  local _, lib = setup(true)
  GoldIntelDB.settings.ui.compact = true
  fire("AUCTION_HOUSE_SHOW")
  button(lib):Click()
  expect(ns.shell.showDetail({ id = 2589, title = "x", page = ns.shell.current() }) ~= false, "the plan panel opens")
  GoldIntelFrame.badges.cart:Click()
  ns.shell.guide(1)
  expect(GoldIntelDB.settings.ui.compact == true, "the saved choice is kept")
end

-- D6: Blizzard's window not loaded yet when the event comes: one more look, then the tab
function T.late_ah_window_still_gets_the_tab(ns)
  local f, lib = setup(true)
  AuctionHouseFrame = nil
  fire("AUCTION_HOUSE_SHOW")
  expect(not shown(), "nothing pops up")
  AuctionHouseFrame = f
  f:Show()
  advance(0.1)
  expect(button(lib) and not shown(), "the tab, still hidden")
  button(lib):Click()
  expect(shown())
end

-- D7: the option applies from the next visit, both ways
function T.option_changed_mid_visit_waits(ns)
  local _, lib = setup(true)
  fire("AUCTION_HOUSE_SHOW")
  GoldIntelDB.settings.ahTab = false
  local did = 0
  ns.postNext = function() did = did + 1 end
  GoldIntel_PostNext()
  expect(did == 0 and ns.shell.inTab, "still opens the tab first this visit")
  fire("AUCTION_HOUSE_CLOSED")
  fire("AUCTION_HOUSE_SHOW")
  expect(ns.shell.docked, "off now")
  GoldIntelDB.settings.ahTab = true
  ns.toggleUI("Cart")
  expect(ns.shell.docked and not ns.shell.inTab, "on: not before the next visit")
  fire("AUCTION_HOUSE_CLOSED")
  fire("AUCTION_HOUSE_SHOW")
  expect(not shown() and button(lib):IsShown())
end

-- D8: a quantity box on a page that isn't open says nothing
function T.hidden_quantity_box_is_not_read(ns)
  local f = setup(true)
  fire("AUCTION_HOUSE_SHOW")
  local open = false
  f.CommoditiesBuyFrame = { IsVisible = function() return open end, BuyDisplay = { QuantityInput = { GetQuantity = function() return 7 end } } }
  expect(ns.ah.bz.readQuantity() == nil, "closed page")
  open = true
  expectEq(ns.ah.bz.readQuantity(), 7)
end

return T

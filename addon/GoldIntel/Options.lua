-- Minimap button (drag it around the minimap) and the options panel (Game Menu > Options > AddOns >
-- Gold Intel, or /gi options).
local _, ns = ...

-- ── options panel ──────────────────────────────────────────────────────────
local OPTIONS = {
  { key = "tooltip", label = "Show Gold Intel prices in item tooltips" },
  { key = "tooltipDemand", label = "  ...including demand (units/day)", indent = true },
  { key = "tooltipNeutral", label = "  ...including the Neutral AH price", indent = true },
  { key = "tooltipCraft", label = "  ...including craft cost and profit", indent = true },
  { key = "tooltipVendor", label = "  ...including vendor prices", indent = true },
  { key = "tooltipNet", label = "  ...including what a sale here nets after the cut, and the deposit at risk", indent = true },
  { key = "tooltipAuctionator", label = "  ...including the price kept from Auctionator's scans for items the app has no price for", indent = true },
  { key = "tooltipDisenchant", label = "  ...including what it disenchants into (likely materials, average value after the cut; your rates when the app has them)", indent = true },
  { key = "tooltipDrops", label = "  ...including what mobs and nodes drop, and what a kill is worth", indent = true },
  { key = "tooltipVerdict", label = "  ...including an auction-or-vendor verdict", indent = true },
  { key = "tooltipBuyNow", label = "  ...including the profit if you buy the listing under the mouse in Blizzard's AH window", indent = true },
  { key = "ahTab", label = "Put Gold Intel on its own tab in the Auction House window, hidden until you click it (from the next visit)" },
  { key = "ahPanel", label = "  ...without the tab: open the Gold Intel window beside the Auction House", indent = true },
  { key = "blizzSearchText", label = "Type the item's name into Blizzard's AH search box when Gold Intel searches it" },
  { key = "blizzShow", label = "Show the item in Blizzard's AH window when Gold Intel searches it, with the cart's quantity filled in (not from the Gold Intel tab)" },
  { key = "undercutWarning", label = "Warn when you've been undercut (after a search, or Auctionator's scan)" },
  { key = "undercut1c", label = "Price 1c under the cheapest listing (off: match it). Your Posting Rules in the app take over once set" },
  { key = "profPanel", label = "Show the profit panel next to the profession window" },
  { key = "profTags", label = "  ...and a profit tag on each recipe in the profession list (est. = worked out in game)", indent = true },
  { key = "routeOnMap", label = "Show your farming route on the world map" },
  { key = "neutralReminder", label = "Remind me when Neutral (Gadgetzan / Booty Bay / Everlook) prices are stale" },
  { key = "sellJunk", label = "Show a Sell junk button at vendors (each press sells up to 10 grey items)" },
  { key = "farmAutoStart", label = "Start a farming session by itself after a few loot windows (off: the HUD just offers)" },
  { key = "promptSave", label = "Offer to save after a scan or farming session" },
  { key = "minimapShown", label = "Show the minimap button" },
}

local category

-- The data sources and their credits, for the options panel: the app file's credit (GoldIntelData.src) when the
-- prices are built from a third party's data, and Auctionator when its prices fill in.
function ns.creditText()
  local t, u = ns.data.sourceCredit()
  local parts = { t and (t .. (u and (" (" .. u .. ")") or "")) or "Prices: Gold Intel app" }
  if type(Auctionator) == "table" then table.insert(parts, "Auctionator for items the app has no price for") end
  return table.concat(parts, " · ")
end

local function getOpt(key)
  local s = GoldIntelDB.settings
  if key == "minimapShown" then return not (s.minimap and s.minimap.hide) end
  return s[key] and true or false
end

local function setOpt(key, v)
  local s = GoldIntelDB.settings
  if key == "minimapShown" then
    s.minimap.hide = not v
    if ns.minimapButton then ns.minimapButton:SetShown(v) end
  else
    s[key] = v
    if key == "sellJunk" and v then s.sellJunkBlocked = nil end
  end
end
ns.setOption, ns.getOption = setOpt, getOpt

local function buildPanel()
  local p = CreateFrame("Frame", "GoldIntelOptionsPanel")
  p.name = "Gold Intel"
  local title = p:CreateFontString(nil, "ARTWORK", "GameFontNormalLarge")
  title:SetPoint("TOPLEFT", 16, -16)
  title:SetText("Gold Intel " .. ns.col("muted") .. "v" .. ns.VERSION .. "|r")
  local sub = p:CreateFontString(nil, "ARTWORK", "GameFontHighlightSmall")
  sub:SetPoint("TOPLEFT", title, "BOTTOMLEFT", 0, -6)
  sub:SetText("Prices come from the Gold Intel app (GoldIntelData.lua); they refresh when you log in or save (/gi save).")
  -- the sources' credits (their terms ask for it wherever their prices show)
  local credit = p:CreateFontString(nil, "ARTWORK", "GameFontHighlightSmall")
  credit:SetPoint("TOPLEFT", sub, "BOTTOMLEFT", 0, -2)
  credit:SetPoint("RIGHT", -16, 0)
  credit:SetJustifyH("LEFT")
  p.credit = credit
  p.checks = {}
  for i, o in ipairs(OPTIONS) do
    local cb = CreateFrame("CheckButton", nil, p, "UICheckButtonTemplate")
    cb:SetPoint("TOPLEFT", o.indent and 36 or 16, -70 - (i - 1) * 25)
    local label = cb:CreateFontString(nil, "ARTWORK", "GameFontHighlight")
    label:SetPoint("LEFT", cb, "RIGHT", 4, 0)
    label:SetText(o.label)
    cb:SetScript("OnClick", function(self) setOpt(o.key, self:GetChecked() and true or false) end)
    cb.key = o.key
    p.checks[i] = cb
  end
  -- how big the saved data is (GI-039): worked out each time the panel opens
  p.size = p:CreateFontString(nil, "ARTWORK", "GameFontHighlightSmall")
  p.size:SetPoint("TOPLEFT", 16, -70 - #OPTIONS * 25 - 8)
  p.size:SetPoint("RIGHT", -16, 0)
  p.size:SetJustifyH("LEFT")
  p:SetScript("OnShow", function(self)
    for _, cb in ipairs(self.checks) do cb:SetChecked(getOpt(cb.key)) end
    local ok, txt = pcall(ns.svSizeText)
    self.size:SetText(ok and txt or "")
    self.credit:SetText(ns.creditText())
  end)
  return p
end

ns.on("PLAYER_LOGIN", function()
  local p = buildPanel()
  ns.optionsPanel = p
  if Settings and Settings.RegisterCanvasLayoutCategory then
    category = Settings.RegisterCanvasLayoutCategory(p, "Gold Intel")
    Settings.RegisterAddOnCategory(category)
  elseif InterfaceOptions_AddCategory then
    InterfaceOptions_AddCategory(p)
  end
end)

function ns.openOptions()
  if Settings and Settings.OpenToCategory and category then
    Settings.OpenToCategory(category.ID or category:GetID())
  elseif InterfaceOptionsFrame_OpenToCategory and ns.optionsPanel then
    InterfaceOptionsFrame_OpenToCategory(ns.optionsPanel)
    InterfaceOptionsFrame_OpenToCategory(ns.optionsPanel)
  else
    ns.print("Options: /gi tooltip, /gi junk, /gi panel, /gi minimap (each toggles).")
  end
end

-- ── minimap button ─────────────────────────────────────────────────────────
local RADIUS = 80
local atan2 = math.atan2 or function(y, x) return math.atan(y, x) end   -- 5.1 has atan2 (WoW)

local function place(b)
  local a = math.rad(GoldIntelDB.settings.minimap.angle or 205)
  b:ClearAllPoints()
  b:SetPoint("CENTER", Minimap, "CENTER", math.cos(a) * RADIUS, math.sin(a) * RADIUS)
end

function ns.minimapAngleFromCursor(cx, cy, mx, my, scale)
  return math.deg(atan2(cy / scale - my, cx / scale - mx)) % 360
end

ns.on("PLAYER_LOGIN", function()
  if not Minimap then return end
  local b = CreateFrame("Button", "GoldIntelMinimapButton", Minimap)
  b:SetSize(31, 31)
  b:SetFrameStrata("MEDIUM")
  b:SetFrameLevel(8)
  local icon = b:CreateTexture(nil, "BACKGROUND")
  icon:SetTexture("Interface\\Icons\\INV_Misc_Coin_01")
  icon:SetSize(20, 20)
  icon:SetPoint("CENTER", 0, 1)
  local border = b:CreateTexture(nil, "OVERLAY")
  border:SetTexture("Interface\\Minimap\\MiniMap-TrackingBorder")
  border:SetSize(53, 53)
  border:SetPoint("TOPLEFT")
  b:SetHighlightTexture("Interface\\Minimap\\UI-Minimap-ZoomButton-Highlight")
  b:RegisterForClicks("LeftButtonUp", "RightButtonUp")
  b:RegisterForDrag("LeftButton")
  b:SetScript("OnClick", function(_, mouse)
    if mouse == "RightButton" then ns.minimapMenu(b) else ns.toggleUI() end
  end)
  b:SetScript("OnDragStart", function(self)
    self:SetScript("OnUpdate", function()
      local mx, my = Minimap:GetCenter()
      local cx, cy = GetCursorPosition()
      GoldIntelDB.settings.minimap.angle = ns.minimapAngleFromCursor(cx, cy, mx, my, Minimap:GetEffectiveScale())
      place(self)
    end)
  end)
  b:SetScript("OnDragStop", function(self) self:SetScript("OnUpdate", nil) end)
  b:SetScript("OnEnter", function(self)
    GameTooltip:SetOwner(self, "ANCHOR_LEFT")
    GameTooltip:AddLine("Gold Intel")
    local age = ns.data.age(ns.data.playerKind())
    GameTooltip:AddLine(ns.data.ok() and ("Prices from " .. ns.ago(age) .. ns.data.creditSuffix()) or "No price data yet", 1, 1, 1)
    GameTooltip:AddLine("Left-click: open  ·  Right-click: quick menu  ·  Drag: move", ns.ui.C.info[1], ns.ui.C.info[2], ns.ui.C.info[3])
    GameTooltip:Show()
  end)
  b:SetScript("OnLeave", function() GameTooltip:Hide() end)
  place(b)
  b:SetShown(not GoldIntelDB.settings.minimap.hide)
  ns.minimapButton = b
end)

-- right-click on the minimap button
function ns.minimapMenu(anchor)
  local R, SN = ns.route, ns.sniper
  local r = R and R.get and R.get()
  local ah = ns.scan and ns.scan.ahOpen
  local cartN = 0
  for _, c in ipairs(ns.cartList and ns.cartList() or {}) do if ns.cartLeft(c) > 0 then cartN = cartN + 1 end end
  return ns.ui.menu(anchor, {
    { text = "Open Gold Intel", onClick = function() ns.toggleUI(ns.shell.settings().page or "Home") end },
    { text = "Cart" .. (cartN > 0 and (" (" .. cartN .. ")") or ""), onClick = function() ns.toggleUI("Cart") end },
    { text = SN.running and "Stop the sniper" or "Start the sniper", disabled = not ah and not SN.running,
      onClick = function() ns.sniperToggle(); ns.toggleUI("Snipe") end },
    { text = R.active and "Stop the route" or "Start the route", disabled = not r and not R.active,
      onClick = function() if R.active then R.stop() else R.start() end end },
    { text = ns.session and "Stop farming session" or "Start farming session",
      onClick = function() if ns.session then ns.stopSession() else ns.startSession() end end },
    { text = "Save now", onClick = function() ns.askSave() end },
    { text = "Options", onClick = function() ns.openOptions() end },
  }, "Gold Intel")
end

-- /gi reset: put every Gold Intel window back to its default place and state (nothing is deleted).
function ns.resetUI()
  local s = GoldIntelDB.settings
  s.pos, s.uiTab = nil, 1
  if s.ui then s.ui.compact, s.ui.scale, s.ui.locked = nil, nil, nil end
  if ns.route and ns.route.active then ns.route.stop() end
  for _, name in ipairs({ "GoldIntelFrame", "GoldIntelSavePrompt", "GoldIntelRouteTracker", "GoldIntelPostHelper" }) do
    local f = _G[name]
    if f and f.Hide and not (InCombatLockdown and InCombatLockdown() and name == "GoldIntelSavePrompt") then
      f:Hide()
      if f.ClearAllPoints and name ~= "GoldIntelPostHelper" then
        f:ClearAllPoints()
        f:SetPoint(name == "GoldIntelSavePrompt" and "TOP" or "CENTER", UIParent, name == "GoldIntelSavePrompt" and "TOP" or "CENTER",
          0, name == "GoldIntelSavePrompt" and -160 or 0)
      end
    end
  end
  -- the docking's own state too (GB-136): compact-for-this-visit and the docked scale, before the re-layout
  if ns.shell then ns.shell.autoCompact, ns.shell.dockScale, ns.shell.dockMoved = false, nil, nil end
  -- every window's size and scale too (Windows.lua)
  if ns.windows then ns.windows.resetAll() end
  if GoldIntelDB.settings.minimap then GoldIntelDB.settings.minimap.angle = 205 end
  ns.print("Windows reset to their default places, sizes and scales. Your data and settings are untouched.")
end

-- ── more slash commands (/gi options, panel, quick, junk, tooltip, minimap) ──
local base = SlashCmdList.GOLDINTEL
SlashCmdList.GOLDINTEL = function(msg)
  local cmd = string.lower(strtrim(msg or ""))
  local toggles = { tooltip = "tooltip", junk = "sellJunk", minimap = "minimapShown", reminder = "neutralReminder" }
  if cmd == "options" or cmd == "config" then
    ns.openOptions()
  elseif cmd == "panel" then
    ns.ah.toggle()
  elseif cmd == "quick" then
    if ns.scan.ahOpen then ns.ah.quickStart() else ns.print("Open the Auction House first.") end
  elseif cmd == "scan" then
    ns.scanInventory()
  elseif cmd == "reset" then
    ns.resetUI()
  elseif cmd == "hud" then
    if ns.farmHudToggle then ns.farmHudToggle() else ns.print("The farming HUD needs a WoW restart to load (a new file).") end
  elseif cmd == "errors" then
    local errs = GoldIntelDB.errors or {}
    if #errs == 0 then ns.print("No errors recorded.") end
    for i = math.max(1, #errs - 4), #errs do
      local e = errs[i]
      ns.print(string.format("%s ago, %s: %s", ns.ago(ns.now() - (e.t or 0)), tostring(e.where), tostring(e.err)))
    end
  elseif cmd:match("^snipe") then
    local key, val = cmd:match("^snipe%s+(%a+)%s*(.*)$")
    local S = GoldIntelDB.settings
    if key == "pct" and tonumber(val) then S.sniperPct = math.max(5, math.min(95, tonumber(val)))
    elseif key == "roi" and tonumber(val) then S.sniperRoi = math.max(1, math.min(500, tonumber(val)))
    elseif key == "min" and val ~= "" then S.sniperMinProfit = ns.parseMoney(val) or S.sniperMinProfit
    elseif key == "sound" then S.sniperSound = not (S.sniperSound ~= false)
    elseif key == "clear" then S.sniperIgnore = {}; ns.print("Sniper: ignored items cleared.")
    elseif key then ns.print("Usage: /gi snipe pct <n> | roi <n> | min <amount per hit, e.g. 20s> | sound | clear") end
    ns.print(string.format("Sniper: resale under %d%% of usual, at least %d%% return and %s profit per hit, sound %s.",
      S.sniperPct or 40, S.sniperRoi or 20, ns.money(S.sniperMinProfit or 2000), S.sniperSound == false and "off" or "on"))
  elseif cmd == "perf" then
    local any = false
    for name, p in pairs(ns.perf) do
      any = true
      ns.print(string.format("%s: %d times, last %.1f ms, average %.1f ms, worst %.1f ms", name, p.n, p.last or 0, p.total / p.n, p.worst))
    end
    if not any then ns.print("No timings yet: open the AH panel or the Gold Intel window first.") end
  elseif cmd == "cart clear" or cmd == "clearcart" then
    ns.cartClearAsk()
  elseif cmd == "selljunk" then
    ns.sellJunk(true)
  elseif cmd == "size" then
    ns.print(ns.svSizeText())
  elseif toggles[cmd] then
    local k = toggles[cmd]
    setOpt(k, not getOpt(k))
    ns.print(cmd .. ": " .. (getOpt(k) and "on" or "off"))
  else
    base(msg)
  end
end

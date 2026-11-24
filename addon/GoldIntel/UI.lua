-- Lightweight UI: one movable window, seven tabs, plain font strings. No heavy computation here.
local _, ns = ...

local W, H = 520, 380
local TABS = { "Dashboard", "Character", "Professions", "Scanner", "Farming", "Export", "Settings" }
local ui = {}

local function money(c)
  if not c then return "n/a" end
  if GetMoneyString then return GetMoneyString(c, true) end
  return string.format("%dg %ds %dc", math.floor(c / 10000), math.floor(c / 100) % 100, c % 100)
end

local function count(t) local n = 0; for _ in pairs(t or {}) do n = n + 1 end; return n end

local function fmtTime(sec)
  sec = math.max(0, math.floor(sec or 0))
  return string.format("%d:%02d:%02d", math.floor(sec / 3600), math.floor(sec / 60) % 60, sec % 60)
end

local function button(parent, text, w, onClick)
  local b = CreateFrame("Button", nil, parent, "UIPanelButtonTemplate")
  b:SetSize(w or 120, 22)
  b:SetText(text)
  b:SetScript("OnClick", onClick)
  return b
end

local function build()
  local f = CreateFrame("Frame", "GoldIntelFrame", UIParent, "BackdropTemplate")
  f:SetSize(W, H)
  f:SetPoint("CENTER")
  f:SetFrameStrata("DIALOG")
  f:SetMovable(true)
  f:EnableMouse(true)
  f:RegisterForDrag("LeftButton")
  f:SetScript("OnDragStart", f.StartMoving)
  f:SetScript("OnDragStop", f.StopMovingOrSizing)
  f:SetBackdrop({ bgFile = "Interface\\Buttons\\WHITE8x8", edgeFile = "Interface\\Buttons\\WHITE8x8", edgeSize = 1 })
  f:SetBackdropColor(0.06, 0.07, 0.09, 0.95)
  f:SetBackdropBorderColor(0.83, 0.69, 0.22, 0.8)
  f:Hide()
  ns.closeOnEscape(f)                          -- Esc closes it (see Core.lua for why not UISpecialFrames)

  local title = f:CreateFontString(nil, "OVERLAY", "GameFontNormalLarge")
  title:SetPoint("TOPLEFT", 12, -10)
  title:SetText("Gold Intel |cff888888v" .. ns.VERSION .. "|r")
  local close = CreateFrame("Button", nil, f, "UIPanelCloseButton")
  close:SetPoint("TOPRIGHT", 2, 2)

  ui.tabs, ui.pages = {}, {}
  for i, name in ipairs(TABS) do
    local tb = button(f, name, 70, function() ui.select(i) end)
    tb:SetPoint("TOPLEFT", 10 + (i - 1) * 72, -36)
    ui.tabs[i] = tb
    local page = CreateFrame("Frame", nil, f)
    page:SetPoint("TOPLEFT", 12, -66)
    page:SetPoint("BOTTOMRIGHT", -12, 12)
    page.text = page:CreateFontString(nil, "OVERLAY", "GameFontHighlight")
    page.text:SetPoint("TOPLEFT")
    page.text:SetWidth(W - 24)
    page.text:SetJustifyH("LEFT")
    page.text:SetJustifyV("TOP")
    page:Hide()
    ui.pages[i] = page
  end

  -- Scanner controls
  local sp = ui.pages[4]
  ui.scanBtn = button(sp, "Start scan", 120, function() ns.startScan() end)
  ui.scanBtn:SetPoint("BOTTOMLEFT", 0, 0)
  ui.bar = CreateFrame("StatusBar", nil, sp)
  ui.bar:SetSize(W - 170, 14)
  ui.bar:SetPoint("BOTTOMLEFT", 130, 4)
  ui.bar:SetStatusBarTexture("Interface\\TargetingFrame\\UI-StatusBar")
  ui.bar:SetStatusBarColor(0.83, 0.69, 0.22)
  ui.bar:SetMinMaxValues(0, 1)

  -- Farming controls
  local fp = ui.pages[5]
  ui.farmBtn = button(fp, "Start session", 120, function()
    if ns.session then ns.stopSession() else ns.startSession() end
  end)
  ui.farmBtn:SetPoint("BOTTOMLEFT", 0, 0)

  -- Export controls
  local ep = ui.pages[6]
  local rl = button(ep, "Save now (/reload)", 160, function() ns.saveNow() end)
  rl:SetPoint("BOTTOMLEFT", 0, 0)

  -- Settings
  local st = ui.pages[7]
  local diag = button(st, "Run diagnostics", 140, function() ns.runDiagnostics(true); ui.refresh() end)
  diag:SetPoint("BOTTOMLEFT", 0, 0)
  local prune = button(st, "Delete stored scans", 160, function() wipe(GoldIntelDB.scans); ui.refresh() end)
  prune:SetPoint("BOTTOMLEFT", 150, 0)
  ui.promptBtn = button(st, "", 180, function()
    GoldIntelDB.settings.promptSave = not GoldIntelDB.settings.promptSave
    ui.refresh()
  end)
  ui.promptBtn:SetPoint("BOTTOMLEFT", 320, 0)

  f:SetScript("OnUpdate", function(self, elapsed)
    self.acc = (self.acc or 0) + elapsed
    if self.acc > 1 then self.acc = 0; if ui.current == 5 or ui.current == 1 then ui.refresh() end end
  end)
  ui.frame = f
end

local renderers = {}

renderers[1] = function()
  local c = ns.char() or {}
  local lines = {
    "|cffd4af37Overview|r",
    "Gold: " .. money(c.money and c.money.copper),
    "Stored AH scans: " .. #GoldIntelDB.scans .. "    Known items: " .. count(GoldIntelDB.items),
    "Vendors recorded: " .. count(GoldIntelDB.vendors) .. "    Sessions: " .. #GoldIntelDB.sessions,
    "Scanner: " .. ns.scan.state .. (ns.scan.message ~= "" and (" — " .. ns.scan.message) or ""),
    ns.session and ("Farming: running " .. fmtTime(ns.now() - ns.session.startT)) or "Farming: idle",
    "",
    "|cff888888Prices and profit analysis live in the companion dashboard. This addon only records.|r",
  }
  return table.concat(lines, "\n")
end

renderers[2] = function()
  local c = ns.char() or {}
  local i = c.info or {}
  local bags = c.inventory and c.inventory.bags
  local bank = c.inventory and c.inventory.bank
  return table.concat({
    "|cffd4af37Character|r",
    string.format("%s  (level %s %s %s)", tostring(i.name), tostring(i.level), tostring(i.race), tostring(i.class)),
    "Faction: " .. tostring(i.faction) .. "    Region: " .. tostring(i.region) .. "    Realm/ruleset: " .. tostring(i.realm),
    "Gold: " .. money(c.money and c.money.copper),
    "Bag item types: " .. (bags and count(bags.items) or 0) .. "    Bank item types: " ..
      (bank and count(bank.items) or "not scanned (open your bank)"),
    "Money events logged: " .. #(c.moneyLog or {}),
  }, "\n")
end

renderers[3] = function()
  local c = ns.char() or {}
  local lines = { "|cffd4af37Professions|r" }
  for name, p in pairs(c.professions or {}) do
    table.insert(lines, string.format("%-16s %d / %d", name, p.skill or 0, p.max or 0))
  end
  table.insert(lines, "")
  table.insert(lines, "Recipes recorded: " .. count(c.recipes) .. "  (open each profession window to record recipes)")
  return table.concat(lines, "\n")
end

renderers[4] = function()
  local s = ns.scan
  local last = GoldIntelDB.scans[#GoldIntelDB.scans]
  local cd = ns.scanCooldown()
  ui.bar:SetMinMaxValues(0, math.max(1, s.total or 1))
  ui.bar:SetValue(s.progress or 0)
  ui.scanBtn:SetEnabled((s.ahOpen and cd == 0 and s.state ~= "requesting" and s.state ~= "receiving") and true or false)
  local lines = {
    "|cffd4af37Auction House scanner|r",
    "State: " .. s.state .. (s.message ~= "" and (" — " .. s.message) or ""),
    string.format("Progress: %d / %d", s.progress or 0, s.total or 0),
    "Auction House open: " .. (s.ahOpen and ((s.house and s.house.neutral)
      and ("yes — |cffe0a63cNeutral house|r (" .. (s.house.place or "?") .. ", 15% cut)")
      or "yes — faction house (5% cut)") or "no"),
    ns.namesPending() > 0 and ("Loading item names: " .. ns.namesPending() .. " left") or "Item names: up to date",
    cd > 0 and string.format("Next full scan allowed in %dm %ds (15-min server throttle)", math.floor(cd / 60), math.floor(cd % 60)) or "Full scan available",
    "",
    "Last scan: " .. (last and string.format("%s, %d listings, status %s%s", date("%Y-%m-%d %H:%M", last.t),
      last.count or 0, last.status, last.complete and "" or " |cffff4040(incomplete)|r") or "none"),
  }
  local failed = 0
  for _, sc in ipairs(GoldIntelDB.scans) do if not sc.complete then failed = failed + 1 end end
  if failed > 0 then table.insert(lines, "|cffff4040" .. failed .. " stored scan(s) are incomplete and will be imported as partial|r") end
  return table.concat(lines, "\n")
end

renderers[5] = function()
  local s = ns.session
  ui.farmBtn:SetText(s and "Stop session" or "Start session")
  if not s then
    local last = GoldIntelDB.sessions[#GoldIntelDB.sessions]
    return "|cffd4af37Farming tracker|r\nNo session running.\n\n" ..
      (last and string.format("Last session: %s, %s, %d item types", last.zone or "?",
        fmtTime((last.endT or 0) - last.startT), count(last.items)) or "")
  end
  local elapsed = ns.now() - s.startT
  local lines = {
    "|cffd4af37Farming tracker|r — " .. (s.zone or "?"),
    "Elapsed: " .. fmtTime(elapsed),
    "Looted gold: " .. money(s.lootCopper),
    "Item types collected: " .. count(s.items),
    "Vendor value of items (floor estimate): " .. money(ns.sessionVendorValue(s)),
    "|cff888888Market value and gold/hour are calculated in the companion from live prices.|r",
  }
  local shown = 0
  for id, n in pairs(s.items) do
    if shown >= 8 then break end
    local e = GoldIntelDB.items[id]
    table.insert(lines, string.format("  %dx %s", n, e and e.name or ("item " .. id)))
    shown = shown + 1
  end
  return table.concat(lines, "\n")
end

renderers[6] = function()
  local entries = 0
  for _, sc in ipairs(GoldIntelDB.scans) do entries = entries + #(sc.entries or {}) end
  return table.concat({
    "|cffd4af37Export|r",
    "Data is written to WTF\\Account\\<ACCOUNT>\\SavedVariables\\GoldIntel.lua",
    "when you log out, exit, or /reload. The companion app imports that file.",
    "",
    "Characters: " .. count(GoldIntelDB.characters) .. "    Scans: " .. #GoldIntelDB.scans ..
      " (" .. entries .. " rows)    Sessions: " .. #GoldIntelDB.sessions,
    "Export schema: v" .. ns.EXPORT_SCHEMA,
    "",
    "|cff888888No account names, passwords or other players' names are recorded.|r",
  }, "\n")
end

renderers[7] = function()
  ui.promptBtn:SetText(GoldIntelDB.settings.promptSave and "Save prompt: ON" or "Save prompt: OFF")
  local d = GoldIntelDB.diagnostics or {}
  local lines = { "|cffd4af37Settings & diagnostics|r", "Client: " .. tostring(GoldIntelDB.clientBuild) }
  for feature, r in pairs(d.results or {}) do
    table.insert(lines, string.format("%s %s", r.ok and "|cff00ff00OK|r " or (r.optional and "|cff888888n/a|r " or "|cffff4040NO|r "), feature))
  end
  local errs = GoldIntelDB.errors or {}
  if #errs > 0 then table.insert(lines, "|cffff4040Recent errors: " .. #errs .. "|r (exported for debugging)") end
  return table.concat(lines, "\n")
end

function ui.refresh()
  if not ui.frame or not ui.frame:IsShown() or not ui.current then return end
  local ok, text = pcall(renderers[ui.current])
  ui.pages[ui.current].text:SetText(ok and text or ("|cffff4040Display error:|r " .. tostring(text)))
end

function ui.select(i)
  for j, p in ipairs(ui.pages) do p:SetShown(j == i) end
  ui.current = i
  ui.refresh()
end

function ns.toggleUI()
  if not ui.frame then build(); ui.select(1) end
  ui.frame:SetShown(not ui.frame:IsShown())
  ui.refresh()
end

for _, m in ipairs({ "SCAN", "SESSION", "PROFESSIONS", "RECIPES", "DIAGNOSTICS", "LOGIN", "NAMES" }) do
  ns.listen(m, function() ui.refresh() end)
end

-- Farming HUD (SPEC-3): a small movable window with Start / Pause / End and the live gold per hour, so the figures
-- are on screen while you farm (the full window needn't be open). The figures come from ns.farmFigures / ns.farmText
-- (Farming.lua), the same ones the Farming tab shows. It never touches the AH: it reads session state and refreshes
-- on a display ticker only. It offers to start a session after a few loot windows, and never starts one itself
-- unless the option farmAutoStart is on (default off).
local _, ns = ...
local ui = ns.ui
local C = ui.C

local PROMPT_LOOTS, PROMPT_WINDOW, PROMPT_QUIET = 3, 120, 600   -- [ESTIMATED] 3 loot windows in 120 s; quiet 10 min after "Not now"
local H = { loots = {}, quietUntil = 0, prompting = false }
ns.farmHud = H

local function st()
  local cdb = GoldIntelCharDB
  if type(cdb.farmHud) ~= "table" then cdb.farmHud = {} end
  return cdb.farmHud
end

local frame

local function visible()
  local s = st()
  if H.prompting and not ns.session then return true end
  if ns.session then return not s.hidden end
  return s.pinned and true or false
end

local function build()
  if frame then return frame end
  local f = ui.window("GoldIntelFarmHUD", UIParent, 400, 196, "Farming", { save = false, strata = "MEDIUM", escape = false, window = false,
    onClose = function()
      local s = st()
      s.hidden, s.pinned = true, false
      if H.prompting then H.quietUntil = GetTime() + PROMPT_QUIET; H.loots = {} end
      H.prompting = false
    end })
  f.close:SetTip("Close", "Hides the HUD; /gi hud shows it again.")
  -- position per character (GoldIntelCharDB), not per account
  local pos = st().pos
  if type(pos) == "table" and pos[1] then f:SetPoint(pos[1], UIParent, pos[2], pos[3], pos[4])
  else f:SetPoint("TOP", UIParent, "TOP", 0, -220) end
  f.header:HookScript("OnDragStop", function()
    local p, _, rp, x, y = f:GetPoint()
    st().pos = { p, rp, x, y }
  end)

  local prev
  local function line(size, color)
    local fs = ui.text(f.body, size, color or C.text)
    if prev then fs:SetPoint("TOPLEFT", prev, "BOTTOMLEFT", 0, -4) else fs:SetPoint("TOPLEFT", 0, 0) end
    fs:SetPoint("RIGHT", 0, 0)
    prev = fs
    return fs
  end
  f.active = line("normal")
  f.coin = line("small")
  f.loot = line("small")
  f.total = line("small")
  f.note = line("tiny", C.muted)

  f.start = ui.button(f.body, "Start", 90, 24, "primary")
  f.start:SetPoint("BOTTOMLEFT", 0, 0)
  f.start:SetScript("OnClick", function() H.prompting = false; st().hidden = false; ns.startSession() end)
  f.pause = ui.button(f.body, "Pause", 90, 24, "secondary")
  f.pause:SetPoint("BOTTOMLEFT", 0, 0)
  f.pause:SetScript("OnClick", function()
    if ns.farmState(ns.session) == "running" then ns.pauseSession("manual") else ns.resumeSession() end
  end)
  f.finish = ui.button(f.body, "End", 90, 24, "secondary")
  f.finish:SetPoint("LEFT", f.pause, "RIGHT", 6, 0)
  f.finish:SetTip("End the session", "Saves it and prints the summary.")
  f.finish:SetScript("OnClick", function() ns.stopSession() end)
  f.later = ui.button(f.body, "Not now", 90, 24, "ghost")
  f.later:SetPoint("LEFT", f.start, "RIGHT", 6, 0)
  f.later:SetScript("OnClick", function()
    H.prompting = false
    H.quietUntil = GetTime() + PROMPT_QUIET
    H.loots = {}
    H.refresh()
  end)

  -- the rest of the story on hover
  f.body:EnableMouse(true)
  f.body:SetScript("OnEnter", function(self)
    local s = ns.session
    if not s then return end
    local t = ns.farmText(ns.farmFigures(s))
    GameTooltip:SetOwner(self, "ANCHOR_BOTTOM")
    GameTooltip:AddLine("Farming session", C.gold[1], C.gold[2], C.gold[3])
    GameTooltip:AddLine("Rates need " .. math.floor(ns.FARM_MIN_RATE_SEC / 60) .. " min of active time. Paused, AFK and logged-out time is not counted.", 1, 1, 1, true)
    GameTooltip:AddLine(t.valuation, 1, 1, 1, true)
    GameTooltip:AddLine(t.other, 1, 1, 1, true)
    if t.unpriced then GameTooltip:AddLine(t.unpriced, 1, 1, 1, true) end
    GameTooltip:Show()
  end)
  f.body:SetScript("OnLeave", function() GameTooltip:Hide() end)
  frame = f
  return f
end

function H.refresh()
  if not visible() then
    if frame then frame:Hide() end
    return
  end
  local f = build()
  local s = ns.session
  if s then
    local t = ns.farmText(ns.farmFigures(s))
    f.active:SetText(t.active)
    f.coin:SetText(t.coin)
    f.loot:SetText(t.loot)
    f.total:SetText(t.total)
    f.note:SetText(t.unpriced or "Other gold and unpriced loot are never in a rate.")
    f.subtitle:SetText(s.zone or "")
    f.start:Hide(); f.later:Hide()
    f.pause:Show(); f.finish:Show()
    f.pause:SetText(ns.farmState(s) == "running" and "Pause" or "Resume")
  else
    f.subtitle:SetText("")
    f.coin:SetText(""); f.loot:SetText(""); f.total:SetText("")
    f.pause:Hide(); f.finish:Hide()
    f.start:Show()
    if H.prompting then
      f.active:SetText("Start a farming session?")
      f.note:SetText("You've been looting. A session counts loot and coin and shows gold per hour.")
      f.later:Show()
    else
      f.active:SetText("No session running")
      f.note:SetText("Start one to track gold per hour while you farm.")
      f.later:Hide()
    end
  end
  f:Show()
end

-- /gi hud: show the HUD (pinned, also with no session) or hide it
function ns.farmHudToggle()
  local s = st()
  if visible() then
    s.pinned, s.hidden = false, true
    H.prompting = false
  else
    s.pinned, s.hidden = true, false
  end
  H.refresh()
  ns.print("Farming HUD: " .. (visible() and "shown" or "hidden"))
end

-- ── the farming prompt (D4) ─────────────────────────────────────────────────
-- A loot window from a mob or node (not one of your own items, not while a vendor/mail/AH/trade/bank window is open)
-- counts; three within two minutes with no session running offers to start one.
ns.on("LOOT_OPENED", function()
  if ns.session or not ns.features.bags then return end
  if ns.farmItemLoot and ns.farmItemLoot() then return end
  if ns.farmBlocked and ns.farmBlocked() then return end
  local now = GetTime()
  if now < H.quietUntil or H.prompting then return end
  local keep = {}
  for _, t in ipairs(H.loots) do if now - t <= PROMPT_WINDOW then keep[#keep + 1] = t end end
  keep[#keep + 1] = now
  H.loots = keep
  if #keep < PROMPT_LOOTS then return end
  H.loots = {}
  if GoldIntelDB.settings.farmAutoStart then
    ns.startSession()
  else
    H.prompting = true
    H.refresh()
  end
end)

ns.listen("SESSION", function()
  if ns.session then H.prompting = false; if not H.wasRunning then st().hidden = false end end
  H.wasRunning = ns.session ~= nil
  H.refresh()
end)
ns.on("PLAYER_LOGIN", function() H.wasRunning = ns.session ~= nil; H.refresh() end)

-- display ticker only: re-reads the session figures, never calls the AH
local ticker
ns.on("PLAYER_LOGIN", function()
  if ticker or not (C_Timer and C_Timer.NewTicker) then return end
  ticker = C_Timer.NewTicker(1, function() if frame and frame:IsShown() then H.refresh() end end)
end)

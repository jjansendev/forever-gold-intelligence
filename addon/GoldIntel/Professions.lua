-- Profit in the profession window: a panel beside it listing your recipes by profit (cost and
-- profit from the Gold Intel app at your faction's house), plus the selected recipe's numbers.
-- Click a row to open that recipe.
local _, ns = ...
local D = ns.data

local ROWS, ROW_H = 14, 20
local panel, offset, selected = nil, 0, nil

-- Pure: profitable-first rows for the given recipe ids (only those the app has prices for).
function ns.profRows(recipeIDs)
  local rows = {}
  for _, rid in ipairs(recipeIDs or {}) do
    local r = D.recipe(rid, D.playerKind())
    if r then
      local ok, info = pcall(C_TradeSkillUI.GetRecipeInfo, rid)
      local name = ok and type(info) == "table" and info.name or ("recipe " .. rid)
      rows[#rows + 1] = { id = rid, name = name, cost = r.cost, profit = r.profit }
    end
  end
  table.sort(rows, function(a, b) return a.profit > b.profit end)
  return rows
end

local function learnedIDs()
  local ok, ids = pcall(C_TradeSkillUI.GetAllRecipeIDs)
  if not ok or type(ids) ~= "table" then return {} end
  local out = {}
  for _, id in ipairs(ids) do
    local okI, info = pcall(C_TradeSkillUI.GetRecipeInfo, id)
    if okI and type(info) == "table" and info.learned then out[#out + 1] = id end
  end
  return out
end

local function host() return ProfessionsFrame or TradeSkillFrame end

local function refresh()
  if not panel or not panel:IsShown() then return end
  local rows = ns.profRows(learnedIDs())
  offset = math.max(0, math.min(offset, #rows - ROWS))
  for i = 1, ROWS do
    local b, d = panel.rows[i], rows[i + offset]
    if d then
      b.left:SetText(d.name)
      b.right:SetText((d.profit >= 0 and "|cff40ff40+" or "|cffff6060") .. ns.money(d.profit) .. "|r")
      b.data = d
      b:Show()
    else
      b.data = nil
      b:Hide()
    end
  end
  local sel = selected and D.recipe(selected, D.playerKind())
  if sel then
    panel.selected:SetText("Selected: cost " .. ns.money(sel.cost) .. ", profit " .. ns.money(sel.profit))
  elseif not D.ok() then
    panel.selected:SetText("No price data yet: let the app run, then /gi save.")
  elseif #rows == 0 then
    panel.selected:SetText("No priced recipes for this profession yet.")
  else
    local age = D.age(D.playerKind())
    panel.selected:SetText("Prices from " .. ns.ago(age) .. " (" .. D.playerKind() .. " AH)")
  end
end
ns.refreshProfPanel = refresh

local function build()
  if panel then return panel end
  local f = CreateFrame("Frame", "GoldIntelProfPanel", host() or UIParent, "BackdropTemplate")
  f:SetSize(280, 70 + ROWS * ROW_H)
  if host() then f:SetPoint("TOPLEFT", host(), "TOPRIGHT", 4, -24) else f:SetPoint("CENTER") end
  f:SetBackdrop({ bgFile = "Interface\\Buttons\\WHITE8x8", edgeFile = "Interface\\Buttons\\WHITE8x8", edgeSize = 1 })
  f:SetBackdropColor(0.06, 0.07, 0.09, 0.95)
  f:SetBackdropBorderColor(0.83, 0.69, 0.22, 0.8)
  f:EnableMouseWheel(true)
  f:SetScript("OnMouseWheel", function(_, delta) offset = math.max(0, offset - delta * 3); refresh() end)
  local title = f:CreateFontString(nil, "OVERLAY", "GameFontNormal")
  title:SetPoint("TOPLEFT", 8, -8)
  title:SetText("Gold Intel: most profitable")
  local close = CreateFrame("Button", nil, f, "UIPanelCloseButton")
  close:SetPoint("TOPRIGHT", 2, 2)
  f.rows = {}
  for i = 1, ROWS do
    local r = CreateFrame("Button", nil, f)
    r:SetSize(268, ROW_H)
    r:SetPoint("TOPLEFT", 6, -30 - (i - 1) * ROW_H)
    r.left = r:CreateFontString(nil, "OVERLAY", "GameFontHighlightSmall")
    r.left:SetPoint("LEFT", 2, 0)
    r.left:SetWidth(170)
    r.left:SetJustifyH("LEFT")
    r.right = r:CreateFontString(nil, "OVERLAY", "GameFontHighlightSmall")
    r.right:SetPoint("RIGHT", -2, 0)
    r:SetScript("OnClick", function(self)
      if not self.data then return end
      selected = self.data.id
      if C_TradeSkillUI.OpenRecipe then pcall(C_TradeSkillUI.OpenRecipe, self.data.id) end
      refresh()
    end)
    r:SetScript("OnEnter", function(self)
      if not self.data then return end
      GameTooltip:SetOwner(self, "ANCHOR_LEFT")
      GameTooltip:AddLine(self.data.name)
      GameTooltip:AddDoubleLine("Materials", ns.money(self.data.cost), 0.8, 0.8, 0.8, 1, 1, 1)
      GameTooltip:AddDoubleLine("Profit after AH cut", ns.money(self.data.profit), 0.8, 0.8, 0.8, 1, 1, 1)
      GameTooltip:AddLine("Click to open the recipe", 0.6, 0.8, 1)
      GameTooltip:Show()
    end)
    r:SetScript("OnLeave", function() GameTooltip:Hide() end)
    f.rows[i] = r
  end
  f.selected = f:CreateFontString(nil, "OVERLAY", "GameFontHighlightSmall")
  f.selected:SetPoint("BOTTOMLEFT", 8, 10)
  f.selected:SetPoint("RIGHT", -8, 0)
  f.selected:SetJustifyH("LEFT")
  panel = f
  return f
end

local function show()
  if not GoldIntelDB.settings.profPanel then return end
  local f = build()
  if host() and f:GetParent() ~= host() then f:SetParent(host()) end
  f:Show()
  refresh()
end

ns.on("TRADE_SKILL_SHOW", function() C_Timer.After(0.3, show) end)
ns.on("TRADE_SKILL_LIST_UPDATE", function() if panel and panel:IsShown() then refresh() end end)
ns.on("TRADE_SKILL_CLOSE", function() if panel then panel:Hide() end end)

-- The selected recipe in Blizzard's list (newer clients announce it through EventRegistry).
local function findRecipeID(v, depth)
  depth = depth or 0
  if type(v) ~= "table" or depth > 3 then return nil end
  if type(v.recipeID) == "number" then return v.recipeID end
  for _, k in ipairs({ "data", "recipeInfo", "elementData" }) do
    local r = findRecipeID(v[k], depth + 1)
    if r then return r end
  end
  return nil
end
if EventRegistry and EventRegistry.RegisterCallback then
  pcall(function()
    EventRegistry:RegisterCallback("ProfessionsRecipeList.SelectionChanged", function(_, ...)
      for i = 1, select("#", ...) do
        local id = findRecipeID((select(i, ...)))
        if id then selected = id; refresh(); return end
      end
    end, ns)
  end)
end

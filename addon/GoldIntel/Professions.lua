-- Profit in the profession window: a panel beside it listing your recipes by profit (cost and
-- profit from the Gold Intel app at your faction's house), plus the selected recipe's numbers.
-- Click a row to open that recipe.
local _, ns = ...
local D = ns.data

local panel, selected = nil, nil

-- Pure: profitable-first rows for the given recipe ids (only those the app has prices for).
-- names: optional recipeID -> name already read (saves a second GetRecipeInfo pass).
function ns.profRows(recipeIDs, names)
  local rows = {}
  for _, rid in ipairs(recipeIDs or {}) do
    local r = D.recipe(rid, D.playerKind())
    if r then
      local name = names and names[rid]
      if not name then
        local ok, info = pcall(C_TradeSkillUI.GetRecipeInfo, rid)
        name = ok and type(info) == "table" and info.name or ("recipe " .. rid)
      end
      rows[#rows + 1] = { id = rid, name = name, cost = r.cost, profit = r.profit }
    end
  end
  table.sort(rows, function(a, b) return a.profit > b.profit end)
  return rows
end

local function learnedIDs()
  local ok, ids = pcall(C_TradeSkillUI.GetAllRecipeIDs)
  if not ok or type(ids) ~= "table" then return {}, {} end
  local out, names = {}, {}
  for _, id in ipairs(ids) do
    local okI, info = pcall(C_TradeSkillUI.GetRecipeInfo, id)
    if okI and type(info) == "table" and info.learned then out[#out + 1] = id; names[id] = info.name end
  end
  return out, names
end

local function host() return ProfessionsFrame or TradeSkillFrame end

local function refresh()
  if not panel or not panel:IsShown() then return end
  local C = ns.ui.C
  local rows = ns.profRows(learnedIDs())      -- (ids, names): one GetRecipeInfo pass
  local list = {}
  for _, d in ipairs(rows) do
    local r = D.recipe(d.id, D.playerKind())
    -- the app's confidence in the craft (its weakest price leg), when the file has it
    local badge = r and r.conf and ns.trustBadge({ conf = r.conf, age = r.age, basis = r.basis, vd = r.vd }) or ""
    local why = r and r.flags and D.why(r.flags) or ""
    list[#list + 1] = { id = r and r.out ~= 0 and r.out or nil, left = ((r and r.vd and r.vd ~= "ok") and "~ " or "") .. d.name,
      right = ns.ui.hex(d.profit >= 0 and C.good or C.bad) .. (d.profit >= 0 and "+" or "") .. ns.money(d.profit) .. "|r"
        .. (badge ~= "" and ("  " .. badge) or ""),
      tip = { "Materials: " .. ns.money(d.cost), "Profit after the AH cut: " .. ns.money(d.profit),
              why ~= "" and ("Caution: " .. why) or nil },
      hint = "Click to open the recipe", recipe = d.id }
  end
  panel.list:SetRows(list, true)
  panel.list:SetEmptyText(D.ok() and "No priced recipes for this profession yet." or "No price data yet: let the app run, then Save now.")
  local sel = selected and D.recipe(selected, D.playerKind())
  if sel then
    panel.selected:SetText("Selected recipe:  cost " .. ns.money(sel.cost) .. "   ·   profit " ..
      ns.ui.hex(sel.profit >= 0 and C.good or C.bad) .. ns.money(sel.profit) .. "|r")
  else
    local age = D.age(D.playerKind())
    panel.selected:SetText(age and ("Prices from " .. ns.ago(age) .. ", your faction's AH") or "")
  end
end
ns.refreshProfPanel = refresh

local function build()
  if panel then return panel end
  local ui = ns.ui
  local f = ui.window("GoldIntelProfPanel", host() or UIParent, 300, 420, "Most profitable", { movable = false, escape = false,
    win = { label = "Profession panel", minW = 240, minH = 240, maxW = 640, maxH = 1000, anchored = function() return true end,
            onSized = function() if panel and panel:IsShown() then ns.placeProfPanel() end end } })
  f:SetPoint("CENTER")
  f.list = ui.list(f.body, 26, { onClick = function(d)
    selected = d.recipe
    if C_TradeSkillUI.OpenRecipe then pcall(C_TradeSkillUI.OpenRecipe, d.recipe) end
    refresh()
  end })
  f.list:SetPoint("TOPLEFT")
  f.list:SetPoint("BOTTOMRIGHT", 0, 30)
  f.selected = ui.text(f.body, "small", ui.C.text)
  f.selected:SetPoint("BOTTOMLEFT", 2, 6)
  f.selected:SetPoint("RIGHT", -16, 0)              -- clear of the resize grip
  f.selected:SetWordWrap(false)
  panel = f
  return f
end

local function show()
  if not GoldIntelDB.settings.profPanel then return end
  local f = build()
  if host() and f:GetParent() ~= host() then f:SetParent(host()) end
  -- beside the profession window on the side with room (its left on a narrow screen; GI-038, C-09)
  ns.placeProfPanel()
  f:Show()
  refresh()
end
-- beside the host on the side with room for the panel at its own size and scale
function ns.placeProfPanel()
  local f, h = panel, host()
  if not (f and h) then return end
  local okW, w = pcall(function() return f:GetWidth() end)
  local side = ns.ui.sideWithRoom(h, okW and tonumber(w) or 300, ns.windows and ns.windows.scale("GoldIntelProfPanel") or 1)
  f:ClearAllPoints()
  if side == "left" then f:SetPoint("TOPRIGHT", h, "TOPLEFT", -4, -24) else f:SetPoint("TOPLEFT", h, "TOPRIGHT", 4, -24) end
  f.side = side or "right"
end

ns.on("TRADE_SKILL_SHOW", function() C_Timer.After(0.3, show) end)
-- TRADE_SKILL_LIST_UPDATE comes in bursts: one refresh 0.3 s after the first (GI-074)
local refreshSoon = ns.coalesce(function() if panel and panel:IsShown() then refresh() end end, 0.3)
ns.on("TRADE_SKILL_LIST_UPDATE", refreshSoon)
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

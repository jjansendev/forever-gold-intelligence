-- Profit in the profession window: a panel beside it listing your recipes by profit (cost and
-- profit from the Gold Intel app at your faction's house), plus the selected recipe's numbers.
-- Click a row to open that recipe.
-- CraftProfit-style (0.27): a recipe the app hasn't priced is worked out in game from your saved recipe data
-- (reagents, output) and the prices known here (ns.recipeBreakdown); hovering a row shows the breakdown (each
-- reagent's price and where it comes from, craft cost, sale value, net after the cut, vendor value, sales a day);
-- and each recipe row of Blizzard's profession list gets a profit tag (modern profession window only;
-- feature-detected, NOT verified on the Forever client).
local _, ns = ...
local D = ns.data

local panel, selected = nil, nil

-- A reagent's unit price here and where it comes from: the cheapest of a vendor that sells it (D.vendorBuy), the
-- app's price at this house (lowest listed, else market value) and, when the app has none, the one kept from
-- Auctionator's scans at this house (never Auctionator's live API price: it has no house).
-- nil when nothing is known: never 0.
-- Third result: the age in seconds of an auction price (nil for a vendor price, or when the app's age is unknown).
-- Every auction price names its age in the label: the app's ("AH, 20 h ago": the item's own age when the file has
-- it, else the file's time for this house), a live search's ("your search, 3 min ago"), a kept scan's ("your
-- Auctionator scan, 2 h ago"). appLabel is for the app's own values (e.mv too); only e.min can be a live search's.
local function appLabel(e, kind)
  local age = D.rowAge(e.ag, kind)
  return "AH, " .. (age and ns.ago(age) or "age unknown"), age
end
local function lowestLabel(e, kind)
  if e.min and e.minLive and e.minT then return "your search, " .. ns.ago(ns.now() - e.minT), ns.now() - e.minT end
  return appLabel(e, kind)
end
function ns.reagentPrice(itemID, kind)
  local best, src, age
  local e = D.item(itemID, kind)
  local ah = e and (e.min or e.mv)
  if ah then best = ah; src, age = lowestLabel(e, kind) end
  -- a kept price counts only up to 12 h old (D.LIVE_MAX), and its age is in the label; older is no price at all
  local atr, atrAge = nil, nil
  if ns.auctionatorNewer then atr, atrAge = ns.auctionatorNewer(itemID, kind) end    -- newer than the app's prices
  if atr then best, src, age = atr, "your Auctionator scan, " .. ns.ago(atrAge), atrAge end
  if not best and ns.auctionatorKept then                       -- the app has none: this house's kept price
    local p, a = ns.auctionatorKept(itemID, kind, D.LIVE_MAX)
    if p then best, src, age = p, "your Auctionator scan, " .. ns.ago(a), a end
  end
  local vb = D.vendorBuy(itemID)
  if vb and vb > 0 and (not best or vb < best) then best, src, age = vb, "vendor", nil end
  return best, src, age
end

-- One recipe worked out in game at house `kind`, from your saved recipe (reagents, output, quantity made) and the
-- prices above: { lines = { {id, q, unit, total, src} }, cost (nil when a reagent has no price), out, qty, value
-- (one output, the app's market value, else Auctionator's), valueSrc, net (all outputs after the cut), vendor (what a
-- vendor pays for them), profit (net - cost; nil when incomplete), dpd (estimated sales a day) }. nil without the
-- recipe's data (open the profession window once, then save).
function ns.recipeBreakdown(rid, kind)
  kind = kind or D.playerKind()
  local c = ns.char and ns.char()
  local rec = c and type(c.recipes) == "table" and (c.recipes[rid] or c.recipes[tostring(rid)])
  if type(rec) ~= "table" or type(rec.reagents) ~= "table" or #rec.reagents == 0 then return nil end
  -- usesKept: some price here is from the kept scan. fresh: every auction price here (the app's too) is at most 12 h
  -- old: only then is the estimate a better word than the app's own profit
  local lines, cost, complete, usesKept, fresh = {}, 0, true, false, true
  for _, rg in ipairs(rec.reagents) do
    local id, q = tonumber(rg[1]), tonumber(rg[2])
    if id and q and q > 0 then
      local u, src, age = ns.reagentPrice(id, kind)
      if src and src:find("^your Auctionator") then usesKept = true end
      if u and src ~= "vendor" and (not age or age > D.LIVE_MAX) then fresh = false end
      lines[#lines + 1] = { id = id, q = q, unit = u, total = u and u * q or nil, src = src }
      if u then cost = cost + u * q else complete = false end
    end
  end
  local out = tonumber(rec.out)
  local qty = ((tonumber(rec.qmin) or 1) + (tonumber(rec.qmax) or tonumber(rec.qmin) or 1)) / 2
  local e = out and D.item(out, kind)
  local value, vsrc, vage = e and e.mv, nil, nil
  if value then vsrc, vage = appLabel(e, kind) end         -- the app's market value: never a live search's age
  -- a kept output price is capped by the same lone-high rule the app's market value is (D.resale: five times the
  -- median): no second rule. With no median known the price stays, labelled as it is.
  local function capped(p, a)
    local label = "your Auctionator scan, " .. ns.ago(a)
    local r = e and e.med and D.resale({ mv = p, med = e.med }, kind)
    if r and r.flags and r.flags.lone_high then return r.value, label .. ", capped at the median" end
    return p, label
  end
  local atrOut, outAge
  if out and ns.auctionatorNewer then atrOut, outAge = ns.auctionatorNewer(out, kind) end
  if atrOut then value, vsrc = capped(atrOut, outAge); vage = outAge end
  if not value and out and ns.auctionatorKept then
    local p, a = ns.auctionatorKept(out, kind, D.LIVE_MAX)
    if p then value, vsrc = capped(p, a); vage = a end
  end
  if value and (not vage or vage > D.LIVE_MAX) then fresh = false end
  local net = value and math.floor(value * qty * (1 - D.cutRate(kind))) or nil
  local cat = out and GoldIntelDB.items and GoldIntelDB.items[out]
  local vend = cat and tonumber(cat.sell)
  return { lines = lines, cost = complete and cost or nil, partial = cost, complete = complete, out = out, qty = qty,
           value = value, valueSrc = vsrc, net = net, vendor = (vend and vend > 0) and math.floor(vend * qty) or nil,
           profit = (complete and net) and (net - cost) or nil, dpd = e and e.dpd or nil,
           usesKept = usesKept or (vsrc ~= nil and vsrc:find("^your Auctionator") ~= nil), fresh = fresh }
end

-- The breakdown as tooltip lines (plain strings)
function ns.breakdownText(b, kind)
  if not b then return {} end
  local t = {}
  for _, l in ipairs(b.lines) do
    t[#t + 1] = string.format("%dx %s: %s", l.q, ns.itemName and ns.itemName(l.id) or ("item " .. l.id),
      l.unit and (ns.money(l.total) .. " (" .. ns.money(l.unit) .. " each, " .. l.src .. ")") or "no price")
  end
  t[#t + 1] = "Craft cost: " .. (b.cost and ns.money(b.cost) or "unknown (a reagent has no price)")
  if b.value then
    t[#t + 1] = string.format("Sells for: %s%s (%s)", ns.money(math.floor(b.value * b.qty)), b.qty ~= 1 and (" for " .. b.qty) or "", b.valueSrc)
    t[#t + 1] = "Net after the " .. D.cutLabel(kind or D.playerKind()) .. " cut: " .. ns.money(b.net)
  else
    t[#t + 1] = "Sells for: no price for the output here"
  end
  if b.vendor then t[#t + 1] = "Vendor pays: " .. ns.money(b.vendor) end
  if b.dpd then t[#t + 1] = string.format("Est. sales: ~%s/day (estimate)", b.dpd >= 10 and math.floor(b.dpd + 0.5) or b.dpd) end
  if b.profit then t[#t + 1] = "Profit if it sells: " .. ns.ui.pnl(b.profit) end
  return t
end

-- The profit to show for a recipe: the app's (crafting/profit.py: deposit risk and sell chance included) when the
-- file has it, else the in-game breakdown's (est = true). nil when neither knows.
function ns.recipeProfit(rid, kind)
  kind = kind or D.playerKind()
  local r = D.recipe(rid, kind)
  -- the in-game breakdown comes first only when a price in it really came from your kept Auctionator scan (newer than
  -- the app's, within 12 h): not because the record as a whole is newer (a search of an unrelated item says nothing
  -- about this recipe)
  -- and every auction price in it (the app's too) is at most 12 h old: a breakdown that blends a 5-minute scan price
  -- with 5-day-old app prices is not newer information, so then the app's profit stands
  local kept = type(GoldIntelDB.atr) == "table" and GoldIntelDB.atr[kind]
  local b
  if type(kept) == "table" and type(kept.ts) == "table" then
    b = ns.recipeBreakdown(rid, kind)
    if b and b.usesKept and b.fresh and b.profit then return b.profit, true, b.cost end
  end
  if r then return r.profit, false, r.cost end
  b = b or ns.recipeBreakdown(rid, kind)               -- the app has none: the estimate, its ages shown in the labels
  if b and b.profit then return b.profit, true, b.cost end
  return nil
end

-- Pure: profitable-first rows for the given recipe ids (the app's price, else the in-game breakdown's).
-- names: optional recipeID -> name already read (saves a second GetRecipeInfo pass).
function ns.profRows(recipeIDs, names)
  local rows = {}
  for _, rid in ipairs(recipeIDs or {}) do
    local profit, est, cost = ns.recipeProfit(rid)
    if profit then
      local name = names and names[rid]
      if not name then
        local ok, info = pcall(C_TradeSkillUI.GetRecipeInfo, rid)
        name = ok and type(info) == "table" and info.name or ("recipe " .. rid)
      end
      rows[#rows + 1] = { id = rid, name = name, cost = cost, profit = profit, est = est }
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
    local app = D.recipe(d.id, D.playerKind())
    -- an estimate row (d.est) is not the app's number: it shows none of the app's confidence, caution or its cost
    local r = (not d.est) and app or nil
    -- the app's confidence in the craft (its weakest price leg), when the file has it
    local badge = r and r.conf and ns.trustBadge({ conf = r.conf, age = r.age, basis = r.basis, vd = r.vd }) or ""
    local why = r and r.flags and D.why(r.flags) or ""
    local tip = r and { "Materials: " .. ns.money(d.cost), "Profit after the AH cut: " .. ns.ui.pnl(d.profit),
              why ~= "" and ("Caution: " .. why) or nil } or { app and "Worked out in game from newer scan prices than the app's:"
                or "Worked out in game (the app hasn't priced it):" }
    for _, line in ipairs(ns.breakdownText(ns.recipeBreakdown(d.id), D.playerKind())) do tip[#tip + 1] = line end
    list[#list + 1] = { id = app and app.out ~= 0 and app.out or nil, left = (((r and r.vd and r.vd ~= "ok") or d.est) and "~ " or "") .. d.name,
      right = ns.ui.pnl(d.profit)
        .. (badge ~= "" and ("  " .. badge) or "") .. (d.est and ("  " .. ns.ui.hex(C.muted) .. "est.|r") or ""),
      tip = tip, hint = "Click to open the recipe", recipe = d.id }
  end
  panel.list:SetRows(list, true)
  panel.list:SetEmptyText(D.ok() and "No priced recipes for this profession yet." or "No price data yet: let the app run, then Save now.")
  local selProfit, selEst, selCost = nil, nil, nil
  if selected then selProfit, selEst, selCost = ns.recipeProfit(selected) end
  if selProfit then
    panel.selected:SetText("Selected recipe:  cost " .. (selCost and ns.money(selCost) or "?") .. "   ·   profit " ..
      ns.ui.pnl(selProfit) .. (selEst and " (est. in game)" or ""))
  else
    local age = D.age(D.playerKind())
    panel.selected:SetText(age and ("Prices from " .. ns.ago(age) .. ", your faction's AH" .. D.creditSuffix()) or "")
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
  f.list = ui.list(f.body, ui.ROW_H, { onClick = function(d)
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

-- ── profit tags on Blizzard's recipe rows (modern profession window; feature-detected) ──
local tagged = setmetatable({}, { __mode = "k" })
function ns.tagRecipeRow(row, node)
  if type(row) ~= "table" or type(row.CreateFontString) ~= "function" then return end
  local tag = tagged[row]
  if not GoldIntelDB.settings.profTags then if tag then tag:SetText("") end return tag end
  local data = node and type(node.GetData) == "function" and node:GetData() or nil
  local info = type(data) == "table" and (data.recipeInfo or data) or nil
  local rid = type(info) == "table" and tonumber(info.recipeID) or nil
  local profit, est = nil, nil
  if rid then profit, est = ns.recipeProfit(rid) end
  if not tag then
    tag = row:CreateFontString(nil, "OVERLAY", "GameFontHighlightSmall")
    tag:SetPoint("RIGHT", row, "RIGHT", -20, 0)
    tagged[row] = tag
  end
  tag:SetText(profit and ((est and "~" or "") .. ns.ui.pnl(profit)) or "")
  return tag
end
local hooked = false
function ns.hookRecipeRows()
  if hooked then return true end
  local mixin = _G.ProfessionsRecipeListRecipeMixin
  if type(mixin) == "table" and type(mixin.Init) == "function" and hooksecurefunc then
    hooked = pcall(hooksecurefunc, mixin, "Init", function(row, node) pcall(ns.tagRecipeRow, row, node) end) and true or false
  end
  return hooked
end
ns.on("ADDON_LOADED", function(_, name) if name == "Blizzard_Professions" then ns.hookRecipeRows() end end)

ns.on("TRADE_SKILL_SHOW", function() ns.hookRecipeRows(); C_Timer.After(0.3, show) end)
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

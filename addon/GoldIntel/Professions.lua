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
-- (one output, the app's price to sell at, else Auctionator's), valueSrc, net (all outputs after the cut), vendor (what a
-- vendor pays for them), ifSells (net - cost; nil when incomplete), profit (the same with the app's sell chance in it), dpd (estimated sales a day) }. nil without the
-- recipe's data (open the profession window once, then save).
function ns.recipeBreakdown(rid, kind)
  kind = kind or D.playerKind()
  local c = ns.char and ns.char()
  local rec = c and type(c.recipes) == "table" and (c.recipes[rid] or c.recipes[tostring(rid)])
  if type(rec) ~= "table" or type(rec.reagents) ~= "table" or #rec.reagents == 0 then return nil end
  -- usesKept: some price here is from the kept scan. fresh: every auction price here (the app's too) is at most 12 h
  -- old: only then is the estimate a better word than the app's own profit
  -- oldest: the age in seconds of the oldest auction price used
  -- noAge: an auction price whose age isn't known is in it
  local lines, cost, complete, usesKept, fresh, oldest, noAge = {}, 0, true, false, true, nil, false
  local usesOwn = false                  -- a price from your own search this session: newer than the app's file too
  for _, rg in ipairs(rec.reagents) do
    local id, q = tonumber(rg[1]), tonumber(rg[2])
    if id and q and q > 0 then
      local u, src, age = ns.reagentPrice(id, kind)
      if src and src:find("^your Auctionator") then usesKept = true elseif src and src:find("^your search") then usesOwn = true end
      if u and src ~= "vendor" and (not age or age > D.LIVE_MAX) then fresh = false end
      if u and age then oldest = math.max(oldest or 0, age) elseif u and src ~= "vendor" then noAge = true end
      lines[#lines + 1] = { id = id, q = q, unit = u, total = u and u * q or nil, src = src, age = age }
      if u then cost = cost + u * q else complete = false end
    end
  end
  local out = tonumber(rec.out)
  local qty = ((tonumber(rec.qmin) or 1) + (tonumber(rec.qmax) or tonumber(rec.qmin) or 1)) / 2
  local e = out and D.item(out, kind)
  -- the app's price to sell at (D.resale: the market value, capped when one lone listing is far above the usual price)
  local rs = e and D.resale(e, kind) or nil
  local appValue = rs and rs.value or nil                        -- from a median too, when none is listed: for `sell` below
  local value, vsrc, vage = e and e.mv and appValue or nil, nil, nil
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
  -- your own search of the output since then (or in the last 15 minutes) saw it cheaper: nobody pays more than that
  if value and e and e.minLive and e.minT and e.min and e.min < value then
    local a = ns.now() - e.minT
    if a <= D.LIVE_MAX and (not vage or a < vage or a <= (ns.CHECK_AGE or 900)) then
      value, vage = e.min, a
      vsrc = "your search, " .. ns.ago(a)
      usesOwn = true
    end
  end
  if value and (not vage or vage > D.LIVE_MAX) then fresh = false end
  if value and vage then oldest = math.max(oldest or 0, vage) elseif value then noAge = true end
  local net = value and math.floor(value * qty * (1 - D.cutRate(kind))) or nil
  -- The app's craft profit is an expectation: the unsold share and the deposit are taken off. What that leaves of a full
  -- sale at the app's own price (sell, 0 .. 1) is taken off here too, or a slow seller the app scores as a loss would
  -- rank as a top craft. Without the app's number it isn't known (sell = nil): the profit is then "if it sells".
  local sell
  local app = D.recipe(rid, kind)
  local full = app and appValue and math.floor(appValue * qty * (1 - D.cutRate(kind))) or 0
  if net and app and app.profit and app.cost and full > 0 then sell = math.max(0, math.min(1, (app.profit + app.cost) / full)) end
  local expect = net and math.floor(net * (sell or 1) + 1e-6) or nil
  local cat = out and GoldIntelDB.items and GoldIntelDB.items[out]
  local vend = cat and tonumber(cat.sell)
  return { lines = lines, cost = complete and cost or nil, partial = cost, complete = complete, out = out, qty = qty,
           value = value, valueSrc = vsrc, net = net, vendor = (vend and vend > 0) and math.floor(vend * qty) or nil,
           sell = sell, expect = expect, ifSells = (complete and net) and (net - cost) or nil,
           profit = (complete and expect) and (expect - cost) or nil, noAge = noAge, dpd = e and e.dpd or nil,
           usesKept = usesKept or (vsrc ~= nil and vsrc:find("^your Auctionator") ~= nil), usesOwn = usesOwn, fresh = fresh, age = oldest }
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
  if b.ifSells then t[#t + 1] = "Profit if it sells: " .. ns.ui.pnl(b.ifSells) end
  if b.profit and b.sell then
    t[#t + 1] = string.format("Expected profit: %s (estimate: the app expects %d%% of the sale after unsold items and the deposit)",
      ns.ui.pnl(b.profit), math.floor(b.sell * 100 + 0.5))
  elseif b.profit then
    t[#t + 1] = "Not counted: the deposit, and the chance that it doesn't sell (the app has no number for this recipe)"
  end
  if b.cost then t[#t + 1] = "Priced at the cheapest listings: a bigger batch, or paying up to the cart's limits, costs more." end
  return t
end

-- The profit to show for a recipe: the app's (crafting/profit.py: deposit risk and sell chance included) when the
-- file has it, else the in-game breakdown's (est = true). nil when neither knows. Returns profit, est, cost and, for an
-- estimate, the breakdown. The profession window, the Crafting tab and the tooltips all ask here, so they agree.
function ns.recipeProfit(rid, kind)
  kind = kind or D.playerKind()
  local r = D.recipe(rid, kind)
  -- the in-game breakdown comes first only when a price in it really came from your kept Auctionator scan or your own
  -- search of it (newer than the app's, within 12 h): not because the record as a whole is newer (a search of an unrelated item says nothing
  -- about this recipe)
  -- and every auction price in it (the app's too) is at most 12 h old: a breakdown that blends a 5-minute scan price
  -- with 5-day-old app prices is not newer information, so then the app's profit stands
  local kept = type(GoldIntelDB.atr) == "table" and GoldIntelDB.atr[kind]
  local b
  if (type(kept) == "table" and type(kept.ts) == "table") or (ns.live and next(ns.live.min)) then
    b = ns.recipeBreakdown(rid, kind)
    if b and (b.usesKept or b.usesOwn) and b.fresh and b.profit then return b.profit, true, b.cost, b end
  end
  if r then return r.profit, false, r.cost end
  b = b or ns.recipeBreakdown(rid, kind)               -- the app has none: the estimate, its ages shown in the labels
  if b and b.profit then return b.profit, true, b.cost, b end
  return nil
end

-- ── a recipe's materials to the cart ────────────────────────────────────────
-- A breakdown's reagents as the app writes a craft's: { item, quantity, price limit, how }, how 0 = AH, 1 = vendor, 2 = make it first; and
-- the items with no known price. The limit on an AH price is the app's rule (ingame/crafting.py HEADROOM: 5% over).
local HEADROOM = 1.05
function ns.breakdownMats(b)
  local mats, unpriced, made = {}, {}, {}
  local c = ns.char and ns.char()
  for _, rec in pairs(c and type(c.recipes) == "table" and c.recipes or {}) do
    if type(rec) == "table" and tonumber(rec.out) then made[tonumber(rec.out)] = true end
  end
  for _, l in ipairs(b and b.lines or {}) do
    -- no price: a part one of your own recipes makes (how 2, no limit), else nothing is known about it
    if not l.unit and made[l.id] then mats[#mats + 1] = { l.id, l.q, nil, 2 }
    elseif not l.unit then unpriced[#unpriced + 1] = l.id
    elseif l.src == "vendor" then mats[#mats + 1] = { l.id, l.q, l.unit, 1 }
    else mats[#mats + 1] = { l.id, l.q, math.ceil(l.unit * HEADROOM - 1e-6), 0, age = l.age or math.huge } end
  end
  return mats, unpriced
end

-- The materials behind the profit shown for a recipe: the estimate's own, else the app's, else the saved recipe's
function ns.recipeMats(rid, kind)
  kind = kind or D.playerKind()
  local _, est, _, b = ns.recipeProfit(rid, kind)
  if est and b then return ns.breakdownMats(b) end
  local ext = type(GoldIntelData) == "table" and type(GoldIntelData.ext) == "table" and GoldIntelData.ext.crafting
  local h = type(ext) == "table" and ext.v == 1 and type(ext.houses) == "table" and ext.houses[kind]
  for _, r in ipairs(type(h) == "table" and type(h.rows) == "table" and h.rows or {}) do
    if r.rid == rid and type(r.m) == "table" then return r.m, {} end
  end
  local mats, unpriced = ns.breakdownMats(ns.recipeBreakdown(rid, kind))
  return mats, unpriced
end

-- Add q of an item to the cart at house `kind` for a craft, on top of what is planned there (the app's line too, after
-- a /reload: TAB-PAR-005). One line has one limit, shared by every plan on it: the lower one stays, so neither a flip
-- nor another craft ends up paying more than it was worked out at.
function ns.cartAddForCraft(id, q, max, kind)
  local line = ns.cartLineFor(id, kind)
  local have = line and line.q or 0
  -- a line already bought in full has nothing left for its old limit to protect
  local was = line and ns.cartLeft(line) > 0 and tonumber(line.max) or 0
  if was > 0 and max and max ~= was then
    local low = math.min(was, max)
    ns.print(string.format("%s was already in your cart at up to %s each; this craft allows %s. The lower limit, %s, is kept for both.",
      ns.itemName(id), ns.money(was), ns.money(max), ns.money(low)))
    max = low
  end
  return ns.cartAddLocal(id, have + q, max, kind, "craft")        -- labelled Crafting materials
end

-- A cart limit for a material a vendor also sells: never more than the vendor's price (buying it there is the fallback).
-- `max` unchanged when no vendor sells it; nil only when neither is known.
function ns.vendorCap(id, max)
  local vb = D.vendorBuy(id)
  if type(vb) == "number" and vb > 0 and (not max or max > vb) then return vb end
  return max
end

-- Add `times` crafts' materials to the cart at house `kind`, on top of what it already plans there. Materials a vendor
-- sells go in too, at up to the vendor's price (the AH is sometimes cheaper; else buy them from the vendor), and no AH
-- line pays more than a vendor would. Parts to make first and materials with no known price (a line without a limit
-- could buy at any price) are said in chat instead. No AH request. Returns how many lines were added or raised.
function ns.craftMatsToCart(name, mats, unpriced, times, kind)
  local buy, vendor, make, none, old = 0, {}, {}, {}, {}
  for _, m in ipairs(mats or {}) do
    local id, q, max, how = m[1], m[2] * times, ns.vendorCap(m[1], m[3]), m[4]
    if how == 1 and q > 0 then
      vendor[#vendor + 1] = q .. "x " .. ns.itemName(id)
      if max then ns.cartAddForCraft(id, q, max, kind); buy = buy + 1 end
    elseif how == 2 then make[#make + 1] = q .. "x " .. ns.itemName(id)
    elseif q > 0 then
      ns.cartAddForCraft(id, q, max, kind)
      if m.age and m.age > D.LIVE_MAX then old[#old + 1] = ns.itemName(id) .. " (" .. (m.age < math.huge and ns.ago(m.age) or "age unknown") .. ")" end
      buy = buy + 1
    end
  end
  for _, id in ipairs(unpriced or {}) do none[#none + 1] = ns.itemName(id) end
  if #vendor > 0 then ns.print("Vendor materials for " .. times .. "x " .. name .. ", in your cart at up to the vendor's price; if the AH has none that cheap, buy them from a vendor (then remove their cart lines): " .. table.concat(vendor, ", ")) end
  if #make > 0 then ns.print("Make these yourself first: " .. table.concat(make, ", ")) end
  if #old > 0 then ns.print("Limits set from old prices, check them first: " .. table.concat(old, ", ")) end
  if #none > 0 then ns.print("Not added, no current price known for them here: " .. table.concat(none, ", ")) end
  if buy == 0 and #vendor == 0 and #make == 0 and #none == 0 then ns.print(name .. ": no materials to buy.") end
  return buy
end

-- The right-click menu of a recipe in the profession window (Blizzard's list and the Gold Intel panel)
function ns.recipeMenu(rid, name, passive)
  local kind = D.playerKind()
  local mats, unpriced = ns.recipeMats(rid, kind)
  local items = {}
  if #mats + #unpriced == 0 then
    items[1] = { text = "No saved materials for this recipe yet", disabled = true }
  else
    for _, n in ipairs({ 1, 5, 10, 20 }) do
      items[#items + 1] = { text = "Add materials to cart: " .. n .. (n == 1 and " craft" or " crafts"),
                            onClick = function()
                              if ns.recipeMenuDiag then ns.recipeMenuDiag.clicks = ns.recipeMenuDiag.clicks + 1 end
                              ns.craftMatsToCart(name, mats, unpriced, n, kind)
                            end }
    end
  end
  return ns.ui.menu(nil, items, name, passive)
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
  local home = D.playerKind()
  panel.title:SetText("Most profitable · " .. home:sub(1, 1):upper() .. home:sub(2) .. " AH")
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
      tip = tip, hint = "Click to open the recipe. Right-click: materials to the cart", recipe = d.id, name = d.name }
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
  f.list = ui.list(f.body, ui.ROW_H, { onRightClick = function(d) ns.recipeMenu(d.recipe, d.name) end, onClick = function(d)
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
-- Right-click on a recipe row: the materials menu. The rows are reused while scrolling, so the recipe is read when
-- clicked. OnMouseUp, not OnClick: Blizzard's list sets a row's OnClick itself, and its own right-click menu
-- (favorites) keeps working: if that opened, ours goes under it and doesn't cover it.
local rowRecipe = setmetatable({}, { __mode = "k" })
local function blizzardMenu()
  local ok, m = pcall(function() return Menu.GetManager():GetOpenMenu() end)
  return ok and type(m) == "table" and m or nil
end
local function rowMouseUp(row, button)
  local r = rowRecipe[row]
  if button ~= "RightButton" or not r or not r.id then return end
  if row.IsMouseOver and row:IsMouseOver() == false then return end          -- let go somewhere else
  local id, name = r.id, r.name
  C_Timer.After(0, function()
    local theirs = blizzardMenu()
    local m = ns.recipeMenu(id, name, theirs ~= nil)
    ns.recipeMenuDiag = { blizzard = theirs ~= nil, t = GetTime(), clicks = 0 }
    if theirs then
      -- under Blizzard's, at a fixed place on the screen: never anchored to Blizzard's menu, which a press closes
      -- (its frame is released and moves), taking ours with it before the click lands (in-game report 2026-12-17)
      local ok, x, y = pcall(function()
        local k = theirs:GetEffectiveScale() / UIParent:GetEffectiveScale()
        return theirs:GetLeft() * k, theirs:GetBottom() * k
      end)
      if ok and type(x) == "number" and type(y) == "number" then
        local s = m:GetEffectiveScale() / UIParent:GetEffectiveScale()
        m:ClearAllPoints()
        m:SetPoint("TOPLEFT", UIParent, "BOTTOMLEFT", x / s, (y - 2) / s)
      end
    end
  end)
end
local function noteRow(row, rid, info)
  local r = rowRecipe[row]
  if not r then
    r = {}
    rowRecipe[row] = r
    if type(row.HookScript) == "function" then pcall(row.HookScript, row, "OnMouseUp", rowMouseUp) end
  end
  r.id, r.name = rid, rid and (type(info.name) == "string" and info.name or ("recipe " .. rid)) or nil
end
function ns.tagRecipeRow(row, node)
  if type(row) ~= "table" or type(row.CreateFontString) ~= "function" then return end
  local tag = tagged[row]
  local data = node and type(node.GetData) == "function" and node:GetData() or nil
  local info = type(data) == "table" and (data.recipeInfo or data) or nil
  local rid = type(info) == "table" and tonumber(info.recipeID) or nil
  noteRow(row, rid, info)
  if not GoldIntelDB.settings.profTags then if tag then tag:SetText("") end return tag end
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

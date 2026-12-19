-- Item tooltips: market value, cheapest listing, demand, signal, the Neutral house, crafting and
-- vendor prices from the Gold Intel app's data. Adds lines only; never changes anything else.
-- Hold Shift for a full stack's value.
local _, ns = ...
local D = ns.data

-- the palette (Style.lua): Gold Intel's heading lines in its gold, labels muted, values in the text colour
local PAL = ns.ui.C
local GOLD = PAL.gold
local LABEL, VALUE = PAL.muted, PAL.text
local KIND = { horde = "Horde AH", alliance = "Alliance AH", neutral = "Neutral AH" }

-- Pure: the lines for an item, as { left, right } pairs (right may be nil). Tested offline.
-- A random-suffix item's own prices (GoldIntelData markets[kind].vars, GI-033): the suffix is field 7
-- of the item string ("item:id:enchant:g1:g2:g3:g4:suffix:..."; whether Forever puts it there is C-14).
function ns.variantOf(link)
  if type(link) ~= "string" or ns.isSecret(link) then return nil end
  local s = string.match(link, "item:%-?%d+:[^:]*:[^:]*:[^:]*:[^:]*:[^:]*:(%-?%d+)")
  s = tonumber(s)
  if s and s ~= 0 then return s end
end
function D.variant(itemID, suffix, kind)
  local m = D.market(kind or D.currentKind())
  local v = m and type(m.vars) == "table" and (m.vars[itemID] or m.vars[tostring(itemID)])
  local raw = v and suffix and (v[suffix] or v[tostring(suffix)])
  if type(raw) ~= "string" then return nil end
  local mv, med, days, age = string.match(raw, "^(%d*),(%d*),(%d*),(%d*)")
  return { mv = tonumber(mv), med = tonumber(med), days = tonumber(days), age = tonumber(age) }
end

-- In-game prices for an item the app's file has no current price for, labelled by where they come from:
--   * "Lowest (search)": the cheapest other seller in a search at this AH this visit (Gold Intel's, Blizzard's, or
--     another addon's such as Auctionator's cancel scan: AHPanel.lua summarise), with its age;
--   * "Auctionator price": the price Gold Intel kept from Auctionator's scans or searches at THIS house, with its age.
-- `headed`: a Gold Intel header is already there. Credits stay with the app's block: these are not its prices.
function ns.fallbackLines(itemID, stack, kind, headed)
  local s = GoldIntelDB.settings
  local lines = {}
  local mult = (stack and stack > 1) and stack or 1
  local function amt(c) return ns.money(c * mult) end
  local r = ns.ah and ns.ah.results and ns.ah.results[itemID]
  -- (a price kept from a scan may stand in A.others once the search is over 15 min old: that is not your search's)
  local live = r and r.t and (ns.now() - r.t) < 3600 and not ns.ah.keptAt[itemID] and ns.ah.others and ns.ah.others[itemID] or nil
  -- Auctionator's price only from the kept record of THIS house, with its own age (SPEC-2 A4): its live price API
  -- has no house, so it is never shown here
  local p, age
  if s.tooltipAuctionator and ns.auctionatorKept then p, age = ns.auctionatorKept(itemID, kind) end
  if not live and not p then return lines end
  if not headed then
    table.insert(lines, { "Gold Intel" .. (mult > 1 and (" (x" .. mult .. ")") or ""),
      (KIND[kind] or kind) .. (live and ", search this visit" or (", Auctionator scan " .. ns.ago(age))), header = true })
  end
  if live then table.insert(lines, { "Lowest (search here)", amt(live) .. "  " .. ns.ago(ns.now() - r.t) }) end
  -- over 12 h (D.LIVE_MAX) it is shown with its age and the old badge, and decides nothing: no net from it
  local old = p and age > D.LIVE_MAX
  if p then table.insert(lines, { "Auctionator price", amt(p) .. "  " .. ns.ago(age) .. (old and (" " .. D.BADGE_WARN .. "old|r") or "") }) end
  if s.tooltipNet and (live or (p and not old)) then
    ns.netLines(lines, itemID, kind, live or p, mult, live and "lowest in your search" or ("Auctionator scan " .. ns.ago(age)))
  end
  return lines
end

-- "Net if sold here" and "Deposit" lines for a sale at `price` (per unit) at house `kind`: after the house's cut;
-- the deposit from D.depositFor (your quote, an estimate where the formula fits your deposits, or unknown).
function ns.netLines(lines, itemID, kind, price, mult, basis)
  mult = mult or 1
  local net = math.floor(price * (1 - D.cutRate(kind))) * mult
  table.insert(lines, { "Net if sold here", ns.money(net) .. " (" .. basis .. " less " .. D.cutLabel(kind) .. " cut)" })
  local dep, h, how = D.depositFor(itemID, kind, mult)
  if dep then
    table.insert(lines, { "Deposit" .. (h and (" (" .. h .. " h)") or ""),
      ns.money(dep) .. (how == "estimate" and " est." or " (your quote)") .. ", lost if unsold" })
  elseif how == "unverified" then
    table.insert(lines, { "Deposit", D.BADGE_WARN .. "not known yet|r (learned when you visit the AH)" })
  end
end

function ns.tooltipLines(itemID, stack, link)
  local s = GoldIntelDB.settings
  if not s.tooltip then return {} end
  local kind = D.currentKind()
  -- without the app's file (not written yet, or an old format) the tooltip still shows what is known in game:
  -- a search at the AH this visit (yours, or another addon's such as Auctionator's cancel scan) and Auctionator's
  -- price (ns.fallbackLines, below)
  if not D.ok() then return ns.fallbackLines(itemID, stack, kind) end
  local e = D.item(itemID, kind)
  local lines = {}
  local mult = (stack and stack > 1) and stack or 1
  local function amt(c) if not c then return nil end; return ns.money(c * mult) end
  if e then
    -- the house's newest scan, always (TRU-014); "no current scan" when there is none within 12 h
    local age = D.age(kind)
    local noCur = D.noCurrentScan(kind)
    table.insert(lines, { "Gold Intel" .. (mult > 1 and (" (x" .. mult .. ")") or ""),
                          KIND[kind] .. (age and (", " .. ns.ago(age)) or ", scan time unknown")
                          .. (noCur and (D.BADGE_WARN .. " (no current scan)|r") or "")
                          .. (D.unverified(kind) and (D.BADGE_WARN .. " (unverified house)|r") or ""), header = true })
    if e.mv then
      local n = e.listings and e.flags and e.flags.thin
        and (" (" .. e.listings .. " listing" .. (e.listings == 1 and "" or "s") .. ")") or ""
      if n == "" and not e.trust and e.med and e.mv >= D.LONE_HIGH_RATIO * e.med then n = " (lone high listing?)" end
      table.insert(lines, { "Market value", amt(e.mv) .. n })
    elseif noCur or e.trust then
      table.insert(lines, { "Market value", D.BADGE_WARN .. "no current price|r" })
    end
    if e.min then
      table.insert(lines, { e.minLive and "Lowest (search here)" or "Lowest listed", amt(e.min) })
    end
    if e.med and e.med ~= e.mv then table.insert(lines, { D.medianLabel(e), amt(e.med) }) end
    -- your Auctionator scan, when it is newer than the app's prices here: shown, and used for the net below
    local atr, atrAge
    if s.tooltipAuctionator and ns.auctionatorNewer then atr, atrAge = ns.auctionatorNewer(itemID, kind) end
    if atr then table.insert(lines, { "Your Auctionator scan", amt(atr) .. "  " .. ns.ago(atrAge) }) end
    -- selling it here: what a sale at the market value leaves after this house's cut, and the deposit at risk
    -- (your own search of it here comes before the app's older market value)
    local own = not atr and e.minLive and e.minT and e.min or nil
    if s.tooltipNet and (atr or own or e.mv or e.min) then
      ns.netLines(lines, itemID, kind, atr or own or e.mv or e.min, mult, atr and ("your Auctionator scan " .. ns.ago(atrAge))
        or own and ("your search " .. ns.ago(ns.now() - e.minT)) or (e.mv and "market value" or "lowest listed"))
    end
    local r = D.resale(e, kind)
    if r and (r.value ~= e.mv or (r.trust and r.vd ~= "ok")) then
      table.insert(lines, { "Resale value", ((r.trust and r.vd ~= "ok") and "~" or "") .. amt(r.value) })
    end
    if r and r.vd == "no" and r.why ~= "" then
      table.insert(lines, { "Caution", D.BADGE_BAD .. r.why .. ": no resale advice|r" })
    end
    if e.trust then
      table.insert(lines, { "Confidence", (ns.trustBadge({ conf = e.conf, age = D.rowAge(e.ag, kind), basis = e.basis, vd = e.vd })) })
    end
    if s.tooltipDemand and e.dpd then
      local d = e.dpd >= 10 and tostring(math.floor(e.dpd + 0.5)) or tostring(e.dpd)
      if e.lo then
        local lo = e.lo >= 10 and tostring(math.floor(e.lo + 0.5)) or tostring(e.lo)
        table.insert(lines, { "Est. sales", string.format("~%s/day (at least ~%s%s)", d, lo, e.dt and (", trust " .. e.dt) or "") })
      else
        table.insert(lines, { "Est. sales", string.format("~%s/day (estimate)", d) })
      end
    end
    if e.sig and D.SIGNALS[e.sig] then table.insert(lines, { "Signal", D.SIGNALS[e.sig] }) end
  end
  -- a demand jump at this house (the app's estimate; it can be sellers reposting, the app's page says so)
  if s.tooltipDemand then
    local j = D.demandJump(itemID, kind)
    if j then table.insert(lines, { "Demand rising (est.)", D.demandText(j) }) end
  end
  if not e or not (e.mv or e.min) then
    -- no current app price for it: what is known in game (a search this visit, Auctionator's last scan)
    local add = ns.fallbackLines(itemID, stack, kind, #lines > 0)
    for _, l in ipairs(add) do table.insert(lines, l) end
  end
  if s.tooltipDisenchant then
    -- what it disenchants into: "DE: 1-2 Strange Dust 75% · Lesser Magic Essence 20%" and the expected value
    -- after the cut with the rates used (your own per band where the app has enough of them): an average
    local de = D.disenchant(itemID, kind)
    if de then
      if #lines == 0 then table.insert(lines, { "Gold Intel", "", header = true }) end
      local mats = D.deMatsText(de.detail, 2)
      table.insert(lines, { "DE" .. (mats ~= "" and (": " .. mats) or ""),
                            "~" .. amt(de.net) .. " (" .. D.deRatesLabel(de.src, de.n) .. ")" })
    end
  end
  if s.tooltipVerdict and (e or (GoldIntelDB.items[itemID] or {}).sell) then
    local v = D.verdict(itemID, kind)
    if v and (e or not v.auction) then
      if #lines == 0 then table.insert(lines, { "Gold Intel", "", header = true }) end
      table.insert(lines, { "Verdict", v.text })
    end
  end
  if s.tooltipNeutral then
    -- the other house: Neutral when you're at your faction's, your faction's when you're at Neutral,
    -- with what one unit makes there after its cut if you bought it at the cheapest listing here
    local other = kind == "neutral" and D.playerKind() or "neutral"
    local n = D.item(itemID, other)
    if n and (n.min or n.mv) then
      if #lines == 0 then table.insert(lines, { "Gold Intel", "", header = true }) end
      table.insert(lines, { KIND[other] or other, amt(n.min or n.mv) .. (n.min and "" or " (value)") })
      -- what it sells for there: the app's resale value and verdict for that house (GI-004)
      local r = D.resale(n, other)
      local buy = e and e.min
      if r and buy then
        local net = math.floor(r.value * (1 - D.cutRate(other)) - buy)
        if net > 0 and r.vd == "no" then
          table.insert(lines, { "Flip there", D.BADGE_BAD .. "not advised: " .. (r.why ~= "" and r.why or "low confidence") .. "|r" })
        elseif net > 0 then
          local c = r.trust and r.vd == "caution"
          table.insert(lines, { "Flip there", (c and "~" or "") .. "+" .. amt(net)
            .. string.format(" (%d%%)", math.floor(net / buy * 100)) .. ((c and r.why ~= "") and (" " .. r.why) or "") })
        end
      end
    end
  end
  if s.tooltipCraft then
    local c = D.craftFor(itemID, kind)
    if c then
      if #lines == 0 then table.insert(lines, { "Gold Intel", "", header = true }) end
      local p, est, cost = ns.recipeProfit(c.recipeID, kind)           -- as the profession window and the Crafting tab show it
      if not est then p, cost = c.profit, c.cost end
      table.insert(lines, { "Craft cost", ns.money(cost) .. "  (profit " .. (est and "~" or "") .. ns.ui.pnl(p) .. ")" })
    end
  end
  local suffix = ns.variantOf(link)
  local v = suffix and D.variant(itemID, suffix)
  if v and v.mv then
    if #lines == 0 then table.insert(lines, { "Gold Intel", "", header = true }) end
    table.insert(lines, { "This variant", amt(v.mv) .. (v.med and v.med ~= v.mv and ("  (median " .. amt(v.med) .. ", "
      .. (v.days or 0) .. " day" .. (v.days == 1 and "" or "s") .. ")") or "")
      .. ((v.age or 0) > 0 and ("  " .. D.BADGE_WARN .. v.age .. "d old|r") or "") })
  end
  if ns.cartPurpose then
    local g, label = ns.cartPurpose(itemID)
    if g == "disenchant" then
      if #lines == 0 then table.insert(lines, { "Gold Intel", "", header = true }) end
      local held = ns.deReserved and ns.deReserved(itemID) or 0
      table.insert(lines, { "Your cart", D.BADGE_WARN .. "to disenchant|r" .. (held > 0 and (" (" .. held .. " bought, not posted)") or "") })
    elseif g and label then
      if #lines == 0 then table.insert(lines, { "Gold Intel", "", header = true }) end
      table.insert(lines, { "Your cart", label })
    end
  end
  if s.tooltipVendor then
    local vb = D.vendorBuy(itemID)
    if vb then
      if #lines == 0 then table.insert(lines, { "Gold Intel", "", header = true }) end
      table.insert(lines, { "Vendor sells for", amt(vb) })
    end
  end
  -- prices built from a third party's data carry its credit (D.sourceCredit): the last line of the block
  local credit, site = D.sourceCredit()
  if credit and #lines > 0 then
    table.insert(lines, { credit, site or "", credit = true })
  end
  return lines
end

-- ── "Profit if bought now" in Blizzard's AH (#11) ────────────────────────
-- Hovering a listing in Blizzard's AH window: the listing's unit price, from the row under the mouse
-- (rowData: item auctions carry buyoutAmount and quantity, commodities unitPrice, browse rows minPrice).
-- Reads fields only; nothing is called on Blizzard's frames but GetParent.
local function num(v) if type(v) == "number" and not ns.isSecret(v) and v > 0 then return v end end
function ns.ahRowUnit(owner)
  local f = owner
  for _ = 1, 4 do
    if type(f) ~= "table" then return nil end
    local d = rawget(f, "rowData")
    if type(d) == "table" then
      local buy, q = num(rawget(d, "buyoutAmount")), num(rawget(d, "quantity"))
      if buy then return math.floor(buy / (q or 1)), "listing" end
      local u = num(rawget(d, "unitPrice"))
      if u then return u, "listing" end
      local m = num(rawget(d, "minPrice"))
      if m then return m, "cheapest" end
      return nil
    end
    local gp = rawget(f, "GetParent")
    if type(gp) ~= "function" then
      local mt = getmetatable(f)
      gp = mt and type(mt.__index) == "table" and rawget(mt.__index, "GetParent") or nil
    end
    if type(gp) ~= "function" then return nil end
    local ok, parent = pcall(gp, f)
    if not ok or parent == f then return nil end
    f = parent
  end
end

local LETTER = { neutral = "n", alliance = "a", horde = "h" }
-- Pure: the lines for buying one unit at `unit` copper here (tested offline). Profit = what it resells for
-- after the cut, here and at the other house, minus `unit`; the board's buy limit when the item is on it.
function ns.buyNowLines(itemID, unit, kind, what)
  local s = GoldIntelDB.settings
  if not s.tooltip or not s.tooltipBuyNow or not unit or unit <= 0 or not D.ok() then return {} end
  kind = kind or D.currentKind()
  local lines = {}
  local best
  local function try(k)
    local r = D.resale(D.item(itemID, k), k)
    if not r or r.vd == "no" then return end
    local net = math.floor(r.value * (1 - D.cutRate(k)) - unit)
    if not best or net > best.net then best = { net = net, k = k, r = r } end
  end
  try(kind)
  try(kind == "neutral" and D.playerKind() or "neutral")
  local label = what == "cheapest" and "Profit at the cheapest" or "Profit if bought now"
  if best and best.net > 0 then
    local c = best.r.trust and best.r.vd == "caution"
    lines[#lines + 1] = { label, (c and "~" or "") .. "+" .. ns.money(best.net) .. string.format(" (%d%%)", math.floor(best.net / unit * 100))
      .. (best.k ~= kind and (" at " .. (KIND[best.k] or best.k)) or "") }
  elseif best then
    lines[#lines + 1] = { label, D.BADGE_BAD .. "none: resells for " .. ns.money(math.floor(best.r.value * (1 - D.cutRate(best.k)))) .. " after the cut|r" }
  end
  local m = D.market(kind)
  for _, o in ipairs(m and type(m.opp) == "table" and m.opp or {}) do
    if type(o) == "table" and o.id == itemID and o.at == LETTER[kind] and num(o.b) then
      lines[#lines + 1] = { "Your board", (unit <= o.b and (ns.money(unit) .. " is within ") or (D.BADGE_WARN .. ns.money(unit) .. " is over|r "))
        .. "the buy limit " .. ns.money(o.b) .. (o.q and (" (plan: " .. o.q .. ")") or "") }
      break
    end
  end
  return lines
end

local function ahOwnerUnit(tt)
  local f = _G.AuctionHouseFrame
  if not f or not f.IsShown then return nil end
  local okS, shown = pcall(f.IsShown, f)
  if not okS or not shown or not tt.GetOwner then return nil end
  local ok, owner = pcall(tt.GetOwner, tt)
  if not ok then return nil end
  return ns.ahRowUnit(owner)
end

local function add(tt, itemID, link)
  if not itemID or ns.isSecret(itemID) or type(itemID) ~= "number" then return end
  local stack
  if IsShiftKeyDown and IsShiftKeyDown() then
    local e = GoldIntelDB.items[itemID]
    stack = e and e.stack
  end
  if not link and tt and tt.GetItem then
    local okL, _, l = pcall(tt.GetItem, tt)
    if okL then link = l end
  end
  local ok, lines = pcall(ns.tooltipLines, itemID, stack, link)
  if not ok then ns.logError("tooltip", lines); return end
  local okU, unit, what = pcall(ahOwnerUnit, tt)
  if okU and unit then
    local okB, extra = pcall(ns.buyNowLines, itemID, unit, nil, what)
    if okB then
      if #extra > 0 and #lines == 0 then lines[1] = { "Gold Intel", "", header = true } end
      for _, l in ipairs(extra) do lines[#lines + 1] = l end
    else
      ns.logError("tooltip buy now", extra)
    end
  end
  if #lines == 0 then return end
  for _, l in ipairs(lines) do
    if l.header then
      tt:AddDoubleLine(l[1], l[2] or "", GOLD[1], GOLD[2], GOLD[3], LABEL[1], LABEL[2], LABEL[3])
    else
      tt:AddDoubleLine(l[1], l[2] or "", LABEL[1], LABEL[2], LABEL[3], VALUE[1], VALUE[2], VALUE[3])
    end
  end
  tt:Show()
end

if TooltipDataProcessor and TooltipDataProcessor.AddTooltipPostCall and Enum and Enum.TooltipDataType then
  TooltipDataProcessor.AddTooltipPostCall(Enum.TooltipDataType.Item, function(tt, data)
    if type(data) ~= "table" or not tt or not tt.AddDoubleLine then return end
    local id = data.id
    if ns.isSecret(id) then return end
    add(tt, id, type(data.hyperlink) == "string" and data.hyperlink or nil)
  end)
elseif GameTooltip and GameTooltip.HookScript then
  -- older clients: OnTooltipSetItem + the link's item id
  local function onSet(tt)
    local ok, _, link = pcall(tt.GetItem, tt)
    if ok and type(link) == "string" and not ns.isSecret(link) then
      add(tt, tonumber(string.match(link, "item:(%d+)")), link)
    end
  end
  GameTooltip:HookScript("OnTooltipSetItem", onSet)
  if ItemRefTooltip then ItemRefTooltip:HookScript("OnTooltipSetItem", onSet) end
end

-- ── mob and node tooltips: what it drops and what one kill is worth here ────
function ns.dropLines(kind, id)
  if not GoldIntelDB.settings.tooltipDrops then return {} end
  local d = D.drops(kind, id)
  if not d or (#d.items == 0 and not d.coin) then return {} end
  local lines = { { "Gold Intel", (kind == "n" and "~" .. ns.money(d.value) .. " a kill" or "~" .. ns.money(d.value) .. " a gather"),
                    header = true } }
  if d.coin and d.coin > 0 then lines[#lines + 1] = { "Coins", "~" .. ns.money(d.coin) .. " a kill" } end
  for i = 1, math.min(4, #d.items) do
    local it = d.items[i]
    local q = (it.qty and it.qty > 1.05) and string.format(" x%.1f", it.qty) or ""
    lines[#lines + 1] = { ns.itemName(it.id), string.format("%d%%%s%s", math.floor(it.rate * 100 + 0.5), q,
      it.unit > 0 and ("  " .. ns.money(it.unit)) or "") }
  end
  local what = kind == "n" and "kill" or "gather"
  lines[#lines + 1] = d.own
    and { string.format("from your %d %s%s", d.kills, what, d.kills == 1 and "" or "s"), d.early and "early numbers" or "" }
    or { string.format("from %d loot%s", d.kills, d.kills == 1 and "" or "s"), "" }
  return lines
end

local function addDrops(tt, kind, id)
  local ok, lines = pcall(ns.dropLines, kind, id)
  if not ok or #lines == 0 then return end
  for _, l in ipairs(lines) do
    if l.header then tt:AddDoubleLine(l[1], l[2] or "", GOLD[1], GOLD[2], GOLD[3], LABEL[1], LABEL[2], LABEL[3])
    else tt:AddDoubleLine(l[1], l[2] or "", LABEL[1], LABEL[2], LABEL[3], VALUE[1], VALUE[2], VALUE[3]) end
  end
  tt:Show()
end

if TooltipDataProcessor and TooltipDataProcessor.AddTooltipPostCall and Enum and Enum.TooltipDataType then
  for _, t in ipairs({ "Unit", "Object" }) do
    local kindEnum = Enum.TooltipDataType[t]
    if kindEnum then
      TooltipDataProcessor.AddTooltipPostCall(kindEnum, function(tt, data)
        if type(data) ~= "table" or not tt or not tt.AddDoubleLine or not ns.parseGUID then return end
        local guid = data.guid
        if ns.isSecret(guid) then return end
        local kind, id = ns.parseGUID(guid)
        if kind then addDrops(tt, kind == "npc" and "n" or "o", id) end
      end)
    end
  end
end

-- ── item tooltips in Gold Intel's own windows ───────────────────────────────
-- Hovering an item in any Gold Intel list or table shows the game's own item tooltip (SetHyperlink with
-- the row's variant link when it has one, so a random-suffix item shows its suffix; else SetItemByID),
-- where the item post-call above adds Gold Intel's price lines, then the row's own details below.
-- One shared tooltip (GameTooltip); nothing runs per frame: three events are listened to only while a
-- Gold Intel item tooltip is up (the item loaded, Shift pressed or released) and dropped on hide.
--   spec = { id = itemID, link = item link (optional), title = text for a row with no item,
--            lines = { { label, value } | "text" }, hint = "Click: ...", anchor = "ANCHOR_LEFT" }
local TIP = {}
local TIP_EVENTS = { "GET_ITEM_INFO_RECEIVED", "ITEM_DATA_LOAD_RESULT", "MODIFIER_STATE_CHANGED" }
local ROW_LABEL, ROW_VALUE, ROW_TEXT, ROW_HINT = PAL.muted, PAL.text, PAL.text, PAL.info
local tipFrame, tipListening

-- the text a tooltip line can take: a string or a number (SetText's rule; anything else shows nothing)
local function txt(v)
  if type(v) == "string" or type(v) == "number" then return v end
  return ""
end

function ns.itemCached(id)
  if type(id) ~= "number" then return true end
  local C = C_Item
  if C and C.IsItemDataCachedByID then
    local ok, v = pcall(C.IsItemDataCachedByID, id)
    if ok and not ns.isSecret(v) and v ~= nil then return v and true or false end
  end
  local gi = (C and C.GetItemInfo) or GetItemInfo
  if gi then
    local ok, name = pcall(gi, id)
    return ok and name ~= nil and not ns.isSecret(name)
  end
  return true
end

local function listen(on)
  if on == tipListening then return end
  if not tipFrame then
    if not CreateFrame then return end
    tipFrame = CreateFrame("Frame")
    tipFrame:SetScript("OnEvent", function(_, event, a)
      if ns.itemTipEvent then ns.itemTipEvent(event, a) end
    end)
  end
  tipListening = on
  for _, e in ipairs(TIP_EVENTS) do
    -- an event this client doesn't have (ITEM_DATA_LOAD_RESULT on older ones) raises: skipped quietly
    if on then pcall(tipFrame.RegisterEvent, tipFrame, e) else pcall(tipFrame.UnregisterEvent, tipFrame, e) end
  end
end

local function fillTip()
  local tt, s = GameTooltip, TIP.spec
  local shown = false
  if s.id and not s.header then
    if type(s.link) == "string" and not ns.isSecret(s.link) and tt.SetHyperlink then
      shown = pcall(tt.SetHyperlink, tt, s.link)
    end
    if not shown and tt.SetItemByID then shown = pcall(tt.SetItemByID, tt, s.id) end
  end
  if not shown then
    tt:AddLine(txt(s.title ~= nil and s.title or (s.id and ns.itemName(s.id))), 1, 1, 1, true)
  end
  TIP.wait = nil
  if s.id and not s.header and TIP.asked ~= s.id and not ns.itemCached(s.id) then
    -- the client loads it and says so (GET_ITEM_INFO_RECEIVED / ITEM_DATA_LOAD_RESULT): filled again
    -- then, once (an item the client can't load is asked for once per hover, never in a loop)
    TIP.wait, TIP.asked = s.id, s.id
    if C_Item and C_Item.RequestLoadItemDataByID then pcall(C_Item.RequestLoadItemDataByID, s.id) end
    tt:AddLine("Loading the item from the game...", ROW_LABEL[1], ROW_LABEL[2], ROW_LABEL[3])
  end
  local lines = s.lines or {}
  if #lines > 0 then tt:AddLine(" ") end
  for _, l in ipairs(lines) do
    if type(l) == "table" then
      tt:AddDoubleLine(txt(l[1]), txt(l[2]), ROW_LABEL[1], ROW_LABEL[2], ROW_LABEL[3], ROW_VALUE[1], ROW_VALUE[2], ROW_VALUE[3])
    elseif type(l) == "string" or type(l) == "number" then
      tt:AddLine(l, ROW_TEXT[1], ROW_TEXT[2], ROW_TEXT[3], true)
    end
  end
  if type(s.hint) == "string" and s.hint ~= "" then tt:AddLine(s.hint, ROW_HINT[1], ROW_HINT[2], ROW_HINT[3]) end
  tt:Show()
  -- Shift: the item you have equipped beside it, where the client offers the comparison tooltips
  TIP.compared = false
  if shown and IsShiftKeyDown and IsShiftKeyDown() and type(GameTooltip_ShowCompareItem) == "function" then
    TIP.compared = pcall(GameTooltip_ShowCompareItem, tt)
  elseif type(GameTooltip_HideShoppingTooltips) == "function" then
    pcall(GameTooltip_HideShoppingTooltips, tt)
  end
end

function ns.itemTip(owner, spec)
  if not GameTooltip or not owner or type(spec) ~= "table" then return end
  TIP.owner, TIP.spec, TIP.anchor, TIP.asked = owner, spec, spec.anchor or "ANCHOR_LEFT", nil
  GameTooltip:SetOwner(owner, TIP.anchor)
  local ok, err = pcall(fillTip)
  if not ok then
    ns.logError("item tooltip", err)
    GameTooltip:SetOwner(owner, TIP.anchor)
    GameTooltip:AddLine(txt(spec.title), 1, 1, 1, true)
    GameTooltip:Show()
  end
  listen(true)
end

function ns.itemTipHide()
  TIP.owner, TIP.spec, TIP.wait = nil, nil, nil
  listen(false)
  if GameTooltip then
    if type(GameTooltip_HideShoppingTooltips) == "function" then pcall(GameTooltip_HideShoppingTooltips, GameTooltip) end
    GameTooltip:Hide()
  end
end

-- the tooltip again, for the same row (the item arrived, Shift changed)
local function refill()
  GameTooltip:SetOwner(TIP.owner, TIP.anchor)
  local ok, err = pcall(fillTip)
  if not ok then ns.logError("item tooltip", err) end
end

function ns.itemTipEvent(event, a)
  -- another window took the tooltip meanwhile: stop listening
  if not TIP.owner or not GameTooltip or not GameTooltip.IsOwned or not GameTooltip:IsOwned(TIP.owner) then
    TIP.owner, TIP.spec, TIP.wait = nil, nil, nil
    return listen(false)
  end
  if event == "MODIFIER_STATE_CHANGED" then
    if type(a) == "string" and a:find("SHIFT") then refill() end
  elseif TIP.wait and tonumber(a) == TIP.wait then
    refill()
  end
end
ns.itemTipState = TIP          -- tests


-- /gi price <item link or id>: why the tooltip shows what it shows, for one item (prints to chat only)
function ns.debugPrice(arg)
  local id = tonumber(string.match(arg or "", "item:(%d+)") or string.match(arg or "", "^%s*(%d+)%s*$") or "")
  if not id then return ns.print("Use /gi price followed by an item link (shift-click an item) or an item id.") end
  local out = {}
  local function say(t) out[#out + 1] = t end
  local kind = D.currentKind()
  say(string.format("Item %d at the %s house (%s).", id, kind, ns.scan and ns.scan.ahOpen and "AH open" or "AH closed"))
  local s = GoldIntelDB.settings
  say(string.format("Tooltips %s; Auctionator price %s; net and deposit %s.", s.tooltip and "on" or "OFF",
    s.tooltipAuctionator and "on" or "OFF", s.tooltipNet and "on" or "OFF"))
  if type(GoldIntelData) ~= "table" then
    say("App file: not loaded (GoldIntelData.lua is missing or WoW hasn't read it: let the app write it, then /reload).")
  elseif not D.ok() then
    say("App file: loaded but not usable (format " .. tostring(GoldIntelData.v) .. "; this addon reads " ..
      tostring(D.MAX_FORMAT) .. "): update the addon or the app.")
  else
    local m = GoldIntelData.markets[kind]
    local kinds = {}
    for k in pairs(GoldIntelData.markets) do kinds[#kinds + 1] = k end
    if not m then
      say("App file: no prices for the " .. kind .. " house (it has: " .. (#kinds > 0 and table.concat(kinds, ", ") or "none") .. ").")
    else
      local age = D.age(kind)
      local e = D.item(id, kind)
      say("App file: " .. kind .. " prices from " .. (age and ns.ago(age) or "an unknown time") .. D.creditSuffix() .. ".")
      say(e and string.format("App price: market value %s, lowest %s.", e.mv and ns.money(e.mv) or "none",
        e.min and ns.money(e.min) or "none") or "App price: none for this item (not listed in the app's data for this house).")
    end
  end
  if type(Auctionator) ~= "table" then
    say("Auctionator: not loaded.")
  elseif not ns.hasAuctionator() then
    say("Auctionator: loaded, but its price API (Auctionator.API.v1.GetAuctionPriceByItemID) isn't there.")
  else
    local kind = D.currentKind()
    local kp, ka = ns.auctionatorKept(id, kind)
    say(kp and ("Auctionator, kept for the " .. kind .. " house: " .. ns.money(kp) .. ", " .. ns.ago(ka) .. ".") or
      ("Auctionator, kept for the " .. kind .. " house: no price (run its Full Scan or search the item at that house)."))
    local p, a = D.auctionator(id)
    if p then say("Auctionator's own price (house unknown, not used): " .. ns.money(p) .. (a and (", " .. a .. " day(s) old") or "")) end
    local br = ns.auctionatorBridge
    say(string.format("Browse rows read: %d (dropped as gear variants %d, sold out or no quantity %d, stale re-listings %d, unchanged lists ignored %d). Query hooks installed: %d.",
      br.rows or 0, br.variantRows or 0, br.soldOutRows or 0, br.staleRows or 0, br.unchangedLists or 0, br.hooks or 0))
  end
  local r = ns.ah and ns.ah.results and ns.ah.results[id]
  if r and r.t then say("Last search here: lowest " .. (r.lowest and ns.money(r.lowest) or "none") .. ", " .. ns.ago(ns.now() - r.t) .. ".") end
  for _, l in ipairs(out) do ns.print(l) end
  return out
end

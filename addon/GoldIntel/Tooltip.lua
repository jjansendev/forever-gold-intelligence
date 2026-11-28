-- Item tooltips: market value, cheapest listing, demand, signal, the Neutral house, crafting and
-- vendor prices from the Gold Intel app's data. Adds lines only; never changes anything else.
-- Hold Shift for a full stack's value.
local _, ns = ...
local D = ns.data

local GOLD = { 0.83, 0.69, 0.22 }
local LABEL, VALUE = { 0.8, 0.8, 0.8 }, { 1, 1, 1 }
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

function ns.tooltipLines(itemID, stack, link)
  local s = GoldIntelDB.settings
  if not s.tooltip or not D.ok() then return {} end
  local kind = D.currentKind()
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
      table.insert(lines, { e.minLive and "Lowest (your search)" or "Lowest listed", amt(e.min) })
    end
    if e.med and e.med ~= e.mv then table.insert(lines, { D.medianLabel(e), amt(e.med) }) end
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
  if s.tooltipDisenchant then
    local de = D.disenchant(itemID, kind)
    if de then
      if #lines == 0 then table.insert(lines, { "Gold Intel", "", header = true }) end
      table.insert(lines, { "Disenchant (avg)", amt(de.value) })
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
      table.insert(lines, { "Craft cost", ns.money(c.cost) .. "  (profit " .. ns.money(c.profit) .. ")" })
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
  if s.tooltipVendor then
    local vb = D.vendorBuy(itemID)
    if vb then
      if #lines == 0 then table.insert(lines, { "Gold Intel", "", header = true }) end
      table.insert(lines, { "Vendor sells for", amt(vb) })
    end
  end
  return lines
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

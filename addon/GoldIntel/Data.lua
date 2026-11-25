-- Price data from the Gold Intel app (GoldIntelData.lua, rewritten by the app and read by WoW at
-- login / UI reload), plus anything fresher seen this session (your scans and AH searches).
-- Read-only helpers used by tooltips, the AH panel and the profession panel.
local _, ns = ...

ns.data = {}
local D = ns.data
local cache = {}            -- kind -> itemID -> parsed entry
ns.live = { min = {}, t = {}, kind = {} }   -- itemID -> cheapest unit price seen this session (+ when, which house)

local SIGNALS = { B = "Buy", S = "Sell", K = "Stockpile", A = "Avoid", H = "Hold" }
D.SIGNALS = SIGNALS

local DEFAULTS = {
  tooltip = true, tooltipDemand = true, tooltipNeutral = true, tooltipCraft = true, tooltipVendor = true,
  sellJunk = true, neutralReminder = true, neutralStaleHours = 6, undercutWarning = true,
  ahPanel = true, profPanel = true, minimap = { hide = false, angle = 205 },
}

ns.on("ADDON_LOADED", function(_, name)
  if name ~= "GoldIntel" then return end
  local s = GoldIntelDB.settings
  for k, v in pairs(DEFAULTS) do
    if s[k] == nil then
      if type(v) == "table" then local c = {}; for a, b in pairs(v) do c[a] = b end; s[k] = c else s[k] = v end
    end
  end
end)

function D.ok()
  return type(GoldIntelData) == "table" and GoldIntelData.v == 1 and type(GoldIntelData.markets) == "table"
end

function D.playerKind()
  local f = UnitFactionGroup("player")
  return f and string.lower(f) or "horde"
end

-- The house that matters right now: the Neutral one while you stand at it, else your faction's.
function D.currentKind()
  local h = ns.scan and ns.scan.ahOpen and ns.scan.house
  if h and h.neutral then return "neutral" end
  return D.playerKind()
end

function D.market(kind)
  if not D.ok() then return nil end
  return GoldIntelData.markets[kind or D.currentKind()]
end

-- seconds since the market's newest price in the file (nil if no file/market)
function D.age(kind)
  local m = D.market(kind)
  if not m or not m.t or m.t == 0 then return nil end
  return math.max(0, ns.now() - m.t)
end

local function num(s) if s == nil or s == "" then return nil end; return tonumber(s) end

-- { mv, min, dpd, med, sig, minLive } or nil. min prefers what you saw this session on that house.
function D.item(itemID, kind)
  kind = kind or D.currentKind()
  local e
  local m = D.market(kind)
  if m and m.items then
    cache[kind] = cache[kind] or {}
    e = cache[kind][itemID]
    if e == nil then
      local raw = m.items[itemID]
      if raw then
        local mv, mn, dpd, med, sig = string.match(raw, "^([^,]*),([^,]*),([^,]*),([^,]*),([^,]*)")
        e = { mv = num(mv), min = num(mn), dpd = num(dpd), med = num(med), sig = (sig ~= "" and sig) or nil }
      else
        e = false
      end
      cache[kind][itemID] = e
    end
  end
  local live = ns.live.min[itemID]
  if live and ns.live.kind[itemID] == kind then
    local out = {}
    for k, v in pairs(e or {}) do out[k] = v end
    out.min, out.minLive, out.minT = live, true, ns.live.t[itemID]
    return out
  end
  return e or nil
end

function D.vendorBuy(itemID)
  return D.ok() and GoldIntelData.vendor and GoldIntelData.vendor[itemID] or nil
end

-- crafting: recipeID -> { cost, profit, out }
function D.recipe(recipeID, kind)
  local m = D.market(kind)
  local raw = m and m.recipes and m.recipes[recipeID]
  if not raw then return nil end
  local c, p, o = string.match(raw, "^(-?%d+),(-?%d+),(%d+)")
  return { cost = tonumber(c), profit = tonumber(p), out = tonumber(o) }
end

-- best (most profitable) known recipe that makes itemID: { recipeID, cost, profit }
local byOutput = {}
function D.craftFor(itemID, kind)
  kind = kind or D.currentKind()
  local m = D.market(kind)
  if not m or not m.recipes then return nil end
  if not byOutput[kind] then
    local map = {}
    for rid in pairs(m.recipes) do
      local r = D.recipe(rid, kind)
      if r and r.out and r.out > 0 and (not map[r.out] or r.profit > map[r.out].profit) then
        map[r.out] = { recipeID = rid, cost = r.cost, profit = r.profit }
      end
    end
    byOutput[kind] = map
  end
  return byOutput[kind][itemID]
end

-- Record a price seen this session (scan or AH search) so tooltips and panels use it at once.
function D.seen(itemID, unit, kind)
  if not itemID or not unit or unit <= 0 then return end
  kind = kind or D.currentKind()
  local cur = ns.live.min[itemID]
  local fresh = ns.live.t[itemID] and (ns.now() - ns.live.t[itemID] < 300) and ns.live.kind[itemID] == kind
  if not fresh or not cur or unit < cur then
    ns.live.min[itemID], ns.live.t[itemID], ns.live.kind[itemID] = unit, ns.now(), kind
  end
end

function D.resetSeen(itemID) ns.live.min[itemID], ns.live.t[itemID], ns.live.kind[itemID] = nil, nil, nil end

-- ── money text ─────────────────────────────────────────────────────────────
function ns.money(c)
  if not c then return "n/a" end
  c = math.floor(c + 0.5)
  local neg = c < 0
  if neg then c = -c end
  local g, s, cc = math.floor(c / 10000), math.floor(c / 100) % 100, c % 100
  local parts = {}
  if g > 0 then table.insert(parts, "|cffffd700" .. g .. "g|r") end
  if s > 0 then table.insert(parts, "|cffc7c7cf" .. s .. "s|r") end
  if cc > 0 or #parts == 0 then table.insert(parts, "|cffeda55f" .. cc .. "c|r") end
  return (neg and "-" or "") .. table.concat(parts, " ")
end

function ns.ago(sec)
  if not sec then return "unknown" end
  if sec < 90 then return "just now" end
  if sec < 5400 then return math.floor(sec / 60) .. " min ago" end
  if sec < 172800 then return math.floor(sec / 3600) .. " h ago" end
  return math.floor(sec / 86400) .. " days ago"
end

function ns.itemName(itemID)
  local e = GoldIntelDB.items[itemID]
  if e and e.name then return e.name end
  ns.catalogItem(itemID)
  e = GoldIntelDB.items[itemID]
  return e and e.name or ("item " .. tostring(itemID))
end

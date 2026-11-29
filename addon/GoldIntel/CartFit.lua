-- Fit the cart to your gold (the Cart page's "Fit to my gold" option): how many units of each line to buy
-- with the gold you have now. A view, never a change to the cart: off again, every line is its full
-- quantity. While it is on, a row's Buy / Next buys at most its allocated N (AHPanel.lua rowsFor).
--   ns.cartAllocate(lines, capital, mode)   pure; the twin of core/goldintel/cartalloc.py (identical results:
--                                           core/tests/test_cartalloc.py runs both on the same cases)
--   ns.cartFit()                            settings (GoldIntelDB.settings.cartFit) + the plan for this house
-- Capital: your gold (GetMoney) minus the app's reserve (GoldIntelData.cap.reserve, the capital planner's
-- setting; 0 without it), or the amount typed in the Cart page's gold box less what you spent since.
local _, ns = ...
local D = ns.data

local MODES = { best = true, prop = true }
ns.CART_FIT_MODES = { best = "Best return first", prop = "Proportional" }

local function int(v)
  if type(v) ~= "number" or v ~= v or v == math.huge or v == -math.huge then return 0 end
  return v >= 0 and math.floor(v) or -math.floor(-v)
end
-- floor(a / b) for whole a >= 0, b > 0, exact (a double quotient can round up to the next whole number)
local function idiv(a, b)
  local n = math.floor(a / b)
  if n * b > a then n = n - 1 elseif (n + 1) * b <= a then n = n + 1 end
  return n
end

-- lines: { { k, q = units still to buy, max = price limit per unit, p = expected profit per unit or nil } }
-- returns { lines = { { k, q, max, p, n, cost, state } } (input order), capital, spent, left, total, mode }
-- state: all | part | none (doesn't fit) | no price | done
function ns.cartAllocate(lines, capital, mode)
  mode = MODES[mode] and mode or "best"
  capital = math.max(0, int(capital))
  local out, priced = {}, {}
  for i, ln in ipairs(lines or {}) do
    local p = ln.p
    if type(p) ~= "number" then p = nil else p = int(p) end
    local o = { k = ln.k, q = math.max(0, int(ln.q)), max = int(ln.max), p = p, n = 0, cost = 0, i = i }
    out[i] = o
    if o.max > 0 and o.q > 0 then priced[#priced + 1] = o end
  end
  local total = 0
  for _, o in ipairs(priced) do total = total + o.q * o.max end
  if mode == "prop" then
    if total > 0 then
      local num = math.min(capital, total)
      for _, o in ipairs(priced) do o.n = math.min(o.q, idiv(o.q * num, total)) end
    end
  else
    local known, unknown = {}, {}
    for _, o in ipairs(priced) do
      if o.p ~= nil then known[#known + 1] = o else unknown[#unknown + 1] = o end
    end
    table.sort(known, function(a, b)
      local ra, rb = a.p / a.max, b.p / b.max
      if ra ~= rb then return ra > rb end
      return a.i < b.i
    end)
    for _, o in ipairs(unknown) do known[#known + 1] = o end
    local left = capital
    for _, o in ipairs(known) do
      o.n = math.min(o.q, idiv(left, o.max))
      left = left - o.n * o.max
    end
  end
  local spent = 0
  for _, o in ipairs(out) do
    o.cost = o.n * o.max
    spent = spent + o.cost
    if o.q == 0 then o.state = "done"
    elseif o.max <= 0 then o.state = "no price"
    elseif o.n == o.q then o.state = "all"
    elseif o.n > 0 then o.state = "part"
    else o.state = "none" end
    o.i = nil
  end
  return { lines = out, capital = capital, spent = spent, left = capital - spent, total = total, mode = mode }
end

-- ── the option in game ─────────────────────────────────────────────────────
local function settings()
  local s = GoldIntelDB.settings
  if type(s.cartFit) ~= "table" then s.cartFit = {} end
  local f = s.cartFit
  if f.mode ~= nil and not MODES[f.mode] then f.mode = nil end
  if f.override ~= nil and (type(f.override) ~= "number" or f.override < 0) then f.override, f.overrideMoney = nil, nil end
  return f
end
ns.cartFitSettings = settings

-- the app's reserve (the capital planner's "keep in reserve"), from the data file; 0 without it
function ns.cartReserve()
  local cap = D.ok() and type(GoldIntelData.cap) == "table" and GoldIntelData.cap or nil
  local r = cap and cap.reserve
  if type(r) ~= "number" or ns.isSecret(r) or r < 0 then return 0 end
  return math.floor(r)
end

local function money()
  local ok, m = ns.safe(GetMoney)
  if ok and type(m) == "number" and not ns.isSecret(m) then return m end
  return 0
end

-- capital, where it came from ("gold" | "typed")
function ns.cartCapital()
  local f = settings()
  if f.override then
    -- what you typed, less what you spent since you typed it (your gold went down by it)
    local spent = math.max(0, (f.overrideMoney or money()) - money())
    return math.max(0, f.override - spent), "typed"
  end
  return math.max(0, money() - ns.cartReserve()), "gold"
end

function ns.cartFitOn() return settings().on == true end
function ns.cartFitToggle() local f = settings(); f.on = not f.on or nil; ns.emit("AHPANEL") end
function ns.cartFitMode() return settings().mode or "best" end
function ns.cartFitCycleMode() local f = settings(); f.mode = (f.mode or "best") == "best" and "prop" or nil; ns.emit("AHPANEL") end
-- the gold box: "500g", "12g 30s", or a bare number of gold; empty: your gold minus the reserve
function ns.cartFitSetOverride(text)
  local f = settings()
  local t = tostring(text or ""):gsub("^%s+", ""):gsub("%s+$", "")
  local c
  if t ~= "" then
    local bare = string.lower(t):gsub("%s+", "")
    if bare:match("^%d+$") then c = tonumber(bare) * 10000
    elseif bare:gsub("%d+[gsc]", "") == "" then c = ns.parseMoney(bare) end    -- only whole money parts ("0.5g" isn't)
  end
  if c and c >= 0 then
    if c ~= f.override then f.override, f.overrideMoney = c, money() end
  else
    f.override, f.overrideMoney = nil, nil
  end
  ns.emit("AHPANEL")
  return f.override
end

-- the plan for this house's cart lines (nil while the option is off): { byKey = { k = line }, ... }
function ns.cartFit(here)
  if not ns.cartFitOn() then return nil end
  local lines = {}
  for _, c in ipairs(ns.cartHere(here)) do
    lines[#lines + 1] = { k = c.k, q = ns.cartLeft(c), max = c.max, p = type(c.p) == "number" and not ns.isSecret(c.p) and c.p or nil }
  end
  local capital, src = ns.cartCapital()
  local plan = ns.cartAllocate(lines, capital, ns.cartFitMode())
  plan.source, plan.reserve = src, ns.cartReserve()
  plan.byKey = {}
  for _, l in ipairs(plan.lines) do plan.byKey[l.k] = l end
  return plan
end

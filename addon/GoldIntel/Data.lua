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
  tooltipNet = true, tooltipAuctionator = true, profTags = true,
  sellJunk = true, neutralReminder = true, neutralStaleHours = 6, undercutWarning = true,
  tooltipVerdict = true, tooltipBuyNow = true, tooltipDisenchant = true, tooltipDrops = true, undercut1c = false, buyConfirmPct = 10,
  sniperPct = 40, sniperRoi = 20, sniperMinProfit = 2000, sniperSound = true,
  ahTab = true, ahPanel = true, profPanel = true, blizzShow = true, blizzSearchText = true, minimap = { hide = false, angle = 205 },
}

ns.on("ADDON_LOADED", function(_, name)
  if name ~= ns.ADDON then return end
  local s = GoldIntelDB.settings
  for k, v in pairs(DEFAULTS) do
    if s[k] == nil then
      if type(v) == "table" then local c = {}; for a, b in pairs(v) do c[a] = b end; s[k] = c else s[k] = v end
    end
  end
end)

-- GoldIntelData.lua formats this addon reads (the app's datafile.py FORMAT): 1, and 2 (ack with a
-- skip list, import receipt). A newer file is refused with a message rather than misread.
D.FORMATS = { [1] = true, [2] = true }
D.MAX_FORMAT = 2

function D.ok()
  return type(GoldIntelData) == "table" and D.FORMATS[GoldIntelData.v] == true and type(GoldIntelData.markets) == "table"
end

-- ── field types of the app's file (GB-148 / EDGE-015) ───────────────────────
-- The app is the only writer, but a wrong-typed field (a future format, a hand edit, a bad value) must
-- not break pages and tooltips in other files. At load, every field this addon reads gets the type
-- its readers expect: a wrong one is dropped (or a number<->string converted where that is lossless),
-- counted in D.badFields and logged once. Unknown fields are left as they are. The ack is never
-- converted (it decides what the addon deletes): a wrong-typed ack entry is dropped.
local ROW_NUM = { id = true, b = true, u = true, s = true, p = true, c = true, q = true, max = true,
                  cf = true, ag = true, ob = true, pv = true, th = true, rs = true, q0 = true }
local ROW_STR = { n = true, v = true, src = true, from = true, to = true, fl = true, vd = true, k = true, at = true, w = true }
local MARKET_ROWS = { "deals", "cross", "vendorFlips", "toVendor", "shopping" }
local TOP_TABLES = { "recipes", "receipt", "cartDone", "cartFit", "fees", "post", "cb", "xs", "snipe", "route", "de", "drops", "addon", "dep" }

function D.sanitize(data)
  local bad, first = 0, nil
  local function note(what) bad = bad + 1; first = first or what end
  local function toNum(v) if type(v) == "number" then return v end; if type(v) == "string" then return tonumber(v) end end
  local function numField(t, k, path)
    local v = t[k]
    if v == nil or type(v) == "number" then return end
    t[k] = toNum(v); note(path .. "." .. tostring(k))
  end
  local function tableField(t, k, path)
    if t[k] ~= nil and type(t[k]) ~= "table" then t[k] = nil; note(path .. "." .. tostring(k)) end
    return t[k]
  end
  -- a list of row tables: rows that aren't tables or have no numeric id go; typed fields are fixed
  local function rows(t, k, path, need)
    local list = tableField(t, k, path)
    if not list then return end
    for i = #list, 1, -1 do
      local r = list[i]
      if type(r) ~= "table" then table.remove(list, i); note(path .. "." .. k .. "[" .. i .. "]")
      else
        for f, v in pairs(r) do
          if ROW_NUM[f] and type(v) ~= "number" then r[f] = toNum(v); note(path .. "." .. k .. "." .. f)
          elseif ROW_STR[f] and type(v) ~= "string" then r[f] = type(v) == "number" and tostring(v) or nil; note(path .. "." .. k .. "." .. f) end
        end
        local ok = type(r.id) == "number"
        for _, f in ipairs(need or {}) do if r[f] == nil then ok = false end end
        if not ok then table.remove(list, i); note(path .. "." .. k .. "[" .. i .. "]") end
      end
    end
  end
  local function strMap(t, k, path)
    local m = tableField(t, k, path)
    if not m then return end
    for key, v in pairs(m) do
      if type(v) == "number" then m[key] = tostring(v); note(path .. "." .. k)
      elseif type(v) ~= "string" then m[key] = nil; note(path .. "." .. k) end
    end
  end
  if type(data) ~= "table" then return 0 end
  numField(data, "t", "file"); numField(data, "vm", "file"); numField(data, "cartRev", "file")
  if type(data.markets) == "table" then
    for kind, m in pairs(data.markets) do
      if type(m) ~= "table" then data.markets[kind] = nil; note("markets." .. tostring(kind))
      else
        local path = "markets." .. tostring(kind)
        numField(m, "t", path); numField(m, "cur", path); numField(m, "uv", path)
        strMap(m, "items", path); strMap(m, "recipes", path)
        tableField(m, "tr", path); tableField(m, "vars", path)
        for _, k in ipairs(MARKET_ROWS) do rows(m, k, path) end
        local w = tableField(m, "watch", path)
        for i = #(w or {}), 1, -1 do
          local id = toNum(w[i])
          if id ~= w[i] then note(path .. ".watch") end
          if id then w[i] = id else table.remove(w, i) end
        end
      end
    end
  end
  local v = tableField(data, "vendor", "file")
  for id, p in pairs(v or {}) do if type(p) ~= "number" then v[id] = toNum(p); note("vendor") end end
  local ack = tableField(data, "ack", "file")
  for key, a in pairs(ack or {}) do
    if not (type(a) == "number" or (type(a) == "table" and type(a.t) == "number")) then ack[key] = nil; note("ack") end
  end
  for _, k in ipairs(TOP_TABLES) do tableField(data, k, "file") end
  local du = data.durations
  if type(du) == "table" then tableField(du, "h", "durations") end
  rows(data, "cart", "file", { "q" })
  local mp = tableField(data, "mailPlan", "file")
  if mp then rows(mp, "items", "mailPlan", { "q", "to" }) end
  local ext = tableField(data, "ext", "file")
  for k, sec in pairs(ext or {}) do
    if k ~= "v" and type(sec) ~= "table" then ext[k] = nil; note("ext." .. tostring(k))
    elseif type(sec) == "table" then
      for _, f in ipairs({ "chars", "rows", "mine", "houses", "plans" }) do tableField(sec, f, "ext." .. tostring(k)) end
    end
  end
  D.badFields = (D.badFields or 0) + bad
  if bad > 0 then D.badFirst = D.badFirst or first end
  if bad > 0 and GoldIntelDB and ns.logError then D.logBadFields() end
  return bad
end
function D.logBadFields()
  if (D.badFields or 0) == 0 or D.badLogged == D.badFields then return end
  D.badLogged = D.badFields
  ns.logError("data file", string.format("%d field(s) of GoldIntelData.lua had the wrong type and were left out (first: %s)",
    D.badFields, tostring(D.badFirst)))
end
-- at load (before any reader); the SavedVariables (the error log) exist only from ADDON_LOADED on
pcall(D.sanitize, GoldIntelData)
ns.on("ADDON_LOADED", function(_, name)
  if name ~= ns.ADDON then return end
  pcall(D.logBadFields)
  pcall(D.measureClock)
end)

-- nil, or why the app's file can't be used (shown in Settings and once in chat)
function D.formatProblem()
  if type(GoldIntelData) ~= "table" then return nil end
  local v = GoldIntelData.v
  if type(v) == "number" and v > D.MAX_FORMAT then
    return "The app's data file is a newer format (" .. v .. ") than this addon reads: update the addon (the app installs it; restart WoW)."
  end
  if v ~= nil and not D.FORMATS[v] then return "The app's data file has an unknown format (" .. tostring(v) .. ")." end
  return nil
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

-- GoldIntelData.src: set by the app when the file's market prices were built from a third party's data
-- (market.source = "umbral": Umbral Market). Its terms ask for a visible credit wherever those prices show, so
-- every tooltip block and price window prints this line. Returns the credit text and the site, or nil.
function D.sourceCredit()
  local s = type(GoldIntelData) == "table" and GoldIntelData.src or nil
  if type(s) ~= "table" or type(s.t) ~= "string" or s.t == "" then return nil end
  return s.t, (type(s.u) == "string" and s.u ~= "") and s.u or nil
end
-- " · Data by Umbral Market (umbralmarket.com/forever)" to append to a line that states where prices are from; "" otherwise
function D.creditSuffix()
  local t, u = D.sourceCredit()
  if not t then return "" end
  return " · " .. t .. (u and (" (" .. u .. ")") or "")
end

-- seconds since the market's newest scan in the file (nil if no file/market). The app writes the
-- newest scan time however old it is (TRU-014); older files wrote 0 when no scan was current.
function D.age(kind)
  local m = D.market(kind)
  if not m or not m.t or m.t == 0 then return nil end
  return math.max(0, ns.now() - D.fileTime(m.t))
end

-- The app found no verified market for this house kind and shows a Blizzard house instead (app:
-- datafile.unverified_houses): its house id, else nil. That house may not be the one you stand at.
function D.unverified(kind)
  local m = D.market(kind)
  return m and tonumber(m.uv) or nil
end
-- " · unverified house 114" (or "") for headers and status lines
function D.unverifiedNote(kind)
  local h = D.unverified(kind)
  return h and (" · unverified house " .. h) or ""
end

-- A scan older than this is not a current price (the app's NEWEST_SCAN_MAX, market/history.py).
D.LIVE_MAX = 12 * 3600
-- true when the house has no current scan in the file (cur = 0, or the newest scan is too old)
function D.noCurrentScan(kind)
  local m = D.market(kind)
  if not m then return true end
  if m.cur == 0 then return true end
  local age = D.age(kind)
  return age == nil or age > D.LIVE_MAX
end

local function num(s) if s == nil or s == "" then return nil end; return tonumber(s) end

-- ── trust fields (the app's companion/trustexport.py; GI-004, GI-040) ─────────
-- Item rows: mv,min,dpd,med,sig[,code,lo,cf,days,ag,rs] (GoldIntelData.vm >= 1). code = basis letter
-- (none: live) + flag letters + the app's buy verdict ("?" caution, "!" don't buy to resell). A blank
-- code / cf / days / demand letter is the house's most common one (markets[kind].tr).
D.BASIS = { S = "last_seen", M = "median", V = "vendor", U = "user", C = "crafted", X = "none" }
D.FLAGS = { t = "thin", l = "lone_high", s = "stale", p = "provisional", f = "falling", d = "diverging",
            h = "short_depth", n = "not_listed", x = "no_price", o = "over_max" }
local VERDICT = { [""] = "ok", ["?"] = "caution", ["!"] = "no" }
local DEMAND_TRUST = { g = "good", r = "rough", p = "poor" }

local function split(s)
  local out, i = {}, 1
  while true do
    local j = string.find(s, ",", i, true)
    if not j then out[#out + 1] = string.sub(s, i); return out end
    out[#out + 1] = string.sub(s, i, j - 1)
    i = j + 1
  end
end

-- "Mt2pf" -> basis, { thin = true, ... }, listings (the number after t)
function D.parseCode(code)
  code = code or ""
  local basis = "live"
  local flags, listings = {}, nil
  local i = 1
  while i <= #code do
    local ch = string.sub(code, i, i)
    if D.BASIS[ch] then basis = D.BASIS[ch]
    elseif D.FLAGS[ch] then
      flags[D.FLAGS[ch]] = true
      if ch == "t" then
        local n = string.match(code, "^%d+", i + 1)
        if n then listings = tonumber(n); i = i + #n end
      end
    end
    i = i + 1
  end
  return basis, flags, listings
end

-- the file carries the app's trust fields (format minor >= 1)
function D.hasTrust() return D.ok() and (tonumber(GoldIntelData.vm) or 0) >= 1 end

-- The file's times are the computer's clock, ns.now() is the realm's (GB-149 / EDGE-016). Two bounds:
--  ahead:  the game reads the file after the app wrote it, so a file time ahead of the realm's clock at
--          load means the computer is ahead by at least that much.
--  behind: the app writes the file after it imported a save, and a save's savedAt (and the ack the app
--          echoes, ack.t) is the realm's clock when the game wrote it. So the import receipt's time
--          (computer clock) and the file's t can't be earlier than the savedAt they report: when they
--          are, the computer is behind by at least the difference. Without an import in the file (no
--          receipt / ack yet) a computer that is behind can't be told from an old file.
-- Measured once at load (2 minutes of slack), shown with the file age, and taken off the ages.
-- D.skew > 0: the computer is ahead; < 0: behind.
local CLOCK_SLACK = 120
local function behindBy()
  local worst = 0
  local ft = tonumber(GoldIntelData.t)
  if type(GoldIntelData.ack) == "table" and ft then
    for _, a in pairs(GoldIntelData.ack) do
      local at = type(a) == "table" and tonumber(a.t) or tonumber(a)
      if at and at - ft > worst then worst = at - ft end
    end
  end
  if type(GoldIntelData.receipt) == "table" then
    for _, r in pairs(GoldIntelData.receipt) do
      local rt, sv = type(r) == "table" and tonumber(r.t), type(r) == "table" and tonumber(r.saved)
      if rt and sv and sv > 0 and sv - rt > worst then worst = sv - rt end
    end
  end
  return worst
end
function D.measureClock()
  D.skew = nil
  if D.ok() and type(GoldIntelData.t) == "number" then
    local ahead = GoldIntelData.t - ns.now()
    if ahead > CLOCK_SLACK then D.skew = ahead end
    if not D.skew then
      local ok, behind = pcall(behindBy)
      if ok and behind > CLOCK_SLACK then D.skew = -behind end
    end
  end
  return D.skew
end
-- seconds the computer's clock is ahead of the realm's (nil: not detected)
function D.clockAhead() return D.skew and D.skew > 0 and D.skew or nil end
-- seconds it is behind, at least (nil: not detected)
function D.clockBehind() return D.skew and D.skew < 0 and -D.skew or nil end
-- a time from the app's file (computer clock) on the realm's clock
function D.fileTime(t) return (tonumber(t) or 0) - (D.skew or 0) end
-- " · your computer's clock is about 1 h ahead of the realm's" (or "")
function D.clockNote()
  if not D.skew then return "" end
  if D.skew < 0 then
    return " · your computer's clock is at least " .. (ns.ago(-D.skew):gsub(" ago$", "")) .. " behind the realm's"
  end
  return " · your computer's clock is about " .. (ns.ago(D.skew):gsub(" ago$", "")) .. " ahead of the realm's"
end

-- seconds since the app wrote the file
function D.fileAge()
  if not D.ok() or not GoldIntelData.t then return 0 end
  return math.max(0, ns.now() - D.fileTime(GoldIntelData.t))
end

-- age now (seconds) of a row whose age was `ag` minutes when the file was written; nil ag: the house's scan
function D.rowAge(ag, kind)
  if ag then return ag * 60 + D.fileAge() end
  return D.age(kind)
end

-- Trust fields of a deal / flip / shopping / cart row: { conf, age, basis, flags, vd } or nil (older file).
-- A row with `ob` (unix s observed: deals and Neutral/Faction rows, which a quick write of the cart keeps
-- from the last full build while it moves the file's t) is dated by it; others by ag + the file's age.
function D.rowTrust(r, kind)
  if type(r) ~= "table" or r.cf == nil then return nil end
  local basis, flags, listings = D.parseCode(r.fl)
  local ob = tonumber(r.ob)
  local age = ob and math.max(0, ns.now() - D.fileTime(ob)) or D.rowAge(tonumber(r.ag), kind)
  return { conf = (tonumber(r.cf) or 0) / 100, age = age, basis = basis, flags = flags,
           listings = listings, vd = VERDICT[r.vd or ""] or "caution" }
end

-- { mv, min, dpd, med, sig, minLive } or nil. min prefers what you saw this session on that house.
-- From a file with trust fields also: trust = true, rs, conf (0-1), ag (minutes), basis, flags, listings,
-- vd ("ok"|"caution"|"no"), days (N of the N-day median), lo (demand lo80), dt (good|rough|poor).
function D.item(itemID, kind)
  kind = kind or D.currentKind()
  local e
  local m = D.market(kind)
  if m and m.items then
    cache[kind] = cache[kind] or {}
    e = cache[kind][itemID]
    if e == nil then
      local raw = m.items[itemID] or m.items[tostring(itemID)]
      if raw then
        local f = split(raw)
        e = { mv = num(f[1]), min = num(f[2]), dpd = num(f[3]), med = num(f[4]), sig = (f[5] and f[5] ~= "" and f[5]) or nil }
        if D.hasTrust() then                    -- trust fields (format minor 1)
          local tr = type(m.tr) == "table" and m.tr or {}
          local function pick(v, d) if v == nil or v == "" then return d end; return v end
          local code = pick(f[6], tr.c or "")
          e.trust = true
          e.code = code
          e.basis, e.flags, e.listings = D.parseCode(code)
          local vd = string.match(code, "[%?!]$") or ""
          e.vd = VERDICT[vd]
          local lo, dt = string.match(f[7] or "", "^([%d%.]*)(%a?)$")
          e.lo = num(lo)
          e.dt = e.lo and DEMAND_TRUST[(dt ~= "" and dt) or tr.dt or ""] or nil
          e.conf = (tonumber(pick(f[8], tr.cf)) or 0) / 100
          e.days = tonumber(pick(f[9], tr.days))
          e.ag = num(f[10])
          e.rs = num(f[11])
        end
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

-- ── resale: the one sell-side value every in-game decision uses (GI-004) ────────
-- { value, vd = "ok"|"caution"|"no", why, conf, age, basis, flags, days, trust } or nil (no price).
-- From the app's trust fields: its sell quote (falling-market, stale and lone-listing guards) and verdict.
-- An older file without them: the app's rule as far as the file allows (the market value, as the app's
-- sell quote uses the live price), never more trusting than the app:
--   market >= 5x median  -> the median (a lone high listing), caution
--   market < 0.8x median -> the market (a falling market), no resale recommendation
--   median only (no current scan) -> the median, no resale recommendation
D.LONE_HIGH_RATIO, D.FALLING_RATIO = 5, 0.8
local WHY = { falling = "falling market (below its median)", stale = "no current price", diverging = "last price far from its median",
              lone_high = "a lone high listing (median used)", thin = "thin market", provisional = "short price history",
              no_price = "no price", short_depth = "not enough listed", not_listed = "not listed now" }
local WHY_ORDER = { "no_price", "falling", "stale", "diverging", "lone_high", "thin", "provisional", "short_depth", "not_listed" }

function D.why(flags, listings, days)
  local out = {}
  for _, f in ipairs(WHY_ORDER) do
    if flags and flags[f] then
      local w = WHY[f]
      if f == "thin" and listings then w = "thin market (" .. listings .. " listing" .. (listings == 1 and "" or "s") .. ")" end
      if f == "provisional" and days then w = "only " .. days .. " day" .. (days == 1 and "" or "s") .. " of history" end
      out[#out + 1] = w
    end
  end
  return table.concat(out, ", ")
end

function D.resale(e, kind)
  if not e then return nil end
  if e.trust then
    if e.basis == "none" then return nil end
    local v = e.rs or e.mv or (e.basis ~= "live" and e.med) or nil
    if not v or v <= 0 then return nil end
    local why = D.why(e.flags, e.listings, e.days)
    if why == "" and e.vd ~= "ok" then why = "low confidence" end
    return { value = v, vd = e.vd or "caution", why = why, conf = e.conf, age = D.rowAge(e.ag, kind), basis = e.basis,
             flags = e.flags, days = e.days, trust = true }
  end
  local mv, med = e.mv, e.med
  local age = D.age(kind)
  if mv and med and mv >= D.LONE_HIGH_RATIO * med then
    return { value = med, vd = "caution", why = WHY.lone_high, basis = "median", flags = { lone_high = true }, age = age }
  elseif mv and med and mv < D.FALLING_RATIO * med then
    return { value = mv, vd = "no", why = WHY.falling, basis = "live", flags = { falling = true }, age = age }
  elseif mv then
    return { value = mv, vd = "caution", why = "", basis = "live", flags = {}, age = age }
  elseif med then
    return { value = med, vd = "no", why = WHY.stale, basis = "median", flags = { stale = true }, age = age }
  end
  return nil
end

-- "N-day median" (honest N from the app; older files: "median")
function D.medianLabel(e)
  if e and e.days and e.days > 0 then return e.days .. "-day median" end
  return "Median"
end

-- ── the shared trust badge (TRU-013/014): "62% · live 35m", coloured ──────────
local BASIS_WORD = { live = "live", last_seen = "last seen", median = "median", vendor = "vendor", user = "yours",
                     crafted = "crafted", none = "no price" }
local function shortAge(sec)
  if not sec then return "?" end
  if sec < 90 then return "now" end
  if sec < 5400 then return math.floor(sec / 60) .. "m" end
  if sec < 172800 then return math.floor(sec / 3600) .. "h" end
  return math.floor(sec / 86400) .. "d"
end
ns.shortAge = shortAge
-- the badge's colour codes: the palette's good / warn / bad, set by Style.lua (it loads after this file)
D.BADGE_GOOD, D.BADGE_WARN, D.BADGE_BAD = "|cffffffff", "|cffffffff", "|cffffffff"
-- the game's own coin colours (gold, silver, copper): data, not the palette; one copy for Data.lua and Tabs.lua (audit L9)
D.COIN = { g = "|cffffd700", s = "|cffc7c7cf", c = "|cffeda55f" }
-- t: { conf (0-1), age (s), basis, vd } -> text (with colour codes), plain text, colour code.
-- "High 80% · live 10m": the dashboard's word (High from 0.70, Medium from 0.40, else Low; Style.lua ui.confLevel),
-- the figure, what the price is based on and how old it is. Data past the 12 h a scan stays current keeps its word
-- but never reads as live: a "stale" marker, a live basis says "last scan" (web/app.js trustBadge), and the colour
-- is capped at amber ("High 90% · stale · last scan 3d", amber; a stale Low stays red). The colour follows the word
-- (High green, Medium amber, Low red), at most amber for a careful verdict, stale data or a price that isn't live,
-- and red for "don't" or no price.
local LEVEL_CODE = { High = "good", Medium = "warn", Low = "bad" }
function ns.trustBadge(t)
  if not t then return "", "", nil end
  local stale = (t.age and t.age > D.LIVE_MAX) and true or false
  local word = (t.conf and ns.ui and ns.ui.confLevel) and (ns.ui.confLevel(t.conf, stale)) or nil
  local lvl = LEVEL_CODE[word or ""] or "good"
  if t.vd == "no" or t.basis == "none" then lvl = "bad"
  elseif lvl == "good" and (t.vd == "caution" or stale or (t.basis and t.basis ~= "live")) then lvl = "warn" end
  local col = lvl == "bad" and D.BADGE_BAD or lvl == "warn" and D.BADGE_WARN or D.BADGE_GOOD
  local parts = {}
  local head = word or ""
  if t.conf then head = head .. (head ~= "" and " " or "") .. math.floor(t.conf * 100 + 0.5) .. "%" end
  if head ~= "" then parts[#parts + 1] = head end
  if stale then parts[#parts + 1] = "stale" end
  local basis = t.basis or "live"
  parts[#parts + 1] = ((stale and basis == "live") and "last scan" or (BASIS_WORD[basis] or basis or "")) .. " " .. shortAge(t.age)
  local plain = table.concat(parts, " · ")
  return col .. plain .. "|r", plain, col
end

-- Disenchanting: what an item of a class/quality/item-level band disenchants into, per band only (sent by
-- the app: disenchanting/rates.py RatedTable.export): [class, quality, minLevel, maxLevel, "mat:per;...",
-- "mat:chance%:lo:hi;..." (chance / range; '' unknown), rates] with rates "y<n>" your own rates from n
-- disenchants, "b<n>" blended with n of yours, "t" typical. Older files have the first five fields only.
-- Valued at this house. { value, net, mats, detail, src, n } or nil.
local deFor, deBands = nil, nil
local function bands()
  if deFor == GoldIntelData then return deBands end
  deFor, deBands = GoldIntelData, false
  local de = D.ok() and GoldIntelData.de
  if type(de) == "table" and type(de.bands) == "table" then
    deBands = {}
    for _, b in ipairs(de.bands) do
      local mats = {}
      for id, per in string.gmatch(b[5] or "", "(%d+):([%d%.]+)") do mats[#mats + 1] = { tonumber(id), tonumber(per) } end
      local det = {}
      for id, ch, lo, hi in string.gmatch(type(b[6]) == "string" and b[6] or "", "(%d+):([%d%.]*):(%d*):(%d*)") do
        det[tonumber(id)] = { chance = tonumber(ch) and tonumber(ch) / 100 or nil, lo = tonumber(lo), hi = tonumber(hi) }
      end
      local src, n = string.match(type(b[7]) == "string" and b[7] or "", "^([ybt])(%d*)$")
      deBands[#deBands + 1] = { cls = b[1], q = b[2], lo = b[3], hi = b[4], mats = mats, det = det,
                                src = src or "t", n = tonumber(n) or 0 }
    end
  end
  return deBands
end

function D.isEnchanter()
  return D.ok() and type(GoldIntelData.de) == "table" and GoldIntelData.de.ench == true
end

-- The AH cut: the ONE table on the addon side (GI-061). The app ships its own (fees.py) in
-- GoldIntelData.fees = { cut = { alliance, horde, neutral }, default }; this built-in copy is only used
-- without an app file. An unknown house gets the highest rate, so a profit is never overstated.
local CUT = { neutral = 0.15, horde = 0.05, alliance = 0.05 }
local CUT_DEFAULT = 0.15
function D.cutRate(kind)
  local f = type(GoldIntelData) == "table" and type(GoldIntelData.fees) == "table" and GoldIntelData.fees or nil
  local t = f and type(f.cut) == "table" and f.cut or CUT
  local r = t[kind]
  if type(r) == "number" and r >= 0 and r < 1 then return r end
  local d = f and f.default
  if type(d) == "number" and d >= 0 and d < 1 then return d end
  return CUT_DEFAULT
end
-- "15%" for the house kind, for labels
function D.cutLabel(kind) return string.format("%d%%", math.floor(D.cutRate(kind) * 100 + 0.5)) end

-- The deposit of one posting of `qty` here, and how it is known: (copper, hours, "quote" | "estimate") or
-- (nil, nil, why). The deposit is refunded when the auction sells and lost when it expires.
--   1. "quote": what the game quoted or charged you for this item, quantity and kind of house (Deposits.lua), the
--      longest listing length you have one for (the costliest risk);
--   2. "estimate": the reported formula (rate x vendor price x units, x5 at the neutral house, at least 1c), ONLY
--      for a kind of house and listing length where the app found it fits YOUR learned deposits (GoldIntelData.dep:
--      market/deposit_estimate.py), with the vendor price your client reports;
--   3. otherwise nil: "unverified" (a vendor price is known but the formula is not confirmed) or "no vendor price".
function D.depositFor(itemID, kind, qty)
  qty = (type(qty) == "number" and qty > 0) and qty or 1
  local saved = GoldIntelDB.deposits
  if type(saved) == "table" then
    for code = 3, 1, -1 do
      local v = saved[string.format("%d:%d:%d:%s", itemID, qty, code, kind)]
      local d = type(v) == "string" and tonumber(string.match(v, "^(%d+),"))
      if d then return d, ns.durationHours and (ns.durationHours(code)) or nil, "quote" end
    end
  end
  local cat = GoldIntelDB.items and GoldIntelDB.items[itemID]
  local vendor = type(cat) == "table" and tonumber(cat.sell) or nil
  if not vendor or vendor <= 0 then return nil, nil, "no vendor price" end
  local dep = D.ok() and type(GoldIntelData.dep) == "table" and GoldIntelData.dep or nil
  local ht = kind == "neutral" and "neutral" or "faction"
  local fits = dep and type(dep.fit) == "table" and dep.fit[ht]
  if type(fits) == "table" and type(dep.r) == "table" then
    local h = 0
    for _, x in ipairs(fits) do if type(x) == "number" and x > h then h = x end end
    local rate = h > 0 and tonumber(dep.r[tostring(h)] or dep.r[h]) or nil
    if rate and rate > 0 and rate < 10 then
      local raw = rate * vendor * qty * (ht == "neutral" and (tonumber(dep.nx) or 5) or 1)
      return math.max(tonumber(dep.min) or 1, math.ceil(raw - 1e-9)), h, "estimate"
    end
  end
  return nil, nil, "unverified"
end

-- Auctionator's own price for an item (its public API, Auctionator.API.v1): (copper, age in days or nil) or nil.
-- It has NO house (Auctionator keeps one list per player faction), so it is shown nowhere as a price of this house:
-- only the /gi price diagnostic reads it, labelled "house unknown" (SPEC-2 A4). Feature-detected and pcall-guarded: an Auctionator without
-- that API (or none at all) gives nil, never an error. NOT verified on the Forever client.
function D.auctionator(itemID)
  local api = type(Auctionator) == "table" and type(Auctionator.API) == "table" and Auctionator.API.v1 or nil
  if type(api) ~= "table" or type(api.GetAuctionPriceByItemID) ~= "function" then return nil end
  local ok, p = pcall(api.GetAuctionPriceByItemID, ns.ADDON or "GoldIntel", itemID)
  if not ok or type(p) ~= "number" or (ns.isSecret and ns.isSecret(p)) or p <= 0 then return nil end
  local age
  if type(api.GetAuctionAgeByItemID) == "function" then
    local ok2, a = pcall(api.GetAuctionAgeByItemID, ns.ADDON or "GoldIntel", itemID)
    if ok2 and type(a) == "number" and a >= 0 and not (ns.isSecret and ns.isSecret(a)) then age = a end
  end
  return math.floor(p), age
end
function D.disenchant(itemID, kind)
  local bs = bands()
  if not bs then return nil end
  kind = kind or D.currentKind()
  local cat = GoldIntelDB.items and GoldIntelDB.items[itemID]
  if not (cat and cat.cls and cat.ilvl) and ns.catalogItem then
    ns.catalogItem(itemID)
    cat = GoldIntelDB.items[itemID]
  end
  if not cat or not cat.cls or not cat.q or not cat.ilvl then return nil end
  -- wands can't be disenchanted on Forever. C_Item first: the bare global is gone there (GB-088)
  local instant = (C_Item and C_Item.GetItemInfoInstant) or GetItemInfoInstant
  if cat.cls == 2 and instant then
    local ok, _, _, _, _, _, _, sub = pcall(instant, itemID)
    if ok and sub == 19 then return nil end
  end
  local cut = D.cutRate(kind)
  for _, b in ipairs(bs) do
    if b.cls == cat.cls and b.q == cat.q and cat.ilvl >= b.lo and cat.ilvl <= b.hi then
      local total, priced, detail = 0, false, {}
      for _, m in ipairs(b.mats) do
        -- each material at what a sale fetches (the app's sell quote where the file has it, else value / median)
        local e = D.item(m[1], kind)
        local r = e and D.resale(e, kind)
        local v = r and r.value
        if e and not e.trust then v = v or e.mv or e.med end
        if v then total, priced = total + m[2] * v, true end
        local d = b.det[m[1]] or {}
        detail[#detail + 1] = { id = m[1], per = m[2], chance = d.chance, lo = d.lo, hi = d.hi, unit = v,
                                net = v and math.floor(m[2] * v * (1 - cut) + 0.5) or nil }
      end
      if not priced then return nil end
      local value = math.floor(total + 0.5)
      return { value = value, net = math.floor(value * (1 - cut)), mats = b.mats, detail = detail, src = b.src, n = b.n }
    end
  end
  return nil
end

-- The rates' label: "your rates, 34" / "blended, 7 of yours" / "typical" (disenchanting/rates.py)
function D.deRatesLabel(src, n)
  if src == "y" then return "your rates, " .. tostring(n or 0) end
  if src == "b" then return "blended" .. ((n or 0) > 0 and (", " .. n .. " of yours") or "") end
  return "typical"
end

-- The compact breakdown, the same in the tooltip and the Item intel tab: "1-2 Strange Dust 75% · Lesser Magic
-- Essence 20%" for the `top` most likely materials (+N more). detail = { { id, chance, lo, hi } ... }.
function D.deMatsText(detail, top)
  top = top or 2
  local parts, list = {}, {}
  for _, m in ipairs(detail or {}) do list[#list + 1] = m end
  table.sort(list, function(a, b)
    local ca, cb = a.chance or a.per or 0, b.chance or b.per or 0
    if ca ~= cb then return ca > cb end
    return (a.id or 0) < (b.id or 0)
  end)
  for i, m in ipairs(list) do
    if i > top then parts[#parts + 1] = "+" .. (#list - top) .. " more"; break end
    local q = ""
    if m.lo and m.hi and m.hi ~= m.lo then q = m.lo .. "-" .. m.hi .. " "
    elseif m.lo and m.lo > 1 then q = m.lo .. " " end
    local ch = ""
    if m.chance then
      ch = m.chance >= 0.01 and (" " .. math.floor(m.chance * 100 + 0.5) .. "%") or " <1%"
    end
    parts[#parts + 1] = q .. ns.itemName(m.id) .. ch
  end
  return table.concat(parts, " · ")
end

-- Drops: what a mob ("n") or node ("o") drops, from your own loot and Everloot (via the app), and what
-- one kill/gather is worth on average here: each item's chance x stack x the better of AH (after
-- the cut) and vendor. { value, kills, items = { {id, rate, qty, unit} } } or nil.
local dropCache, dropFor = {}, nil
function D.drops(kind, id, house)
  if not D.ok() then return nil end
  if dropFor ~= GoldIntelData then dropCache, dropFor = {}, GoldIntelData end
  local fd = type(GoldIntelData.drops) == "table" and GoldIntelData.drops or {}
  local raw = fd[kind] and fd[kind][id]
  -- your own kills/gathers so far (recorded as you loot, before any save): used when there's no
  -- data from the app for this mob, or when you've now looted it more often than that data covers
  local own = GoldIntelDB.drops and GoldIntelDB.drops[(kind == "n" and "npc:" or "object:") .. id]
  local fileKills = type(raw) == "string" and tonumber(raw:match("^(%d+)|")) or 0
  local useOwn = own and (own.w or 0) > 0 and (own.w >= fileKills)
  local fileCoin = kind == "n" and type(fd.c) == "table" and fd.c[id]
  if type(raw) ~= "string" and not useOwn and not fileCoin then return nil end
  house = house or D.currentKind()
  local key = kind .. id .. house .. (useOwn and (":" .. own.w .. ":" .. (own.cw or 0)) or "")
  if dropCache[key] then return dropCache[key] end
  local cut = D.cutRate(house)
  local entries = {}
  local out
  if useOwn then
    out = { kills = own.w, own = true, early = own.w < 10, items = {}, value = 0, priced = 0 }
    for iid, it in pairs(own.items or {}) do
      if (it.d or 0) > 0 then entries[#entries + 1] = { iid, it.d / own.w, (it.q or 0) / it.d } end
    end
    table.sort(entries, function(a, b) if a[2] ~= b[2] then return a[2] > b[2] end return a[1] < b[1] end)
  else
    local kills, list = (raw or "0|"):match("^(%d+)|(.*)$")
    out = { kills = tonumber(kills) or 0, items = {}, value = 0, priced = 0 }
    for iid, rate, qty in (list or ""):gmatch("(%d+):([%d%.]+):([%d%.]+)") do
      entries[#entries + 1] = { tonumber(iid), tonumber(rate), tonumber(qty) }
    end
  end
  for _, en in ipairs(entries) do
    local iid, rate, qty = en[1], en[2], en[3]
    local q = (qty and qty > 0) and qty or 1
    local e = D.item(iid, house)
    local cat = GoldIntelDB.items and GoldIntelDB.items[iid]
    local ah = e and (e.mv or e.med) and math.floor((e.mv or e.med) * (1 - cut)) or 0
    local unit = math.max(ah, cat and cat.sell or 0)
    if unit > 0 then out.priced = out.priced + 1 end
    out.value = out.value + rate * q * unit
    out.items[#out.items + 1] = { id = iid, rate = rate, qty = qty, unit = unit }
    if not ns.itemName(iid) or ns.itemName(iid):match("^item ") then ns.catalogItem(iid) end
  end
  -- coins per kill: your own (live), else the app's
  local coin
  if own and (own.cw or 0) > 0 then coin = (own.c or 0) / own.cw
  elseif fileCoin then coin = fileCoin end
  if coin and kind == "n" then
    out.coin = math.floor(coin + 0.5)
    out.value = out.value + coin
  end
  out.value = math.floor(out.value + 0.5)
  dropCache[key] = out
  return out
end

-- Auction it or vendor it? { auction = bool, text, net, resale } for one unit at this house, or nil with no prices.
-- Net AH value = the app's resale value (D.resale: its sell quote, guarded against lone high listings and
-- falling markets) after the house cut; deposit not included. "~" and the reason when it's not solid.
-- Disenchanting is an option only when one of your characters has Enchanting (from the app).
function D.verdict(itemID, kind)
  kind = kind or D.currentKind()
  local e = D.item(itemID, kind)
  local cat = GoldIntelDB.items and GoldIntelDB.items[itemID]
  local vendor = cat and cat.sell or 0
  local r = D.resale(e, kind)
  local value = r and r.value
  if not value then
    local de = D.isEnchanter() and D.disenchant(itemID, kind)
    if de and de.net > vendor then
      return { auction = false, disenchant = true, text = "Disenchant it (mats ~" .. ns.money(de.net) .. " after the cut)" }
    end
    if vendor > 0 then return { auction = false, text = "Vendor it (no AH price)" } end
    return nil
  end
  local net = math.floor(value * (1 - D.cutRate(kind)))
  local de = D.isEnchanter() and D.disenchant(itemID, kind)
  if de and de.net > net and de.net > vendor then
    return { auction = false, disenchant = true, text = "Disenchant it (mats ~" .. ns.money(de.net) .. " after the cut)" }
  end
  if vendor > 0 and net <= vendor then
    return { auction = false, text = "Vendor it (vendor pays " .. ns.money(vendor) .. ")" }
  end
  local text = "Auction it" .. (vendor > 0 and (" (+" .. ns.money(net - vendor) .. " over vendor)") or "")
  if e.dpd and e.dpd < 1 then text = text .. ", slow seller" end
  if r.vd ~= "ok" and r.why ~= "" then text = "~ " .. text .. " (" .. r.why .. ")" end
  return { auction = true, text = text, net = net, resale = r }
end

function D.vendorBuy(itemID)
  return D.ok() and GoldIntelData.vendor and (GoldIntelData.vendor[itemID] or GoldIntelData.vendor[tostring(itemID)]) or nil
end

-- crafting: recipeID -> { cost, profit, out }
function D.recipe(recipeID, kind)
  local m = D.market(kind)
  local raw = m and m.recipes and (m.recipes[recipeID] or m.recipes[tostring(recipeID)])
  if not raw then return nil end
  local c, p, o = string.match(raw, "^(-?%d+),(-?%d+),(%d+)")
  local r = { cost = tonumber(c), profit = tonumber(p), out = tonumber(o) }
  local cf, code, ag = string.match(raw, "^%-?%d+,%-?%d+,%d+,(%d+),([^,]*),?(%d*)")     -- trust (format minor 1)
  if cf then
    r.conf = tonumber(cf) / 100
    r.age = D.rowAge(tonumber(ag), kind)
    r.basis, r.flags = D.parseCode(code)
    r.vd = VERDICT[string.match(code, "[%?!]$") or ""]
    r.code, r.ag = code, tonumber(ag)
  end
  return r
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
        map[r.out] = { recipeID = tonumber(rid) or rid, cost = r.cost, profit = r.profit }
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

-- ── money text ─────────────────────────────────────────────────────────────
-- "1g 20s 5c", "20s", "1500" -> copper (nil if it doesn't read as money)
function ns.parseMoney(text)
  text = string.lower(tostring(text or "")):gsub("%s+", "")
  if text:match("^%d+$") then return tonumber(text) end
  local total, any = 0, false
  for n, unit in text:gmatch("(%d+)([gsc])") do
    total = total + tonumber(n) * (unit == "g" and 10000 or unit == "s" and 100 or 1)
    any = true
  end
  return any and total or nil
end

function ns.money(c)
  if not c then return "n/a" end
  c = math.floor(c + 0.5)
  local neg = c < 0
  if neg then c = -c end
  local g, s, cc = math.floor(c / 10000), math.floor(c / 100) % 100, c % 100
  local parts = {}
  -- the game's coin colours (gold, silver, copper), not the palette
  if g > 0 then table.insert(parts, D.COIN.g .. g .. "g|r") end
  if s > 0 then table.insert(parts, D.COIN.s .. s .. "s|r") end
  if cc > 0 or #parts == 0 then table.insert(parts, D.COIN.c .. cc .. "c|r") end
  return (neg and "-" or "") .. table.concat(parts, " ")
end

function ns.ago(sec)
  if not sec then return "unknown" end
  if sec < 90 then return "just now" end
  if sec < 5400 then return math.floor(sec / 60) .. " min ago" end
  if sec < 172800 then return math.floor(sec / 3600) .. " h ago" end
  return math.floor(sec / 86400) .. " days ago"
end

-- ── demand signals (GoldIntelData.ext.demand, companion/ingame/demand.py) ─────────────────────────────────
-- The app's "Demand jumps": items whose estimated sales a day jumped (last 3 days against the 10 before), with
-- whether the price has moved yet. Estimates from Gold Intel's own snapshots only. Indexed once per file and house.
D.DEMAND_VERSIONS = { [1] = true }
local demandIdx = { sec = nil, by = {} }
function D.demandSection()
  local ext = type(GoldIntelData) == "table" and GoldIntelData.ext
  local sec = type(ext) == "table" and ext.v == 1 and ext.demand
  if type(sec) ~= "table" or sec.err or not D.DEMAND_VERSIONS[sec.v] or type(sec.houses) ~= "table" then return nil end
  return sec
end
-- rows (best first, as the app sorted them) and the total before its cap, at house `kind`
function D.demandRows(kind)
  local sec = D.demandSection()
  local h = sec and sec.houses[kind or D.currentKind()]
  if type(h) ~= "table" or type(h.rows) ~= "table" then return {}, 0, sec end
  return h.rows, tonumber(h.total) or #h.rows, sec
end
-- the demand jump row of an item at house `kind`, or nil
function D.demandJump(id, kind)
  if type(id) ~= "number" or ns.isSecret(id) then return nil end
  local sec = D.demandSection()
  if not sec then return nil end
  kind = kind or D.currentKind()
  if demandIdx.sec ~= sec then demandIdx.sec, demandIdx.by = sec, {} end
  local by = demandIdx.by[kind]
  if not by then
    by = {}
    for _, r in ipairs((D.demandRows(kind))) do
      if type(r) == "table" and type(r.id) == "number" and type(r.r) == "number" and type(r.b) == "number" then by[r.id] = r end
    end
    demandIdx.by[kind] = by
  end
  return by[id]
end
local function perDay(v) return v >= 10 and tostring(math.floor(v + 0.5)) or string.format("%.1f", v) end
-- one row in words: "~12/day lately, was ~4 (price hasn't moved yet)"
function D.demandText(r)
  local price = r.p == "f" and "price hasn't moved yet"
    or (r.p == "u" and type(r.pc) == "number") and string.format("price already up %d%%", math.floor(r.pc * 100 + 0.5))
    or (r.p == "d" and type(r.pc) == "number") and string.format("price down %d%%", math.floor(-r.pc * 100 + 0.5))
    or nil
  return string.format("~%s/day lately, was ~%s%s", perDay(r.r), perDay(r.b), price and (" (" .. price .. ")") or "")
end

function ns.itemName(itemID)
  local e = GoldIntelDB.items[itemID]
  if e and e.name then return e.name end
  ns.catalogItem(itemID)
  e = GoldIntelDB.items[itemID]
  return e and e.name or ("item " .. tostring(itemID))
end

-- ── clean-up of data the app already imported ──────────────────────────────
-- GoldIntelData.ack[accountKey] says what the app stored from this account's saves:
--   format 2: { t = save stamp it covers, skip = { scan ids it could NOT store } }
--   format 1: a number (the save stamp)
-- Records up to t are in the app, so they can go: the saved file stays small, which keeps login,
-- /reload and every save fast. Scans named in skip stay (the app could not file them; you can delete
-- them in Settings), and anything newer than t stays. Cumulative records (drop counts, item names,
-- vendors, settings) are kept.
function ns.ackFor(db)
  local a = D.ok() and type(GoldIntelData.ack) == "table" and GoldIntelData.ack[db.accountKey]
  if type(a) == "number" then return a, {} end
  if type(a) == "table" and type(a.t) == "number" then
    local skip = {}
    for _, id in ipairs(type(a.skip) == "table" and a.skip or {}) do skip[tostring(id)] = true end
    return a.t, skip
  end
  return nil, {}
end

-- The ack's other fields (a table ack only), for the item stats stubs (Gear.lua): db = the id of the app
-- database that made this ack (an app that writes none doesn't know stubs), rs = 1 when that database
-- lacks readings the save only carried stubs for ("send them again"). nil for a number ack / no ack.
function ns.ackInfo(db)
  local a = D.ok() and type(GoldIntelData.ack) == "table" and GoldIntelData.ack[db.accountKey]
  if type(a) == "table" and type(a.t) == "number" then return a end
  return nil
end

function ns.pruneImported()
  local db = GoldIntelDB
  local ack, skip = ns.ackFor(db)
  if type(ack) ~= "number" or ack <= 0 then return 0 end
  if db.savedAt and ack > db.savedAt then return 0 end     -- can't have imported a save we never made
  local n = 0
  local function keepNewer(list, field, alt, skipIds)
    if type(list) ~= "table" then return list end
    local out = {}
    for _, e in ipairs(list) do
      local t = type(e) == "table" and (e[field] or (alt and e[alt]))
      local keep = skipIds and type(e) == "table" and e.id ~= nil and skipIds[tostring(e.id)]
      if t and t <= ack and not keep then n = n + 1 else out[#out + 1] = e end
      if keep then e.notImported = true end
    end
    return out
  end
  db.scans = keepNewer(db.scans, "tEnd", "t", skip)
  db.sessions = keepNewer(db.sessions, "endT")
  for _, c in pairs(db.characters or {}) do
    c.moneyLog = keepNewer(c.moneyLog, "t")
    c.sales = keepNewer(c.sales, "rt")
    c.purchases = keepNewer(c.purchases, "rt")
    c.returns = keepNewer(c.returns, "rt")
    c.disenchants = keepNewer(c.disenchants, "t")      -- Disenchant Tracker records (Disenchant.lua)
  end
  for key, p in pairs(db.positions or {}) do
    if type(p) == "table" and (p.t or 0) <= ack then db.positions[key] = nil; n = n + 1 end
  end
  ns.positionCount = nil
  if n > 0 then db.account.pruned = { n = n, t = ns.now(), upTo = ack } end
  return n
end

-- The app's note on the last import of this account's save (format 2): what it stored and skipped.
function ns.importReceipt()
  local r = D.ok() and type(GoldIntelData.receipt) == "table" and GoldIntelData.receipt[GoldIntelDB.accountKey]
  return type(r) == "table" and r or nil
end

function ns.receiptText()
  local r = ns.importReceipt()
  if not r then return nil end
  local s = string.format("Last import by the app (%s): %d scan(s), %d listing(s), %d mail(s)",
    ns.ago(ns.now() - D.fileTime(r.t)), tonumber(r.scans) or 0, tonumber(r.rows) or 0, tonumber(r.mail) or 0)
  if D.skew then s = s .. D.clockNote() end
  if (tonumber(r.skipped) or 0) > 0 then
    s = s .. string.format(", " .. ns.col("warn") .. "%d scan(s) not imported (kept here)|r", r.skipped)
  end
  if r.ok == 0 then s = s .. " " .. ns.col("warn") .. "- incomplete, nothing was cleaned up|r" end
  local cart = tonumber(r.cart) or 0
  if cart > 0 then          -- GB-026: the game said "Added ... to your cart"; the app's cart was full
    s = s .. string.format(", " .. ns.col("warn") .. "%d cart line(s) not added: the app's cart is full|r", cart)
  end
  if type(r.msg) == "string" and r.msg ~= "" then s = s .. "\n  " .. r.msg end
  return s
end

ns.on("ADDON_LOADED", function(_, name)
  if name ~= ns.ADDON then return end
  local ok, err = pcall(ns.pruneImported)
  if not ok then ns.logError("prune", err) end
end)

ns.on("PLAYER_LOGIN", function()
  C_Timer.After(6, function()
    local p = D.formatProblem()
    if p then ns.print(p) end
    local r = ns.importReceipt()
    -- also when the app refused cart lines added in game (GB-026): else they vanish without a word
    if r and ((tonumber(r.skipped) or 0) > 0 or r.ok == 0 or (tonumber(r.cart) or 0) > 0) then
      ns.print(ns.receiptText())
    end
  end)
end)

-- ── your own auctions: the one reading of their price (GI-031) ──────────────
-- OwnedAuctionInfo.buyoutAmount is per unit for a commodity and for the whole auction otherwise.
-- Whether the item is a commodity comes from the item key (C_AuctionHouse.GetItemKeyInfo().isCommodity;
-- GetItemCommodityStatus needs a bag slot, which a listed auction doesn't have). nil while the game
-- hasn't loaded the key yet: the caller then re-reads on ITEM_KEY_ITEM_INFO_RECEIVED instead of
-- guessing. Seen in the client (2026-11-28, Neutral AH): 326 Aquadynamic Fish Attractors listed at
-- 4s 54c each read buyoutAmount 454, i.e. per unit (C-06). The app reads lines without a unit the same
-- way (core/goldintel/market/owned.py).
function ns.auctionIsCommodity(itemKey)
  local A = C_AuctionHouse
  local id = type(itemKey) == "table" and itemKey.itemID
  if not A or not A.GetItemKeyInfo or type(id) ~= "number" or ns.isSecret(id) then return nil end
  local ok, info = ns.safe(A.GetItemKeyInfo, itemKey)
  if ok and type(info) == "table" and type(info.isCommodity) == "boolean" then return info.isCommodity end
  return nil
end

-- unit, total (whole auction), known (false: commodity status unknown; unit/total assume an item)
function ns.ownedAuctionPrice(a)
  local qty = tonumber(a and a.quantity) or 1
  local raw = tonumber(a and a.buyoutAmount)
  if not raw or raw <= 0 or ns.isSecret(raw) then return nil, nil, false end
  local commodity = ns.auctionIsCommodity(a.itemKey)
  if commodity == nil and qty > 1 and a.itemKey then
    -- the stack size, from the catalogue or the client's item cache: stackable = commodity
    local id = a.itemKey.itemID
    local cat = GoldIntelDB and GoldIntelDB.items and GoldIntelDB.items[id]
    local st = cat and tonumber(cat.stack)
    if not st and type(id) == "number" then
      local fn = (C_Item and C_Item.GetItemInfo) or GetItemInfo
      local ok, name, _, _, _, _, _, _, stack = ns.safe(fn, id)
      if ok and name and not ns.isSecret(stack) then st = tonumber(stack) end
    end
    if st then commodity = st > 1 end
  end
  if commodity then return raw, raw * qty, true end
  local unit = qty > 1 and math.floor(raw / qty) or raw
  return unit, raw, commodity ~= nil
end

-- One saved owned-auction line ('id,qty,buyout,status,timeLeft,auctionID[,unit]', AHButton.lua) of item
-- `id` -> the whole auction's buyout, qty; nil for another item or no price. With a unit the buyout is
-- the whole auction; without one it is the raw buyoutAmount: read as ns.ownedAuctionPrice does.
function ns.ownedLineTotal(line, id)
  local lid, qty, buyout, unit = string.match(tostring(line), "^(%d+),(%d+),(%d+),[^,]*,[^,]*,[^,]*,?(%d*)")
  if not lid then lid, qty, buyout = string.match(tostring(line), "^(%d+),(%d+),(%d+)") end
  lid, qty, buyout = tonumber(lid), tonumber(qty) or 1, tonumber(buyout)
  if lid ~= id or not buyout or buyout <= 0 then return nil end
  if unit and unit ~= "" then return buyout, qty end
  local _, total = ns.ownedAuctionPrice({ quantity = qty, buyoutAmount = buyout, itemKey = { itemID = lid } })
  return total, qty
end

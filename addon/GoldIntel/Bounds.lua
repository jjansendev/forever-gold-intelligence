-- Keeps SavedVariables bounded (GI-039), so /reload and logout stay fast even when the app hasn't
-- imported for a while, and reports how big the saved data is (Settings, /gi size).
--   items      a cache: entries older than 30 days that the app has already imported (its "ack") go;
--              the game re-reads them on demand. Never an entry the app hasn't seen.
--   npcLevels  over 3,000 mobs: the oldest the app has already imported go (the app merges min/max,
--              so nothing is lost)
--   drops      over 5,000 sources: new sources are not added (counted and shown, never silent): the
--              app replaces each source's totals on import, so an evicted source coming back would
--              overwrite its older, bigger counts
--   positions  over 6,000 (World.lua): new positions are not added (counted, one chat note per visit)
--   sessions   over 500 unimported sessions: the oldest go, with a chat warning and a count
--   deposits   capped at 3,000 rows in Deposits.lua (counted at load)
--   mail       over 2,000 unimported records per list (Mail.lua): the oldest go, counted, one chat note
-- Scans, mail records and the ack itself are handled elsewhere (Scanner.lua, Data.lua).
local _, ns = ...

local B = { ITEM_TTL = 30 * 86400, ITEMS = 20000, NPCS = 3000, DROPS = 5000, SESSIONS = 500 }
ns.bounds = B

-- the app's "imported up to here" for this account (same trust rule as ns.pruneImported), or nil
local function ackTime()
  local db = GoldIntelDB
  -- ns.ackFor reads both forms the app writes: a number (format 1) or { t =, skip = } (format 2, GB-032)
  local ack = ns.ackFor and ns.ackFor(db)
  if type(ack) ~= "number" or ack <= 0 then return nil end
  if db.savedAt and ack > db.savedAt then return nil end
  return ack
end
ns.ackTime = ackTime          -- Gear.lua: which item stats readings the app already has (sync Y3)

local function capped(what, n)
  local acc = GoldIntelDB.account
  acc.capped = acc.capped or {}
  acc.capped[what] = (acc.capped[what] or 0) + n
end
ns.noteCapped = capped        -- other files count what a cap made them drop (World.lua positions, GB-084)

-- drop acked entries of `tbl` (key -> { t }) oldest first until at most `cap` remain; plus, when ttl
-- is given, every acked entry older than ttl. Returns how many went.
local function trimAcked(tbl, cap, ack, ttl)
  if type(tbl) ~= "table" or not ack then return 0 end
  local now, removed, n, old = ns.now(), 0, 0, {}
  for k, e in pairs(tbl) do
    n = n + 1
    local t = type(e) == "table" and tonumber(e.t) or nil
    if t and t > 0 and t <= ack then
      if ttl and now - t > ttl then tbl[k] = nil; removed = removed + 1; n = n - 1
      else old[#old + 1] = { k = k, t = t } end
    end
  end
  if n > cap and #old > 0 then
    table.sort(old, function(a, b) if a.t ~= b.t then return a.t < b.t end; return tostring(a.k) < tostring(b.k) end)
    for i = 1, math.min(#old, n - cap) do tbl[old[i].k] = nil; removed = removed + 1 end
  end
  return removed
end

function ns.capSessions()
  local list = GoldIntelDB.sessions
  if type(list) ~= "table" or #list <= B.SESSIONS then return 0 end
  local over = #list - B.SESSIONS
  for _ = 1, over do table.remove(list, 1) end
  capped("sessions", over)
  ns.print(string.format("%d oldest farming session(s) dropped: more than %d waiting for the app. Save (/gi save) with the app running.", over, B.SESSIONS))
  return over
end

-- may a new drop source be added? (World.lua asks before creating one)
function ns.dropsRoom()
  local d = GoldIntelDB.drops
  if type(d) ~= "table" then return true end
  if not B.dropsN then B.dropsN = 0; for _ in pairs(d) do B.dropsN = B.dropsN + 1 end end
  if B.dropsN < B.DROPS then B.dropsN = B.dropsN + 1; return true end
  capped("drops", 1)
  return false
end

function ns.applyBounds()
  local db = GoldIntelDB
  local ack = ackTime()
  local out = { items = trimAcked(db.items, B.ITEMS, ack, B.ITEM_TTL), npcLevels = trimAcked(db.npcLevels, B.NPCS, ack) }
  out.sessions = ns.capSessions()
  -- item stats readings the app has and no use is left for (Gear.lua); at load, so never during play
  if ns.verifyItemStubs then out.itemStubs = ns.verifyItemStubs() end     -- stubs of another / restored database
  if ns.pruneItemStats then out.itemStats = ns.pruneItemStats() end
  B.dropsN = nil
  B.last = out
  return out
end

ns.on("ADDON_LOADED", function(_, name)
  if name ~= ns.ADDON then return end
  local ok, err = pcall(ns.applyBounds)
  if not ok then ns.logError("bounds", err) end
end)

-- ── how big is the saved data? ─────────────────────────────────────────────
-- An estimate of the SavedVariables file WoW writes (strings + numbers + key/indent overhead),
-- per top-level section. Walks everything once: only on demand (Settings opening, /gi size).
local function size(v, depth, seen)
  local t = type(v)
  if t == "string" then return #v + 3 end
  if t == "number" then return 8 end
  if t == "boolean" then return 5 end
  if t ~= "table" or seen[v] then return 3 end
  seen[v] = true
  local n = 4 + depth
  for k, x in pairs(v) do
    n = n + size(k, depth + 1, seen) + size(x, depth + 1, seen) + 6 + depth
  end
  return n
end

function ns.svSize()
  local db = GoldIntelDB or {}
  local parts, total, seen = {}, 0, {}
  for k, v in pairs(db) do
    local n = size(v, 1, seen)
    parts[#parts + 1] = { k = tostring(k), n = n }
    total = total + n
  end
  if GoldIntelCharDB then total = total + size(GoldIntelCharDB, 1, seen) end
  table.sort(parts, function(a, b) if a.n ~= b.n then return a.n > b.n end; return a.k < b.k end)
  return total, parts
end

local function mb(n) return n >= 1048576 and string.format("%.1f MB", n / 1048576) or string.format("%d KB", math.ceil(n / 1024)) end

function ns.svSizeText()
  local total, parts = ns.svSize()
  local top = {}
  for i = 1, math.min(4, #parts) do top[#top + 1] = parts[i].k .. " " .. mb(parts[i].n) end
  local capN = 0
  for _, n in pairs((GoldIntelDB.account or {}).capped or {}) do capN = capN + n end
  return string.format("Saved data: about %s (%s).%s", mb(total), table.concat(top, ", "),
    capN > 0 and string.format(" %d record(s) not kept because a cap was reached: save with the app running.", capN) or "")
end

-- ── windows stay on screen (after a resize or a scale change) ──────────────
-- dx, dy that bring the rectangle (left, right, top, bottom; UIParent units) inside a screen sw x sh.
-- The top-left wins when the rectangle is bigger than the screen, so the title bar (drag, close, Ctrl+wheel)
-- is always reachable.
function B.fitRect(l, r, t, b, sw, sh)
  local dx, dy = 0, 0
  if r > sw then dx = sw - r end
  if l + dx < 0 then dx = -l end
  if b < 0 then dy = -b end
  if t + dy > sh then dy = sh - t end
  return dx, dy
end

-- Move `f` back on screen if a resize or scale change pushed it off. Returns true when it moved.
-- Frames anchored to something other than the screen (docked, beside the AH) are left alone: their host
-- decides. Unknown geometry (an API missing): nothing happens.
function ns.keepOnScreen(f)
  if not (f and f.GetLeft and UIParent) then return false end
  local ok, l, r, t, b = pcall(function() return f:GetLeft(), f:GetRight(), f:GetTop(), f:GetBottom() end)
  if not (ok and type(l) == "number" and type(r) == "number" and type(t) == "number" and type(b) == "number") then return false end
  local okS, s = pcall(function() return f:GetEffectiveScale() / UIParent:GetEffectiveScale() end)
  if not okS or type(s) ~= "number" or s <= 0 then s = 1 end
  local sw, sh = UIParent:GetWidth(), UIParent:GetHeight()
  if type(sw) ~= "number" or type(sh) ~= "number" or sw <= 0 or sh <= 0 then return false end
  local dx, dy = B.fitRect(l * s, r * s, t * s, b * s, sw, sh)
  if math.abs(dx) < 0.5 and math.abs(dy) < 0.5 then return false end
  f:ClearAllPoints()
  f:SetPoint("TOPLEFT", UIParent, "BOTTOMLEFT", (l * s + dx) / s, (t * s + dy) / s)
  return true
end

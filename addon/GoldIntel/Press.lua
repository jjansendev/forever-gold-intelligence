-- One key or mouse press, one Auction House request.
-- The user's rule (and, for some calls, Blizzard's): every AH search, scan, post, cancel and buy runs
-- on a press of a Gold Intel button, row, key binding or slash command, one request per press. Nothing
-- reaches the AH from a timer or an event handler.
--   ns.pressed(fn)              wraps a click / key / slash handler: while it runs, ONE AH request may go
--   ns.ahRequest(what, fn, ...) sends that request (pcall), or refuses it: outside a press, or this press
--                               already sent one. Returns sent, result-or-error..., refused
--   ADDON_ACTION_FORBIDDEN / ADDON_ACTION_BLOCKED for this addon: recorded (/gi diag, the export) and
--   passed on as ns.emit("ACTION_BLOCKED", functionName, event)
-- Which AH calls the Forever client itself restricts, and which event it raises, is UNVERIFIED (in-client
-- checks C-02/C-03): this gate keeps the addon within the rule either way.
local ADDON, ns = ...

local P = { depth = 0, id = 0, token = false, sent = 0, refused = 0, perPress = {}, last = nil, lastRefusal = nil }
ns.press = P

-- Run fn as the handler of one hardware press. Nested presses (a button calling another handler) are
-- the same press. Errors still reach the game's error handler, after the press state is reset.
function ns.pressed(fn)
  return function(...)
    P.depth = P.depth + 1
    if P.depth == 1 then P.id = P.id + 1; P.token = true end
    local r = { pcall(fn, ...) }
    P.depth = P.depth - 1
    if P.depth == 0 then P.token = false end
    if not r[1] then error(r[2], 0) end
    return unpack(r, 2)
  end
end

-- true when this press may still send its one AH request
function ns.canRequest() return P.depth > 0 and P.token end

-- Remember why a request didn't go (/gi diag shows the last one; the row that was clicked says it too).
function ns.noteRefusal(what, why, id)
  P.refused = P.refused + 1
  P.lastRefusal = { what = what, why = why, t = GetTime(), id = id }
  return P.lastRefusal
end

-- Send one AH request now (inside a press, the press's first), else refuse it.
function ns.ahRequest(what, fn, ...)
  if P.depth == 0 or not P.token then
    ns.noteRefusal(what, P.depth == 0 and "no press" or "one per press")
    return false, P.lastRefusal.why, true
  end
  if type(fn) ~= "function" then ns.noteRefusal(what, "not available on this client"); return false, "not available on this client", false end
  -- the AH's outgoing-message throttle (GB-089): a request it isn't ready for would be dropped. Refused
  -- (busy, a search still on its way, just dropped), the press's request isn't spent: press again.
  local ready, busyWhy = ns.ahReady(what)
  if not ready then
    ns.noteRefusal(what, busyWhy)
    return false, busyWhy, true
  end
  P.token = false
  P.sent = P.sent + 1
  P.perPress[P.id] = (P.perPress[P.id] or 0) + 1
  P.last = { what = what, t = GetTime(), press = P.id }
  P.seq = (P.seq or 0) + 1
  local seq = P.seq
  P.inCall = seq
  local r = { pcall(fn, ...) }
  P.inCall = nil
  if not r[1] then P.last.failed = tostring(r[2]); return false, tostring(r[2]), false end
  -- the client raised FORBIDDEN / BLOCKED while we called it: the request didn't go
  if P.blockedCall == seq then P.last.failed = "blocked by the client"; return false, "blocked by the client", false end
  if what == "SendSearchQuery" then ns.throttle.search = { t = GetTime() } end     -- waiting for its results (below)
  return true, unpack(r, 2)
end

-- Abandon a commodity quote the addon itself asked for (GB-090): C_AuctionHouse.CancelCommoditiesPurchase
-- sends no search, post, cancel or buy; it only releases the quote a press started. It may run outside a press
-- for that alone (the price went up past your max, no answer in time, the AH closed), once per quote, and is
-- counted for /gi diag apart from the requests. Nothing else may use this path.
function ns.releaseQuote(why)
  local A = C_AuctionHouse
  if not (A and A.CancelCommoditiesPurchase) then return false end
  P.released = (P.released or 0) + 1
  P.lastRelease = { why = why, t = GetTime(), press = P.depth > 0 or nil }
  return (pcall(A.CancelCommoditiesPurchase))
end

-- ── the AH's outgoing-message throttle ──────────────────────────────────────
-- C_AuctionHouse.IsThrottledMessageSystemReady is ADVISORY here. On retail it can read false until
-- AUCTION_HOUSE_THROTTLED_SYSTEM_READY; what Forever 1.60.1 returns, and which of the throttle events it
-- raises, is UNVERIFIED (in-client checks C-40..C-43). Trusting a false that never turns true refused every
-- click for good (the cart-row bug, 2026-11-29). So a request is refused only while something is really
-- on its way, and never for longer than a few seconds:
--   * the AH dropped a message under DROP_HOLD s ago (AUCTION_HOUSE_THROTTLED_MESSAGE_DROPPED)      "dropped"
--   * the API doesn't say ready (false; or absent / erroring) AND a message is in flight:
--       a throttle QUEUED/SENT event without its RESPONSE_RECEIVED, under INFLIGHT_MAX s ago;
--       with the API reading false also: a search of ours without its results (under SEARCH_WAIT s),
--       or our own last request under OWN_HOLD s ago and not answered       "search in flight" / "busy"
-- The API reading true always lets it go; "not ready" with nothing in flight is let through and counted
-- (/gi diag: "overridden").
local TH = { overridden = 0, events = {}, registered = {} }
ns.throttle = TH
local DROP_HOLD, SEARCH_WAIT, INFLIGHT_MAX, OWN_HOLD = 1.5, 3, 5, 1
TH.limits = { drop = DROP_HOLD, search = SEARCH_WAIT, inflight = INFLIGHT_MAX, own = OWN_HOLD }

-- the API's answer: true / false / nil (no API) / "error"
function TH.api()
  local A = C_AuctionHouse
  TH.hasApi = (A and type(A.IsThrottledMessageSystemReady) == "function") and true or false
  if not TH.hasApi then TH.lastApi = nil; return nil end
  local ok, ready = pcall(A.IsThrottledMessageSystemReady)
  if not ok then TH.lastApi = "error" elseif ready == false then TH.lastApi = false else TH.lastApi = true end
  TH.lastApiAt = GetTime()
  return TH.lastApi
end

function TH.inFlight(now)
  now = now or GetTime()
  return TH.sentAt ~= nil and (TH.answeredAt == nil or TH.answeredAt < TH.sentAt) and now - TH.sentAt < INFLIGHT_MAX
end

-- ready, why: may an AH request (what) go now?
function ns.ahReady(what)
  local now = GetTime()
  if TH.droppedAt and now - TH.droppedAt < DROP_HOLD then return false, "dropped" end
  local api = TH.api()
  if api == true then return true end
  local sr = TH.search
  local searching = sr ~= nil and now - sr.t < SEARCH_WAIT
  local busy = TH.inFlight(now)
  if api == false and not busy then
    local l = P.last
    busy = searching or (l ~= nil and not l.answered and now - (l.t or 0) < OWN_HOLD)
  end
  if busy then return false, (searching and what == "SendSearchQuery") and "search in flight" or "busy" end
  if api == false then TH.overridden = TH.overridden + 1 end
  return true
end

-- what answers an item search (any item: one search is in flight at a time)
local function searchAnswered()
  TH.search = nil
  if P.last and P.last.what == "SendSearchQuery" then P.last.answered = true end
end
ns.on("COMMODITY_SEARCH_RESULTS_UPDATED", searchAnswered)
ns.on("ITEM_SEARCH_RESULTS_UPDATED", searchAnswered)
ns.on("AUCTION_HOUSE_CLOSED", function() TH.search, TH.sentAt, TH.droppedAt = nil, nil, nil end)

-- the throttle's own events, each registered only where the client has it
local THROTTLE_EVENTS = {
  AUCTION_HOUSE_THROTTLED_MESSAGE_QUEUED = function(now) TH.sentAt = now end,
  AUCTION_HOUSE_THROTTLED_MESSAGE_SENT = function(now) TH.sentAt = now end,
  AUCTION_HOUSE_THROTTLED_MESSAGE_RESPONSE_RECEIVED = function(now) TH.answeredAt = now; TH.search = nil end,
  AUCTION_HOUSE_THROTTLED_MESSAGE_DROPPED = function(now) TH.droppedAt = now; TH.answeredAt = now; TH.search = nil end,
  AUCTION_HOUSE_THROTTLED_SYSTEM_READY = function(now) TH.readyAt = now; TH.answeredAt = now; TH.droppedAt = nil end,
}
do
  local f = CreateFrame("Frame")
  for e in pairs(THROTTLE_EVENTS) do
    if pcall(f.RegisterEvent, f, e) then TH.registered[#TH.registered + 1] = e end
  end
  table.sort(TH.registered)
  f:SetScript("OnEvent", function(_, e)
    local h = THROTTLE_EVENTS[e]
    if not h then return end
    TH.events[e] = (TH.events[e] or 0) + 1
    h(GetTime())
  end)
end

-- /gi diag: the press counters, the throttle and the last request / refusal (printed last)
function ns.pressDiagLines()
  local now = GetTime()
  local function ago(t) return t and string.format("%.1f s ago", now - t) or "never" end
  local out = {}
  if ns.ah and ns.ah.bz and ns.ah.bz.diagLine then out[#out + 1] = ns.ah.bz.diagLine() end
  local rm = ns.recipeMenuDiag
  if rm then
    out[#out + 1] = string.format("Recipe menu: last opened %.0f s ago, %s Blizzard's own menu; lines picked: %d",
      GetTime() - rm.t, rm.blizzard and "beside" or "without", rm.clicks)
  end
  out[#out + 1] = string.format("presses: %d, AH requests sent: %d, refused: %d", P.id, P.sent, P.refused)
  local api = TH.api()
  local evs = {}
  for _, e in ipairs(TH.registered) do evs[#evs + 1] = e:gsub("AUCTION_HOUSE_THROTTLED_", "") .. "=" .. (TH.events[e] or 0) end
  out[#out + 1] = string.format("AH throttle API: %s, now %s; 'not ready' overridden %d time(s); in flight: %s; events %s",
    TH.hasApi and "present" or "absent", api == nil and "-" or tostring(api), TH.overridden,
    TH.inFlight(now) and "yes" or "no", #evs > 0 and table.concat(evs, " ") or "none registered")
  local l = P.last
  out[#out + 1] = l and string.format("last AH request: %s, %s%s", l.what, ago(l.t), l.failed and (" (failed: " .. l.failed .. ")") or "")
    or "last AH request: none this session"
  local r = P.lastRefusal
  out[#out + 1] = r and string.format("last refusal: %s, why: %s, %s%s", tostring(r.what), tostring(r.why), ago(r.t),
    r.id and (" (item " .. tostring(r.id) .. ")") or "") or "last refusal: none this session"
  if ns.ah and ns.ah.searchDiagLine then out[#out + 1] = ns.ah.searchDiagLine() end
  return out
end

-- A short message for a refused or deferred request (shown on the action bar).
function ns.refusalText(why)
  if why == "busy" then return "The Auction House is busy: press again in a moment." end
  if why == "search in flight" then return "The last search hasn't answered yet: press again in a moment." end
  if why == "dropped" then return "The Auction House dropped the last request (too many at once): press again." end
  if why == "ah closed" then return "Open the Auction House first: a row searches it while it's open." end
  if why == "no item key" then return "The game couldn't make a search for this item (not loaded yet): press again." end
  if why == "not available on this client" then return "This client has no addon AH search: use Blizzard's search box." end
  if why == "one per press" then return "One Auction House request per press: press again." end
  if why == "blocked by the client" then return "The game blocked this Gold Intel action: see /gi diag." end
  if why == "no press" then return "Press the button (or your key) to do this: Gold Intel never queries the AH on its own." end
  return "Couldn't reach the Auction House: " .. tostring(why)
end

-- ── blocked / forbidden actions ────────────────────────────────────────────
-- FORBIDDEN: a call addons may never make (or not without a press). BLOCKED: a protected call from
-- tainted code. Both name the function; features react through the ACTION_BLOCKED message.
local function onBlocked(event, addon, fn)
  if addon ~= ADDON then return end
  fn = type(fn) == "string" and not ns.isSecret(fn) and fn or "?"
  if P.inCall then P.blockedCall = P.inCall end
  local db = GoldIntelDB
  if db then
    db.diagnostics = db.diagnostics or {}
    local list = db.diagnostics.blocked or {}
    db.diagnostics.blocked = list
    list[#list + 1] = { t = ns.now(), event = event, fn = fn, press = P.depth > 0 or nil }
    while #list > 20 do table.remove(list, 1) end
  end
  ns.emit("ACTION_BLOCKED", fn, event)
end
ns.on("ADDON_ACTION_FORBIDDEN", onBlocked)
ns.on("ADDON_ACTION_BLOCKED", onBlocked)

-- Slash commands are typed (a key press): every /gi command is a press. Wrapped once all files have
-- added their commands.
ns.on("PLAYER_LOGIN", function()
  if P.slashWrapped or not (SlashCmdList and SlashCmdList.GOLDINTEL) then return end
  P.slashWrapped = true
  SlashCmdList.GOLDINTEL = ns.pressed(SlashCmdList.GOLDINTEL)
end)

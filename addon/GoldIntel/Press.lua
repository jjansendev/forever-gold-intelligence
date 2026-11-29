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

function ns.inPress() return P.depth > 0 end
-- true when this press may still send its one AH request
function ns.canRequest() return P.depth > 0 and P.token end

-- Send one AH request now (inside a press, the press's first), else refuse it.
function ns.ahRequest(what, fn, ...)
  if P.depth == 0 or not P.token then
    P.refused = P.refused + 1
    P.lastRefusal = { what = what, why = P.depth == 0 and "no press" or "one per press", t = GetTime() }
    return false, P.lastRefusal.why, true
  end
  if type(fn) ~= "function" then return false, "not available on this client", false end
  -- the AH's outgoing-message throttle (GB-089): a request it isn't ready for would be dropped (and the
  -- action would wait 15 s for nothing). Refused as "busy", the press's request isn't spent: press again.
  if not ns.ahReady() then
    P.refused = P.refused + 1
    P.lastRefusal = { what = what, why = "busy", t = GetTime() }
    return false, "busy", true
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
  if not r[1] then return false, tostring(r[2]), false end
  -- the client raised FORBIDDEN / BLOCKED while we called it: the request didn't go
  if P.blockedCall == seq then return false, "blocked by the client", false end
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

-- The AH's own outgoing-message throttle (feature-detected).
function ns.ahReady()
  local A = C_AuctionHouse
  if not (A and A.IsThrottledMessageSystemReady) then return true end
  local ok, ready = pcall(A.IsThrottledMessageSystemReady)
  return not ok or ready ~= false
end

-- A short message for a refused or deferred request (shown on the action bar).
function ns.refusalText(why)
  if why == "busy" then return "The Auction House is busy: press again in a moment." end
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

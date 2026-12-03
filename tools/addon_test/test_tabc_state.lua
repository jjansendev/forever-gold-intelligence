-- Tab audit batch C (stale data, clocks, status lines, saved state):
--   TAB-GAMEB-001  tab ages and "since the app's data" counts use the clock-skew correction (D.fileTime)
--   TAB-GAMEB-002  cart adds, watch/tracker requests, disenchants, crafts, trainer data count as unsaved
--   TAB-GAMEB-003  read-only (newer saved data): no "Save it now?" offer; Home, the badge and Settings say so
--   TAB-GAMEA-004  after a full scan the 15-minute cooldown shows next to "Scan complete"
--   TAB-GAMEA-005  the action bar's old message gives way: sniper page read, search answered, confirm pressed
--   TAB-GAMEA-006  another house's auctions, undercuts and search badges don't carry over
--   TAB-PAR-008    the Deals tab's "Upcoming: <event> in N days" counts from today, not from the build
local T = {}

local function data()
  return { v = 1, t = MOCK.time, vendor = {},
    markets = {
      horde = { t = MOCK.time - 600, items = { [2589] = "120,110,40,130,", [2772] = "500,480,10,520," },
                deals = {}, shopping = {}, watch = {}, recipes = {} },
      neutral = { t = MOCK.time - 600, items = { [2589] = "130,120,5,130," }, deals = {}, watch = {} },
    } }
end
function T._data() return data() end

local function items()
  MOCK.items[2589] = { name = "Linen Cloth", sell = 13, stack = 20 }
  MOCK.items[2772] = { name = "Iron Ore", sell = 50, stack = 20 }
end

-- ── TAB-GAMEB-001 ──────────────────────────────────────────────────────────
function T.gameb001_tab_age_uses_the_clock_skew_correction(ns)
  local now = ns.now()
  -- the computer's clock is an hour ahead: the app wrote the file 30 s ago (its clock)
  GoldIntelData.t = now + 3600 - 30
  ns.data.measureClock()
  expect(ns.data.clockAhead(), "skew detected")
  local sec = { t = now + 3600 - 600 }                 -- the section was built 10 min ago (computer clock)
  local age = ns.tabs.age(sec)
  expect(age >= 540 and age <= 660, "about 10 min, like the core ages: " .. tostring(age))
  -- a disenchant recorded in game 10 s ago (realm clock) is newer than that section: counted
  GoldIntelDB.characters = GoldIntelDB.characters or {}
  GoldIntelDB.characters["x"] = { disenchants = { { t = now - 10, id = 1 } } }
  expectEq(ns.de.since(ns.tabs.secTime(sec)), 1, "in game since the app's data")
end

function T.gameb001_computer_behind_no_false_stale_banner(ns)
  local now = ns.now()
  GoldIntelDB.accountKey = "acct-skew"
  -- the computer is 7 h behind (seen through the ack): a section built 10 min ago reads 7 h old without the fix
  GoldIntelData.t = now - 7 * 3600 - 30
  GoldIntelData.ack = { ["acct-skew"] = { t = now - 40, skip = {} } }
  GoldIntelData.receipt = { ["acct-skew"] = { t = now - 7 * 3600 - 35, saved = now - 40, scans = 1, rows = 1, mail = 0 } }
  ns.data.measureClock()
  expect(ns.data.clockBehind(), "behind detected")
  local sec = { t = now - 7 * 3600 - 600 }
  local _, _, stale = ns.tabs.ageText(sec)
  expect(not stale, "10 minutes old is not stale")
  expect(ns.tabs.age(sec) < 3600, "age " .. tostring(ns.tabs.age(sec)))
end

-- ── TAB-GAMEB-002 ──────────────────────────────────────────────────────────
function T.gameb002_cart_requests_and_disenchants_are_unsaved(ns)
  items()
  expectEq((ns.dirtySummary()), 0, "nothing yet")
  ns.cartAddLocal(2589, 5, 120)
  local n, what = ns.dirtySummary()
  expectEq(n, 1)
  expect(what:find("1 cart change", 1, true), what)
  ns.tabAuctions.request({ op = "watch", id = 2772 })
  ns.markDirty("disenchants")
  ns.markDirty("crafts")
  ns.markDirty("trainer")
  n, what = ns.dirtySummary()
  expectEq(n, 5, what)
  for _, w in ipairs({ "watchlist/tracker change", "1 disenchant", "1 craft", "1 trainer update" }) do
    expect(what:find(w, 1, true), w .. " in: " .. what)
  end
  ns.shell.go("Home")
  GoldIntelFrame:Show()
  ns.shell.refresh()
  local st = GoldIntelFrame.bar.status:GetText()
  expect(st:find("Not saved yet", 1, true) and not st:find("Everything is saved", 1, true), st)
end

-- ── TAB-GAMEB-003 ──────────────────────────────────────────────────────────
function T.gameb003_read_only_never_offers_a_save_and_says_so(ns)
  GoldIntelDB, GoldIntelCharDB = { schema = ns.EXPORT_SCHEMA + 1, accountKey = "acc-new", characters = {} }, nil
  fire("ADDON_LOADED", "GoldIntel")
  fire("PLAYER_LOGIN")
  advance(10)
  expect(ns.readOnly, "read-only mode")
  if GoldIntelSavePrompt then GoldIntelSavePrompt:Hide() end      -- (another test's window: globals outlive a boot)
  ns.offerSave("Farming session finished (2 min).")
  expect(not (GoldIntelSavePrompt and GoldIntelSavePrompt:IsShown()), "no 'Save it to Gold Intel now?'")
  ns.askSave()
  local t = GoldIntelSavePrompt.text:GetText()
  expect(t:find("Read-only", 1, true) and t:find("nothing from this session is saved", 1, true), t)
  local u = ns.addonUpdateNote()
  expect(u and u.short:find("Read-only", 1, true), "the window's badge says it")
  ns.markDirty("sessions")
  ns.shell.go("Home")
  GoldIntelFrame:Show()
  ns.shell.refresh()
  local st = GoldIntelFrame.bar.status:GetText()
  expect(st:find("Read-only", 1, true) and not st:find("Not saved yet", 1, true), st)
end

-- ── TAB-GAMEA-004 ──────────────────────────────────────────────────────────
function T.gamea004_cooldown_shows_after_a_full_scan(ns)
  fire("AUCTION_HOUSE_SHOW")
  GoldIntelDB.account.lastReplicateT = ns.now() - 120
  ns.scan.state, ns.scan.message = "complete", "Scan complete: 3000 listings (0 skipped, 0 unreadable)"
  local s = ns.scanStatus()
  expect(s:find("Scan complete", 1, true) and s:find("Next full scan in 13m", 1, true), s)
  ns.shell.go("Scan")
  GoldIntelFrame:Show()
  ns.shell.refresh()
  local st = GoldIntelFrame.bar.status:GetText()
  expect(st:find("Next full scan in", 1, true), st)
  GoldIntelDB.account.lastReplicateT = ns.now() - 1000
  expect(not ns.scanStatus():find("Next full scan", 1, true), "no cooldown left: " .. ns.scanStatus())
end

-- ── TAB-GAMEA-005 ──────────────────────────────────────────────────────────
function T.gamea005_answered_search_clears_the_in_flight_refusal(ns)
  items()
  fire("AUCTION_HOUSE_SHOW")
  press(ns.ah.search, 2589, 200)
  local text = ns.refusalText("search in flight")
  ns.ah.lastRefused = { id = 2772, why = "search in flight", text = text, t = GetTime() }
  ns.sell.message = text
  MOCK.commodity[2589] = { { unitPrice = 90, quantity = 50 } }
  fire("COMMODITY_SEARCH_RESULTS_UPDATED", 2589)
  expect(ns.sell.message ~= text, "the answer replaces 'hasn't answered yet'")
end

function T.gamea005_confirm_press_says_buying(ns)
  items()
  fire("AUCTION_HOUSE_SHOW")
  press(ns.ah.search, 2589, 100)
  ns.ah.target.want = 8
  MOCK.commodity[2589] = { { unitPrice = 95, quantity = 10 } }
  fire("COMMODITY_SEARCH_RESULTS_UPDATED", 2589)
  press(ns.buyNext)
  fire("COMMODITY_PRICE_UPDATED", 95, 760)
  expect(ns.sell.message:find("Press Buy again", 1, true), ns.sell.message)
  press(ns.buyNext)
  expect(not ns.sell.message:find("Press Buy again", 1, true), "after the confirm: " .. ns.sell.message)
  expect(ns.sell.message:find("Buying 8x", 1, true), ns.sell.message)
  expectEq(ns.ah.nextLabel("Buy"), "Buying...")
end

function T.gamea005_sniper_round_line_replaces_sniper_on(ns)
  items()
  local function key(id) return { itemID = id, itemLevel = 0, itemSuffix = 0, battlePetSpeciesID = 0 } end
  MOCK.browse = { { itemKey = key(2589), minPrice = 100, totalQuantity = 3 } }
  fire("AUCTION_HOUSE_SHOW")
  ns.shell.go("Snipe")
  press(ns.sniperStart)
  expect(ns.sell.message and ns.sell.message:find("Sniper on", 1, true), tostring(ns.sell.message))
  fire("AUCTION_HOUSE_BROWSE_RESULTS_UPDATED")
  expect(ns.sell.message == nil, "a page was read: " .. tostring(ns.sell.message))
  GoldIntelFrame:Show()
  ns.shell.refresh()
  local st = GoldIntelFrame.bar.status:GetText()
  expect(st:find("Round", 1, true) and st:find("listings read", 1, true), st)
end

-- ── TAB-GAMEA-006 ──────────────────────────────────────────────────────────
function T.gamea006_other_house_state_does_not_carry_over(ns)
  items()
  fire("AUCTION_HOUSE_SHOW")                                   -- Orgrimmar: the Horde house
  expectEq(ns.data.currentKind(), "horde")
  ns.sell.owned = { { id = 2589, unit = 300, qty = 1 } }
  ns.ah.undercuts = { [2589] = 250 }
  ns.ah.lastSearch = { id = 2589, house = "horde", at = ns.now(), t = GetTime(), answered = true, count = 3, lowest = 250,
                       max = 400, under = 8 }
  expect(ns.ah.searchBadge(2589), "a badge at Horde")
  fire("AUCTION_HOUSE_CLOSED")
  MOCK.zone, MOCK.subzone = "Tanaris", "Gadgetzan"
  fire("AUCTION_HOUSE_SHOW")
  expectEq(ns.data.currentKind(), "neutral")
  expectEq(#ns.sell.owned, 0, "My auctions empty until Read my auctions")
  expect(next(ns.ah.undercuts) == nil, "no Horde undercut at Neutral")
  expect(ns.ah.searchBadge(2589) == nil, "no Horde search badge at Neutral")
end

function T.gamea006_badge_under_limit_drops_after_a_purchase(ns)
  items()
  fire("AUCTION_HOUSE_SHOW")
  ns.ah.lastSearch = { id = 2589, house = "horde", at = ns.now(), t = GetTime(), answered = true, count = 3, lowest = 90,
                       max = 100, under = 8 }
  ns.ah.noteBoughtUnits(2589, 8)
  local b = ns.ah.searchBadge(2589)
  expect(b and b:find("0 under limit", 1, true), tostring(b))
end

-- ── TAB-PAR-008 ────────────────────────────────────────────────────────────
function T.par008_event_countdown_follows_today(ns)
  local today = math.floor(ns.now() / 86400)
  -- built 3 days ago: the event was 6 days away then, so 3 days away now
  local ev = { n = "Raids unlock", d = 6, e = today + 3, w = 7, s = { "Iron Ore" } }
  local text = ns.tabDeals and ns.tabDeals.eventText and ns.tabDeals.eventText(ev)
  expect(text, "eventText is exported")
  expect(text:find("in 3 days", 1, true), text)
  ev.e = today - 2
  text = ns.tabDeals.eventText(ev)
  expect(text:find("under way", 1, true) and not text:find("stock", 1, true), text)
  ev.e = today - 9
  expect(ns.tabDeals.eventText(ev) == nil, "past its sell window: no line")
  -- an older app's file (no e): as built
  expect(ns.tabDeals.eventText({ n = "X", d = 4 }):find("in 4 days", 1, true), "fallback")
end

return T

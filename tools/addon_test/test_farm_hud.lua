-- SPEC-3: farming HUD, active-time gold per hour, unpriced loot, farming prompt. All prices SYNTHETIC.
local T = {}

-- rows: mv,min,dpd,med,sig,code
function T._data()
  return { v = 2, vm = 1, t = MOCK.time - 600, vendor = {},
    markets = { horde = { t = MOCK.time - 600, cur = 1, tr = { c = "", cf = 60, days = 10, dt = "r" },
      items = { [2589] = "1000,900,40,1100",         -- live AH price 10s, nets 9s 50c after the 5% cut
                [2772] = ",,10,500,,Ms",            -- median + stale only: no current price
                [4306] = ",,50,1500,,X",            -- no price at all
                [7000] = ",,10,500,,Ms" },          -- stale-only, but the vendor pays 40c
      deals = {}, shopping = {}, watch = {}, recipes = {} } } }
end

local function setup()
  MOCK.faction = "Horde"
  for id, i in pairs({ [2589] = { "Linen Cloth", 13 }, [2772] = { "Iron Ore", 0 }, [4306] = { "Silk Cloth", 0 },
                       [7000] = { "Stale Thing", 40 }, [8000] = { "Grey Junk", 40 } }) do
    MOCK.items[id] = { name = i[1], sell = i[2], stack = 20 }
    GoldIntelDB.items[id] = { name = i[1], sell = i[2], stack = 20 }
  end
end

local function loot(ns, copper) ns.emit("MONEY", copper, "loot") end

function T.no_rate_under_five_minutes(ns)
  setup()
  ns.startSession()
  loot(ns, 5000)
  advance(299)
  local f = ns.farmFigures(ns.session)
  expect(not f.rateOk and f.coinH == nil and f.totalH == nil, "no rate under 300 s")
  local t = ns.farmText(f)
  expect(t.coin:find("–", 1, true) and t.coin:find("5 min"), "dash with the reason: " .. t.coin)
  advance(1)
  f = ns.farmFigures(ns.session)
  expect(f.rateOk, "rate at 300 s")
  expectEq(f.coinH, 5000 * 3600 / 300, "coin/h")
end

function T.pause_afk_and_logout_gaps_are_excluded(ns)
  setup()
  UnitIsAFK = function() return MOCK.afk end
  ns.startSession()
  advance(600)                                          -- 10 min running
  ns.pauseSession("manual")
  advance(1000)                                         -- paused: not counted
  ns.resumeSession()
  advance(300)                                          -- +5 min
  MOCK.afk = true; fire("PLAYER_FLAGS_CHANGED", "player")
  advance(2000)                                         -- AFK: not counted
  MOCK.afk = false; fire("PLAYER_FLAGS_CHANGED", "player")
  advance(60)                                           -- +1 min
  expectEq(ns.farmActive(ns.session), 600 + 300 + 60, "active time")
  fire("PLAYER_LOGOUT")
  advance(5000)                                         -- logged out
  fire("PLAYER_LOGIN")
  advance(40)
  expectEq(ns.farmActive(ns.session), 600 + 300 + 60 + 40, "logout gap excluded")
end

function T.reload_keeps_counted_time(ns)
  setup()
  ns.startSession()
  advance(420)
  fire("PLAYER_LOGOUT")                                 -- /reload
  expectEq(ns.session.activeSec, 420, "folded at logout")
  expect(ns.session.runT == nil, "no running stretch saved")
  fire("PLAYER_LOGIN")
  expect(ns.session.runT ~= nil, "clock runs again")
  expectEq(ns.farmActive(ns.session), 420, "nothing lost, nothing added")
end

function T.runT_found_at_login_is_not_counted(ns)
  setup()
  ns.startSession()
  advance(100)
  fire("PLAYER_LOGIN")                                  -- a crash: no logout fold happened
  advance(10)
  expectEq(ns.farmActive(ns.session), 10, "the unfolded stretch is dropped")
  expect(contains(MOCK.printed, "isn't counted"), "a line says so")
end

function T.manual_pause_survives_afk_clear(ns)
  setup()
  UnitIsAFK = function() return MOCK.afk end
  ns.startSession()
  advance(60)
  ns.pauseSession("manual")
  MOCK.afk = true; fire("PLAYER_FLAGS_CHANGED", "player")
  MOCK.afk = false; fire("PLAYER_FLAGS_CHANGED", "player")
  expectEq(ns.farmState(ns.session), "manual", "still paused")
  advance(100)
  expectEq(ns.farmActive(ns.session), 60)
  -- an AFK pause does clear by itself
  ns.resumeSession()
  MOCK.afk = true; fire("PLAYER_FLAGS_CHANGED", "player")
  expectEq(ns.farmState(ns.session), "afk")
  MOCK.afk = false; fire("PLAYER_FLAGS_CHANGED", "player")
  expectEq(ns.farmState(ns.session), "running")
end

function T.no_afk_api_means_manual_pause_only(ns)
  setup()
  UnitIsAFK = nil
  ns.startSession()
  fire("PLAYER_FLAGS_CHANGED", "player")
  expectEq(ns.farmState(ns.session), "running")
  expect(ns.farmAfk() == nil, "unknown")
end

function T.unpriced_listed_never_zero(ns)
  setup()
  ns.startSession()
  ns.session.items = { [2589] = 10, [4306] = 3, [2772] = 2 }
  advance(3600)
  local f = ns.farmFigures(ns.session)
  expectEq(f.lootValue, 9500, "only the priced item: 10 x 9s 50c")
  expectEq(f.unpricedN, 2, "silk (no price) and iron (stale only)")
  local why = {}
  for _, u in ipairs(f.unpriced) do why[u.id] = u.reason end
  expectEq(why[4306], "no price")
  expectEq(why[2772], "no current price", "stale-only with no vendor price")
  local t = ns.farmText(f)
  expect(t.loot:find("2 unpriced") and t.total:find("lower bound, 2 unpriced"), t.loot .. " / " .. t.total)
  expect(t.unpriced:find("Silk Cloth") and t.unpriced:find("Iron Ore"), "named")
end

function T.vendor_only_valued_at_vendor(ns)
  setup()
  ns.startSession()
  ns.session.items = { [8000] = 5, [7000] = 2 }          -- junk (no AH row), stale-only with a vendor price
  advance(3600)
  local f = ns.farmFigures(ns.session)
  expectEq(f.lootValue, 5 * 40 + 2 * 40, "both at vendor")
  expect(f.vendorOnly, "vendor prices only")
  expectEq(f.unpricedN, 0)
  expect(ns.farmText(f).loot:find("vendor prices only"), "labelled")
end

function T.items_with_no_price_at_all_gives_dash_not_zero(ns)
  setup()
  ns.startSession()
  ns.session.items = { [4306] = 3 }
  loot(ns, 1200)
  advance(3600)
  local f = ns.farmFigures(ns.session)
  expect(f.lootValue == nil and f.lootH == nil, "nil, not 0")
  expectEq(f.totalH, 1200, "coin only")
  expect(ns.farmText(f).total:find("coin only, 1 unpriced"), ns.farmText(f).total)
  ns.session.items = {}
  expectEq(ns.farmFigures(ns.session).lootValue, 0, "no items: 0 is true")
end

function T.other_copper_changes_no_rate(ns)
  setup()
  ns.startSession()
  ns.session.items = { [2589] = 2 }
  loot(ns, 3000)
  advance(1800)
  local a = ns.farmFigures(ns.session)
  ns.emit("MONEY", 500000, "vendor")
  ns.emit("MONEY", -20000, "repair")
  local b = ns.farmFigures(ns.session)
  expectEq(b.coinH, a.coinH); expectEq(b.lootH, a.lootH); expectEq(b.totalH, a.totalH)
  expectEq(b.otherCopper, 480000)
  expect(ns.farmText(b).other:find("+", 1, true), "shown with a sign, outside the rates")
end

function T.rates_are_integers(ns)
  setup()
  ns.startSession()
  ns.session.items = { [2589] = 7 }
  loot(ns, 1001)
  advance(1234)
  local f = ns.farmFigures(ns.session)
  for _, v in ipairs({ f.coinH, f.lootH, f.totalH }) do expectEq(v, math.floor(v), "integer copper") end
  expectEq(f.coinH, math.floor(1001 * 3600 / 1234))
end

function T.old_sessions_without_activesec_load_and_show(ns)
  setup()
  GoldIntelDB.sessions[1] = { id = "old", char = "x", startT = ns.now() - 7200, endT = ns.now() - 3600, startMoney = 0,
    endMoney = 10, zone = "Z", items = { [2589] = 1 }, lootCopper = 500, otherCopper = 0 }
  local f = ns.farmFigures(GoldIntelDB.sessions[1])
  expectEq(f.active, 3600, "endT - startT")
  expect(f.legacy and f.rateOk and f.coinH == 500, "rate from the old span")
  -- resumed before: labelled
  GoldIntelDB.sessions[1].resumedT = ns.now() - 5000
  expect(ns.farmText(ns.farmFigures(GoldIntelDB.sessions[1])).active:find("includes logged%-out time"), "labelled")
  -- an old still-running session resumes at login with the time up to the last save
  GoldIntelCharDB.activeSession = { id = "a", char = "x", startT = ns.now() - 1000, items = {}, lootCopper = 0, otherCopper = 0 }
  GoldIntelDB.savedAt = ns.now() - 400
  fire("PLAYER_LOGIN")
  expectEq(ns.session.activeSec, 600, "counted up to the last save")
  expect(ns.session.activeApprox, "marked approximate")
  expect(ns.farmText(ns.farmFigures(ns.session)).active:find("includes logged%-out time"), "converted session is labelled")
  ns.shell.go("Farm")                                   -- the tab shows it without error
  ns.homePages.Farm.refresh(ns.shell.page("Farm"))
  expect(not (GoldIntelDB.errors and GoldIntelDB.errors[1]), "tab refreshed without errors")
  expect(ns.shell.page("Farm").stats[1].value:GetText() == "0:10:00", "tab shows the old session's active time")
end

function T.session_record_keeps_the_importer_fields(ns)
  setup()
  ns.startSession()
  advance(400)
  ns.stopSession()
  local s = GoldIntelDB.sessions[#GoldIntelDB.sessions]
  for _, k in ipairs({ "id", "char", "startT", "endT", "startMoney", "endMoney", "zone", "items", "lootCopper", "otherCopper" }) do
    expect(s[k] ~= nil or k == "startMoney" or k == "endMoney", "field " .. k)
  end
  expectEq(s.activeSec, 400)
  expect(s.runT == nil and s.pausedAt == nil, "no live clock in a saved session")
  expect(GoldIntelCharDB.activeSession == nil)
end

function T.end_prints_the_summary(ns)
  setup()
  ns.startSession()
  ns.session.items = { [2589] = 4, [4306] = 1 }
  loot(ns, 3600)
  ns.emit("MONEY", 100, "vendor")
  advance(3600)
  ns.stopSession()
  local line
  for _, m in ipairs(MOCK.printed) do if tostring(m):find("Session 60m active") then line = m end end
  expect(line, "a summary line")
  expect(line:find("coin " .. ns.money(3600) .. "/h (observed)", 1, true), line)
  expect(line:find("estimate, if all loot sells") and line:find("1 unpriced") and line:find("other gold %+"), line)
  expect(line:find("not in the rate"), line)
end

function T.tab_and_hud_show_the_same_figures(ns)
  setup()
  ns.startSession()
  ns.session.items = { [2589] = 10, [4306] = 3 }
  loot(ns, 7000)
  advance(1800)
  local f = ns.farmFigures(ns.session)
  local t = ns.farmText(f)
  ns.farmHud.refresh()
  local hud = _G.GoldIntelFarmHUD
  expect(hud and hud:IsShown(), "HUD shown while a session runs")
  expectEq(hud.coin:GetText(), t.coin)
  expectEq(hud.loot:GetText(), t.loot)
  expectEq(hud.total:GetText(), t.total)
  ns.shell.go("Farm")
  expect(not (GoldIntelDB.errors and GoldIntelDB.errors[1]), "no errors: " .. tostring(GoldIntelDB.errors and GoldIntelDB.errors[1] and GoldIntelDB.errors[1].err))
  local p = ns.shell.page("Farm")
  ns.homePages.Farm.refresh(p)
  expect(p and p.stats, "page built: " .. tostring(GoldIntelDB.errors and GoldIntelDB.errors[1] and GoldIntelDB.errors[1].err))
  expect(p.stats[2].note:GetText():find(ns.money(f.coinH), 1, true), "tab coin/h: " .. tostring(p.stats[2].note:GetText()))
  expect(p.stats[3].note:GetText():find(ns.money(f.totalH), 1, true), "tab total/h")
  expect(p.stats[3].value:GetText() == ns.money(f.lootValue), "tab value")
end

-- ── prompt (D4) ───────────────────────────────────────────────────────────
local function openLoot()
  fire("LOOT_OPENED"); fire("LOOT_CLOSED")
end

function T.prompt_after_three_loots_in_two_minutes(ns)
  setup()
  openLoot(); advance(30); openLoot()
  expect(not ns.farmHud.prompting, "two are not enough")
  advance(30); openLoot()
  expect(ns.farmHud.prompting, "prompted")
  expect(_G.GoldIntelFarmHUD:IsShown(), "HUD up")
  expectEq(_G.GoldIntelFarmHUD.active:GetText(), "Start a farming session?")
  expect(ns.session == nil, "never auto-starts")
end

function T.loots_spread_over_more_than_two_minutes_do_not_prompt(ns)
  setup()
  openLoot(); advance(100); openLoot(); advance(100); openLoot()
  expect(not ns.farmHud.prompting)
end

function T.prompt_not_for_item_loot_blocked_windows_or_running_session(ns)
  setup()
  local guid = "Item-1-2"
  GetLootSourceInfo = function() return guid end
  for _ = 1, 4 do openLoot(); advance(5) end
  expect(not ns.farmHud.prompting, "item loot (clam, lockbox)")
  GetLootSourceInfo = function() return "Creature-0-1" end
  fire("MERCHANT_SHOW")
  for _ = 1, 4 do openLoot(); advance(5) end
  expect(not ns.farmHud.prompting, "a vendor window is open")
  fire("MERCHANT_CLOSED")
  ns.startSession()
  for _ = 1, 4 do openLoot(); advance(5) end
  expect(not ns.farmHud.prompting, "a session is running")
end

function T.dismiss_quiets_ten_minutes(ns)
  setup()
  for _ = 1, 3 do openLoot(); advance(5) end
  expect(ns.farmHud.prompting)
  _G.GoldIntelFarmHUD.later:GetScript("OnClick")()
  expect(not ns.farmHud.prompting)
  for _ = 1, 3 do openLoot(); advance(5) end
  expect(not ns.farmHud.prompting, "quiet")
  advance(600)
  for _ = 1, 3 do openLoot(); advance(5) end
  expect(ns.farmHud.prompting, "back after 10 min")
end

function T.auto_start_only_with_the_option(ns)
  setup()
  expectEq(GoldIntelDB.settings.farmAutoStart, false, "default off")
  GoldIntelDB.settings.farmAutoStart = true
  for _ = 1, 3 do openLoot(); advance(5) end
  expect(ns.session ~= nil, "started by itself")
end

function T.hud_toggle_and_position_per_character(ns)
  setup()
  SlashCmdList.GOLDINTEL("hud")
  local hud = _G.GoldIntelFarmHUD
  expect(hud:IsShown(), "pinned shows with no session")
  hud.header:GetScript("OnDragStop")()
  expect(GoldIntelCharDB.farmHud.pos ~= nil, "position kept in the character's saved variables")
  SlashCmdList.GOLDINTEL("hud")
  expect(not hud:IsShown(), "toggled off")
  ns.startSession()
  expect(hud:IsShown(), "shown while a session runs")
  hud.pause:GetScript("OnClick")()
  expectEq(ns.farmState(ns.session), "manual")
  hud.pause:GetScript("OnClick")()
  expectEq(ns.farmState(ns.session), "running")
  hud.finish:GetScript("OnClick")()
  expect(ns.session == nil and #GoldIntelDB.sessions == 1, "End saves it")
end

function T.home_tile_uses_active_time(ns)
  setup()
  ns.startSession()
  advance(600)
  ns.pauseSession("manual")
  advance(3000)
  ns.shell.go("Home")
  ns.homePages.Home.refresh(ns.shell.page("Home"))
  expectEq(ns.shell.page("Home").tile.farming.value:GetText(), "0:10:00", "paused time is not on the Home tile")
end

function T.closing_the_prompt_quiets_it_ten_minutes(ns)
  setup()
  for _ = 1, 3 do openLoot(); advance(5) end
  expect(ns.farmHud.prompting)
  _G.GoldIntelFarmHUD.close:GetScript("OnClick")()
  expect(not ns.farmHud.prompting)
  for _ = 1, 3 do openLoot(); advance(5) end
  expect(not ns.farmHud.prompting, "quiet after X")
  advance(600)
  for _ = 1, 3 do openLoot(); advance(5) end
  expect(ns.farmHud.prompting, "back after 10 min")
end

function T.no_bag_api_no_prompt_and_no_auto_start(ns)
  setup()
  ns.features.bags = false
  GoldIntelDB.settings.farmAutoStart = true
  for _ = 1, 4 do openLoot(); advance(5) end
  expect(not ns.farmHud.prompting and ns.session == nil)
end

function T.end_while_paused_counts_only_active_time(ns)
  setup()
  ns.startSession()
  advance(400)
  ns.pauseSession("manual")
  advance(900)
  ns.stopSession()
  expectEq(GoldIntelDB.sessions[1].activeSec, 400)
end

function T.afk_pause_across_logout(ns)
  setup()
  UnitIsAFK = function() return MOCK.afk end
  ns.startSession()
  advance(100)
  MOCK.afk = true; fire("PLAYER_FLAGS_CHANGED", "player")
  fire("PLAYER_LOGOUT")
  MOCK.afk = false                                       -- cleared while logged out
  fire("PLAYER_LOGIN")
  expectEq(ns.farmState(ns.session), "running", "AFK cleared: resumes")
  advance(50)
  expectEq(ns.farmActive(ns.session), 150)
  MOCK.afk = true; fire("PLAYER_FLAGS_CHANGED", "player")
  fire("PLAYER_LOGOUT")
  fire("PLAYER_LOGIN")                                   -- still AFK
  expectEq(ns.farmState(ns.session), "afk", "still AFK: stays paused")
  advance(500)
  expectEq(ns.farmActive(ns.session), 150)
  -- running session, AFK already set at login: paused at once
  ns.resumeSession(); fire("PLAYER_LOGOUT"); fire("PLAYER_LOGIN")
  expectEq(ns.farmState(ns.session), "afk")
end

function T.no_data_file_means_unpriced_without_error(ns)
  setup()
  GoldIntelData = nil
  ns.startSession()
  ns.session.items = { [2589] = 3 }
  advance(3600)
  local f = ns.farmFigures(ns.session)
  expectEq(f.unpricedN, 0, "13c vendor price exists, so 2589 is valued at vendor")
  expectEq(f.lootValue, 39)
  ns.session.items = { [2772] = 3 }                      -- no vendor price either
  f = ns.farmFigures(ns.session)
  expectEq(f.unpricedN, 1); expect(f.lootValue == nil)
  ns.farmText(f); ns.farmSummary(ns.session)
end

function T.double_logout_does_not_double_count(ns)
  setup()
  ns.startSession()
  advance(300)
  fire("PLAYER_LOGOUT"); fire("PLAYER_LOGOUT")
  expectEq(ns.session.activeSec, 300)
end

return T

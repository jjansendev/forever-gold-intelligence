local T = {}
local function strip(s) return (tostring(s or ""):gsub("|c%x%x%x%x%x%x%x%x", ""):gsub("|r", "")) end

function T._data()
  return { v = 1, t = MOCK.time, vendor = { [2320] = 10 },
    markets = {
      horde = { t = MOCK.time - 7200, items = { [2589] = "120,110,45.5,130,B", [2320] = "15,,,14," },
                recipes = { [3275] = "220,180,1251" } },
      neutral = { t = MOCK.time - 3600, items = { [2589] = "190,185,8,200," } },
    } }
end

function T.lines_for_a_priced_item(ns)
  local lines = ns.tooltipLines(2589)
  expect(lines[1].header and lines[1][2]:find("Horde AH, 2 h ago"), "header with house and age")
  local text = {}
  for _, l in ipairs(lines) do text[#text + 1] = l[1] .. "=" .. tostring(l[2]) end
  local all = table.concat(text, "\n")
  expect(all:find("Market value=|cffc7c7cf1s|r |cffeda55f20c|r", 1, true), all)
  expect(all:find("Lowest listed"), "lowest")
  expect(all:find("Est. sales=~46/day (estimate)", 1, true), "demand rounded, labelled an estimate (not an upper bound)")
  expect(all:find("Signal=Buy"), "signal")
  expect(all:find("Neutral AH=|cffc7c7cf1s|r |cffeda55f85c|r", 1, true), "neutral price: " .. all)
end

function T.stack_multiplies_and_vendor_and_craft(ns)
  local lines = ns.tooltipLines(2320, 20)
  local all = {}
  for _, l in ipairs(lines) do all[#all + 1] = l[1] .. "=" .. tostring(l[2]) end
  all = table.concat(all, "\n")
  expect(all:find("(x20)", 1, true), "stack header")
  expect(all:find("Market value=|cffc7c7cf3s|r", 1, true), "15c x 20 = 3s: " .. all)
  expect(all:find("Vendor sells for=|cffc7c7cf2s|r", 1, true), "vendor 10c x 20")
  local craft = ns.tooltipLines(1251)
  expect(contains({ craft[2][1] }, "Craft cost") and craft[2][2]:find("profit"), "craft line")
end

function T.hooked_into_tooltips_and_session_prices_win(ns)
  local shown = showItemTooltip(2589)
  expect(contains(shown, "Market value"), "lines added to GameTooltip")
  ns.data.seen(2589, 99, "horde")
  local e = ns.data.item(2589, "horde")
  expectEq(e.min, 99, "this session's search beats the file")
  expect(e.minLive, "marked live")
end

function T.auction_or_vendor_verdict(ns)
  GoldIntelDB.items[2589] = { sell = 13 }
  local v = ns.data.verdict(2589, "horde")
  expect(v.auction and v.text:find("^Auction it") and v.net == 114, "120 after 5% = 114: " .. v.text)
  GoldIntelDB.items[2320] = { sell = 20 }
  v = ns.data.verdict(2320, "horde")
  expect(not v.auction and v.text:find("^Vendor it"), "vendor pays more than 15c after the cut")
  GoldIntelDB.items[4306] = { sell = 50 }
  expect(not ns.data.verdict(4306, "horde").auction, "no AH price, vendor price known")
  expect(ns.data.verdict(999999, "horde") == nil, "nothing known")
  local all = {}
  for _, l in ipairs(ns.tooltipLines(2320)) do all[#all + 1] = l[1] .. "=" .. tostring(l[2]) end
  expect(table.concat(all, "\n"):find("Verdict=Vendor it"), "verdict line in the tooltip")
  GoldIntelDB.settings.tooltipVerdict = false
  all = {}
  for _, l in ipairs(ns.tooltipLines(2320)) do all[#all + 1] = l[1] end
  expect(not contains(all, "Verdict"), "can be turned off")
end

function T.disenchant_value_and_verdict(ns)
  GoldIntelData.de = { ench = false, bands = { { 4, 2, 5, 15, "10940:1.5;10938:0.4" } } }
  GoldIntelData.markets.horde.items[10940] = "100,,,,"           -- Strange Dust 1s
  GoldIntelData.markets.horde.items[10938] = "500,,,,"           -- Lesser Magic Essence 5s
  GoldIntelDB.items[6000] = { name = "Green Bracers", q = 2, ilvl = 12, cls = 4, sell = 30 }
  GoldIntelDB.items[6001] = { name = "Grey Bracers", q = 0, ilvl = 12, cls = 4, sell = 5 }
  local de = ns.data.disenchant(6000, "horde")
  expect(de and de.value == 350 and de.net == 332, "1.5 x 100 + 0.4 x 500 = 350; 332 after 5%")
  expect(ns.data.disenchant(6001, "horde") == nil, "grey items can't be disenchanted")
  local all = {}
  for _, l in ipairs(ns.tooltipLines(6000)) do all[#all + 1] = l[1] .. "=" .. tostring(l[2]) end
  all = table.concat(all, "\n")
  -- an older file (five fields: no chance / range / rates): the materials and "typical"
  expect(all:find("DE: Strange Dust · Lesser Magic Essence=~", 1, true) or all:find("DE: ", 1, true), "tooltip line: " .. all)
  expect(all:find("(typical)", 1, true), "an old file's bands are typical rates: " .. all)
  expect(all:find("Verdict=Vendor it", 1, true), "not an enchanter: no disenchant verdict")
  GoldIntelData.de.ench = true
  expect(ns.data.verdict(6000, "horde").disenchant, "enchanter: disenchant beats the vendor's 30c")
end

local function deLine(ns, id)
  for _, l in ipairs(ns.tooltipLines(id)) do
    if tostring(l[1]):find("^DE") then return strip(l[1]), strip(l[2]) end
  end
end

-- What it disenchants into, from the data file's per-band rates (your own when the app has enough of them)
function T.disenchant_breakdown_with_your_rates(ns)
  GoldIntelData.de = { ench = true, bands = {
    { 4, 2, 5, 15, "10940:2.1;10938:0.15;10978:0.06", "10940:85:1:3;10938:15:1:1;10978:0.5:1:1", "y34" },
    { 4, 2, 16, 20, "10940:1.875;10939:0.3", "10940:75:2:3;10939:20:1:2", "b7" },
    { 2, 2, 5, 15, "10940:0.3;10938:1.125", "10940:20:1:2;10938:75:1:2", "t" } } }
  GoldIntelData.markets.horde.items[10940] = "100,,,,"           -- Strange Dust 1s
  GoldIntelData.markets.horde.items[10938] = "500,,,,"           -- Lesser Magic Essence 5s
  GoldIntelDB.items[10940] = { name = "Strange Dust" }
  GoldIntelDB.items[10938] = { name = "Lesser Magic Essence" }
  GoldIntelDB.items[10978] = { name = "Small Glimmering Shard" }
  GoldIntelDB.items[10939] = { name = "Greater Magic Essence" }
  GoldIntelDB.items[6000] = { name = "Green Bracers", q = 2, ilvl = 12, cls = 4, sell = 30 }
  GoldIntelDB.items[6002] = { name = "Green Boots", q = 2, ilvl = 18, cls = 4, sell = 30 }
  GoldIntelDB.items[6003] = { name = "Green Sword", q = 2, ilvl = 12, cls = 2, sell = 30 }
  local de = ns.data.disenchant(6000, "horde")
  -- 2.1 x 100 + 0.15 x 500 = 285 (the shard has no price: counts 0); 285 x 0.95 = 270.75 -> 270
  expect(de.value == 285 and de.net == 270 and de.src == "y" and de.n == 34, "value " .. tostring(de.value) .. "/" .. tostring(de.net))
  expectEq(de.detail[1].chance, 0.85)
  expectEq(de.detail[1].net, 200, "2.1 x 100 x 0.95 = 199.5 -> 200")
  local l, r = deLine(ns, 6000)
  expectEq(l, "DE: 1-3 Strange Dust 85% · Lesser Magic Essence 15% · +1 more")
  expectEq(r, "~2s 70c (your rates, 34)")
  l, r = deLine(ns, 6002)
  expectEq(l, "DE: 2-3 Strange Dust 75% · 1-2 Greater Magic Essence 20%")
  expect(r:find("(blended, 7 of yours)", 1, true), r)
  l, r = deLine(ns, 6003)
  expectEq(l, "DE: 1-2 Lesser Magic Essence 75% · 1-2 Strange Dust 20%")
  expect(r:find("(typical)", 1, true), r)
  -- the setting off: no line
  GoldIntelDB.settings.tooltipDisenchant = false
  expect(deLine(ns, 6000) == nil, "tooltipDisenchant off: no disenchant line")
  GoldIntelDB.settings.tooltipDisenchant = true
  -- a grey item: none
  GoldIntelDB.items[6001] = { name = "Grey Bracers", q = 0, ilvl = 12, cls = 4, sell = 5 }
  expect(deLine(ns, 6001) == nil, "grey: no line")
end

function T.other_house_and_flip_margin_both_ways(ns)
  -- at Horde: Linen lowest 110 here, Neutral market 190 -> 190 x 0.85 - 110 = 51 a unit (the app's resale
  -- is the live market value, not the median)
  local all = {}
  for _, l in ipairs(ns.tooltipLines(2589)) do all[#all + 1] = l[1] .. "=" .. tostring(l[2]) end
  all = table.concat(all, "\n")
  expect(all:find("Flip there=+", 1, true) and all:find("(46%)", 1, true), all)
  MOCK.subzone = "Booty Bay"
  fire("AUCTION_HOUSE_SHOW")
  all = {}
  for _, l in ipairs(ns.tooltipLines(2589)) do all[#all + 1] = l[1] .. "=" .. tostring(l[2]) end
  all = table.concat(all, "\n")
  expect(all:find("Horde AH=", 1, true), "at Neutral: your faction's price: " .. all)
end

function T.mob_drops_and_value_per_kill(ns)
  GoldIntelData.drops = { n = { [1036] = "42|2589:0.5:1.5;4306:0.1:0" }, o = {} }
  GoldIntelDB.items[4306] = { name = "Silk Cloth", sell = 150 }
  local d = ns.data.drops("n", 1036, "horde")
  -- linen: 120 market x 0.95 = 114 a unit, 50% x 1.5 = 85.5; silk: no AH price here, vendor 150 x 10% = 15
  expect(d and d.kills == 42 and #d.items == 2, "parsed")
  expectEq(d.value, math.floor(0.5 * 1.5 * 114 + 0.1 * 150 + 0.5))
  local lines = ns.dropLines("n", 1036)
  expect(lines[1].header and lines[1][2]:find("a kill"), "value per kill in the header")
  expect(lines[2][2]:find("50%%") and lines[2][2]:find("x1.5"), lines[2][2])
  expect(lines[#lines][1]:find("42 loots"), "sample size shown")
  expectEq(#ns.dropLines("n", 999), 0, "no data, no lines")
  GoldIntelDB.settings.tooltipDrops = false
  expectEq(#ns.dropLines("n", 1036), 0, "can be turned off")
end

function T.your_own_kills_fill_in_mobs_without_data(ns)
  GoldIntelData.drops = { n = { [1036] = "42|2589:0.5:1.5" }, o = {} }
  -- 3 kills of a mob the app has nothing for: 2 dropped linen (3 in all), 1 dropped silk
  GoldIntelDB.drops = { ["npc:2000"] = { w = 3, items = { [2589] = { d = 2, q = 3 }, [4306] = { d = 1, q = 1 } } } }
  local d = ns.data.drops("n", 2000, "horde")
  expect(d and d.own and d.early and d.kills == 3, "your kills, marked early")
  expect(math.abs(d.items[1].rate - 2 / 3) < 1e-9 and d.items[1].qty == 1.5, "linen 67% x1.5")
  local lines = ns.dropLines("n", 2000)
  expect(lines[#lines][1]:find("from your 3 kills") and lines[#lines][2]:find("early"), lines[#lines][1])
  -- the app's 42 loots beat your 3; once you've looted it more often, yours win
  expect(not ns.data.drops("n", 1036, "horde").own, "app data with more loots")
  GoldIntelDB.drops["npc:1036"] = { w = 50, items = { [2589] = { d = 10, q = 10 } } }
  local mine = ns.data.drops("n", 1036, "horde")
  expect(mine.own and mine.kills == 50 and not mine.early, "now yours")
  -- updates as you loot (no save needed)
  GoldIntelDB.drops["npc:2000"].w = 4
  expectEq(ns.data.drops("n", 2000, "horde").kills, 4, "live")
end

function T.no_data_no_lines(ns)
  GoldIntelData = nil
  expectEq(#ns.tooltipLines(2589), 0)
end

function T.neutral_house_when_standing_there(ns)
  MOCK.subzone = "Booty Bay"
  fire("AUCTION_HOUSE_SHOW")
  expectEq(ns.data.currentKind(), "neutral")
  local lines = ns.tooltipLines(2589)
  expect(lines[1][2]:find("Neutral AH"), "neutral header")
end

-- GB-088: the wand exclusion uses C_Item.GetItemInfoInstant (Forever has no bare global)
function T.wand_is_not_disenchanted_with_only_c_item(ns)
  GetItemInfoInstant = nil
  GoldIntelData.de = { ench = true, bands = { { 2, 2, 5, 15, "10940:1" } } }
  GoldIntelData.markets.horde.items[10940] = "100,,,,"
  MOCK.items[5240] = { name = "Torchlight Wand", classID = 2, subclassID = 19 }
  MOCK.items[2488] = { name = "Gladius", classID = 2, subclassID = 7 }
  GoldIntelDB.items[5240] = { name = "Torchlight Wand", q = 2, ilvl = 12, cls = 2 }
  GoldIntelDB.items[2488] = { name = "Gladius", q = 2, ilvl = 12, cls = 2 }
  expect(ns.data.disenchant(5240, "horde") == nil, "a wand has no disenchant value")
  expect(ns.data.disenchant(2488, "horde"), "a sword still does")
  local lines = {}
  for _, l in ipairs(ns.tooltipLines(5240)) do lines[#lines + 1] = tostring(l[1]) end
  expect(not table.concat(lines, "\n"):find("DE"), "no disenchant line on a wand's tooltip")
end

return T

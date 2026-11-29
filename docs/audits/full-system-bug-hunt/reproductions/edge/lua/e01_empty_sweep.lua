-- EDGE: fresh install / odd data file: open every page and sub-list, AH/mail/merchant open, tooltips
local function sweep(label, data, preSV)
  reset()
  if preSV then GoldIntelDB = preSV() end
  local okb, ns = pcall(boot, data)
  if not okb then out(label, "BOOT ERROR (timer/handler outside pcall):", ns); ns = BOOTNS end
  
  local Sh = ns.shell
  GoldIntelDB.settings.ui = GoldIntelDB.settings.ui or {}
  if type(GoldIntelDB.settings.ui) == "table" then GoldIntelDB.settings.ui.guideDone = true end
  local steps = {}
  local function try(what, fn) local ok, e = pcall(fn); if not ok then steps[#steps+1] = what .. " -> " .. tostring(e) end end
  try("toggleUI", function() ns.toggleUI() end)
  for _, k in ipairs(Sh.navKeys()) do
    try("go " .. k, function() Sh.go(k) end)
    for _, sub in ipairs({ "Deals", "Flips", "Vendor", "Shopping", "Sell", "Mine", "Snipe" }) do end
  end
  for _, s in ipairs({ { "Buy", 1 }, { "Buy", 2 }, { "Buy", 3 } }) do try("go " .. s[1] .. "/" .. s[2], function() Sh.go(s[1], s[2]) end) end
  try("AUCTION_HOUSE_SHOW", function() fire("AUCTION_HOUSE_SHOW"); advance(2) end)
  for _, k in ipairs(Sh.navKeys()) do try("go(ah) " .. k, function() Sh.go(k) end) end
  try("AUCTION_HOUSE_CLOSED", function() fire("AUCTION_HOUSE_CLOSED"); advance(1) end)
  try("MAIL_SHOW", function() fire("MAIL_SHOW"); advance(1); fire("MAIL_CLOSED") end)
  try("MERCHANT_SHOW", function() fire("MERCHANT_SHOW"); advance(1); fire("MERCHANT_CLOSED") end)
  try("tooltip 2589", function() ns.tooltipLines(2589, 1) end)
  try("tooltip 0", function() ns.tooltipLines(0, 1) end)
  try("tooltip -1", function() ns.tooltipLines(-1, 1) end)
  try("tooltip huge", function() ns.tooltipLines(2^53, 1) end)
  try("advance 120", function() advance(120) end)
  try("logout", function() fire("PLAYER_LOGOUT") end)
  local e = errs()
  out(string.format("%-34s D.ok=%s problem=%s  pcall-failures=%d  logged-errors=%d", label, tostring(ns.data.ok()),
      tostring(ns.data.formatProblem()), #steps, #e))
  for _, s in ipairs(steps) do out("    FAIL", s) end
  local seen = {}
  for _, x in ipairs(e) do if not seen[x] then seen[x] = true; out("    ERR", (x:gsub("\n.*", ""))) end end
  return ns
end
sweep("S0 placeholder, no SV", nil)
sweep("S1 data v=3 (newer)", { v = 3, markets = {} })
sweep("S2 data v=2 empty", { v = 2, vm = 1, t = MOCK.time, markets = {}, ext = { v = 1 } })
sweep("S3 data v=2 empty house tables", { v = 2, vm = 1, t = MOCK.time, markets = { horde = {}, alliance = {}, neutral = {} } })
sweep("S4 data v=2 odd types", { v = 2, vm = 1, t = "now", markets = { horde = { t = "x", cur = "y", items = { [2589] = 120, ["abc"] = "1,2" }, deals = { { id = "x" } }, watch = "w", shopping = { 5 } }, alliance = "x" },
  cart = { { k = 1, id = "abc", q = "many" } }, cartDone = "x", ack = { ["x"] = "123" }, receipt = 5,
  ext = { v = 1, crafting = { v = 1, chars = "x" }, auctions = { v = 1, mine = { { id = "a" } } }, deals = { v = 2 }, intel = { v = 1, rows = 7 } },
  fees = "x", durations = { h = "x" }, vendor = { [1] = "a" }, post = 5, snipe = "x", mailPlan = { items = "x" } })
sweep("S5 SV odd types", nil, function() return { schema = "2", characters = { ["Player-1-00000001"] = { info = "x", moneyLog = 5, recipes = "r", inventory = 7 } },
  scans = "x", items = { [2589] = "Linen" }, settings = { ui = 5 }, account = 3, cartAdd = "x", cartBought = 1, tabReq = 2 } end)
sweep("S6 SV huge-ish (5000 scans)", nil, function()
  local sc = {}
  for i = 1, 5000 do sc[i] = { id = "Player-1-00000001-" .. i, t = 1000 + i, tEnd = 1001 + i, status = "complete", entries = { "2589,20,2400,0,1,5,item:2589" } } end
  return { schema = 2, scans = sc } end)

local T = {}
local EV = "/home/claude/bughunt/evidence/GoldIntelData.lua"
function T.load_real_file()
  MOCK.faction = "Alliance"
  local t0 = os.clock()
  local ns = boot(EV)
  print(string.format("  boot with real file: %.0f ms (Lua 5.4 host, not WoW)", (os.clock() - t0) * 1000))
  local D = ns.data
  expect(D.ok(), "D.ok() false")
  print("  formatProblem:", tostring(D.formatProblem()), " hasTrust:", tostring(D.hasTrust()))
  local n, errs, noresale, kinds = 0, 0, 0, {}
  for kind, m in pairs(GoldIntelData.markets) do
    for id in pairs(m.items) do
      local ok, e = pcall(D.item, id, kind)
      if not ok then errs = errs + 1; if errs < 4 then print("  item err", kind, id, e) end
      else
        n = n + 1
        local ok2, r = pcall(D.resale, e, kind)
        if not ok2 then errs = errs + 1; print("  resale err", id, r) elseif not r then noresale = noresale + 1 end
        if type(id) ~= "number" then print("  non-number key", kind, id) end
      end
    end
    print(string.format("  market %s: m.t=%d cur=%s age=%s noCurrentScan=%s", kind, m.t, tostring(m.cur), tostring(D.age(kind)), tostring(D.noCurrentScan(kind))))
  end
  print("  items parsed", n, "errors", errs, "no resale", noresale)
  -- horde: the player is alliance; what about a horde lookup
  print("  D.market('horde') =", tostring(D.market("horde")))
  -- ack / prune with this file
  print("  ack keys:"); for k, v in pairs(GoldIntelData.ack) do print("    ", k, v.t, #v.skip) end
  local r = ns.importReceipt and ns.importReceipt()
  print("  receipt for this (mock) account:", tostring(r))
  -- ext sections the tabs read
  for name, sec in pairs(GoldIntelData.ext) do if type(sec) == "table" then print("  ext", name, "v=" .. tostring(sec.v), "err=" .. tostring(sec.err)) end end
  -- fees / durations as the addon sees them
  print("  durationHours(1..3):", ns.durationHours(1), ns.durationHours(2), ns.durationHours(3))
  if ns.cutRate then print("  cut alliance/neutral/horde:", ns.cutRate("alliance"), ns.cutRate("neutral"), ns.cutRate("horde")) end
end
return T

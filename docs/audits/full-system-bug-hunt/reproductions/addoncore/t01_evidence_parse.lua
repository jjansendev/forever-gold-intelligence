-- Load the user's real GoldIntelData.lua through the real Data.lua and parse every field the addon reads.
MOCK.faction = "Alliance"; MOCK.npcFaction = "Alliance"
local fileT
do local f = io.open(DATA_FILE):read("*a"); fileT = tonumber(f:match("\nt=(%d+)")) end
MOCK.time = fileT + 600
local ns = boot()
local D = ns.data
p("D.ok", D.ok(), "formatProblem", D.formatProblem(), "hasTrust", D.hasTrust(), "fileAge", D.fileAge())
local KNOWN = {}
for k in pairs(D.BASIS) do KNOWN[k] = true end
for k in pairs(D.FLAGS) do KNOWN[k] = true end
KNOWN["?"] = true; KNOWN["!"] = true; KNOWN["L"] = true
for _, kind in ipairs({ "alliance", "neutral", "horde" }) do
  local m = GoldIntelData.markets[kind]
  if not m then p(kind, "no market in file") else
    local n, errs, nores, unknownLetters, badSig, nilvd, dpdHuge, dpdMax = 0, 0, 0, {}, 0, 0, 0, 0
    for id, raw in pairs(m.items) do
      n = n + 1
      local ok, e = pcall(D.item, id, kind)
      if not ok then errs = errs + 1; if errs < 3 then p("ERR item", id, e) end
      elseif not e then p("nil entry", id, raw)
      else
        if e.sig and not D.SIGNALS[e.sig] then badSig = badSig + 1 end
        if e.trust and e.vd == nil then nilvd = nilvd + 1; if nilvd < 3 then p("vd nil", id, raw, e.code) end end
        for ch in (e.code or ""):gmatch(".") do if not KNOWN[ch] and not ch:match("%d") then unknownLetters[ch] = (unknownLetters[ch] or 0) + 1 end end
        if not D.resale(e, kind) then nores = nores + 1 end
        if e.dpd and e.dpd > dpdMax then dpdMax = e.dpd end
        if e.dpd and e.mv and e.dpd > 10000 then dpdHuge = dpdHuge + 1 end
        local ok2, lines = pcall(ns.tooltipLines, id, nil, nil)
        if not ok2 then errs = errs + 1; if errs < 5 then p("ERR tooltip", id, lines) end end
      end
    end
    local ul = {} for k, v in pairs(unknownLetters) do ul[#ul+1] = k .. "=" .. v end
    p(kind, "items", n, "errors", errs, "noResale", nores, "badSig", badSig, "vdNil", nilvd, "unknownCodeLetters", table.concat(ul, " "),
      "dpd>10000", dpdHuge, "maxDpd", dpdMax, "tr", m.tr and (tostring(m.tr.c) .. "/" .. tostring(m.tr.cf) .. "/" .. tostring(m.tr.days) .. "/" .. tostring(m.tr.dt)))
    -- recipes
    local rn, rbad = 0, 0
    for rid, raw in pairs(m.recipes or {}) do
      rn = rn + 1
      local r = D.recipe(rid, kind)
      if not r or not r.cost or not r.profit or not r.out or not r.conf then rbad = rbad + 1; if rbad < 4 then p("recipe parse", rid, raw) end end
    end
    p(kind, "recipes", rn, "unparsed/partial", rbad)
    p(kind, "age", D.age(kind), "noCurrentScan", D.noCurrentScan(kind), "cur", m.cur, "t", m.t)
  end
end
-- drops
local dn, dbad = 0, 0
for _, k in ipairs({ "n", "o" }) do
  for id, raw in pairs(GoldIntelData.drops[k] or {}) do
    dn = dn + 1
    local ok, d = pcall(D.drops, k, id, "alliance")
    if not ok then dbad = dbad + 1; if dbad < 3 then p("ERR drops", k, id, d) end
    elseif d and #d.items == 0 and (raw:match("|(.+)$") or "") ~= "" then dbad = dbad + 1; if dbad < 5 then p("drops 0 items", k, id, raw:sub(1, 80)) end end
  end
end
p("drops sources", dn, "bad", dbad)
-- de bands
local de = GoldIntelData.de
p("de.ench", de and de.ench, "bands", de and de.bands and #de.bands)
if de and de.bands and de.bands[1] then local b = de.bands[1]; p("band1", b[1], b[2], b[3], b[4], b[5]) end
-- cost basis
local cn, cbad = 0, 0
for id, raw in pairs(GoldIntelData.cb or {}) do cn = cn + 1; if not ns.costBasis(id) then cbad = cbad + 1; if cbad < 4 then p("cb unparsed", id, raw) end end end
p("cb", cn, "unparsed", cbad)
-- ack / receipt
for key in pairs(GoldIntelData.ack) do
  GoldIntelDB.accountKey = key
  local t, skip = ns.ackFor(GoldIntelDB)
  p("ackFor", key, t, "type of raw", type(GoldIntelData.ack[key]))
end
p("receiptText", ns.receiptText())
p("durationHours", ns.durationHours(1), ns.durationHours(2), ns.durationHours(3))
p("cutRate", D.cutRate("alliance"), D.cutRate("neutral"), D.cutRate("horde"), D.cutRate("bogus"))
p("addonUpdateNote", ns.addonUpdateNote() and ns.addonUpdateNote().long)
local rule = ns.ruleFor(2589); p("rule", rule.mode, rule.min, rule.dur, rule.usual)

-- ADD-503: My auctions & trackers > Auctions jumps back to the top on every live change and every minute
dofile("/home/claude/bughunt/work/addonui/common.lua")
local rows = {}
for i = 1, 40 do rows[i] = { id = "a:1:" .. i, item = 2589, n = "Item " .. string.format("%02d", i), ch = "Alt", h = "horde", aid = 1000 + i, q = 1, u = 100 + i, st = "a", seen = MOCK.time - 3600 } end
GoldIntelData = baseData()
GoldIntelData.v, GoldIntelData.vm = 2, 1
GoldIntelData.ext = { v = 1, auctions = { v = 1, t = MOCK.time - 60, mine = { rows = rows, total = 40 }, sum = {} } }
local ns = boot(); items(ns)
GoldIntelDB.settings.ui = { guideDone = true }
ns.toggleUI("TabAuctions")
local tb = ns.shell.page("TabAuctions").views.list[1]
tb:Scroll(-5)        -- wheel down 5 notches (15 rows)
out("after scrolling: offset =", tb.offset)
ns.shell.refresh()
out("plain refresh (nothing changed): offset =", tb.offset)
ns.ah.gen = (ns.ah.gen or 0) + 1           -- what any AH search result / Check press does (AHPanel computeUndercuts)
ns.shell.refresh()
out("after an AH result (ns.ah.gen+1): offset =", tb.offset)
tb:Scroll(-5); out("scrolled again: offset =", tb.offset)
advance(61)                                  -- the memo key holds floor(now/60)
ns.shell.refresh()
out("a minute later, nothing changed: offset =", tb.offset)

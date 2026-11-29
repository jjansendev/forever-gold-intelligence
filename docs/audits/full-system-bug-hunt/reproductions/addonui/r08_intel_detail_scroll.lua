-- ADD-508: Item intel's detail panel resets to its first line on every window refresh (and is built as a new table each time)
dofile("/home/claude/bughunt/work/addonui/common.lua")
GoldIntelData = baseData()
GoldIntelData.v, GoldIntelData.vm = 2, 1
GoldIntelData.ext = { v = 1, intel = { v = 1, t = MOCK.time - 60, houses = { horde = { rows = {
  { item = 2589, n = "Linen Cloth", w = "c", s = 130, b = 100, mv = 120, mn = 110, md = 115, t7 = 0.05, t30 = 0.1, d = 40, vs = 13, cf = 80, fl = "" } }, total = 1 } } } }
local ns = boot(); items(ns)
GoldIntelDB.settings.ui = { guideDone = true }
ns.toggleUI("TabIntel")
local pg = ns.shell.page("TabIntel")
out("detail lines:", #pg.lines, " visible in mock:", pg.detail.visible())
pg.detail:Scroll(-2)
out("scrolled detail: offset =", pg.detail.offset)
ns.shell.refresh()
out("after a refresh (e.g. BAG_UPDATE, 10 s fallback): offset =", pg.detail.offset)

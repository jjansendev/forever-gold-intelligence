-- Bounds.lua ackTime() vs the format-2 ack ({t=, skip=}) the real app writes.
MOCK.faction = "Alliance"
local fileT = tonumber(io.open(DATA_FILE):read("*a"):match("\nt=(%d+)"))
MOCK.time = fileT + 600
dofile(DATA_FILE)
local KEY = "6b0735b2-0"
local function seed()
  local ack = GoldIntelData.ack[KEY]
  local ackT = type(ack) == "table" and ack.t or ack
  GoldIntelDB = { accountKey = KEY, savedAt = ackT + 10, settings = {}, account = {}, characters = {}, scans = {}, sessions = {},
                  items = {}, npcLevels = {} }
  for i = 1, 25000 do GoldIntelDB.items[100000 + i] = { name = "x" .. i, t = ackT - 40 * 86400 } end   -- 40 days old, acked
  for i = 1, 4000 do GoldIntelDB.npcLevels[i] = { lo = 1, hi = 1, t = ackT - 86400 } end
end
seed()
local ns = boot()
local n = 0 for _ in pairs(GoldIntelDB.items) do n = n + 1 end
local m = 0 for _ in pairs(GoldIntelDB.npcLevels) do m = m + 1 end
p("format-2 ack (real file shape):", "items left", n, "of 25000 (cap 20000, TTL 30d)", "npcLevels left", m, "of 4000 (cap 3000)",
  "B.last.items", ns.bounds.last.items, "npcLevels", ns.bounds.last.npcLevels)
-- same data, ack rewritten as a format-1 number
local real = GoldIntelData.ack[KEY]
GoldIntelData.ack[KEY] = real.t
seed()
local out = ns.applyBounds()
n = 0 for _ in pairs(GoldIntelDB.items) do n = n + 1 end
m = 0 for _ in pairs(GoldIntelDB.npcLevels) do m = m + 1 end
p("format-1 ack (number):          ", "items left", n, "npcLevels left", m, "removed", out.items, out.npcLevels)

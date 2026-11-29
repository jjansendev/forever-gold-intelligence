dofile("/home/claude/bughunt/work/addonui/common.lua")
GoldIntelData = baseData()
local ns = boot(); items(ns)
local writes = {}
setmetatable(_G, { __newindex = function(t, k, v) writes[#writes + 1] = tostring(k); rawset(t, k, v) end })
fire("MAIL_SHOW"); fire("MAIL_CLOSED")
out("globals created by MAIL_SHOW/MAIL_CLOSED:", table.concat(writes, ", "))

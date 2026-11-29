-- Which globals does the addon create (load + login + common events)? Compare _G before/after.
local before = {}
for k in pairs(_G) do before[k] = true end
-- watch writes to undeclared globals during runtime too
local created = {}
local mt = getmetatable(_G) or {}
local oldNew = mt.__newindex
setmetatable(_G, { __newindex = function(t, k, v)
  if not before[k] then created[k] = (created[k] or 0) + 1 end
  rawset(t, k, v)
end, __index = mt.__index })
local ns = boot()
fire("AUCTION_HOUSE_SHOW"); fire("MAIL_SHOW"); fire("MAIL_CLOSED"); fire("MERCHANT_SHOW"); advance(2); fire("MERCHANT_CLOSED")
fire("AUCTION_HOUSE_CLOSED"); fire("PLAYER_LOGOUT")
local list = {}
for k in pairs(created) do list[#list + 1] = k end
table.sort(list)
p("globals written by the addon:", table.concat(list, " "))

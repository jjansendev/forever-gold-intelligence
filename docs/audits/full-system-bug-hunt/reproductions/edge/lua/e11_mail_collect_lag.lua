-- EDGE: "Collect all" on a laggy server: the money of one mail is counted again while the take is in flight
reset()
local ns = boot(nil)
MOCK.inbox = { { sender = "Auction House", subject = "Auction successful", money = 100000 } }
local real = TakeInboxMoney
local pending = {}
TakeInboxMoney = function(i) table.insert(MOCK.calls, "TakeInboxMoney " .. i); pending[#pending + 1] = i end   -- server answers later
fire("MAIL_SHOW"); advance(0.1)
ns.mailCollect("all")
for _ = 1, 3 do advance(0.36) end            -- 1 s of server lag
for _, i in ipairs(pending) do local m = MOCK.inbox[i]; if m and m.money > 0 then MOCK.money = MOCK.money + m.money; m.money = 0 end end
table.remove(MOCK.inbox, 1)
advance(1)
local takes = 0; for _, c in ipairs(MOCK.calls) do if c:match("^TakeInboxMoney") then takes = takes + 1 end end
out("TakeInboxMoney calls:", takes, " gold really received:", ns.money and ns.money(MOCK.money) or MOCK.money)
-- the status line the bar shows
out("status text:", GoldIntelMailBar and GoldIntelMailBar.status:GetText())

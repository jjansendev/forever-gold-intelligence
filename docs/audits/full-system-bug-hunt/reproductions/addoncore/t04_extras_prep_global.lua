-- Extras.lua: MAIL_CLOSED handler at line 202 clears a GLOBAL `prep` (the local is declared later),
-- so an attached-but-unsent mail plan survives closing the mailbox.
local ns = boot()
MOCK.items[2589] = { name = "Linen Cloth" }
MOCK.player = "Mainguy"
GoldIntelData = GoldIntelData or {}
GoldIntelData.v, GoldIntelData.markets = 2, {}
GoldIntelData.mailPlan = { id = 7, items = { { to = "Gearhead", id = 2589, q = 20 } } }
MOCK.bags[0] = { [1] = { itemID = 2589, stackCount = 20 } }
fire("MAIL_SHOW")
press(ns.sendNextMaterials)                       -- press 1: attach
p("after attach:", ns.mail.status, "| button:", GoldIntelMailBar.send:GetText())
-- (the handler assigns the global prep = nil; the file-local prep is untouched)
fire("MAIL_CLOSED")                               -- the game returns attachments to the bags
MOCK.sendSlots = {}
p("after MAIL_CLOSED + reopen: is the stale attach state still active? see below")
fire("MAIL_SHOW")                                 -- reopen the mailbox
p("after reopen, button still says:", GoldIntelMailBar.send:GetText())
press(ns.sendNextMaterials)                       -- next press does not attach: it tries to send the stale plan
p("press after reopen ->", ns.mail.status)
local sent = false for _, c in ipairs(MOCK.calls) do if c:find("SendMail") then sent = true end end
p("SendMail called:", sent)
-- same, on a client whose GetSendMailItem is missing (no read-back): the stale prep is mailed and credited
local saved = GetSendMailItem
GetSendMailItem = nil
press(ns.sendNextMaterials)                       -- attach again
fire("MAIL_CLOSED"); MOCK.sendSlots = {}; fire("MAIL_SHOW")
press(ns.sendNextMaterials)                       -- sends an empty mail, credits 20 linen
for _, c in ipairs(MOCK.calls) do if c:find("SendMail") then p("call:", c) end end
fire("MAIL_SEND_SUCCESS")
p("credited as sent (no read-back client):", GoldIntelDB.mailSent and GoldIntelDB.mailSent.sent["Gearhead:2589"])
GetSendMailItem = saved

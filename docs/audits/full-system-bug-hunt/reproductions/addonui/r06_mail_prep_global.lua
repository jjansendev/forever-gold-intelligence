-- ADD-506: Extras.lua's MAIL_CLOSED handler clears a GLOBAL "prep" (the local is declared 100 lines later), so the
-- attached-but-unsent state survives closing the mailbox
dofile("/home/claude/bughunt/work/addonui/common.lua")
GoldIntelData = baseData()
local ns = boot(); items(ns)
MOCK.player = "Mainguy"
GoldIntelData.mailPlan = { id = 111, items = { { to = "Gearhead", id = 2589, q = 25 } } }
MOCK.bags[0] = { [1] = { itemID = 2589, stackCount = 20 }, [2] = { itemID = 2589, stackCount = 20 } }
fire("MAIL_SHOW")
press(ns.sendNextMaterials)                 -- press 1: attaches, button becomes "Mail it to Gearhead"
out("after press 1:", GoldIntelMailBar.send:GetText(), "| status:", ns.mail.status)
fire("MAIL_CLOSED")                          -- walk away without sending (the game clears the send slots)
MOCK.sendSlots = {}
out("global prep after MAIL_CLOSED:", rawget(_G, "prep") == nil and "nil (but the global was assigned)" or tostring(rawget(_G, "prep")))
fire("MAIL_SHOW")                            -- next mailbox visit
out("next visit, Send button:", GoldIntelMailBar.send:GetText(), "(stale: still the old prepared mail)")
press(ns.sendNextMaterials)
out("press on the next visit ->", ns.mail.status)

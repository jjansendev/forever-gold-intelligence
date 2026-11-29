-- ADD-505: the Session badge restarts at every /reload (Save now), although it says "since you logged in"
dofile("/home/claude/bughunt/work/addonui/common.lua")
GoldIntelData = baseData()
local ns = boot(); items(ns)
GoldIntelDB.settings.ui = { guideDone = true }
MOCK.money = 1000000 + 196523            -- earned 19g 65s 23c this login
ns.toggleUI("Home")
local strip = function(s) return (tostring(s):gsub("|c%x%x%x%x%x%x%x%x", ""):gsub("|r", "")) end
out("before Save now:", strip(GoldIntelFrame.badges.session.label:GetText()))
fire("PLAYER_LOGIN")                     -- WoW fires PLAYER_LOGIN again after /reload (Save now reloads the UI)
ns.shell.refresh()
out("after Save now (/reload):", strip(GoldIntelFrame.badges.session.label:GetText()))

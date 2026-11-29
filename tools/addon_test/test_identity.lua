-- GB-031 (INT-008 remainder): the app names characters "Name Surname" (name + the game's suffix) or
-- "Name-Realm"; the game's UnitName is the bare name. Crafting "my recipes" and the mail plan must
-- treat such a name (or a matching GUID) as this character, and type the bare name into the mail.
local T = {}

function T._data() return { v = 2, t = MOCK.time, markets = {} } end

function T.tabcraft_my_index_matches_name_with_surname_or_guid(ns)
  MOCK.player = "Jarragar"
  expectEq(ns.tabCraft.myIndex({ chars = { { n = "Someone Else" }, { n = "Jarragar Lodeglimmer" } } }), 2, "surname")
  expectEq(ns.tabCraft.myIndex({ chars = { { n = "jarragar-Realm" } } }), 1, "realm and case")
  expectEq(ns.tabCraft.myIndex({ chars = { { n = "Jarragarson" } } }), nil, "a longer name is someone else")
  -- a GUID wins over the name when the app sends one
  expectEq(ns.tabCraft.myIndex({ chars = { { n = "Jarragar Alt", g = "Player-1-00000099" }, { n = "Other", g = "Player-1-00000001" } } }), 2)
end

function T.mail_plan_skips_myself_and_types_the_bare_name(ns)
  MOCK.items[2589] = { name = "Linen Cloth" }
  MOCK.player = "Mainguy"
  GoldIntelData.mailPlan = { id = 7, items = { { to = "Mainguy Stonefist", id = 2589, q = 5 },
                                               { to = "Gearhead Cogsworth", id = 2589, q = 5 } } }
  MOCK.bags[0] = { [1] = { itemID = 2589, stackCount = 5 } }
  local todo = ns.materialsToSend()
  expectEq(#todo, 1, "my own character (with its surname) is not a recipient")
  expectEq(todo[1].to, "Gearhead Cogsworth")
  local typed
  SendMailNameEditBox = { SetText = function(_, t) typed = t end }
  fire("MAIL_SHOW")
  press(ns.sendNextMaterials)
  press(ns.sendNextMaterials)
  expect(contains(MOCK.calls, "SendMail Gearhead 2589x5"), table.concat(MOCK.calls, " | "))
  expectEq(typed, "Gearhead", "the recipient box holds the game's name")
  SendMailNameEditBox = nil
  fire("MAIL_SEND_SUCCESS")
  expectEq(GoldIntelDB.mailSent.sent["Gearhead Cogsworth:2589"], 5, "credited under the plan's key")
end

function T.mail_name_keeps_realm(ns)
  expectEq(ns.mailName("Gearhead-OtherRealm"), "Gearhead-OtherRealm")
  expectEq(ns.mailName("Gearhead Cogsworth"), "Gearhead")
end

return T

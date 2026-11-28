-- GI-067 / C-15: the account key's random part is never 0 (math.random returned 0 on the client).
local T = {}

function T.account_key_has_a_real_random_part(ns)
  local real = math.random
  math.random = function() return 0 end            -- as on the client
  local a = ns.keyEntropy()
  math.random = real
  expect(a ~= 0, "GUID + timer mixed in")
  local key = GoldIntelDB.accountKey
  expect(type(key) == "string" and not key:match("%-0$"), "the key made at load: " .. tostring(key))
end

function T.unknown_event_does_not_break_loading(ns)
  -- GI-104: RegisterEvent raises for an event the client doesn't have
  local real = ns.frame.RegisterEvent
  ns.frame.RegisterEvent = function(self, e) if e == "NO_SUCH_EVENT" then error("unknown event") end return real(self, e) end
  local ok = pcall(ns.on, "NO_SUCH_EVENT", function() end)
  ns.frame.RegisterEvent = real
  expect(ok, "ns.on survives")
  local last = GoldIntelDB.errors[#GoldIntelDB.errors]
  expect(last and last.where:find("NO_SUCH_EVENT", 1, true), "and records it")
end

return T

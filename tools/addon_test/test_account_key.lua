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

return T

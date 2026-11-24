-- Diagnostics: checks which APIs exist on this client and disables unsupported features.
-- Results are exported so the companion knows what the data can and cannot contain.
local _, ns = ...

-- feature -> list of required global paths
local REQUIRED = {
  auctionScan   = { "C_AuctionHouse.ReplicateItems", "C_AuctionHouse.GetNumReplicateItems",
                    "C_AuctionHouse.GetReplicateItemInfo" },
  auctionLinks  = { "C_AuctionHouse.GetReplicateItemLink" },
  recipes       = { "C_TradeSkillUI.GetAllRecipeIDs", "C_TradeSkillUI.GetRecipeInfo",
                    "C_TradeSkillUI.GetRecipeSchematic" },
  professions   = { "GetProfessions", "GetProfessionInfo" },
  skillLines    = { "GetNumSkillLines", "GetSkillLineInfo" },   -- classic fallback (First Aid)
  bags          = { "C_Container.GetContainerNumSlots", "C_Container.GetContainerItemInfo" },
  merchant      = { "GetMerchantNumItems", "GetMerchantItemID" },
  merchantInfo  = { "GetMerchantItemInfo" },
  merchantInfo2 = { "C_MerchantFrame.GetItemInfo" },
  money         = { "GetMoney" },
  serverTime    = { "GetServerTime" },
  itemInfo      = { "C_Item.GetItemInfo" },
  itemInfoOld   = { "GetItemInfo" },
  timers        = { "C_Timer.After" },
}

local function resolve(path)
  local obj = _G
  for part in string.gmatch(path, "[^%.]+") do
    if type(obj) ~= "table" then return nil end
    obj = obj[part]
  end
  return obj
end

ns.features = {}

function ns.runDiagnostics(verbose)
  local db = GoldIntelDB
  local results = {}
  for feature, paths in pairs(REQUIRED) do
    local ok, missing = true, {}
    for _, p in ipairs(paths) do
      if type(resolve(p)) ~= "function" then
        ok = false
        table.insert(missing, p)
      end
    end
    ns.features[feature] = ok
    results[feature] = { ok = ok, missing = table.concat(missing, ",") }
  end
  -- secret-value check on data we rely on
  local okMoney, money = ns.safe(GetMoney)
  results.moneyNotSecret = { ok = okMoney and not ns.isSecret(money) and type(money) == "number" }
  ns.features.moneyNotSecret = results.moneyNotSecret.ok
  ns.features.secretsApi = type(issecretvalue) == "function"
  results.secretsApi = { ok = ns.features.secretsApi }
  -- bank layout: modern tabbed bank or classic containers
  ns.features.bankTabs = Enum and Enum.BagIndex and Enum.BagIndex.CharacterBankTab_1 ~= nil or false
  results.bankTabs = { ok = ns.features.bankTabs }

  db.diagnostics = { t = ns.now(), clientBuild = db.clientBuild, addonVersion = ns.VERSION, results = results }
  if verbose then
    for feature, r in pairs(results) do
      ns.print(string.format("%s: %s%s", feature, r.ok and "|cff00ff00ok|r" or "|cffff4040unavailable|r",
        (r.missing and r.missing ~= "") and (" (missing " .. r.missing .. ")") or ""))
    end
  end
  ns.emit("DIAGNOSTICS")
  return results
end

ns.on("PLAYER_LOGIN", function() ns.runDiagnostics(false) end)

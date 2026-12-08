-- Diagnostics: checks which APIs exist on this client and disables unsupported features.
-- Results are exported so the companion knows what the data can and cannot contain.
local _, ns = ...

-- feature -> list of global paths the feature needs
local REQUIRED = {
  auctionScan   = { "C_AuctionHouse.ReplicateItems", "C_AuctionHouse.GetNumReplicateItems",
                    "C_AuctionHouse.GetReplicateItemInfo" },
  auctionLinks  = { "C_AuctionHouse.GetReplicateItemLink" },
  recipes       = { "C_TradeSkillUI.GetAllRecipeIDs", "C_TradeSkillUI.GetRecipeInfo",
                    "C_TradeSkillUI.GetRecipeSchematic" },
  professions   = { "GetProfessions", "GetProfessionInfo" },
  professionLines = { "C_TradeSkillUI.GetAllProfessionTradeSkillLines",
                      "C_TradeSkillUI.GetProfessionInfoBySkillLineID" },   -- First Aid and other secondaries
  bags          = { "C_Container.GetContainerNumSlots", "C_Container.GetContainerItemInfo" },
  merchant      = { "GetMerchantNumItems", "GetMerchantItemID" },
  merchantInfo2 = { "C_MerchantFrame.GetItemInfo" },
  money         = { "GetMoney" },
  serverTime    = { "GetServerTime" },
  itemInfo      = { "C_Item.GetItemInfo" },
  timers        = { "C_Timer.After" },
  sniper        = { "C_AuctionHouse.SendBrowseQuery", "C_AuctionHouse.GetBrowseResults",
                    "C_AuctionHouse.RequestMoreBrowseResults", "C_AuctionHouse.HasFullBrowseResults" },
}

-- Older APIs used only as fallbacks. Missing is expected on Forever (confirmed in client
-- 2026-11-24: GetItemInfo, GetSkillLineInfo and GetMerchantItemInfo are absent).
local OPTIONAL = {
  skillLines    = { "GetNumSkillLines", "GetSkillLineInfo" },
  merchantInfo  = { "GetMerchantItemInfo" },
  itemInfoOld   = { "GetItemInfo" },
  recipeProfession = { "C_TradeSkillUI.GetProfessionInfoByRecipeID" },     -- per-recipe profession
  recipeSkillLine  = { "C_TradeSkillUI.GetTradeSkillLineForRecipe" },      -- its fallback
  -- AH deposit quotes (Deposits.lua): the modern calls first; the old Classic ones only report
  depositItem      = { "C_AuctionHouse.CalculateItemDeposit" },
  depositCommodity = { "C_AuctionHouse.CalculateCommodityDeposit" },
  depositLegacy    = { "CalculateAuctionDeposit" },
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
  for set, optional in pairs({ [REQUIRED] = false, [OPTIONAL] = true }) do
    for feature, paths in pairs(set) do
      local ok, missing = true, {}
      for _, p in ipairs(paths) do
        if type(resolve(p)) ~= "function" then
          ok = false
          table.insert(missing, p)
        end
      end
      ns.features[feature] = ok
      results[feature] = { ok = ok, missing = table.concat(missing, ","), optional = optional or nil }
    end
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

  local prev = db.diagnostics or {}
  -- kept across runs: actions the client blocked (Press.lua) and recent loot sources (World.lua)
  db.diagnostics = { t = ns.now(), clientBuild = db.clientBuild, addonVersion = ns.VERSION, results = results,
                     blocked = prev.blocked, lootGuids = prev.lootGuids, de = prev.de }
  if verbose then
    for _, b in ipairs(db.diagnostics.blocked or {}) do
      ns.print(string.format(ns.col("warn") .. "blocked|r %s ago: %s (%s%s)", ns.ago(ns.now() - (b.t or 0)), tostring(b.fn), tostring(b.event),
        b.press and ", on a press" or ""))
    end
    local lg = db.diagnostics.lootGuids or {}
    if #lg > 0 then
      local last = lg[#lg]
      ns.print(string.format("last loot source: %s (%s)", tostring(last.guid), last.first and "new" or "seen before: a re-opened corpse"))
    end
    local de = db.diagnostics.de
    if type(de) == "table" and de.casts then           -- Disenchant capture (Disenchant.lua): how it found the item / loot
      local function list(t) local o = {}; for k, v in pairs(t or {}) do o[#o + 1] = k .. " " .. v end; table.sort(o); return table.concat(o, ", ") end
      ns.print(string.format("disenchants: %d cast(s); item from %s; materials from %s", de.casts, list(de.target), list(de.mats)))
    end
    for feature, r in pairs(results) do
      local state = r.ok and (ns.col("good") .. "ok|r") or (r.optional and (ns.col("muted") .. "fallback not needed|r") or (ns.col("bad") .. "unavailable|r"))
      ns.print(string.format("%s: %s%s", feature, state,
        (not r.ok and not r.optional and r.missing ~= "") and (" (missing " .. r.missing .. ")") or ""))
    end
    -- last, where the chat window shows it: presses, the AH throttle, the last request and refusal
    if ns.pressDiagLines then
      for _, line in ipairs(ns.pressDiagLines()) do ns.print(ns.col("info") .. line .. "|r") end
    end
  end
  ns.emit("DIAGNOSTICS")
  return results
end

ns.on("PLAYER_LOGIN", function() ns.runDiagnostics(false) end)

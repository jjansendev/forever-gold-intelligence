-- ADD-507: list-row tooltips show the same numbers twice (the item tooltip hook + the row's own card)
dofile("/home/claude/bughunt/work/addonui/common.lua")
GoldIntelData = baseData()
local ns = boot(); items(ns)
GoldIntelDB.settings.ui = { guideDone = true }
-- the client: SetItemByID fills the tooltip and runs the TooltipDataProcessor item post-calls
GameTooltip.SetItemByID = function(tt, id) tt._lines = { "[item " .. id .. "]" }; TooltipDataProcessor.calls[Enum.TooltipDataType.Item](tt, { type = 0, id = id }) end
GameTooltip.SetOwner = function(tt, o) tt._owner = o; tt._lines = {} end
MOCK.scanHouse = nil
ns.toggleUI("Buy")
local p = ns.shell.page("Buy")
local row = p.list.rows[1]
row._scripts.OnEnter(row)
local seen = {}
for _, l in ipairs(GameTooltip._lines) do
  local k = tostring(l):gsub("|c%x%x%x%x%x%x%x%x", ""):gsub("|r", "")
  out("  ", k)
end

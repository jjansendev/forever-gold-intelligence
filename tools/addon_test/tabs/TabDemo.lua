-- The example tab of the in-game tab contract (docs/INGAME_TABS.md). Not shipped: the extension
-- harness (core/tests/ingame_harness.py) loads it after the addon's own files, with the data file
-- the Python example section (core/tests/ingame_demo_section.py) wrote. A real tab is the same shape:
-- one file in addon/GoldIntel/ (already listed in the TOC) and one module in companion/ingame/.
local _, ns = ...
local T = ns.tabs

T.register({
  key = "Demo", label = "Demo", icon = "Interface\\Icons\\INV_Misc_Note_01", order = 90,
  ext = "demo", versions = { 1 },
  build = function(pg)
    pg.list = T.table(pg.body, {
      sortId = "tab:Demo", sort = { key = "p", desc = true }, empty = "No demo rows at this house.",
      columns = { T.col.item("Item"), T.col.money("p", "Profit"), T.col.number("u", "Units"), T.col.trust() },
      tooltip = function(r) return { { "Buy below", ns.money(r.b or 0) } } end,
      actions = {
        { label = "Cart", kind = "cart", run = function(r) ns.cartAddLocal(r.item, r.u or 1, r.b) end },
        { label = "Search", kind = "ah", width = 56, run = function(r) ns.ah.search(r.item, r.b) end,
          enabled = function() return ns.scan.ahOpen end },
      },
    })
    pg.list:SetPoint("TOPLEFT")
    pg.list:SetPoint("BOTTOMRIGHT")
  end,
  refresh = function(pg, sec)
    local rows, total = T.rows(sec)
    pg.list:SetRows(rows, sec)
    return #rows, total
  end,
})

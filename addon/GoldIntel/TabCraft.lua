-- Crafting & planner (P5-04; contract: docs/INGAME_TABS.md). The app writes GoldIntelData.ext.crafting
-- (core/goldintel/companion/ingame/crafting.py) from the same services as its Crafting Profits and
-- Profession Planner pages; this page only shows it:
--   Top crafts     the most profitable crafts per profession at this house, "my recipes" by default
--   Level plan     the planner's steps for your character's profession, to the next rank cap
--   Shopping list  that plan's materials, each with its price basis and age
-- Actions: Mats / Cart add to the in-game cart (not a press); Search is one AH request on its own
-- press; Open shows the recipe (profession window open) or the app's page. The action bar on the
-- shopping list searches the next material (one request per press) and adds the whole list to the cart.
local _, ns = ...
local T = ns.tabs
local ui, C = ns.ui, ns.ui.C

local VIEWS = { "Top crafts", "Level plan", "Shopping list" }
local COUNTS = { 1, 5, 10, 20 }
-- the game's recipe difficulty colours (red, orange, yellow, green, grey), not the palette
local COLOUR = { r = { 1, 0.25, 0.25 }, o = { 1, 0.5, 0.25 }, y = { 1, 0.82, 0 }, g = { 0.25, 0.75, 0.25 }, x = { 0.6, 0.6, 0.6 } }
local COLOUR_WORD = { r = "red", o = "orange", y = "yellow", g = "green", x = "grey" }
local USED = { v = "vendor", a = "AH", d = "disenchant" }
local CREDIT_WORD = { none = "kept (no credit)", vendor = "sold to a vendor", ah = "sold on the AH", de = "disenchanted",
                      best = "the best of vendor, AH and disenchant" }
local SRC = { a = "AH", v = "vendor", c = "make it" }

local st = { view = 1, mine = true, prof = nil, n = 5, plan = nil, next = 1 }

local function settings()
  local s = ns.shell.settings()
  s.tabCraft = s.tabCraft or {}
  return s.tabCraft
end

local function appURL(path)
  local base = (type(GoldIntelData) == "table" and GoldIntelData.app) or "http://127.0.0.1:8765"
  return base .. "/#/" .. path
end

-- my index in sec.chars, or nil: by GUID when the app sent one, else the bare name ("Name Surname" /
-- "Name-Realm" -> name; realms are often not recorded) (GB-031)
local function myIndex(sec)
  for i, c in ipairs(sec and type(sec.chars) == "table" and sec.chars or {}) do
    if type(c) == "table" and ns.isMyCharacter(c.n, c.g) then return i end
  end
  return nil
end

local function knows(row, idx)
  for _, k in ipairs(row.k or {}) do if k == idx then return true end end
  return false
end

local function houseWord(kind)
  return kind == "neutral" and "Neutral" or (tostring(kind or "?"):sub(1, 1):upper() .. tostring(kind or "?"):sub(2))
end

-- add q of an item to the in-game cart at this house, on top of what an earlier add put there
local function addToCart(id, q, max)
  if not id or not q or q <= 0 then return end
  -- what the cart already plans for it here: the app's line too, after a /reload (TAB-PAR-005)
  local line = ns.cartLineFor and ns.cartLineFor(id, ns.data.currentKind())
  local have = line and line.q or 0
  ns.cartAddLocal(id, have + q, max, nil, "craft")      -- labelled Crafting materials, in game and in the app
end

local function openRecipe(r)
  local pf = _G.ProfessionsFrame or _G.TradeSkillFrame
  if r.rid and pf and pf.IsShown and pf:IsShown() and C_TradeSkillUI and C_TradeSkillUI.OpenRecipe then
    pcall(C_TradeSkillUI.OpenRecipe, r.rid)
    return
  end
  if r.item then ns.shell.showURL(appURL("item/" .. r.item), ns.itemName(r.item))
  else ns.shell.showURL(appURL(st.view == 1 and "crafting" or "planner"), r.n) end
end

-- ── top crafts ──────────────────────────────────────────────────────────────
-- the rows to show (mine / all, one profession / all), cached until something changes
local function craftRows(pg, sec)
  local rows, total = T.rows(sec)
  local me = myIndex(sec)
  local mine = st.mine and me ~= nil
  local key = tostring(rows) .. "|" .. tostring(mine) .. "|" .. tostring(st.prof)
  if pg.craftKey ~= key then
    local out = {}
    for _, r in ipairs(rows) do
      if (not mine or knows(r, me)) and (not st.prof or r.pr == st.prof) then out[#out + 1] = r end
    end
    pg.craftKey, pg.craftList = key, out
  end
  return pg.craftList, rows, total, mine, me
end

local function house(sec)
  local h = sec and sec.houses and sec.houses[ns.data.currentKind()]
  return type(h) == "table" and h or {}
end

-- "Enchanting: 2 profitable · 1 unprofitable · 2 missing prices" for the professions in view
local function craftSummary(sec, mine, me, list)
  local h = house(sec)
  local parts, mineProf = {}, {}
  for _, r in ipairs(list or {}) do mineProf[r.pr or ""] = true end
  for _, p in ipairs(h.prof or {}) do
    if (not st.prof or p.pr == st.prof) and (not mine or mineProf[p.pr]) then
      parts[#parts + 1] = string.format("%s: %d profitable · %d not · %d missing prices", p.pr, p.ok or 0, p.bad or 0, p.miss or 0)
    end
  end
  local who = mine and ("recipes " .. ((sec.chars[me] or {}).n or "you") .. " knows") or "every character's recipes"
  return "At the " .. houseWord(ns.data.currentKind()) .. " AH, " .. who .. ". " .. table.concat(parts, "  ·  ")
end

local function craftEmpty(sec, mine)
  local h = house(sec)
  if (h.rc or 0) == 0 then
    return "No recipes yet. Open each profession window once per character, then Save now: the app prices what you know."
  end
  local miss = {}
  for _, m in ipairs(h.miss or {}) do miss[#miss + 1] = (m.n ~= "" and m.n or ns.itemName(m.item)) .. " (" .. (m.c or 0) .. ")" end
  local text = mine and "None of your recipes can be priced at this house yet." or "No recipe can be priced at this house yet."
  if #miss > 0 then text = text .. " Prices most often missing: " .. table.concat(miss, ", ") .. ". Scan the AH, then Save now." end
  if mine then text = text .. " (All characters shows the others' recipes.)" end
  return text
end

local function addCraftMats(r)
  local buy, vendor, make = 0, {}, {}
  for _, m in ipairs(r.m or {}) do
    local id, q, max, how = m[1], m[2], m[3], m[4]
    if how == 0 then addToCart(id, q * st.n, max); buy = buy + 1
    elseif how == 1 then vendor[#vendor + 1] = (q * st.n) .. "x " .. ns.itemName(id)
    else make[#make + 1] = ns.itemName(id) end
  end
  if #vendor > 0 then ns.print("From a vendor for " .. st.n .. "x " .. r.n .. ": " .. table.concat(vendor, ", ")) end
  if #make > 0 then ns.print("Make these yourself first: " .. table.concat(make, ", ")) end
  if buy == 0 and #vendor == 0 and #make == 0 then ns.print(r.n .. ": no materials to buy.") end
end

-- ── level plan ──────────────────────────────────────────────────────────────
-- my plans first; none for me: everyone's
local function plansFor(sec)
  local me, mine, all = myIndex(sec), {}, {}
  for _, p in ipairs(sec.plans or {}) do
    all[#all + 1] = p
    if p.ch == me then mine[#mine + 1] = p end
  end
  return #mine > 0 and mine or all, #mine > 0
end

local function currentPlan(sec)
  local list = plansFor(sec)
  local want = st.plan or settings().plan
  for _, p in ipairs(list) do if p.id == want then return p, list end end
  return list[1], list
end

local function planLabel(sec, p)
  if not p then return "No plan" end
  local c = sec.chars and sec.chars[p.ch]
  return (c and c.n and (c.n .. ": ") or "") .. p.pr .. " " .. p.s0 .. "-" .. p.s1
end

local function planSummary(sec, p)
  if not p then return "No profession plan: the app plans each profession your characters have (Alchemy ... Tailoring), to the next rank cap." end
  if p.note then return p.note end
  local s = string.format("%s %d -> %d at the %s AH · ~%s crafts · materials %s - made items %s = net %s",
    p.pr, p.s0, p.s1, houseWord(p.h), tostring(math.floor((p.x or 0) + 0.5)), ns.money(p.gr or 0), ns.money(p.cd or 0), ns.money(p.net or 0))
  if (p.lc or 0) > 0 then s = s .. " · learning " .. ns.money(p.lc) end
  s = s .. " · total " .. ns.money(p.tot or 0)
  if p.ok == 0 then s = s .. ". " .. ui.hex(C.bad) .. "Can't get past " .. tostring(p.bl or "?") .. ": no priced recipe gives points there.|r" end
  if p.rk and #p.rk > 0 then s = s .. ". Train: " .. table.concat(p.rk, "; ") end
  return s
end

local function legMats(r)
  local p = currentPlan(st.sec or {})
  local shop = {}
  for _, s in ipairs(p and p.shop and p.shop.rows or {}) do shop[s.item] = s end
  local vendor, added = {}, 0
  for _, m in ipairs(r.m or {}) do
    local id, q = m[1], math.ceil(m[2] or 0)
    local s = shop[id]
    if s and s.src == "v" then vendor[#vendor + 1] = q .. "x " .. ns.itemName(id)
    elseif s and s.src == "a" then addToCart(id, q, s.mx or s.u); added = added + 1 end
  end
  if #vendor > 0 then ns.print("From a vendor for " .. r.n .. ": " .. table.concat(vendor, ", ")) end
  if added == 0 and #vendor == 0 then ns.print(r.n .. ": nothing to buy on the AH.") end
end

local function madeText(r)
  if r.gt then return "" end
  if not r.u then return r.item and "no credit" or "" end
  return USED[r.u] .. " " .. ns.money(r.cp or 0)
end

-- ── shopping list ───────────────────────────────────────────────────────────
local function toBuy(s) return math.max(0, (s.b or 0) - (s.h or 0)) end

local function allToCart()
  local p = currentPlan(st.sec or {})
  local n, vendor = 0, {}
  for _, s in ipairs(p and p.shop and p.shop.rows or {}) do
    local q = toBuy(s)
    if q > 0 and s.src == "a" then ns.cartAddLocal(s.item, q, s.mx or s.u); n = n + 1
    elseif q > 0 and s.src == "v" then vendor[#vendor + 1] = q .. "x " .. ns.itemName(s.item) end
  end
  if #vendor > 0 then ns.print("From a vendor: " .. table.concat(vendor, ", ")) end
  if n == 0 then ns.print("Nothing to buy on the AH for this plan.") end
end

-- the summary over the tables grows to its text (2 to 5 lines) and the tables move down with it (GB-139)
local function setSummary(pg, text)
  pg.summary:SetText(text)
  local h = pg.summary.GetStringHeight and pg.summary:GetStringHeight()
  if type(h) ~= "number" or h <= 0 then h = 24 end
  h = math.max(24, math.min(60, math.ceil(h)))
  pg.summary:SetHeight(h)
  if h ~= pg.sumH then
    pg.sumH = h
    if pg.place then for _, tb in ipairs(pg.views or {}) do pg.place(tb) end end
  end
end

-- the next AH material still to buy, from st.next on (wraps)
local function nextSearch(p)
  local rows = p and p.shop and p.shop.rows or {}
  local n = #rows
  for k = 0, n - 1 do
    local i = ((st.next - 1 + k) % n) + 1
    local s = rows[i]
    if s.src == "a" and toBuy(s) > 0 then return s, i end
  end
end

-- ── the page ────────────────────────────────────────────────────────────────
local function showView(pg)
  for i, tb in ipairs(pg.views) do tb:SetShown(i == st.view) end
  pg.mineChip:SetShown(st.view == 1)
  pg.profChip:SetShown(st.view == 1)
  pg.countChip:SetShown(st.view == 1)
  pg.planChip:SetShown(st.view ~= 1)
end

local function profMenu(pg)
  local sec = st.sec
  local items = { { text = "All professions", checked = st.prof == nil, onClick = function() st.prof = nil; ns.shell.refreshSoon() end } }
  local seen = {}
  for _, r in ipairs((T.rows(sec))) do
    if r.pr and not seen[r.pr] then
      seen[r.pr] = true
      local name = r.pr
      items[#items + 1] = { text = name, checked = st.prof == name, onClick = function() st.prof = name; ns.shell.refreshSoon() end }
    end
  end
  ui.menu(pg.profChip, items, "Profession")
end

local function planMenu(pg)
  local sec = st.sec or {}
  local list = plansFor(sec)
  local cur = currentPlan(sec)
  local items = {}
  for _, p in ipairs(list) do
    items[#items + 1] = { text = planLabel(sec, p), checked = cur and cur.id == p.id,
      onClick = function() st.plan = p.id; settings().plan = p.id; st.next = 1; ns.shell.refreshSoon() end }
  end
  if #items == 0 then items[1] = { text = "No plans", disabled = true } end
  ui.menu(pg.planChip, items, "Profession plan")
end

T.register({
  key = "TabCraft", label = "Crafting & planner", nav = "Crafting", icon = "Interface\\Icons\\Trade_BlackSmithing", order = 20,
  ext = "crafting", versions = { 1 },
  build = function(pg)
    st.view = settings().view or 1
    if settings().mine == false then st.mine = false end
    st.n = settings().n or st.n
    pg.tabs = ui.tabs(pg.body, VIEWS, function(i) st.view = i; settings().view = i; showView(pg); ns.shell.refreshSoon() end)
    pg.tabs:SetPoint("TOPLEFT")
    pg.tabs:SetPoint("TOPRIGHT")
    -- chips on the right of the view tabs
    pg.planChip = ui.chip(pg.body, "Plan", function() planMenu(pg) end)
    pg.planChip:SetPoint("TOPRIGHT", 0, -2)
    pg.planChip.tip = "Which profession plan to show"
    pg.countChip = ui.chip(pg.body, "Mats x5", function(self)
      local i = 1
      for k, v in ipairs(COUNTS) do if v == st.n then i = k end end
      st.n = COUNTS[i % #COUNTS + 1]; settings().n = st.n; ns.shell.refreshSoon()
    end)
    pg.countChip:SetPoint("TOPRIGHT", 0, -2)
    pg.countChip.tip = "Mats adds the materials for this many crafts (click to change)"
    pg.profChip = ui.chip(pg.body, "All professions", function() profMenu(pg) end)
    pg.profChip:SetPoint("RIGHT", pg.countChip, "LEFT", -4, 0)
    pg.mineChip = ui.chip(pg.body, "My recipes", function()
      st.mine = not st.mine; settings().mine = st.mine; ns.shell.refreshSoon()
    end)
    pg.mineChip:SetPoint("RIGHT", pg.profChip, "LEFT", -4, 0)
    pg.mineChip.tip = "Only the recipes the character you're playing knows, or every character's"
    pg.summary = ui.text(pg.body, "tiny", C.muted)
    pg.summary:SetPoint("TOPLEFT", 0, -28)
    pg.summary:SetPoint("RIGHT")
    pg.summary:SetHeight(24)
    pg.summary:SetWordWrap(true)
    -- the tables start under the summary, however many lines it has (GB-139)
    local function place(tb) tb:ClearAllPoints(); tb:SetPoint("TOPLEFT", 0, -30 - (pg.sumH or 24)); tb:SetPoint("BOTTOMRIGHT") end
    pg.place = place

    pg.crafts = T.table(pg.body, {
      sortId = "tab:TabCraft:crafts", sort = { key = "p", desc = true }, placeholder = "Filter recipes",
      columns = {
        T.col.item("Recipe"),
        { key = "pr", label = "Profession", width = 74, prio = 40 },
        T.col.money("c", "Mats", 66, 60),
        T.col.money("r", "Sells for", 66, 70),
        { key = "p", label = "Profit", width = 70, min = 46, prio = 95, align = "RIGHT", text = function(r) return ns.money(r.p or 0) end,
          short = function(r) return T.moneyShort(r.p or 0) end,
          color = function(r) return (r.p or 0) > 0 and C.good or C.bad end,
          draw = T.signedDraw(function(r) return r.p or 0 end) },
        { key = "d", label = "Sells/d", width = 44, prio = 50, align = "RIGHT", text = function(r) return r.d and tostring(r.d) or "?" end },
        T.col.trust(nil, 80, 80),
      },
      tooltip = function(r)
        local out = { { "Materials", ns.money(r.c or 0) }, { "Sells for (after the cut)", ns.money(r.r or 0) },
                      { "Profit", ns.money(r.p or 0) } }
        if r.roi then out[#out + 1] = { "Return", r.roi .. "%" } end
        if r.d then out[#out + 1] = { "Sells a day (est.)", tostring(r.d) } end
        if r.dts then out[#out + 1] = { "Days to sell one", tostring(r.dts) } end
        if r.uv then out[#out + 1] = "Unverified sell price: little history here, or far above other houses." end
        if r.nk then out[#out + 1] = "None of your characters knows this recipe (from the shared recipe database): learn it first." end
        out[#out + 1] = "Profit is after the AH cut and the expected deposit cost (the app's Crafting Profits page)."
        for _, m in ipairs(r.m or {}) do
          out[#out + 1] = { m[2] .. "x " .. ns.itemName(m[1]), (m[4] == 1 and "vendor " or m[4] == 2 and "make it " or "") .. ns.money(m[3]) }
        end
        return out
      end,
      hint = "Click: open the recipe (profession window open) or the app",
      onClick = function(r) openRecipe(r) end,
      actions = {
        { label = "Mats", kind = "cart", tip = "Add this recipe's AH materials to the cart (Mats xN at the top)",
          run = function(r) addCraftMats(r) end },
        { label = "Open", kind = "open", run = function(r) openRecipe(r) end },
      },
    })
    place(pg.crafts)

    pg.legs = T.table(pg.body, {
      sortId = "tab:TabCraft:legs", sort = { key = "s0", desc = false }, placeholder = "Filter steps",
      columns = {
        { key = "s0", label = "Skill", width = 54, keep = true, text = function(r) return r.s0 .. "-" .. r.s1 end,
          color = function() return C.text end },
        { key = "n", label = "Craft", text = function(r) return (r.gt and "Mine: " or "") .. (r.n or "") end,
          color = function(r) return COLOUR[r.col] or C.text end },
        { key = "x", label = "Crafts", width = 40, prio = 80, align = "RIGHT", text = function(r) return r.gt and "-" or tostring(r.x or 0) end },
        T.col.money("c", "Mats/ea", 64, 60),
        { key = "cp", label = "Made", width = 80, min = 56, prio = 50, align = "RIGHT", text = madeText,
          short = function(r) return (not r.gt and r.u) and (USED[r.u] .. " " .. T.moneyShort(r.cp or 0)) or nil end },
        { key = "p", label = "Net", width = 66, min = 46, prio = 90, align = "RIGHT", text = function(r) return r.gt and "time" or ns.money(r.p or 0) end,
          short = function(r) return (not r.gt) and T.moneyShort(r.p or 0) or nil end,
          draw = T.signedDraw(function(r) return (not r.gt) and (r.p or 0) or nil end) },
        T.col.trust(nil, 80, 70),
      },
      tooltip = function(r)
        if r.gt then return { "No recipe gives points here: level by mining these nodes.", r.ln } end
        local out = { { "Skill", r.s0 .. " -> " .. r.s1 .. " (" .. (COLOUR_WORD[r.col] or "?") .. " at the start)" },
                      { "Expected crafts", tostring(r.x or 0) }, { "Materials each", ns.money(r.c or 0) },
                      { "Materials (gross)", ns.money(r.g or 0) }, { "Made items' credit", ns.money(r.cr or 0) },
                      { "Net cost", ns.money(r.p or 0) } }
        if r.item then
          out[#out + 1] = { "Makes", (r.mq and (r.mq .. "x ") or "") .. (r.on or ns.itemName(r.item)) }
          out[#out + 1] = { "  to a vendor", r.mv and ns.money(r.mv) or "no data" }
          out[#out + 1] = { "  on the AH (after the cut)", r.ma and ns.money(r.ma) or "no data" }
          out[#out + 1] = { "  disenchanted (expected)", r.md and (ns.money(r.md) .. (r.mdx and " (not credited)" or "")) or "-" }
          out[#out + 1] = { "  counted", r.u and (USED[r.u] .. " " .. ns.money(r.cp or 0) .. " a craft") or "nothing" }
          if r.dn then out[#out + 1] = r.dn end
        end
        if r.b and #r.b == 4 then out[#out + 1] = { "Colours", table.concat(r.b, " / ") } end
        local learn = r.l == "known" and "known" or r.l == "auto" and "with the profession" or r.l == "item" and "recipe item" or ("trainer" .. (r.est and " (learn skill estimated)" or ""))
        out[#out + 1] = { "Learn", learn .. (r.lc and (" " .. ns.money(r.lc)) or "") }
        if r.ln then out[#out + 1] = r.ln end
        if r.alt then out[#out + 1] = r.alt end
        local names = {}
        local p = currentPlan(st.sec or {})
        for _, s in ipairs(p and p.shop and p.shop.rows or {}) do names[s.item] = s.n end
        for _, m in ipairs(r.m or {}) do
          out[#out + 1] = { tostring(m[2]) .. "x", (names[m[1]] and names[m[1]] ~= "") and names[m[1]] or ns.itemName(m[1]) }
        end
        return out
      end,
      hint = "Click: open the recipe (profession window open) or the app",
      onClick = function(r) openRecipe(r) end,
      actions = {
        { label = "Mats", kind = "cart", tip = "Add this step's AH materials to the cart (expected crafts, rounded up)",
          run = function(r) legMats(r) end, enabled = function(r) return not r.gt end },
        { label = "Open", kind = "open", run = function(r) openRecipe(r) end },
      },
    })
    place(pg.legs)

    pg.shop = T.table(pg.body, {
      sortId = "tab:TabCraft:shop", sort = { key = "c", desc = true }, placeholder = "Filter materials",
      columns = {
        T.col.item("Material"),
        { key = "need", label = "Buy", width = 36, align = "RIGHT", text = function(r) return tostring(toBuy(r)) end, value = toBuy },
        { key = "h", label = "Have", width = 36, align = "RIGHT", text = function(r) return tostring(r.h or 0) end },
        T.col.money("u", "Each", 60),
        T.col.money("c", "Cost", 66),
        { key = "src", label = "From", width = 46, text = function(r) return SRC[r.src] or "?" end },
        T.col.trust(nil, 80),
      },
      tooltip = function(r)
        local out = { { "Expected need", tostring(r.q or 0) }, { "You have (bags, bank, mail)", tostring(r.h or 0) },
                      { "Buy", tostring(toBuy(r)) } }
        if r.ln then out[#out + 1] = { "Listed now", tostring(r.ln) } end
        if r.mx then out[#out + 1] = { "Dearest unit you'd pay", ns.money(r.mx) } end
        if r.est then out[#out + 1] = "Cost is unit x quantity, an estimate (not enough listed now)." end
        return out
      end,
      actions = {
        { label = "Cart", kind = "cart", run = function(r) ns.cartAddLocal(r.item, toBuy(r), r.mx or r.u) end,
          enabled = function(r) return r.src == "a" and toBuy(r) > 0 end },
        { label = "Search", kind = "ah", width = 56, run = function(r) ns.ah.search(r.item, r.mx or r.u, toBuy(r)) end,
          -- nothing left to buy: no search (it spent the press's AH request on a target of 0, TAB-GAMEB-007)
          enabled = function(r) return ns.scan.ahOpen and r.src == "a" and toBuy(r) > 0 end },
      },
    })
    place(pg.shop)
    pg.views = { pg.crafts, pg.legs, pg.shop }
    pg.tabs:Select(st.view, true)
    showView(pg)
  end,

  refresh = function(pg, sec)
    st.sec = sec
    -- lit only when it applies: a character the app has no recipes for sees every character's (TAB-GAMEB-011)
    local known = myIndex(sec) ~= nil
    pg.mineChip:SetOn(st.mine and known)
    pg.mineChip.tip = known and "Only the recipes the character you're playing knows, or every character's"
      or "Not available: the app has no recipes for the character you're playing yet (open its profession windows, then save). Showing every character's."
    pg.profChip:SetText(st.prof or "All professions")
    pg.countChip:SetText("Mats x" .. st.n)
    if st.view == 1 then
      local list, rows, total, mine, me = craftRows(pg, sec)
      pg.crafts.opts.empty = craftEmpty(sec, mine)
      pg.crafts:SetRows(list, sec)
      setSummary(pg, craftSummary(sec, mine, me, list))
      return #rows, total
    end
    local p = currentPlan(sec)
    pg.planChip:SetText(planLabel(sec, p))
    setSummary(pg, planSummary(sec, p))
    if st.view == 2 then
      pg.legs.opts.empty = p and (p.note or "No steps.") or "No plan."
      local legs = p and p.legs or {}
      pg.legs:SetRows(legs.rows or {}, sec)
      return #(legs.rows or {}), legs.total
    end
    pg.shop.opts.empty = p and (p.note or "Nothing to buy.") or "No plan."
    local shop = p and p.shop or {}
    pg.shop:SetRows(shop.rows or {}, sec)
    return #(shop.rows or {}), shop.total
  end,

  -- shopping list: one AH search per press for the next material, and the whole list to the cart
  action = function(pg, sec)
    local p = currentPlan(sec)
    local status = "Crafting & planner: " .. (T.ageText(sec))
    if st.view ~= 3 or not p then return "Save now", true, ns.askSave, nil, nil, nil, status .. ". Save now (/reload) loads newer numbers." end
    local s, i = nextSearch(p)
    if ns.scan.ahOpen and s then
      return "Search: " .. ns.itemName(s.item), true, function()
        -- the list moves on only when the search went (GB-071); its quantity is what's left to buy
        if ns.ah.search(s.item, s.mx or s.u, toBuy(s)) then st.next = i + 1 end
      end, "All to cart", true, allToCart, status
    end
    return "All to cart", true, allToCart, "Save now", true, ns.askSave, status .. (s and ". At the AH, the bar searches each material." or "")
  end,
})

ns.tabCraft = { state = st, myIndex = myIndex }       -- for tests

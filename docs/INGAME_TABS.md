# In-game tabs: the contract

The app still computes everything and writes `GoldIntelData.lua`; the addon shows it. Each in-game tab
(Deals & flips, Crafting & planner, My auctions & trackers, Item intel) is **one Python module plus one
Lua file**, and adding one edits no shared file:

| Tab | App side (new file) | Addon side (replace the placeholder) | Section name |
|---|---|---|---|
| Deals & flips (P5-03) | `core/goldintel/companion/ingame/deals.py` | `addon/GoldIntel/TabDeals.lua` | `deals` |
| Crafting & planner (P5-04) | `core/goldintel/companion/ingame/crafting.py` | `addon/GoldIntel/TabCraft.lua` | `crafting` |
| My auctions & trackers (P5-05) | `core/goldintel/companion/ingame/auctions.py` | `addon/GoldIntel/TabAuctions.lua` | `auctions` |
| Item intel (P5-02) | `core/goldintel/companion/ingame/intel.py` | `addon/GoldIntel/TabIntel.lua` | `intel` |

The four Lua files are already listed in `GoldIntel.toc` (after `Tabs.lua`) and exist as one-comment
placeholders. The four module names are in `ingame.KNOWN`, the fallback for a frozen (PyInstaller)
build where `pkgutil` may list nothing. A tab with another name works when not frozen; for the
installers add it to `KNOWN` too.

A worked example used by the tests: `core/tests/ingame_demo_section.py` with
`tools/addon_test/tabs/TabDemo.lua`. Neither ships: the demo is test-only.

## 1. The app side: a section module

```python
# core/goldintel/companion/ingame/deals.py
NAME = "deals"            # key under GoldIntelData.ext; default the file name; [a-z][a-z0-9_]{0,23}
VERSION = 1               # schema version of this section; bump on any change the Lua file must know about
BUDGET = 48 * 1024        # optional: rendered Lua bytes before a warning (default ingame.DEFAULT_BUDGET)
LIMIT = 50

def build(ctx):           # -> dict (the payload) or None (no section this time)
    houses = {}
    for kind, market_id in ctx.houses.items():          # "horde" | "alliance" | "neutral" -> market id
        res = ctx.svc.flips(market_id)                    # the SAME service call the dashboard route makes
        rows = [{"id": o["rec_id"], "item": int(o["item_key"]), "n": o.get("name") or "",
                 "b": o["buy_below"], "p": o["expected_net_profit"], **ctx.trust(o)}
                for o in res["opportunities"]]
        houses[kind] = ctx.cap(rows, LIMIT)              # {"rows": first LIMIT, "total": N when cut}
    return {"houses": houses}
```

The app writes `GoldIntelData.ext.deals = {v = 1, t = <build time, unix s>, houses = {...}}`.

**What the framework guarantees** (`companion/ingame/__init__.py`, called from `datafile._extras`):

- A section is written **only** under `ext[NAME]`. `ctx.data` is a read-only view of the file built so
  far (every core key: `markets`, `items`, `cart`, ...). Writing to it raises, so a section can't
  overwrite core data (GI-098). Read it if you need it, but prefer the service call.
- `v` and `t` are added by the framework. A payload that uses `v`, `t`, `err`, `warn` or `bytes`,
  or that isn't a dict, is refused.
- **Errors are loud and contained.** A duplicate `NAME`, a bad `NAME` (`v` is taken), a missing or
  non-int `VERSION`, a missing `build`, or the old `market_section`/`global_section` hooks are each
  logged as errors and the module is skipped. In strict mode (the tests and the harness) they raise
  `ExtensionError`. A `build()` that raises costs only its own section. The section becomes
  `{v, t, err = "build failed"}`, which the tab shows.
- **Size budget.** The game parses the whole file at /reload, so the framework measures the section's
  rendered Lua size. Over `BUDGET`, the section is kept with `warn = "over budget"` (the tab header
  shows it) and a log warning. Over `2 × BUDGET`, it is refused: `{v, t, err = "too large"}`.
  Over `TOTAL_BUDGET` (256 KB) for all sections together, a log warning. Keep rows capped (`ctx.cap`)
  and keys short.
- The quick write (Send to game: the cart, plans) keeps sections from the last full build unchanged,
  so `ext[NAME].t` stays the section's build time while `GoldIntelData.t` moves on. Use the
  section's `t` for ages, never the file's. (The core rows' `ag` under `markets` is re-based by the quick write, `datafile.rebase_ages`.)
- One build computes each heavy service list once per house (`datafile.BuildMemo`: `flips`,
  `cross_ah`, `vendor_flips_both`, `crafting`); `ctx.svc` is that wrapper, and each caller gets its own copy.
- `ctx.houses` can name an unverified Blizzard house (`ctx.data["markets"][kind].uv`); the framework's tab
  header already says so.

### Shipped sections
`auctions`, `crafting`, `deals` and `intel` feed their tabs. `demand` (`companion/ingame/demand.py`, v1) has no tab:
the app's demand jumps per house (`/api/signals/demand-jumps`), read by `D.demandJump` / `D.demandRows` (Data.lua)
for the tooltip's "Demand rising (est.)" line and `/gi demand`. Own sales estimates only: third-party figures
(TSM via Umbral Market) never go into the game file.

### Data shape conventions

- **Per house:** `{"houses": {kind: {"rows": [...], "total": N?}}}`. **One list for every house:**
  `{"rows": [...], "total": N?}`. Lua's `ns.tabs.rows(sec, kind?)` reads both shapes (default house:
  the one you stand at, else your faction's). Other keys are yours, e.g. `{"plan": {...}}`.
- **Every row:**
  - `id`: the stable recommendation id the dashboard uses for the same row, so "the same id shows
    the same numbers in both UIs" can be tested.
  - `item`: an item id (int) when the row is about one item. It drives the icon, item tooltip,
    quality colour and filter by name.
  - `n`: a display name (the client may not have the item cached).
- **Money** is copper (int). **Counts** are ints. **Times** are unix seconds (absolute) or minutes
  (`ag`, relative to the section's `t`).
- **Trust fields**, the same as on the core lists (`companion/trustexport.row_fields`; use
  `ctx.trust(row)` on any row carrying `conf`/`age`/`basis`/`flags`):
  - `cf`: confidence %.
  - `fl`: basis letter plus flag letters, e.g. `"Mt2"` is median, thin, 2 listings.
  - `ag`: minutes old when built.
  - `vd`: `"?"` caution, `"!"` don't, omitted when ok.
  - A row without `cf` has no badge.
- Keys must be Lua identifiers or ints (`datafile.to_lua`). Lists become Lua arrays (1-based).

## 2. The addon side: a tab file

```lua
-- addon/GoldIntel/TabDeals.lua
local _, ns = ...
local T = ns.tabs

T.register({
  key = "TabDeals", label = "Deals & flips", icon = "Interface\\Icons\\INV_Misc_Bag_10", order = 10,
  ext = "deals", versions = { 1 },          -- the section versions this file reads
  staleAfter = 6 * 3600,                    -- optional (default 12 h): when the stale banner shows
  build = function(pg, tab)                 -- once: put widgets in pg.body (pg.header is made for you)
    pg.list = T.table(pg.body, {
      sortId = "tab:TabDeals", sort = { key = "p", desc = true }, empty = "No deals at this house.",
      columns = { T.col.item("Item"), T.col.money("b", "Buy below"), T.col.money("p", "Profit"), T.col.trust() },
      tooltip = function(r, sec) return { { "Units", tostring(r.u or "?") } } end,
      actions = {
        { label = "Cart", kind = "cart", run = function(r) ns.cartAddLocal(r.item, r.u or 1, r.b) end },
        { label = "Search", kind = "ah", run = function(r) ns.ah.search(r.item, r.b) end,
          enabled = function() return ns.scan.ahOpen end },
      },
    })
    pg.list:SetPoint("TOPLEFT"); pg.list:SetPoint("BOTTOMRIGHT")
  end,
  refresh = function(pg, sec, tab)          -- on every window refresh, only when the section is usable
    local rows, total = T.rows(sec)
    pg.list:SetRows(rows, sec)              -- same table as last time: no re-sort (cheap)
    return #rows, total                     -- the header shows "top 50 of 312"
  end,
  -- action = function(pg, sec, tab) return label, enabled, run, label2, enabled2, run2, status end  (optional)
})
```

Use the keys `TabDeals`, `TabCraft`, `TabAuctions` and `TabIntel`. The core keys `Home`, `Buy`,
`Cart`, `Sell`, `Auctions`, `Snipe`, `Scan`, `Farm`, `Route` and `More` are taken, and reusing one is
an error. Suggested `order`: Deals & flips 10, Crafting & planner 20, My auctions & trackers 30, Item
intel 40.
Added tabs sit after the core pages and before Settings. The sidebar rows shrink (down to 22 px) so
14 pages fit.

**What the framework does for every tab** (`addon/GoldIntel/Tabs.lua`):

- **States.** Your `refresh` only runs when the section is usable. Otherwise the page shows a message
  and hides the body:
  - `nofile`: no data file yet.
  - `missing`: this app doesn't write the section yet.
  - `version`: `ext.v` or your section's `v` isn't in `versions`, with "update the addon" or
    "update the app" as fits.
  - `error`: the section has `err`.
- **Header.** "Data as of 14:05 · 23 min old · top 50 of 312". It turns amber after 1 h and adds the
  section's `warn`. After `staleAfter` the stale banner shows ("let the app update, then Save now")
  above the rows, which stay visible.
- **Action bar.** By default it shows Save now (the file only changes at /reload) with the age line.
  Give `action` for your own label and handler.
- **`ns.addNav` hardening.** `T.register` calls `ns.addNav` and sets `ns.homePages[key]`. A
  duplicate key (core or added), a malformed key or label, a non-number `order`, a second tab for
  the same section, or a tab added after the window was built is an `error()`. A tab whose `build`
  fails shows the error on its own page and in `/gi errors`; the window keeps working.

### Widgets

- **`T.table(parent, opts)`**: a virtual table that creates only the rows you can see.
  - Columns are `{ key, label, width (nil = the flexible one), align, text = fn(row, sec),
    value = fn(row) (sort key), color = fn(row), noSort, min, prio, keep, short = fn(row, sec), tip }`.
  - **Layout** (`T.layoutColumns(cols, width)`): every cell and its header label have the same left
    edge and width, so nothing overlaps at any window size. When the table is narrow, the columns
    with the lowest `prio` drop first (default `100 -` position; `keep` never drops; the flexible
    column never drops). Spare room goes to the flexible column up to 170 px, then to the fixed
    columns up to their `width`, then to the flexible one. `min` is how narrow a column may get
    before it drops (default: its `width`).
  - **Nothing wraps.** A value too wide for its cell first tries `short(row)` (money columns:
    `13.4g` instead of `13g 40s 23c`, `T.moneyShort`), else the client cuts it with "...". Either
    way, the whole value is in the row tooltip, as are the values of dropped columns.
  - **Row buttons** show only on the rows where they're enabled (no column of greyed-out buttons).
    Room is kept only for the buttons a visible row shows. With `oneAction = true` the actions share
    one slot and a row shows the first one enabled for it (My auctions: Cancel on the one row Cancel
    next would cancel, Check on the others).
  - It reflows on its own `OnSizeChanged`, throttled to one refresh per 0.05 s while a window is
    resized.
  - Click a header to sort; the first click on a column is descending. The sort is remembered per
    `sortId`, and blank values sort last.
  - Mouse-wheel scrolling with a thumb.
  - A filter box (`filter = false` hides it) that matches every cell's text and the item name, and
    shows "N of M".
  - Empty text: `opts.empty`, or "Nothing matches the filter.".
  - Row tooltip: the item tooltip, then the trust lines (Confidence badge, Caution flags, Verdict),
    then `opts.tooltip(row, sec)` lines (`"text"` or `{ left, right }`).
  - `tb:Snapshot()` returns what the table shows, for tests.
- **Ready-made columns:** `T.col.item(label, key)`, `T.col.money(key, label, width)`,
  `T.col.number(key, label, width)`, `T.col.trust(label, width)`.
- **Trust:**
  - `T.rowTrust(row, sec)` returns `{ conf, age, basis, flags, listings, vd }`. The age is
    `ag × 60 +` the section's age, never the file's.
  - `T.badge(row, sec)` renders it through the shared **`ns.trustBadge`** (Data.lua). That is the
    same badge as the tooltips, lists, Sniper and profession panel, e.g. "62% · median 35m",
    green/amber/red.
  - `T.trustLines(t)` returns the tooltip lines.
- **Other helpers:**
  - `T.section(name, versions)` returns `sec, state, message`.
  - `T.age(sec)` and `T.ageText(sec)` give the section's age and the header text.
  - `T.rows(sec, kind)`.
  - `T.header(parent)` makes a header for a second panel. A header or `T.fitLine(parent)` line that
    doesn't fit drops whole " · " parts from the end (never half a money value) and shows the whole
    line on hover.
  - `T.snapshot(key)` returns the whole page, for tests.

### Actions and the one-press rule

The user's rule, and the client's for some calls: every AH search, scan, buy, post and cancel, and
every mail send, happens on one press of a Gold Intel button, one request per press (`Press.lua`).
In a tab:

| `kind` | What it may do | How it runs |
|---|---|---|
| `"ah"` | **One** AH request: search, buy, post or cancel (e.g. `ns.ah.search`) | Its own button press (`ns.pressed`); a second request in the same press is refused |
| `"cart"` | Add to the in-game cart (`ns.cartAddLocal`) | Not a press: any AH request it tries is refused ("no press") |
| `"mark"` | Local state: hide, pin, mark done | Not a press |
| `"open"` | Open the item or the app (`ns.shell.showURL`, the tooltip) | Not a press |

- Every action has a kind; at most 2 per row.
- Row clicks (`opts.onClick`) are **never** presses. A row can select or open things, but it can't
  reach the AH.
- Prefer handing multi-step work to the existing one-press buttons (Buy, Post next, Cancel; the
  action bar) over building a new flow.
- Nothing polls: pages refresh through the window's debounced refresh (events, plus the 10 s
  fallback). Keep `refresh` cheap: pass the same rows table to `SetRows` and it doesn't re-sort.

## 3. Tests

- **Python** (`core/tests/test_<tab>_section.py`): build your section with a real `Services` (e.g.
  `test_cross_ah.build()`). Assert the shape, the trust fields, the cap and the budget. For parity,
  assert that the same `id` has the same numbers as the dashboard route's service call.
- **Lua** (`tools/addon_test/test_<tab>.lua`): set `T._data()` to a file with your section and test
  sorting, states and actions. To count AH requests, compare `MOCK.calls` before and after a
  button's `:Click()`. Examples: `test_tabs.lua`.
- **The extension harness** runs both ends in isolation: Python export, then a real
  `GoldIntelData.lua`, then the mock client renders your tab.

```python
import ingame_harness as H
from goldintel.companion.ingame import deals

p = H.write_file(tmp_path, [("deals", deals)], svc=svc)            # strict: contract errors raise
snap = H.render_tab(p, "TabDeals")                                   # your file is in the TOC already
assert snap["state"] == "ok" and snap["tables"][0]["rows"][0][0] == "Linen Cloth"
snap = H.render_tab(p, "TabDeals", ah_open=True, script='''return function(ns, snap)
  local line = ns.shell.page("TabDeals").tables[1].lines[1]
  local n = #MOCK.calls; line.buttons[2]:Click(); return { ah = #MOCK.calls - n } end''')
assert snap["script"]["ah"] == 1                                    # one press, one request
```

  - `write_file(..., full=True)` builds the whole real `datafile.build(svc)` with only your module.
  - `render_tab(..., now=...)` sets the clock (stale states). `extra=[...]` loads tab files that
    aren't in the TOC (the demo).
  - The snapshot holds `state`, `message`, `header`, `stale`, `bar`, `nav` and `errors` (the
    addon's logged errors), plus `tables` with each table's `header`, `rows` (cell texts after the
    default sort, with colour codes), `total`, `shown`, `actions` and `empty`.
- Run `python3 -m pytest -q core/tests` and `python3 tools/luarun.py`, the full suites, before
  handing over.

## 4. Docking and layout (GI-038)

The docked window must never cover the AH's controls:

1. It docks on the AH's right, else its left, at your window size.
2. Failing that, it docks scaled down to fit, but not below 0.75.
3. Failing that, it doesn't dock: it stays where you put it, compact for that AH visit, and `+`
   expands it.

It can be dragged while docked. That moves it for the visit only; your own position is kept.
Resizing it while docked changes the docked size (`dw`/`dh`), not your own. Your scale (Ctrl +
mouse wheel on the title bar, or Settings) is the upper bound: docking only scales it down to fit. The
post helper sits under the window when the window is docked on the right. The profession panel goes
to the left of the profession window when the right has no room.

All of this geometry is **UNVERIFIED** in the client: in-client check C-09, at UI scale 1 on 16:9
and 16:10. New tabs live inside the window, so they add no new overlap.

### Window size and scale (`Windows.lua`)

Every Gold Intel window has a resize grip in its bottom-right corner (right-click it to reset) and
scales with Ctrl + mouse wheel over its title bar or with Settings > Scale (pick the window first).
The scale is clamped to 0.6 to 1.5. Both are saved per window in
`GoldIntelDB.settings.windows = { v = 1, frames = { [frame name] = { w, h, scale, dw, dh } } }`.
After a resize or a scale change, a window is moved back on screen (`ns.keepOnScreen`, Bounds.lua)
unless a host places it (docked at the AH, the profession panel, the post helper). `/gi reset`
and Settings > Reset all put every window back to its default size and scale. The main window's
background is opaque by default; Settings > Background still makes it translucent.

## 5. The trading-desk look (overhaul slice 4)

The window and the dashboard are two views of the same instrument: the same palette, the same confidence words and
the same ranked board.

### Palette and meaning (`Style.lua` `ui.C`, mirrored from `web/app.css`)

`tools/ui_contrast.py` checks that every `ui.C` colour with a dashboard token equals it (17 colours, including
`intel` = `--intel`). Every colour in the addon comes from `ui.C` (`ui.hex`, `ui.textColor`, `ui.tint`) except the
game's own: item quality, coin (`D.COIN`) and recipe difficulty.

| Meaning | Colour | Where |
|---|---|---|
| Selection, key figure, best action | `gold` | the active tab / page marker, the primary button, "Best N" on the board |
| Profit / loss | `good` / `bad`, **always with a sign** (`ui.signed`, `ui.pnl`) | P&L cells, tooltips, summaries; a missing figure is "n/a", never 0 |
| Market intelligence | `intel` (cyan) | the board's strategy tags (Flip, Craft, N<>F, ...) |
| Caution, stale | `warn` (amber) | a stale chip (capped at amber), the amber left edge of a stale row, "outside your limits" |

### Confidence and age in the dashboard's words

- `ui.confLevel(conf, stale)`: **High** from 0.70, **Medium** from 0.40, else **Low**; no figure: "Unrated" (the app
  leaves `cf` out when it has no confidence; never a made-up 0%). The shared stale rule (the dashboard does the
  same): data past the 12 h a scan stays current **keeps its word**, gets a **"stale" marker with its age**, and its
  colour is **capped at amber**: High and Medium read amber, **Low stays red** (a stale Low never looks less alarming
  than a fresh one), Unrated reads amber.
- `ui.ageWords(s)`: "just now", "23 min ago", "5 h ago", "3 d old". `ui.confChip(conf, age, stale, short)`:
  "High · 23 min ago", "Medium · stale 3 d old"; short (narrow cells) the word alone, "High", "Med", "Low",
  "Unrated", in the capped colour (the row's amber left edge marks it stale). Pass `stale = nil` to decide by the age;
  `false` turns the age check off.
- The shared trust badge (`ns.trustBadge`) leads with the word: "High 80% · live 10m", "Medium 40% · stale · median
  13h"; stale live data says "last scan", never "live" ("High 90% · stale · last scan 3d", amber). Its colour follows
  the word (High green, Medium amber, Low red), at most amber for a careful verdict, stale data or a price that isn't
  live, and red for "don't", no price, or Low (stale or not).
- Staleness is computed at draw time, never cached: the data file keeps ageing while the game runs, so a row that
  was fresh at login reads stale once it passes 12 h, without a `/reload` (the Board view's memoised rows ask
  `ns.oppStale` through `staleOf`).
- In a `T.table` trust column that is too narrow, the cell shows the short chip; the whole badge is in the tooltip.

### Rows

- One row height: `ui.ROW_H` (24 px) for the Home board, the list pages (Buy, Cart, Sell, My auctions, Snipe), the
  profession panel and every `T.table` (a tab may still pass `rowH`).
- **Stale rows** keep their numbers but never look live: an amber 2 px left edge (`ui.list` rows with `stale`,
  `T.table` rows where `T.rowStale(row, sec)`: a row's own `staleOf`, else the app's `st = 1` or the row's age past
  12 h, read at draw time) and a chip that keeps its word with a "stale" marker, capped at amber.
  `tb:Snapshot().stale[i]` says which rows are marked.
- Money columns are right-aligned in fixed-width columns; a value too wide shows its short form ("13.4g") and the
  whole value is in the row tooltip.

### The board on Home and in Deals & flips > Board

`markets[kind].opp` (`companion/datafile.py opportunity_rows`) is the dashboard's Opportunities board for the house,
in its order (gold per day). Keys, all additive (the file's format number is unchanged; older addons ignore them):

| Key | Meaning |
|---|---|
| `ri` | the board's recommendation id, the dashboard's row id `"<kind>:<key>:<buy market>><sell market>"` (parity: `core/tests/test_ingame_board_parity.py`) |
| `ba` | the row's place in the Trading Desk's **Best actions now** (1..5: `services.opportunities.best_actions` with the saved preferences, as `GET /api/opportunities/best` with no query) |
| `nx` | the limits the row fails (the Desk's eligibility), one letter each: `f` stale prices, `c` confidence, `d` days, `g` capital, `s` trade share, `b`/`o` where you buy / sell, `r` recipe, `l` level, `k` risk-adjusted, `p` profit |
| `rk` | the board rank of a best action that is below the first 30 rows (it is appended so every best action is in the file) |

Byte cost: about 65 bytes a row for `ri` (market ids are long), under 10 for `ba` / `nx` / `rk`: about 2 KB per
house for 30 rows, about 6 KB for three houses (the core file, not a section budget). The marks cost one more
`crafting(m)` per house per full build (the layer's own board); a failure leaves the board without them.

Why marks on the board, not a separate "Best actions" list: every best action is a board row (the same id), so a
separate list would repeat the rows. The board shows each row once with "Best N" (gold) and, for a row outside your
limits, "· outside your limits" (amber) with the reasons in its tooltip, the dashboard's wording.

Home lists the rows you can start at this house (bought here or from a vendor) first, then the rest, so it is not
in board order: its title says "start here first · board rank shown" and every row keeps its board rank number.

Per row (Home): rank, "Best N", strategy tag, item, then the columns Buy <=, **Expected** (estimate, signed),
**Worst** likely (signed), Per day (signed), Days and Conf (the chip). A click shows the trade in the detail panel
and, for a trade you can start at this house with a price limit, searches it (one press, one request). The Deals &
flips tab's **Board** view is the same rows in a sortable table, with Cart (not a press) and Search (one press, one
request, only at the house it is bought at).

### In-client checklist (C-S4)

Nothing below can be checked outside the game client. At UI scale 1, the window at its default size, then at its
minimum width (600):

1. **Home**: the board's title reads "BEST TRADES HERE · start here first · board rank shown · estimates". Rows you
   can start here come first, so the ranks need not be in order; each row starts with its dim board rank number; the top Desk actions show "Best 1", "Best 2" in gold and a 2 px gold left edge. The strategy
   tag (Craft, Flip, ...) is cyan. Compare three rows with the dashboard's Trading Desk: same rank, same Expected,
   Worst and Per day figures (the tooltip's "App id" is the dashboard's row id).
2. **Signs**: Expected, Worst and Per day carry "+" or "-" and green / red; a Worst below 0 also says "risky".
3. **Conf column**: "High" / "Med" / "Low" / "Unrated"; once the data passes 12 h (an old data file, or leave the
   game running past it: no `/reload` needed) each row keeps its word in amber (Low stays red) with an amber left
   edge, and its tooltip says "Medium 40% · stale 3 d old".
4. **Outside your limits**: with Settings at the dashboard (e.g. a minimum confidence above a row's), the row says
   "· outside your limits" in amber; hover: the reasons.
5. **Deals & flips > Board**: five view tabs fit beside the house chip at the minimum width; the Board view lists the
   same rows (# column, Strategy, Expected, Worst, Per day, Days, Conf); Search at the AH sends one search per press;
   Cart adds the line for the house it is bought at.
6. **Row height**: Home, Buy, Cart, Sell, My auctions, Snipe and the added tabs have the same row height (24 px);
   icons are not clipped; money stays right-aligned and short values ("13.4g") show the full value on hover.
7. **Trust badges** (item tooltips, Deals, Crafting, Intel): "High 80% · live 10m" style, and an old price reads
   "High 90% · stale · last scan 3d" or "Medium 40% · stale · median 13h", never green.
8. **One press**: no button or row started an AH request on its own (no timers); Search / Buy / Post / Cancel each
   send one request per press as before.

## Farming HUD and the Farm tab (SPEC-3)

`FarmHUD.lua` adds a small movable window (Start / Pause / End) with live gold per hour; `/gi hud` pins or hides it,
and it shows by itself while a session runs. Its position is kept per character (`GoldIntelCharDB.farmHud.pos`).
The figures come from one function, `ns.farmFigures(session)` (`Farming.lua`), formatted by `ns.farmText`. The HUD,
the Farm tab and the End summary (`ns.farmSummary`) use them, so they never disagree. The tab is not a Python
section: nothing in the app feeds it.

- **Active time.** A session counts only time it is running: `activeSec` (counted so far), `runT` (when the current
  stretch began), `pausedAt`, `pauseWhy` (`manual` | `afk`). Pause, AFK and `PLAYER_LOGOUT` (logout, exit, `/reload`)
  fold the stretch and stop the clock. A manual pause is not undone when AFK clears. AFK uses `PLAYER_FLAGS_CHANGED`
  and `UnitIsAFK("player")`, guarded; if either is missing, Pause is manual only (unverified in Forever 1.60.1).
  Sessions saved before this have no `activeSec` and fall back to `endT - startT`. The new fields are additive: the
  app's importer reads `id, char, startT, endT, startMoney, endMoney, zone, items, lootCopper, otherCopper` only.
- **Rates.** Integer copper, floored; none under 300 s of active time ("–", "needs 5 min of active time").
  Coin/h = `lootCopper` (observed); `otherCopper` is in no rate. Loot value per item is the better of the AH price
  after the cut (current, non-median, non-stale only) and the vendor price; an item with neither is unpriced:
  named and counted, never valued at 0. Loot and Total/h are estimates (if all loot sells), a lower bound while any
  item is unpriced; "vendor prices only" when no AH price was used.
- **Prompt.** Three loot windows from mobs or nodes (not your own items, not while a vendor, mail, AH, trade or bank
  window is open) within 120 s, with no session running, make the HUD offer "Start a farming session?". "Not now"
  keeps it quiet for 10 minutes. Option `farmAutoStart` (default off) starts the session by itself instead.
- **Rules.** The HUD never calls the AH; its only timer is a 1 s display refresh of already-held numbers.

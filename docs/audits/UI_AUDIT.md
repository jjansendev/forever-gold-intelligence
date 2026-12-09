# UI audit: dashboard and in-game addon

Date: 2026-12-09. Audited commit: `3870a5f` (version 0.19.0), exported with `git archive` to `/tmp/uiaudit/src`.
Audit only: no code, CSS, HTML or addon file was changed.

Companion documents: [UI_DESIGN_SYSTEM.md](UI_DESIGN_SYSTEM.md) (one proposed token set and rules) and
[UI_REDESIGN_ROADMAP.md](UI_REDESIGN_ROADMAP.md) (ranked views, stages, decisions).

## How this was checked

| Check | Method | Actually run? |
|---|---|---|
| Every route loads, trust badges, shell checks | `tools/ui_smoke.js` against the export on port 8811, sample database copy `/tmp/uiaudit/ui.db` | Yes. All 36 routes "ok", all 12 shell checks "ok", console errors: none |
| Page overflow, wide elements, inner scrollers, small targets | `/tmp/uiaudit/scripts/responsive.js` (Playwright, Chromium) at 1440, 1024, 768 and 390 px on 34 routes | Yes |
| Contrast of rendered text | `/tmp/uiaudit/scripts/a11y.js`: every visible text node on 34 routes at 1440 px, colour composited with ancestor opacity and background alpha, WCAG 2 ratio | Yes |
| Contrast of tokens | `/tmp/uiaudit/scripts/contrast.py`: WCAG ratio of each text token on each surface token, from the values in `web/app.css` | Yes |
| Tab order, focus ring, focus after navigation, skip link | `a11y.js`: 45 Tab presses on the Trading Desk | Yes |
| Sticky table headers, tabular numerals, labels, `th` scope, `aria-sort` | `a11y.js` (computed styles and attributes) | Yes |
| Reduced motion | CSS read plus a Playwright context with `reducedMotion: 'reduce'` | Yes |
| Screenshots looked at | Desk, Scanner + side panel, item page, Flips, Crafting, Farming, Ledger, Posting, Settings (1440); Desk (768, 390); Crafting (390) | Yes (files in `/tmp/uiaudit/shots` and `/tmp/uiaudit/shots2`) |
| In-game addon UI | Code reading only (`addon/GoldIntel/Style.lua`, `Shell.lua`, `UI.lua`, `Tabs*.lua`) | **Not run.** The game client cannot run here; nothing about the addon below was seen rendered |
| Screen reader, Firefox, Safari, real phone, light mode | Not run | No (the app has no light mode) |

Limits of the evidence: the sample database is small and synthetic (9 items, 2 characters, a 43-hour-old scan), so
most recommendation tables hold 0 to 9 rows and several pages show their empty state (My Auctions, Flips, Vendor,
Disenchanting, Shopping list). Long-table behaviour was seen only on Content Events (64 rows). Findings about dense
tables on a real database are inferences from the layout, and are marked as such.

Skills: the `frontend-design` and `ui-design-review:ui-review` skills were loaded and their criteria applied. The
third-party tools the user mentioned (UI UX Pro Max, Impeccable, Playwright MCP, Vercel web-design-guidelines) are not
installed here and nothing was installed; the criteria in `.claude/agents/design-director.md` and
`.claude/agents/ui-reviewer.md` were applied instead, with plain Playwright scripts.

---

# Phase 1: repository audit

## Application architecture

| Layer | Where | Notes |
|---|---|---|
| Server | `core/goldintel/` (Python standard library, SQLite) | `python -m goldintel.cli --db <db> serve` serves the API and the static dashboard; local sign-in by one-time link (`api/localauth.py`) |
| Dashboard | `web/index.html` (40 lines), `web/app.js` (7,040 lines), `web/app.css` (580 lines) | One page, hash routes, no build step, no framework, no chart library, no web fonts, no external assets |
| In-game addon | `addon/GoldIntel/*.lua` (Lua 5.1); UI in `Style.lua` (877 lines, widget kit), `Shell.lua` (1,500), `UI.lua` (524), `Tabs.lua` (868) | Own palette table `ui.C` in `Style.lua` that mirrors the dashboard tokens value for value |
| UI checks | `tools/ui_smoke.js` (Playwright), `tools/web_test/*.js` (DOM unit tests: `test_app.js`, `test_desk.js`, `test_events.js`, …), `tools/cart_ui_check.js` | No contrast or overflow check exists in the repository |

## Frontend approach

Plain JavaScript. One helper `h(tag, attrs, ...kids)` (`app.js:6`) builds DOM nodes; pages are functions registered with
`route(name, title, fn)` (`app.js:1195`, 34 registrations). `render()` (`app.js:1794`) resolves the hash, paints the
sidebar state, the page title and tabs, and replaces `#view`. Data comes from `api()` (`app.js:226`) with a client
cache. State lives in a `state` object and `localStorage` (`store`).

## Styling system

One stylesheet in ten numbered sections (tokens, base, shell, components, charts, page pieces, overlays, utilities,
responsive, motion). Class-based; no CSS-in-JS. `app.js` contains **0** `style:` attributes and **0** colour literals;
the only `.style.` writes are 7 position updates (chart tooltip `app.js:622-623, 757-758`, item tooltip
`app.js:1142-1143`) and one show/hide toggle (`app.js:6423`).

## Dashboard entry points

`web/index.html` holds the fixed shell: sample-data banner, sidebar `#nav` (brand, `#nav-list`, `#nav-foot`,
collapse button), top bar (Menu button, item finder, house selector, freshness pill, Alerts and Settings icons),
`#desk-strip`, page head (`#page-title`, `#page-tabs`) and `#view`. `boot()` (`app.js:1421`) fills the rest.

## Navigation system

`NAV` (`app.js:1202-1228`) is the single source for the sidebar, page tabs and old addresses: 7 sections, 18 entries,
34 routes.

| Section | Entry | Routes (tabs) |
|---|---|---|
| Desk | Trading Desk | `desk` (`overview` and `opportunities` redirect here through `ROUTE_ALIAS`) |
| Desk | Alerts | `alerts` |
| Market | Market Scanner | `auction`, plus `item/<key>` |
| Market | Market Trends | `intel` (Trends), `scorecard` (Signals) |
| Market | Shared Sales | `sharedsales` |
| Trade | Flips | `flips` (Same house), `cross` (Neutral ⇄ Faction), `vendorflips` (Vendor), `swing` (Swing) |
| Trade | Cart | `cart` |
| Trade | Posting & Sniper | `posting` |
| Trade | Content Events | `events` |
| Craft & farm | Crafting | `crafting` (Profits), `planner`, `shuffles`, `disenchant`, `shopping` |
| Craft & farm | Farming | `farming` (Rankings), `routes` |
| Portfolio | Gold & P&L | `ledger`, `portfolio` |
| Portfolio | Holdings | `myitems` (Items), `stockhealth` (Inventory health), `upgrades` |
| Portfolio | My Auctions | `myauctions` |
| Portfolio | Track Record | `tracker` (Flips), `crafttracker` (Crafts), `detracker` (Disenchants) |
| Portfolio | Characters | `characters` |
| Assistant | AI Advisor | `advisor`, `guides` (Gold guides) |
| System | Settings | `settings` |

There is no "Capital" route. Capital allocation and the gold-per-day ranking are cards at the bottom of Flips
(`capitalRankCard`, `saveCapital`, `app.js:3446-3465`) and a section of Crafting (`craftCapitalSection`, `app.js:6299`).

## Reusable components

Call counts are from `grep` on `web/app.js` (call sites, excluding the definition).

| Component | Function (`web/app.js`) | Call sites | Where used |
|---|---|---|---|
| Element builder | `h()` :6 | everywhere | all pages |
| Money | `money()` :33 | 352 | all pages |
| Table (sort, column picker, CSV, pager, trust column, sticky last column) | `table()` :335 | 112 | almost every page |
| Card (older) | `card()` :831 | **197** | every page except the Desk and Scanner |
| Panel (0.18.0) | `panel()` :895 | **10** | Trading Desk, Market Scanner only |
| Metric tile | `metric()` :921 | 5 | Trading Desk |
| Stat strip | `statStrip()` :930 | 3 | Scanner side panel, Settings database health |
| Signed profit/loss | `pnl()` :933 | 8 | Desk, a few tables |
| Depth ladder | `ladderView()` :1998 | 3 | side panel, item page |
| Tabs | `tabBar()` :876 | 2 | page tabs, Desk "Market activity"; other pages build `.tabs` by hand |
| Icon | `icon()` :864 | 8 | sidebar, top bar, side panel |
| Line chart | `lineChart()` :528 | 4 | `priceHistoryChart()`, Ledger (2), Portfolio |
| Candle chart | `candleChart()` :692 | 2 | `hourlyCandleBody()` (item page, side panel) |
| Horizontal bars | `hbarChart()` :814 | 3 | Ledger categories, strategy profit |
| Weekday / hour strips | `weekdayStrip()` :3109, `hourStrip()` :3131 | 2 / 4 | item page, Posting, Trends |
| Route map | `routeMapSvg()` :4668 | 2 | Farming routes |
| Trust badge | `trustBadge()` :157, `trustCol()` :190 | 14 + tables | every recommendation |
| Estimate / actual tags | `estTag()` :208, `actTag()` :209 | 34 / 18 | figures |
| Info dot | `info()` :84 | 139 | card titles, column tips |
| States | `loading()` :832 (67), `errorBox()` :833 (56), `emptyState()` :938 (**1**), `staleState()` :939 (**0**), `noData()` :920 (8) | | hand-built `class: "empty"` (27) and `"card empty"` (18) are used instead of `emptyState` |
| Filter bar | `filterBar()` :940, `field()` :941 | **2** / 7 | Desk, Scanner; other pages use `class: "toolbar"` (25 places) |
| Dialogs | `modal()` :947, `confirmBox()` :967 (13), `askBox()` :970 (6) | | no browser `alert/confirm/prompt` |
| Item picker / tooltip | `itemPicker()` :983, `ItemTip` :1042 | 5 | finder, forms |
| Toast | `toast()` :1490 | 85 | everywhere |
| Lazy card | `lazyCard()` :3219 | 5 | Trends, item page |

## Major views

Trading Desk; Market Scanner with item side panel; item page (19 cards); Market Trends and Signals; Flips (four
tabs); Cart; Posting & Sniper; Content Events; Crafting (five tabs); Farming (two tabs); Gold & P&L (Ledger,
Portfolio); Holdings (three tabs); My Auctions; Track Record (three tabs); Characters; AI Advisor and Gold guides;
Alerts; Shared Sales; Settings (25 cards).

## Charting

All charts are SVG built with `document.createElementNS` (`app.js:539, 699, 866, 4670`), styled by classes in
`app.css` section 5.

| Chart | Function | Features |
|---|---|---|
| Line chart with optional volume bars, min–max whiskers, forecast band, crosshair and tooltip, range buttons | `lineChart()` :528 (helpers `lineSegments` :500, `chartWindow` :513) | gaps are drawn as gaps, not joined |
| Hourly candles with volume, last-value line, 1h/4h/1d and 24h–30d buttons | `hourlyCandles()` :671, `candleChart()` :692, `hourlyCandleBody()` :802 | hollow = rose, filled = fell, dash = unchanged (shape as well as colour) |
| Price history wrapper | `priceHistoryChart()` :2033 | |
| Horizontal bars with a zero line | `hbarChart()` :814 | |
| Weekday and hour-of-day bars (HTML, not SVG) | `weekdayStrip()` :3109, `hourStrip()` :3131 | |
| Depth ladder (HTML rows with proportional bars) | `depthLadder()` :1975, `ladderView()` :1998 | |
| Farming route map | `routeMapSvg()` :4668 | |

## Existing responsive behaviour

| Breakpoint (`web/app.css`) | Behaviour |
|---|---|
| `max-width: 1280px` (:514) | Desk and Scanner side column 360/380 → 320 px |
| `max-width: 1100px` (:518) | Sidebar becomes an icon rail; `.g4` → 2 columns, `.g3` → 1; Desk, Scanner, guides stack; side panel becomes a fixed drawer |
| `max-width: 760px` (:533) | Sidebar becomes an off-canvas drawer behind "Menu"; top bar wraps and is no longer sticky; `.g2/.g4` → 1 column; metric row → 2 columns |
| `prefers-reduced-motion: reduce` (:562) | all transitions off; side-panel slide and live-pill pulse off; update wheel still |

Nothing exists between 761 and 1100 px for the top bar, which is the cause of finding H1.

## Existing design tokens (`web/app.css` `:root`, lines 7-31 and 537)

| Token | Value | Use |
|---|---|---|
| `--bg` | `#0B0E13` | page |
| `--bg-2` | `#11161E` | sidebar, top bar, inputs |
| `--panel` | `#171D27` | cards, tables |
| `--raised` | `#1D2531` | buttons, popovers, modal |
| `--raised-2` | `#253040` | button hover |
| `--border` | `#2A3442` | all separators |
| `--border-2` | `#3A475A` | hover border, scrollbar |
| `--text` | `#E8EDF4` | primary text |
| `--text-2` | `#9AA7B7` | labels, secondary text |
| `--text-3` | `#657386` | placeholders only |
| `--gold` | `#D6AA55` | brand, selection, primary button, key figure |
| `--up` | `#35C98B` | profit, rising |
| `--down` | `#F06464` | loss, falling, errors |
| `--warn` | `#E8B75A` | caution, stale |
| `--info` | `#69A9E8` | links, focus ring, estimates |
| `--gold-soft` / `--gold-line` | `rgba(214,170,85,.14)` / `.45` | fills / borders |
| `--up-soft` / `--up-line` | `rgba(53,201,139,.13)` / `.4` | |
| `--down-soft` / `--down-line` | `rgba(240,100,100,.13)` / `.42` | |
| `--warn-soft` / `--warn-line` | `rgba(232,183,90,.13)` / `.4` | |
| `--info-soft` / `--info-line` | `rgba(105,169,232,.13)` / `.4` | |
| `--hover` | `rgba(232,237,244,.045)` | row and link hover |
| `--scrim` | `rgba(4,6,9,.62)` | modal backdrop, drawer shadow |
| `--silver`, `--copper` | `#C3CAD5`, `#D2935C` | coin parts of a money value |
| `--violet`, `--teal`, `--orange` | `#B79AF2`, `#5FC4CE`, `#EE9A5B` | chart series, hour bars |
| `--c1` … `--c6` | gold, info, up, violet, down, teal | chart series order |
| `--q0` … `--q5` | `#9d9d9d`, `#ffffff`, `#1eff00`, `#0070dd`, `#a335ee`, `#ff8000` | item quality (the game's colours) |
| `--fs-11/12/13/15/18/22` | 11, 12, 13, 15, 18, 22 px | type scale |
| `--sp-4/8/12/16/24` | 4, 8, 12, 16, 24 px | spacing scale |
| `--r-6`, `--r-8` | 6, 8 px | radius |
| `--t` | 120 ms | transition |
| `--nav-w`, `--nav-w-min`, `--top-h` | 208, 52, 44 px | shell |
| `--panel2`, `--line`, `--muted`, `--gold-dim` | aliases of `--raised`, `--border`, `--text-2`, `--gold-line` | "names the older rules use" |
| `--skill-orange/yellow/green/grey` (second `:root`, line 537) | `#ff8040`, `#ffd100`, `#40c040`, `#9d9d9d` | recipe difficulty (the game's colours) |

## Current inconsistencies (with evidence)

The 0.18.0 work left the stylesheet clean: colours are tokens almost everywhere. What remains:

| # | Inconsistency | Evidence |
|---|---|---|
| I1 | Colour literals outside the token block: **8** | 4 `rgba()`: `app.css:27` (`button.primary:hover`, `.24`), `:33` (`::selection`, `.3`), `:184` (`.pill-button:hover`, `.26`), `:539` (`.pill[data-skill=orange]`); 4 hex in a second `:root` at `:537`. `app.js`: 0 |
| I2 | Two container components for the same job | `card()` 197 call sites vs `panel()` 10. Rendered: Desk 6 `.panel`; every other page 0 `.panel` and up to 25 `.card` |
| I3 | Two filter rows | `filterBar()` 2 call sites (label left of control, one boxed row) vs `class: "toolbar"` 25 (label above control, unboxed). Compare `shot_auction.png` with `shot_crafting.png`, `shot_flips.png` |
| I4 | State components not used | `emptyState()` 1 call, `staleState()` 0; 27 hand-built `class: "empty"` and 18 `"card empty"`. Empty text is sometimes inside a card (Ledger "Auction sales"), sometimes bare on the page (Flips "No opportunities…", `shot_flips.png`) |
| I5 | Three tab constructions | `tabBar()` (2 calls); hand-built `.tabs` with buttons (Crafting and Farming sub-tabs); `.seg` buttons. Crafting shows two tab rows of the same style on one page (`shot_crafting.png`): page tabs, then "Immediate profit / Bulk / …" |
| I6 | Type sizes off the scale | 13 rules use `10.5px`, 3 use `10px`, plus one each of 14 and 16 px, none of which are `--fs-*` tokens (`grep -o "font-size: [0-9.]*px" web/app.css`) |
| I7 | Spacing off the scale | `gap` values in use: 1, 2, 3, 4, 6, 8, 10, 12, 14, 18, 24, 28 px against a 4/8/12/16/24 scale; 51 distinct `padding` declarations |
| I8 | Radius off the scale | 1, 2, 3 and 4 px radii (13 rules) beside `--r-6`/`--r-8` |
| I9 | Four primary-looking button styles | `button.primary` (40 uses), `.pill-button` (2), `.chip.primary`, `a.btn` (3); `button.danger` is defined and used 0 times, while destructive actions go through `confirmBox` with a default-styled button |
| I10 | Legacy alias tokens kept | `--panel2`, `--line`, `--muted`, `--gold-dim` |
| I11 | Alignment of control rows | Checkboxes in `.toolbar` sit above their label and off the baseline of neighbouring inputs (`shot_crafting.png` "Use what I have", `shot_flips.png` "Short history") |
| I12 | Utility classes that are inline styles by another name | section 8: `.w-56` … `.w-340`, `.mt-6`, `.gap-14`, `.m-h4b` (about 70 one-off utilities) |
| I13 | Addon and web palettes are two hand-kept copies | `Style.lua` `C = { bg = rgb("0B0E13"), … }` equals the web values today; nothing checks that they stay equal |

---

# Phase 2: UI/UX audit as a trading terminal

One line each, per the review method. **Purpose:** tell a player which trade to make now, with its evidence and risk.
**User:** a gold-maker with the game open beside the dashboard, usually on a desktop screen. **Must be able to:** find
the best action, check its price evidence, and send it to the cart or act on their auctions.

## What already works (keep)

- A real shell: one navigation list, an account strip on every page, a finder with a `/` shortcut, visible focus
  rings (2 px, 6.8:1 or better) on every Tab stop tested.
- Honest data presentation: `no data` instead of zero, ESTIMATE / ACTUAL tags, a trust badge on every recommendation
  row (smoke test: 0 rows without one), stale rows de-emphasised and never labelled live.
- Direction is never colour alone: ▲/▼ glyphs, signs, hollow vs filled candles, differently shaped status dots.
- Tabular numerals on every numeric cell tested (0 of 1,300+ numeric elements without `tabular-nums`); money cells
  right-aligned (0 left-aligned); every `th` has `scope`.
- No web fonts, no external assets, no gradients, no glass effects, no decorative motion.

## Weakest views, ranked

| Rank | View | Evidence | Why it is weak |
|---|---|---|---|
| 1 | Item page (`item/<key>`) | `full_w1440_item_9000001.png`: 3,577 px tall at 1440, 19 cards, 37 notes, 17 info dots | The page a trader opens most to decide has no hierarchy: the same card weight for "Buying it costs" and "Individual observations". Depth and cost-by-quantity start about 1,700 px down. Four top tiles repeat one number in three framings. No verdict block (buy / wait / avoid with the reason) above the fold |
| 2 | Posting & Sniper | `w1440_posting.png`: 127 controls, 10 toolbars; 3,219 px at 390 | A wall of identical unlabeled-looking rows ("same, same, same") for every item type. It is a settings matrix presented as a trade page, and it does not show what to post or cancel now |
| 3 | Settings | `full_w1440_settings.png`: 4,793 px, 25 cards, 64 notes, 16 controls without a programmatic label | No grouping or in-page navigation; data sources, keys, backups, AI, notifications and calibration are one scroll. Paragraph-length help text in every card |
| 4 | Crafting → Profits | `w1440_crafting.png` | The profession summary (10 rows, mostly zeros and "missing prices") pushes the profit table below the fold at 900 px; two tab rows; 9 filter controls wrapping to two lines; 15 columns need horizontal scroll at every width |
| 5 | Flips (and its capital cards) | `w1440_flips.png` | With no qualifying flips the page is an explanation, an unboxed empty line, then two capital forms that are unrelated to the empty state. Capital allocation is hidden at the bottom of one tab |
| 6 | Farming → Rankings | `w1440_farming.png` | The trust badge takes about 420 px per row (four chips with the same text on every row), pushing figures out of view; the column "Type" shows raw keys (`metal_stone`); 16 and 14 columns scroll horizontally at 1440 |
| 7 | Gold & P&L → Ledger | `w1440_ledger.png` | Four KPI cards use the old `card` + `.kpi` pattern while the Desk uses `metric()`; "0c" is shown in gold as a headline; charts with one data point draw as a single dot with no "not enough history" state |
| 8 | Trading Desk | `full_w1440_desk.png` | Strong overall. Weak points: the account strip and the four tiles under it repeat Total gold / Net worth; a 5-line explanatory paragraph under the table; 5 of 7 rows offer "Open", not "+ Cart"; the Days and Spend columns are clipped behind the sticky action column at 1440 |
| 9 | Market Scanner side panel | `w1440_scanner_side.png` | Two charts come before the price, depth ladder and buy plan, so the buy decision is below the fold at 900 px; "Conf." shows a bare 0.03 in a red pill |

Not ranked for lack of data in the sample (empty state only): My Auctions, Vendor flips, Disenchanting, Shopping list.

## Inconsistent layouts

- Desk and Scanner use `panel` + `filterBar` + `metric`; the other 30 routes use `card` + `toolbar` + `.kpi` (I2, I3).
- Page intro text: Posting and Farming open with a paragraph above the content; other pages put help in info dots.
- KPI rows: `metric-row` on the Desk, `grid g4` of cards on Ledger, My Auctions and Portfolio, `stat-strip` in Settings.
- Tables: some sit inside a card with a title, others (Crafting profits, Shuffles, Alerts) sit bare on the page with no heading (`heads: "H1"` only on Shuffles, Alerts, My Auctions, Disenchanting, Advisor).

## Poor data presentation

- **Trust badge width.** Up to five chips per row, identical on every row of a table (Farming: "Low · age unknown ·
  your recorded sessions · estimate · provisional history"). It crowds out the figures it qualifies.
- **Confidence shown three ways:** a word (Low/Medium/High) in the trust badge, a bare decimal in a pill on the
  Scanner (`0.03`), and a percentage filter on the Desk ("40%+").
- **Raw identifiers:** `metal_stone`, `cloth` (Farming "Type"), `blizzard_api` (item page observations),
  `source_disagreement` (Settings data quality).
- **Clipped columns behind the sticky action column** on the Desk at 1440 ("SP…" header, values cut).
- **One-point charts** (Ledger income and balance) render a dot and full axes.
- **Hourly candles with sparse data** render mostly as flat dashes with one tall candle at the right edge
  (`w1440_scanner_side.png`); correct, but with no note in the chart that most hours had no change.
- **Headline zero in gold** on Ledger "Last 24 h: 0c". Gold is reserved for the key figure; zero is not one.
- **Chart semantic colours are not yet the pack's:** the market-value line is gold (`--c1`), and market intelligence
  has no colour of its own (see the design-system document).

## Visual clutter

- 139 info dots and long always-visible notes: 64 `.note/.sub` blocks on Settings, 37 on the item page, 29 on Events.
- The Desk's 5-line method paragraph under "Best opportunities"; Flips' footnote and skipped-items explanation.
- Uppercase, letter-spaced labels at 10.5 px on 14 rules (panel heads, table heads, strip labels, metric labels,
  ladder heads, plan kinds). Fine for table heads; too many when a page has 19 card heads.
- The permanent "Sample data" banner is correct and should stay; it costs 27 px.

## Information hierarchy problems

- The Desk has two "top rows" (strip, then tiles) before the first recommendation.
- The item page gives no answer before the evidence.
- Crafting puts coverage statistics above profits.
- Sidebar at 1440 × 900: the "System / Settings" entry is cut off under the footer and needs a scroll inside the
  sidebar (`w1440_crafting.png`, bottom-left). The top-bar gear covers it, but the list looks truncated.

## Inconsistent styling

See I1 to I12. The visible ones: two container styles, two filter-row styles, three KPI styles, four button looks,
off-scale type sizes.

## UX friction: three core workflows

Counted on the running app from the landing page (Trading Desk).

| Workflow | Path | Clicks | Friction |
|---|---|---|---|
| Find the best trade now and put it in the cart | Desk → "+ Cart" on a Flip or Neutral ⇄ Faction row | **1** | Good |
| Same, when the best row is a Craft or Shuffle (5 of the 7 rows in the sample) | Desk → "Open" → land on Crafting Profits or Shuffles → find the same recipe again in that table → "+ Cart" | **2 clicks plus a search** | The row's identity is not carried to the opened page (no highlight or scroll to it). The top-ranked action cannot be carted where it is shown |
| Check an item's price history and depth | `/` → type name → Enter → item page | **0 clicks**, 1 scroll of about 1,700 px to depth | History is above the fold; depth is not |
| Same, from the Scanner | Market Scanner → row → side panel | **2 clicks**, then scroll the panel past two charts to the ladder | Depth and buy plan below the fold at 900 px |
| See what to post or cancel | My Auctions → "Undercut only" filter | **2 clicks** | Gives undercut auctions only. There is no "post next / cancel next" list in the dashboard; that list exists only in the addon's Sell tab. "Posting & Sniper" is rules, not a to-do list, although its name suggests one |

## Accessibility problems (measured)

Token contrast on surfaces (WCAG 2 ratio; AA needs 4.5 for normal text, 3 for large text and UI parts):

| Token | on `--bg` | on `--bg-2` | on `--panel` | on `--raised` | on `--raised-2` | Verdict |
|---|---|---|---|---|---|---|
| `--text` | 16.43 | 15.42 | 14.38 | 13.11 | 11.33 | pass |
| `--text-2` | 7.90 | 7.42 | 6.92 | 6.31 | 5.45 | pass |
| `--text-3` | 4.00 | 3.76 | 3.50 | 3.20 | 2.76 | **fails everywhere**; used for placeholders on `--bg-2` (3.76) |
| `--gold` | 8.97 | 8.42 | 7.85 | 7.16 | 6.18 | pass |
| `--up` | 9.09 | 8.54 | 7.96 | 7.26 | 6.27 | pass |
| `--down` | 6.18 | 5.80 | 5.41 | 4.93 | **4.26** | fails on button hover |
| `--warn` | 10.45 | 9.81 | 9.14 | 8.34 | 7.21 | pass |
| `--info` | 7.77 | 7.29 | 6.80 | 6.20 | 5.36 | pass |
| `--copper` | 7.43 | 6.97 | 6.50 | 5.93 | 5.12 | pass |
| `--q3` (rare, blue) | 4.01 | 3.77 | **3.51** | 3.20 | 2.77 | **fails** (item names) |
| `--q4` (epic, purple) | 3.96 | 3.72 | **3.46** | 3.16 | 2.73 | **fails** (item names) |
| `--q0`, `--q1`, `--q2`, `--q5`, skill colours | 6.2 to 16.9 on `--panel` | | | | | pass |

Text on its own tint: `--down` on `--down-soft` is 4.59 over `--panel` and **4.18 over `--raised`**; the others are 4.93 or better.

Rendered-text scan (all 34 routes, 1440 px): every failure found comes from **opacity**, plus the `--q3` item name.

| Ratio | Count | Element | Cause |
|---|---|---|---|
| 2.65 | 4 | `button.chip.on:disabled` ("Disenchant 0") | `button:disabled { opacity: .5 }` |
| 2.79 to 3.04 | 66 | trust badge chips in stale rows (`.t-flag-stale`, `.t-age`, `.t-conf`) and `.pill.st.bad` | `tr.t-deemph td { opacity: .66 }` on `--down` text at 10.5 to 11 px |
| 3.04 to 3.78 | about 60 | `.chg.down`, `.money .c`, `.sub`, `.muted`, `.pill`, `.sig.WATCH` in stale rows | same rule |
| 3.53 | 4 | `button.primary` "+ Cart" in a stale row | same rule: the action button is dimmed too |
| 3.51 | 1 | `span.q3` "Sample Sword" | game colour on `--panel` |

So the stale-row treatment makes the staleness warning itself the least readable text on the page (2.79:1 at 10.5 px).

Keyboard and semantics:

| Finding | Measurement |
|---|---|
| Focus ring | Visible on all 45 Tab stops tested: `2px solid rgb(105,169,232)` |
| Tab stops before page content | **24** (19 sidebar links, collapse, finder, house, 2 icons), then 6 strip cells and 5 info dots before the first control. No skip link |
| Focus after navigation | Stays on `BODY` when the route changes by address; moves to `#page-title` only when focus was in the sidebar or top bar (`app.js:1817`) |
| Sortable headers | Focusable (`tabindex`), but `aria-sort` is present only on the sorted column in 9 of 22 pages with tables; never `aria-sort="none"`, which is acceptable |
| Controls without a programmatic label | 32 in `#view`: Settings 16, Planner 5, Shared Sales 3, Guides 3, Routes 2 (bare checkboxes), Posting 1, Disenchant tracker 1, Advisor 1. 25 of them rely on a placeholder only |
| Tables without a caption or label | all 43 tables found (0 `caption`/`aria-label`) |
| Side panel | `aria-label="Item details"` but no `role` (should be `complementary` or `dialog` when it is a drawer) |
| Info dots | 139 `<i role="note" tabindex="0">` whose text exists only in `title` and `aria-label`: keyboard users get a focus ring but sighted keyboard users see no tooltip text |
| Target size | 23 to 150 interactive elements per page are under 44 px tall (the desktop density is deliberate); 2 to 23 per page are under 24 px in one dimension (info dots 15 px, segmented buttons, CSV button), below the WCAG 2.2 AA 24 px minimum |
| Reduced motion | Transitions are disabled (computed `0s`); live pill pulse off. The loading spinner keeps spinning (`animation-name: spin`), which is acceptable as essential feedback but has no still fallback except the update wheel |
| Tabular numerals | 0 numeric elements without `tabular-nums` |

## Responsive issues (measured)

| Width | Result |
|---|---|
| 1440 | No page overflow on any route. Tables scroll inside their box on 15 routes (Farming 1,689 px of table in 1,198; Alerts 2,254 in 1,198; Shuffles 1,835 in 1,198) |
| 1024 | No page overflow. Icon-rail sidebar; two-column pages stack |
| **768** | **Every one of the 34 routes overflows horizontally: document 857 px wide in a 768 px viewport.** The top bar does not wrap between 761 and 1100 px: the freshness pill is cut and the Alerts and Settings icons are off-screen at x = 819 and 857 (`w768_desk.png`) |
| **390** | Page overflow on 5 routes (Crafting 422 px, Planner 421, Shuffles 422, Disenchanting 423, Shopping list 423): all five are tabs of Crafting; in `w390_crafting.png` the five page tabs run past the right edge, so the tab row is the likely cause (not isolated element by element). On all routes the account strip's cells overlap ("NET WORTH" over "LIQUID GOLD", `w390_desk.png`) and the strip scrolls (419 in 390). Wide tables scroll inside their box with only the first one or two columns visible (Desk: Strategy and Item, then the sticky action column covers the rest) |
| Sticky headers | `th { position: sticky; top: 0 }` works inside `.table-wrap` (offset 1 px after scrolling on Events, 64 rows). It applies only because the wrapper is capped at 560 px; a table shorter than the cap but taller than the window scrolls with the page and its header leaves the screen. Not reproducible with the sample data except on Events |

## In-game addon (code reading only; not run)

- `Style.lua` is a real widget kit (`ui.window`, `ui.button` primary/secondary/ghost, `ui.tabs`, `ui.list` virtual
  list, `ui.stat`, `ui.progress`, `ui.search`, `ui.chip`, `ui.badge`, `ui.check`, `ui.menu`, `ui.slider`) with one
  palette table `ui.C` whose values equal the dashboard tokens.
- Direct colour setter calls outside `Style.lua`: `Shell.lua` 3, `Tabs.lua` 4, `RouteMap.lua` 1; 1 numeric colour
  literal and 8 lines with literal `|cff…` codes outside `Style.lua`. Small, worth a pass.
- Profit and loss carry a sign as well as a colour (`Style.lua` comment and `plainMoney`).
- `ui.C.dim` is `657386`, the token that fails AA on the web; any use for readable text in game has the same problem.
- Not verifiable here: actual layout, font rendering, scaling with the UI scale setting, taint, load order.

---

# UI Reviewer report

Independent review of the state at `3870a5f`. Nothing here has been fixed. "Browser" in a verification method means
the Playwright scripts named above, re-run after the change.

## Critical

None found. Every route loads, no console errors, and all three core workflows can be completed at desktop widths.

## High

| ID | File and component | Problem | Why it matters | Recommended fix | Verification |
|---|---|---|---|---|---|
| H1 | `web/app.css` `.topbar`, `.topbar-right` (no rule between 761 and 1100 px) | At 768 px every page is 857 px wide; Alerts and Settings icons and part of the freshness pill are off-screen | Tablet and half-screen windows (a common layout beside the game) get a horizontal page scroll and lose two controls | Let the top bar wrap or shrink below 1100 px: allow `.finder` to shrink, hide the "Latest scan:" words keeping the pill, or move the 760 px wrap rule up | `responsive.js`: `pageOverflow` false on all routes at 768 |
| H2 | `web/app.css:216` `tr.t-deemph td { opacity: .66 }`, `:34` `button:disabled { opacity: .5 }`, `.card.t-deemph`, `.metric.t-deemph` | Stale rows drop to 2.79 to 3.78:1; the "stale" flag itself is the least readable text; "+ Cart" in a stale row is 3.53:1 | The warning that protects the user from acting on old prices is hard to read; fails WCAG AA | De-emphasise without opacity on text: keep the row's left warn bar and flag at full strength, set figure cells to `--text-2`; exclude `.trust`, buttons and links from dimming. Disabled controls: `--text-3` (raised to AA) instead of opacity | `a11y.js` contrast scan: 0 failures |
| H3 | `web/app.js` Desk opportunities table (`opportunitiesParts` :5501) and the Crafting, Shuffles pages | Craft and Shuffle rows offer "Open" only; the opened page does not highlight or scroll to the recipe | The top-ranked action in the sample (a craft, 25s/day) cannot be carted from where it is ranked; the user has to find it again | Carry the row key in the address (for example `#/crafting?recipe=<id>`) and select + scroll to it; or add the reagents to the cart from the Desk row with the same call the Crafting page uses | Browser: click "Open" on a craft row, the row is selected and visible; `tools/web_test/test_desk.js` case |
| H4 | `web/app.js` `route("item")`, `itemSidePanel` :2057 | No verdict above the fold; depth and buy plan after two charts (side panel) or 1,700 px down (item page); 19 equal cards | The most-used decision page makes the user assemble the answer | Reorder only: (1) header with signal, price now, trust; (2) depth ladder + buy plan beside price history; (3) tabs or collapsed sections for demand, supply estimates, observations. No data or calculation change | Browser at 1440 × 900: ladder and buy plan visible without scrolling in both places |
| H5 | `web/app.css` `.page-tabs`, `.desk-strip`, `.strip-cell` at 390 px | Crafting's five tabs overflow the page (5 routes at 422 px); strip cell labels overlap | Phone check-ins (the remote view feature exists for this) are broken on the Crafting section | `.page-tabs` needs `min-width: 0` on its flex parent in the column layout so its own `overflow-x: auto` applies; `.strip-cell` needs `flex: none` | `responsive.js` at 390: 0 page overflows; screenshot shows no overlapping labels |
| H6 | `web/app.css` `--text-3`, `--q3`, `--q4`, `--down` on hover | `--text-3` 3.50 to 3.76 (placeholders, which carry the only label on 25 inputs); rare and epic item names 3.51 and 3.46 on panels; `--down` 4.26 on `--raised-2` | Item names are primary content; placeholders are acting as labels | Values proposed in UI_DESIGN_SYSTEM.md (`--text-3 #8290A2`, display variants of `--q3`/`--q4`, `--down #F57878`) | `contrast.py`: every text token ≥ 4.5 on every surface it is used on |

## Medium

| ID | File and component | Problem | Why it matters | Recommended fix | Verification |
|---|---|---|---|---|---|
| M1 | `web/app.js` `card()` (197) vs `panel()` (10); `toolbar` (25) vs `filterBar()` (2); `emptyState()` (1) | Two generations of the same components | Desk and Scanner look like a different product from the other 30 routes | Migrate page by page (roadmap stages), keeping `card()` as a thin wrapper around `panel()` so no call site breaks | `a11y.js` semantics: `.panel` count > 0 and `.toolbar` count 0 on migrated pages; `ui_smoke.js` green |
| M2 | `trustBadge()` :157 in tables | Up to 5 chips, about 420 px, the same text on every row | Pushes profit columns off-screen; reads as noise | Compact form in tables: confidence word + age, with the remaining flags behind the existing tooltip and a count ("+3"); when every row shares a flag, say it once above the table. Keep `.t-conf`, `.t-age` and `title` so the smoke test's checks still hold | Browser: Farming table fits 1,198 px without horizontal scroll; `ui_smoke.js` trust checks green |
| M3 | Inputs in Settings, Planner, Shared Sales, Guides, Routes, Posting, Advisor | 32 controls without a programmatic label | Screen readers announce "edit text"; placeholders vanish on typing | `aria-label` or wrap in `field()` | `a11y.js`: `unnamed` 0 on every route |
| M4 | `index.html`, `render()` :1794 | 24 Tab stops before content; no skip link; focus not moved on address navigation | Keyboard traders pay 24 keystrokes per page | Add a "Skip to content" link as the first focusable element; focus `#page-title` on every navigation not caused by typing | Browser: first Tab + Enter lands in `#view` |
| M5 | Settings route (25 cards, 4,793 px) | No grouping | Hard to find a setting; help text dominates | Group into tabs through `NAV` (Data, Keys & AI, Alerts, Maintenance, About); collapse long notes behind `details` | Browser: each group under 1,500 px at 1440 |
| M6 | Posting & Sniper | 127 controls in identical rows; no to-do list | The name promises posting help; the page is configuration | Show the default rule open and item-type overrides as a compact table with "same" shown as an empty cell, editing on row click; add a read-only "post next / cancel next" summary if the API already has it (do not invent one) | Browser: page under 1,200 px at 1440; rule saves unchanged (`tools/web_test`) |
| M7 | Crafting Profits layout | Coverage table above profits; two tab rows; 9 wrapping filters | The profit list is below the fold | Profits first; coverage in a collapsed panel or a stat strip; filters in `filterBar` with the rarely used ones behind "More" | Browser at 1440 × 900: first profit row visible without scrolling |
| M8 | `info()` :84 | Tooltip text only in `title`; 139 extra Tab stops across pages | Keyboard users see no text; touch users cannot open it | One popover component on focus and click; remove `tabindex` from dots whose text duplicates a visible note | Browser: focus an info dot, text is visible |
| M9 | Raw identifiers in cells | `metal_stone`, `blizzard_api`, `source_disagreement` | Looks unfinished | Label maps beside the existing ones (`STRATEGY_LABEL`, `WORTH_BASIS`) | Browser text search finds no `_` identifiers in tables |
| M10 | Confidence display | Word, decimal and percent | The same quantity reads as three | One form: the word, with the number in the tooltip; the Scanner's "Conf." column uses the same pill | Browser |
| M11 | Sticky action column on the Desk (`.sticky-last`) | Covers the Days and Spend columns at 1440 | Figures needed to compare rows are hidden unless the table is scrolled | Give "Item and plan" a max width and let it wrap, or drop the plan text to a second line under the figures | Browser at 1440: all 7 columns visible |
| M12 | Chart colour semantics | Market value line is gold; no market-intelligence colour | Gold means "selection and key figure" elsewhere | Adopt `--intel` (cyan) for market series as in the design-system document | Visual review |
| M13 | `.table-wrap { max-height: 560px }` | Headers stick only inside the capped box; nested scroll areas on long pages | Double scrollbars; the header is lost when the box is shorter than the cap | For the main table of a page use `max-height: calc(100vh - offset)` as the Scanner already does | `a11y.js` sticky check on a long table with a large database |
| M14 | Sidebar at 900 px height | Settings entry cut off under the footer | The list looks truncated | Reduce section margins, or move the three-line footer into Settings → About | Screenshot at 1440 × 900 |

## Low

| ID | File and component | Problem | Recommended fix | Verification |
|---|---|---|---|---|
| L1 | `app.css:27, 33, 184, 539, 537` | 8 colour literals outside the token block; second `:root` | Add `--gold-soft-2` and move skill colours into the first block | `grep` count 0 |
| L2 | `app.css` | 10 px and 10.5 px sizes, off-scale gaps and radii | Add `--fs-10` (decision: 10.5 → 11 or keep as a token), `--r-3`; snap gaps to the scale | `grep` |
| L3 | `button.danger` | Defined, used 0 times | Use it for the confirm button of destructive `confirmBox` calls | Browser |
| L4 | Legacy aliases `--panel2`, `--line`, `--muted`, `--gold-dim` | Two names for one value | Replace uses, then delete | `grep` |
| L5 | Tables | No accessible name | `aria-label` from the panel title in `table()` opts | `a11y.js` |
| L6 | Side panel | No `role` | `role="complementary"`; `role="dialog"` + focus trap when it is a drawer (< 1100 px) | Browser |
| L7 | Ledger KPI "0c" in gold; one-point charts | Misleading emphasis | `pnl()` for the figure; "needs 2+ days" empty state from `lineChart` when a series has one point | Browser |
| L8 | Loading spinner under reduced motion | Still animates | Still dot, as `.upd-wheel.static` already does | Reduced-motion context |
| L9 | Addon `Shell.lua`, `Tabs.lua`, `RouteMap.lua` | A few direct colour calls and 8 literal colour codes outside `Style.lua` | Route through `ui.C` / `ui.hex` | `tools/lua_lint.py`; in-client check (cannot be done here) |
| L10 | Web and addon palettes | Two copies | A test that parses both and compares | New test in `core/tests` or `tools/addon_test` |
| L11 | Checkbox alignment in `.toolbar` | Label under the box, off baseline | Solved by moving to `filterBar` (M1) | Screenshot |

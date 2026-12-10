# UI redesign roadmap

Date: 2026-12-09. A plan for approval; nothing has been implemented. Findings (H1 … L11) are in
[UI_AUDIT.md](UI_AUDIT.md); tokens and rules are in [UI_DESIGN_SYSTEM.md](UI_DESIGN_SYSTEM.md).

Starting point: release 0.18.0 already delivered the shell, the tokens and the component set, and 0.19.0 the candle
charts. This roadmap does not redo them. It (1) fixes what measurably fails, (2) carries the 0.18.0 components to the
30 routes that still use the older ones, and (3) reorders the few pages whose hierarchy works against the trader.

## Views ranked

Scores are 1 (low) to 5 (high). Importance and frequency are judgements from the product's purpose and navigation
order, not usage data (the app records none). Weakness and friction come from the audit. Risk is the chance of
breaking behaviour or tests. Priority = importance + frequency + weakness + friction − risk.

| Rank | View | Importance | Frequency | Visual weakness | UX friction | Risk | Priority | Reasoning |
|---|---|---|---|---|---|---|---|---|
| 1 | Item page + Scanner side panel | 5 | 5 | 5 | 4 | 3 | 16 | Every trade decision passes through it; 19 equal cards, depth below the fold (H4). Risk: many lazy cards and smoke-test selectors |
| 2 | Trading Desk | 5 | 5 | 2 | 3 | 2 | 13 | Landing page. Mostly good; "Open" dead end for crafts (H3), clipped columns (M11), duplicate top rows |
| 3 | Crafting → Profits | 5 | 4 | 4 | 3 | 3 | 13 | Main profit list for crafters; coverage table first, two tab rows, 15 columns (M7) |
| 4 | Flips (four tabs) + capital cards | 5 | 4 | 3 | 3 | 2 | 13 | Core strategy; old components, unboxed empty state, capital hidden at the bottom |
| 5 | Shell at 768 and 390 px | 4 | 3 | 4 | 5 | 1 | 15 | Every page overflows at 768 (H1); Crafting tabs and strip at 390 (H5). CSS only, so it goes first despite the rank of the views above |
| 6 | Stale-row and token contrast | 5 | 5 | 3 | 2 | 1 | 14 | Affects every recommendation table (H2, H6). CSS only |
| 7 | My Auctions | 5 | 4 | 3 | 3 | 2 | 13 | Daily "what needs attention"; old KPI cards; not seen with data in this audit |
| 8 | Market Scanner | 4 | 4 | 2 | 2 | 2 | 10 | Already on the new components; confidence display (M10) |
| 9 | Farming → Rankings | 3 | 3 | 4 | 2 | 2 | 10 | Trust badge crowds the figures (M2), raw keys (M9) |
| 10 | Gold & P&L (Ledger, Portfolio) | 4 | 3 | 3 | 1 | 2 | 9 | Old KPI cards, one-point charts (L7) |
| 11 | Posting & Sniper | 3 | 2 | 5 | 4 | 4 | 10 | 127 controls; high risk because the rules feed the addon |
| 12 | Settings | 3 | 2 | 4 | 3 | 3 | 9 | 25 cards in one scroll (M5); smoke test depends on its buttons |
| 13 | Holdings, Track Record, Characters, Trends, Signals, Events, Shared Sales, Alerts, Advisor, Guides | 2 to 3 | 2 | 2 to 3 | 1 to 2 | 2 | 6 to 8 | Component migration only |

## What must not change in any stage

- Routes, `NAV` entries and old-address redirects (`ROUTE_ALIAS`); the 18 sidebar entries.
- API calls, their parameters and every displayed number, ranking and calculation. No stage touches `core/`.
- Missing values stay `n/a` / `no data`; estimates keep their tag; every recommendation row keeps its trust badge
  with `.t-conf`, `.t-age` and a `title` (the smoke test checks these).
- Element hooks the tests use: `table[data-rec]`, `.trust`, `.side-panel`, `.buy-plan`, `.ladder`, `.seg button[data-range]`,
  `button[data-do=…]`, `#desk-strip .strip-cell`, `.panel-head h3`, `.metric`, `tr.clickable`, `.col-btn`, `.col-pop`.
- Keyboard behaviour that works today: `/` focuses the finder, Enter opens a row, Escape closes the side panel and
  returns focus.
- No new dependency, font file, framework or build step. No unattended auction-house action.
- The addon: no change except the two palette values in Stage 1 (if approved), with load order untouched.

## Checks for every stage

| Check | Command |
|---|---|
| DOM unit tests | the `tools/web_test/test_*.js` files for the pages the stage touches (not run during this audit; see their headers for the command) |
| Smoke | `BASE=… AUTH_FILE=… PLAYWRIGHT_PATH=$(npm root -g)/playwright node tools/ui_smoke.js` (all routes ok, 12 shell checks ok, console errors none) |
| Overflow | the audit's `responsive.js` at 1440, 1024, 768, 390: 0 page overflows |
| Contrast | the audit's `contrast.py` (tokens) and `a11y.js` (rendered text): 0 failures |
| Review | the UI Reviewer agent on before/after screenshots of the views touched |

Stage 0 moves the three audit scripts from `/tmp/uiaudit/scripts` into `tools/` so these checks are repeatable.

## Stages

Each stage is one reviewable change. Stages 1 to 3 are CSS-only or near it and can ship without the later ones.

### Stage 0: make the checks permanent
- **Status (2026-12-09): done.** `tools/ui_contrast.py`, `tools/ui_responsive.js`, `tools/ui_a11y.js`, baseline `tools/ui_baseline.json`; contrast also runs under pytest (`core/tests/test_ui_checks.py`). Before: 16 token failures, 157 rendered-text failures, 32 unnamed controls, 43 unnamed tables, overflows 0/0/34/6 at 1440/1024/768/390.
- **Does:** add `tools/ui_contrast.py`, `tools/ui_responsive.js`, `tools/ui_a11y.js` (the audit scripts, parameterised
  by `BASE` and `AUTH_FILE`), each exiting non-zero on a failure, with a baseline of the known failures.
- **Files:** `tools/` (new files), `docs/CONTRIBUTING.md` (how to run).
- **Accept:** each script runs against the sample database and reports today's numbers (34 overflows at 768, 5 at 390,
  the contrast failures listed in the audit).
- **Must not change:** anything under `web/`, `core/`, `addon/`.

### Stage 1: tokens and contrast (H2, H6, L1, L4)
- **Status: done.** Token failures 16 → 0; rendered-text failures 157 → 0; `Style.lua` `bad`/`dim` mirrored (and `tools/addon_test/test_redesign.lua`).
- **Does:** the value changes in the design-system document (`--text-3`, `--down` and tints, `--q3`, `--q4`, add
  `--intel*`, `--gold-soft-2`, fold the second `:root`); replace opacity de-emphasis with the stale-row rule; disabled
  controls without opacity; mirror `bad` and `dim` in `Style.lua`.
- **Files:** `web/app.css`; `addon/GoldIntel/Style.lua` (two values).
- **Accept:** `ui_contrast.py` shows every text token ≥ 4.5 on every surface it is used on; `ui_a11y.js` finds 0
  rendered-text failures on all routes; stale rows are still visibly different (amber edge + flag) in a screenshot;
  `ui_smoke.js` "stale rows not de-emphasised" check still passes (the `t-deemph` class stays).
- **Must not change:** token names; which rows are marked stale.

### Stage 2: responsive shell (H1, H5, M14)
- **Status: done.** Page overflows 0/0/34/6 → 0/0/0/0; top bar off-screen at 768 on 34 routes → 0; strip overlap at 390 on 34 routes → 0; sidebar scroll at 1440 × 900 on 34 routes → 0.
- **Does:** top bar wraps or shrinks between 761 and 1100 px; page tabs scroll inside their row at 390 px; strip cells
  do not overlap; sidebar list fits 900 px height.
- **Files:** `web/app.css` (sections 3 and 9).
- **Accept:** `ui_responsive.js`: 0 page overflows on all 34 routes at 1440, 1024, 768 and 390; screenshots at 768 show
  the Alerts and Settings icons; at 390 the five Crafting tabs are reachable by swiping the tab row.
- **Must not change:** the 1100 and 760 px behaviours that work (icon rail, drawer); desktop layout at 1440.

### Stage 3: keyboard and labels (M3, M4, M8, L5, L6)
- **Status: done.** Unnamed controls 32 → 0; unnamed tables 43 → 0; skip link, focus on navigation, info popover on focus/click, side panel `role=complementary`.
- **Does:** skip link; focus the page title on navigation; `aria-label` on the 32 unlabeled controls and on tables;
  side-panel role; info dot shows its text on focus and click.
- **Files:** `web/index.html` (skip link), `web/app.js` (`render`, `table`, `info`, the listed inputs), `web/app.css`.
- **Accept:** `ui_a11y.js`: `unnamed` 0 on every route (32 today); first Tab + Enter lands in `#view`; focusing an info dot shows
  text; smoke check "first Tab stop has a visible focus ring" passes.
- **Must not change:** the `/` shortcut, Escape handling, tab order inside pages.

### Stage 4: Desk to cart without a dead end (H3, M11)
- **Status (2026-12-10): done.** "Open" on a craft row lands on `#/crafting/<recipe id>` (shuffle: `#/shuffles/<item>`) with that row selected, focused and scrolled into view (browser: top craft row → Sample Healing Potion selected at y 432 of 900 on Crafting → Profits, at 1440 and 390); a row in no list says so. Board at 1440: table 977 px in an 800 px box, Spend / Per 1,000g / Conf. under the sticky column → 800 in 800, 0 columns covered. Method paragraph → the board's info control. L4 ("see Not recommended below") and L5 (old gold count flagged) folded in. Checks: web tests 162 (5 new in `test_desk.js`), smoke / responsive / a11y / contrast 0 failures.
- **Does:** "Open" on a craft or shuffle row lands on the target page with that recipe selected and scrolled into
  view (key carried in the address); the action column no longer covers Days and Spend at 1440; the method paragraph
  moves behind the panel's info control.
- **Files:** `web/app.js` (Desk opportunities table, Crafting and Shuffles routes), `web/app.css`, `tools/web_test/test_desk.js`.
- **Accept:** clicking "Open" on the top craft row shows that recipe selected on Crafting → Profits; all seven columns
  visible at 1440; Desk smoke checks pass.
- **Must not change:** the ranking, the figures, which rows offer "+ Cart" directly, the cart payload.

### Stage 5: item page and side panel hierarchy (H4, M10)
- **Status (2026-12-10): done.** Item page (item/9000001, 1440 × 900): height 3,555 → 1,381 px with sections collapsed; ladder top 1,798 → 732 px; buy plan (none) → 440 px (the side panel's buy plan is now one component, `buyPlanBlock`, used in both places); 19 cards → 15 (the four tiles and the two quote cards are one stat strip, `itemKeyStrip`; a "Buy plan" card and a "no post price, because…" card (L2) are new). Six collapsible sections (Price detail, Demand, Supply and estimates, Houses and other players, Your sales and posting, Observations), open state remembered. Side panel: ladder top 1,058 → 375 px, buy plan 1,391 → 709 px (charts after them). Confidence is one word everywhere (`conf()`: High / Medium / Low, number on hover and in CSV, "unrated" instead of 0.00); snapshot sources in words. Checks: web tests 165 (3 new), smoke incl. "side panel on Enter" and "item page: chart ranges and depth ladder", responsive, a11y, contrast: 0 failures.
- **Does:** reorder only. Header (name, signal, price now, trust) → price history beside depth ladder and buy plan →
  the remaining cards grouped under in-page tabs or collapsed sections (Demand, Supply and estimates, Houses,
  Your sales, Observations). Top four tiles become one stat strip. Side panel: price, ladder and buy plan before the
  charts. One confidence form.
- **Files:** `web/app.js` (`route("item")`, `itemSidePanel`, `priceHistoryChart` callers), `web/app.css`.
- **Accept:** at 1440 × 900 the ladder and the buy plan are visible without scrolling on the item page and in the side
  panel; page height at 1440 under 1,800 px with sections collapsed; the smoke checks "side panel on Enter" and "item
  page: chart ranges and depth ladder" pass; every card that exists today is still reachable.
- **Must not change:** any card's content or numbers; lazy loading; the range buttons (4) and candle buttons (8).

### Stage 6: component migration, trade pages (M1, M2, M7, M9, L7, L11)
- **Status (2026-12-10): done.** `card()` is a wrapper over `panel()` (one container everywhere); 26 `.toolbar` rows → `filterBar` and 45 hand-built `.empty` blocks plus `table()`'s empty → `emptyState` / `emptyPanel` (app-wide sweep: the components are shared; the `.empty` class stays as a hook); compact trust badge in every table column (conf + age + stale/diverging + "+N"; full text in tooltip, name and CSV, which is unchanged); mini-KPI tiles → `metric()` on Swing, Neutral ⇄ Faction, Crafting budget, Planner, Routes, Disenchanting, Shopping, My Auctions. On the Stage 6 routes: `.toolbar` 1/1/0/1/0/1/1/1/1/1/0/3/0 → 0 everywhere; bare `.empty` → 0; untitled tables (Crafting, Shuffles, Farming, Flips, Swing) → 0. Farming rankings 1,757 px in 1,198 → 1,172 in 1,172 (no scroll); sessions 1,535 → 1,172. Crafting: profits panel first, first profit row bottom at 404 px of 900 (was below the coverage table), coverage folded. Flips: results in a titled panel, capital cards in a titled group. Farm "Type" in words; review M6 (no 560 px cap while a drill-down is open), M7 (right-edge fade on wider tables, narrow realised column), L8 (post-price table 720 px). Checks: web tests 169, smoke (trust checks on all recommendation routes) / responsive / a11y / contrast 0 failures.
- **Does:** `card()` becomes a wrapper over `panel()`; Flips (four tabs), Cart, Crafting (five tabs), Farming and
  My Auctions move to `filterBar`, `metric`, `emptyState`; compact trust badge in tables; label maps for raw keys;
  Crafting shows profits first with coverage collapsed; capital cards get their own clearly titled panel group.
- **Files:** `web/app.js` (those routes, `card`, `trustBadge`), `web/app.css`, the matching `tools/web_test` files.
- **Accept:** on each migrated route `.toolbar` count is 0 and every table is inside a titled panel; Farming's table
  fits 1,198 px without horizontal scroll with the sample data; first Crafting profit row visible at 1440 × 900;
  smoke trust checks pass on all recommendation routes.
- **Must not change:** filter semantics and defaults, saved filter state keys in `localStorage`, CSV export columns.
- **Size note:** split into 6a (wrapper + Flips + Cart), 6b (Crafting), 6c (Farming + My Auctions) for review.

### Stage 7: component migration, portfolio and the rest
- **Status (2026-12-10): done.** `.toolbar` 0 and bare `.empty` (`.empty:not(.empty-state)`) 0 on all 34 routes (measured in the browser); 34 more mini-KPI tiles → `metric()` (Ledger, Sales, Portfolio, Track Record ×3, Events, Trends, Holdings ×3, Characters, Scorecard); Ledger period tiles signed with `pnl()`, an empty period "no data" instead of a gold 0c (L7); `lineChart` needs one series with 2+ points, else a "needs two or more points" state (no single dots on empty axes); the last bare tables (Alerts, My Items, Scorecard) in titled panels. Left as is (deliberate): the Scanner's main table sits in the scanner layout, not a panel; 33 `.kpi` figures remain inside richer cards (item page sections, Characters, Scorecard, Trends). Checks: web tests 172, smoke / responsive / a11y / contrast 0 failures.
- **Does:** Ledger, Portfolio, Holdings, Track Record, Characters, Trends, Signals, Events, Shared Sales, Alerts,
  Advisor and Guides move to the same components; one-point chart state.
- **Files:** `web/app.js`, `web/app.css`.
- **Accept:** `.toolbar` and bare `.empty` counts 0 across all routes; smoke green.
- **Must not change:** as Stage 6.

### Stage 8: Settings and Posting (M5, M6)
- **Status (2026-12-10): done.** Settings: one page of 5,559 px → five tabs of the Settings entry through `NAV` (`settings` = Data, `settingssync`, `settingskeys`, `settingscosts`, `settingsmaint`): 1,491 / 1,359 / 1,403 / 928 / 1,079 px at 1440 (each under 1,500); only the open tab's cards are built; the four new routes are in the smoke, responsive and a11y route lists. Posting: 1,563 → 1,137 px; item-type and single-item overrides are one compact table (blank = same), a row opens its editor on click or Enter; saving unedited sends byte-for-byte the body the previous page sent (checked against the pre-change `app.js` and by a web test). Review M8 (error said once, "status worked out …", Integrity "no data" until the manifest is valid, reasons capitalised), L6 (house Undo as `danger-ghost`), data-source keys in words. Checks: web tests 176, smoke (database health, Refresh statistics, pipeline) / responsive / a11y (38 routes) / contrast 0 failures.
- **Does:** Settings grouped into tabs through `NAV` (routes `settings` stays the first tab); Posting's item-type
  overrides as a compact table edited on click.
- **Files:** `web/app.js` (`NAV`, Settings and Posting routes), `web/app.css`, `tools/ui_smoke.js` only if a selector
  moves (the settings checks must still pass unchanged where possible).
- **Accept:** each Settings group under 1,500 px at 1440; Posting under 1,200 px; saving a rule sends the same request
  body as before (compare in `tools/web_test`); smoke "database health panel" and "Refresh statistics answers" pass.
- **Must not change:** the posting-rule data the addon reads; any setting's stored value.

### Stage 9: charts (M12, decision D2) and addon tidy-up (L9, L10)
- **Status (2026-12-10): done (addon part needs the in-client check).** `--c1` is cyan `--intel` (market value line), `--c2` gold (your own series); the price chart's Minimum is a neutral grey line (`--info` was too close to the cyan to tell apart), the ledger's balance total is gold and each character a neutral series colour (no longer green or red). Legends still name every series; plotted data, axes and ranges unchanged. Palette parity: `tools/ui_contrast.py` now compares all 16 `ui.C` colours that have a token (was 2) and `core/tests/test_ui_checks.py` proves a drift fails; the one drift it found, `btnHover` `#263040` vs `--raised-2` `#253040`, is fixed in `Style.lua` and mirrored in `tools/addon_test/test_redesign.lua`. Addon: text colours outside `Style.lua` go through the new `ui.textColor` (Shell 3, Tabs 2, RouteMap 1); the game's coin colour codes are one table (`Data.lua` `D.COIN`, used by Data and Tabs). TOC order and saved variables unchanged. Checks: web tests 177, addon tests 514, `lua_lint.py` clean, smoke / responsive / a11y / contrast 0 failures.
- **Does:** series colours per the design-system table; palette-parity test between `app.css` and `Style.lua`; route
  the few direct colour calls in `Shell.lua`, `Tabs.lua`, `RouteMap.lua` through `ui.C`.
- **Files:** `web/app.css` (`--c1…--c6`), `web/app.js` (legend labels only if needed), `addon/GoldIntel/*.lua`, one new test.
- **Accept:** legends and tooltips still name every series; `tools/lua_lint.py` clean; parity test passes. The addon
  part needs an in-client check by the user (it cannot be run in this environment).
- **Must not change:** plotted data, axes, ranges; addon load order and saved variables.

## New surfaces arriving from other work

Another agent is adding dashboard pages for these lists now, built from the existing components. They are **not part
of the stages above**. Treat them as new existing surfaces: review each with the UI Reviewer once it lands, against
the design-system document, and fold any fixes into Stage 6 or 7. The placement recommendations below add no sidebar
entry (the sidebar stays at 18).

| Surface | Recommended home | Form | Notes for the review |
|---|---|---|---|
| Cooldown-craft ranking | Crafting → new tab "Cooldowns" | ranked table (profit per cooldown, time until ready) | Cooldown durations are catalogue data: show their source; `n/a` where unknown |
| Whole-catalogue craft scan | Crafting → Profits, as a scope control ("My recipes / All recipes"); a separate "Catalogue" tab only if its columns differ | same table component | Rows the player cannot craft must say so in the row, not only by filter |
| Sales-rate jumps | Market Trends → Trends, a panel; also a tab of the Desk's "Market activity" panel | compact table with the before/after rate and the window | Sales rates are estimates: `estTag` and basis |
| Price gaps (speculative) | Market Trends → Signals | table under an amber "speculative" header band | Must not appear in the Desk's "Best opportunities" without the speculative label; no "+ Cart" as a primary button |
| Structural breaks | Market Trends → Signals, a panel; and a marker on the item page's price history at the break date | table + chart annotation | The marker needs a legend entry and a tooltip, not colour alone |
| Best action (score breakdown, stop conditions, ineligible reasons) | Trading Desk: the first panel, above "Best opportunities" (or replacing the "Your plan" column's top item) | the `verdict()` block: action, expected result with `estTag`, trust badge, score parts as a small horizontal bar list, stop conditions as a short list, "why not" for ineligible actions behind a disclosure | The one place gold may mark the key figure. Never worded as a guarantee. If nothing qualifies, an empty state that says why |
| Pipeline health | Settings → Maintenance group (with database health); a single status pill in the top bar next to the freshness pill only when something is wrong | stat strip + table of sources with age and last error | Reuse `statStrip`, `health-advice`; stale sources amber, failed red, each with the word |

If the other agent has placed any of these elsewhere, moving them is a `NAV` edit; routes should keep their names.

## Decisions needed before implementation starts

| # | Decision | Recommendation |
|---|---|---|
| D1 | Selection and primary colour: keep **gold** (current page, selected row, primary button), or switch to the pack's rule "blue for active controls and selected states"? | Keep gold as the brand and selection colour; blue stays for links, focus and control states. Switching recolours the whole shell and the addon |
| D2 | Chart market line: change from gold to **cyan** (`--intel`) so cyan means market intelligence everywhere? | Yes, in Stage 9 |
| D3 | Item quality colours: may rare and epic names use lighter variants (`#4A9DF8`, `#C27BF5`) instead of the game's exact `#0070dd` / `#a335ee`, which fail contrast (3.51 and 3.46)? | Yes for text; keep the exact colours for non-text marks |
| D4 | Token names: keep the existing names (`--bg`, `--panel`, `--up` …) and not introduce the pack's `--color-*` names? | Keep existing names |
| D5 | Approve the five value changes in Stage 1 (`--text-3`, `--down`, `--q3`, `--q4`, new `--intel`) and the matching two values in the addon's `Style.lua`? | Approve |
| D6 | Fonts: system stack with Inter / IBM Plex used only if installed (no download, no bundled font file)? | Yes |
| D7 | Stale rows: replace dimming by opacity with an amber edge + full-contrast flag and secondary-colour figures? | Yes (it is what fixes H2) |
| D8 | Trust badge in tables: compact form (confidence + age + "+N", full text in the tooltip)? This changes what is visible per row, not what is recorded | Yes |
| D9 | Item page: reorder with collapsed sections or in-page tabs (Stage 5)? Which is preferred: tabs or collapsible sections? | Collapsible sections (everything stays on one page, searchable) |
| D10 | Settings split into tabs, and Posting's override matrix into a table (Stage 8)? | Yes, last, because of the addon dependency |
| D11 | Support target for small screens: is 390 px (phone, remote view) a supported layout, or is "no horizontal page scroll" enough there? | No page scroll + readable strip and tabs; do not redesign tables for phones |
| D12 | Minimum target size: accept 24 px (WCAG 2.2 AA) for the dense desktop UI rather than 44 px? | 24 px |
| D13 | Order: run Stages 0 to 3 first (measurable fixes, low risk) and review before any layout stage? | Yes |
| D14 | Placement of the seven new surfaces as in the table above, with no new sidebar entry? | Yes |
| D15 | Add the three audit scripts to `tools/` as permanent checks (Stage 0)? | Yes |

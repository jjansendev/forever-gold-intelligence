# UI design system: one proposed token set

> **Superseded in part (0.28, classic look):** the token *names* below still hold; their *values* changed to the
> classic, game-inspired palette (`web/app.css` section 1 and the frames of section 11; the addon mirrors them in
> `Style.lua` `ui.C`). `tools/ui_contrast.py` measures the current values; the tables below are the 2026-12-09 ones.

Date: 2026-12-09. Proposal only; nothing has been changed. Evidence and measurements are in
[UI_AUDIT.md](UI_AUDIT.md). Contrast figures are WCAG 2 ratios computed from the hex values by
`/tmp/uiaudit/scripts/contrast.py` (AA: 4.5 for text, 3 for large text and for UI parts such as focus rings).

## Position

The design pack (`.claude/agents/design-director.md`) lists a target palette (`--color-bg-primary #0b0f14` …
`--color-accent #78aaff`). The dashboard already ships a token set (`web/app.css` `:root`) that is the same design
within one or two units per channel on every surface and text colour. The pack itself says: "Audit the existing theme
before implementing" and "never keep two competing sets".

**Recommendation: keep the existing token names and almost all existing values. Do not add the `--color-*` names.**
Reasons: 580 lines of CSS and the addon's `Style.lua` palette use the existing names and values; the differences from
the pack are not visible (largest surface difference: `#171D27` vs `#151d27`); renaming would touch every rule for no
visible gain. The pack's intent is met by five value changes and one new colour family, listed below.

## Mapping: pack token → existing token → proposal

| Pack token (value) | Existing token (value) | Proposal | Change? |
|---|---|---|---|
| `--color-bg-primary` `#0b0f14` | `--bg` `#0B0E13` | keep `--bg` `#0B0E13` | no |
| `--color-bg-secondary` `#111821` | `--bg-2` `#11161E` | keep | no |
| `--color-surface` `#151d27` / `--color-bg-tertiary` `#17212c` | `--panel` `#171D27` | keep | no |
| `--color-surface-hover` `#1c2835` | `--raised` `#1D2531`, `--raised-2` `#253040`, `--hover` | keep | no |
| `--color-border` `#263442` | `--border` `#2A3442`, `--border-2` `#3A475A` | keep | no |
| `--color-text-primary` `#e7edf4` | `--text` `#E8EDF4` | keep | no |
| `--color-text-secondary` `#9baaba` | `--text-2` `#9AA7B7` | keep | no |
| `--color-text-muted` `#657587` | `--text-3` `#657386` | **`--text-3: #8290A2`** | **yes** (both the pack's and the existing value fail AA) |
| `--color-profit` `#35d07f` | `--up` `#35C98B` | keep | no |
| `--color-profit-muted` `#163b2b` | `--up-soft`, `--up-line` (alpha) | keep the alpha tints | no |
| `--color-loss` `#ef626c` | `--down` `#F06464` | **`--down: #F57878`**; `--down-soft: rgba(245,120,120,.13)`; `--down-line: rgba(245,120,120,.42)` | **yes** |
| `--color-loss-muted` `#3b2027` | `--down-soft` | as above | |
| `--color-intelligence` `#55c8f2` | none (`--teal #5FC4CE` is a chart series only) | **new `--intel: #55C8F2`, `--intel-soft: rgba(85,200,242,.13)`, `--intel-line: rgba(85,200,242,.4)`** | **new** |
| `--color-intelligence-muted` `#163442` | none | `--intel-soft` | new |
| `--color-warning` `#e8b45b` | `--warn` `#E8B75A` | keep | no |
| `--color-warning-muted` `#3a3020` | `--warn-soft` | keep | no |
| `--color-accent` `#78aaff` | `--info` `#69A9E8` | keep `--info` as the blue for links, focus and active controls | no |
| (not in the pack) | `--gold` `#D6AA55` | keep: brand, current page, selected row, the one key figure, primary button | no (see decision D1) |
| (not in the pack) | `--q3` `#0070dd`, `--q4` `#a335ee` | **`--q3: #4A9DF8`, `--q4: #C27BF5`** for text; the game's exact values stay available as `--q3-game`, `--q4-game` for non-text marks | **yes** (decision D3) |

### Every value that would change

| Token | Now | Proposed | Why |
|---|---|---|---|
| `--text-3` | `#657386` | `#8290A2` | Placeholder and disabled text. Now 3.50 on `--panel`, 3.76 on `--bg-2` |
| `--down` (and its two tints) | `#F06464` | `#F57878` | Now 4.26 on `--raised-2` (button hover) and 4.18 on its own tint over `--raised` |
| `--q3` | `#0070dd` | `#4A9DF8` | Rare item names: now 3.51 on `--panel` |
| `--q4` | `#a335ee` | `#C27BF5` | Epic item names: now 3.46 on `--panel` |
| `--intel` family | none | `#55C8F2` | New: market-intelligence colour required by the pack |
| `--gold-soft-2` | literal `rgba(214,170,85,.24)` at `app.css:27, 184` | token | Removes 2 of the 8 colour literals |

No other value changes. The addon palette (`addon/GoldIntel/Style.lua` `ui.C`) must receive the same `bad` and `dim`
values in the same release so the two stay equal.

### Measured contrast of the proposed set

Text tokens on each surface (bold = below 4.5):

| Token | `--bg` `#0B0E13` | `--bg-2` `#11161E` | `--panel` `#171D27` | `--raised` `#1D2531` | `--raised-2` `#253040` |
|---|---|---|---|---|---|
| `--text` `#E8EDF4` | 16.43 | 15.42 | 14.38 | 13.11 | 11.33 |
| `--text-2` `#9AA7B7` | 7.90 | 7.42 | 6.92 | 6.31 | 5.45 |
| `--text-3` `#8290A2` (new) | 5.95 | 5.58 | 5.20 | 4.75 | **4.10** |
| `--gold` `#D6AA55` | 8.97 | 8.42 | 7.85 | 7.16 | 6.18 |
| `--up` `#35C98B` | 9.09 | 8.54 | 7.96 | 7.26 | 6.27 |
| `--down` `#F57878` (new) | 7.22 | 6.77 | 6.32 | 5.76 | 4.98 |
| `--warn` `#E8B75A` | 10.45 | 9.81 | 9.14 | 8.34 | 7.21 |
| `--info` `#69A9E8` | 7.77 | 7.29 | 6.80 | 6.20 | 5.36 |
| `--intel` `#55C8F2` (new) | 10.06 | 9.44 | 8.80 | 8.03 | 6.94 |
| `--silver` `#C3CAD5` | 11.72 | 11.00 | 10.25 | 9.35 | 8.08 |
| `--copper` `#D2935C` | 7.43 | 6.97 | 6.50 | 5.93 | 5.12 |
| `--violet` `#B79AF2` | 8.21 | 7.71 | 7.18 | 6.55 | 5.66 |
| `--teal` `#5FC4CE` | 9.46 | 8.88 | 8.28 | 7.55 | 6.52 |
| `--orange` `#EE9A5B` | 8.66 | 8.13 | 7.58 | 6.91 | 5.97 |
| `--q0` `#9d9d9d` | 7.13 | 6.69 | 6.24 | 5.69 | 4.91 |
| `--q1` `#ffffff` | 19.33 | 18.14 | 16.92 | 15.43 | 13.33 |
| `--q2` `#1eff00` | 14.14 | 13.27 | 12.37 | 11.28 | 9.75 |
| `--q3` `#4A9DF8` (new) | 6.88 | 6.45 | 6.02 | 5.49 | 4.74 |
| `--q4` `#C27BF5` (new) | 6.85 | 6.43 | 6.00 | 5.47 | 4.73 |
| `--q5` `#ff8000` | 7.68 | 7.21 | 6.72 | 6.13 | 5.29 |
| `--skill-orange/yellow/green/grey` | 7.74 / 13.23 / 8.13 / 7.13 | | 6.78 / 11.58 / 7.11 / 6.24 | | 5.34 / 9.12 / 5.61 / 4.91 |

Rule that follows from the one bold cell: `--text-3` is never used on `--raised-2` (a hovered button is never disabled
or a placeholder, so this does not occur today).

Coloured text on its own tint (tint composited over the surface):

| Text on tint | over `--bg` | over `--panel` | over `--raised` |
|---|---|---|---|
| `--gold` on `--gold-soft` | 7.19 | 6.06 | 5.49 |
| `--up` on `--up-soft` | 7.44 | 6.27 | 5.68 |
| `--down` on `--down-soft` (new value) | not computed | 5.21 | 4.74 |
| `--warn` on `--warn-soft` | 8.36 | 7.03 | 6.36 |
| `--info` on `--info-soft` | 6.45 | 5.44 | 4.93 |
| `--intel` on `--intel-soft` (new) | 8.08 | 6.78 | 6.13 |
| `--text` on `--gold-soft` (selected row) | | 11.10 | |

Non-text: focus ring `--info` 5.36 to 7.77 on all surfaces (needs 3). `--border` is 1.23 to 1.54 against surfaces: fine
for separators, which are decoration, but **an input's edge must not rely on `--border` alone**; inputs already have a
different fill (`--bg-2`) from their panel, and that must stay.

Existing tokens that fail today (flagged): `--text-3` (all surfaces), `--q3` and `--q4` (4.01 and 3.96 at best, on `--bg`),
`--down` on `--raised-2` and on its tint over `--raised`. Existing rules that fail through opacity:
`tr.t-deemph td { opacity: .66 }`, `button:disabled { opacity: .5 }`, `.card.t-deemph`/`.metric.t-deemph { opacity: .78 }`
(for example `--text-2` at .66 on `--panel` = 3.78; `--down` at .66 = 3.04).

## Colour meaning (one job per colour; never colour alone)

| Colour | Token | Means | Always accompanied by |
|---|---|---|---|
| Emerald | `--up` | profit, positive ROI, rising price, success | `+` sign or ▲, or the word |
| Red | `--down` | loss, negative ROI, falling price, error, destructive | `−` sign or ▼, or the word |
| Cyan | `--intel` | market intelligence: price-history lines, market series in charts, analysis badges, depth bars | a legend label |
| Amber | `--warn` | caution, volatility, stale or unverified data | the word ("stale", "check") or a square marker |
| Blue | `--info` | links, focus ring, active and interactive control states, "estimate" tag | underline on hover, ring shape, the tag text |
| Gold | `--gold` | brand, current page, selected row, the single key figure of a view, the primary button | position marker (nav bar, row edge), weight |
| Greys | `--text`, `--text-2`, `--text-3` | content, labels, placeholder/disabled | |
| Game colours | `--q*`, `--skill-*`, `--silver`, `--copper` | item quality, recipe difficulty, coin parts: data, not UI state | the item name / coin letter |

Gold is never used for a zero, a loss, or a chart's market line. Estimates are blue (`tag-est`), recorded results
emerald (`tag-act`), as today.

## Typography

- **No web-font downloads.** The app is local and must work offline; third-party font hosts are not allowed, and
  bundling Inter, Geist or IBM Plex is a new asset for a small gain. Keep a system stack, with those families first so
  they are used when the user has them installed:
  `font-family: Inter, "IBM Plex Sans", system-ui, -apple-system, "Segoe UI", Roboto, "Helvetica Neue", sans-serif;`
- Monospace only for identifiers, SQL and debug output: `ui-monospace, SFMono-Regular, Menlo, Consolas, monospace`.
- `font-variant-numeric: tabular-nums` stays on `body`, form controls, `table` and chart text (measured: no numeric
  element without it). Add `font-feature-settings: "tnum" 1, "zero" 0` only if a chosen font needs it.
- Scale (existing tokens, plus one): `--fs-10: 10.5px` (table and panel heads only), `--fs-11` 11, `--fs-12` 12,
  `--fs-13` 13 (body), `--fs-15` 15, `--fs-18` 18 (page title, metric), `--fs-22` 22 (the one key figure). Remove the
  stray 10, 14 and 16 px sizes.
- Weights: 400 body, 600 labels and headings, 650 figures. No italics except `no data`.
- Uppercase with letter-spacing is limited to three places: table headers, panel headers, the account strip labels.
  Metric labels, ladder heads and plan kinds move to sentence case at `--fs-11`.
- Line height 1.4 body; notes 1.5 with a maximum line length of about 80 characters (`max-width: 72ch` on `.note`).

## Spacing

`--sp-4`, `--sp-8`, `--sp-12`, `--sp-16`, `--sp-24` stay; add `--sp-2: 2px` and `--sp-6: 6px` because 2 and 6 px are
already the most-used gaps (6 px: 11 rules). Values 3, 10, 14, 18 and 28 px snap to the nearest step. Panel padding
12, gap between panels 12, page padding 16 (8 below 760 px). Table cell padding 5 × 10; compact rows are the default.

## Surfaces and borders

| Level | Token | Used for |
|---|---|---|
| 0 | `--bg` | page, account strip |
| 1 | `--bg-2` | sidebar, top bar, input fill, table detail rows |
| 2 | `--panel` | panels, tables, metric tiles |
| 3 | `--raised` | buttons, popovers, modal, tooltips |
| hover | `--hover` (rows, links), `--raised-2` (buttons) | |

- One container: the panel. No panel inside a panel; inside a panel use a stat strip, a table or a rule (`hr`).
- Borders are 1 px `--border`; hover `--border-2`. No shadows except the drawer and modal scrim.
- Radius: `--r-8` panels and modals, `--r-6` controls, new `--r-3: 3px` chips, tags and bars, 999 px pills only.
- No gradients, no blur (except streamer mode), no glow.

## Buttons

| Level | Class | Look | Use |
|---|---|---|---|
| Primary | `button.primary` | gold text on `--gold-soft`, `--gold-line` border | the one main action of a panel or form (Apply, + Cart, Save) |
| Secondary | `button` | `--text` on `--raised` | everything else |
| Quiet | `button.quiet` (today `.csv-btn`, `.icon-btn`, `.upd-button`) | transparent, `--text-2` | table tools, icons |
| Destructive | `button.danger` | `--down` text, `--down-line` border | confirm button of destructive dialogs (defined today, used nowhere) |
| Toggle | `.chip` / `.seg button` with `aria-pressed` | on = `--raised` fill + `--text`; gold only for the strategy chips | filters and ranges |

Rules: at most one primary per panel; `.pill-button` and `a.btn` fold into these; heights 28 px in bars and 30 px in
forms; minimum target 24 × 24 px (info dots and CSV buttons grow their hit area with padding, not their glyph).

## Tables

- Numbers right-aligned, tabular; money through `money()`; signed values through `pnl()`; missing values `n/a` or
  `no data` with the reason in the tooltip, never 0.
- Header: `--fs-10` uppercase, sticky, sortable headers are focusable and carry `aria-sort`.
- Row hover `--hover`; selected `--gold-soft` with a 2 px gold edge; clickable rows are focusable and open on Enter.
- First column (the item or the name) is the identity column: left-aligned, `--text`, may be sticky on narrow widths.
  The action column is sticky on the right and must not cover data columns at 1440 px.
- Trust: compact badge in tables (confidence word + age, "+N" for further flags, full text in the tooltip); the full
  badge in side panels and metric tiles. Flags shared by every row are stated once above the table.
- Stale rows: a 2 px amber left edge and the "stale" flag at full contrast; figures in `--text-2`. No opacity on text.
- Each table has an accessible name (`aria-label` from its panel title).
- The page's main table fills the window height (`calc(100vh - offset)`) so its header stays visible; secondary
  tables keep the 560 px cap.
- States: `loading()`, `emptyState(title, hint)` with the next step, `errorBox()`, `staleState()`: always the
  components, always inside the panel.

## Charts

| Element | Rule |
|---|---|
| Market price / market value line | `--intel` (cyan). Today it is gold (`--c1`) |
| Second market series (minimum, other house) | `--text-2` (neutral light grey), then `--violet`, `--teal`. Stage 9 tried `--info` and dropped it: next to the cyan market line the two blues could not be told apart in a screenshot |
| The user's own series (balance, own price, buy limit, last value line) | `--gold` |
| Profit / income, rise | `--up`; candles hollow |
| Loss / expenses, fall | `--down`; candles filled |
| Forecast | dashed line + band in `--violet`, labelled "Forecast (80% range)" and "estimate" |
| Volume / units listed | `--text-2` at 28% |
| Caution marks (stale region, low-confidence hours) | `--warn`, or reduced opacity with a legend entry |
| Axes and grid | `--border`; labels `--text-2` 11 px tabular |

Proposed series order: `--c1: var(--intel); --c2: var(--gold); --c3: var(--up); --c4: var(--violet); --c5: var(--down); --c6: var(--teal)`.
This changes line colours in every `lineChart` and is decision D2.

Never colour alone: every series has a legend entry with a line or box sample; rise and fall differ in fill as well as
colour; the tooltip names each series. Every chart has axis labels with units (g/s/c or a count), a range control
where history allows, a crosshair tooltip, and an explicit state when there is too little data ("needs 2+ points")
instead of a single dot. Gaps in data are drawn as gaps. Charts never smooth, interpolate or extend observed data;
anything modelled is dashed and tagged "estimate".

## Navigation

- Sidebar: section labels `--fs-10` uppercase `--text-2`; links 30 px, `--text-2`; hover `--hover` + `--text`;
  current page `--gold-soft` fill, gold text, 3 px gold bar on the left edge and `aria-current="page"`.
- Page tabs: underline tabs, current = `--text` + 2 px gold underline + `aria-current`. One tab row per page; a second
  level inside a page uses the segmented control, not a second underline row.
- Top bar: finder, house, freshness pill, Alerts, Settings. It must wrap or shrink, never overflow.
- Routes and the `NAV` structure are fixed; new pages enter as tabs of existing entries.
- A "Skip to content" link is the first focusable element.

## Interaction states

| State | Rule |
|---|---|
| Hover | rows and links `--hover`; buttons `--raised-2` + `--border-2`; 120 ms; no movement |
| Focus-visible | 2 px `--info` outline, offset 1 px (inset 2 px on rows and headers). Never removed |
| Active / pressed | toggles show `aria-pressed="true"` with the "on" style; buttons darken to `--raised` |
| Selected | `--gold-soft` + gold edge (row), gold border (card) |
| Disabled | `--text-3` text on the control's normal fill, `cursor: default`, `aria-disabled`/`disabled`; no opacity. A disabled control that the user might want says why in its tooltip |
| Loading | `loading()` with the spinner; under reduced motion a still dot. Long loads say what is loading |
| Empty | `emptyState(title, hint)`: what is missing and the action that fills it ("Scan the auction house in game, then /gi save") |
| Error | `errorBox()` with `role="alert"`: what failed and what to do; form errors next to the field with `aria-invalid` |
| Stale | `staleState()` banner in amber with the age; stale rows as in Tables; a stale figure is never labelled live |
| Estimate vs actual | `estTag()` blue, `actTag()` emerald on every headline figure |

Motion: transitions on colour and border only (120 ms), the side-panel slide, the spinner, the live pulse. All off
under `prefers-reduced-motion` (already implemented for transitions, the slide and the pulse).

## Component reuse recommendations

| Do | Instead of |
|---|---|
| `panel(title, opts, body)`; make `card()` a wrapper that calls `panel()` | 197 separate `card()` layouts |
| `filterBar(field(...))` | 25 `class: "toolbar"` rows |
| `metric()` in a `metric-row` | `card()` + `.kpi` KPI tiles (Ledger, My Auctions, Portfolio) |
| `statStrip()` for 4+ small facts | grids of mini cards (item page top tiles) |
| `emptyState()`, `staleState()` | 45 hand-built `.empty` blocks |
| `tabBar()` for page-level, `.seg` for in-panel choices | hand-built `.tabs` |
| `pnl()` for every signed money value | hand-built `span.up/.down` + `money()` |
| a compact mode of `trustBadge()` for tables | the full badge in every row |
| label maps for every enum shown to the user | raw keys in cells |
| one popover for `info()` | `title`-only tooltips |
| new: `verdict()` block (signal, one-line reason, trust, stop conditions) built from existing pieces | each page composing its own header |

No new dependency, framework or build step is needed for any of this.

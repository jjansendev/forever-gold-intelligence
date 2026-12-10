# UI review, wave 3 (0.21.0 panels + UI stages 0-3 + new-field UI)

Reviewer: independent UI reviewer (`.claude/agents/ui-reviewer.md`). Date: 2026-12-09.
Code reviewed: `web/app.js`, `web/app.css`, `web/index.html` from the working copy (uncommitted UI work) on top of `git archive HEAD`.

## How this was tested

- Served from an export (`/tmp/rev/src`, working-copy `web/` and `core/` copied over HEAD) with a copy of `/tmp/perf/ui.db` on port 8841. External hosts were blocked in my own scripts.
- Project checks, run against that server:
  - `python3 tools/ui_contrast.py`: 0 failures.
  - `node tools/ui_smoke.js`: all checks ok, no console errors. It notes "no eligible best action in this database (drill-down not exercised)".
  - `node tools/ui_responsive.js`: 0 failures at 1440/1024/768/390. It reports inner horizontal scrollers and small targets, which are not counted as failures (for example events at 390: 99 targets under 24 px).
  - `node tools/ui_a11y.js`: 0 failures. Skip link, focus after navigation, side panel role and the first info dot all pass.
- My own Playwright scripts took full-page screenshots of desk, crafting, intel, settings, farming and item/9000001 at all four widths, and I looked at them.
- **Synthetic injection.** The sample DB cannot reach several states. On a blank `#view` I called the render functions with synthetic payloads through `page.evaluate`: `bestActionsView`, `postPriceCard` (cost unknown and cost known at a loss), `demandNote` (churn plus slow decline), `farmingSessionsTable`, `farmAuditView`, `housesView`, `gapsView`, `breaksView`, `cooldownCraftsView` and `craftCatalogView`. These ran at 1440, 768 and 390. The values are invented for layout only.
- **House endpoints mocked.** `/api/houses/confirm` and `/api/houses/undo` were mocked with `page.route`, so no house state changed on any server.
- Below, "Browser-verified" means I saw it in a screenshot or measured it with Playwright. "Code-verified" means I read the code only.

---

## Critical

None found. No control that I tested failed to do what it says, and no estimate was shown as a recorded result.

---

## High

### H1. House Confirm can be done by accident: double-click opens two dialogs, and focus starts on "Confirm and move the data"
- **File / component:** `web/app.js` `houseChange()` (around line 7708), `housesView().actions` and `modal()` (line 1017).
- **Problem:**
  - "Confirm…" gives no busy state while the plan request runs. A double-click sends two plan POSTs and stacks two modals.
  - `modal()` focuses `button.primary`. For a confirm, that is "Confirm and move the data".
  - Pressing Enter once in the browser sent `{house, market, yes:true}`, and a second modal stayed open.
  - Confirm is also offered as the primary, focused action when the plan has `warnings` ("Check first: Only 2 supporting scans").
- **Why it matters:** This step moves a whole Blizzard house's snapshots into a market and changes every price the app shows. The brief asks for a deliberate second step. Today one stray Enter after a double-click is enough.
- **Recommended fix:**
  - In `actions()`, disable the button and show "Loading plan…" until `houseChange` resolves. Also guard `houseChange` with a per-house in-flight flag.
  - In `houseChange`, open the confirm dialog with focus on Cancel. Either add an option to `modal()` (for example `{ focus: "cancel" }`) or do not mark the confirm button `primary`, so Enter does not submit.
  - When `plan.warnings.length`, require an explicit tick ("I checked the warnings") before the confirm button is enabled.
- **Severity:** High.
- **Verification:** Browser-verified with a mocked endpoint: 2 modals after a double-click, focus on "Confirm and move the data", and one Enter produced a `yes:true` POST. To re-test, run Playwright `dblclick()` on `button[data-do=house-confirm]`, then `keyboard.press('Enter')`. Expect one modal, focus on Cancel, and no `yes:true` request.

### H2. Farming: two different "realised GPH" figures on one page contradict each other
- **File / component:** `web/app.js` farming route. The Rankings column `realized_gph` uses the local `realisedCell` (around line 4997). The Recorded sessions table uses `farmRealisedCell` (line 5039).
- **Problem:**
  - With the sample DB, Rankings shows Sample Marsh "Realised GPH (actual)" **2g 25s · 0% sold**, almost equal to the 2g 47s estimate.
  - Directly below, the Recorded sessions row for Sample Marsh says "no sales data: no auction sale mail has been recorded, so only the estimate is shown".
  - Arathi Highlands shows a realised value in both tables, but in different styles: Rankings has no ACTUAL tag, Sessions does.
- **Why it matters:** These are the "actual vs estimate" numbers the wave was built to separate. The same session is "realised 2g 25s/h" in one table and "no realised figure" in the other. A coin-only figure next to "0% sold" reads as if the loot sold.
- **Recommended fix:**
  - Use one definition in both places. Either Rankings uses the session-level `gph.gph_realised_so_far` rule (null with `realised_note` when no sale mail exists), or Sessions shows the coin-only figure too, labelled "coin only so far".
  - Render both with the same cell (`farmRealisedCell`, with `actTag`).
  - When `sold_share === 0`, show "coin only (no sales yet)" instead of "· 0% sold".
- **Severity:** High.
- **Verification:** Browser-verified in `farming-1440.png` with the real sample DB. To re-test, load `#/farming`, compare the Rankings row and the Sessions row for the same zone, and check that both show the same state.

### H3. SPECULATIVE and STALE look the same
- **File / component:** `web/app.js` `speculativeBanner()` (line 3639), `breaksView()` note (line 3678) and `staleState()` (line 1009). All use `.state.stale`. `web/app.css` `.state.stale`.
- **Problem:**
  - On `#/intel` with real data, the Price gaps panel stacks two identical amber boxes. One says "SPECULATIVE estimate…" and the other says "Stale: the newest snapshot is from 2 d ago".
  - The structural-break explanation uses the same amber stale box.
  - These are three different meanings (an assumption about others' behaviour, data age, and a market regime) with one appearance.
- **Why it matters:** The brief asks that speculative, unknown and stale states be visibly distinct. Users learn to skim a repeated amber box, so one of the warnings is lost.
- **Recommended fix:**
  - Add `.state.speculative` using the existing `--intel` / `--intel-soft` tokens (they already pass contrast in `ui_contrast.py`), and use it in `speculativeBanner()`.
  - Use `.state.info` (`--info`) for the structural-break basis note.
  - Keep `.state.stale` (`--warn`) only for age.
  - Optionally put a leading word or icon in each ("Speculative", "Stale", "Regime change") so the meaning does not rely on colour.
- **Severity:** High.
- **Verification:** Browser-verified in `intel-1440.png` (real data) and the injected gaps/breaks screenshots. To re-test, check that the computed `border-left-color` and `background` of `[data-speculative]` differ from `.state.stale`.

### H4. Info popovers do not appear when Tab scrolls the dot into view
- **File / component:** `web/app.js` `InfoTip.init()` (lines 89-102).
- **Problem:** `focusin` shows the popover. The browser then scrolls the focused dot into view, and the capturing `scroll` listener calls `hide()` immediately.
- **Why it matters:** Sighted keyboard users get no text for any info dot below the fold. `ui_a11y.js` only tests the first dot, which is already in view, so the check passes.
- **Recommended fix:**
  - In the scroll handler, re-position instead of hiding when `this.anchor === document.activeElement`. Call `show(this.anchor)`, or hide only if the anchor has left the viewport.
  - Or ignore scroll events for about 100 ms after a `focusin`.
  - Extend `tools/ui_a11y.js` to Tab to a dot below the fold.
- **Severity:** High.
- **Verification:** Browser-verified with real Tab presses on `#/settings`: 8 info dots reached, popover shown for 6. The two misses were the dots that needed a scroll. To re-test, Tab through `#/settings` and check that `.info-pop` is not hidden whenever `document.activeElement.matches('.info')`.

### H5. At 390 px, the decision columns of Best actions and the house actions are off-screen with no cue
- **File / component:** `web/app.js` `bestActionsView()` (table `best-actions` with `stickyLast`, and `leftOut()` for "Not recommended"), `housesView()` (table `houses-map`) and `farmingSessionsTable()`.
- **Problem:**
  - Best actions at 390 shows only "Action and why" and the sticky Cart/Open column. Score, Expected profit, Worst likely, Days and Spend are all behind a horizontal scroll.
  - The "Not recommended" table shows name and profit, but its **Why not** column, the whole point of that list, is off-screen. Rows are tall because the hidden column wraps.
  - In the Blizzard houses table, Confirm/Undo is two scroll-widths to the right.
- **Why it matters:** On a phone, users see a list of trades with a Cart button and no figures or reasons. That invites acting without the numbers.
- **Recommended fix:**
  - Under `@media (max-width: 600px)`, render these tables as stacked cards (label: value pairs), or move the key figures into the first cell, which already holds the stop line. For example: `Score · Exp. profit · Worst likely` as a `.sub` line in the `name` column render, shown only on narrow widths with a `.narrow-only` class.
  - For `best-ineligible`, put "Why not" second, after Trade.
  - For `houses-map`, put the action column first, or make it sticky (`stickyLast` already exists).
- **Severity:** High.
- **Verification:** Browser-verified in `inj-inj-best-390.png`, `desk-best-390.png` (real data) and `inj-inj-houses-390.png`.

### H6. Trading Desk shows a craft as the top opportunity while Best actions says nothing is recommended
- **File / component:** `web/app.js` desk: the Best opportunities board, the "Your plan" card (Best crafting) and `bestActionsPanel()`.
- **Problem:** With the sample DB:
  - Best opportunities ranks Sample Healing Potion first with an Open button.
  - Your plan lists it as Best crafting.
  - Best actions, just below, says "No action is recommended right now. Every profitable row fails a gate", and lists Sample Healing Potion under Not recommended.
  - Nothing on the board row says that it fails the gates.
- **Why it matters:** The same screen gives two opposite instructions. CLAUDE.md asks for clear, actionable, risk-adjusted recommendations.
- **Recommended fix:**
  - Mark board rows and plan entries that are in `best.ineligible` with a `pill warn` "fails a gate" chip. Its title should give the reasons, and the chip should link to the Best actions panel.
  - Or put Best actions above the board and label the board "All opportunities (unfiltered)".
- **Severity:** High.
- **Verification:** Browser-verified in `desk-1440.png` and `desk-best-390.png`.

---

## Medium

### M1. The house dialog has no focus trap, no accessible name, and does not restore focus
- **File / component:** `web/app.js` `modal()`.
- **Problem:**
  - Tab moved from "Undo it" to `BODY`, then to the skip link and the sidebar, behind an `aria-modal="true"` dialog.
  - The `form[role=dialog]` has no `aria-labelledby` pointing at its `h3`.
  - `done()` does not return focus to the button that opened the dialog.
- **Why it matters:** This is a keyboard and screen-reader problem on the app's most consequential dialog (and on all others, since they share `modal()`).
- **Recommended fix:**
  - Give the `h3` an id and set `aria-labelledby`.
  - Trap Tab and Shift+Tab inside `.modal`. Set `inert` on `#shell` while it is open.
  - Store `document.activeElement` on open and `.focus()` it in `done()`.
- **Severity:** Medium.
- **Verification:** Browser-verified (Tab order logged: `IN:Undo it | OUT:BODY | OUT:A:Skip to content…`). Focus restore is code-verified.

### M2. "Best price to post" recommends a price that loses money without saying so
- **File / component:** `web/app.js` `postPriceCard()`.
- **Problem:** With `cost_known` and every candidate negative, the card is still titled "Best price to post". It shows "Profit ▼ −1g 20s" and "Profit a day: no data", with no statement that posting loses money at every price.
- **Why it matters:** It reads as a recommendation to post at a loss.
- **Recommended fix:** If `known && best.profit < 0`, render a `.state.bad` box: "At every price below, this loses money after the AH cut and your cost. Consider not posting, vendoring, or waiting." Rename the first figure to "Least loss at".
- **Severity:** Medium.
- **Verification:** Browser-verified by injection (`inj-inj-post2-1440.png`).

### M3. Speculative and flagged profits are coloured like real profits
- **File / component:** `web/app.js`:
  - `gapsView()`, column `profit_if_resold_at_next`, which uses `pnl()`.
  - `craftCatalogView()`, `profit` on `suspect_margin` rows.
- **Problem:**
  - The resale-at-next-price assumption shows a green "▲ +1g 80s", identical to verified profit columns elsewhere.
  - A row flagged "too good to be true? check" (950% ROI) still shows a full-strength green "+90g". Only a faint row tint marks it.
- **Why it matters:** Colour and arrow are the strongest cues in the table, and they say "profit" for numbers the app itself calls speculative or suspect.
- **Recommended fix:**
  - Render these with a neutral/muted variant, for example `pnl(v, { muted: true })` or `h("span", { class: "speculative-val" }, money(v))`, styled `color: var(--text-2)` with a dotted underline.
  - For `suspect_margin` rows, add `.flagged td.num { opacity: .6 }` in `app.css`, or strike the figure.
- **Severity:** Medium.
- **Verification:** Browser-verified by injection (`inj-inj-gaps-1440.png`, `inj-inj-cat-1440.png`).

### M4. An expired Best action keeps its rank and full visual weight
- **File / component:** `web/app.js` `bestActionsView()`.
- **Problem:**
  - A row whose `stops.expires.expired` is true stays at #2 with full-strength numbers and an Open button. Only the small "data expired: rescan" text marks it.
  - The trust badge does not dim it, because `trustDeemph()` only checks the `stale` / `diverging` flags, and `trustOfAct` never adds `stale`.
- **Why it matters:** The app tells the user to rescan before acting, but the row is presented exactly like an actionable one.
- **Recommended fix:**
  - In `trustOfAct`, push `"stale"` into `flags` when `r.stops.expires.expired`. That gives the existing `t-stale` de-emphasis.
  - Add `rowClass: (r) => r.stops?.expires?.expired ? "expired" : ""` with lowered opacity.
  - Replace Cart/Open with "Rescan first" for expired rows.
- **Severity:** Medium.
- **Verification:** Browser-verified by injection (`inj-inj-best-1440.png`).

### M5. The score is formatted as money, so it looks like a gold amount
- **File / component:** `web/app.js` `scoreFigure()`.
- **Problem:** "Score* 4g 12s 30c a day" uses the same gold/silver/copper styling as "Expected profit". It is a risk-adjusted ranking number (certainty-equivalent ÷ time × data quality), not money that will arrive.
- **Why it matters:** Users will read 4g 12s a day as a promised income. The header tip says otherwise, but only on hover.
- **Recommended fix:** Render score in `money(..., { short: true })` inside a neutral span (`class: "score-val"`, `color: var(--text-2)`), and prefix it with "≈". Or show a unitless rank index, with the money-per-day equivalent only in the drill-down.
- **Severity:** Medium.
- **Verification:** Browser-verified by injection.

### M6. Drill-downs open inside a 560 px inner scroller
- **File / component:** `web/app.css` `.table-wrap { max-height: 560px }`, used by `table()` with `detail`. Affects the Best actions drill-down and the farming session audit (`farmAuditView`, which nests three more `.table-wrap` scrollers).
- **Problem:** Opening the #1 Best action pushed #2 out of the visible area of the inner scroller. The audit puts scrollers inside a scroller.
- **Why it matters:** Users lose their place, and nested scroll areas are hard to use with a trackpad, by touch or by keyboard.
- **Recommended fix:** When a table has an open `tr.detail`, drop the cap: `.table-wrap:has(tr.detail) { max-height: none; }`. Or pass `opts.noMaxHeight` for `best-actions` and `sessions`.
- **Severity:** Medium.
- **Verification:** Browser-verified (`inj-best-open-1440.png`: only row #1 visible after opening).

### M7. Wide tables are clipped even at 1440
- **File / component:**
  - Desk Best opportunities: the Spend column cut under the sticky Open column.
  - Recorded sessions: Projected, Loot, Match and Priced columns hidden off to the right.
  - Supply in/out ("Net supply (gold" cut) and Dips ("Back to avg" cut).
  - Farming Rankings Type column: raw enum `metal_ston…`.
- **Problem:**
  - The 0.21 Projected column, one of the three GPH figures the wave introduced, is not visible at 1440 without an inner horizontal scroll.
  - The realised note ("no sales data: no auction sale mail…") wraps to 5 lines inside a numeric cell, making every row about 70 px tall.
- **Why it matters:** The three-GPH comparison is not visible side by side on a desktop. The clipped headers read as broken.
- **Recommended fix:**
  - In `farmingSessionsTable` add `hide: ["item_value", "est_ah_fees", "gph_raw", "item_value_priced_share"]` by default (the column picker can restore them).
  - Render `farmRealisedCell`'s null state as a short "none yet" with the full `realised_note` in an `info()`.
  - Map `category` to words, as is done for `FARM_RULE`.
  - Add a right-edge fade on `.table-wrap` when `scrollWidth > clientWidth`.
- **Severity:** Medium.
- **Verification:** Browser-verified (`farming-1440.png`, `desk-1440.png`, `intel-1440.png`, `inj-inj-farm-1440.png`).

### M8. The Shared data pipeline card repeats the error and gives two different check times
- **File / component:** `web/app.js` `pipelineHealthView()`.
- **Problem:**
  - The header says "checked just now", while the strip says "Last check 7 min ago [error]".
  - The same failure text appears twice: once in `.health-advice` and again as the `sync.error` flag under the strip.
  - "Integrity **0 open**" is shown in bold, like a known good value, while the manifest was never downloaded.
- **Why it matters:** Mixed messages on a health panel make users doubt all of it. Calling an unknown "0 open" contradicts the card's own rule that unknown is not fine.
- **Recommended fix:**
  - Label the header time "status computed …", or drop it.
  - Skip the `sync.error` flag when `reasons` already contains it.
  - Show Integrity as `noData()` when `man.validation` is not valid or not known.
  - Capitalise each reason, as `demandNote` already does with `.replace(/^./, …)`.
- **Severity:** Medium.
- **Verification:** Browser-verified (`set-Shared-1440.png`, real data with the network blocked).

### M9. Chips and states explained only by `title`
- **File / component:** `web/app.js`:
  - `demandNote()`: the "relisting suspected" chip.
  - `gapsView()`: the status pill.
  - `demandJumpsView()`: the price pill.
  - `postPriceCard()`: muted "Days to sell" values over the limit.
  - `farmProjectedCell()`: the "–" with its reason.
- **Problem:** The explanation is only in a `title` on a non-focusable `span`, so keyboard and touch users cannot read it. The over-limit days value differs from the others only by colour.
- **Why it matters:** These are the new trust signals of this wave. Hover-only text hides them on mobile.
- **Recommended fix:**
  - Use the existing `info(text)` dot next to the chip, or give the chip `tabindex: 0` and a `data-tip` so `InfoTip` handles it (after H4 is fixed).
  - For over-limit days, add the text "(over limit)" or a `*`.
- **Severity:** Medium.
- **Verification:** Browser-verified by injection (`inj-inj-demand-1440.png`, `inj-inj-post-1440.png`). Focusability is code-verified.

---

## Low

- **L1. Post-price "Revenue a day" has no estimate tag.** `postPriceCard()`: "Revenue (not profit)" carries `estTag()`, but "Revenue a day" and "Profit a day" do not. The empty figure says "no data" in the KPI but "n/a" in the table. Fix: add `estTag()` and use one empty word. Browser-verified by injection.
- **L2. No empty state when there is no post price.** `renderItem` (line 2412): `d.post_price ? postPriceCard(...) : null` silently omits the card. item/9000001 had no card at all. Fix: a short card that says why there is no post price (the payload's `why`, or "no current listings"). Browser-verified.
- **L3. The stale Price gaps panel still draws two empty sections.** `gapsView()`: when `d.stale`, it renders both "Persistent (0)" and "New (0)" headings with "No data yet" after saying no gaps are listed. Fix: return early after the stale banner and the basis. Browser-verified (real data).
- **L4. Jargon in the Best actions empty state.** `bestActionsView()` empty state says "(see ineligible)", but the section is called "Not recommended". Fix: change the payload's `empty_reason`, or post-process it to "see Not recommended below". Browser-verified.
- **L5. Capital age is not flagged.** `bestActionsView()` shows "Gold counted … observed 2 d ago" as plain text. When `cap.observed_at` is older than `STALE_PANEL_MS`, use `staleState()` or a warn class. Browser-verified.
- **L6. The House Confirm/Undo buttons are plain.** `housesView().actions`: "Undo…" is a default button with no `danger` hint until the dialog. Consider `class: "danger-ghost"` on Undo, so the irreversible-feeling action is recognisable. Code- and browser-verified.
- **L7. Small targets.** `ui_responsive.js` reports many targets under 24 px (events at 390: 99; settings: 22-23). This is accepted under D12, but the new panels add more (pager buttons, `details` summaries, trust badges). Browser-verified (tool output).
- **L8. The post-price table spreads across full width.** `postPriceCard` stretches a 4-column numeric table across 1200 px, which makes values far apart and hard to scan across. Fix: `max-width: 720px` on `#postprice`'s wrap. Browser-verified by injection.

---

## Verified OK (browser, unless noted)

- **Revenue vs profit.** The post-price card labels revenue as revenue when the cost is unknown ("Revenue (not profit)", "Revenue/day*", plus an explicit note). Seen with injection.
- **Cooldown crafts.** No profit is shown for incomplete recipes, and the "never counted as zero" note is present. Seen with real data.
- **Farming GPH labels.** Estimated and Projected carry ESTIMATE tags and Realised carries ACTUAL. Only the cross-table inconsistency (H2) remains.
- **Keyboard.** Best actions row drill-down opens and closes with Enter (`aria-expanded` toggles). Clicking the in-row "+ Cart" button does not toggle the drill-down.
- **Undo dialog.** It opens with Cancel focused, its action is styled `danger`, and Enter does not submit it, because it has no primary button.
- **Project checks.** Skip link, focus to `h1` after navigation, contrast tokens and rendered-text contrast all pass the project's own checks. There were no console errors on any route.

## Not tested

- Reduced motion: the `@media (prefers-reduced-motion)` block exists (code only).
- Screen-reader output.
- Real Blizzard house confirm/undo against a server (it was mocked).
- Best actions with a real eligible action (none in the sample DB; injected instead).
- The structural-break note on a real item page.
- Light theme.

# Tab-by-tab bug audit, December 2026

Six read-only audits of snapshot 2f28d50: every app page (appA: overview/info/settings, appB: trading,
appC: crafting/money/cart), the addon (gameA: core pages, gameB: tabs and panels) and app ⇄ game parity.
96 findings (1 High, 29 Medium, the rest Low/Info); ~90 distinct after de-duplication.

## Remediation (merged to main, 0.14.1 → next release)
| Batch | Theme | Result |
|---|---|---|
| A | Money decisions / data loss | All 16 fixed, plus APPB-012 and APPC-017 |
| B | Item variants, cart-line identity | All fixed (APPB-005..009, 016, APPC-008, PAR-004..006, GAMEA-007, GAMEB-012) |
| C | Stale data, clocks, saved state, tooltip parity | All fixed |
| D | Controls and everything else | 52 of 57 fixed |

Every fix has a regression test that fails without it. Gates after the final merge: pytest 1665 passed /
2 skipped, addon 447 passed, ruff clean, mypy 329 (baseline), API docs and version checks OK.

## Not fixed / partial
- APPB-001: resale switches to today's value when the 14- or 30-day trend is below −15%; a slower decline
  is not caught (docs/RISKS.md).
- APPA-016: the shortage watch is pre-built in the background; not profiled further.
- APPC-016: Crafting first load on a big database is documented only (the query is per user).
- APPC-021 (third bullet): fixed in 0.14.2 — the Shopping List uses what your characters at the house hold ("Use what I hold").
- GAMEA-011 part 3: mock badge widths — would change many existing tests' layout.
- Blizzard bonus-id (`bz:`) variants can't be read from an in-game item link: in game they are separate
  lines but buy any listing of the item under the line's limit, as before.

In-client checks: docs/RELEASE_CHECKLIST.md C-63..C-76.

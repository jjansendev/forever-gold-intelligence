# Blizzard house mapping: evidence, promotion, merge, undo

Blizzard's Forever auction API numbers its houses (15 in a region: 5 "Alliance Auction House", 5 "Horde Auction House",
5 "Blackwater Auction House") and does not say which ruleset a number belongs to (`docs/RISKS.md` R2, release check N2).
Gold Intel therefore stores every house as a **provisional** market (`forever.us.house-113`) and files it under one of
your markets (`forever.us.pvp.horde`) only on evidence from your own in-game scans, or when you say so. Nothing is merged
silently: every observation and every decision is a row in `house_audit`, and a merge can be undone.

Code: `core/goldintel/sources/house_match.py` (evidence, rules, service functions), `sources/house_merge.py` (the merge
and its undo), `markets.py` (house identity), `cli.py` (`houses`, `houses-confirm`, `houses-undo`). Tables: migration 19.

What each statement below is: **verified** = read in the code or tested; **measured** = computed on the shared data
repo's real snapshots with synthetic scans; **assumed / not verified** = listed again at the end.

## 1. Evidence

For every market of yours with complete addon scans, each scan is compared **once** with every candidate house:

- **Candidates** (verified, `_candidates`): the provisional houses of the same region whose *name* gives the same faction
  type as your market, plus the house already filed under it. The name is a constraint only: a "Horde Auction House" can
  be the Horde house of any ruleset. A house whose name gives no faction type is never a candidate.
- **Pairing**: the house's Blizzard snapshot closest to the scan, at most `WINDOW_MS` = 2 h away. A scan is judged once it
  is `SETTLE_MS` = 1 h old (the hourly snapshots around it have been published and imported), needs `MIN_LISTINGS` = 200
  listings on both sides, and is not recorded while no candidate has a snapshot in the window (it is tried again).
- **Overlap** (`overlap`): listings are (item with its variant, stack size, unit price). Both sides are multisets;
  `shared` = listings found in both, `overlap` = shared / the smaller side.
- **Best and runner-up**: candidates are ranked by overlap. Each row stores its rank, the number of candidates, the
  best *other* house, that house's overlap and the `margin` = overlap / max(runner-up overlap, 0.01).
- **Your own auctions**: `own_auction_track` holds the client's `auctionID` of each auction the addon saw you list. The
  snapshot rows carry Blizzard's auction id (`auction_ref` = `bz:<id>`). An auction of yours counts as found in a house
  only when the id **and** the item **and** the unit price agree. `own_checked` / `own_found` / `own_elsewhere` are stored.
  That the two ids are one id space is **assumed** (`market/calibration.py` already relies on it; no fixture or client
  session confirms it). The item-and-price condition makes a chance hit between unrelated id spaces implausible, and if
  the ids are not the same space, nothing is ever found and rule B simply never fires.

Verdict per (scan, house):

| Verdict | Meaning |
|---|---|
| `support` | first, overlap ≥ 30%, and ≥ 3× the runner-up |
| `unopposed` | first with ≥ 30%, but no other house was compared: says nothing about the other four |
| `ambiguous` | first with ≥ 30%, but the runner-up is too close (similar books) |
| `contradict` | overlap < 10%; or another house clearly won that scan; or your auction is in another house's snapshot and not in this one |
| `weak` | anything else: no information |

### Measured separation (real snapshots, synthetic scans)

Data: the shared repo's US houses 113 (Horde) and 116 (Blackwater), 12 hourly snapshots each, 220k–315k listings per
snapshot. A synthetic scan = 70% of a snapshot's listings, 5% of them re-priced up to 10% lower (undercuts). Four
scans, compared with later snapshots and decoys. **These are not in-game scans.**

| Compared with | Overlap (min – max) |
|---|---|
| the same house, same hour | 0.951 – 0.951 |
| the same house, 1 h later | 0.806 – 0.812 |
| the same house, 2 h later | 0.710 – 0.714 |
| the same house, 1 h later, scan only 25% complete | 0.823 – 0.830 |
| the same house, 11 / 14 / 16 h later | 0.233 / 0.174 / 0.148 |
| the other real house (116) | 0.031 – 0.036 |
| decoy: every price moved by up to ±1% | 0.140 – 0.156 |
| decoy: every price moved by up to ±3% | 0.081 – 0.095 |
| decoy: 20% identical listings, the rest ±3% | 0.305 – 0.320 |

So the true house within the window is at 0.71–0.81 and the only other real house at about 0.03: a factor of 20 or more.
What the table also shows: a snapshot outside the window drops under 30% (hence the 2 h window); a different book with
*similar prices* reaches 8–16% from coincidences on cheap items, and one sharing a fifth of the listings reaches 31%,
above `MIN_OVERLAP`. Overlap alone is therefore not proof; the margin over the runner-up and repetition are required.
The two real houses are of different faction types, so the table has **no measured pair of same-faction houses of
different rulesets**; the decoys stand in for that case.

## 2. Promotion rules (rule version 1)

A house is filed under your market automatically only when all of this holds (`pair_state`, `match_houses`):

- **Rule A:** at least `MIN_PAIRS` = 3 `support` scans that are independent (at least `MIN_GAP_MS` = 6 h apart) on at
  least `MIN_DAYS` = 2 distinct UTC days; **or Rule B:** at least one scan where an auction of yours was found in this
  house and in no other compared house, plus one overlap confirmation (overlap ≥ 30% and first, or within 10% of the
  first);
- no `contradict` row for the pair in the last `CONTRA_DAYS` = 14 days;
- only evidence from the last `EVIDENCE_DAYS` = 30 days and from after the pair's last undo or demotion counts;
- the market has no house yet, the house is not filed elsewhere, the region and the name's faction type fit;
- the house does not also have supporting evidence for another market of yours;
- you have not undone this pair (then only your confirmation puts it back).

Why these numbers:

| Threshold | Justification |
|---|---|
| overlap ≥ 0.30 | measured: true house 0.71–0.81 inside the window, unrelated house 0.03; 0.30 leaves room for a real scan being worse than the synthetic one (kept from the previous version) |
| margin ≥ 3× | measured: true / other real house ≈ 22×; a similar-price decoy at 0.31 against a true house at 0.81 is 2.6×, so a 3× margin refuses exactly the case overlap cannot decide |
| 3 scans, 2 days, 6 h apart | one snapshot can be a coincidence or a partial import; the same house 11–16 h later shares only 15–23% of its listings, so scans 6 h+ apart test mostly different listings, and two days rule out one unusual session |
| contradiction < 0.10 | between the unrelated house (0.03) and the true house (0.71+); 14 days so that one wrong-looking scan needs fresh evidence, not just the old |
| unopposed never counts | with one candidate there is no runner-up, and the rule is about being far ahead of it |
| rule B | an auction id with the same item and price in exactly one house identifies the house directly; one overlap confirmation guards against a wrong `own_auction_track.market_id` |

Thresholds are constants in `house_match.py`; a change bumps `RULE_VERSION`, which is stored on every audit row.

**After promotion.** New scans are still compared with the house's snapshots (now in your market). One contradicting
scan marks the mapping *disputed* (shown, nothing moved). `DEMOTE_CONTRA` = 2 independent contradicting scans in a row
take an **automatic** mapping out again (`demote`, the undo below). A mapping **you** confirmed is never taken out
automatically; it is shown as disputed until you undo it.

## 3. The merge, and why rows move

There is no read-time alias in Gold Intel: every reader (prices, demand, flips, the in-game file) takes one market id.
What exists is the write-time alias: `sources/blizzard.house_market` sends a house whose `market_alias` row is verified
to that market, so new snapshots and the repo's daily history are imported under your market. Keeping the mapping as an
alias only would therefore leave the house's existing rows behind and start a second history at the switch. The least
destructive design that keeps one continuous history is: re-key the rows, keep a backup row of everything replaced or
left out, record what was done, and be able to reverse it.

`house_merge.apply` (one `BEGIN IMMEDIATE` transaction; any error rolls everything back):

| Data | What happens | Undo |
|---|---|---|
| `ingest_batch`, `auction_observation` | re-keyed to your market; batch ids unchanged, so each model's "previous snapshot of this market and source" chain continues. A listing your market already holds from the *same* snapshot with identical content is not stored twice; one that differs refuses the merge | every `blizzard_api` batch of your market goes back (including those imported since: they are the house's) |
| `price_daily` | rows only the house has: re-keyed, `sources` untouched (`repo:blizzard_api` stays). A day both have: the importer's rule (`sources/hub.import_history`): your own row stays; between two Blizzard-only rows the one from more snapshots. Both rows of such a day go to `house_merge_backup` first | Blizzard-only rows go back; both backed-up rows are restored |
| days your scans and the house's snapshots both cover with raw rows | queued in `rekey_pending` inside the transaction and rebuilt from both sources afterwards (`sources` = `addon,blizzard_api`), exactly what every later day gets | your backed-up row is restored |
| `demand2_daily`, `supply_flow_daily`, `price_hourly` | built from Blizzard snapshots only, so your market normally has none: re-keyed. A row both have keeps yours (both backed up). Demand readers take the best source per day (`market/demand._best_per_day`), never a sum, so nothing is counted twice | all go back; backups restored |
| `watchlist`, `price_alert`, `portfolio_position`, `external_daily`, `external_fetch`, `data_quality_issue` on the provisional house | follow the house (each moved or left-out row is backed up) | moved rows go back if still there; left-out rows are re-inserted |
| `market_alias`, `character.home_market_id`, the provisional `market` row | alias → your market, verified; home markets repointed; the provisional market row removed (its content is in the decision's `detail`) | restored from `detail` |

Before anything is removed the number of backup rows written is compared with the number expected, and after the move
no row may remain under the provisional id; otherwise the transaction is rolled back. Applying an applied mapping, or
undoing one that is not applied, changes nothing and records nothing.

**Continuity** (tested in `test_house_merge.py`): one `price_daily` row per item and day from the house's first day to
today, demand totals equal to the house's before the merge, the next snapshot lands in your market and finds the
house's previous snapshot there.

**Limits of "exact" undo.** An undo right after a merge restores every table exactly (tested), except log entries the
rebuild wrote to `data_quality_issue` while merged. After days of use: daily prices built from both sources since the
merge are rebuilt per side from the raw rows still kept (Blizzard raw rows are kept about 4 days, yours about 10); older
mixed days stay in your market as they are. `opportunity_snapshot`, `deal_alert`, `community_*` rows of the provisional
house are not moved (caches and logs). On a database with the old wide unique index a clashing re-key fails and rolls
back instead of deleting.

## 4. Audit trail

`house_audit` (STRICT, never rewritten; `house_match.audit_trail(repo, house)` returns it newest first):

| Column | Content |
|---|---|
| `at`, `kind`, `actor`, `rule_version` | when; `evidence` \| `promote` \| `demote` \| `confirm` \| `undo` \| `reject`; `auto` \| `user`; the rules in force |
| `house`, `market_id` | `us:house:113`, your market |
| evidence rows | `scan_at`, `snapshot_at`, `mine`, `theirs`, `shared`, `overlap`, `rank`, `candidates`, `runner_up`, `runner_up_overlap`, `margin`, `own_checked`, `own_found`, `own_elsewhere`, `verdict` |
| decision rows | `detail` (JSON): `numbers` (rule met, supports, days, contradictions, own-auction matches, last overlap / runner-up / margin, and the full threshold set), `counts` (rows moved per table, rows both had, backup rows), the provisional market row, aliases, batch ids; for `undo` / `demote`: what went back, `reverses` = the decision undone |

`promote` and `demote` are automatic, `confirm` and `undo` are yours, `reject` records supporting evidence voided by a
contradicting scan. `house_merge_backup` holds the replaced / left-out rows of a merge (`audit_id`, table, side, op,
the whole row as JSON) until the undo that restores them.

## 5. What you see

- `python -m goldintel.cli houses`: every house with its status (`provisional`, `collecting`, `blocked`, `eligible`,
  `matched`, `confirmed`, `undone`, `matched_before_audit`), the candidate market, per candidate the scans, supporting
  scans and days, contradictions, own-auction matches, the last overlap and the runner-up, and **what is still missing**
  in words; then the rules.
- `houses-confirm <house> <market>` and `houses-undo <house>`: print what would move, the evidence warnings and the
  errors, and change nothing (exit code 2) without `--yes`. `<house>` is `us:house:113`, `forever.us.house-113` or `113`.
  A confirmation is refused when the region or the name's faction type does not fit or the market already has a house.
- Settings → Blizzard houses (setting `house_match`): per market the latest scan's candidates and the result
  (`collecting evidence: 2 of 3 scans on 1 of 2 days`, `no clear match yet`, `blocked: ...`, `matched ... -> ...`,
  `disputed by your latest scan`), plus `houses` with each house's status text.
- Service functions for an API and a Settings panel: `house_match.houses(repo)`, `confirm(repo, house, market, yes=)`,
  `undo(repo, house, yes=)`, `audit_trail(repo, house)`.

Until a house is filed under your market its prices stay under the provisional id, labelled provisional everywhere.
Expect two days of scanning before an automatic match; `houses-confirm` is the immediate route when you know your house.

## 6. Still to verify in the game client or on live data

| # | What | Why it matters | Where |
|---|---|---|---|
| 1 | One real in-game scan against the shared data: the true house's overlap, the runner-up's, on several days | every threshold above is justified with synthetic scans only | N2 (`docs/RELEASE_CHECKLIST.md`) |
| 2 | Whether the addon's scan rows match Blizzard's rows one to one, above all for commodities (the client may show commodity listings aggregated by price) | if not, the true house's overlap is lower than measured; nothing wrong is merged, but rule A may never fire | A2, N2 |
| 3 | Whether the client's `auctionID` (owned auctions) is the API's auction `id` | rule B and `market/calibration.py` depend on it | not on the checklist yet |
| 4 | Two houses of the same faction type and different rulesets: how similar their books really are | the margin rule is designed for this case and measured only on decoys | N2 |
| 5 | Whether each realm has its own auction houses (per-realm markets) | if so, one of your markets can hold scans of several houses; scans would contradict each other and block or demote, and a house id would map to a realm, not a ruleset | C-22 |
| 6 | Whether Blizzard's house ids and names are stable over time | a renumbering would show as contradictions (automatic demotion) | N1, N2 |
| 7 | Snapshot timestamps (`last_modified`) against the client's clock | the 2 h window assumes both clocks agree to minutes | N1 |

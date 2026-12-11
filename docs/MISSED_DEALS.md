# Missed deals

This report lists deals that appeared and disappeared while you weren't looking: flips, vendor flips
and Opportunities-board rows. Each was eligible at some snapshot and was gone before your next look,
either bought by someone, expired, cancelled, or because the price moved. For each kind of deal it
also shows how long its deals last, so you can see which strategies to check more often or set alerts
for.

Code: `core/goldintel/services/missed.py`. Tests: `core/tests/test_missed_deals.py`. There is no new
table and no migration.

## Where deals come from (reused, not duplicated)

| Source | What it gives | Limits |
|---|---|---|
| `deal_alert` (alerts.py) | BUY signals (flips) and vendor flips both ways, with their time and value. `seen_at` records when you opened the alert in the dashboard. | One row per deal key: a deal that came back replaced its older episode. A BUY signal stores the price it announced, not a profit. |
| `signal_tag` (flipping/scorecard.py) | The strategy and rule recorded for each BUY signal. | BUY signals only. |
| setting `alerts.active.<key>` | The last time the alert check still saw the deal. | The latest time only. |
| `opportunity_snapshot` (the board; the `prebuilt\|` page-cache rows are skipped) | Board rows that buy on an AH: flip, Neutral ⇄ Faction, AH → vendor, disenchant and swing, with the price limit (`cart.max`) and expected profit. Vendor → AH rows are included without a listing to follow. | Only the latest build per house is kept. Crafts and shuffles have no single listing to follow. |
| Replay (optional) | The flip engine (`services.flips`) run at every complete snapshot in the window, with the clock set to that snapshot. | Heavy: about 8 s per snapshot and strategy on a real house. The day's `price_daily` row includes the whole day, so the 30-day median has a small look-ahead. |

## Episodes: each deal counted once

A **sighting** is one source saying "this deal was there at time t". Sightings of the same deal are
merged into an **episode**. The same deal means the same buy house, item and kind; a flip is one deal
whichever strategy flagged it.

**When an episode is gone.** An episode lasts until the first complete snapshot after its last sighting
where either of these is true:

- **Listings gone:** there are no units at or below its buy price. The listing was bought, cancelled or
  expired.
- **No longer eligible:** the replay evaluated that snapshot and no longer lists the deal, because the
  price or the estimate moved.

A snapshot that still has units at or below the price, and no replay verdict, extends the episode: the
deal is still buyable at the price then.

**Merging rules.**

- A later sighting starts a new episode only when the deal was gone in between.
- If one source still saw the deal on the very snapshot where the replay dropped it (same data, two
  verdicts), the positive sighting wins.

So twelve snapshots, an alert and a board row for one deal count as **one** deal.

**What counts as a complete snapshot.** Either a complete batch of scope `all`, or both halves of a
Blizzard snapshot (items and commodities) at the same time.

**Lifetime** runs from the first sighting to the snapshot that found the deal gone (`lifetime_h`). It is
an upper bound at snapshot resolution. `lifetime_min_h` runs to the last sighting.

**Profit** is the source's own estimate at the first sighting that had one, at the prices then:

- Flips: the flip engine's expected net profit after the AH cut and deposits.
- Vendor flips: their stored profit.
- Board rows: the board's profit.

A BUY signal alone has no profit (the alert stored a price), so it is counted under `unknown`, never as
0.

## When you were looking

The report reads every record the app already has of when you were looking:

| Look | Source |
|---|---|
| Dashboard visits | setting `visits.dashboard`, written by `record_visit(repo, now)`. Page loads within 10 minutes are one visit; the last 500 visits are kept. **Proposed:** the server does not call it yet. |
| Alerts you opened | distinct `deal_alert.seen_at` |
| Addon scans | `ingest_batch` rows with source `addon` |
| AH openings | `action_time` rows with action `ah_open*` (the addon's timings) |

Each episode gets one status:

| Status | Meaning |
|---|---|
| `seen` | A look fell between its first and last sighting, or you opened its own alert in time. |
| `missed` | It is gone and no look fell between its first sighting and the snapshot that found it gone. |
| `unclear` | Your only look came after its last sighting but before it was found gone. |
| `live` | It was still there at the latest snapshot. |
| `unknown` | There is no later evidence either way. |
| `vanished` | It is gone, and there is **no record of any look**. |

Without a record of your looks, nothing is called missed: `missed` is null, and the page should say why.

**The minimal additive way to know when you were away:** have the server call
`missed.record_visit(repo, now)` when the dashboard loads. That is one setting, with no table and no
migration.

## Output

`missed_deals(svc, market_id=None, days=7, visits=None, replay=False, strategies=None, limit=200)`
returns these fields:

- `strategies`: one row per strategy or kind, with these fields:
  - counts: `deals`, `live`, `unknown`, `seen`, `unclear` and `vanished`;
  - `vanished_profit` and `missed_profit`, each as `{sum, known, unknown}`;
  - `missed`;
  - `median_lifetime_h` (needs 3 or more vanished deals), `fastest_lifetime_h`, `lifetimes_measured`,
    `conf` and `evidence: "estimate"`.
- `fastest`: strategies whose deals vanish fastest first, with `check_every_h`. This is the median
  lifetime: checking that often catches about half of them.
- `deals`: the episodes, newest first.
- Also: `totals`, `looks`, `sources`, `snapshots`, `latest_snapshot`, `conf`, `age`, `flags` and
  `caveat`.

## Limits

- **Estimated profit is the estimate at the prices then, not today's.** Summing it gives the gold the
  deals advertised, not what you could have made. Your capital, the market's demand, and the other
  buyers who took them all limit what can be captured.
- **Lifetimes have only snapshot resolution:** hourly Blizzard snapshots at best, and longer across gaps
  in the data.
- **"Listings gone" cannot yet tell a purchase from an expiry or a cancel.** market/lifecycle.py could
  separate them; this is a follow-up.
- **Some sources keep only the latest state.** `deal_alert` keeps the newest episode per key, and the
  board keeps the latest build per house. Older episodes are visible only through a replay, and only
  while the raw snapshots are kept, which is a few days.
- **Vendor → AH deals have no AH listing to follow.** Their end is known only from a later replay or
  board verdict; otherwise their status is `unknown`.

## Real-data check (December 2026 sample database, two US houses, 12 hourly snapshots over 16 h)

The sample database has no alerts, no stored board and no record of looks. So the check used the replay
of the flip engine at all 12 complete snapshots of each house. With no looks on record, the report
correctly called nothing "missed" and listed the gone deals as `vanished`.

| | House A (faction), replay of balanced + aggressive + commodity | House B (neutral), replay of balanced |
|---|---|---|
| Replay sightings | 1,530 | 11 |
| Deals after dedup (one per appearance) | 499 | 11 |
| Vanished | 392 | 10 |
| Still listed at the last snapshot | 107 | 1 |
| Why gone | 319 listings gone, 73 no longer eligible | 9 listings gone, 1 no longer eligible |
| Median lifetime: Flip (balanced) | 1.0 h (46) | 1.0 h (10) |
| Median lifetime: Flip (commodity) | 1.0 h (16) | not replayed |
| Median lifetime: Flip (aggressive) | 2.0 h (330) | not replayed |
| Lifetime quartiles | 1 / 1 / 4 h | 1 / 1 / 1 h |
| Most episodes for one item | 4 (it kept coming back) | 2 |

The figures in brackets are the number of vanished deals measured.

On house A, replaying the balanced strategy alone gave 86 deals, of which 68 vanished:

- **Lifetimes:** 45 lasted 1 h, 12 lasted 2 h, and 11 lasted 6 h or more. The 6 h figures sit on the
  one 6 h gap between snapshots, so they are upper bounds.
- **Estimated profit at the prices then:** the median was about 26 silver per deal.
- **Concentration:** the five largest deals made up 72% of the total estimate. A few big deals dominate
  any "you missed X gold" figure, so the page should show the count and the distribution, not only the
  sum.

**A hypothetical look schedule (labelled as such, not your data).** Looking every 4 h from the first
snapshot classified the 86 balanced deals as follows:

| Status | Deals |
|---|---|
| missed | 35 |
| seen | 15 |
| unclear | 18 |
| live | 18 |

**Reading.** On these houses, most flip deals the engine finds are gone by the next hourly snapshot.
Checking a few times a day sees a minority of them. Alerts (pushed when new data lands) are the tool for
this, rather than visiting the dashboard more often.

# Session planner

**Question it answers.** "I have N minutes and this much gold: what do I do, in what order?" Code:
`core/goldintel/services/session_plan.py` (`session_plan(svc, minutes=..., gold=None, bag_slots=None,
characters=None, market_id=None, allow_untimed=False, include_alts=True, n=50, **prefs)`; the pure part is
`plan_from(candidates, ...)`). Tests: `core/tests/test_session_plan.py`.

**No automation.** The plan is a checklist you execute. Every auction-house buy and post is one hardware press by
you in game; the app buys, posts and mails nothing.

## Inputs

| Input | Default | Use |
|---|---|---|
| `minutes` | required (> 0) | the time budget |
| `gold` (copper) | the account's gold: the latest gold snapshot of each character, summed (`flipping/capital.bankroll`) | the capital budget; unknown: not applied, said in `inputs.gold_basis` |
| `bag_slots` | unknown | free slots; an action's purchases take ceil(units / stack size) (flip, cross, swing); unknown for a step: listed in `totals.bag_space_unchecked` |
| `characters` | all | the characters online: a Best action needs one of them at each of its houses; an alt action needs all its characters |
| `market_id` | the default market | the house whose Best actions are read (and "home" for the order) |
| `allow_untimed` | false | list actions whose time is not measured, after the timed ones |
| `prefs` | your saved preferences | passed to Best actions: objective, risk, max_trade_share, max_days, min_conf |

## Sources

* **Best actions** of the house: `services/opportunities.best_actions`, read from the board's kept build
  (`current_build`): the plan returns its `build_id`, `built_at` and `data_key`. Only eligible rows (the layer's
  gates passed). Their time is the row's `active_minutes` (your measured records).
* **Between your characters**: `services/alts.alt_opportunities` (`docs/ALT_OPPORTUNITIES.md`).

## Selection

Greedy, by expected profit per unit of the scarcer budget: `p50 / max(minutes / minutes available, capital /
gold)`. Each action is taken if it fits what is left of the time, the gold and the bag space, and does not use the
same held stock as one already taken (`uses`). Held stock you only sell (idle stock: proceeds, no profit) is added
after the profit actions while time is left, by gold a day. Every action not taken is in `left_out` with a `code`
and a `reason`:

| code | why |
|---|---|
| `time` | needs more minutes than are left |
| `gold` | needs more gold than is left |
| `bag_space` | needs more free slots than are left |
| `overlap` | uses the same held stock as an action already in the plan |
| `untimed` | its time is not measured (and `allow_untimed` is off); the reason from the time model |
| `characters` | no online character can trade at one of its houses |
| `no_profit` | no positive profit figure |

Greedy is not optimal for every mix; with at most 50 Best actions plus the alt rows it is close and explainable.

## Order (fewer trips)

1. **Auction house: buy**, grouped by house: your house (`market_id`) first.
2. **Mailbox**: won auctions, materials mailed between your characters.
3. **Vendor** errands.
4. **Craft**.
5. **Auction house: post**, grouped by house, starting at the house where the buying ended.

A `travel` line ("Go to the auction house: ...") marks each change of house; its time is in the actions.

## Estimates per step and totals

Each step: `phase, phase_label, where, character, action_id, action_kind, text, presses, one_press_each, minutes,
minutes_basis, estimate: true`. A step's minutes come from its action's measured time steps (buy -> AH, mail ->
mailbox, craft -> craft, post and travel -> post; alt rows tag each time step with its row step).

Totals: `minutes` (sum of the timed actions; each action counts its own trip), `minutes_route` (the same actions in
this order with one measured trip per change of house; `null` when no trip is measured), `trips`, `minutes_left`,
`time_complete`, `capital`, `gold_left`, `bag_slots_left`, `expected_profit {p50, p10}`,
`proceeds_from_held_stock`, and `basis` saying what each rests on.

* **p50** = each action's expected profit (the Best actions row's `profit`, the alt row's `net_profit`).
* **p10** = each action's worst likely profit (the board's `worst_case`). The sum of p10s is more pessimistic than
  the plan's own 10th percentile (the actions don't all go wrong together): it says so in `p10_note`.
* Times are YOUR measured pace (`docs/TIME_MODEL.md`, `action_time`, migration 20); there is no default time for
  any step. Sending mail is not timed by the addon, so materials-to-alt actions are untimed.

## Payload

`{market_id, build_id, built_at, data_key, generated_at, inputs, actions, steps, totals, left_out, empty_reason,
sources {best_actions {eligible, empty_reason}, alts {available, unavailable_reason, rows}}, errors, notes}`.
A failure to read one source is in `errors` and the plan is made from the other.

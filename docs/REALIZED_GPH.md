# Realised gold per hour: which sale came from which farming session

Code: `core/goldintel/farming/attribution.py` (matching), `core/goldintel/farming/realized.py` (the GI-096
entry points), `core/goldintel/services/farming.py` (`farming`, `farming_realised`).
Tests: `core/tests/test_gph_attribution.py`, `core/tests/test_gph_attribution_scenarios.py`.

Nothing is stored. Every figure is computed on read from tables that already exist, so a new import
(more mail, a newer inventory) changes the answer without a migration.

## The three figures

A session has three gold-per-hour figures. They are separate keys, each with its own label, and are
never added or averaged together.

| Key | What it is | Kind |
|---|---|---|
| `gph_theoretical` | The loot at today's market price, as if all of it sold (the engine's `gph_net_estimated`). | Estimate |
| `gph_realised_so_far` | (coin looted + matched AH sales after the cut + vendor money taken during the session − recorded consumables) ÷ session hours. | Actual, from your records |
| `gph_realised_projected` | Realised so far + the units confirmed still in your inventory × your own median sale price for the item × your own share of listings that sold. | Estimate, shown only when justified |

`gph_realised_so_far` is `null` with a reason when the match confidence is low or the session has no
duration. `gph_realised_projected` is `null` with `projected_reason` unless every condition below
holds. Neither is ever filled in from the theoretical figure.

## What the data model records, and what it does not

| Table | What it gives | Limit |
|---|---|---|
| `farming_session`, `farming_session_item` | Character, zone, start, end, coin looted, quantity per item | One quantity per item per session: no time per drop, no item variant (random suffix), no route |
| `auction_mail` | Sales (gross, cut, deposit, money attached), purchases, expired and cancelled returns, each with character, item, quantity, time | Only mail the addon read. Not which listing a sale came from |
| `craft_log`, `recipe_reagent`, `recipe_output` | Crafts made, so materials used and items made | Output quantity is the recipe's expected quantity when min and max differ |
| `de_event` | Disenchanted items | |
| `inventory_snapshot` | Units per character and place (bags, bank, mail, auctions) at each import | A place that was empty writes no row, so the previous snapshot of that place still counts |
| `gold_transaction` (`vendor_sale`) | Vendor money per visit, per character | A total: no item, no quantity |
| not recorded | Mail between your own characters, trades, destroyed items | |

## 1. Signals, and how strong each is

| Signal | Use | Strength |
|---|---|---|
| Item id | A sale can only be matched to loot of the same item | Required. Variants are not recorded on the loot, so two variants of one item are one pool |
| Time: sale after the session start | A sale before the session is never matched | Strong (both times are recorded) |
| Maximum age: 60 days | A sale more than 60 days after the session's end is not matched | An assumption, not a game mechanic: it is the Flip Tracker's default look-back. Without it, units that left without a record would absorb a sale of the same item months later. `attribute(max_age_days=...)` changes it |
| Quantity, oldest first | Each unit is matched once; a sale takes the oldest open units | Strong on totals, medium on which session when several lots are open |
| Character | The selling character's own lots are taken before another character's | Strong when farmer and seller are the same |
| Another character sells | Counted, as an inferred transfer | Medium to weak: the mail that moved the items is not recorded |
| Bought on the AH (`auction_mail` purchase) | A separate lot; selling it is never farming income | Strong |
| Crafted (`craft_log`) | Crafted units are a separate lot; materials used leave the farming lot as "used in a craft" | Strong when the recipe is known |
| Held before the session (`inventory_snapshot` at or before the start) | Units held beyond what the records explain become an older lot of unknown origin, sold first | Medium: snapshots of different characters are taken at different times |
| Still held now | Unmatched units that are in a snapshot taken after the session are `unsold`; the rest are `unknown` | Medium, same reason |
| Zone or route | Not used: a sale carries no location, and the session's zone does not narrow down which units were sold | None |

## 2. Partial matches, several sessions, transfers

- **Partial sale.** 30 of 50 sold: 30 units are attributed with their share of each sale's proceeds
  (rounded down per sale, never more than was received). The other 20 are `unsold_units` if a later
  inventory snapshot still shows them, otherwise `unknown_units`.
- **The same item from several sessions: oldest first.** The order is knowable (sessions have a start
  time) and people post their oldest stock first often enough for it to be the Flip Tracker's rule
  as well, so both trackers agree on which unit a sale took. A proportional split would move part of
  every sale to sessions that had not happened yet when the stock was posted. The cost of the choice
  is stated in the result: an allocation made while several lots were open carries the rule
  `fifo_...` and a lower weight than one where the session's units were the only ones (`only_lot_...`).
- **Transfers between your characters.** Lots are account-wide. A sale by another character is
  attributed with the rule `..._other_character`, counted in `units_sold_by_other_character` and
  weighted lower, because the transfer is inferred. If item mail between characters is recorded one
  day, the inference becomes a followed transfer and the weight can be raised.
- **Crafted from farmed materials.** Not attributed. The materials are marked used (`units_crafted`,
  fate known), and the crafted item's sale belongs to the Craft Tracker: its price pays for the other
  materials and the craft as well, and splitting it would be an estimate presented as an actual.
- **Expired and cancelled auctions.** A return changes nothing: the units stay in their lot and are
  attributed once, when a sale mail arrives. Expired units feed the listing sell-through used by the
  projection.

## 3. The realised figure

    realised revenue = coin looted + attributed AH sales + attributed vendor sales
    gph_realised_so_far = (realised revenue − consumables) ÷ hours

- AH sales are what the sale paid after the AH cut, from the mail (gross − cut; the refunded deposit
  is your own gold and is not income).
- Vendor sales: money the farming character took from a vendor during the session, capped at the
  vendor value of the session's units that are otherwise unaccounted for. The excess is reported as
  `vendor_sales_unattributed`. Vendoring after the session is not counted, because nothing ties it
  to the session.
- Consumables count only when recorded on the session. The addon does not record them yet, so
  `consumables_recorded` is false and the realised figure is before consumables.
- `sold_share` = units sold ÷ units looted. `unsold_units`, `unknown_units`, `units_crafted`,
  `units_disenchanted` and the per-item rows say where the rest went.
- No duration: every per-hour figure is `null` and `gph_reason` says why. The money is still listed.

**Projection.** Shown only when all of these hold: the realised figure is shown; the session has units
confirmed still held; for every such item you have at least 3 sale mails of your own. It values only
those held units, at your own median price after the cut, times your own share of listed units that
sold (sold ÷ (sold + expired)). Units of unknown fate add nothing. Otherwise the key is `null` and
`projected_reason` names the missing condition.

## 4. Confidence

    known_fate_share   = (sold + used in crafts + disenchanted + confirmed unsold) ÷ looted
    allocation_quality = average rule weight of the sold units (1.0 when nothing sold)
    confidence         = known_fate_share × allocation_quality

Shares are by value (today's market value, else the vendor price) when every item of the session has
one, otherwise by units; `share_basis` says which. Rule weights are judgement, not measured:

| Rule | Weight |
|---|---|
| `only_lot_same_character` | 1.0 |
| `only_lot_character_unknown` | 0.9 |
| `fifo_same_character` | 0.8 |
| `only_lot_other_character`, `fifo_character_unknown` | 0.7 |
| `fifo_other_character` | 0.5 |

Labels: high from 0.7, medium from 0.4, low below. A session with coin only is high (coin is observed).

When the label is low, `gph_realised_so_far` is `null` and `realised_note` reads
"not enough matched sales yet (X% of loot value matched)", or "no sales data: no auction sale mail has
been recorded, so only the estimate is shown" when there is no sale mail at all. The GI-096 keys
(`realized_gph`, `realized_total`) keep the plain sum for existing callers.

## 5. What to show

Farming page, per session (fields under `sessions[].gph` of `GET /api/farming`):

| Column | Field | Wording |
|---|---|---|
| Estimated GPH | `gph_theoretical` | Tag "estimate". Tip: `theoretical_label` |
| Realised so far | `gph_realised_so_far` | Tag "actual", with "`sold_share`% sold". When `null`: show `realised_note` in muted text, no number |
| Projected | `gph_realised_projected` | Tag "estimate". When `null`: a dash with `projected_reason` as the tip |
| Loot | `sold_share`, `unsold_units`, `unknown_units` | "30 sold, 20 unsold, 0 unknown" |
| Match | `confidence_label` | high / medium / low. Tip: "`matched_value_share` of `share_basis` matched" |

A row opens the audit (`farming_realised`): every attributed sale with item, units, proceeds, date,
seller, rule and its meaning, and the mail reference; the vendor transactions counted; the per-item
fate of the loot; the assumptions list.

In-game data file: nothing changes. The in-game farming view shows the estimate; adding one line
"came in: X/h (N% sold)" from `gph_realised_so_far` and `sold_share` is a follow-up for the addon.

## 6. Provenance

Each attributed sale carries `source` (`auction_mail:<mail_id>`), `mail_id`, `session_id`, `item_id`,
`units`, `proceeds`, `sold_at`, both characters, `rule`, `rule_weight`, `open_lots` (how many lots the
sale could have come from) and `during_session`. Vendor money carries `gold_transaction:<tx_id>` and
the rule `vendor_during_session`. Sold units that no lot explains are listed under
`unattributed_sales` with the reason, and are income of no session.

## Known limits

- Loot is one lot per session and item, dated at the session's start. A sale during a long session is
  matched (flag `during_session`) although the unit may not have dropped yet.
- Stock held before a session is only known when an inventory snapshot exists at or before its start.
  Without one, older stock of the same item is matched as if it were the session's loot.
- Materials used in a craft are taken oldest first across farmed, bought and older lots, the same
  convention as the sales. Which physical unit went into the craft is not knowable.
- A vendor total cannot be tied to items, so vendored units stay `unknown` even when the money is counted.
- Persistence is not needed today. It would be if a user could confirm or correct a match by hand: a
  table `farming_sale_override (mail_id, session_id, units, created_at)` read before the automatic
  matching. Not built.

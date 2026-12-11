# Opportunities between your characters

**Question it answers.** "What gold am I already holding but not using?" Code: `core/goldintel/services/alts.py`
(`alt_opportunities(svc, kinds=..., character_ids=..., limit=...)`). Tests: `core/tests/test_alts.py` (synthetic
realm in `core/tests/alts_fixture.py`).

**Input.** The inventory the addon exports (`inventory_snapshot`: bags, bank, reagent bank, mail and your
auctions; each character's latest record per place), the characters (`character`: realm, faction, home house), the
recipes each one knows (`character_recipe`) and the house prices. Characters reach the houses
`Services.characters_at` says (same region and realm; a faction house: that faction; the Neutral house: either).

**No inventory.** When the database has no inventory from the addon, the payload is `available: false` with
`unavailable_reason`, and `counts` / `total` are `null`: never "0 opportunities".

## The three kinds

### Materials to an alt's profession (`mats_to_alt`)

Materials held by one character (the holder) that a recipe another character (the crafter) knows turns into more
gold than selling the materials.

* The craft is priced by the crafting engine (`Services.crafting(<crafter's home house>, character_id=<crafter>)`):
  its net revenue per craft (after the cut and, where known, the expected deposit loss), its demand and confidence.
* **Held materials count at their opportunity cost**: what they would sell for at the holder's home house after its
  cut (the shared trust model's sell price), or their vendor price when that is higher. Never at zero. A held
  material with no sell value at all is skipped and counted under `skipped` (its cost is unknown).
* Materials the holder does not have are bought at the crafting engine's buy price (`capital`).
* Crafts: as many as the held materials cover, capped at your share of the product's sales over 3 days
  (`flipping/crossah.SELL_HORIZON_DAYS`). No demand estimate: not capped, labelled `theoretical`.
* `net_profit = crafts x net revenue - held materials at their value - bought materials - transfer cost`: the gain
  over simply selling the materials.
* Skipped: the holder knows the recipe too (the Crafting page covers that), different realms or regions.
* **Transfer.** Same faction: mail (one mail per 12 stacks, the addon's Send button). Postage is not verified for
  Forever and not recorded, so it is **not** taken off: `transfer.cost` is `null` with the note. The other faction:
  listed at the Neutral house by the holder and bought back by the crafter: the Neutral cut (15%) of the
  materials' value is taken off; `evidence_class: speculative` (another player can buy the listing first). A
  character whose faction or realm is not recorded: same faction / same realm assumed and said in `assumptions`.

### Stock on the wrong house (`wrong_house`)

An item a character holds that sells for more at another house the player reaches.

* Baseline: selling at the character's home house at its sell price after its cut.
* Other house: the price follows the Neutral <-> Faction rule (`flipping/crossah.evaluate_cross`): the LOWER of its
  cheapest kept listing (live) and its 30-day median; a lone listing with little history or a manipulation flag
  is not a price. (Mirrored in `alts.Pricer.dest_unit`; see Follow-up.)
* Houses: those the same character reaches (carried in its bags: no transfer fee), and the other faction's house
  of an alt on the same realm, through the Neutral house (its 15% cut on relisting to yourself at the Neutral
  value; `speculative`).
* Units: capped at your share of the destination's low-end sales over 3 days; no demand evidence: half of what is
  normally listed, `theoretical`; measured zero sales: skipped.
* Kept when the other house pays at least `MIN_EDGE` (5%, a rule, not a measurement) more per unit after cuts.
* `net_profit = (sell there - its cut) - (sell at home - its cut) - Neutral transfer cut`.

### Idle stock (`idle_stock`)

Items held at least 14 days (`IDLE_DAYS` = Stock Health's aged rule) with no listing of yours (`own_auction`
active, or the inventory's `auctions` place), at a house with measured sales and a price.

* `held_since`: the start of the unbroken run of the item's records in a place where it is held now ("at least
  since": records start when the addon did; a move between bags and bank restarts the count, so idle is never
  overstated).
* `expected_gold_per_day = net unit x min(units held, the house's low-end sales a day x your share)`; `days` =
  units / that rate; `net_proceeds` = all units after the cut.
* `net_profit` is `null` with `net_profit_reason`: selling what you already own turns stock into gold; it is not a
  profit figure.

## Every row

`id, kind, label, name, characters [{id, name, role}], houses, uses [[character, item]], steps [{phase, where,
character, presses, one_press_each, text}], transfer {method, cost, cost_note}, net_profit (or null + reason),
p10 (the board's worst_case), capital, opportunity_cost, calculation {..., formula}, days, conf, data_age_s,
inventory_age_s, evidence_class (calculated | estimate | speculative), flags, time, assumptions`.

* `time`: minutes from your measured actions only (`docs/TIME_MODEL.md`), or `null` with the reason. Sending mail
  is not timed by the addon, so materials-to-alt rows are always untimed (the session planner leaves them out
  unless told to list untimed actions). Each time step carries `for_step` (the row step it belongs to).
* Deposits: excluded where unknown (the formula is unverified), as the rest of the app.
* Estimates, never guarantees. Nothing acts in game: every AH step is one hardware press by you.

## Payload

`{available, unavailable_reason, inventory {available, reason, characters, rows, newest_at}, kinds, rows, total,
counts, skipped {kind: {reason: n}}, characters [{id, name, faction, realm, home, houses}], time_model,
empty_reason, notes, generated_at}`.

## Known limits

* Postage is not known (not verified for Forever): mail transfers are before postage.
* The Neutral-house transfer between factions is speculative: whether two characters of one account on one realm
  can trade that way on Forever is not verified here; the listing can be bought by someone else.
* The crafter's house is its home house; a craft the crafter would sell at the Neutral house is not compared.
* The wrong-house baseline uses the trust model's sell price at home and the stricter cross-AH price at the other
  house: the gain is stated conservatively.

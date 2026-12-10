# The time model

**Question it answers.** "How many minutes of my own time does this trade take?" It feeds the opportunity
layer's objective `time` (gold per hour of your time) and the `gold_per_hour` / `active_minutes` fields of
every layer row (`docs/OPPORTUNITY_LAYER.md`). Code: `core/goldintel/timing.py`.

**Evidence only.** Every figure is measured from your own records. There is no typical or default number for
any step: a step that your records do not time leaves the row's minutes unknown (None with the reason), and
the row is listed unranked under `objective=time`. Nothing here guarantees a pace; it is how fast you have been.

## Fallback order

1. **Your measurement** (below).
2. **Client data where it is a fact.** The client export (`recipes.json.gz`, `recipe_catalog`) has no cast
   times; its `cooldown_ms` is a cooldown, not a cast. Nothing is taken from it today
   (`test_timing.py::test_the_client_recipe_export_has_no_cast_time_to_fall_back_on` notices if that changes).
3. **Unknown**: None plus the reason.

## What is measured

| Step | Records | Gap cap | Notes |
|---|---|---|---|
| `buy` | addon `acts` code `b` (PlaceBid, ConfirmCommoditiesPurchase); else ledger `auction_spend` | 120 s | |
| `post` | addon `acts` code `p` (PostItem, PostCommodity); else ledger `auction_deposit` | 120 s | a post without a deposit is not in the ledger |
| `mail` | addon `acts` code `m` (TakeInboxMoney, TakeInboxItem, AutoLootMailItem); else ledger `mail_in` | 60 s | the ledger only has mails with gold |
| `vendor_buy`, `vendor_sell` | ledger `vendor_purchase`, `vendor_sale` | 60 s | not used by a row yet (see below) |
| `disenchant` | Disenchant Tracker (`de_event`) | 60 s | |
| `craft` | Craft Tracker batches: first and last cast of n back-to-back casts | 20 s (the addon's batch rule) | per recipe; else all your recipes, labelled an estimate |
| `travel` | addon `acts`: AH closed at one kind of house → AH opened at the other kind | 30 min | needs 3 trips |
| farming | a recorded session's start and end | | its own length |

**The gap rule.** Per character, the times of one kind of action in order. A gap of at most the cap between two
consecutive actions is one sample of "seconds per action" (finding and pressing the next one included); a longer
gap is a break (idle, chat, another activity) and is left out. Records are whole seconds, so several actions in
one second are gaps of 0. A figure needs 5 samples (crafts: 5 timed casts; travel: 3 trips) and is their median.
Characters are measured apart and their samples pooled. Records of the last 180 days are read.

The caps are rules, not measurements: they decide what counts as one sitting. A cap that is too short drops slow
but real actions; too long counts a short break as work. The median keeps a few long gaps under the cap from
moving the figure.

## A row's minutes (`timing.active_minutes`)

Presses per step:

* **Commodity or not** (`market/owned.commodity_status`). A commodity is bought in one purchase and posted in one
  post whatever the quantity (the Retail-style AH API the Forever client uses takes a quantity). A non-commodity
  auction holds one unit (gear does not stack): one press per unit. Not known: the row's time is unknown.
* **Mail.** ONE take per auction bought and per auction posted is **assumed** (one mail per won and per sold
  auction). A commodity sold to several buyers sends more mails; unsold auctions come back by mail too. The
  row's `assumptions` say so.

| Row | Minutes |
|---|---|
| flip, swing | buys + posts + mails |
| cross | buys + posts + mails + one trip (unknown until a trip is measured) |
| craft | casts × seconds per cast + one buy per reagent (commodity) + posts + mails; assumes every reagent is bought |
| disenchant | one buy per item + one disenchant per item + one post per material + mails |
| vendor → AH, AH → vendor | unknown: how many units one vendor purchase buys, or how many vendor sales (bag slots) the units make, is not recorded |
| shuffle | unknown: the steps of a run are not itemised on the row |
| farming | the session's length |

The result: `{minutes, basis, steps [{step, count, seconds_each, n, basis}], samples, estimate, assumptions}`, or
`{minutes: None, reason}`. A missing measurement is named before a missing press count. The opportunity score
floors the time at 1 minute (`score.T_MIN_MINUTES`).

## Addon records (addon 0.22+)

Per character, `acts`: a list of `"seconds,code"` strings, newest 500 kept (about 7 KB). Codes: `p` post,
`b` buy, `m` mail take, `on` / `of` / `o` AH opened at a neutral / faction / not yet known house, `x` AH closed.
Recorded from post-hooks (`hooksecurefunc`) and the AH window events: the addon sends nothing and adds no press.
Each buy, post and mail take is still one hardware press by you. The Craft Tracker already kept each batch's last
cast (`t2`); the app now imports it.

The export format stays 3: `acts` is an additive key. An older app ignores it (checked with the 0.20 importer).
The app stores both in `action_time` (migration 20, STRICT; one row per character, action and second, with the
count; a craft batch with its last cast and recipe). Re-importing the same file changes nothing.

## Known limits

* Seconds per press come from consecutive presses of one kind. A single isolated buy (search, then buy) takes
  longer than the median of a run of buys: rows with few presses are timed on the fast side.
* Commodity purchases are timed per purchase; a purchase of many units at several prices is one press here.
* Vendor flips and shuffles are not timed (above). Travel is timed only between a neutral and a faction house.
* The Craft Tracker joins casts at most 20 s apart into a batch; single crafts time nothing.

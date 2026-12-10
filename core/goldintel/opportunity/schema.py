"""One shape for every gold-making opportunity (docs/OPPORTUNITY_LAYER.md).

The Opportunities board (services/opportunities.py) already reduces each strategy's row to cost, profit, days,
gold per day, confidence and a worst likely profit. `from_board_row` wraps such a row, plus the evidence the
strategy's own page gave for it, in one `Opportunity`. Nothing is computed again here: every number is either
the board row's, the page's (the evidence), or plain arithmetic on the two that is named in `calculation`.

A field the page did not give is None AND has an entry in `unknown` saying why. It is never 0 and never a
default: `validate` enforces that, and `to_dict` runs it.

Evidence (`ev`, all keys optional; the board gathers it from the strategy's row when the layer is asked for):
  observed_at   ms, the newest raw observation behind the row's prices
  age_s         seconds, the row's age when the board was built
  source        the data source of the buy price (blizzard_api, addon, ...)
  basis, flags  the trust model's basis code and flags (market/quote.py)
  conf_parts    the confidence's factors (market/quote.score parts)
  sold_share    expected share of the units that sell (the page's sell-through), 0..1
  units_per_day, lo, hi, demand_trust, liquidity_label   estimated sales a day at the sell house, 80% range
  unit_buy, unit_sell   copper per unit: the buy limit and the expected sale price
  units_out     units put up for sale (crafts: crafts x output quantity)
  gross         copper the buyers pay if every unit sells at unit_sell (before the cut)
  cut_rate      the sell house's cut (fees.cut_rate); 0 for a vendor sale
  deposit_known, deposit_cost   whether the expected deposit loss is in the profit, and how much
  cheaper, share, rate, days_model   the queue model: units listed cheaper, your share of sales, sales a day
                (the low end the page sizes on), and the page's own days to sell
  reagents      crafts: [{item_id, quantity}] for the whole row
  professions, known, known_by, required_level, required_skill   what the row needs
  active_min    minutes of your own time, from YOUR timed records only (timing.active_minutes); `time` carries
                its basis, steps and sample counts, or the reason it is not known
  days_basis    what the row's days rest on: fixed_queue | undercut_adjusted | page | horizon | vendor | assumed
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Callable

KINDS = ("flip", "cross", "craft", "disenchant", "vendor_ah", "ah_vendor", "swing", "shuffle")

# Fields that may be unknown. Each one that is None must have a reason in `unknown`.
OPTIONAL = ("revenue_gross", "sale_likelihood", "liquidity", "volatility", "age_s", "observed_at", "source",
            "confidence_parts", "inventory", "requirement", "gold_per_hour", "active_minutes")

NO_TIME = "no time model for this row: the minutes it takes were not measured"


@dataclass
class Opportunity:
    id: str
    strategy: str                       # the board kind: flip, cross, craft, ...
    label: str
    items: list[dict]                   # the item chain: [{role: buy|make|sell, item_key|recipe_id, name, at}]
    buy_cost: int                       # copper: the buy, or the materials
    revenue_net: int                    # copper: cost + profit (after cut, deposits, impact, unsold units)
    profit: int                         # copper: the expected net profit (EV), as the board has it
    roi: float | None
    days: float                         # expected days until the gold is back
    days_note: str | None
    confidence: float
    p10: int                            # the worst likely profit (the board's worst_case)
    capital_required: int               # copper tied up until it sells
    action: str                         # what to do, in one line (the board's plan)
    evidence: list[str]                 # where the numbers come from
    calculation: dict                   # the numbers behind the profit, each as given
    revenue_gross: int | None = None
    sale_likelihood: float | None = None
    liquidity: dict | None = None       # {units_per_day, lo, hi, trust, label}
    volatility: float | None = None
    age_s: int | None = None
    observed_at: int | None = None
    source: str | None = None
    basis: str | None = None
    flags: list[str] = field(default_factory=list)
    confidence_parts: dict | None = None
    inventory: dict | None = None       # what you must hold or buy first
    requirement: dict | None = None     # profession, recipe, level
    gold_per_hour: int | None = None
    active_minutes: float | None = None
    rank_reason: str | None = None      # filled in by the scoring pass
    stops: dict | None = None           # filled in by opportunity/stops.py
    unknown: dict[str, str] = field(default_factory=dict)

    def validate(self) -> None:
        for f in OPTIONAL:
            if getattr(self, f) is None and not self.unknown.get(f):
                raise ValueError(f"opportunity {self.id}: {f} is unknown without a reason")
        for f in self.unknown:
            if f in OPTIONAL and getattr(self, f) is not None:
                raise ValueError(f"opportunity {self.id}: {f} has a value and an 'unknown' reason")

    def to_dict(self) -> dict:
        self.validate()
        return asdict(self)


def _f(v: Any) -> float | None:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if x == x and x not in (float("inf"), float("-inf")) else None


def _name(row: dict) -> str:
    return row.get("name") or f"item {row.get('item_key')}"


# ── per strategy: the item chain, what you must hold, what you must know ─────
def _buy_sell_chain(row: dict, ev: dict) -> list[dict]:
    return [{"role": "buy", "item_key": row["item_key"], "name": row.get("name"), "at": row.get("buy_at")},
            {"role": "sell", "item_key": row["item_key"], "name": row.get("name"), "at": row.get("sell_at")}]


def _nothing_held(what: str) -> dict:
    return {"needs": [], "note": f"nothing beforehand: {what}"}


def _flip(row: dict, ev: dict) -> tuple[list, dict | None, dict | None, dict]:
    return (_buy_sell_chain(row, ev), _nothing_held("the units are bought as the first step"),
            {"profession": None, "recipe_id": None, "note": "none: any character at this house"}, {})


def _cross(row: dict, ev: dict) -> tuple[list, dict | None, dict | None, dict]:
    return (_buy_sell_chain(row, ev), _nothing_held("the units are bought at the first house and carried or mailed"),
            {"profession": None, "recipe_id": None,
             "note": "a character that can reach both houses (the Neutral house takes the neutral cut)"}, {})


def _craft(row: dict, ev: dict) -> tuple[list, dict | None, dict | None, dict]:
    chain = [{"role": "buy", "item_key": str(r.get("item_id")), "quantity": r.get("quantity"), "name": None,
              "at": row.get("buy_at")} for r in ev.get("reagents") or []]
    chain.append({"role": "make", "recipe_id": row.get("recipe_id"), "name": row.get("name"), "times": row.get("qty")})
    chain.append({"role": "sell", "item_key": str(ev["output_item"]) if ev.get("output_item") else None,
                  "name": row.get("name"), "at": row.get("sell_at")})
    why: dict[str, str] = {}
    inv: dict | None
    if ev.get("reagents"):
        inv = {"needs": [{"item_id": r.get("item_id"), "quantity": r.get("quantity")} for r in ev["reagents"]],
               "note": "the reagents, priced at the AH in the cost; your bags are not compared here "
                       "(the Crafting page's plan does that)"}
    else:
        inv = None
        why["inventory"] = "the craft row came without its reagent list"
    req = {"profession": row.get("profession"), "recipe_id": row.get("recipe_id"), "known": ev.get("known"),
           "required_level": ev.get("required_level"), "required_skill": ev.get("required_skill"),
           "note": ("a character that can sell at this house knows it" if ev.get("known") else
                    "no character that can sell at this house knows this recipe" if ev.get("known") is False else
                    "no per-character recipe data: captured recipes count as known")}
    return chain, inv, req, why


def _disenchant(row: dict, ev: dict) -> tuple[list, dict | None, dict | None, dict]:
    chain = [{"role": "buy", "item_key": row["item_key"], "name": row.get("name"), "at": row.get("buy_at")},
             {"role": "make", "name": "disenchant", "times": row.get("qty")},
             {"role": "sell", "item_key": None, "name": "the materials", "at": row.get("sell_at")}]
    return (chain, _nothing_held("the items are bought as the first step"),
            {"profession": "Enchanting", "recipe_id": None, "note": "an enchanter on the account"},
            {"sale_likelihood": "the Disenchant page gives no sell-through for the materials",
             "revenue_gross": "several materials are sold: there is no single sale price"})


def _vendor_ah(row: dict, ev: dict) -> tuple[list, dict | None, dict | None, dict]:
    return (_buy_sell_chain(row, ev), _nothing_held("bought from a vendor with unlimited stock"),
            {"profession": None, "recipe_id": None, "note": "none: a trip to the vendor"}, {})


def _ah_vendor(row: dict, ev: dict) -> tuple[list, dict | None, dict | None, dict]:
    return (_buy_sell_chain(row, ev), _nothing_held("the units are bought as the first step"),
            {"profession": None, "recipe_id": None, "note": "none: any vendor buys it"}, {})


def _swing(row: dict, ev: dict) -> tuple[list, dict | None, dict | None, dict]:
    return (_buy_sell_chain(row, ev), _nothing_held("the units are bought now and held"),
            {"profession": None, "recipe_id": None, "note": "none: any character at this house"},
            {"sale_likelihood": "the Swing page gives the chance of a profit (see calculation.prob_profit), "
                                "not the chance of a sale"})


def _shuffle(row: dict, ev: dict) -> tuple[list, dict | None, dict | None, dict]:
    chain = [{"role": "buy", "item_key": row["item_key"], "name": row.get("name"), "at": row.get("buy_at")},
             {"role": "make", "name": f"{ev.get('steps') or '?'} step(s)", "times": row.get("qty")},
             {"role": "sell", "item_key": None, "name": "the products", "at": row.get("sell_at")}]
    profs = ev.get("professions")
    why = {"sale_likelihood": "a shuffle sells several products: its page gives no single sell-through",
           "revenue_gross": "several products are sold: there is no single sale price",
           "inventory": "the Shuffles page lists every input of the run; the board row keeps only the first"}
    req = ({"profession": ", ".join(profs) if profs else None, "recipe_id": None,
            "note": "the professions of the run's steps" if profs else "no profession step in this run"}
           if profs is not None else None)
    if req is None:
        why["requirement"] = "the shuffle row came without its professions"
    return chain, None, req, why


ADAPTERS: dict[str, Callable[[dict, dict], tuple[list, dict | None, dict | None, dict]]] = {
    "flip": _flip, "cross": _cross, "craft": _craft, "disenchant": _disenchant, "vendor_ah": _vendor_ah,
    "ah_vendor": _ah_vendor, "swing": _swing, "shuffle": _shuffle}

_NOT_GIVEN = "the {kind} row did not carry it"


def from_board_row(row: dict, ev: dict | None = None, now: int | None = None) -> Opportunity:
    """One board row (any kind) as an Opportunity. `ev`: the evidence from the strategy's page (see the module
    text); without it the fields it would fill are None with the reason. `now` (ms): the age is counted to now
    instead of to when the board was built."""
    kind = row.get("kind")
    if kind not in ADAPTERS:
        raise ValueError(f"unknown opportunity kind {kind!r}")
    ev = dict(ev if ev is not None else row.get("_ev") or {})
    no_ev = not ev
    items, inventory, requirement, why = ADAPTERS[kind](row, ev)
    unknown: dict[str, str] = {}

    def miss(fld: str, default: str) -> None:
        unknown[fld] = why.get(fld) or ("the board row was built without the page's evidence" if no_ev else default)

    cost, profit = int(row["cost"]), int(row["profit"])

    gross = _f(ev.get("gross"))
    if gross is None:
        miss("revenue_gross", "the page gives no single sale price for this row")

    sold = _f(ev.get("sold_share"))
    if kind == "ah_vendor":
        sold = 1.0                       # a vendor buys at once, whatever the quantity (game mechanic)
    if sold is None:
        miss("sale_likelihood", f"the {row.get('label') or kind} page gave no sell-through for this row")

    liquidity: dict | None = None
    if _f(ev.get("units_per_day")) is not None:
        liquidity = {"units_per_day": _f(ev.get("units_per_day")), "lo": _f(ev.get("lo")), "hi": _f(ev.get("hi")),
                     "trust": ev.get("demand_trust"), "label": ev.get("liquidity_label")}
        if liquidity["lo"] is None or liquidity["hi"] is None:
            liquidity["range_note"] = "this page gives one estimate, not a range"
    elif ev.get("liquidity_label"):
        liquidity = {"units_per_day": None, "lo": None, "hi": None, "trust": None, "label": ev["liquidity_label"],
                     "range_note": "this page gives a liquidity label only, not sales a day"}
    elif kind == "ah_vendor":
        liquidity = {"units_per_day": None, "lo": None, "hi": None, "trust": None, "label": "vendor",
                     "range_note": "a vendor buys any quantity at once"}
    else:
        miss("liquidity", f"the {row.get('label') or kind} page gave no sales-a-day estimate for this row")

    vol = _f(row.get("volatility"))
    if vol is None:
        vol = _f(ev.get("volatility"))
    if vol is None:
        unknown["volatility"] = ("no 30-day price swings measured for this item: the worst likely uses the "
                                 "board's 10% a day")

    observed = ev.get("observed_at")
    age = ev.get("age_s")
    if observed and now:
        age = max(0, (int(now) - int(observed)) // 1000)
    if observed is None:
        miss("observed_at", "the page gave the row's age but not the time of its newest observation"
             if age is not None else "the page gave no observation time for this row")
    if age is None:
        miss("age_s", "the page gave no data age for this row")
    if not ev.get("source"):
        miss("source", "the page did not name the data source of this row's prices")
    if not ev.get("conf_parts"):
        miss("confidence_parts", "this page gives one confidence figure, not its factors")
    if inventory is None:
        miss("inventory", _NOT_GIVEN.format(kind=kind))
    if requirement is None:
        miss("requirement", _NOT_GIVEN.format(kind=kind))

    minutes = _f(ev.get("active_min"))
    gph: int | None = None
    tm = ev.get("time") if isinstance(ev.get("time"), dict) else None
    if minutes is not None and minutes >= 0:
        gph = int(round(profit / (max(minutes, 1.0) / 60.0)))        # the score's 1 minute floor (score.T_MIN_MINUTES)
    else:
        minutes = None
        t_why = str((tm or {}).get("reason") or NO_TIME)
        unknown["active_minutes"] = t_why
        unknown["gold_per_hour"] = t_why

    calc: dict[str, Any] = {"cost": cost, "profit": profit, "revenue_net": cost + profit, "qty": row.get("qty"),
                            "days": row.get("days"), "gpd": row.get("gpd"), "gpd_k": row.get("gpd_k")}
    for k in ("unit_buy", "unit_sell", "units_out", "cut_rate", "deposit_known", "deposit_cost", "cheaper", "share",
              "rate", "days_model", "prob_profit", "impact_cost"):
        if ev.get(k) is not None:
            calc[k] = ev[k]
    if tm and tm.get("minutes") is not None:
        calc["time"] = {k: tm.get(k) for k in ("minutes", "basis", "steps", "samples", "estimate", "assumptions")}
    if ev.get("days_basis") is not None:
        calc["days_basis"] = ev["days_basis"]
    for k in ("profit_at_market", "sell_ratio", "sell_ratio_basis", "sell_ratio_n", "rank_gpd"):
        if row.get(k) is not None:
            calc[k] = row[k]

    evidence = [f"{row.get('label') or kind} page: {row.get('plan')}"]
    if row.get("days_note"):
        evidence.append(f"days: {row['days_note']}")
    if ev.get("deposit_known") is False:
        evidence.append("deposit: not known for this item here, so not taken off the profit")
    elif ev.get("deposit_known"):
        evidence.append(f"deposit: expected loss of {ev.get('deposit_cost')}c is in the profit")
    if row.get("sell_ratio") is not None:
        evidence.append(f"sale price scaled by {row['sell_ratio']} ({row.get('sell_ratio_basis')}, "
                        f"{row.get('sell_ratio_n')} sales)")
    rec = row.get("record")
    if rec:
        evidence.append(f"track record: this strategy delivered {rec.get('delivered')} of its predictions over "
                        f"{rec.get('resolved')} resolved trades")
    evidence.append("estimates, not guarantees")

    return Opportunity(
        id=row["id"], strategy=kind, label=row.get("label") or kind, items=items, buy_cost=cost,
        revenue_net=cost + profit, profit=profit, roi=row.get("roi"), days=float(row["days"]),
        days_note=row.get("days_note"), confidence=float(row["conf"]), p10=int(row["p10"]), capital_required=cost,
        action=row.get("plan") or "", evidence=evidence, calculation=calc,
        revenue_gross=int(round(gross)) if gross is not None else None, sale_likelihood=sold, liquidity=liquidity,
        volatility=vol, age_s=int(age) if age is not None else None,
        observed_at=int(observed) if observed else None, source=ev.get("source") or None, basis=ev.get("basis"),
        flags=list(ev.get("flags") or []), confidence_parts=ev.get("conf_parts") or None, inventory=inventory,
        requirement=requirement, gold_per_hour=gph, active_minutes=minutes, unknown=unknown)

"""Profession shuffles: multi-step conversions that turn something you can buy into something worth more.

Conversions considered (all from your own data or labelled third-party data):
- buy on the AH (market value) or from a vendor (recorded vendor price),
- craft with a recipe one of your characters KNOWS (reagents -> outputs, expected yield),
- disenchant (Everloot's player-reported materials per disenchant for the item's class/quality/level band;
  only when one of your characters has Enchanting),
- sell on the AH (after the cut) or to a vendor.

For every item you can buy, the engine searches up to MAX_DEPTH conversions deep for the best way to turn
one unit into gold, and reports it when that beats the buy price. Each step keeps its numbers and where
they came from, so a shuffle can be followed and checked by hand. Prices move: everything is an estimate.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from ..market.demand import DEFAULT_SHARE

MAX_DEPTH = 3
# What a disenchant step's yields rest on. The engine only gets (material, units per disenchant) pairs from its
# caller, so it cannot tell "your rates" from the table: the label states the weakest case.
DISENCHANT_BASIS = ("disenchant yields are typical rates (player-reported or a Classic-era table, blended with your "
                    "own where you have them): not verified for WoW: Forever; an average over many disenchants")
VALUE_BASIS = "AH sales are valued after the AH cut; vendor sales at the vendor price; per unit of the start item"
DE_CLASSES = (2, 4)            # weapons, armour
DE_QUALITIES = (2, 3, 4)       # uncommon, rare, epic


@dataclass
class Price:
    value: int                  # copper per unit (AH market value, or vendor price)
    basis: str
    observed_at: int | None = None
    demand_per_day: float | None = None
    units_listed: int | None = None
    share: float | None = None  # your share of its sales (market/demand.share): measured, else 25%
    conf: float | None = None   # the shared trust model's confidence (market/quote.py)
    flags: tuple = ()           # stale, thin, lone_high, diverging, provisional, falling
    age: int | None = None      # seconds since the newest observation behind the price
    share_basis: dict | None = None   # what `share` rests on (the demand estimate's share_basis), when known
    demand_external: str | None = None   # market/demand.external_kind of the rate (None: Gold Intel's own, no key)


@dataclass
class Plan:
    """How one unit of `item` is turned into gold (kind=sell/vendor/craft/disenchant) or acquired
    (kind=ah/vendor_buy/craft). value = copper per unit of `item`."""
    kind: str
    item: int
    value: float
    detail: dict = field(default_factory=dict)
    children: list["Plan"] = field(default_factory=list)


class ShuffleEngine:
    def __init__(self, *, recipes, ah_price: Callable[[int], Price | None], vendor_buy: dict[int, int],
                 vendor_sell: dict[int, int], disenchant: Callable[[int], list[tuple[int, float]] | None],
                 cut: float, can_disenchant: bool, recipe_owner: dict[int, str] | None = None,
                 ah_buy: Callable[[int], Price | None] | None = None) -> None:
        """`ah_price` values what you SELL on the AH; `ah_buy` prices what you BUY there (GI-003: the two
        legs differ: a lone high listing is the buy price, never the median). Defaults to `ah_price`."""
        self.recipes = recipes
        self.ah, self.vbuy, self.vsell, self.de = ah_price, vendor_buy, vendor_sell, disenchant
        self.ah_buy = ah_buy or ah_price
        self.cut, self.can_de = cut, can_disenchant
        self.owner = recipe_owner or {}
        self.uses: dict[int, list] = {}
        self.makes: dict[int, list] = {}
        for r in recipes:
            for g in r.reagents:
                self.uses.setdefault(g.item_id, []).append(r)
            if len(r.outputs) == 1:
                self.makes.setdefault(r.outputs[0].item_id, []).append(r)
        self._out: dict[tuple[int, int], Plan | None] = {}
        self._acq: dict[tuple[int, int], Plan | None] = {}

    # ── turning one unit into gold ─────────────────────────────────────────
    def out(self, item: int, depth: int, path: frozenset = frozenset()) -> Plan | None:
        key = (item, depth)
        if key in self._out and not path:
            return self._out[key]
        best: Plan | None = None

        def consider(p: Plan | None):
            nonlocal best
            if p is not None and (best is None or p.value > best.value):
                best = p

        p = self.ah(item)
        if p and not p.basis.endswith("(thin)"):          # a lone listing isn't a price you can sell at
            consider(Plan("sell", item, p.value * (1 - self.cut),
                          {"price": p.value, "basis": p.basis, "cut": self.cut, "observed_at": p.observed_at,
                           "demand_per_day": p.demand_per_day, "units_listed": p.units_listed, "share": p.share,
                           "share_basis": p.share_basis, "conf": p.conf, "flags": list(p.flags), "age": p.age,
                           **_xs(p)}))
        if self.vsell.get(item):
            consider(Plan("vendor", item, float(self.vsell[item]), {"price": self.vsell[item]}))
        if depth > 0 and item not in path:
            sub = path | {item}
            mats = self.de(item) if self.can_de else None
            if mats:
                kids, total, unpriced = [], 0.0, []
                for mat, per in mats:
                    o = self.out(mat, depth - 1, sub)
                    if o is None:
                        unpriced.append(mat)       # no way to sell it: unknown, NOT worth 0; left out and listed
                        continue
                    kids.append(Plan(o.kind, mat, o.value, {**o.detail, "qty": per}, o.children))
                    total += per * o.value
                if kids:
                    consider(Plan("disenchant", item, total,
                                  {"materials": [(m, q) for m, q in mats], "unpriced_materials": unpriced,
                                   "yield_basis": DISENCHANT_BASIS}, kids))
            for r in self.uses.get(item, []):
                consider(self._craft_use(r, item, depth, sub))
        if not path:
            self._out[key] = best
        return best

    def _craft_use(self, r, item: int, depth: int, path: frozenset) -> Plan | None:
        need = next(g.quantity for g in r.reagents if g.item_id == item)
        kids, value = [], 0.0
        for o in r.outputs:
            q, _ = o.expected()
            po = self.out(o.item_id, depth - 1, path)
            if po is None:
                return None
            kids.append(Plan(po.kind, o.item_id, po.value, {**po.detail, "qty": q}, po.children))
            value += q * po.value
        others = []
        for g in r.reagents:
            if g.item_id == item:
                continue
            a = self.acquire(g.item_id, depth - 1, path)
            if a is None:
                return None
            others.append(Plan(a.kind, g.item_id, a.value, {**a.detail, "qty": g.quantity}, a.children))
            value -= g.quantity * a.value
        return Plan("craft", item, value / need,
                    {"recipe_id": r.recipe_id, "recipe": r.name, "profession": r.profession, "uses": need,
                     "known_by": self.owner.get(r.recipe_id), "other_reagents": others}, kids)

    # ── getting one unit ───────────────────────────────────────────────────
    def acquire(self, item: int, depth: int, path: frozenset = frozenset()) -> Plan | None:
        key = (item, depth)
        if key in self._acq and not path:
            return self._acq[key]
        best: Plan | None = None
        p = self.ah_buy(item)
        if p:
            best = Plan("ah", item, float(p.value), {"price": p.value, "basis": p.basis, "observed_at": p.observed_at,
                                                     "units_listed": p.units_listed, "demand_per_day": p.demand_per_day,
                                                     "conf": p.conf, "flags": list(p.flags), "age": p.age, **_xs(p)})
        if self.vbuy.get(item) and (best is None or self.vbuy[item] < best.value):
            best = Plan("vendor_buy", item, float(self.vbuy[item]), {"price": self.vbuy[item]})
        if depth > 0 and item not in path:
            sub = path | {item}
            for r in self.makes.get(item, []):
                q, _ = r.outputs[0].expected()
                kids, cost = [], 0.0
                for g in r.reagents:
                    a = self.acquire(g.item_id, depth - 1, sub)
                    if a is None:
                        break
                    kids.append(Plan(a.kind, g.item_id, a.value, {**a.detail, "qty": g.quantity}, a.children))
                    cost += g.quantity * a.value
                else:
                    if q > 0 and (best is None or cost / q < best.value):
                        best = Plan("craft", item, cost / q, {"recipe_id": r.recipe_id, "recipe": r.name,
                                                              "profession": r.profession, "yield": q,
                                                              "known_by": self.owner.get(r.recipe_id)}, kids)
        if not path:
            self._acq[key] = best
        return best

    # ── shuffles ───────────────────────────────────────────────────────────
    def shuffles(self, start_items, *, depth: int = MAX_DEPTH, min_roi: float = 0.05) -> list[dict]:
        found = []
        for item in start_items:
            buy = self.acquire(item, 0)
            if buy is None or buy.value <= 0:
                continue
            best = self.out(item, depth)
            if best is None or best.kind in ("sell", "vendor"):
                continue                                   # nothing beats selling it as is
            profit = best.value - buy.value
            spend = buy.value + _co_spend(best)           # every input you buy, not just this one
            if profit <= 0 or profit / spend < min_roi:
                continue
            sells = _final_sales(best)
            buys, crafts = shopping_per_unit(buy, best)
            found.append({"buys": buys, "crafts": crafts, "start_item": item, "buy": _plan_dict(buy), "route": _plan_dict(best),
                          "demand": demand_summary(sells, buy), "spend_per_unit": round(spend, 1),
                          "profit_per_unit": round(profit, 1), "roi": round(profit / spend, 4),
                          "steps": _count_steps(best), "professions": sorted(_professions(best)),
                          "needs_enchanting": _has(best, "disenchant"), "sells": sells,
                          "uses_disenchant_data": _has(best, "disenchant"),
                          # labels (additive): what the numbers rest on, and what was left out as unknown
                          "value_basis": VALUE_BASIS, "cut": self.cut, "estimate": True,
                          "disenchant_basis": DISENCHANT_BASIS if _has(best, "disenchant") else None,
                          "unpriced_materials": sorted({m for x in _walk(best) if x.kind == "disenchant"
                                                        for m in x.detail.get("unpriced_materials") or []}),
                          "profit_is_lower_bound": any(x.detail.get("unpriced_materials") for x in _walk(best)
                                                       if x.kind == "disenchant")})
        # The same chain shows up once per reagent you could "start" from; keep one row per chain,
        # starting from the input you spend the most on.
        by_sig: dict[tuple, dict] = {}
        for f in found:
            f["first_uses"] = f["route"].get("uses", 1) if f["route"]["kind"] == "craft" else 1
            f["spend_per_run"] = f["spend_per_unit"] * f["first_uses"]
            f["profit_per_run"] = round(f["profit_per_unit"] * f["first_uses"], 1)
            sig = _signature(f["route"])
            if sig not in by_sig or f["spend_per_run"] > by_sig[sig]["spend_per_run"]:
                by_sig[sig] = f
        # one row per thing you end up selling (and chain length): other inputs into the same product
        # are listed as alternatives instead of filling the table with the same trade
        by_product: dict[tuple, dict] = {}
        for f in sorted(by_sig.values(), key=lambda s: -s["profit_per_run"]):
            k = (tuple(sorted(x["item"] for x in f["sells"])), f["steps"])
            if k in by_product:
                by_product[k].setdefault("alternatives", []).append(
                    {"start_item": f["start_item"], "profit_per_run": f["profit_per_run"], "roi": f["roi"]})
            else:
                by_product[k] = f
        return list(by_product.values())


# No share constant of its own (GF-03): each product's share is market/demand.share(estimate) (measured, else assumed
# from the competing listings, else the default), carried on the Price; demand.DEFAULT_SHARE only when a caller
# passed none. DEMAND_SHARE is kept as a name for that fallback.
DEMAND_SHARE = DEFAULT_SHARE


def demand_summary(sells: list[dict], buy: Plan) -> dict:
    """How much of this shuffle the markets can take per day. For each product sold on the AH: its
    estimated demand (upper bound) x your share of its sales (the product's own: measured / competing listings /
    default; demand.DEFAULT_SHARE when none was given), divided by how many units one input yields -> inputs per
    day that product can absorb. The tightest product is the bottleneck; `share` / `share_basis` are its own.
    Vendor sales have unlimited demand."""
    limits, unknown = [], []
    for s in sells:
        if s["how"] == "vendor" or s["qty"] <= 0:
            continue
        d = s.get("demand_per_day")
        if d is None:
            unknown.append(s["item"])
        else:
            given = bool(s.get("share"))
            sh = s["share"] if given else DEFAULT_SHARE
            basis = s.get("share_basis") if given else {"source": "default", "label": f"default {DEFAULT_SHARE:.0%}"}
            limits.append((d * sh / s["qty"], s["item"], d, sh, basis))
    share, share_basis = None, None
    if unknown:
        level, per_day, bottleneck = "unknown", None, unknown[0]
    elif not limits:
        level, per_day, bottleneck = "unlimited (vendor)", None, None
    else:
        per_day, bottleneck, d, share, share_basis = min(limits, key=lambda x: (x[0], x[1]))
        level = "high" if d >= 100 else "medium" if d >= 10 else "low" if d > 0 else "none seen"
        per_day = round(per_day, 1)
    return {"level": level, "inputs_per_day": per_day, "bottleneck_item": bottleneck, "share": share,
            "share_basis": share_basis,
            "input_listed": buy.detail.get("units_listed"), "input_demand_per_day": buy.detail.get("demand_per_day")}


def _signature(d: dict) -> tuple:
    out = []

    def walk(x):
        out.append((x["kind"], x.get("recipe_id"), x["item"] if x["kind"] in ("sell", "vendor") else None))
        for c in x.get("children", []):
            walk(c)
    walk(d)
    return tuple(out)


def _xs(p: Price) -> dict:
    """The external marker of a price's demand rate, only when TSM's figures shaped it (no key otherwise)."""
    return {"demand_method": "external_house" if p.demand_external == "house" else "lifecycle_v2",
            "demand_external": p.demand_external} if p.demand_external else {}


def _plan_dict(p: Plan) -> dict:
    d = {"kind": p.kind, "item": p.item, "value": round(p.value, 2), **{k: v for k, v in p.detail.items()
                                                                       if k != "other_reagents"}}
    if p.detail.get("other_reagents"):
        d["other_reagents"] = [_plan_dict(x) for x in p.detail["other_reagents"]]
    if p.children:
        d["children"] = [_plan_dict(c) for c in p.children]
    return d


def _walk(p: Plan):
    yield p
    for c in p.children:
        yield from _walk(c)
    for c in p.detail.get("other_reagents") or []:
        yield from _walk(c)


def _count_steps(p: Plan) -> int:
    return sum(1 for x in _walk(p) if x.kind in ("craft", "disenchant"))


def _professions(p: Plan) -> set[str]:
    out = {x.detail.get("profession") for x in _walk(p) if x.kind == "craft" and x.detail.get("profession")}
    if _has(p, "disenchant"):
        out.add("Enchanting")
    return out


def _has(p: Plan, kind: str) -> bool:
    return any(x.kind == kind for x in _walk(p))


def _final_sales(p: Plan, mult: float = 1.0) -> list[dict]:
    """What you end up selling per unit of the starting item."""
    out: list[dict] = []
    if p.kind in ("sell", "vendor"):
        return [{"item": p.item, "qty": round(mult, 6), "how": "AH" if p.kind == "sell" else "vendor",
                 "demand_per_day": p.detail.get("demand_per_day"), "units_listed": p.detail.get("units_listed"),
                 "share": p.detail.get("share"), "share_basis": p.detail.get("share_basis"),
                 "conf": p.detail.get("conf"), "flags": p.detail.get("flags") or [], "age": p.detail.get("age"),
                 **{k: p.detail[k] for k in ("demand_method", "demand_external") if p.detail.get(k)}}]
    per = 1.0 / p.detail["uses"] if p.kind == "craft" else 1.0
    for c in p.children:
        out += _final_sales(c, mult * per * c.detail.get("qty", 1))
    return out


def _co_spend(p: Plan) -> float:
    """What else you buy per unit of the start item: co-reagents of every craft along the route."""
    if p.kind == "craft":
        need = p.detail.get("uses") or 1
        total = sum((o.detail.get("qty") or 1) * o.value for o in p.detail.get("other_reagents") or []) / need
        total += sum((c.detail.get("qty") or 1) / need * _co_spend(c) for c in p.children)
        return total
    if p.kind == "disenchant":
        return sum((c.detail.get("qty") or 1) * _co_spend(c) for c in p.children)
    return 0.0


def shopping_per_unit(buy: Plan, route: Plan) -> tuple[list[dict], list[dict]]:
    """Everything you buy, and every intermediate craft you make, per unit of the start item.

    Follows crafted reagents (Arcanite Bar, Thorium Bar...) down to the materials you buy for them, so a
    cart built from this has every input of every step. Quantities are per start item: multiply by the
    batch. Each buy says which crafts it is for and when its price was observed."""
    buys: dict[tuple[int, str], dict] = {}
    crafts: dict[tuple[int, int], dict] = {}

    def add_buy(p: Plan, qty: float, why: str | None) -> None:
        e = buys.setdefault((p.item, p.kind), {"item": p.item, "kind": p.kind, "qty": 0.0, "value": round(p.value, 2),
                                                "observed_at": p.detail.get("observed_at"),
                                                "conf": p.detail.get("conf"), "flags": p.detail.get("flags") or [],
                                                "age": p.detail.get("age"),
                                                "basis": p.detail.get("basis") or ("vendor" if p.kind == "vendor_buy" else None),
                                                "for": []})
        e["qty"] += qty
        if why and why not in e["for"]:
            e["for"].append(why)

    def acquire(p: Plan, qty: float, why: str | None) -> None:
        if p.kind in ("ah", "vendor_buy"):
            add_buy(p, qty, why)
        elif p.kind == "craft":
            n = qty / (p.detail.get("yield") or 1)
            c = crafts.setdefault((p.detail.get("recipe_id"), p.item), {
                "recipe_id": p.detail.get("recipe_id"), "recipe": p.detail.get("recipe"), "item": p.item,
                "profession": p.detail.get("profession"), "known_by": p.detail.get("known_by"),
                "crafts": 0.0, "makes": 0.0, "intermediate": True})
            c["crafts"] += n
            c["makes"] += qty
            for k in p.children:
                acquire(k, n * (k.detail.get("qty") or 1), p.detail.get("recipe"))

    def use(p: Plan, mult: float, why: str | None) -> None:
        if p.kind == "craft":
            n = mult / (p.detail.get("uses") or 1)
            c = crafts.setdefault((p.detail.get("recipe_id"), p.item), {
                "recipe_id": p.detail.get("recipe_id"), "recipe": p.detail.get("recipe"), "item": p.item,
                "profession": p.detail.get("profession"), "known_by": p.detail.get("known_by"),
                "crafts": 0.0, "makes": 0.0, "intermediate": False})
            c["crafts"] += n
            for o in p.detail.get("other_reagents") or []:
                acquire(o, n * (o.detail.get("qty") or 1), p.detail.get("recipe"))
            for k in p.children:
                use(k, n * (k.detail.get("qty") or 1), p.detail.get("recipe"))
        elif p.kind == "disenchant":
            for k in p.children:
                use(k, mult * (k.detail.get("qty") or 1), "Disenchant")

    acquire(buy, 1.0, None)
    use(route, 1.0, None)
    out_b = [{**e, "qty": round(e["qty"], 6), "start": e["item"] == buy.item} for e in buys.values()]
    out_c = [{**c, "crafts": round(c["crafts"], 6), "makes": round(c["makes"], 6)} for c in crafts.values()]
    return out_b, out_c

"""Profession Planner: the AH credit for what you make, capped by what the AH will actually buy (ENG-011).

The route credits each craft's product (madecredit.pick). Counted at its AH value after the cut, that
assumed every unit made sells; a Tailoring route making 60 shirts at a house that buys two a day then
showed a net cost of 0. Here, for the whole plan:

    units      U = sum over the plan's legs that make the item of expected crafts x units per craft
    sold       f = DepositRisk.sell_through(U units, the item's demand, the units listed cheaper than the
                   sell quote): the expected share of U that sells before you stop relisting (your own
                   auctions of it when there are enough, else the demand model; market/expiry.py)
    each       expected AH credit per unit = f x AH value after the cut + (1 - f) x vendor price
               (what doesn't sell goes to a vendor). Demand unknown: f = 0 (the vendor price only:
               no evidence the AH buys it; never assumed).

The route is planned again with those per-craft credits (so it can pick a recipe whose product
sells), then the shown plan's totals are recomputed with f for the units that plan makes.
Disenchant and vendor credits are not capped (a vendor buys everything; disenchant materials are
shown with their own basis).
"""
from __future__ import annotations

from typing import Callable

ROUNDS = 2                      # plan -> cap -> plan again -> cap the shown plan


def units_made(legs: list[dict], makes: dict[int, tuple]) -> dict[int, float]:
    """{made item: expected units} over the plan's craft legs."""
    out: dict[int, float] = {}
    for leg in legs:
        if leg.get("kind") != "craft":
            continue
        mk = makes.get(leg["recipe_id"])
        if mk and mk[0]:
            out[mk[0]] = out.get(mk[0], 0.0) + leg["expected_crafts"] * (mk[1] or 1)
    return out


def expected_each(ah_each: int | None, vendor_each: int | None, fraction: float | None) -> float:
    """Expected credit per unit made: the expected share at the AH value, the rest at the vendor price."""
    ah, v = ah_each or 0, vendor_each or 0
    if not ah or ah <= v:
        return float(v)                       # the AH never pays more than the vendor: vendor (as pick())
    f = min(1.0, max(0.0, fraction or 0.0))
    return f * ah + (1 - f) * v


def reprice(plan: dict, credit_by_recipe: dict[int, int]) -> dict:
    """The plan's legs and totals with new per-craft credits (a credit only lowers a craft's cost to 0)."""
    net = 0.0
    for leg in plan["legs"]:
        if leg.get("kind") != "craft" or leg["recipe_id"] not in credit_by_recipe:
            net += leg.get("expected_cost") or 0
            continue
        c = credit_by_recipe[leg["recipe_id"]]
        cost = max(0, leg["cost_per_craft"] - c) * leg["expected_crafts"]
        leg["credit_per_craft"] = c
        leg["expected_cost"] = round(cost)
        leg["credit_total"] = max(0, (leg.get("gross_cost") or 0) - leg["expected_cost"])
        net += leg["expected_cost"]
    plan["materials_cost"] = plan["net_cost"] = round(net)
    plan["total_cost"] = plan["net_cost"] + (plan.get("learn_cost") or 0)
    plan["credit_total"] = max(0, (plan.get("gross_cost") or 0) - plan["net_cost"])
    return plan


def cap(item_units: dict[int, float], sell_through: Callable[[int, int], dict],
        ah_each: Callable[[int], int | None], vendor_each: Callable[[int], int | None]) -> dict[int, dict]:
    """Per made item: {"units", "fraction", "sold_units", "ah_each", "vendor_each", "each", "basis",
    "source"} for selling `units` of it."""
    out = {}
    for item, u in item_units.items():
        n = max(1, int(round(u)))
        ah, v = ah_each(item), vendor_each(item)
        st: dict = sell_through(item, n) if ah and ah > (v or 0) else {"fraction": None, "source": None,
                                                                 "basis": "no AH value above the vendor price"}
        f: float | None = st.get("fraction")
        each = expected_each(ah, v, f)
        if not ah or ah <= (v or 0):
            basis = "vendor price: the AH doesn't pay more"
        elif f is None:
            basis = ("no demand evidence for it at this house: counted at the vendor price only "
                     f"({st.get('basis') or 'demand unknown'})")
        else:
            basis = (f"about {f:.0%} of the {n} you make expected to sell on the AH ({st.get('basis')}); "
                     "the rest at the vendor price")
        out[item] = {"units": round(u, 1), "fraction": f, "sold_units": round(u * (f or 0), 1), "ah_each": ah,
                     "vendor_each": v or 0, "each": round(each, 1), "source": st.get("source"), "basis": basis}
    return out

"""Cooldown crafts (transmutes, Mooncloth...): profit per craft and per 24 hours of cooldown.

A recipe with a cooldown can be made once per cooldown, so what matters is what one craft earns and how
often it can be made, not how many the market would take. For every recipe of the shared recipe database
(recipe_catalog.cooldown_ms) with a cooldown of an hour or more whose output is an item:

  input cost   each reagent at the cheaper of buying it (vendor or AH: the buy quote) and making it from a
               recipe one of your characters knows (crafting/valuation.Cheapest + CraftedCost, the Crafting
               page's providers with make_or_buy on)
  output       the LOWER of the sell quote (live, outlier-guarded; else median / last seen) and the 30-day
               median, after the AH cut (crafting/profit.calculate: the same line-by-line calculation as the
               Crafting page, so a missing price leaves the row incomplete with profit None, never 0)
  per 24 h     profit x 24 h / cooldown: ONE craft per cooldown, made the moment it is ready. The game may
               share one cooldown between several recipes of a profession (not verified for Forever): each
               row stands alone, so the rows are alternatives, not a sum.

The numbers are ESTIMATES from AH snapshots: no deposit, no sell-through and no vendor fallback are
modelled here, and nothing is guaranteed.
"""
from __future__ import annotations

import json

MIN_COOLDOWN_MS = 3_600_000
DAY_MS = 86_400_000

NOTES = [
    "ESTIMATE: profit per craft = output value after the AH cut minus the cost of the inputs; never a guarantee",
    "one craft per cooldown: profit per 24 h = profit per craft x 24 h / cooldown, as if made the moment it is ready",
    "output valued at the lower of the price now (sell quote) and the 30-day median",
    "inputs at the cheaper of buying (vendor or AH) and crafting with a recipe one of your characters here knows",
    "several recipes may share one cooldown in game (not verified for Forever): compare rows, don't add them up",
    "deposits, sell-through and vendoring the output are not included",
]


class LowerOfSellAndMedian:
    """An output's value for the cooldown ranking: the sell quote (crafting/valuation.SellQuoteProvider),
    lowered to the 30-day median (HistoricalProvider) when that is below it. The point keeps the sell
    quote's trust (how good the observation is); only the value is the more careful of the two."""

    def __init__(self, sell, median) -> None:
        self.sell, self.median = sell, median

    def price(self, item_id: int, variant: str | None = None):
        import dataclasses
        pp = self.sell.price(item_id, variant)
        if pp is None:
            return None                      # the sell quote already falls back to the median when nothing is listed
        md = self.median.price(item_id, variant)
        if md is None or md.value >= pp.value:
            return pp
        return dataclasses.replace(pp, value=md.value, method="historical_median_30d",
                                   notes=tuple(pp.notes) + (f"valued at the 30-day median ({md.value}c), below the "
                                                            f"price now ({pp.value}c)",))


def catalog_rows(repo, min_cooldown_ms: int = MIN_COOLDOWN_MS) -> list[dict]:
    """recipe_catalog rows with a cooldown of at least `min_cooldown_ms`, longest first, with what the
    catalogue says about learning them."""
    rows = repo.query("SELECT recipe_id, name, profession, reagents, makes_item, makes_qty, learn, teach_item, teach_skill, "
                      "cooldown_ms FROM recipe_catalog WHERE cooldown_ms >= ? ORDER BY cooldown_ms DESC, recipe_id",
                      (int(min_cooldown_ms),))
    return [dict(r) for r in rows]


def learn_source(row: dict, names: dict | None = None) -> dict:
    """How the catalogue says a recipe is learned: trainer | auto | item (with the item that teaches it)."""
    how = row.get("learn")
    out = {"learn": how, "teach_item": row.get("teach_item"), "teach_skill": row.get("teach_skill"),
           "teach_item_name": (names or {}).get(str(row.get("teach_item"))) if row.get("teach_item") else None}
    item = out["teach_item_name"] or (f"item {row['teach_item']}" if row.get("teach_item") else None)
    skill = f" (skill {row['teach_skill']})" if row.get("teach_skill") else ""
    out["text"] = {"trainer": "taught by a profession trainer" + skill,
                   "auto": "learned automatically with the profession",
                   "item": f"taught by {item or 'a recipe item'}" + skill}.get(how or "", "source not in the recipe database")
    return out


def reagent_ids(row: dict) -> list[int]:
    try:
        return [int(i) for i, _q in json.loads(row.get("reagents") or "[]")]
    except (TypeError, ValueError):
        return []


def row_for(cat: dict, result, *, demand: dict | None, owners: list[str], known: bool, names: dict, trust: dict,
            legs: list[dict], out_quote) -> dict:
    """One ranking row from a crafting/profit.CraftResult of ONE craft. `demand` = the output's sales
    estimate (market/demand.py), `owners` = your characters at this house who know the recipe, `known` =
    the recipe counts as known here (a recipe the addon captured without saying whose it is has no owner)."""
    cd = int(cat["cooldown_ms"])
    per_day = DAY_MS / cd
    main = result.outputs[0]
    missing = ([{"item_id": x.item_id, "name": names.get(str(x.item_id)), "role": "reagent"}
                for x in result.reagents if x.unit_cost is None]
               + [{"item_id": o.item_id, "name": names.get(str(o.item_id)), "role": "output"}
                  for o in result.outputs if o.net is None])
    d = demand or {}
    profit = result.profit if result.complete else None
    flags = list(trust.get("flags") or [])
    if "estimate" not in flags:
        flags.append("estimate")
    caveats = []
    made = main.expected_qty * per_day
    lo = d.get("lo80")
    if result.complete and d.get("units_per_day") is None:
        caveats.append("no sales estimate for the output here: whether it sells is unknown")
    elif result.complete and (d.get("prior_only") or not lo):
        caveats.append("no sale of the output seen in the snapshots: it may not sell at this price")
    elif result.complete and lo is not None and made > lo:
        caveats.append(f"crafting every cooldown makes {made:g} a day, more than the low end of estimated sales ({lo:g} a day)")
    return {
        "recipe_id": int(cat["recipe_id"]), "name": cat["name"], "profession": cat["profession"],
        "cooldown_ms": cd, "cooldown_h": round(cd / 3_600_000, 2), "crafts_per_24h": round(per_day, 3),
        "output": {"item_id": main.item_id, "name": names.get(str(main.item_id)), "quantity": main.expected_qty,
                   "unit_value": main.unit_value, "net": main.net, "ah_cut": main.ah_cut if main.net is not None else None,
                   "price_now": getattr(out_quote, "live_value", None), "median_30d": getattr(out_quote, "median", None),
                   "valued_at": (main.price.method if main.price else None)},
        "reagents": legs,
        "material_cost": result.material_cost, "net_revenue": result.net_revenue,
        "profit": profit, "roi": result.roi if result.complete else None,
        "profit_per_24h": round(profit * per_day) if profit is not None else None,
        "sold_per_day": d.get("units_per_day"), "sold_lo80": d.get("lo80"), "sold_hi80": d.get("hi80"),
        "demand_trust": d.get("label"), **_xs_keys(d),
        "known": bool(known), "known_by": owners, "needs_recipe": not known,
        "learn": learn_source(cat, names),
        "complete": result.complete, "missing": missing,
        "missing_text": ("no price for: " + ", ".join(f"{m['name'] or 'item ' + str(m['item_id'])} ({m['role']})"
                                                       for m in missing)) if missing else None,
        "caveats": caveats, "assumptions": list(result.assumptions), "data_as_of": result.data_as_of,
        "estimate": True,
        **{k: trust.get(k) for k in ("quote", "conf", "age", "basis")}, "flags": flags,
    }


def _xs_keys(d: dict | None) -> dict:
    from ..market.demand import external_keys
    return external_keys(d)


def sort_rows(rows: list[dict]) -> list[dict]:
    """Complete rows by profit per 24 h (best first), then the incomplete ones by name."""
    done = sorted((r for r in rows if r["complete"]), key=lambda r: -(r["profit_per_24h"] or 0))
    return done + sorted((r for r in rows if not r["complete"]), key=lambda r: r["name"])

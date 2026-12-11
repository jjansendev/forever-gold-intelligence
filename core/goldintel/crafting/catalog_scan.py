"""Whole-catalogue craft scan: every recipe of the shared recipe database, not only the ones you know.

The rows come from the Crafting page's own ranking (services.crafting(catalog=True) ->
crafting/ranking.rank -> crafting/profit.calculate): this module computes no price and no profit. It
splits the profitable rows into "you can craft" and "needs recipe" (with how the catalogue says it is
learned) and guards against the false positives a house-wide scan throws up:

  (a) evidence of sales   the LOW end of the output's estimated sales must be above MIN_SOLD_LO a day; a
                          row without it is counted (`filtered.no_sales_evidence`), not listed: a margin
                          on something nobody buys is not an opportunity
  (b) gear                an output that is a weapon or armour (not a commodity) carries the caveat "sales
                          estimate may include relisted auctions": a unique item that is cancelled and
                          reposted looks like a sale to the snapshot comparison
  (c) thin market         fewer than THIN_LISTINGS current listings of the output: caveat "thin market"
                          (one seller sets the price)
  (d) too good to be true a return above flipping/engine.SUSPECT_ROI (300%) is FLAGGED (`suspect_margin`),
                          not hidden, and ranked after the rows without that flag

Order within a list: rows without a thin market first, by profit per craft; then thin markets; then the
flagged margins.

Estimates only; nothing here is a guaranteed profit.
"""
from __future__ import annotations

MIN_SOLD_LO = 0.2           # the low end of estimated sales a day (the shortage watch's threshold, market/watch.py)
THIN_LISTINGS = 3           # fewer current listings of the output than this = thin market
GEAR_CLASSES = (2, 4)       # client item class: weapon, armour

CAVEAT_GEAR = "sales estimate may include relisted auctions"
CAVEAT_THIN = "thin market"
CAVEAT_SUSPECT = "margin above the too-good-to-be-true bound: check the prices before acting"

_KEEP = ("recipe_id", "name", "profession", "material_cost", "net_revenue", "profit", "margin", "roi",
         "profit_before_deposit", "confidence", "est_days_to_sell", "data_as_of", "recipe_source",
         "quote", "conf", "age", "basis")


def is_gear(info: dict | None) -> bool | None:
    """True for a weapon or armour, False for anything else, None when the item's class isn't known."""
    if not info or info.get("class_id") is None:
        return None
    return int(info["class_id"]) in GEAR_CLASSES


def scan_row(r: dict, *, known: bool, owners: list[str], learn: dict | None, listed: dict | None,
             item_info: dict | None, names: dict, suspect_roi: float, cooldown_ms: int | None = None) -> dict:
    """A slim row of one profitable recipe with its caveats. `listed` = {"listings", "units"} of the output
    now (None values = not listed now), `item_info` = the output's item row."""
    out = r["outputs"][0]
    caveats, flags = [], list(r.get("flags") or [])
    gear = is_gear(item_info)
    if gear:
        caveats.append(CAVEAT_GEAR)
    elif gear is None:
        caveats.append("item class unknown: if it is gear, the sales estimate may include relisted auctions")
    n = (listed or {}).get("listings")
    thin = n is None or n < THIN_LISTINGS
    if thin:
        caveats.append(CAVEAT_THIN + (f" ({n} listing(s) now)" if n is not None else " (not listed now)"))
        if "thin" not in flags:
            flags.append("thin")
    suspect = r.get("roi") is not None and r["roi"] > suspect_roi
    if suspect:
        caveats.append(CAVEAT_SUSPECT + f" (return {r['roi']:.0%}, bound {suspect_roi:.0%})")
        flags.append("suspect_margin")
    if cooldown_ms and cooldown_ms >= 60_000:
        caveats.append(f"on a {cooldown_ms / 3_600_000:g} h cooldown: one craft per cooldown (see the cooldown ranking)")
    if "estimate" not in flags:
        flags.append("estimate")
    return {**{k: r.get(k) for k in _KEEP}, "cooldown_ms": cooldown_ms or None,
            "output_item": out["item_id"], "output_name": names.get(str(out["item_id"])),
            "output_qty": out["expected_qty"], "output_unit_value": out["unit_value"],
            "reagents": [{"item_id": x["item_id"], "name": names.get(str(x["item_id"])), "quantity": x["quantity"],
                          "unit_cost": x["unit_cost"], "total": x["total"], "basis": x.get("basis")} for x in r["reagents"]],
            "sold_per_day": r.get("liquidity_units_per_day"), "sold_lo80": r.get("demand_lo80"),
            "sold_hi80": r.get("demand_hi80"), "demand_trust": r.get("demand_trust"),
            **{k: r[k] for k in ("demand_method", "demand_external") if r.get("demand_external")},
            "listings_now": n, "units_listed_now": (listed or {}).get("units"),
            "gear": gear, "thin_market": thin, "suspect_margin": suspect, "caveats": caveats,
            "known": known, "known_by": owners, "needs_recipe": not known, "learn": None if known else learn,
            "flags": flags, "estimate": True}


def split(rows: list[dict], *, known_of, owners_of, learn_of, listed_of, info_of, names: dict, suspect_roi: float,
          min_sold_lo: float = MIN_SOLD_LO, limit: int = 50, offset: int = 0, profession: str | None = None,
          cooldown_of=lambda rid: None) -> dict:
    """The two lists (paged with limit/offset, each on its own) and what was left out and why.
    rows: the "all" rows of the Crafting ranking. The *_of arguments are lookups by recipe id (known_of,
    owners_of, learn_of) or output item id (listed_of, info_of)."""
    can: list[dict] = []
    need: list[dict] = []
    filtered = {"missing_prices": 0, "unprofitable": 0, "no_sales_evidence": 0}
    total = 0
    for r in rows:
        if profession and r.get("profession") != profession:
            continue
        total += 1
        if not r.get("complete") or not r.get("outputs"):
            filtered["missing_prices"] += 1
            continue
        if (r.get("profit") or 0) <= 0:
            filtered["unprofitable"] += 1
            continue
        lo = r.get("demand_lo80")
        if lo is None or lo <= min_sold_lo:               # (a): unknown sales are not evidence of sales
            filtered["no_sales_evidence"] += 1
            continue
        item = r["outputs"][0]["item_id"]
        rid = r["recipe_id"]
        known = bool(known_of(rid))
        row = scan_row(r, known=known, owners=owners_of(rid), learn=learn_of(rid), listed=listed_of(item),
                       item_info=info_of(item), names=names, suspect_roi=suspect_roi, cooldown_ms=cooldown_of(rid))
        (can if known else need).append(row)
    for lst in (can, need):                              # thin markets after the others, flagged margins last
        lst.sort(key=lambda x: (x["suspect_margin"], x["thin_market"], -(x["profit"] or 0), x["recipe_id"]))
    limit, offset = max(1, int(limit)), max(0, int(offset))

    def page(lst: list[dict]) -> dict:
        return {"total": len(lst), "rows": lst[offset:offset + limit],
                "suspect_margin": sum(1 for x in lst if x["suspect_margin"]),
                "thin_market": sum(1 for x in lst if x["thin_market"]), "gear": sum(1 for x in lst if x["gear"])}
    return {"can_craft": page(can), "needs_recipe": page(need), "limit": limit, "offset": offset,
            "recipes_evaluated": total, "filtered": filtered, "estimate": True,
            "rules": {"min_sold_lo": min_sold_lo, "thin_listings": THIN_LISTINGS, "suspect_roi": suspect_roi},
            "basis": (f"every recipe of the recipe database that makes an item, priced as the Crafting page prices it; "
                      f"listed when complete, profitable and the low end of the output's estimated sales is above "
                      f"{min_sold_lo:g} a day; caveats: gear (sales may include relists), under {THIN_LISTINGS} "
                      f"listings (thin market, ranked after the others), return above {suspect_roi:.0%} (flagged, ranked last)")}

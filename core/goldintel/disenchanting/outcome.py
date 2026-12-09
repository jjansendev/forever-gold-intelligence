"""The disenchant outcome of an item: the ONE function every disenchant number comes from.

de_outcome(info, table, price, cut=...) -> for the item's band (class, quality, item level; wands never):
  per material   chance per disenchant, quantity range when it comes (lo-hi), expected units (per), the
                 price each (the sell quote, before the cut), what it nets after the AH cut, and its
                 expected value per disenchant (per x price; net after the cut), with the quote's trust
  total          the expected value of one disenchant (value before the cut, net after it)
  rates          which rates were used (disenchanting/rates.py): "your rates (n)", "blended" or "typical"

Used by the item tooltip and the Item page (Services.disenchant_value), the Disenchant finder, the levelling
planner's made-item credit (crafting/madecredit.de_value), the in-game data file and the Item intel tab.
A table that isn't a RatedTable (tests, older callers) gives the typical rates. Expected values are averages
over many disenchants: one disenchant can give more or less. An estimate, never a guarantee.

Basis labels (every outcome and every material row carries `yield_basis`): the "typical" rates are Everloot's
player-reported results or, failing that, a built-in Classic-era table: NOT verified for WoW: Forever. Only
"your rates" are observations of this game. A material with no price is not worth 0: its row has value None,
it is listed in `unpriced`, and the outcome says `complete` False ("value"/"net" are then a LOWER bound over the
priced materials only, `priced_share` says how much of the yield they cover).
"""
from __future__ import annotations

from typing import Any, Callable

from ..market.quote import combine


def _unit(p) -> tuple[int | None, Any, dict]:
    """A price callback's answer -> (copper each, the PriceQuote behind it or None, extra fields)."""
    if p is None:
        return None, None, {}
    if isinstance(p, (int, float)):
        return (int(p) if p else None), None, {}
    v = getattr(p, "value", None)
    if hasattr(p, "fields") and hasattr(p, "confidence"):            # a PriceQuote
        return (int(v) if v else None), p, {}
    q = getattr(p, "quote", None)                                       # a PricePoint (crafting/valuation.py)
    extra = {"method": getattr(p, "method", None), "observed_at": getattr(p, "observed_at", None)}
    return (int(v) if v else None), (q if hasattr(q, "confidence") else None), extra


YIELD_BASIS = {
    "typical": "typical rates (player-reported / Classic-era table): not verified for WoW: Forever",
    "blended": "your disenchants blended with the typical rates (player-reported / Classic-era table, not "
               "verified for WoW: Forever)",
    "yours": "your own disenchants (observed)",
}


def yield_basis(rates: dict) -> dict:
    """{"source", "label", "verified"} for the rates a band uses (rates_of)."""
    src = rates.get("source") or "typical"
    return {"source": src, "label": YIELD_BASIS.get(src, YIELD_BASIS["typical"]), "n": rates.get("n", 0),
            "verified": src == "yours"}


def rates_of(table, band: dict) -> dict:
    """The rates a table uses for a band; a plain table: its typical rates."""
    if hasattr(table, "rates"):
        return table.rates(band["band_id"])
    typ = table.typical(band["band_id"]) if hasattr(table, "typical") else \
        [{"item_id": m, "per": p, "chance": None, "lo": None, "hi": None} for m, p in table.mats.get(band["band_id"]) or []]
    return {"source": "typical", "label": "typical", "n": 0, "weight": 0.0,
            "mats": sorted(typ, key=lambda m: (-m["per"], m["item_id"]))}


def de_outcome(info: dict, table, price: Callable[[int], object], *, cut: float,
               names: Callable[[int], str | None] | None = None) -> dict | None:
    """None when the item can't be disenchanted or no band covers it. price(mat) -> int copper, a PriceQuote
    or a PricePoint (None: no price; that material counts 0 and is listed in 'unpriced')."""
    band = table.band(info)
    if not band:
        return None
    r = rates_of(table, band)
    if not r["mats"]:
        return None
    rows, gross, priced, weight, quotes, unpriced = [], 0.0, 0.0, 0.0, [], []
    yb = yield_basis(r)
    for m in r["mats"]:
        unit, q, extra = _unit(price(m["item_id"]))
        per = float(m["per"])
        weight += per
        ch = m.get("chance")
        when = per / ch if ch else None                       # average units when it comes
        row = {"item_id": m["item_id"], "name": names(m["item_id"]) if names else None,
               "chance": ch, "lo": m.get("lo"), "hi": m.get("hi"), "per": round(per, 3),
               "when": round(when, 2) if when else None,
               "unit": unit, "net_unit": round(unit * (1 - cut)) if unit else None,
               "value": round(per * unit) if unit else None, "net_value": round(per * unit * (1 - cut)) if unit else None,
               "priced": bool(unit), "yield_basis": yb["source"], **extra}
        if q is not None:
            f = q.fields()
            row.update(conf=f["conf"], age=f["age"], basis=f["basis"], flags=f["flags"])
            quotes.append(q)
        if unit:
            gross += per * unit
            priced += per
        else:
            unpriced.append(m["item_id"])
        rows.append(row)
    out = {"band": band.get("label") or band["band_id"], "band_id": band["band_id"], "windows": band.get("windows"),
           "rates": {k: r[k] for k in ("source", "label", "n", "weight")}, "materials": rows,
           "value": round(gross) if priced else None, "net": round(gross * (1 - cut)) if priced else None,
           "cut": cut, "priced_share": round(priced / weight, 3) if weight else 0.0, "unpriced": unpriced,
           # a material without a price is unknown, not worth 0: the totals above cover the priced ones only
           "complete": not unpriced,
           "incomplete_reason": (f"{len(unpriced)} of {len(rows)} material(s) have no price: value and net cover the "
                                 "priced materials only (a lower bound)") if unpriced else None,
           "yield_basis": yb, "value_basis": "expected value per disenchant; net is after the AH cut "
                                              f"({cut:.0%}) on every material",
           "estimate": True}
    if quotes:
        t = combine(quotes)
        out["trust"] = {"conf": t["conf"], "age": t["age"], "basis": t["basis"], "flags": t["flags"]}
    return out


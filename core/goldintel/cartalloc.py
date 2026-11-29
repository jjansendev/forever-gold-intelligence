"""Divide the cart by the capital you have (the Cart page's "Fit to my capital" view, and the same split in
game: addon/GoldIntel/CartFit.lua). A view, never a change to the cart: it says how many units of each line
to buy with the gold you have now.

Inputs per line (in the cart's order): k (key), q (units still to buy: the line's quantity minus what the
game reported bought), max (the price limit per unit: what a unit costs at most), p (expected profit per
unit, or None when there is no estimate). Units are whole; any number from 0 to q of a line can be bought
(a commodity line part of a stack, a single-item line unit by unit, each unit whole).

Modes:
  best  "Best return first" (default): lines by expected profit per gold spent (p / max) from the highest,
        ties in the cart's order; lines without a profit estimate after them, in the cart's order. Each line
        takes as many units as still fit (a line that doesn't fit is skipped; smaller ones after it may fit).
  prop  "Proportional": every line scaled by the same factor f = min(1, capital / total cost), rounded down
        to whole units.
Never more than a line's quantity, never more than the capital in all. A line without a price limit (max
missing or 0) can't be costed: it gets nothing ("no price").

The Lua twin must give identical results: core/tests/test_cartalloc.py runs both on the shared cases in
core/tests/fixtures/cart_alloc_cases.json.
"""
from __future__ import annotations

from typing import Any

MODES = ("best", "prop")


def _int(v) -> int:
    try:
        return int(v)
    except (TypeError, ValueError, OverflowError):
        return 0


def allocate(lines: list[dict], capital: int, mode: str = "best") -> dict:
    """{lines: [{k, q, max, p, n, cost, state}] in the input order, capital, spent, left, total, mode}.
    state: all | part | none (doesn't fit) | no price | done (nothing left to buy)."""
    mode = mode if mode in MODES else "best"
    capital = max(0, _int(capital))
    out: list[dict[str, Any]] = []
    for i, ln in enumerate(lines):
        q, mx = max(0, _int(ln.get("q"))), _int(ln.get("max"))
        p = ln.get("p")
        p = None if p is None or isinstance(p, bool) else _int(p)
        out.append({"k": ln.get("k"), "q": q, "max": mx, "p": p, "n": 0, "cost": 0, "i": i})
    priced = [o for o in out if o["max"] > 0 and o["q"] > 0]
    total = sum(o["q"] * o["max"] for o in priced)
    if mode == "prop":
        if total > 0:
            num, den = min(capital, total), total           # f = num / den <= 1
            for o in priced:
                o["n"] = min(o["q"], o["q"] * num // den)
    else:
        known = sorted((o for o in priced if o["p"] is not None), key=lambda o: (-(o["p"] / o["max"]), o["i"]))
        unknown = [o for o in priced if o["p"] is None]
        left = capital
        for o in known + unknown:
            n = min(o["q"], left // o["max"])
            o["n"] = n
            left -= n * o["max"]
    spent = 0
    for o in out:
        o["cost"] = o["n"] * o["max"]
        spent += o["cost"]
        if o["q"] == 0:
            o["state"] = "done"
        elif o["max"] <= 0:
            o["state"] = "no price"
        elif o["n"] == o["q"]:
            o["state"] = "all"
        elif o["n"] > 0:
            o["state"] = "part"
        else:
            o["state"] = "none"
        del o["i"]
    return {"lines": out, "capital": capital, "spent": spent, "left": capital - spent, "total": total, "mode": mode}


HOUSE_ORDER = ("neutral", "alliance", "horde", "vendor")


def plan_cart(items: list[dict], capital: int, mode: str = "best", house: str = "all") -> dict:
    """The cart (cart_view's items: q, bought, max, profit_unit, from, ...) divided by `capital`.
    house = all: every line from one pool, with subtotals per house; else only the lines bought there
    (what the game does: only the house you stand at)."""
    rows = [it for it in items if house == "all" or it.get("from") == house]
    lines = [{"k": it.get("k"), "q": max(0, _int(it.get("q")) - _int(it.get("bought"))), "max": _int(it.get("max")),
              "p": it.get("profit_unit")} for it in rows]
    res = allocate(lines, capital, mode)
    for ln, it in zip(res["lines"], rows):
        ln.update({"id": it.get("id"), "name": it.get("name") or "", "from": it.get("from"), "group": it.get("group") or "cross",
                   "quantity": _int(it.get("q")), "bought": _int(it.get("bought"))})
    houses: list[dict[str, Any]] = []
    for hk in HOUSE_ORDER + tuple(sorted({str(ln["from"]) for ln in res["lines"]} - set(HOUSE_ORDER))):
        mine = [ln for ln in res["lines"] if ln["from"] == hk]
        if mine:
            houses.append({"house": hk, "lines": len(mine), "spent": sum(ln["cost"] for ln in mine),
                           "total": sum(ln["q"] * ln["max"] for ln in mine if ln["max"] > 0)})
    res.update(house=house, houses=houses)
    return res

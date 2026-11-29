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


# ── Send to game with "Fit to my capital" on: the split becomes the game's quantities ──────────────────
# The page's view is not enough: the game shows and buys what the data file says. At Send to game with
# the option on, the app keeps a snapshot of the split (FIT_SEND_SETTING) and every data file written
# after it gives each line q = what's bought + the allocated units, and q0 = the line's own quantity (the
# game shows "N of M"). It is a snapshot, not recomputed at each write: the gold you spend meanwhile is
# not counted twice. A line whose quantity changed since (edited, or another send) goes back to its own
# quantity; Send to game with the option off clears the snapshot (the next file has the full quantities).
FIT_SEND_SETTING = "cart.fit_send"


def send_snapshot(items: list[dict], plan: dict, *, mode: str, house: str, capital: int, source: str,
                  at: int) -> dict:
    """{mode, house, capital, source, at, q: {key: [line quantity, quantity for the game]}} from plan_cart's
    result. Only lines the plan covers (house = all: every line); a line's game quantity is bought + n."""
    by = {it.get("k"): it for it in items}
    q: dict[str, list[int]] = {}
    for ln in plan.get("lines") or []:
        it = by.get(ln.get("k"))
        if not it or ln.get("state") == "done":
            continue
        full, bought = _int(it.get("q")), _int(it.get("bought"))
        q[str(ln["k"])] = [full, min(full, bought + _int(ln.get("n")))]
    return {"mode": mode, "house": house, "capital": _int(capital), "source": source, "at": _int(at), "q": q}


def apply_snapshot(rows: list[dict], snap) -> int:
    """The data file's cart rows (k, q, ...) with the snapshot's quantities: q = the split, q0 = the line's
    own. A row whose quantity isn't the one the split was made for is left as it is. Returns how many changed."""
    if not isinstance(snap, dict) or not isinstance(snap.get("q"), dict):
        return 0
    n = 0
    for row in rows:
        v = snap["q"].get(row.get("k"))
        if not (isinstance(v, list) and len(v) == 2 and all(isinstance(x, int) and not isinstance(x, bool) for x in v)):
            continue
        full, fit = v
        if row.get("q") != full or not 0 <= fit < full:
            continue                     # edited since, or the split gives the whole line: nothing to show
        row["q0"] = full if "q0" not in row else row["q0"]
        row["q"] = fit
        n += 1
    return n

"""In-game "Deals & flips" tab (audit P5-03; contract: docs/INGAME_TABS.md; addon side: TabDeals.lua).

The rows of the dashboard's Flip & trade pages, per house, from the SAME service calls their API routes
make with the pages' default filters, so a row here shows the dashboard's numbers:

  flips       Flipping            (#/flips, GET /api/flips?strategy=<saved flip_strategy, else balanced>: svc.flips(m, st), the saved Short
                                   history choice; demoted rows hidden, as the page does by default)
  cross       Neutral <-> Faction (#/cross, GET /api/cross-ah?min_roi=0.15: svc.cross_ah(m, 0.15))
  tovendor    AH -> vendor        (#/vendorflips, GET /api/vendor-flips: svc.vendor_flips_both(m)["ah_to_vendor"])
  fromvendor  Vendor -> AH        (the same call's "vendor_to_ah")

The section may also carry `ev` = {<house kind>: {n, d, s}}: per house, the nearest raid event with a playbook in the next 30 days
(eventplaybook.py; the Events page), days until it, and up to 3 of its materials at or below their usual
price at that house. The tab's header shows it as "Upcoming: <raid> in N days - stock: ... (estimate)".

Nothing is recomputed here: each field is copied from the service row (money in copper, roi as the
API's fraction). The one exception is `cm` on Neutral <-> Faction rows, the cart's price limit, which
follows the dashboard's own "+ Cart" button (app.js cartButton: the dearest listing the row buys, +5%,
never above the break-even).

Row ids are the dashboard's cart identity (group + item [+ houses]): "flip:<item_key>",
"cross:<item_key>:<buy house>><sell house>", "vendor:<item id>", "vendor_ah:<item id>", so the same id
names the same row in both UIs. Each row carries the trust fields (cf, fl, ag, vd) of the same row in
the API; `ag` is minutes old when this section was built, and the section's own `t` (kept by the quick
write) dates it, so ages stay right after a cart send.
"""
from __future__ import annotations

import math

NAME = "deals"
VERSION = 1
BUDGET = 48 * 1024
# rows per list per house (the file is parsed whole at /reload): the header shows "top N of M"
LIMITS = {"flips": 20, "cross": 20, "tovendor": 12, "fromvendor": 12}
STRATEGY = "balanced"           # the Flipping page's default; the saved flip_strategy wins (TAB-PAR-001)
CROSS_MIN_ROI = 0.15            # the Neutral <-> Faction page's default "Min ROI 15%"
RISK = {"low": "l", "medium": "m", "high": "h"}
DEMAND = {"high": "h", "medium": "m", "low": "l", "none seen": "n", "unknown": "u"}


def _int(v):
    return None if v is None else round(v)


def _roi(v):
    return None if v is None else round(float(v), 4)


def _drop_none(d: dict) -> dict:
    return {k: v for k, v in d.items() if v is not None}


def _item_id(key) -> int | None:
    s = str(key).split("|")[0].split(":")[0]
    return int(s) if s.isdigit() else None


def _trust(ctx, o: dict, basis_key: str = "basis") -> dict:
    """Trust fields of a service row; rows that keep a human-readable `basis` carry the quote's in `quote_basis`."""
    if o.get("conf") is None:
        return {}
    if basis_key != "basis":
        o = {**o, "basis": o.get(basis_key)}
    return ctx.trust(o)


def cross_cart_max(o: dict, units: int, cap: int) -> int:
    """The price limit the dashboard's "+ Cart" puts on a Neutral <-> Faction row (app.js cartButton):
    the dearest listing the row actually buys, +5% for small moves, never above `cap` (the break-even)."""
    top, acc = 0, 0
    for u, q in sorted(o.get("tiers") or [], key=lambda t: t[0]):
        top = u
        acc += q
        if acc >= units:
            break
    if top:
        cap = min(cap, math.ceil(top * 1.05))
    return int(cap)


def flip_row(ctx, o: dict) -> dict:
    dr = o.get("deposit_risk") or {}
    return _drop_none({
        "id": f"flip:{o['item_key']}", "item": _item_id(o["item_key"]), "n": o.get("name") or "",
        "b": _int(o["buy_below"]), "u": _int(o.get("units_available")), "c": _int(o.get("acquisition_cost")),
        "s": _int(o.get("expected_resale_unit")), "ct": _int(o.get("ah_cut_total")), "p": _int(o["expected_net_profit"]),
        "im": _int(o.get("impact_cost")), "dp": _int(dr.get("cost")) if dr.get("known") else None,
        "r": _roi(o.get("roi")), "ds": o.get("est_days_to_sell"), "rk": RISK.get(o.get("risk") or ""),
        "lq": o.get("liquidity") or None, "pv": 1 if o.get("provisional") else None, **_trust(ctx, o)})


def cross_row(ctx, o: dict) -> dict:
    frm, to = o["direction"].split(" -> ")
    dr = o.get("deposit_risk") or {}
    sd = (o.get("sell_demand") or {})
    return _drop_none({
        "id": f"cross:{o['item_key']}:{frm}>{to}", "item": _item_id(o["item_key"]), "n": o.get("name") or "",
        "at": frm, "to": to,             # houses by faction, as the file keys them
        "b": _int(o["buy_below"]), "u": _int(o.get("units")), "c": _int(o.get("cost")), "s": _int(o.get("sell_unit")),
        "ct": _int(o.get("cut_total")), "p": _int(o["profit"]), "im": _int(o.get("impact_cost")),
        "dp": _int(dr.get("cost")) if dr.get("known") else None, "r": _roi(o.get("roi")),
        "dm": DEMAND.get(sd.get("level") or ""), "dd": sd.get("units_per_day"),
        "rk": RISK.get(o.get("risk") or ""), "th": 1 if o.get("theoretical") else None,
        "cm": cross_cart_max(o, int(o.get("units") or 0), int(o["buy_below"])), **_trust(ctx, o)})


def to_vendor_row(ctx, o: dict) -> dict:
    return _drop_none({
        "id": f"vendor:{o['item_id']}", "item": int(o["item_id"]), "n": o.get("name") or "",
        "u": _int(o.get("units")), "ch": _int(o.get("cheapest")), "b": _int(o.get("max_unit")),
        "vs": _int(o.get("vendor_sell")), "c": _int(o.get("cost")), "p": _int(o.get("profit")),
        "r": _roi(o.get("roi")), **_trust(ctx, o)})


def from_vendor_row(ctx, o: dict) -> dict:
    return _drop_none({
        "id": f"vendor_ah:{o['item_id']}", "item": int(o["item_id"]), "n": o.get("name") or "",
        "vp": _int(o.get("vendor_price")), "s": _int(o.get("ah_value")), "pu": _int(o.get("profit_per_unit")),
        "sd": o.get("sold_per_day"), "pd": _int(o.get("profit_per_day")), "su": _int(o.get("suggest_units")),
        "sy": o.get("supply_days"), "w": 1 if o.get("warn") else None, "r": _roi(o.get("roi")),
        **_trust(ctx, o, "quote_basis" if "quote_basis" in o else "basis")})


def _safe(fn, default):
    try:
        return fn()
    except Exception:          # one failing list costs only that list (logged here; the tab says so)
        import logging
        logging.getLogger("goldintel.ingame.deals").warning("deals list failed", exc_info=True)
        return default


def house_lists(ctx, market_id: str) -> dict:
    """{list key: {"rows", "total"?, ...}} for one house. A list whose service call failed is
    {"rows": [], "err": 1} (the tab says so) and the failure is logged; the other lists still come."""
    svc = ctx.svc
    failed = {"rows": [], "err": 1}
    out: dict = {}
    from ...flipping.engine import saved_strategy
    st = saved_strategy(svc.repo)
    fl = _safe(lambda: svc.flips(market_id, st), None)
    if fl is None:
        out["flips"] = dict(failed)
    else:
        rows = [flip_row(ctx, o) for o in fl["opportunities"] if not o.get("demoted") and _item_id(o["item_key"])]
        out["flips"] = ctx.cap(rows, LIMITS["flips"])
        if fl.get("short_history"):
            out["flips"]["sh"] = 1
    cx = _safe(lambda: svc.cross_ah(market_id, CROSS_MIN_ROI), None)
    if cx is None:
        out["cross"] = dict(failed)
    else:
        rows = [cross_row(ctx, o) for o in cx["opportunities"] if _item_id(o["item_key"])]
        out["cross"] = ctx.cap(rows, LIMITS["cross"])
        if not cx.get("pairs"):
            out["cross"]["why"] = (cx.get("no_pair_reason") or "")[:160]
    vf = _safe(lambda: svc.vendor_flips_both(market_id), None)
    if vf is None:
        out["tovendor"], out["fromvendor"] = dict(failed), dict(failed)
    else:
        out["tovendor"] = ctx.cap([to_vendor_row(ctx, o) for o in vf.get("ah_to_vendor") or [] if o.get("item_id")], LIMITS["tovendor"])
        if vf.get("scan_at"):
            out["tovendor"]["scan"] = int(vf["scan_at"]) // 1000
        if vf.get("ah_to_vendor_note"):
            out["tovendor"]["why"] = str(vf["ah_to_vendor_note"])[:160]
        out["fromvendor"] = ctx.cap([from_vendor_row(ctx, o) for o in vf.get("vendor_to_ah") or [] if o.get("item_id")], LIMITS["fromvendor"])
    return out


def event_line(ctx, market_id: str, up: dict | None) -> dict | None:
    """The tab's "Upcoming: <raid> in N days, stock: ..." line (eventplaybook.py): the nearest raid event
    with a playbook in the next 30 days and up to 3 of its materials at or below their usual price at
    this house. {n: event name, d: days until (0 = today, < 0 = under way), s: [names], e: the event's UTC epoch
    day and w: its sell window in days, so the game counts down from today, not from the build (TAB-PAR-008)}."""
    if not up:
        return None
    from ...eventplaybook import load, short_name, stock_now
    stock = _safe(lambda: stock_now(ctx.svc, market_id, up), []) if up["days"] > 0 else []
    w = _safe(lambda: int(load()["timing"]["sell_window_days"]), None)
    return _drop_none({"n": short_name(up["event"]["name"]), "d": int(up["days"]), "s": stock or None,
                       "e": int(up["event"]["day"]), "w": w})


def build(ctx):
    if not ctx.houses:
        return None
    houses = {kind: house_lists(ctx, m) for kind, m in ctx.houses.items() if m}
    from ...eventplaybook import upcoming
    up = _safe(lambda: upcoming(ctx.svc.repo, ctx.svc.clock() // 86_400_000), None)
    evs = {}
    for kind, m in ctx.houses.items():
        if m and up:
            ev = event_line(ctx, m, up)
            if ev:
                evs[kind] = ev
    from ...flipping.engine import saved_strategy
    return {"houses": houses, "st": saved_strategy(ctx.svc.repo), **({"ev": evs} if evs else {})}

"""Demand signals in game: the dashboard's "Demand jumps" list (GET /api/signals/demand-jumps,
market/watch.demand_jumps) per house, for the tooltip and `/gi demand`.

GoldIntelData.ext.demand = {v = 1, t, houses = {kind = {rows = {...}, total = N?}}, why = "<caveat>"}.
One row per item whose estimated sales a day jumped (the last 3 days against the 10 before, 2x or more):

  id    item id                       n   name (when known)
  r     estimated units sold a day, recent days      b   the same over the days before
  x     r / b                                         h   hours of snapshot pairs behind r
  p     the price since: f flat (not moved yet), u up, d down, ? unknown
  pc    price change (fraction, recent median against before), when known
  cf, fl, ag  the row's trust fields (companion/trustexport.row_fields), as every other in-game list

Only Gold Intel's own sales estimates go into the game file: third-party figures (TradeSkillMaster via Umbral
Market or TSM's files) never do (external_sales.NEVER_PUBLISH, datafile.bulk_items). Every number is an estimate:
the sales estimate counts listings that left before they could expire, so it includes some cancellations (`why`).
"""
from __future__ import annotations

import logging
import re

NAME = "demand"
VERSION = 1
LIMIT = 40                        # items per house (flat price first: the price hasn't reacted yet)
BUDGET = 16 * 1024

log = logging.getLogger("goldintel.ingame.demand")
_ID = re.compile(r"^[0-9]+$")
PRICE = {"flat": "f", "up": "u", "down": "d", "unknown": "?"}


def _n(v, nd=1):
    return None if v is None else round(float(v), nd)


def row(ctx, x: dict) -> dict | None:
    key = str(x.get("item_key") or "")
    if not _ID.match(key) or x.get("sold_per_day_recent") is None or x.get("sold_per_day_before") is None:
        return None
    r = {"id": int(key), "n": x.get("name") or None, "r": _n(x["sold_per_day_recent"]),
         "b": _n(x["sold_per_day_before"]), "x": _n(x.get("ratio"), 2), "h": _n(x.get("recent_hours")),
         "p": PRICE.get(x.get("price_state") or "unknown", "?"), "pc": _n(x.get("price_change"), 3)}
    r.update(ctx.trust(x))
    return {k: v for k, v in r.items() if v is not None}


def build(ctx):
    svc = ctx.svc
    if not any(ctx.houses.values()):
        return None
    houses, why = {}, None
    for kind, market_id in sorted(ctx.houses.items()):
        if not market_id:
            continue
        try:
            out = svc.signals_demand_jumps(market_id)
        except Exception as e:  # noqa: BLE001 - one house failing leaves that house out, not the section
            log.warning("in-game demand %s: %s", market_id, e)
            continue
        why = why or out.get("caveat")
        rows = [r for r in (row(ctx, x) for x in out.get("items") or []) if r]
        houses[kind] = ctx.cap(rows, LIMIT)
    return {"houses": houses, "why": why or ""}

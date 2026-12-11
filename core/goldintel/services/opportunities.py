"""The Opportunities board: every strategy's best trades on one list, ranked by the same measure.

Flips, Neutral <-> Faction, crafting, disenchanting, vendor flips (both ways), swing trades and shuffles each
have their own page and columns. Here every row is reduced to the same few numbers so they can be compared:

  cost       gold tied up (the buy, or the materials), copper
  profit     expected net profit after the AH cut, deposits, market impact and expected unsold units, copper
  days       expected days until the gold is back (sold), at least MIN_DAYS (a trip to the AH takes time)
  gpd        profit / days: gold per day the trade earns
  gpd        (the default ranking)
  gpd_k      gpd per 1,000 gold tied up: how hard the gold works (the ranking when gold is short)
  conf       the row's own confidence (0-1), from its page
  p10        a worse-case profit (see worst_case): what you'd make if prices and sales come in at the low end

plus a one-line plan, where to buy and sell, and a cart line (except crafts and shuffles, which link to their
page: their carts are recipes' reagents). Each figure comes from the strategy's own page, unchanged; the board
only puts them side by side. Estimates, never guarantees.

The board is built once per new data (the background pre-build, workers/prebuild.py, builds it after a scan) and
the last build per house is kept in opportunity_snapshot, so it opens at once even right after the app starts, and
the in-game data file reads it instead of computing it again. That build also keeps every row's evidence for the
layer, so the board, Best actions and the layered board are one build with one `build_id` (current_build).

The opportunity layer (goldintel/opportunity/, docs/OPPORTUNITY_LAYER.md) sits on top: asked for with any of
build()'s optional arguments, it adds to each row the common schema (`opp`), the eligibility gates, a score in
gold with every term (`score`, `score_parts`) and computed stop conditions (`stops`), and `best_actions` returns
the top eligible rows. Without those arguments the board is exactly what it was.
"""
from __future__ import annotations

import hashlib
import json
import logging
import math
from typing import Any, Callable

from . import prebuilt as _prebuilt

log = logging.getLogger(__name__)

MIN_DAYS = 0.25            # 6 h: nothing comes back faster than a trip to the AH and a sale
SHARE = 0.25               # your share of a market's sales when the row doesn't say (the pages' default)
MAX_ROWS = 300
KINDS = ("flip", "cross", "craft", "disenchant", "vendor_ah", "ah_vendor", "swing", "shuffle")
LABELS = {"flip": "Flip", "cross": "Neutral ⇄ Faction", "craft": "Craft", "disenchant": "Disenchant",
          "vendor_ah": "Vendor → AH", "ah_vendor": "AH → vendor", "swing": "Swing", "shuffle": "Shuffle"}
PAGES = {"flip": "flipping", "cross": "crossah", "craft": "crafting", "disenchant": "disenchant",
         "vendor_ah": "vendorflips", "ah_vendor": "vendorflips", "swing": "swing", "shuffle": "shuffles"}


def _num(v, d=0.0) -> float:
    try:
        f = float(v)
        return f if math.isfinite(f) else d
    except (TypeError, ValueError):
        return d


def _days_to_sell(units: float, demand: dict | None, share: float | None = None) -> float | None:
    """Units / (your share of the low-end sales rate); None when the row has no demand figure."""
    if not demand or units <= 0:
        return None
    rate = demand.get("sizing_per_day") or demand.get("units_per_day")
    return _days_detail(units, _num(rate), share or SHARE)[0]


def _days_detail(units: float, rate: float, share: float) -> tuple[float | None, str | None]:
    """units / (rate x share) through market/expiry.days_to_sell_detail (the one days-to-sell model; no cheaper
    stock and no undercut flow given: the fixed queue, the same number the board always had) with its basis.
    (None, None) without a rate, a share or units."""
    if units <= 0 or rate <= 0 or share <= 0:
        return None, None
    from ..market.expiry import days_to_sell_detail
    det = days_to_sell_detail(units, 0, rate, share)
    return det["days"], det["days_basis"]


def worst_case(profit: float, cost: float, conf: float, vol: float | None = None, days: float = 1.0) -> int:
    """A worse-case profit (about the 10th percentile): the sale price lower by ~1.28 standard deviations of
    the price over the holding time (volatility per day x sqrt(days)), and the lower the row's confidence the
    wider. vol None: 10% a day (the pages' typical day-to-day move). An estimate of the downside, not a bound."""
    revenue = profit + cost
    v = 0.10 if vol is None or vol <= 0 else min(float(vol), 1.0)
    spread = 1.2816 * v * math.sqrt(max(days, MIN_DAYS)) * (1.0 + (1.0 - max(0.0, min(conf, 1.0))))
    return int(round(revenue * (1.0 - min(spread, 0.9)) - cost))


def _row(kind: str, key: str, name: str | None, *, cost: float, profit: float, days: float | None, conf: float,
         plan: str, buy_at: str, sell_at: str, qty: float, cart: dict | None, vol: float | None = None,
         days_note: str | None = None, extra: dict | None = None, ev: dict | None = None) -> dict | None:
    cost, profit = _num(cost), _num(profit)
    if cost <= 0 or profit <= 0:
        return None
    d = max(MIN_DAYS, _num(days, 1.0)) if days is not None else 1.0
    gpd = profit / d
    return {"id": f"{kind}:{key}:{buy_at}>{sell_at}", "kind": kind, "label": LABELS[kind], "page": PAGES[kind],
            "item_key": str(key), "name": name, "cost": int(round(cost)), "profit": int(round(profit)),
            "roi": round(profit / cost, 4), "days": round(d, 2), "days_note": days_note or (None if days is not None else "assumed 1 day"),
            "gpd": int(round(gpd)), "gpd_k": round(gpd / cost * 1000, 1), "conf": round(_num(conf), 3),
            "p10": worst_case(profit, cost, _num(conf), vol, d), "qty": qty, "plan": plan, "buy_at": buy_at,
            "sell_at": sell_at, "cart": cart, **(extra or {}),
            **({"_ev": ev} if ev is not None else {})}      # the page's evidence: the layer's, never in the board


def _xs(src: dict | None) -> dict:
    """The page row's external-demand marker (market/demand.external_keys), carried onto the board row only when
    set: with the third-party sources off no board row gains a key (the golden board stays byte-equal)."""
    src = src if isinstance(src, dict) else {}
    return {k: src.get(k) for k in ("demand_method", "demand_external")} if src.get("demand_external") else {}


def _xs_credits(*row_lists) -> dict:
    from ..market.demand import payload_credits
    cr = payload_credits(*row_lists)
    return {"credits": cr} if cr else {}


def _evidence(src: dict, **more) -> dict:
    """What the strategy's own row says about itself, for the opportunity layer (opportunity/schema.py lists
    the keys). Only what the row carries: a missing figure stays missing."""
    def sub(key: str) -> dict:
        v = src.get(key)
        return v if isinstance(v, dict) else {}
    q, dr = sub("quote"), sub("deposit_risk")
    st = sub("sell_through") or dr.get("sell_through")
    ev = {"observed_at": src.get("data_as_of") or q.get("observed_at") or src.get("observed_at"),
          "age_s": src.get("age"), "basis": src.get("basis"), "flags": src.get("flags"),
          "conf_parts": q.get("parts"), "source": q.get("source"),
          "sold_share": st.get("sold_share") if isinstance(st, dict) else None,
          "deposit_known": dr.get("known") if dr else None, "deposit_cost": dr.get("cost") if dr.get("known") else None,
          "impact_cost": src.get("impact_cost")}
    ev.update({k: v for k, v in more.items() if v is not None})
    return {k: v for k, v in ev.items() if v is not None}


def _times(a, b) -> float | None:
    """a x b, or None when either is missing (never a product with a made-up 0)."""
    return None if a is None or b is None else _num(a) * _num(b)


def _money(c: float) -> str:
    c = int(round(c))
    g, s, cc = c // 10000, (c // 100) % 100, c % 100
    return (f"{g}g " if g else "") + (f"{s}s " if s or g else "") + f"{cc}c"


def build(svc, market_id: str, kinds: tuple[str, ...] = KINDS, *, objective: str | None = None,
          risk: str | None = None, capital: int | None = None, rank: str = "gpd", eligible_only: bool = False,
          max_trade_share: float | None = None, max_days: float | None = None, min_conf: float | None = None,
          layer: bool | None = None, _keep: dict | None = None) -> dict:
    """The board for one house: every strategy's rows on the same measure, most gold per day first.

    With none of the optional arguments the board is what it always was. Any of them (or layer=True) asks for
    the opportunity layer (apply_layer): objective "gold_per_day" | "capital" | "time", risk "bold" | "balanced"
    | "cautious", capital (copper; instead of the gold snapshots), rank "gpd" (the board's order) | "score",
    eligible_only (leave rows that fail a gate out of `rows`), max_trade_share, max_days, min_conf. A preference
    not given is read from its opp.* setting, else its default.

    _keep (internal: current_build): a dict that receives every row WITH the layer's evidence (`rows`, all of them,
    not only the first MAX_ROWS) and the crafts that need a recipe (`needs_recipe`), so the layer can later run on
    this very build (best_actions, layered_board). The board returned is unchanged by it."""
    if rank not in ("gpd", "score"):
        raise ValueError("rank must be 'gpd' or 'score'")
    if layer is None:
        layer = rank != "gpd" or bool(eligible_only) or any(
            v is not None for v in (objective, risk, capital, max_trade_share, max_days, min_conf))
    full = bool(layer) or _keep is not None          # rows keep the layer's evidence; recipe-less crafts are kept apart
    rows: list[dict] = []
    needs_recipe: list[dict] = []          # crafts whose recipe nobody here knows: the layer lists them apart
    errors: dict[str, str] = {}
    house = svc.house_type(market_id) if hasattr(svc, "house_type") else None

    def take(kind: str, fn: Callable[[], list[dict | None]]) -> None:
        if kind not in kinds:
            return
        try:
            got = [r for r in fn() if r]
        except Exception as e:  # noqa: BLE001 - one strategy failing never hides the others
            errors[kind] = str(e)[:200]
            return
        rows.extend(got)

    def flips() -> list:
        out = []
        from ..flipping.engine import saved_strategy        # the Flipping page's saved strategy (as the game)
        for o in svc.flips(market_id, saved_strategy(svc.repo)).get("opportunities", []):
            if o.get("demoted"):
                continue
            q = _num(o.get("units_available"))
            out.append(_row("flip", o["item_key"], o.get("name"), cost=o.get("acquisition_cost"),
                            profit=o.get("expected_net_profit"), days=o.get("est_days_to_sell"),
                            conf=o.get("conf", o.get("confidence")), qty=q, buy_at=market_id, sell_at=market_id,
                            plan=f"Buy {int(q)} at ≤ {_money(o.get('buy_below') or 0)}, relist at ~{_money(o.get('expected_resale_unit') or 0)}",
                            cart={"group": "flip", "item_key": o["item_key"], "q": int(q), "max": o.get("buy_below"),
                                  "from": market_id, "to": market_id, "sell": o.get("expected_resale_unit")},
                            ev=_evidence(o, unit_buy=o.get("buy_below"), unit_sell=o.get("expected_resale_unit"),
                                         units_out=q, gross=_times(o.get("expected_resale_unit"), q),
                                         cheaper=o.get("cheaper_units"), days_model=o.get("est_days_to_sell"),
                                         liquidity_label=o.get("liquidity"),
                                         days_basis=o.get("days_basis") or ("page" if o.get("est_days_to_sell") is not None
                                                                            else "assumed"))))
        return out

    def cross() -> list:
        out = []
        for o in svc.cross_ah(market_id).get("opportunities", []):
            if o.get("theoretical"):
                continue
            q = _num(o.get("units"))
            dts = _days_to_sell(q, o.get("sell_demand"))
            sd: dict = o["sell_demand"] if isinstance(o.get("sell_demand"), dict) else {}
            h = _num(o.get("horizon_days"), 3)
            days = min(dts, h) if dts is not None else h
            basis = "horizon" if dts is None or dts > h else "fixed_queue"
            out.append(_row("cross", o["item_key"], o.get("name"), cost=o.get("cost"), profit=o.get("profit"),
                            days=days, conf=o.get("conf", o.get("confidence")), qty=q,
                            buy_at=o.get("buy_market"), sell_at=o.get("sell_market"),
                            plan=f"Buy {int(q)} at ≤ {_money(o.get('buy_below') or 0)} ({o.get('direction', '').split(' -> ')[0].title()}), "
                                 f"sell at ~{_money(o.get('sell_unit') or 0)} ({o.get('direction', '').split(' -> ')[-1].title()})",
                            cart={"group": "cross", "item_key": o["item_key"], "q": int(q),
                                  "max": o.get("buy_top") or o.get("buy_below"), "from": o.get("buy_market"),
                                  "to": o.get("sell_market"), "sell": o.get("sell_unit")},
                            extra=_xs(sd) or None,
                            ev=_evidence(o, observed_at=min([t for t in (o.get("buy_observed_at"), o.get("sell_observed_at")) if t],
                                                            default=None),
                                         unit_buy=o.get("buy_below"), unit_sell=o.get("sell_unit"), units_out=q,
                                         gross=_times(o.get("sell_unit"), q), cheaper=o.get("sell_cheaper"),
                                         share=sd.get("share"), rate=sd.get("sizing_per_day"),
                                         days_model=sd.get("days_to_sell"), units_per_day=sd.get("units_per_day"),
                                         lo=sd.get("lo80"), hi=sd.get("hi80"), demand_trust=sd.get("trust"),
                                         liquidity_label=sd.get("level"), days_basis=basis)))
        return out

    def crafts() -> list:
        out = []
        for c in svc.crafting(market_id).get("all", []):
            if not c.get("complete"):
                continue
            unknown_recipe = c.get("known") is False
            if unknown_recipe and not full:
                continue
            outs = c.get("outputs") or [{}]
            sell = outs[0].get("unit_value")
            # one day's worth of your share of its sales (the low end), at least one craft: a single craft that
            # sells in hours would otherwise rank as if it could be repeated without limit
            per_day = _num(c.get("demand_sizing")) * _num(c.get("demand_share"), SHARE)
            n = max(1, int(per_day))
            queue = _days_detail(n, _num(c.get("demand_sizing")), _num(c.get("demand_share"), SHARE)) if per_day > 0 \
                else (None, None)
            q_days = queue[0] if queue[0] is not None else 1.0
            days = max(_num(c.get("est_days_to_sell")), q_days)
            days_basis = ("page" if _num(c.get("est_days_to_sell")) >= q_days else queue[1] or "assumed")
            gross = [o.get("gross") for o in outs if o.get("disposition", "auction") == "auction"]
            dr: dict = c["deposit_risk"] if isinstance(c.get("deposit_risk"), dict) else {}
            ev = _evidence(c, unit_buy=c.get("material_cost"), unit_sell=sell,
                           units_out=_times(outs[0].get("expected_qty"), n),
                           gross=sum(_num(g) for g in gross) * n if gross and all(g is not None for g in gross) else None,
                           cheaper=dr.get("cheaper"), share=c.get("demand_share"), rate=c.get("demand_sizing"),
                           units_per_day=c.get("liquidity_units_per_day"), lo=c.get("demand_lo80"),
                           hi=c.get("demand_hi80"), demand_trust=c.get("demand_trust"), known=c.get("known"),
                           output_item=outs[0].get("item_id"), volatility=c.get("volatility"), days_basis=days_basis,
                           reagents=[{"item_id": r.get("item_id"), "quantity": _times(r.get("quantity"), n)}
                                     for r in c.get("reagents") or []] or None)
            row = _row("craft", str(c["recipe_id"]), c.get("name"), cost=_num(c.get("material_cost")) * n,
                            profit=_num(c.get("profit")) * n, days=days, conf=c.get("conf", c.get("confidence")), qty=n,
                            vol=c.get("volatility"), buy_at=market_id, sell_at=market_id,
                            plan=f"Craft {n}x {c.get('name')} ({c.get('profession')}), {_money(c.get('material_cost') or 0)} of materials "
                                 f"each, sell at ~{_money(sell or 0)}",
                            cart=None, extra={"recipe_id": c["recipe_id"], "profession": c.get("profession"), **_xs(c)},
                            ev=ev)
            if unknown_recipe:
                if row:
                    needs_recipe.append(row)
                continue
            out.append(row)
        return out

    def disenchant() -> list:
        out = []
        for r in svc.disenchant_finder(market_id).get("rows", []):
            q = _num(r.get("units"))
            key = r.get("item_key") or str(r.get("item_id"))
            out.append(_row("disenchant", key, r.get("name"), cost=r.get("cost"), profit=r.get("profit"), days=None,
                            conf=r.get("conf", 0.5), qty=q, buy_at=market_id, sell_at=market_id,
                            days_note="assumed 1 day to sell the materials",
                            plan=f"Buy {int(q)} at ≤ {_money(r.get('buy_below') or 0)}, disenchant, sell the materials",
                            cart={"group": "disenchant", "item_key": key, "q": int(q), "max": r.get("buy_below"),
                                  "from": market_id, "to": "", "sell": r.get("de_net")},
                            ev=_evidence(r, unit_buy=r.get("buy_below"), days_basis="assumed",
                                         mat_types=len(r["materials"]) if isinstance(r.get("materials"), list)
                                         and r["materials"] else None)))
        return out

    def _share_of(keys) -> dict:
        """{item key: your share of its sales} (market/demand.share: measured, else assumed from the competing
        listings, else the default) for rows whose page gives only a sales rate. One bulk read; a failure leaves
        the default share."""
        keys = {str(k) for k in keys if k is not None}
        if not keys:
            return {}
        try:
            from ..market import demand as _dm
            est = _dm.estimate_market(svc.repo, market_id, svc.clock(), keys=keys)
            return {k: _dm.share(e) for k, e in est.items()}
        except Exception:  # noqa: BLE001 - the share is an adjustment; the default is the documented fallback
            return {}

    def vendor() -> list:
        out = []
        v = svc.vendor_flips_both(market_id)
        shares = _share_of(r.get("item_id") for r in v.get("vendor_to_ah", []))
        for r in v.get("vendor_to_ah", []):
            q = _num(r.get("suggest_units"), 1)
            per_day = _num(r.get("sold_per_day")) * shares.get(str(r.get("item_id")), SHARE)
            vdays, vbasis = _days_detail(q, _num(r.get("sold_per_day")), shares.get(str(r.get("item_id")), SHARE)) \
                if per_day > 0 else (None, None)
            out.append(_row("vendor_ah", str(r["item_id"]), r.get("name"), cost=_num(r.get("vendor_price")) * q,
                            profit=_num(r.get("profit_per_unit")) * q, days=vdays,
                            conf=r.get("conf", 0.5), qty=q, buy_at="vendor", sell_at=market_id,
                            plan=f"Buy {int(q)} from a vendor at {_money(r.get('vendor_price') or 0)}, list at ~{_money(r.get('ah_value') or 0)}",
                            cart={"group": "vendor_ah", "item_key": str(r["item_id"]), "q": int(q), "max": r.get("vendor_price"),
                                  "from": "vendor", "to": market_id, "sell": r.get("ah_value")},
                            extra=_xs(r) or None,
                            ev=_evidence(r, unit_buy=r.get("vendor_price"), unit_sell=r.get("ah_value"), units_out=q,
                                         gross=_times(r.get("ah_value"), q), units_per_day=r.get("sold_per_day"),
                                         days_basis=vbasis or "assumed")))
        if not v.get("scan_stale"):
            for r in v.get("ah_to_vendor", []):
                q = _num(r.get("units"))
                out.append(_row("ah_vendor", str(r["item_id"]), r.get("name"), cost=r.get("cost"), profit=r.get("profit"),
                                days=MIN_DAYS, conf=r.get("conf", 0.6), qty=q, buy_at=market_id, sell_at="vendor",
                                days_note="a vendor buys at once",
                                plan=f"Buy {int(q)} at ≤ {_money(r.get('max_unit') or 0)}, sell to a vendor at {_money(r.get('vendor_sell') or 0)}",
                                cart={"group": "vendor", "item_key": str(r["item_id"]), "q": int(q),
                                      "max": math.ceil(_num(r.get("max_unit"))), "from": market_id, "to": "vendor",
                                      "sell": r.get("vendor_sell")},
                                ev=_evidence(r, unit_buy=r.get("max_unit"), unit_sell=r.get("vendor_sell"),
                                             units_out=q, gross=_times(r.get("vendor_sell"), q), days_basis="vendor")))
        return out

    def swing() -> list:
        out = []
        for o in svc.swing(market_id).get("opportunities", []):
            q = _num(o.get("units"))
            h = _num(o.get("horizon_days"), 3)
            out.append(_row("swing", o["item_key"], o.get("name"), cost=o.get("cost"), profit=o.get("expected_profit"),
                            days=h, conf=o.get("conf", o.get("prob_profit", 0.5)), qty=q, buy_at=market_id, sell_at=market_id,
                            plan=f"Buy {int(q)} at ≤ {_money(o.get('buy_below') or 0)}, sell in {int(h)} days at ~{_money(o.get('expected_sell') or 0)}",
                            cart={"group": "swing", "item_key": o["item_key"], "q": int(q), "max": o.get("buy_below"),
                                  "from": market_id, "to": market_id, "sell": o.get("expected_sell")},
                            ev=_evidence(o, unit_buy=o.get("buy_below"), unit_sell=o.get("expected_sell"), units_out=q,
                                         gross=_times(o.get("expected_sell"), q), prob_profit=o.get("prob_profit"),
                                         days_basis="horizon")))
        return out

    def shuffles() -> list:
        out = []
        d = svc.shuffles(market_id)
        names = d.get("names") or {}
        shares = _share_of(s.get("start_item") for s in d.get("shuffles", []))
        for s in d.get("shuffles", []):
            start = s.get("start_item")
            nm = names.get(str(start)) or names.get(start) if isinstance(names, dict) else None
            dem = _num((s.get("demand") or {}).get("units_per_day") if isinstance(s.get("demand"), dict) else s.get("demand"))
            sdays, sbasis = _days_detail(1, dem, shares.get(str(start), SHARE)) if dem > 0 else (None, None)
            out.append(_row("shuffle", str(start), nm, cost=s.get("spend_per_run"), profit=s.get("profit_per_run"),
                            days=sdays, conf=s.get("conf", 0.5), qty=1,
                            buy_at=market_id, sell_at=market_id,
                            plan=f"Shuffle from {nm or start}: {s.get('steps', 1)} step(s), {_money(s.get('spend_per_run') or 0)} in, "
                                 f"+{_money(s.get('profit_per_run') or 0)} a run",
                            cart=None, ev=_evidence(s, professions=s.get("professions"), steps=s.get("steps"),
                                                    days_basis=sbasis or "assumed",
                                                    units_per_day=dem if dem > 0 else None,
                                                    liquidity_label="runs a day the slowest product's sales allow"
                                                    if dem > 0 else None)))
        return out

    take("flip", flips)
    take("cross", cross)
    take("craft", crafts)
    take("disenchant", disenchant)
    take("vendor_ah", vendor)          # both vendor directions in one pass
    take("swing", swing)
    take("shuffle", shuffles)
    adjust_measured(svc, rows)
    if needs_recipe:
        adjust_measured(svc, needs_recipe)
    if not full:
        for r in rows:
            r.pop("_ev", None)
    counts = {k: sum(1 for r in rows if r["kind"] == k) for k in KINDS}    # vendor() fills two kinds
    # predicted against actual (services/track_record.py): a strategy whose predictions came true only in part
    # is ranked on what it delivered, and the row says so
    from . import track_record
    rec = track_record.factors(svc.repo, svc.clock())
    for r in rows:
        f = rec.get(r["kind"])
        r["rank_gpd"] = r["gpd"]
        if f:
            r["record"] = f
            r["rank_gpd"] = int(round(r["gpd"] * f["factor"]))
    rows.sort(key=lambda r: (-r["rank_gpd"], -r["gpd_k"]))
    total = len(rows)
    extra: dict = {}
    for r in needs_recipe:
        r["rank_gpd"] = r["gpd"]
    if _keep is not None:
        _keep["rows"], _keep["needs_recipe"] = [dict(r) for r in rows], needs_recipe
        if not layer:
            for r in rows:
                r.pop("_ev", None)
    if layer:
        rows, extra = _layer_tail(svc, market_id, rows, needs_recipe, rec, rank=rank, eligible_only=eligible_only,
                                  objective=objective, risk=risk, capital=capital, max_trade_share=max_trade_share,
                                  max_days=max_days, min_conf=min_conf)
    xs = _xs_credits(rows[:MAX_ROWS], needs_recipe)    # the provider credit, only when a row's rate is TSM's
    return {"market_id": market_id, "house": house, "rows": rows[:MAX_ROWS], "total": total, "counts": counts,
            "errors": errors, "labels": LABELS, "track_record": rec, **extra, **xs,
            "measure": "gold per day: expected profit / days until sold (per 1,000g tied up: that / gold spent x 1000)",
            "notes": ["Every figure comes from the strategy's own page; the board only puts them side by side.",
                      "Days: until the gold is back (sold); at least 6 h. Disenchant rows assume 1 day to sell the materials.",
                      "Worst likely: the profit if the sale price comes in at the low end of its usual swings over the "
                      "holding time (wider when the row's confidence is low). An estimate, not a floor.",
                      "Crafts and shuffles open their page for the cart (their cart is the recipe's reagents)."]}


def _layer_tail(svc, market_id: str, rows: list[dict], needs_recipe: list[dict], rec: dict, *, rank: str,
                eligible_only: bool, **prefs) -> tuple[list[dict], dict]:
    """The layer on a build's rows (in place): apply_layer, then the score order and the eligible filter. One code
    path for build(layer=...) and for the layer on a kept build (_from_build)."""
    extra = apply_layer(svc, market_id, rows, needs_recipe, record=rec, **prefs)
    if rank == "score":             # ranked best first, then the rows a term is unknown for, then the ineligible
        place = {i: n for n, i in enumerate(extra["ranked"] + extra["unranked"])}
        rows.sort(key=lambda r: place.get(r["id"], len(place)))     # stable: the rest keep the gpd order
    if eligible_only:
        rows = [r for r in rows if r["eligibility"]["ok"]]
    extra["rank"] = rank
    return rows, extra


# ── the opportunity layer (goldintel/opportunity/, docs/OPPORTUNITY_LAYER.md) ─
def preferences(repo, **given) -> dict:
    """The opportunity preferences in force: an argument, else the user's setting (opp.risk, opp.objective,
    opp.max_trade_share, opp.max_days, opp.min_conf), else the default (opportunity.resolve_prefs)."""
    from .. import opportunity as layer
    stored = {}
    for name, key in layer.PREF_KEYS.items():
        try:
            stored[name] = repo.get_setting(key, None)
        except Exception:  # noqa: BLE001 - a damaged setting is the default
            stored[name] = None
    return layer.resolve_prefs(stored, **given)


def _context(svc, rows: list[dict], capital: int | None) -> dict:
    """Who is trading: liquid gold, which houses the characters reach, their levels. What is not known is
    None with its reason, and the gate that needs it is then not applied (opportunity/eligibility.py)."""
    ctx: dict = {"now": svc.clock(), "gold": None, "gold_basis": None, "gold_observed_at": None, "access": {}, "level": {}}
    if capital is not None:
        if isinstance(capital, bool) or not isinstance(capital, (int, float)) or capital < 0:
            raise ValueError("capital must be copper, 0 or more")
        ctx["gold"], ctx["gold_basis"] = int(capital), "the gold you entered"
    else:
        try:
            from ..flipping.capital import bankroll
            b = bankroll(svc.repo)
            ctx["gold"], ctx["gold_basis"], ctx["gold_observed_at"] = b["copper"], b["note"], b.get("observed_at")
        except Exception as e:  # noqa: BLE001 - no ledger tables: the gold is unknown, not zero
            ctx["gold_basis"] = f"your gold could not be read ({str(e)[:80]}): the capital gates are not applied"
    houses = {h for r in rows for h in (r.get("buy_at"), r.get("sell_at")) if h and h != "vendor"}
    try:
        everyone = svc.characters_at(None)
    except Exception:  # noqa: BLE001
        everyone = set()
    levels: dict[int, int] = {}
    if everyone:
        try:
            levels = {int(r["character_id"]): int(r["level"]) for r in svc.repo.query(
                "SELECT character_id, level FROM character") if r["level"] is not None}
        except Exception:  # noqa: BLE001 - levels unknown: the level gate is not applied
            levels = {}
    for h in houses:
        if not everyone:
            ctx["access"][h] = None           # no character recorded: access is unknown, not refused
            continue
        try:
            here = svc.characters_at(h)
        except Exception:  # noqa: BLE001
            ctx["access"][h] = None
            continue
        ctx["access"][h] = bool(here)
        known = [levels[c] for c in here if c in levels]
        ctx["level"][h] = max(known) if known else None
    return ctx


def _recipe_requirements(svc, rows: list[dict]) -> None:
    """Required level and skill of craft rows, where the recipe data has them (never guessed)."""
    ids = sorted({int(r["recipe_id"]) for r in rows if r.get("kind") == "craft" and r.get("recipe_id") is not None})
    if not ids:
        return
    got: dict[int, Any] = {}
    try:
        for i in range(0, len(ids), 500):
            chunk = ids[i:i + 500]
            for x in svc.repo.query("SELECT recipe_id, required_level, required_skill FROM recipe WHERE recipe_id IN "
                                    f"({','.join('?' * len(chunk))})", tuple(chunk)):
                got[int(x["recipe_id"])] = x
    except Exception:  # noqa: BLE001 - no recipe table: unknown
        return
    for r in rows:
        x = got.get(int(r["recipe_id"])) if r.get("kind") == "craft" and r.get("recipe_id") is not None else None
        if x and "_ev" in r:
            for k in ("required_level", "required_skill"):
                if x[k] is not None:
                    r["_ev"][k] = int(x[k])


def apply_layer(svc, market_id: str, rows: list[dict], needs_recipe: list[dict] | None = None, *,
                record: dict | None = None, objective: str | None = None, risk: str | None = None,
                capital: int | None = None, max_trade_share: float | None = None, max_days: float | None = None,
                min_conf: float | None = None) -> dict:
    """Add the opportunity layer to board rows (in place; no existing key changes) and return the board-level
    keys: prefs, capital, ranked / unranked / ineligible / needs_recipe, layer_notes."""
    from .. import opportunity as layer
    from ..fees import cut_rate
    needs_recipe = needs_recipe or []
    prefs = preferences(svc.repo, objective=objective, risk=risk, max_trade_share=max_trade_share,
                        max_days=max_days, min_conf=min_conf)
    everything = rows + needs_recipe
    ctx = _context(svc, everything, capital)
    _recipe_requirements(svc, everything)
    cuts: dict[str, float] = {}
    for r in everything:
        ev = r.setdefault("_ev", {})
        h = r.get("sell_at")
        if h == "vendor":
            ev["cut_rate"] = 0.0                       # a vendor takes no cut
        elif h:
            if h not in cuts:
                cuts[h] = cut_rate(svc.house_type(h))  # fees.CUT_RATES, the one table; unknown house: the highest
            ev["cut_rate"] = cuts[h]
    model = _time_evidence(svc, everything)
    for r in everything:
        if r["_ev"].get("days_basis") is not None:
            r["days_basis"] = r["_ev"]["days_basis"]      # what the days rest on (layer only: the plain board is unchanged)
    got = layer.evaluate(rows, prefs=prefs, ctx=ctx, record=record, needs_recipe=needs_recipe)
    by_id = {r["id"]: r for r in rows}
    return {"prefs": prefs,
            "capital": {"copper": ctx["gold"], "basis": ctx["gold_basis"], "observed_at": ctx["gold_observed_at"],
                        "per_trade_cap": (int(ctx["gold"] * prefs["max_trade_share"]) if ctx["gold"] is not None else None)},
            "ranked": got["ranked"], "unranked": got["unranked"], "unranked_reasons": got["unranked_reasons"],
            "ineligible": [{"id": i, "kind": by_id[i]["kind"], "label": by_id[i].get("label"), "page": by_id[i].get("page"),
                            "name": by_id[i].get("name"), "cost": by_id[i]["cost"],
                            "profit": by_id[i]["profit"], "failed": by_id[i]["eligibility"]["failed"],
                            "reasons": by_id[i]["eligibility"]["reasons"]} for i in got["ineligible"]],
            "needs_recipe": needs_recipe,
            "score_unit": layer.score.UNITS[prefs["objective"]],
            "time_model": model.summary() if model is not None else None,
            "layer_notes": [
                "Score = (expected profit - lambda x (expected - worst likely)) / time x data quality, in "
                f"{layer.score.UNITS[prefs['objective']]}; lambda {prefs['lambda']:g} ({prefs['risk']}).",
                "Data quality = the row's confidence x the share of its predictions the strategy delivered "
                "(when it has a track record).",
                "A row that fails a gate is listed with its reasons and never ranked; a gate that cannot be "
                "checked (no gold snapshot, no character data) is not applied and says so.",
                "Time (objective time, gold per hour): measured from your own timed actions only "
                "(docs/TIME_MODEL.md); a row whose steps are not measured is not ranked by time and says why.",
                "Estimates, never guarantees."]}


def _item_id(key) -> int | None:
    try:
        return int(str(key).split("|")[0].split(":")[0])
    except (TypeError, ValueError):
        return None


def time_inputs(svc, rows: list[dict]):
    """The time model (timing.measure: your own timed records) and, when it measured anything, whether the rows'
    items are commodities (market/owned.commodity_status: one purchase / one post vs one press per unit)."""
    from .. import timing
    now = svc.clock()
    try:
        model = timing.measure(svc.repo, now)
    except Exception:  # noqa: BLE001 - no records readable: every row's time is unknown, with the reason
        return None, {}
    measured = any(m.seconds is not None for m in model.actions.values()) or any(
        m.seconds is not None for m in model.craft.values())
    ids: set[int] = set()
    if measured:
        for r in rows:
            ev = r.get("_ev") or {}
            if r["kind"] in ("flip", "swing", "cross"):
                ids.add(_item_id(r.get("item_key")) or 0)
            elif r["kind"] == "craft":
                ids.add(_item_id(ev.get("output_item")) or 0)
                ids.update(_item_id(x.get("item_id")) or 0 for x in ev.get("reagents") or [] if isinstance(x, dict))
        ids.discard(0)
    com: dict = {}
    if ids:
        try:
            from ..market.owned import commodity_status
            com = commodity_status(svc.repo, ids, now)
        except Exception:  # noqa: BLE001 - unknown: those rows' time is unknown, never a guessed press count
            com = {}
    return model, com


def _time_evidence(svc, rows: list[dict]):
    """Each row's minutes of your time (timing.active_minutes) into its evidence: `active_min` and `time`."""
    from .. import timing
    model, com = time_inputs(svc, rows)
    for r in rows:
        ev = r.setdefault("_ev", {})
        if r["kind"] in ("flip", "swing", "cross"):
            ev["commodity"] = com.get(_item_id(r.get("item_key")))
        elif r["kind"] == "craft":
            ev["out_commodity"] = com.get(_item_id(ev.get("output_item")))
            ev["reagent_commodity"] = [com.get(_item_id(x.get("item_id"))) if isinstance(x, dict) else None
                                       for x in ev.get("reagents") or []]
        t = timing.active_minutes(r, model, ev)
        ev["time"] = t
        if t["minutes"] is not None:
            ev["active_min"] = t["minutes"]
    return model


def best_actions(svc, market_id: str, n: int = 5, **prefs) -> dict:
    """The best things to do now at this house: the top n eligible rows by score, each with its explanation
    (opp.rank_reason, score_parts, stops, eligibility), plus what was left out and why. `prefs`: objective,
    risk, capital, max_trade_share, max_days, min_conf (as build). `funding` walks the list in order with the
    known gold: whether each action still fits after the ones above it.

    Ranked from the SAME build the board is served from (current_build): `build_id`, `data_key` and `built_at` are
    the board's, so every board row is one Best actions evaluated. Your preferences, gold, characters and time
    model are applied now (the layer runs on every call); confidences are aged from the build to now (freshen)."""
    n = max(1, min(int(n), 50))
    kept = current_build(svc, market_id, store=False)      # read-only (the advisor's plan uses it): the board stores it
    b = _from_build(svc, market_id, kept, rank="score", eligible_only=True, **prefs)
    for r in b.get("needs_recipe") or []:        # listed as before: Best actions ages only its actions
        for k in ("conf_effective", "conf_basis", "stale"):
            r.pop(k, None)
    out = _best_from_layered(svc, market_id, b, n, aged=True)
    out.update({"build_id": kept.get("build_id"), "data_key": kept.get("data_key"), "built_at": kept["built_at"],
                "from_store": bool(kept.get("from_store"))})
    return out


def _best_from_layered(svc, market_id: str, b: dict, n: int, *, aged: bool = False) -> dict:
    """best_actions' answer from a board with the layer (rank="score", eligible_only=True). aged: its rows already
    carry conf_effective / conf_basis / stale (_from_build), else they are freshened as built now."""
    ranked = set(b["ranked"])
    actions = [r for r in b["rows"] if r["id"] in ranked][:n]
    left = b["capital"]["copper"]
    for r in actions:
        if left is None:
            r["funding"] = {"fits": None, "left_after": None, "note": "your gold is not known"}
            continue
        fits = r["cost"] <= left
        if fits:
            left -= r["cost"]
        r["funding"] = {"fits": fits, "left_after": left,
                        "note": "fits after the actions above" if fits else "not enough gold left after the actions above"}
    if not aged:
        now = svc.clock()
        freshen(svc.repo, {"market_id": market_id, "rows": actions, "built_at": now}, now)   # built now: decay 1
    return {"market_id": market_id, "house": b["house"], "actions": actions, "prefs": b["prefs"], "capital": b["capital"],
            "score_unit": b["score_unit"], "eligible": len(b["ranked"]), "unranked": b["unranked"],
            "unranked_reasons": b["unranked_reasons"],
            "ineligible": b["ineligible"], "needs_recipe": b["needs_recipe"], "errors": b["errors"],
            "track_record": b["track_record"],
            "empty_reason": (None if actions else
                             "no row can be ranked under this objective (see unranked)" if b["unranked"] else
                             "every profitable row fails a gate (see ineligible)" if b["ineligible"] else
                             "no profitable trade found for this house right now"),
            "notes": b["layer_notes"], **_xs_credits(actions)}


def _from_build(svc, market_id: str, kept: dict, *, rank: str = "gpd", eligible_only: bool = False, **prefs) -> dict:
    """The board with the opportunity layer, computed on a kept build (current_build) instead of building again:
    exactly what build(..., layer=True) returns for the same data, plus the build's built_at / data_key / build_id."""
    if rank not in ("gpd", "score"):
        raise ValueError("rank must be 'gpd' or 'score'")
    full = kept.get("_full") or {}
    rows, needs = list(full.get("rows") or []), list(full.get("needs_recipe") or [])
    # the layer ranks and gates on the confidence NOW: each row's `conf` aged from the build (freshen: the trust
    # model's age factor, never above the built figure; conf_basis keeps the built one), as a build now would rate it
    now = int(svc.clock())
    freshen(svc.repo, {"market_id": market_id, "rows": rows, "needs_recipe": needs,
                       "built_at": kept.get("built_at") or now}, now)
    for r in rows + needs:
        if r.get("conf_effective") is not None:
            r["conf"] = r["conf_effective"]
    rows, extra = _layer_tail(svc, market_id, rows, needs, kept.get("track_record") or {}, rank=rank,
                              eligible_only=eligible_only, **prefs)
    out = {k: v for k, v in kept.items() if k not in ("_full", "input_stamp", "from_store")}
    out.update(rows=rows[:MAX_ROWS], **extra)
    return out


def layered_board(svc, market_id: str, *, rank: str = "gpd", eligible_only: bool = False, now: int | None = None,
                  store: bool = True, **prefs) -> dict:
    """GET /api/opportunities with layer parameters: the layer on the board's own build (current_build), aged to now."""
    now = int(now if now is not None else svc.clock())
    b = _from_build(svc, market_id, current_build(svc, market_id, now, store=store), rank=rank, eligible_only=eligible_only, **prefs)
    # the rows are aged already (_from_build); the board-level freshness only
    b["freshness"] = freshen(svc.repo, {"market_id": market_id, "built_at": b.get("built_at"), "rows": []},
                             now)["freshness"]
    return b


def adjust_measured(svc, rows: list[dict]) -> None:
    """What you actually sell at (market/selling.sell_ratios: your sales, else shared sales): a ratio under 1
    comes off the revenue of rows that sell on the AH; and the worst likely uses each item's own 30-day price
    swings (market/analysis volatility_30d) where the row didn't carry one."""
    from ..market.analysis import analyse_item
    from ..market.selling import sell_ratios
    now = svc.clock()
    by_market: dict[str, list[dict]] = {}
    for r in rows:
        if r["sell_at"] and r["sell_at"] != "vendor" and r["kind"] not in ("ah_vendor",):
            by_market.setdefault(r["sell_at"], []).append(r)
    for m, rs in by_market.items():
        try:
            ratios = sell_ratios(svc.repo, m, [r["item_key"] for r in rs if r["kind"] != "craft"], now)
        except Exception:  # noqa: BLE001 - a measure, never a reason to lose the board
            ratios = {}
        for r in rs:
            vol = r.pop("_vol", None)
            if vol is None and r["kind"] != "craft":
                try:
                    vol = analyse_item(svc.repo, svc.h, m, r["item_key"], now).volatility_30d
                except Exception:  # noqa: BLE001
                    vol = None
            got = ratios.get(r["item_key"])
            if got and got["ratio"] < 1:
                revenue = r["profit"] + r["cost"]
                r["profit_at_market"] = r["profit"]
                r["profit"] = int(round(r["profit"] - revenue * (1 - got["ratio"])))
                r["sell_ratio"], r["sell_ratio_basis"], r["sell_ratio_n"] = got["ratio"], got["basis"], got["n"]
                d = r["days"]
                r["gpd"] = int(round(r["profit"] / d))
                r["gpd_k"] = round(r["gpd"] / r["cost"] * 1000, 1) if r["cost"] else 0
                r["roi"] = round(r["profit"] / r["cost"], 4) if r["cost"] else None
            elif got:
                r["sell_ratio"], r["sell_ratio_basis"], r["sell_ratio_n"] = got["ratio"], got["basis"], got["n"]
            if vol is not None or got:
                r["p10"] = worst_case(r["profit"], r["cost"], r["conf"], vol, r["days"])
            if vol is not None:
                r["volatility"] = round(float(vol), 4)
    rows[:] = [r for r in rows if r["profit"] > 0]


# ── the stored copy (opportunity_snapshot) ──────────────────────────────────
def save(repo, market_id: str, board: dict, data_key: Any, now: int) -> None:
    c = repo.conn
    c.execute("BEGIN IMMEDIATE")
    try:
        c.execute("INSERT OR REPLACE INTO opportunity_snapshot (market_id, built_at, data_key, body) VALUES (?,?,?,?)",
                  (market_id, now, json.dumps(data_key), json.dumps(board, separators=(",", ":"), default=str)))
        c.commit()
    except Exception:
        c.rollback()
        raise


def load(repo, market_id: str, *, full: bool = False) -> dict | None:
    """The stored board of this house (its built_at and data_key from the row). full=True also returns what only
    the layer reads (`_full`: every row with its evidence, the crafts that need a recipe; and `input_stamp`)."""
    try:
        r = repo.one("SELECT built_at, data_key, body FROM opportunity_snapshot WHERE market_id=?", (market_id,))
    except Exception:  # noqa: BLE001 - before migration 14
        return None
    if not r:
        return None
    try:
        body = json.loads(r["body"])
    except ValueError:
        return None
    if not isinstance(body, dict):
        return None
    if not full:
        body.pop("_full", None)
        body.pop("input_stamp", None)
    body["built_at"], body["data_key"] = r["built_at"], json.loads(r["data_key"] or "null")
    return body


# ── one confidence per row (0.24.0): the stored board, aged to now ─────────
# A board row's `conf` is its page's confidence at the moment the board was built. The board is stored and
# served again while the data is unchanged, but the data keeps ageing: a row built from a 1-hour-old scan and
# served 68 hours later still said 0.73 ("High") while Best actions, built now, said 0.03. Two rules make every
# surface show one figure (board, Best actions, Your plan, the in-game file, the advisor):
#   1. the stored board is served only while it is under STORE_MAX_AGE_MS old (board_for); older, it is built
#      again, so its confidence is the pages' confidence now, the one Best actions gates on;
#   2. every served row carries `conf_effective`: `conf` aged from the build to now with the trust model's own
#      age factor (market/quote.age_factor), never above `conf`, and `conf_basis` with its parts (the built
#      figure, the decay, the data's age, whether it is stale). Displays and client-side filters use it.
# `build()` is unchanged (the pinned board: tests/fixtures/opportunity_board_golden.json): both are added when
# the board is served (freshen), never stored.
STORE_MAX_AGE_MS = 3_600_000


def _newest_scans(repo, houses) -> dict:
    """house -> (newest observed_at ms, its source) of the house's own scans (shared AH.fyi rows excluded, as
    data_key), or (None, None) when it has none or the table cannot be read (services/prebuilt.newest_scans)."""
    return _prebuilt.newest_scans(repo, houses)


def freshen(repo, board: dict, now: int) -> dict:
    """Add `conf_effective`, `conf_basis` and `stale` to every row (and the ineligible / needs-recipe rows that
    are full rows), and `freshness` to the board, in place; returns the board. Served, never stored.

    The row's data time: its own (opp.observed_at, when the layer ran), else the newest scan of the house(s) it
    buys and sells at (the oldest of the two). The decay is age_factor(age now) / age_factor(age at the build)
    over the source's live window (market/history.STALE_AFTER_MS, else NEWEST_SCAN_MAX_MS), capped at 1: a
    board built now has decay 1 and conf_effective == conf. Stale = older than NEWEST_SCAN_MAX_MS (12 h), the
    limit the eligibility gate `fresh` uses. A row with no data time keeps its conf and says the age is unknown."""
    from ..market.history import NEWEST_SCAN_MAX_MS, STALE_AFTER_MS
    from ..market.quote import age_factor
    rows = list(board.get("rows") or []) + [r for r in board.get("needs_recipe") or [] if isinstance(r, dict) and "conf" in r]
    houses = {h for r in rows for h in (r.get("buy_at"), r.get("sell_at")) if h and h != "vendor"}
    if board.get("market_id"):
        houses.add(board["market_id"])
    scans = _newest_scans(repo, houses)
    built = int(board.get("built_at") or now)
    for r in rows:
        # the row's own data time: the layer's `opp`, else (a kept build's rows before the layer) its evidence, which
        # `opp` is made from (schema.from_board_row: the same observed_at and source)
        o = r["opp"] if isinstance(r.get("opp"), dict) else r["_ev"] if isinstance(r.get("_ev"), dict) else {}
        obs, src, origin = o.get("observed_at"), o.get("source"), "row"
        if not obs:
            legs = [scans.get(h) for h in (r.get("buy_at"), r.get("sell_at")) if h and h != "vendor"]
            known = [x for x in legs if x and x[0]]
            if known and len(known) == len(legs):
                obs, src = min(known, key=lambda x: x[0])
                origin = "house"
            else:
                obs = None
        conf = r.get("conf")
        if conf is None:
            r["conf_effective"], r["stale"] = None, None
            r["conf_basis"] = {"built": None, "note": "the row has no confidence figure"}
            continue
        if not obs:
            r["conf_effective"], r["stale"] = conf, None
            r["conf_basis"] = {"built": conf, "decay": None, "age_s": None, "stale": None,
                               "note": "no observation time for this row: its confidence is shown as built, its age is unknown"}
            continue
        w = STALE_AFTER_MS.get(src or "", NEWEST_SCAN_MAX_MS)
        age_now, age_built = max(0, now - int(obs)), max(0, built - int(obs))
        decay = min(1.0, age_factor(age_now, w) / max(1e-9, age_factor(age_built, w)))
        stale = age_now > NEWEST_SCAN_MAX_MS
        r["conf_effective"] = round(float(conf) * decay, 3)
        r["stale"] = stale
        r["conf_basis"] = {"built": conf, "decay": round(decay, 3), "age_s": age_now // 1000,
                           "age_at_build_s": age_built // 1000, "observed_at": int(obs), "observed_from": origin,
                           "source": src, "stale": stale,
                           "note": ("the data is " + f"{age_now / 3_600_000:.1f} h old: past the 12 h a scan stays current"
                                    if stale else f"data {age_now / 3_600_000:.1f} h old")
                                   + ("; aged from the build with the trust model's age factor" if decay < 1 else "")}
    m = board.get("market_id")
    t, src = scans.get(m, (None, None)) if m else (None, None)
    board["freshness"] = {"newest_scan_at": t, "source": src, "age_s": None if t is None else max(0, now - t) // 1000,
                          "stale": None if t is None else now - t > NEWEST_SCAN_MAX_MS,
                          "board_age_s": max(0, now - built) // 1000}
    # opt-in (opp.calibrate, default off): scale conf_effective by what your own trades showed each confidence
    # level delivered, once there is enough realised evidence (services/calibration.py); off = no change
    from .calibration import apply_board
    apply_board(repo, board, now)
    return board


def stored_current(board: dict | None, key: Any, now: int, scan: tuple | None = None) -> bool:
    """Whether a stored board may be served: built from the current data, under STORE_MAX_AGE_MS old, and (with
    `scan` = the house's newest (observed_at, source)) no live-window or 12 h limit crossed since the build, where
    the pages' confidence steps down (a price stops being live) rather than ageing smoothly. Then its confidence
    is the pages' confidence within the hour, and freshen ages it the rest of the way."""
    if not board or board.get("data_key") != key:
        return False
    built = board.get("built_at")
    if not isinstance(built, (int, float)) or not 0 <= now - built < STORE_MAX_AGE_MS:
        return False
    if scan and scan[0]:
        from ..market.history import NEWEST_SCAN_MAX_MS, STALE_AFTER_MS
        a0, a1 = built - scan[0], now - scan[0]
        for limit in {STALE_AFTER_MS.get(scan[1] or "", NEWEST_SCAN_MAX_MS), NEWEST_SCAN_MAX_MS}:
            if a0 <= limit < a1:
                return False
    return True


def board_for(svc, market_id: str, now: int | None = None, *, store: bool = True, force: bool = False) -> dict:
    """The plain board as the dashboard, the in-game file and the advisor read it: the board of the house's current
    build (current_build: the stored one while current, else built now and stored unless store=False), freshened to
    `now`. It carries `build_id`, the id Best actions of the same build carries. force=True: always build anew.
    A reader that never stores (store=False: the advisor) also accepts a board stored before 0.25 without the
    layer's evidence, while it is current, as before."""
    now = int(now if now is not None else svc.clock())
    if not store and not force:
        try:
            got = load(svc.repo, market_id, full=True)
            if got and "_full" not in got and stored_current(got, data_key(svc.repo), now,
                                                            _newest_scans(svc.repo, [market_id])[market_id]):
                got.pop("input_stamp", None)
                got["from_store"] = True
                return freshen(svc.repo, got, now)
        except Exception as e:  # noqa: BLE001 - no table: built below
            log.debug("opportunities: no stored board to read (%s)", e)
    kept = current_build(svc, market_id, now, store=store, force=force)
    board = {k: v for k, v in kept.items() if k not in ("_full", "input_stamp")}
    if not board.get("from_store"):
        board.pop("from_store", None)
    return freshen(svc.repo, board, now)


# ── one build per refresh (perf pass 2): the board and Best actions come from the same build ─────────────────
# current_build is the only place a board is built for serving: it returns the stored build while it is current
# (stored_current: this data_key, under STORE_MAX_AGE_MS, no live-window crossed; plus the same input stamp as
# services/prebuilt.input_stamp, so a change to your settings or own data builds it again), else builds once, stores
# it and returns it. The stored body holds the plain board (what build() returns, unchanged) and, under `_full`,
# every row with the layer's evidence and the crafts that need a recipe: Best actions and the layered board run the
# layer on those rows (_from_build) instead of building again, so every surface shows one build (`build_id`).
# One build at a time per house in this process (_build_lock); a build stored meanwhile by another process (the
# background pre-build) wins over ours when it is current, so both processes serve the same build_id.
import threading as _threading  # noqa: E402

_BUILD_LOCKS: dict = {}
_BUILD_LOCKS_GUARD = _threading.Lock()
_RECENT: dict = {}           # (database, house) -> the last build made here as JSON text (served if it could not be stored)


def _rkey(repo, market_id: str) -> tuple:
    return (str(getattr(repo, "cache_id", id(repo))), market_id)


def _build_lock(repo, market_id: str):
    with _BUILD_LOCKS_GUARD:
        if len(_BUILD_LOCKS) > 256:          # bounded: databases x houses; a lock in use is never dropped (held refs)
            for k in [k for k, v in _BUILD_LOCKS.items() if not v.locked()]:
                del _BUILD_LOCKS[k]
        return _BUILD_LOCKS.setdefault(_rkey(repo, market_id), _threading.Lock())


def _full_current(got: dict | None, key: Any, stamp: str | None, now: int, scan: tuple | None) -> bool:
    return bool(got and isinstance(got.get("_full"), dict) and got.get("build_id") and stamp is not None
                and got.get("input_stamp") == stamp and stored_current(got, key, now, scan))


def _save_build(repo, market_id: str, text: str, key: Any, now: int, stamp: str | None, *,
                force: bool = False, built_at: int | None = None) -> dict | None:
    """Store our build unless another process stored a current one since we looked: then that one is returned
    (and ours dropped), so the two processes serve one build. One IMMEDIATE transaction: check and write are atomic."""
    c = repo.conn
    c.execute("BEGIN IMMEDIATE")
    try:
        r = c.execute("SELECT built_at, data_key, body FROM opportunity_snapshot WHERE market_id=?", (market_id,)).fetchone()
        if r is not None and not force:      # force (fresh=1): ours replaces it
            try:
                other = json.loads(r[2])
                other["built_at"], other["data_key"] = r[0], json.loads(r[1] or "null")
            except (ValueError, TypeError):
                other = None
            if other and _full_current(other, key, stamp, now, _newest_scans(repo, [market_id])[market_id]):
                c.rollback()
                return other
        c.execute("INSERT OR REPLACE INTO opportunity_snapshot (market_id, built_at, data_key, body) VALUES (?,?,?,?)",
                  (market_id, now if built_at is None else built_at, json.dumps(key), text))
        c.commit()
    except Exception:
        c.rollback()
        raise
    return None


def current_build(svc, market_id: str, now: int | None = None, *, store: bool = True, force: bool = False) -> dict:
    """The house's current board build: the stored body (the plain board + built_at, data_key, build_id,
    input_stamp, `_full`), `from_store` when it was not built by this call. Built and stored when none is current
    (store=False: not stored). Callers treat it as their own copy (it is parsed fresh on every call).
    Inside external_read.own_only() (the in-game data file) the build is never stored, and is kept in its own _RECENT
    slot: it is built without third-party figures, and its input stamp (prebuilt.input_stamp) never matches the
    dashboard's."""
    now = int(now if now is not None else svc.clock())
    repo = svc.repo
    from ..sources.external_read import suppressed
    own_only = suppressed()
    if own_only:
        store = False
    try:
        key: Any = data_key(repo)
    except Exception:  # noqa: BLE001 - no tables (a stub): built every time, never stored
        key = None
    stamp = _prebuilt.input_stamp(repo) if key is not None else None
    # own_only: its own _RECENT slot (the file's board and Best actions share one build; nobody else reads it)
    rk = _rkey(repo, market_id) + (("own_only",) if own_only else ())
    with _build_lock(repo, market_id):
        scan = None
        if key is not None and not force:
            scan = _newest_scans(repo, [market_id])[market_id]
            got = load(repo, market_id, full=True)
            if _full_current(got, key, stamp, now, scan):
                assert got is not None
                got["from_store"] = True
                return got
            mine = _RECENT.get(rk)
            if mine is not None:
                got = json.loads(mine)
                if _full_current(got, key, stamp, now, scan):
                    if store:                            # a build a read-only caller made here: kept now
                        try:
                            other = _save_build(repo, market_id, mine, key, now, stamp, built_at=got["built_at"])
                            _RECENT.pop(rk, None)
                            got = other or got
                        except Exception as e:  # noqa: BLE001
                            log.info("opportunities: board not stored (%s)", e)
                    got["from_store"] = True
                    return got
        keep: dict = {}
        board = build(svc, market_id, _keep=keep)
        # the id of this build: the house, the data, your inputs and the moment (two builds of the same inputs at the
        # same moment are the same build)
        bid = hashlib.sha1(json.dumps([market_id, key, stamp, now], default=str).encode()).hexdigest()[:16]
        body = {**board, "built_at": now, "data_key": key, "build_id": bid, "input_stamp": stamp, "_full": keep}
        text = json.dumps(body, separators=(",", ":"), default=str)
        stored = False
        if store and key is not None:
            try:
                other = _save_build(repo, market_id, text, key, now, stamp, force=force)
                if other is not None:
                    other["from_store"] = True
                    return other
                stored = True
            except Exception as e:  # noqa: BLE001 - a busy database: served from this process, stored next time
                log.info("opportunities: board not stored (%s)", e)
        if stored or key is None:
            _RECENT.pop(rk, None)
        else:                                            # not stored: the next caller here gets this same build
            _RECENT[rk] = text
            while len(_RECENT) > 8:
                _RECENT.pop(next(iter(_RECENT)))
        return json.loads(text)


def data_key(repo) -> list:
    """What the board was built from: the newest batch and the rollup version (the cache warmer's key;
    services/prebuilt.data_key, shared with the kept results)."""
    return _prebuilt.data_key(repo)


def annotate_pooled(repo, board: dict, now: int) -> dict:
    """Mark rows whose buy house has a newer gap scan from other players (sources/shared_sales.py): `pooled` =
    the lowest price they saw, when, how many players, and whether it is above the row's buy limit (the deal may
    be gone). Added when the board is served, never stored: scans change every few minutes."""
    try:
        from ..sources.shared_sales import scans_for
    except Exception:  # noqa: BLE001
        return board
    by_house: dict[str, tuple[dict, int]] = {}
    for r in board.get("rows") or []:
        c = r.get("cart") or {}
        house, limit = c.get("from"), c.get("max")
        if not house or house == "vendor" or not limit:
            continue
        if house not in by_house:
            try:
                newest = repo.one("SELECT MAX(observed_at) t FROM ingest_batch WHERE market_id=? AND source!='ahfyi'",
                                  (house,))
                by_house[house] = (scans_for(repo, house, now), int((newest or {})["t"] or 0) if newest else 0)
            except Exception:  # noqa: BLE001 - before migration 16
                by_house[house] = ({}, 0)
        scans, newest_own = by_house[house]
        p = scans.get(str(r.get("item_key")).split(":")[0].split("|")[0])
        if not p or p["observed_at"] <= newest_own:
            continue
        r["pooled"] = {"unit": p["median_unit"], "at": p["observed_at"], "players": p["contributors"],
                       "above_limit": p["median_unit"] > float(limit)}
    return board

"""Crafting opportunity ranking (Prompt 3): scores computed CraftResults with market context
and produces the named lists. Every row keeps its full CraftResult for line-by-line display."""
from __future__ import annotations

import math

from dataclasses import dataclass

from ..db.repository import SQLiteRepository
from ..fees import FeeModel
from ..market.analysis import analyse_item
from ..market.history import HistoryService
from ..models import make_item_key
from .profit import CraftResult, Recipe, calculate
from .safeguards import craft_checks
from .valuation import PriceProvider


@dataclass
class RankedCraft:
    result: CraftResult
    score: float
    liquidity_units_per_day: float | None
    volatility: float | None
    est_days_to_sell: float | None
    reasons: list[str]
    checks: list[dict] | None = None
    demand: dict | None = None
    shrink: dict | None = None             # main output valued at the shrunk price (market/shrinkage.py)
    deposit_risk: dict | None = None       # expected deposit cost (market/expiry.py), taken off the profit
    profit_before_deposit: int | None = None

    def to_dict(self) -> dict:
        r = self.result
        return {
            "recipe_id": r.recipe.recipe_id, "name": r.recipe.name, "profession": r.recipe.profession,
            "material_cost": r.material_cost, "net_revenue": r.net_revenue, "profit": r.profit,
            "margin": r.margin, "roi": r.roi, "break_even_unit_price": r.break_even_unit_price,
            "complete": r.complete, "missing": r.missing, "assumptions": r.assumptions,
            # structured caveats (crafting/profit.py): the profit is "if it sells"; None = unknown, never 100%
            "profit_basis": r.profit_basis, "sell_probability": r.sell_probability,
            "sell_probability_known": r.sell_probability_known, "deposit_known": r.deposit_known,
            "expected_deposit_loss": r.expected_deposit_loss, "caveats": list(r.caveats or []),
            "incomplete_reason": r.incomplete_reason,
            "data_as_of": r.data_as_of, "confidence": r.confidence, "score": round(self.score, 4),
            "liquidity_units_per_day": self.liquidity_units_per_day, "volatility": self.volatility,
            "est_days_to_sell": self.est_days_to_sell, "reasons": self.reasons, "checks": self.checks or [],
            "demand_lo80": (self.demand or {}).get("lo80"), "demand_hi80": (self.demand or {}).get("hi80"),
            "demand_sizing": (self.demand or {}).get("sizing_per_day"), "demand_trust": (self.demand or {}).get("label"),
            "demand_share": (self.demand or {}).get("share"),
            # demand_method / demand_external only when TSM's figures shaped the rate (market/demand.external_keys)
            **_xs_keys(self.demand),
            "shrink": self.shrink, "deposit_risk": self.deposit_risk, "profit_before_deposit": self.profit_before_deposit,
            "reagents": [{"item_id": x.item_id, "quantity": x.quantity, "unit_cost": x.unit_cost, "total": x.total,
                          "method": x.price.method if x.price else None, "source": x.price.source if x.price else None,
                          "observed_at": x.price.observed_at if x.price else None, **_leg(x.price)} for x in r.reagents],
            "outputs": [{"item_id": o.item_id, "expected_qty": o.expected_qty, "unit_value": o.unit_value,
                         "disposition": o.disposition, "gross": o.gross, "ah_cut": o.ah_cut, "net": o.net,
                         **_leg(o.price),
                         **({"raw_unit_value": self.shrink["raw_unit_value"], "raw_net": self.shrink["raw_net"]}
                            if self.shrink and i == 0 else {})}
                        for i, o in enumerate(r.outputs)],
            "explain": r.explain(),
            # the shared trust fields (market/quote.py): lowest leg's confidence, oldest market leg's age,
            # weakest basis, every flag
            **_trust(r),
        }


def _xs_keys(d: dict | None) -> dict:
    from ..market.demand import external_keys
    return external_keys(d)


def _leg(pp) -> dict:
    q = getattr(pp, "quote", None) if pp is not None else None
    if q is None:
        return {"basis": None, "conf": pp.confidence if pp is not None else None, "age": None, "flags": []}
    return {"basis": q.basis, "conf": q.confidence, "age": q.age_s, "flags": list(q.flags), "label": q.label}


def _trust(r: CraftResult) -> dict:
    from ..market.quote import combine
    legs = [x.price.quote for x in r.reagents if x.price is not None and getattr(x.price, "quote", None) is not None]
    legs += [o.price.quote for o in r.outputs if o.price is not None and getattr(o.price, "quote", None) is not None]
    t = combine(legs)
    if r.complete:
        t["conf"] = r.confidence
    t.pop("observed_at", None)
    return t


PRESETS = {
    # weights for (profit, roi, liquidity, low volatility)
    "immediate": (0.5, 0.2, 0.25, 0.05),
    "bulk": (0.3, 0.1, 0.5, 0.1),
    "low_capital": (0.1, 0.7, 0.15, 0.05),
    "high_capital": (0.7, 0.05, 0.2, 0.05),
}


def rank(repo: SQLiteRepository, history: HistoryService, recipes: list[Recipe], *, market_id: str, now: int,
         reagent_prices: PriceProvider, output_prices: PriceProvider, fee_model: FeeModel, house_type: str,
         capital: int | None = None, crafts: int = 1) -> dict:
    # every recipe's outputs and reagents are priced and checked item by item: read them per house in bulk
    # (market/prefetch.py, GB-048)
    from ..market.prefetch import scope
    keys = dict.fromkeys([make_item_key(o.item_id) for rc in recipes for o in rc.outputs]
                         + [make_item_key(g.item_id) for rc in recipes for g in rc.reagents])
    with scope(repo, market_id, keys, now):
        return _rank(repo, history, recipes, market_id=market_id, now=now, reagent_prices=reagent_prices,
                     output_prices=output_prices, fee_model=fee_model, house_type=house_type, capital=capital,
                     crafts=crafts)


def _rank(repo: SQLiteRepository, history: HistoryService, recipes: list[Recipe], *, market_id: str, now: int,
          reagent_prices: PriceProvider, output_prices: PriceProvider, fee_model: FeeModel, house_type: str,
          capital: int | None = None, crafts: int = 1) -> dict:
    rows: list[RankedCraft] = []
    memo: dict = {}
    from ..market.deposits import deposit_for, learned
    learn = learned(repo, market_id)                  # AH deposits the addon learned at this house (24 h)
    for rc in recipes:
        dep = {}
        for o in rc.outputs:
            d = deposit_for(learn, o.item_id, math.ceil(o.expected()[0] * crafts)) if learn else None
            if d is not None:
                dep[o.item_id] = d
        res = calculate(rc, reagent_prices=reagent_prices, output_prices=output_prices, fee_model=fee_model,
                        house_type=house_type, crafts=crafts, vendor_sell=_vendor_sell(repo, rc),
                        observed_deposit=dep or None)
        main = rc.outputs[0]
        a = analyse_item(repo, history, market_id, make_item_key(main.item_id), now)
        demand = a.demand.get("units_per_day")
        sz = a.demand.get("sizing_per_day", demand)
        from ..market.demand import share as dshare
        days = round(main.expected()[0] * crafts / (sz * dshare(a.demand)), 1) if sz else None   # expected yield (ENG-020)
        reasons = [f.detail for f in a.flags if f.severity != "info"]
        checks = craft_checks(repo, history, market_id, now, res, a.days_of_history or 0, memo)
        res, shrink = _shrunk(rc, res, checks, output_prices, reagent_prices, fee_model, house_type, crafts,
                              repo, dep)
        dr, before = _deposit_risk(repo, market_id, now, res, a, memo, fee_model)
        rows.append(RankedCraft(res, 0.0, demand, a.volatility_30d, days, reasons, checks, a.demand,
                                shrink, dr, before))
    complete = [r for r in rows if r.result.complete]
    profitable = [r for r in complete if (r.result.profit or 0) > 0]
    maxp = max((r.result.profit for r in profitable), default=1) or 1
    maxd = max((r.liquidity_units_per_day or 0 for r in profitable), default=1) or 1

    # One dict per recipe, built once (GB-047): the lists below share it. A row in a best_* list differs from
    # its "all" row only by that list's score, so it is a shallow copy (its nested lists and dicts are the
    # same objects); "unprofitable" and "incomplete" rows are never scored and are the "all" rows themselves.
    # The JSON is what it was; the result is about half the size, so it fits the services memo.
    # Callers treat the rows as read-only (services.memo_audit).
    base = {id(r): r.to_dict() for r in rows}

    def row(r: RankedCraft) -> dict:
        return {**base[id(r)], "score": round(r.score, 4)}

    def scored(preset: str, pool: list[RankedCraft]) -> list[dict]:
        wp, wr, wl, wv = PRESETS[preset]
        out = []
        for r in pool:
            roi = min(r.result.roi or 0, 3) / 3
            liq = (r.liquidity_units_per_day or 0) / maxd
            vol = 1 - min(0.5 if r.volatility is None else r.volatility, 1)   # 0.0 = flat, not unknown (GB-062)
            s = wp * r.result.profit / maxp + wr * roi + wl * liq + wv * vol
            out.append((s * r.result.confidence, r))
        out.sort(key=lambda x: x[0], reverse=True)
        res = []
        for s, r in out[:50]:
            r.score = s
            res.append(row(r))
        return res

    low_cap = [r for r in profitable if capital is None or (r.result.material_cost or 0) <= 0.1 * capital]
    high_cap = [r for r in profitable if capital is None or (r.result.material_cost or 0) <= capital]
    best = {"best_immediate": scored("immediate", [r for r in profitable if r.liquidity_units_per_day != 0]),
            "best_bulk": scored("bulk", [r for r in profitable if (r.liquidity_units_per_day or 0) > 0]),
            "best_low_capital": scored("low_capital", low_cap),
            "best_high_capital": scored("high_capital", high_cap)}
    for r in rows:                                    # "all" carries each row's last score, as to_dict() did
        base[id(r)]["score"] = round(r.score, 4)
    return {
        **best,
        "unprofitable": [base[id(r)] for r in sorted(complete, key=lambda r: r.result.profit or 0)
                         if (r.result.profit or 0) <= 0],
        "incomplete": [base[id(r)] for r in rows if not r.result.complete],
        "undervalued_materials": undervalued_materials(repo, history, recipes, market_id, now),
        "all": [base[id(r)] for r in rows],
    }


def _shrunk(rc: Recipe, res: CraftResult, checks: list[dict], output_prices, reagent_prices, fee_model, house_type,
            crafts: int, repo, dep: dict) -> tuple[CraftResult, dict | None]:
    """The main output has little history here and the `shrunk_price` check says it more likely sells
    lower: value it at that price (the budget plan's price too). Returns (result, what changed)."""
    chk = next((c for c in checks if c.get("code") == "shrunk_price" and (c.get("value_factor") or 1) < 1), None)
    if not chk or not res.complete or not res.outputs or res.outputs[0].disposition != "auction":
        return res, None
    main = res.outputs[0]
    brief = chk.get("shrink") or {}
    value = brief.get("value")
    if not value or not main.unit_value or value >= main.unit_value:
        return res, None
    from .valuation import ShrunkOutputProvider
    new = calculate(rc, reagent_prices=reagent_prices,
                    output_prices=ShrunkOutputProvider(output_prices, {main.item_id: (value, brief)}),
                    fee_model=fee_model, house_type=house_type, crafts=crafts, vendor_sell=_vendor_sell(repo, rc),
                    observed_deposit=dep or None)
    if not new.complete:
        return res, None
    new.assumptions.append(f"item {main.item_id}: valued at the shrunk price {new.outputs[0].unit_value}c, not "
                           f"{main.unit_value}c (little history here; other houses and similar items weighed in, "
                           f"{brief.get('n_eff_days')} effective days): an estimate")
    return new, {"raw_unit_value": main.unit_value, "raw_net": main.net, "raw_profit": res.profit,
                 "unit_value": new.outputs[0].unit_value, "disposition": new.outputs[0].disposition,
                 "value_factor": chk.get("value_factor"), "n_eff_days": brief.get("n_eff_days"),
                 "weights": brief.get("weights"), "prior": brief.get("prior"), "basis": brief.get("basis"),
                 "estimate": True}


def _deposit_risk(repo, market_id: str, now: int, res: CraftResult, a, memo: dict, fee_model=None) -> tuple[dict | None, int | None]:
    """Expected deposit cost of listing the main output (market/expiry.py), taken off the profit."""
    if not res.complete or not res.outputs or res.outputs[0].disposition != "auction" or res.profit is None:
        return None, None
    from ..market.analysis import current_listings
    from ..market.expiry import DepositRisk, cheaper_units
    risk = memo.get("_deposit_risk")
    if risk is None:
        risk = memo["_deposit_risk"] = DepositRisk(repo, now, fee_model)
    main = res.outputs[0]
    cheaper = 0
    if a.live and a.observed_at and main.unit_value:
        cheaper = cheaper_units(current_listings(repo, market_id, a.item_key, a.observed_at), main.unit_value)
    est = risk.assess(market_id, main.item_id, math.ceil(main.expected_qty), a.demand, cheaper)
    before = res.profit
    # GI-013: an expectation: only the expected share of what you list sells, the rest goes to a vendor
    sell = risk.sell_through(market_id, main.item_id, math.ceil(main.expected_qty), a.demand, cheaper)
    if sell.get("fraction") is not None and main.net is not None:
        from ..market.expiry import expected_value
        ev = expected_value(main.net, math.ceil(main.expected_qty), sell["fraction"], risk.vendor_sell(main.item_id))
        est = {**est, "sell_through": {**ev, "basis": sell["basis"], "source": sell["source"]}}
        if ev["lost"]:
            res.profit -= ev["lost"]
            res.margin = res.profit / res.gross_revenue if res.gross_revenue else None
            res.roi = res.profit / res.material_cost if res.material_cost else None
        res.assumptions = [x for x in res.assumptions if "assumed 100%" not in x]
        res.assumptions.append(f"expected sell-through {sell['fraction']:.0%} ({sell['basis']}): "
                               f"{ev['lost']}c off the profit (unsold units at the vendor price)")
    else:
        res.assumptions.append("theoretical: " + (sell.get("basis") or "sell-through not estimated"))
    if est.get("known") and est["cost"]:
        res.profit -= est["cost"]
        res.margin = res.profit / res.gross_revenue if res.gross_revenue else None
        res.roi = res.profit / res.material_cost if res.material_cost else None
    res.assumptions.append(f"expected deposit cost: {est['basis']}"
                           + ("; taken off the profit" if est.get("known") else ""))
    return est, before


def _vendor_sell(repo: SQLiteRepository, rc: Recipe) -> dict[int, int]:
    info = repo.items([o.item_id for o in rc.outputs])
    return {i: r["vendor_sell"] for i, r in info.items() if r.get("vendor_sell")}


def undervalued_materials(repo: SQLiteRepository, history: HistoryService, recipes: list[Recipe],
                          market_id: str, now: int, threshold: float = 0.2) -> list[dict]:
    seen, out = set(), []
    for rc in recipes:
        for rg in rc.reagents:
            if rg.item_id in seen:
                continue
            seen.add(rg.item_id)
            a = analyse_item(repo, history, market_id, make_item_key(rg.item_id), now)
            if a.live and a.hist_median_30d and a.market_value and a.days_of_history >= 7:
                disc = 1 - a.market_value / a.hist_median_30d
                if disc >= threshold and not any(f.code == "possible_manipulation" for f in a.flags):
                    out.append({"item_id": rg.item_id, "market_value": a.market_value,
                                "median_30d": a.hist_median_30d, "discount": round(disc, 4),
                                "days_of_history": a.days_of_history, "observed_at": a.observed_at,
                                # trust fields (P3-03): a live price; the analysis' own confidence
                                "conf": a.confidence, "age": max(0, (now - a.observed_at) // 1000), "basis": "live",
                                "flags": ["thin"] if any(f.code == "thin_market" for f in a.flags) else []})
    return sorted(out, key=lambda x: -x["discount"])

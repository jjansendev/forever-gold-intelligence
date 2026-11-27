"""Crafting opportunity ranking (Prompt 3): scores computed CraftResults with market context
and produces the named lists. Every row keeps its full CraftResult for line-by-line display."""
from __future__ import annotations

import math

from dataclasses import dataclass

from ..db.repository import SQLiteRepository
from ..fees import FeeModel
from ..market.analysis import analyse_item
from ..market.history import HistoryService, epoch_day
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

    def to_dict(self) -> dict:
        r = self.result
        return {
            "recipe_id": r.recipe.recipe_id, "name": r.recipe.name, "profession": r.recipe.profession,
            "material_cost": r.material_cost, "net_revenue": r.net_revenue, "profit": r.profit,
            "margin": r.margin, "roi": r.roi, "break_even_unit_price": r.break_even_unit_price,
            "complete": r.complete, "missing": r.missing, "assumptions": r.assumptions,
            "data_as_of": r.data_as_of, "confidence": r.confidence, "score": round(self.score, 4),
            "liquidity_units_per_day": self.liquidity_units_per_day, "volatility": self.volatility,
            "est_days_to_sell": self.est_days_to_sell, "reasons": self.reasons, "checks": self.checks or [],
            "demand_lo80": (self.demand or {}).get("lo80"), "demand_hi80": (self.demand or {}).get("hi80"),
            "demand_sizing": (self.demand or {}).get("sizing_per_day"), "demand_trust": (self.demand or {}).get("label"),
            "demand_share": (self.demand or {}).get("share"),
            "reagents": [{"item_id": x.item_id, "quantity": x.quantity, "unit_cost": x.unit_cost, "total": x.total,
                          "method": x.price.method if x.price else None, "source": x.price.source if x.price else None,
                          "observed_at": x.price.observed_at if x.price else None} for x in r.reagents],
            "outputs": [{"item_id": o.item_id, "expected_qty": o.expected_qty, "unit_value": o.unit_value,
                         "disposition": o.disposition, "gross": o.gross, "ah_cut": o.ah_cut, "net": o.net}
                        for o in r.outputs],
            "explain": r.explain(),
        }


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
        days = round(main.qty_min * crafts / (sz * dshare(a.demand)), 1) if sz else None
        reasons = [f.detail for f in a.flags if f.severity != "info"]
        checks = craft_checks(repo, history, market_id, now, res, a.days_of_history or 0, memo)
        rows.append(RankedCraft(res, 0.0, demand, a.volatility_30d, days, reasons, checks, a.demand))
    complete = [r for r in rows if r.result.complete]
    profitable = [r for r in complete if (r.result.profit or 0) > 0]
    maxp = max((r.result.profit for r in profitable), default=1) or 1
    maxd = max((r.liquidity_units_per_day or 0 for r in profitable), default=1) or 1

    def scored(preset: str, pool: list[RankedCraft]) -> list[dict]:
        wp, wr, wl, wv = PRESETS[preset]
        out = []
        for r in pool:
            roi = min(r.result.roi or 0, 3) / 3
            liq = (r.liquidity_units_per_day or 0) / maxd
            vol = 1 - min(r.volatility or 0.5, 1)
            s = wp * r.result.profit / maxp + wr * roi + wl * liq + wv * vol
            out.append((s * r.result.confidence, r))
        out.sort(key=lambda x: x[0], reverse=True)
        res = []
        for s, r in out[:50]:
            r.score = s
            res.append(r.to_dict())
        return res

    low_cap = [r for r in profitable if capital is None or (r.result.material_cost or 0) <= 0.1 * capital]
    high_cap = [r for r in profitable if capital is None or (r.result.material_cost or 0) <= capital]
    return {
        "best_immediate": scored("immediate", [r for r in profitable if r.liquidity_units_per_day != 0]),
        "best_bulk": scored("bulk", [r for r in profitable if (r.liquidity_units_per_day or 0) > 0]),
        "best_low_capital": scored("low_capital", low_cap),
        "best_high_capital": scored("high_capital", high_cap),
        "unprofitable": [r.to_dict() for r in sorted(complete, key=lambda r: r.result.profit or 0)
                         if (r.result.profit or 0) <= 0],
        "incomplete": [r.to_dict() for r in rows if not r.result.complete],
        "undervalued_materials": undervalued_materials(repo, history, recipes, market_id, now),
        "all": [r.to_dict() for r in rows],
    }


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
                                "days_of_history": a.days_of_history, "observed_at": a.observed_at})
    return sorted(out, key=lambda x: -x["discount"])

"""Crafting profitability calculator: transparent, line-by-line, with assumptions.

If any reagent or output has no trustworthy price, the result is marked incomplete and
profit fields are None. It never treats a missing price as zero."""
from __future__ import annotations

import math
from dataclasses import dataclass

from ..fees import FeeModel, quote
from ..fees import cut_rate as _cut_rate
from ..money import format_copper
# Reagent, Output and Recipe are plain data the DB layer builds too (db/app_repo.recipes): they live in
# models.py since GI-057 (P4-07) and keep their names here.
from ..models import Output, Reagent, Recipe  # noqa: F401
from .valuation import PricePoint, PriceProvider


@dataclass
class ReagentLine:
    item_id: int
    quantity: int
    unit_cost: int | None
    total: int | None
    price: PricePoint | None


@dataclass
class OutputLine:
    item_id: int
    expected_qty: float
    unit_value: int | None
    disposition: str                  # auction | vendor | unpriced
    gross: int | None
    ah_cut: int
    expected_deposit_loss: int | None   # None: sold on the AH and the deposit is unknown (excluded, flagged)
    net: int | None
    price: PricePoint | None
    sell_probability: float | None = None   # chance this output sells before expiry; None = unknown
    deposit_known: bool | None = None       # None: not sold on the AH (vendor / unpriced): no deposit applies


@dataclass
class CraftResult:
    recipe: Recipe
    crafts: int
    reagents: list[ReagentLine]
    outputs: list[OutputLine]
    material_cost: int | None
    gross_revenue: int | None
    ah_cut: int | None
    expected_deposit_loss: int | None
    net_revenue: int | None
    profit: int | None
    margin: float | None              # profit / gross revenue
    roi: float | None                 # profit / material cost
    break_even_unit_price: int | None # primary output price at which profit = 0
    complete: bool
    missing: list[str]
    assumptions: list[str]
    data_as_of: int | None            # oldest auction-house observation used (ms); vendor prices don't age
    confidence: float
    # ── structured caveats (additive; the note strings in `assumptions` stay) ──
    # profit is "if it sells": the chance of selling only scales the expected deposit loss here, never the
    # revenue (pages apply sell-through afterwards: market/expiry.apply).
    profit_basis: str = "if_sold"
    sell_probability: float | None = None   # lowest chance among the outputs sold on the AH; None = unknown
    sell_probability_known: bool = False
    deposit_known: bool = False             # every AH output's deposit known (observed/estimated)
    caveats: list | None = None             # [{"code", "text"}] (fees.CAVEATS)
    incomplete_reason: str | None = None    # why profit is None (first missing price), else None

    def explain(self) -> str:
        lines = [f"{self.recipe.name} x{self.crafts}"]
        for r in self.reagents:
            src = f"{r.price.method}/{r.price.source}" if r.price else "NO PRICE"
            lines.append(f"  - {r.quantity} x item {r.item_id} @ {format_copper(r.unit_cost)} = {format_copper(r.total)} [{src}]")
        for o in self.outputs:
            lines.append(f"  + {o.expected_qty:g} x item {o.item_id} @ {format_copper(o.unit_value)} ({o.disposition})"
                         f" gross {format_copper(o.gross)} cut {format_copper(o.ah_cut)} net {format_copper(o.net)}")
        lines.append(f"  = profit {format_copper(self.profit)}; ROI {self.roi:.1%}" if self.roi is not None
                     else f"  = profit {format_copper(self.profit)}")
        lines += [f"  ! {m}" for m in self.missing] + [f"  * {a}" for a in self.assumptions]
        return "\n".join(lines)


def calculate(recipe: Recipe, *, reagent_prices: PriceProvider, output_prices: PriceProvider,
              fee_model: FeeModel, house_type: str, crafts: int = 1,
              vendor_sell: dict[int, int] | None = None, sell_probability: dict[int, float] | None = None,
              observed_deposit: dict[int, int] | None = None, duration_h: int | None = None) -> CraftResult:
    if crafts <= 0:
        raise ValueError("crafts must be positive")
    if not recipe.outputs:
        raise ValueError("recipe has no outputs")
    vendor_sell = vendor_sell or {}
    sell_probability = sell_probability or {}
    observed_deposit = observed_deposit or {}
    missing: list[str] = []
    assumptions: list[str] = []
    if recipe.verification != "confirmed":
        assumptions.append(f"recipe data is '{recipe.verification}' (source: {recipe.source})")
    used: list[PricePoint] = []
    caveats: list[dict] = []

    # ── reagents ───────────────────────────────────────────────────────────
    rlines: list[ReagentLine] = []
    for rg in recipe.reagents:
        qty = rg.quantity * crafts
        pp = reagent_prices.price(rg.item_id)
        if pp is None:
            missing.append(f"no current/trusted price for reagent {rg.item_id}")
            rlines.append(ReagentLine(rg.item_id, qty, None, None, None))
            continue
        used.append(pp)
        rlines.append(ReagentLine(rg.item_id, qty, pp.value, pp.value * qty, pp))
    material = None if any(r.total is None for r in rlines) else sum(r.total for r in rlines)  # type: ignore[misc]

    # ── outputs ────────────────────────────────────────────────────────────
    olines: list[OutputLine] = []
    for out in recipe.outputs:
        q1, note = out.expected()
        if note:
            assumptions.append(note)
        q = q1 * crafts
        pp = output_prices.price(out.item_id)
        vend = vendor_sell.get(out.item_id)
        if pp is None and vend is None:
            missing.append(f"no current/trusted sale price for output {out.item_id}")
            olines.append(OutputLine(out.item_id, q, None, "unpriced", None, 0, None, None, None))
            continue
        ah_net = None
        fq = None
        if pp is not None:
            used.append(pp)
            gross = round(pp.value * q)
            fq = quote(gross, house_type=house_type, model=fee_model, quantity=math.ceil(q),
                       vendor_sell=vend, duration_h=duration_h,
                       sell_probability=sell_probability.get(out.item_id),
                       observed_deposit=observed_deposit.get(out.item_id))
            ah_net = fq.net_if_sold - fq.deposit_loss_or_zero     # unknown deposit: excluded, flagged below
        vend_total = round(vend * q) if vend is not None else None
        if vend_total is not None and (ah_net is None or vend_total >= ah_net):
            # a vendor sale is certain: no cut, no deposit, no sale risk (legitimate zeros)
            olines.append(OutputLine(out.item_id, q, vend, "vendor", vend_total, 0, 0, vend_total, None,
                                     sell_probability=1.0, deposit_known=None))
            if pp is not None:
                assumptions.append(f"item {out.item_id}: vendoring beats the AH after fees")
            continue
        assert fq is not None and pp is not None
        for a in fq.assumptions:
            if a not in assumptions:
                assumptions.append(a)
        olines.append(OutputLine(out.item_id, q, pp.value, "auction", fq.sale_price, fq.cut,
                                 fq.expected_deposit_loss, ah_net, pp, sell_probability=fq.sell_probability,
                                 deposit_known=fq.deposit_known))
        for c in fq.caveats:
            if c not in caveats:
                caveats.append(c)

    complete = not missing
    gross = cut = dep = net = profit = None
    margin = roi = None
    be = None
    if complete:
        gross = sum(o.gross for o in olines)                   # type: ignore[misc]
        cut = sum(o.ah_cut for o in olines)
        # the total is known only when every AH output's deposit is: an unknown one is not a 0 (GF-13)
        dep = (None if any(o.expected_deposit_loss is None for o in olines)
               else sum(o.expected_deposit_loss for o in olines))                  # type: ignore[misc]
        net = sum(o.net for o in olines)                       # type: ignore[misc]
        profit = net - material                                # type: ignore[operator]
        margin = profit / gross if gross else None
        roi = profit / material if material else None
        be = _break_even(olines, material, fee_model, house_type)  # type: ignore[arg-type]
    # Freshness = the oldest AUCTION price used. Vendor prices are fixed in the game, so when the addon
    # last saw the merchant (often days ago) says nothing about how current the result is.
    ts = [p.observed_at for p in used if p.observed_at is not None and p.method != "vendor"]
    conf = min((p.confidence for p in used), default=0.0) if complete else 0.0
    auction = [o for o in olines if o.disposition == "auction"]
    ps = [o.sell_probability for o in auction]
    p_known = all(p is not None for p in ps)             # no AH output: nothing to sell there, so "known"
    return CraftResult(recipe, crafts, rlines, olines, material, gross, cut, dep, net, profit, margin, roi,
                       be, complete, missing, assumptions, min(ts) if ts else None, round(conf, 3),
                       sell_probability=(min(ps) if ps else 1.0) if p_known else None,   # type: ignore[type-var]
                       sell_probability_known=p_known,
                       deposit_known=all(o.deposit_known for o in auction),
                       caveats=caveats, incomplete_reason=missing[0] if missing else None)


def _break_even(olines: list[OutputLine], material: int, model: FeeModel, house_type: str) -> int | None:
    """Unit price of the primary (first) output at which profit is zero, others held constant."""
    primary = olines[0]
    if primary.expected_qty <= 0:
        return None
    others = sum(o.net for o in olines[1:])            # type: ignore[misc]
    rate = 0.0 if primary.disposition == "vendor" else _cut_rate(house_type, model)
    # an unknown deposit is excluded here as in the profit (the result carries the deposit_excluded caveat)
    dep_loss = primary.expected_deposit_loss if primary.expected_deposit_loss is not None else 0
    needed = material + dep_loss - others
    if needed <= 0:
        return 0
    return math.ceil(needed / (primary.expected_qty * (1 - rate)))

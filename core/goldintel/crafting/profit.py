"""Crafting profitability calculator: transparent, line-by-line, with assumptions.

If any reagent or output has no trustworthy price, the result is marked incomplete and
profit fields are None. It never treats a missing price as zero."""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from ..fees import FeeModel, quote
from ..fees import cut_rate as _cut_rate
from ..money import format_copper
from .valuation import PricePoint, PriceProvider


@dataclass(frozen=True)
class Reagent:
    item_id: int
    quantity: int


@dataclass(frozen=True)
class Output:
    item_id: int
    qty_min: int
    qty_max: int
    qty_expected: float | None = None    # verified expected yield; None -> midpoint (flagged)

    def expected(self) -> tuple[float, str | None]:
        if self.qty_expected is not None:
            return self.qty_expected, None
        if self.qty_min == self.qty_max:
            return float(self.qty_min), None
        return (self.qty_min + self.qty_max) / 2, (
            f"item {self.item_id}: expected yield unverified; using midpoint of {self.qty_min}-{self.qty_max}")


@dataclass(frozen=True)
class Recipe:
    recipe_id: int
    name: str
    profession: str
    reagents: tuple[Reagent, ...]
    outputs: tuple[Output, ...]
    required_skill: int | None = None
    source: str = "unknown"
    verification: str = "unverified"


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
    expected_deposit_loss: int
    net: int | None
    price: PricePoint | None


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
            olines.append(OutputLine(out.item_id, q, None, "unpriced", None, 0, 0, None, None))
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
            ah_net = fq.net_if_sold - fq.expected_deposit_loss
        vend_total = round(vend * q) if vend is not None else None
        if vend_total is not None and (ah_net is None or vend_total >= ah_net):
            olines.append(OutputLine(out.item_id, q, vend, "vendor", vend_total, 0, 0, vend_total, None))
            if pp is not None:
                assumptions.append(f"item {out.item_id}: vendoring beats the AH after fees")
            continue
        assert fq is not None and pp is not None
        for a in fq.assumptions:
            if a not in assumptions:
                assumptions.append(a)
        olines.append(OutputLine(out.item_id, q, pp.value, "auction", fq.sale_price, fq.cut,
                                 fq.expected_deposit_loss, ah_net, pp))

    complete = not missing
    gross = cut = dep = net = profit = None
    margin = roi = None
    be = None
    if complete:
        gross = sum(o.gross for o in olines)                   # type: ignore[misc]
        cut = sum(o.ah_cut for o in olines)
        dep = sum(o.expected_deposit_loss for o in olines)
        net = sum(o.net for o in olines)                       # type: ignore[misc]
        profit = net - material                                # type: ignore[operator]
        margin = profit / gross if gross else None
        roi = profit / material if material else None
        be = _break_even(olines, material, fee_model, house_type)  # type: ignore[arg-type]
    # Freshness = the oldest AUCTION price used. Vendor prices are fixed in the game, so when the addon
    # last saw the merchant (often days ago) says nothing about how current the result is.
    ts = [p.observed_at for p in used if p.observed_at is not None and p.method != "vendor"]
    conf = min((p.confidence for p in used), default=0.0) if complete else 0.0
    return CraftResult(recipe, crafts, rlines, olines, material, gross, cut, dep, net, profit, margin, roi,
                       be, complete, missing, assumptions, min(ts) if ts else None, round(conf, 3))


def _break_even(olines: list[OutputLine], material: int, model: FeeModel, house_type: str) -> int | None:
    """Unit price of the primary (first) output at which profit is zero, others held constant."""
    primary = olines[0]
    if primary.expected_qty <= 0:
        return None
    others = sum(o.net for o in olines[1:])            # type: ignore[misc]
    rate = 0.0 if primary.disposition == "vendor" else _cut_rate(house_type, model)
    needed = material + primary.expected_deposit_loss - others
    if needed <= 0:
        return 0
    return math.ceil(needed / (primary.expected_qty * (1 - rate)))

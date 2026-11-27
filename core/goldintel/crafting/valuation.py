"""Price providers used to value reagents and crafted outputs.

Three reagent valuation methods (Prompt 3): current AH acquisition cost, historical average
cost, and user-entered acquisition cost. Providers return None when they have no
trustworthy value; they never substitute zero or a stale value presented as current."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol, Sequence

from ..market.history import DAY_MS, HistoryService, epoch_day
from ..models import make_item_key


@dataclass(frozen=True)
class PricePoint:
    value: int                      # copper per unit
    method: str                     # current_market | historical_median_30d | user | vendor
    source: str                     # data source (blizzard_api, user, vendor-db, ...)
    observed_at: int | None         # ms; None for user-entered values
    confidence: float
    notes: tuple[str, ...] = field(default_factory=tuple)


class PriceProvider(Protocol):
    def price(self, item_id: int, variant: str | None = None) -> PricePoint | None: ...


class CurrentMarketProvider:
    """Live market value. Returns None if the latest observation is stale.

    With `selling=True` (valuing things you'll put on the AH: crafted items, loot) a current value
    5x or more above the item's 30-day median isn't trusted: a few overpriced listings, or a partial
    look at the AH (a search page, a sniper browse), don't say what a stack of them will sell for.
    The 30-day median is used instead, and the note says why."""
    SPIKE_RATIO = 5.0

    def __init__(self, history: HistoryService, market_id: str, now: int, *, selling: bool = False) -> None:
        self.h, self.market_id, self.now, self.selling = history, market_id, now, selling

    def price(self, item_id: int, variant: str | None = None) -> PricePoint | None:
        key = make_item_key(item_id, variant)
        pv = self.h.live_price(self.market_id, key, self.now)
        if not pv.is_live or pv.confidence is None:
            return None
        if self.selling and pv.value:
            s = self.h.summary(self.market_id, key, epoch_day(self.now))
            med = s["median_30d"]
            if med and s["days_of_history"] >= 3 and pv.value >= self.SPIKE_RATIO * med:
                return PricePoint(med, "historical_median_30d", "price_daily", pv.observed_at,
                                  round(min(1.0, s["days_of_history"] / 14) * 0.8, 3),
                                  (f"current price {pv.value}c is {pv.value / med:.0f}x the 30-day median ({med}c); "
                                   "using the median, since a few high listings don't say what it sells for",))
        return PricePoint(pv.value, "current_market", pv.source or "?", pv.observed_at,
                          pv.confidence.score, tuple(pv.notes))


class LastSeenProvider:
    """Last resort for estimates (the profession planner): the item's last market value, even if
    older than 'current', up to `max_age_ms`. Says how old it is."""
    def __init__(self, history: HistoryService, market_id: str, now: int, max_age_ms: int = 14 * DAY_MS) -> None:
        self.h, self.market_id, self.now, self.max_age = history, market_id, now, max_age_ms

    def price(self, item_id: int, variant: str | None = None) -> PricePoint | None:
        pv = self.h.live_price(self.market_id, make_item_key(item_id, variant), self.now)
        if not pv.last_value or not pv.observed_at or self.now - pv.observed_at > self.max_age:
            return None
        return PricePoint(pv.last_value, "last_seen", pv.source or "?", pv.observed_at, 0.4,
                          (f"last seen {(self.now - pv.observed_at) / 3_600_000:.0f}h ago",))


class HistoricalProvider:
    """30-day median of daily market values (requires rollups)."""
    def __init__(self, history: HistoryService, market_id: str, now: int, min_days: int = 3) -> None:
        self.h, self.market_id, self.now, self.min_days = history, market_id, now, min_days

    def price(self, item_id: int, variant: str | None = None) -> PricePoint | None:
        s = self.h.summary(self.market_id, make_item_key(item_id, variant), epoch_day(self.now))
        if s["median_30d"] is None or s["days_of_history"] < self.min_days:
            return None
        last_ms = (s["last_day"] + 1) * DAY_MS if s["last_day"] is not None else None
        conf = min(1.0, s["days_of_history"] / 14) * 0.8
        return PricePoint(s["median_30d"], "historical_median_30d", "price_daily", last_ms, round(conf, 3),
                          (f"{s['days_of_history']} day(s) of history",))


class UserCostProvider:
    def __init__(self, costs: dict[int, int], note: str = "user-entered acquisition cost") -> None:
        for k, v in costs.items():
            if v < 0:
                raise ValueError(f"negative cost for item {k}")
        self.costs, self.note = dict(costs), note

    def price(self, item_id: int, variant: str | None = None) -> PricePoint | None:
        if item_id not in self.costs:
            return None
        return PricePoint(self.costs[item_id], "user", "user", None, 1.0, (self.note,))


class VendorProvider:
    """Vendor *purchase* prices (e.g. vials, thread, flux) from the vendor_price table."""
    def __init__(self, prices: dict[int, tuple[int, str, int | None]]) -> None:
        self.prices = prices   # item_id -> (copper per unit, source, observed_at)

    def price(self, item_id: int, variant: str | None = None) -> PricePoint | None:
        if item_id not in self.prices:
            return None
        v, src, ts = self.prices[item_id]
        return PricePoint(v, "vendor", src, ts, 0.95, ("unlimited vendor supply assumed",))


class FirstAvailable:
    """Try providers in order (e.g. user cost, then current market, then historical)."""
    def __init__(self, providers: Sequence[PriceProvider]) -> None:
        self.providers = list(providers)

    def price(self, item_id: int, variant: str | None = None) -> PricePoint | None:
        for p in self.providers:
            if (pp := p.price(item_id, variant)) is not None:
                return pp
        return None


class Cheapest:
    """Cheapest available acquisition route (e.g. vendor vs AH)."""
    def __init__(self, providers: Sequence[PriceProvider]) -> None:
        self.providers = list(providers)

    def price(self, item_id: int, variant: str | None = None) -> PricePoint | None:
        found = [pp for p in self.providers if (pp := p.price(item_id, variant)) is not None]
        return min(found, key=lambda pp: pp.value) if found else None


class CraftedCost:
    """A reagent you can make yourself (Bronze Tube, Coarse Blasting Powder...): what its own
    materials cost per unit made, when it can't be bought. Only recipes you know; at most `depth`
    levels of parts inside parts."""
    def __init__(self, base: PriceProvider, recipes, depth: int = 3) -> None:
        self.base, self.depth = base, depth
        self.by_output: dict[int, list] = {}
        for r in recipes:
            for o in r.outputs:
                self.by_output.setdefault(o.item_id, []).append(r)
        self._busy: set[int] = set()
        self._cache: dict[int, PricePoint | None] = {}

    def price(self, item_id: int, variant: str | None = None) -> PricePoint | None:
        if variant is None and item_id in self._cache:
            return self._cache[item_id]
        if item_id in self._busy or len(self._busy) >= self.depth or item_id not in self.by_output:
            return None
        self._busy.add(item_id)
        best = None
        try:
            for r in self.by_output[item_id]:
                out = next(o for o in r.outputs if o.item_id == item_id)
                made, _ = out.expected()
                total, conf, ts = 0, 1.0, []
                for rg in r.reagents:
                    pp = self.base.price(rg.item_id) or self.price(rg.item_id)
                    if pp is None:
                        total = None
                        break
                    total += pp.value * rg.quantity
                    conf = min(conf, pp.confidence)
                    if pp.observed_at:
                        ts.append(pp.observed_at)
                if total is None or made <= 0:
                    continue
                pp = PricePoint(round(total / made), "crafted_cost", f"your recipe {r.name}", min(ts) if ts else None,
                                round(conf * 0.9, 3), (f"not for sale: priced at what you'd spend making it ({r.name})",))
                if best is None or pp.value < best.value:
                    best = pp
        finally:
            self._busy.discard(item_id)
        if not self._busy:
            self._cache[item_id] = best
        return best


class ShrunkOutputProvider:
    """Outputs with little history here valued at the shrunk price (market/shrinkage.py, via the
    `shrunk_price` check in crafting/safeguards.py): `shrunk` maps item_id -> (shrunk value, brief).
    Every other item comes from `base` unchanged. The point keeps the raw price in its notes, so the
    Crafting page shows both and the budget plan (which used the shrunk price already) agrees."""
    def __init__(self, base: PriceProvider, shrunk: dict[int, tuple[int, dict]]) -> None:
        self.base, self.shrunk = base, dict(shrunk)

    def price(self, item_id: int, variant: str | None = None) -> PricePoint | None:
        pp = self.base.price(item_id, variant)
        if pp is None or variant is not None or item_id not in self.shrunk:
            return pp
        value, brief = self.shrunk[item_id]
        if not value or value >= pp.value:
            return pp
        return PricePoint(int(value), "shrunk", pp.source, pp.observed_at, pp.confidence,
                          (f"shrunk from {pp.value}c ({pp.method}): little history here, so weighed against other "
                           f"houses and similar items ({brief.get('n_eff_days')} effective days of evidence)",) + tuple(pp.notes))

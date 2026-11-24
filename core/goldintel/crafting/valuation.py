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
    """Live market value. Returns None if the latest observation is stale."""
    def __init__(self, history: HistoryService, market_id: str, now: int) -> None:
        self.h, self.market_id, self.now = history, market_id, now

    def price(self, item_id: int, variant: str | None = None) -> PricePoint | None:
        pv = self.h.live_price(self.market_id, make_item_key(item_id, variant), self.now)
        if not pv.is_live or pv.confidence is None:
            return None
        return PricePoint(pv.value, "current_market", pv.source or "?", pv.observed_at,
                          pv.confidence.score, tuple(pv.notes))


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

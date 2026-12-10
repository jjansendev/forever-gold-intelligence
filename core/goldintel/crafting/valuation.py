"""Price providers used to value reagents and crafted outputs.

Three reagent valuation methods (Prompt 3): current AH acquisition cost, historical average
cost, and user-entered acquisition cost. Providers return None when they have no
trustworthy value; they never substitute zero or a stale value presented as current."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol, Sequence

from ..market.history import HistoryService
from ..market.stats import copper
from ..models import make_item_key


@dataclass(frozen=True)
class PricePoint:
    value: int                      # copper per unit (fractional under 1c a unit: GI-065)
    method: str                     # current_market | historical_median_30d | last_seen | user | vendor | crafted_cost
    source: str                     # data source (blizzard_api, user, vendor-db, ...)
    observed_at: int | None         # ms of the newest raw observation behind it; None for user-entered values
    confidence: float
    notes: tuple[str, ...] = field(default_factory=tuple)
    quote: object | None = field(default=None, compare=False)   # market/quote.PriceQuote (basis, age, flags)


class PriceProvider(Protocol):
    def price(self, item_id: int, variant: str | None = None) -> PricePoint | None: ...


METHOD_OF_BASIS = {"live": "current_market", "median": "historical_median_30d", "last_seen": "last_seen"}


def _model(history: HistoryService, market_id: str, now: int, model=None):
    if model is not None:
        return model
    from ..market.quote import TrustModel
    return TrustModel(history.repo, history, market_id, now)


def _point(q, notes: tuple[str, ...] = ()) -> PricePoint | None:
    if q is None or q.value is None:
        return None
    method = METHOD_OF_BASIS.get(q.basis, q.basis)
    source = "price_daily" if q.basis == "median" else (q.source or "?")
    return PricePoint(copper(q.value), method, source, q.observed_at, q.confidence, tuple(q.notes) + notes, q)


class CurrentMarketProvider:
    """Live market value (the shared trust model, market/quote.py). Returns None if the latest
    observation isn't current.

    With `selling=True` (valuing things you'll put on the AH: crafted items, loot) a current value
    5x or more above the item's 30-day median isn't trusted: a few overpriced listings, or a partial
    look at the AH (a search page, a sniper browse), don't say what a stack of them will sell for.
    The 30-day median is used instead, and the note says why. Buying (the default) prices what is
    actually listed, a lone high listing included (GI-003)."""
    SPIKE_RATIO = 5.0

    def __init__(self, history: HistoryService, market_id: str, now: int, *, selling: bool = False,
                 model=None) -> None:
        self.h, self.market_id, self.now, self.selling = history, market_id, now, selling
        self.model = _model(history, market_id, now, model)

    def price(self, item_id: int, variant: str | None = None) -> PricePoint | None:
        key = make_item_key(item_id, variant)
        q = (self.model.sell_price(key, allow_stale=False) if self.selling
             else self.model.buy_price(key, allow_stale=False))
        if q.value is None:
            return None
        return _point(q)


class BuyQuoteProvider:
    """What a material costs to BUY (market/quote.TrustModel.buy_price): live listings as they are;
    when nothing is current, max(median, last seen) with `stale` (and `diverging` when the last price
    seen is over 1.25x the median: GI-002, the 5s-median / 15s-last-seen case is priced at 15s)."""

    def __init__(self, history: HistoryService, market_id: str, now: int, *, model=None,
                 median_min_days: int = 3, allow_stale: bool = True, last_seen_alone: bool = False) -> None:
        self.model = _model(history, market_id, now, model)
        self.min_days, self.allow_stale, self.last_alone = median_min_days, allow_stale, last_seen_alone

    def price(self, item_id: int, variant: str | None = None) -> PricePoint | None:
        return _point(self.model.buy_price(make_item_key(item_id, variant), median_min_days=self.min_days,
                                           allow_stale=self.allow_stale, last_seen_alone=self.last_alone))


class SellQuoteProvider:
    """What an item SELLS for (market/quote.TrustModel.sell_price): live, outlier-guarded (5x the median
    -> the median); when nothing is current, min(median, last seen), flagged."""

    def __init__(self, history: HistoryService, market_id: str, now: int, *, model=None,
                 median_min_days: int = 3, allow_stale: bool = True, last_seen_alone: bool = False) -> None:
        self.model = _model(history, market_id, now, model)
        self.min_days, self.allow_stale, self.last_alone = median_min_days, allow_stale, last_seen_alone

    def price(self, item_id: int, variant: str | None = None) -> PricePoint | None:
        return _point(self.model.sell_price(make_item_key(item_id, variant), median_min_days=self.min_days,
                                            allow_stale=self.allow_stale, last_seen_alone=self.last_alone))


class HistoricalProvider:
    """30-day median of daily market values (requires rollups). Dated by the newest raw observation
    behind it (never the end of its UTC day, which is in the future for today: GI-002)."""
    def __init__(self, history: HistoryService, market_id: str, now: int, min_days: int = 3, model=None) -> None:
        self.h, self.market_id, self.now, self.min_days = history, market_id, now, min_days
        self.model = _model(history, market_id, now, model)

    def price(self, item_id: int, variant: str | None = None) -> PricePoint | None:
        q = self.model.median_price(make_item_key(item_id, variant), min_days=self.min_days)
        if q.value is None:
            return None
        return PricePoint(copper(q.value), "historical_median_30d", "price_daily", q.observed_at, q.confidence,
                          (f"{q.days} day(s) of history",) + tuple(q.notes), q)


class UserCostProvider:
    def __init__(self, costs: dict[int, int], note: str = "user-entered acquisition cost") -> None:
        for k, v in costs.items():
            if v < 0:
                raise ValueError(f"negative cost for item {k}")
        self.costs, self.note = dict(costs), note

    def price(self, item_id: int, variant: str | None = None) -> PricePoint | None:
        if item_id not in self.costs:
            return None
        from ..market.quote import PriceQuote
        return PricePoint(self.costs[item_id], "user", "user", None, 1.0, (self.note,),
                          PriceQuote(self.costs[item_id], "user", "buy", None, None, 1.0, (), "user", self.note))


# Vendor buy prices (GF-12). Confidence by where the price was seen, all ASSUMED weights (no measurement of how
# often Forever hotfixes vendor prices exists): your client at the vendor (source 'addon') within
# VENDOR_CLIENT_FRESH_DAYS keeps the old 0.95; an older client reading VENDOR_CLIENT_OLD_CONF; any other source
# (the Everloot / data-repo catalogue, or unknown) VENDOR_CATALOG_CONF, because a catalogue price can be outdated
# after a hotfix (market/vendor_check.py records one 5x off on 2026-12-07). Visiting the vendor with the addon
# refreshes it. Ages are reported, never assumed.
VENDOR_CLIENT_SOURCES = ("addon",)
VENDOR_CLIENT_FRESH_DAYS = 30
VENDOR_CLIENT_CONF = 0.95
VENDOR_CLIENT_OLD_CONF = 0.85
VENDOR_CATALOG_CONF = 0.75
VENDOR_CATALOG_LABEL = "catalogue vendor price (may be outdated after hotfixes)"


def vendor_trust(source: str | None, observed_at: int | None, now: int | None) -> dict:
    """{confidence, age_s, client (bool), label, flags} for one vendor buy price. now None: age unknown."""
    age_s = max(0, (now - observed_at) // 1000) if now is not None and observed_at is not None else None
    if (source or "") in VENDOR_CLIENT_SOURCES:
        days = age_s / 86_400 if age_s is not None else None
        old = days is not None and days > VENDOR_CLIENT_FRESH_DAYS
        when = f" {days:.0f} day(s) ago" if days is not None else ""
        return {"confidence": VENDOR_CLIENT_OLD_CONF if old else VENDOR_CLIENT_CONF, "age_s": age_s, "client": True,
                "label": f"vendor price seen in your client{when}", "flags": ("vendor_price_old",) if old else ()}
    return {"confidence": VENDOR_CATALOG_CONF, "age_s": age_s, "client": False, "label": VENDOR_CATALOG_LABEL,
            "flags": ("vendor_catalog",)}


class VendorProvider:
    """Vendor *purchase* prices (e.g. vials, thread, flux) from the vendor_price table, with where each was seen
    and its age (vendor_trust). `now` (ms) gives the ages; without it the age is unknown (None)."""
    def __init__(self, prices: dict[int, tuple[int, str, int | None]], now: int | None = None) -> None:
        self.prices = prices   # item_id -> (copper per unit, source, observed_at)
        self.now = now

    def price(self, item_id: int, variant: str | None = None) -> PricePoint | None:
        if item_id not in self.prices:
            return None
        v, src, ts = self.prices[item_id]
        t = vendor_trust(src, ts, self.now)
        from ..market.quote import PriceQuote
        return PricePoint(v, "vendor", src, ts, t["confidence"], ("unlimited vendor supply assumed", t["label"]),
                          PriceQuote(v, "vendor", "buy", ts, t["age_s"], t["confidence"], t["flags"], src, t["label"]))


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
                total, conf, ts, legs = 0, 1.0, [], []
                for rg in r.reagents:
                    pp = self.base.price(rg.item_id) or self.price(rg.item_id)
                    if pp is None:
                        total = None
                        break
                    total += pp.value * rg.quantity
                    conf = min(conf, pp.confidence)
                    legs.append(pp.quote)
                    if pp.observed_at:
                        ts.append(pp.observed_at)
                if total is None or made <= 0:
                    continue
                from ..market.quote import PriceQuote
                flags = tuple(dict.fromkeys(f for q in legs if q is not None for f in q.flags))
                note = f"not for sale: priced at what you'd spend making it ({r.name})"
                t0 = min(ts) if ts else None
                pp = PricePoint(round(total / made), "crafted_cost", f"your recipe {r.name}", t0,
                                round(conf * 0.9, 3), (note,),
                                PriceQuote(round(total / made), "crafted", "buy", t0, None, round(conf * 0.9, 3),
                                           flags, "recipe", note))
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
                           f"houses and similar items ({brief.get('n_eff_days')} effective days of evidence)",) + tuple(pp.notes),
                          pp.quote)

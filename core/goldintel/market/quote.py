"""One trust model for every price a recommendation rests on (GI-014, GI-002, GI-003, GI-042, GI-043).

A `PriceQuote` is a price with everything needed to judge it:
  value        copper per unit (None when there is no price you can act on)
  basis        live (the newest scan, still current) | last_seen (the item's newest observation, too old to
               be current) | median (the N-day median of daily values) | vendor | user | crafted | none
  observed_at  when the NEWEST RAW observation behind the value was made: never a day boundary and never
               later than now (a median used to be stamped at the end of its UTC day: "just now", GI-002)
  age_s        now - observed_at, in seconds
  confidence   0..1, see `score`
  flags        stale, thin, lone_high, diverging (last seen far from the median), provisional (short
               history), falling (market below its median), short_depth (fewer listed than you need),
               not_listed (no listing now)
  label        a short human description ("live scan 0.5 h ago", "14-day median; last seen 15s 14 h ago")

Buying and selling are priced differently on purpose:
  `buy_price`  what you would PAY. Live listings, as they are: one or two listings at 5x the median are what
               is for sale, so they are the price (flag lone_high, "only N listed at X"), never the median
               (GI-003). When nothing is current: max(median, last seen) (GI-002: a 30-day median of 5s
               with 15s last seen never prices a buy at 5s), flagged `stale`, plus `diverging` when
               last seen / median > 1.25. `walk` costs a quantity over LIVE listings only.
  `sell_price` what you would GET. A live price 5x+ the median isn't what a stack sells for: the median
               (flag lone_high; the outlier guard Crafting outputs always had). When nothing is current:
               min(median, last seen), flagged `stale` (+ `diverging`/`falling` when last seen is well
               below the median).

Confidence (`score`) = source reliability x snapshot sample (real snapshots in the last 24 h) x listing
depth x age decay x history depth x demand trust x spread (30-day volatility) x basis x flag penalties.
It is monotone non-increasing in age; a median or last-seen price always scores below the same item's
fresh live price; an ideal market (official data, hourly snapshots, deep, fresh, 14+ days, good demand,
stable) scores about 0.9. Strategy thresholds (flipping/engine.py STRATEGIES) are calibrated on it.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from ..models import SOURCE_RELIABILITY
from .history import DAY_MS, MIN_MEDIAN_DAYS, NEWEST_SCAN_MAX_MS, STALE_AFTER_MS
from .stats import copper, price_round

STALE_DIVERGENCE = 1.25       # last seen / median above this: the median doesn't describe today's market
FALLING_RATIO = 0.8           # current (or last seen) below 0.8 x median: a falling market
LONE_HIGH_RATIO = 5.0         # same rule as market/analysis.py and CurrentMarketProvider(selling=True)
LAST_SEEN_MAX_MS = 14 * DAY_MS
MEDIAN_MIN_DAYS = MIN_MEDIAN_DAYS   # 5 distinct days in the 30-day window (GB-001, decision 1)
FULL_HISTORY_DAYS = 14
PROVISIONAL_DAYS = 7
MEDIAN_RELIABILITY = 0.8      # a median from daily rows (own scans, the data repo, auctionhouse.fyi)

BASIS_FACTOR = {"live": 1.0, "median": 0.8, "last_seen": 0.7}
DEMAND_FACTOR = {"good": 1.0, "rough": 0.92, "poor": 0.85}
DEMAND_UNKNOWN = 0.85
FLAG_PENALTY = {"diverging": 0.6, "lone_high": 0.6}
BOOK_THIN = True              # under 3 distinct asks (analysis.book_proxies) also triggers the thin factor

BASIS_WORDS = {"live": "live scan", "last_seen": "last seen", "median": "median", "vendor": "vendor price",
               "user": "your cost", "crafted": "crafted cost", "none": "no price"}


def age_factor(age_ms: int | None, window_ms: int) -> float:
    """1.0 for a brand-new observation, falling linearly to 0.75 at the end of the live window, then
    0.75 x window / age (floor 0.05). Continuous and non-increasing in age."""
    if age_ms is None:
        return 0.3
    if age_ms <= 0:
        return 1.0
    w = max(1, window_ms)
    if age_ms <= w:
        return 1.0 - 0.25 * age_ms / w
    return max(0.05, 0.75 * w / age_ms)


def score(*, source: str | None, snapshots_24h: int, thin: bool, age_ms: int | None, window_ms: int,
          days: int, demand_label: str | None, volatility: float | None, basis: str = "live",
          flags=()) -> tuple[float, dict]:
    """The confidence of one price, with its parts (so the UI can say why)."""
    rel = SOURCE_RELIABILITY.get(source or "", MEDIAN_RELIABILITY if basis == "median" else 0.3)
    if basis == "median":
        rel = min(rel, MEDIAN_RELIABILITY)
    sample = min(1.0, 0.5 + 0.125 * max(1, snapshots_24h or 1))
    depth = 0.5 if thin else 1.0
    agef = age_factor(age_ms, window_ms)
    if basis != "live":
        agef = min(agef, 0.75)                     # not current: never the fresh-price age credit
    hist = 0.7 + 0.3 * min(1.0, max(0, days or 0) / FULL_HISTORY_DAYS)
    dem = DEMAND_FACTOR.get(demand_label or "", DEMAND_UNKNOWN)
    spread = 0.9 if volatility is None else max(0.6, 1.0 - float(volatility))
    bf = BASIS_FACTOR.get(basis, 0.5)
    pen = 1.0
    for f in flags:
        pen *= FLAG_PENALTY.get(f, 1.0)
    s = rel * sample * depth * agef * hist * dem * spread * bf * pen
    parts = {"source": round(rel, 3), "sample": round(sample, 3), "depth": depth, "age": round(agef, 3),
             "history": round(hist, 3), "demand": dem, "spread": round(spread, 3), "basis": bf,
             "flags": round(pen, 3), "snapshots_24h": snapshots_24h, "days": days}
    return round(max(0.0, min(1.0, s)), 3), parts


@dataclass(frozen=True)
class PriceQuote:
    value: int | None
    basis: str
    side: str                                  # buy | sell
    observed_at: int | None
    age_s: int | None
    confidence: float
    flags: tuple[str, ...] = ()
    source: str | None = None
    label: str = ""
    days: int = 0
    median: int | None = None
    last_seen: int | None = None
    last_seen_at: int | None = None
    live_value: int | None = None
    listings: int | None = None
    units: int | None = None
    notes: tuple[str, ...] = ()
    parts: dict = field(default_factory=dict, compare=False, hash=False)

    def to_dict(self) -> dict:
        return {"value": self.value, "basis": self.basis, "side": self.side, "observed_at": self.observed_at,
                "age_s": self.age_s, "confidence": self.confidence, "flags": list(self.flags),
                "source": self.source, "label": self.label, "days": self.days, "median": self.median,
                "last_seen": self.last_seen, "last_seen_at": self.last_seen_at, "live_value": self.live_value,
                "listings": self.listings, "units": self.units, "notes": list(self.notes), "parts": self.parts}

    def fields(self) -> dict:
        """The per-row fields every recommendation carries: quote, conf, age, basis, flags."""
        return {"quote": self.to_dict(), "conf": self.confidence, "age": self.age_s, "basis": self.basis,
                "flags": list(self.flags)}


NO_QUOTE_FLAGS = ("no_price",)


def none_quote(side: str, note: str = "no price") -> PriceQuote:
    return PriceQuote(None, "none", side, None, None, 0.0, NO_QUOTE_FLAGS, None, note)


def combine(quotes, *, basis: str | None = None) -> dict:
    """Row-level fields from several legs (a craft's reagents and outputs, a shuffle's buy and sell):
    confidence = the lowest leg, age = the oldest market leg, basis = the weakest market basis,
    flags = all of them. Legs without a quote are ignored."""
    qs = [q for q in quotes if q is not None]
    if not qs:
        return {"quote": None, "conf": 0.0, "age": None, "basis": basis or "none", "flags": ["no_price"]}
    market = [q for q in qs if q.basis in ("live", "last_seen", "median")]
    order = {"none": 0, "last_seen": 1, "median": 2, "live": 3}
    weakest = min(market or qs, key=lambda q: (order.get(q.basis, 4), q.confidence))
    ages = [q.age_s for q in market if q.age_s is not None]
    flags: list[str] = []
    for q in qs:
        for f in q.flags:
            if f not in flags:
                flags.append(f)
    oldest = max(market, key=lambda q: q.age_s or 0) if market else None
    return {"quote": weakest.to_dict(), "conf": round(min(q.confidence for q in qs), 3),
            "age": max(ages) if ages else None, "basis": basis or weakest.basis, "flags": flags,
            "observed_at": oldest.observed_at if oldest else None}


def _age_words(age_s: int | None) -> str:
    if age_s is None:
        return "age unknown"
    h = age_s / 3600
    if h < 1:
        return f"{max(0, round(age_s / 60))} min ago"
    return f"{h:.1f} h ago" if h < 48 else f"{h / 24:.0f} days ago"


class TrustModel:
    """Buy and sell quotes for one house at one moment. Cheap to create; caches per item."""

    def __init__(self, repo, history, market_id: str, now: int) -> None:
        self.repo, self.h, self.market_id, self.now = repo, history, market_id, now
        self._a: dict[str, object] = {}
        self._q: dict[tuple, PriceQuote] = {}
        self._lst: dict[str, list] = {}

    # ── facts ──────────────────────────────────────────────────────────────
    def analysis(self, item):
        key = str(item)
        if key not in self._a:
            from .analysis import analyse_item
            self._a[key] = analyse_item(self.repo, self.h, self.market_id, key, self.now)
        return self._a[key]

    def listings(self, item) -> list:
        """The live listings (the newest scan, while it is current); [] otherwise."""
        key = str(item)
        if key not in self._lst:
            a = self.analysis(key)
            from .analysis import current_listings
            self._lst[key] = (current_listings(self.repo, self.market_id, key, a.observed_at)
                              if a.live and a.observed_at else [])
        return self._lst[key]

    def _window(self, a) -> int:
        return STALE_AFTER_MS.get(a.source or "", NEWEST_SCAN_MAX_MS)

    def _score(self, a, basis: str, observed_at: int | None, flags, *, thin: bool | None = None) -> tuple[float, dict]:
        # Demand caveats: a churn-suspect estimate (relisting suspected) already carries a label one step lower
        # (demand.apply_churn), and that label is what flows in here as demand_label: no second penalty.
        # Thin market: the existing factor (depth 0.5) is triggered by the snapshot's thin_market flag (few
        # listings / units). The order-book proxies (analysis.book_proxies: few price points, or under half a day
        # of estimated sales listed) can say thin when that flag does not. Only `few_price_points` (the price rests
        # on under 3 distinct asks) triggers the same factor, once. `thin_vs_sales` does not: on real data
        # (house-113) it fires on the deepest commodities (Runecloth 0.15 days, Linen 0.23 days of sales listed,
        # because the sales estimate includes cancellations) and would halve their confidence below thin gear's.
        thin_by = None
        if thin is None:
            thin = any(f.code == "thin_market" for f in a.flags)
            thin_by = "listings" if thin else None
            if not thin and BOOK_THIN and (getattr(a, "book", None) or {}).get("few_price_points"):
                thin, thin_by = True, "book_few_price_points"
        conf, parts = score(source=a.source if basis != "median" else (a.source or "price_daily"),
                            snapshots_24h=getattr(a, "snapshots_24h", 1) or 1, thin=bool(thin),
                            age_ms=None if observed_at is None else max(0, self.now - observed_at),
                            window_ms=self._window(a), days=a.days_of_history,
                            demand_label=(a.demand or {}).get("label"), volatility=a.volatility_30d,
                            basis=basis, flags=flags)
        if thin_by:
            parts["thin_by"] = thin_by
        return conf, parts

    def _last_seen(self, a) -> tuple[int | None, int | None]:
        last, at = getattr(a, "last_value", None), a.observed_at
        if last and at and self.now - at <= LAST_SEEN_MAX_MS:
            return copper(last), at
        return None, None

    def _median(self, a, min_days: int) -> int | None:
        # never fewer than MIN_MEDIAN_DAYS days in the window the median is taken over (GB-001)
        need = max(min_days, MIN_MEDIAN_DAYS)
        return a.hist_median_30d if a.hist_median_30d and a.days_of_history >= need else None

    # ── quotes ─────────────────────────────────────────────────────────────
    def buy_price(self, item, *, median_min_days: int = MEDIAN_MIN_DAYS, allow_stale: bool = True,
                  last_seen_alone: bool = False) -> PriceQuote:
        """`allow_stale=False`: live only. `last_seen_alone`: with no median either, price from the last
        price seen (<= 14 days; the Profession Planner's estimates). Off by default: an old observation
        alone isn't a price to act on (Crafting reports such a recipe incomplete, as before)."""
        k = ("buy", str(item), median_min_days, allow_stale, last_seen_alone)
        if k not in self._q:
            self._q[k] = self._buy(self.analysis(item), median_min_days, allow_stale, last_seen_alone)
        return self._q[k]

    def sell_price(self, item, *, median_min_days: int = MEDIAN_MIN_DAYS, allow_stale: bool = True,
                   last_seen_alone: bool = False) -> PriceQuote:
        k = ("sell", str(item), median_min_days, allow_stale, last_seen_alone)
        if k not in self._q:
            self._q[k] = self._sell(self.analysis(item), median_min_days, allow_stale, last_seen_alone)
        return self._q[k]

    def _common_flags(self, a) -> list[str]:
        f = []
        if any(x.code == "thin_market" for x in a.flags):
            f.append("thin")
        if a.days_of_history < PROVISIONAL_DAYS:
            f.append("provisional")
        return f

    def _buy(self, a, min_days: int, allow_stale: bool, last_alone: bool = False) -> PriceQuote:
        med = self._median(a, min_days)
        raw = getattr(a, "raw_live_value", None) or (a.market_value if a.live else None)
        flags = self._common_flags(a)
        if a.live and raw:
            notes = []
            if getattr(a, "lone_high", False):
                flags.append("lone_high")
                notes.append(f"only {a.listings} listing(s) ({a.units} units) on the AH, at {raw}c: that is what "
                             f"buying costs, not the {a.hist_median_30d}c median")
            if med and raw < FALLING_RATIO * med:
                flags.append("falling")
            age = max(0, self.now - a.observed_at) // 1000
            pen = [f for f in flags if f != "lone_high"]        # a lone high price is real on the buy side
            conf, parts = self._score(a, "live", a.observed_at, pen)
            label = (f"only {a.listings} listed at {raw}c ({_age_words(age)})" if "lone_high" in flags
                     else f"live scan {_age_words(age)}")
            return PriceQuote(copper(raw), "live", "buy", a.observed_at, age, conf, tuple(flags), a.source, label,
                              a.days_of_history, a.hist_median_30d, None, None, copper(raw), a.listings, a.units,
                              tuple(notes), parts)
        if not allow_stale:
            return none_quote("buy", "not listed now")
        last, last_at = self._last_seen(a)
        flags.append("stale")
        notes = []
        if last and med:
            value = max(med, last)
            basis = "last_seen" if last >= med else "median"
            if last / med > STALE_DIVERGENCE:
                flags.append("diverging")
                notes.append(f"last seen at {last}c ({_age_words((self.now - last_at) // 1000)}), "
                             f"{last / med:.1f}x the {a.days_of_history}-day median {med}c: priced at the higher one")
        elif last and last_alone:
            value, basis = last, "last_seen"
        elif med:
            value, basis = med, "median"
        else:
            return none_quote("buy", "no current, recent or historical price")
        obs = last_at if basis == "last_seen" else (getattr(a, "median_observed_at", None) or last_at)
        if obs is not None:
            obs = min(obs, self.now)
        age = None if obs is None else max(0, self.now - obs) // 1000
        conf, parts = self._score(a, basis, obs, flags)
        label = (f"last seen {_age_words(age)}" if basis == "last_seen"
                 else f"{a.days_of_history}-day median (newest data {_age_words(age)})")
        if "diverging" in flags:
            label += f"; median {med}c, last seen {last}c"
        return PriceQuote(copper(value), basis, "buy", obs, age, conf, tuple(flags), a.source, label,
                          a.days_of_history, a.hist_median_30d, last, last_at, None, a.listings, a.units,
                          tuple(notes), parts)

    def _sell(self, a, min_days: int, allow_stale: bool, last_alone: bool = False) -> PriceQuote:
        med = self._median(a, min_days)
        raw = getattr(a, "raw_live_value", None) or (a.market_value if a.live else None)
        flags = self._common_flags(a)
        if a.live and raw:
            age = max(0, self.now - a.observed_at) // 1000
            if med and raw >= LONE_HIGH_RATIO * med:
                # a few listings far above the usual price don't say what a stack sells for
                flags.append("lone_high")
                conf, parts = self._score(a, "median", a.observed_at, flags)
                return PriceQuote(copper(med), "median", "sell", min(self.now, a.observed_at), age, conf, tuple(flags),
                                  a.source, f"{a.days_of_history}-day median (live {raw}c is {raw / med:.0f}x it)",
                                  a.days_of_history, med, None, None, copper(raw), a.listings, a.units,
                                  (f"current price {raw}c is {raw / med:.0f}x the 30-day median ({med}c); "
                                   "using the median, since a few high listings don't say what it sells for",), parts)
            if med and raw < FALLING_RATIO * med:
                flags.append("falling")
            conf, parts = self._score(a, "live", a.observed_at, flags)
            return PriceQuote(copper(raw), "live", "sell", a.observed_at, age, conf, tuple(flags), a.source,
                              f"live scan {_age_words(age)}", a.days_of_history, a.hist_median_30d, None, None,
                              copper(raw), a.listings, a.units, (), parts)
        if not allow_stale:
            return none_quote("sell", "not listed now")
        last, last_at = self._last_seen(a)
        flags.append("stale")
        notes = []
        if last and med:
            value = min(med, last)
            basis = "last_seen" if last <= med else "median"
            if med / last > STALE_DIVERGENCE:
                flags += ["diverging", "falling"]
                notes.append(f"last seen at {last}c, below the {a.days_of_history}-day median {med}c: "
                             "valued at the lower one")
        elif med:
            value, basis = med, "median"
        elif last and last_alone:
            value, basis = last, "last_seen"
        else:
            return none_quote("sell", "no current, recent or historical price")
        obs = last_at if basis == "last_seen" else (getattr(a, "median_observed_at", None) or last_at)
        if obs is not None:
            obs = min(obs, self.now)
        age = None if obs is None else max(0, self.now - obs) // 1000
        conf, parts = self._score(a, basis, obs, flags)
        label = (f"last seen {_age_words(age)}" if basis == "last_seen"
                 else f"{a.days_of_history}-day median (newest data {_age_words(age)})")
        return PriceQuote(copper(value), basis, "sell", obs, age, conf, tuple(flags), a.source, label,
                          a.days_of_history, a.hist_median_30d, last, last_at, None, a.listings, a.units,
                          tuple(notes), parts)

    def median_price(self, item, *, min_days: int = MEDIAN_MIN_DAYS, side: str = "buy") -> PriceQuote:
        """The N-day median itself (the Crafting page's "historical" method), dated by the newest raw
        observation behind it. Flags `diverging` when the price now (live, else last seen) is over 1.25x
        the median: the median then understates what buying costs today (GI-042)."""
        a = self.analysis(item)
        med = self._median(a, min_days)
        if not med:
            return none_quote(side, f"under {min_days} days of history")
        flags = self._common_flags(a)
        if not a.live:
            flags.append("stale")
        now_v = (getattr(a, "raw_live_value", None) if a.live else None) or self._last_seen(a)[0]
        notes = []
        if now_v and now_v / med > STALE_DIVERGENCE:
            flags.append("diverging")
            notes.append(f"{'listed now' if a.live else 'last seen'} at {now_v}c, {now_v / med:.1f}x this "
                         f"{a.days_of_history}-day median ({med}c)")
        elif now_v and now_v < FALLING_RATIO * med:
            flags.append("falling")
        obs = getattr(a, "median_observed_at", None)
        obs = None if obs is None else min(obs, self.now)
        age = None if obs is None else max(0, self.now - obs) // 1000
        conf, parts = self._score(a, "median", obs, flags)
        return PriceQuote(copper(med), "median", side, obs, age, conf, tuple(flags), "price_daily",
                          f"{a.days_of_history}-day median (newest data {_age_words(age)})", a.days_of_history,
                          med, a.last_value, a.observed_at, getattr(a, "raw_live_value", None), a.listings, a.units,
                          tuple(notes), parts)

    # ── depth ──────────────────────────────────────────────────────────────
    def walk(self, item, qty: int | float) -> dict:
        """Cost of buying `qty` units from the LIVE listings, cheapest first (GI-043). Stale listings are
        never walked: a 14-hour-old ladder isn't what you can buy. `total` is None when fewer are listed
        ("only N available")."""
        import math
        need = max(0, math.ceil(qty - 1e-9))
        ls = sorted((l for l in self.listings(item) if l.unit and l.quantity), key=lambda l: l.unit)
        available = sum(l.quantity for l in ls)
        a = self.analysis(item)
        out = {"qty": need, "available": available, "listed_now": bool(ls), "observed_at": a.observed_at if ls else None}
        left, cost, top = need, 0, None
        for l in ls:
            if left <= 0:
                break
            t = min(left, l.quantity)
            cost += t * l.unit
            top = l.unit
            left -= t
        if need and left == 0:
            out.update(total=cost, avg=price_round(cost / need), max_unit=top, depth_ok=True)
        else:
            out.update(total=None, avg=None, max_unit=top, depth_ok=need == 0,
                       note=(f"only {available} available now" if ls else "not listed now"))
        return out

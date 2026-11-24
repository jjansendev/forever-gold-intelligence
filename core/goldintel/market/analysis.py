"""Per-item market intelligence: current vs historical prices, trends, volatility, supply and
*estimated* demand, deviation, and manipulation / data-quality flags.

Demand is never observed directly (no sales feed). Where a source carries stable auction ids
(Blizzard API), listings that disappear between consecutive snapshots while they still had
LONG/VERY_LONG time left are counted as "removed early" (sold OR cancelled) and reported as an
UPPER-BOUND estimate. Without ids, only net supply change is available (labelled as such).
"""
from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass, field

from ..db.repository import SQLiteRepository
from .history import DAY_MS, HistoryService, epoch_day
from .stats import Listing, snapshot_stats

SPIKE_MIN_DEVIATION = 0.5     # >50% from the 30-day median ...
SPIKE_SIGMA = 3.0             # ... and > 3 daily-volatility units
SHORTAGE_RATIO = 0.3          # units listed now < 30% of the 30-day typical supply
THIN_LISTINGS = 3


@dataclass
class Flag:
    code: str
    severity: str          # info | warn | danger
    detail: str


@dataclass
class ItemAnalysis:
    market_id: str
    item_key: str
    name: str | None
    live: bool
    observed_at: int | None
    source: str | None
    market_value: int | None          # current, floor-weighted, outliers removed
    current_min: int | None
    current_median: int | None
    listings: int | None
    units: int | None
    hist_avg_30d: int | None
    hist_median_30d: int | None
    days_of_history: int
    trends: dict                      # '7d' -> pct change or None
    volatility_30d: float | None
    deviation_from_avg: float | None  # (mv - avg30)/avg30
    supply_units_typical: int | None
    demand: dict                      # estimate + method + caveat
    confidence: float
    flags: list[Flag] = field(default_factory=list)
    history_sources: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        d = self.__dict__.copy()
        d["flags"] = [f.__dict__ for f in self.flags]
        return d


def current_listings(repo: SQLiteRepository, market_id: str, item_key: str, at: int) -> list[Listing]:
    return [Listing(r["unit_buyout"], r["quantity"], r["listing_count"])
            for r in repo.observations(market_id, item_key, at, at + 1) if r["unit_buyout"]]


def estimate_demand(repo: SQLiteRepository, market_id: str, item_key: str, now: int, days: int = 7) -> dict:
    rows = repo.query(
        """SELECT observed_at, auction_ref, quantity, time_left FROM auction_observation
           WHERE market_id=? AND item_key=? AND source='blizzard_api' AND observed_at BETWEEN ? AND ?
           ORDER BY observed_at""", (market_id, item_key, now - days * DAY_MS, now))
    snaps: dict[int, dict[str, tuple[int, str]]] = defaultdict(dict)
    for r in rows:
        snaps[r["observed_at"]][r["auction_ref"]] = (r["quantity"], r["time_left"])
    times = sorted(snaps)
    if len(times) >= 2:
        removed = 0
        for a, b in zip(times, times[1:]):
            gone = set(snaps[a]) - set(snaps[b])
            removed += sum(snaps[a][g][0] for g in gone if snaps[a][g][1] in ("LONG", "VERY_LONG"))
        span_days = (times[-1] - times[0]) / DAY_MS
        if span_days >= 0.04:     # at least ~1 hour of coverage
            return {"units_per_day": round(removed / span_days, 1), "method": "removed_early_upper_bound",
                    "snapshots": len(times), "span_days": round(span_days, 2),
                    "caveat": "listings removed with >=12h left: sold OR cancelled; upper bound on sales"}
    return {"units_per_day": None, "method": "unavailable", "snapshots": len(times), "span_days": 0,
            "caveat": "needs >=2 Blizzard snapshots with auction ids"}


def analyse_item(repo: SQLiteRepository, history: HistoryService, market_id: str, item_key: str,
                 now: int, name: str | None = None) -> ItemAnalysis:
    pv = history.live_price(market_id, item_key, now)
    st = pv.stats
    s = history.summary(market_id, item_key, epoch_day(now))
    trends = {k: (round(s[f"trend_{k}"].pct_change, 4) if s.get(f"trend_{k}") else None)
              for k in ("7d", "14d", "30d", "60d")}
    mv = pv.value
    avg30 = s["avg_30d"]
    dev = (mv - avg30) / avg30 if (mv and avg30) else None
    demand = estimate_demand(repo, market_id, item_key, now)
    a = ItemAnalysis(
        market_id, item_key, name, pv.is_live, pv.observed_at, pv.source, mv,
        st.min_unit if st else None, st.median_unit if st else None, st.listings if st else None,
        st.units if st else None, avg30, s["median_30d"], s["days_of_history"], trends, s["volatility_30d"],
        round(dev, 4) if dev is not None else None, s["avg_units_listed_30d"], demand,
        pv.confidence.score if pv.confidence else 0.0)
    a.history_sources = s.get("history_sources", {})
    a.flags = _flags(a, pv, st)
    if a.history_sources.get("auctionhouse.fyi"):
        a.flags.append(Flag("third_party_history", "info",
                            f"{a.history_sources['auctionhouse.fyi']} day(s) of history from auctionhouse.fyi "
                            "(their daily 'last' price; player-contributed scans)"))
    return a


def _flags(a: ItemAnalysis, pv, st) -> list[Flag]:
    f: list[Flag] = []
    if not a.live:
        f.append(Flag("stale", "warn", "; ".join(pv.notes) or "no current observation"))
    if st and st.outliers_low:
        f.append(Flag("abnormally_low_listing", "info",
                      f"{st.outliers_low} listing(s) far below the market were excluded from the market value"))
    if st and st.outliers_high:
        f.append(Flag("abnormally_high_listing", "info", f"{st.outliers_high} listing(s) far above the market excluded"))
    if st and (st.thin or (a.listings or 0) < THIN_LISTINGS):
        f.append(Flag("thin_market", "warn", f"only {a.units} units in {a.listings} listings"))
    if a.days_of_history < 7:
        f.append(Flag("short_history", "info", f"{a.days_of_history} day(s) of history; trends unreliable"))
    spike = False
    if a.market_value and a.hist_median_30d and a.days_of_history >= 7:
        dev = math.log(a.market_value / a.hist_median_30d)
        sig = a.volatility_30d or 0
        if abs(dev) > math.log(1 + SPIKE_MIN_DEVIATION) and (sig == 0 or abs(dev) > SPIKE_SIGMA * sig):
            spike = True
            f.append(Flag("price_spike" if dev > 0 else "price_crash", "warn",
                          f"current {a.market_value}c vs 30-day median {a.hist_median_30d}c ({math.exp(dev) - 1:+.0%})"))
    shortage = bool(a.units is not None and a.supply_units_typical and a.units < SHORTAGE_RATIO * a.supply_units_typical)
    if shortage:
        f.append(Flag("supply_shortage", "warn", f"{a.units} units listed vs typical {a.supply_units_typical}"))
    if spike and (shortage or any(x.code == "thin_market" for x in f)) and a.deviation_from_avg and a.deviation_from_avg > 0:
        f.append(Flag("possible_manipulation", "danger",
                      "price spike coinciding with thin/short supply (pattern consistent with a market reset)"))
    return f

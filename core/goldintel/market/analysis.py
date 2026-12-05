"""Per-item market intelligence: current vs historical prices, trends, volatility, supply and
*estimated* demand, deviation, and manipulation / data-quality flags.

Demand is never observed directly (no sales feed). Where a source carries stable auction ids
(Blizzard API), listings that disappear between consecutive snapshots while they still had
LONG/VERY_LONG time left are counted as "removed early" (sold OR cancelled) and reported as an
UPPER-BOUND estimate. Without ids, only net supply change is available (labelled as such).
"""
from __future__ import annotations

import json
import math
import time
from collections import defaultdict
from dataclasses import dataclass, field

from ..db.repository import SQLiteRepository
from .history import DAY_MS, HistoryService, epoch_day
from .stats import Listing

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
    # trust model inputs (market/quote.py): the live price before the lone-high substitution (what you
    # would actually pay), whether that substitution happened, the newest observation's value even when
    # it is too old to be current, real snapshots in the last 24 h, and when the newest raw observation
    # behind the median was made (never a future day boundary, GI-002)
    raw_live_value: int | None = None
    lone_high: bool = False
    last_value: int | None = None
    snapshots_24h: int = 0
    median_observed_at: int | None = None
    confidence_parts: dict = field(default_factory=dict)
    current_min_kept: int | None = None   # cheapest listing after outlier removal (GB-060)

    def to_dict(self) -> dict:
        d = self.__dict__.copy()
        d["flags"] = [f.__dict__ for f in self.flags]
        return d


def current_listings(repo: SQLiteRepository, market_id: str, item_key: str, at: int) -> list[Listing]:
    return [Listing(r["unit_buyout"], r["quantity"], r["listing_count"])
            for r in repo.observations(market_id, item_key, at, at + 1) if r["unit_buyout"]]


def listings_at_many(repo: SQLiteRepository, market_id: str, keys: list[str], at: int) -> dict[str, list[Listing]]:
    """current_listings for many items at one snapshot time, in one statement per 500 keys (perf, 2026-12:
    impact calibration made one query per item). Same rows, same exact units, same order (index order)."""
    from ..models import exact_unit
    out: dict[str, list[Listing]] = {k: [] for k in keys}
    cur = repo.conn.cursor()
    cur.row_factory = None
    for i in range(0, len(keys), 500):
        ch = json.dumps(keys[i:i + 500])
        for k, unit, stack, q, n in cur.execute(
                """SELECT item_key, unit_buyout, stack_buyout, quantity, listing_count FROM auction_observation
                   WHERE market_id=? AND observed_at=? AND item_key IN (SELECT value FROM json_each(?))
                   ORDER BY item_key, observed_at, obs_id""", (market_id, at, ch)):
            u = exact_unit(unit, stack, q)
            if u:
                out[k].append(Listing(u, q, n))
    return out


DEPTH_SIZES = (5, 20, 100)


def depth_costs(listings: list[Listing], sizes=DEPTH_SIZES) -> dict:
    """Cost of buying N units from the cheapest listings of the latest full scan (stacks treated as
    divisible, as for commodities; gear stacks are 1). None when fewer than N are listed."""
    ordered = sorted((l for l in listings if l.unit), key=lambda l: l.unit)
    out = {}
    for n in sizes:
        left, cost, top = n, 0, None
        for l in ordered:
            take = min(left, l.quantity)
            cost += take * l.unit
            top = l.unit
            left -= take
            if left == 0:
                break
        out[str(n)] = None if left else {"total": cost, "avg": round(cost / n), "max_unit": top}
    out["available"] = sum(l.quantity for l in ordered)
    return out


def estimate_demand(repo: SQLiteRepository, market_id: str, item_key: str, now: int, days: int = 14) -> dict:
    """Estimated sales per day with an 80% range and a trust label (market/demand.py)."""
    from .demand import estimate
    d = estimate(repo, market_id, item_key, now, days)
    if d:
        return d
    churn = _scan_churn(repo, market_id, item_key, now, min(days, 7))
    if churn:
        return churn
    return {"units_per_day": None, "method": "unavailable", "label": "unknown", "snapshots": 0, "span_days": 0,
            "caveat": "no snapshots of this house up to 12 hours apart yet (Blizzard data or 2+ full addon scans)"}


MAX_SCAN_GAP_MS = 48 * 3_600_000


def _scan_churn(repo: SQLiteRepository, market_id: str, item_key: str, now: int, days: int) -> dict | None:
    """Demand proxy from consecutive FULL scans without auction ids (your addon scans, the neutral
    house): listings present in one scan and gone from the next, matched by (stack size, unit price).
    Gone = sold, cancelled or expired, so this is an upper bound; relisting at a new price also counts.
    Only pairs of complete scans of the whole house taken within 48 hours are used."""
    sql = """SELECT batch_id, observed_at FROM ingest_batch WHERE market_id=? AND complete=1 AND scope='all'
             AND status='ok' AND source NOT IN ('ahfyi','blizzard_api') AND observed_at BETWEEN ? AND ?
             ORDER BY observed_at"""
    from .prefetch import get
    pf = get(repo, market_id, item_key)                 # the same list for every item of the house
    batches = (pf.churn_batches(now, days, sql, (market_id, now - days * DAY_MS, now)) if pf is not None
               else repo.query(sql, (market_id, now - days * DAY_MS, now)))
    if len(batches) < 2:
        return None
    rows = repo.query(
        """SELECT batch_id, quantity, unit_buyout, listing_count FROM auction_observation
           WHERE market_id=? AND item_key=? AND observed_at BETWEEN ? AND ?""",
        (market_id, item_key, batches[0]["observed_at"], batches[-1]["observed_at"]))
    by_batch: dict[int, dict[tuple, int]] = defaultdict(lambda: defaultdict(int))
    for r in rows:
        by_batch[r["batch_id"]][(r["quantity"], r["unit_buyout"])] += r["listing_count"] or 1
    removed, span, pairs = 0, 0, 0
    for a, b in zip(batches, batches[1:]):
        gap = b["observed_at"] - a["observed_at"]
        if gap <= 0 or gap > MAX_SCAN_GAP_MS:
            continue
        before, after = by_batch.get(a["batch_id"], {}), by_batch.get(b["batch_id"], {})
        removed += sum(max(0, n - after.get(k, 0)) * k[0] for k, n in before.items())
        span += gap
        pairs += 1
    if not pairs or span < 0.04 * DAY_MS:
        return None
    upb = round(removed / (span / DAY_MS), 1)
    return {"units_per_day": upb, "method": "scan_churn_upper_bound", "label": "poor",
            "lo80": 0.0, "hi80": upb, "sizing_per_day": round(upb * 0.25, 1),
            "snapshots": pairs + 1, "span_days": round(span / DAY_MS, 2),
            "caveat": "listings gone between your full scans (sold, cancelled, expired or relisted); upper bound"}


# Analyses are shared between pages (Overview, Flipping, Neutral/Faction, briefing, crafting...) until
# the data changes: new batch or rollup (checked at most once a second) or the minute rolls over.
LONE_LISTINGS = 2            # this few listings...
LONE_HIGH_RATIO = 5.0        # ...at this many times the 30-day median don't set the market value
_CACHE: dict = {}
_TOKENS: dict = {}
_CACHE_MAX = 20_000


def data_token(repo: SQLiteRepository) -> tuple:
    db = getattr(repo, "cache_id", None) or f"obj:{id(repo)}"
    t = _TOKENS.get(db)
    mono = time.monotonic()
    if t is None or mono - t[0] > 1.0:
        # auctionhouse.fyi top-ups arrive one item per second during a backfill; counting them here
        # threw away every cached analysis each second. They count once the run's rollup lands.
        r = repo.one("SELECT (SELECT IFNULL(MAX(batch_id),0) FROM ingest_batch WHERE source!='ahfyi') b, "
                     "(SELECT value FROM user_setting WHERE key='rollup_version') v")
        t = (mono, (db, r["b"], r["v"]) if r else (db,))
        _TOKENS[db] = t
    return t[1]


def invalidate() -> None:
    _CACHE.clear()
    _TOKENS.clear()


def analyse_item(repo: SQLiteRepository, history: HistoryService, market_id: str, item_key: str,
                 now: int, name: str | None = None) -> ItemAnalysis:
    key = (data_token(repo), market_id, item_key, name, now // 60_000)
    hit = _CACHE.get(key)
    if hit is not None:
        return hit
    a = _analyse_item(repo, history, market_id, item_key, now, name)
    if len(_CACHE) >= _CACHE_MAX:
        _CACHE.clear()
    _CACHE[key] = a
    return a


def _analyse_item(repo: SQLiteRepository, history: HistoryService, market_id: str, item_key: str,
                  now: int, name: str | None = None) -> ItemAnalysis:
    pv = history.live_price(market_id, item_key, now)
    st = pv.stats
    s = history.summary(market_id, item_key, epoch_day(now))
    trends = {k: (round(s[f"trend_{k}"].pct_change, 4) if s.get(f"trend_{k}") else None)
              for k in ("7d", "14d", "30d", "60d")}
    mv = pv.value
    # One or two listings priced far above the item's usual price aren't a market value (often a
    # buyout set sky-high on an auction meant to be bid on, or a mistake): use the usual price.
    lone_high = None
    usual = s.get("avg_units_listed_30d")
    thin_now = (st and ((st.listings or 0) <= LONE_LISTINGS                  # a couple of listings, or far
                        or (usual and (st.units or 0) < 0.25 * usual)))     # fewer than usual (a partial look)
    if (mv and thin_now and s["median_30d"] and s["days_of_history"] >= 3
            and mv >= LONE_HIGH_RATIO * s["median_30d"]):
        lone_high = mv
        mv = s["median_30d"]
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
    a.current_min_kept = (st.min_kept_unit or st.min_unit) if st else None
    a.raw_live_value = pv.value if pv.is_live else None
    a.lone_high = bool(lone_high)
    a.last_value = pv.last_value
    a.median_observed_at = history.median_observed_at(market_id, item_key, s.get("last_day"), now)
    a.flags = _flags(a, pv, st)
    # One honest confidence (GI-014): snapshot quality (real 24 h sample, depth, age) x history days x
    # demand trust x spread, on the shared trust model's scale (market/quote.py).
    a.snapshots_24h = pv.snapshots_24h
    if pv.observed_at is not None:
        from .quote import score
        from .history import STALE_AFTER_MS, NEWEST_SCAN_MAX_MS
        thin = bool(st.thin if st else True) or any(f.code == "thin_market" for f in a.flags)
        a.confidence, a.confidence_parts = score(
            source=pv.source, snapshots_24h=a.snapshots_24h, thin=thin, age_ms=max(0, now - pv.observed_at),
            window_ms=STALE_AFTER_MS.get(pv.source or "", NEWEST_SCAN_MAX_MS), days=a.days_of_history,
            demand_label=demand.get("label"), volatility=a.volatility_30d,
            basis="live" if a.live else "last_seen", flags=("lone_high",) if lone_high else ())
    if lone_high:
        a.flags.append(Flag("lone_high_listing", "warn",
                            f"only {st.listings} listing(s) seen, at {lone_high}c buyout: {lone_high / s['median_30d']:.0f}x the "
                            f"30-day median ({s['median_30d']}c), so the market value uses the median instead. "
                            "If the in-game price looks lower, that's probably the bid, not the buyout"))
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

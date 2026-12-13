"""Per-item market intelligence: current vs historical prices, trends, volatility, supply and
*estimated* demand, deviation, and manipulation / data-quality flags.

Demand is never observed directly (no sales feed). Where a source carries stable auction ids
(Blizzard API), listings that disappear between consecutive snapshots while they still had
LONG/VERY_LONG time left are counted as "removed early" (sold OR cancelled) and reported as an
UPPER-BOUND estimate. Without ids, only net supply change is available (labelled as such).
"""
from __future__ import annotations

import bisect
import json
import math
import threading
import time
from collections import OrderedDict, defaultdict
from dataclasses import dataclass, field

from ..db.repository import SQLiteRepository
from .history import DAY_MS, HistoryService, epoch_day
from .stats import Listing

SPIKE_MIN_DEVIATION = 0.5     # >50% from the 30-day median ...
SPIKE_SIGMA = 3.0             # ... and > 3 daily-volatility units
SHORTAGE_RATIO = 0.3          # units listed now < 30% of the 30-day typical supply
THIN_LISTINGS = 3


# Book-shape proxies (2026-12). SELLERS ARE NOT IN BLIZZARD'S DATA: nothing here identifies a seller. These read
# only the listed prices and units of the newest snapshot, and are named for what they measure.
MIN_PRICE_POINTS = 3          # fewer distinct prices than this: the "market" is one or two opinions
THIN_COVER_DAYS = 0.5         # units listed cover under half a day of estimated sales: thin relative to its flow
CONCENTRATION_SHARE = 0.6     # this share of the listed units at ONE price point
CONCENTRATION_MIN_UNITS = 5
WALL_SHARE = 0.5              # a price point holding half the listed units or more ...
WALL_MIN_UNITS = 5
WALL_COVER_DAYS = 1.0         # ... that is a day or more of estimated sales (when sales are known)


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
    # book-shape proxies of the newest snapshot (book_proxies): price points, concentration at one price, a
    # single-price wall, thin relative to sales. Empty when the snapshot's listings could not be read.
    book: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        d = self.__dict__.copy()
        d["flags"] = [f.__dict__ for f in self.flags]
        return d


def _scope_rows(repo, market_id: str, item_key: str, at: int):
    """The stored row tuples of the item's observation at `at` from an open prefetch scope, or NOT_COVERED."""
    from .prefetch import NOT_COVERED, get
    pf = get(repo, market_id, item_key)
    return pf.rows_at(item_key, at, at + 1) if pf is not None else NOT_COVERED


def current_listings(repo: SQLiteRepository, market_id: str, item_key: str, at: int) -> list[Listing]:
    from .prefetch import NOT_COVERED
    got = _scope_rows(repo, market_id, item_key, at)
    if got is not NOT_COVERED:                 # (source, observed_at, quantity, unit, listing_count, confidence, batch)
        return [Listing(r[3], r[2], r[4]) for r in got if r[3]]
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


def book_proxies(listings: list[Listing], sales_per_day: float | None = None) -> dict:
    """Shape of one snapshot's order book, from prices and units only (pure). Sellers are not identifiable in
    Blizzard's data, so these are PROXIES and say so:
      price_points               distinct unit prices listed
      price_point_concentration  share of the listed units at the single most-stocked price. A proxy for one
                                 seller controlling the book: one seller posting many auctions at one price, or
                                 several sellers matching each other, look the same
      top_price / top_units      that price point; top_is_floor: it is also the cheapest price
      single_price_wall          the top price point holds WALL_SHARE+ of the units (WALL_MIN_UNITS+), and, when the
                                 sales rate is known, that is WALL_COVER_DAYS+ days of estimated sales: the price
                                 is unlikely to move past it until it clears. wall_cover_days: None = sales unknown
      cover_days                 units listed / estimated sales a day (None when sales are unknown or zero)
      thin_vs_sales              cover_days under THIN_COVER_DAYS: few units relative to what sells
      few_price_points           under MIN_PRICE_POINTS distinct prices
      thin_market                few_price_points or thin_vs_sales (the broader thin test for the trust model)
    Empty dict for no priced listings. sales_per_day: the cautious rate (demand.sizing: the low end of the 80%
    range, after the churn correction); None or 0 = unknown."""
    by: dict = {}
    n_list = 0
    for l in listings:
        if l.unit and l.unit > 0 and l.quantity > 0:
            by[l.unit] = by.get(l.unit, 0) + l.quantity
            n_list += l.listings or 1
    if not by:
        return {}
    units = sum(by.values())
    top_price, top_units = max(by.items(), key=lambda kv: (kv[1], -kv[0]))
    share = top_units / units
    sales = sales_per_day if sales_per_day and sales_per_day > 0 else None
    cover = units / sales if sales else None
    wall_cover = top_units / sales if sales else None
    wall = (len(by) >= 2 and share >= WALL_SHARE and top_units >= WALL_MIN_UNITS
            and (wall_cover is None or wall_cover >= WALL_COVER_DAYS))
    few = len(by) < MIN_PRICE_POINTS
    thin_vs = cover is not None and cover < THIN_COVER_DAYS
    # with only one or two prices "most units at one price" says nothing more than few_price_points does
    return {"units": units, "listings": n_list, "price_points": len(by),
            "price_point_concentration": round(share, 3), "top_price": top_price, "top_units": top_units,
            "top_is_floor": top_price == min(by),
            "concentrated": share >= CONCENTRATION_SHARE and units >= CONCENTRATION_MIN_UNITS and not few,
            "single_price_wall": wall, "wall_cover_days": round(wall_cover, 2) if wall_cover is not None else None,
            "cover_days": round(cover, 2) if cover is not None else None,
            "few_price_points": few, "thin_vs_sales": thin_vs, "thin_market": few or thin_vs,
            "proxy": True, "sales_per_day": sales,
            "note": "from listed prices and units only: sellers are not identifiable in Blizzard's data"}


def book_flags(book: dict) -> list[Flag]:
    """The proxies as flags (codes: few_price_points, thin_vs_sales, price_point_concentration,
    single_price_wall). The existing thin_market flag (listings / units of the snapshot) is unchanged."""
    f: list[Flag] = []
    if not book:
        return f
    if book["few_price_points"]:
        f.append(Flag("few_price_points", "info",
                      f"only {book['price_points']} distinct price(s) listed ({book['units']} units): the market value "
                      "rests on very few asks"))
    if book["thin_vs_sales"]:
        f.append(Flag("thin_vs_sales", "info",
                      f"{book['units']} units listed cover about {book['cover_days']} day(s) of estimated sales "
                      f"({book['sales_per_day']:g}/day at the low end; the estimate includes cancellations): the "
                      "book turns over within hours, so the price can move quickly"))
    if book["single_price_wall"]:
        cover = (f", about {book['wall_cover_days']} day(s) of estimated sales" if book["wall_cover_days"] is not None
                 else " (sales rate unknown)")
        f.append(Flag("single_price_wall", "warn",
                      f"{book['top_units']} of {book['units']} units ({book['price_point_concentration']:.0%}) are listed at "
                      f"one price, {book['top_price']}c{cover}: the price is unlikely to pass it until it clears. "
                      "A proxy: sellers are not in Blizzard's data"))
    elif book["concentrated"]:
        f.append(Flag("price_point_concentration", "info",
                      f"{book['price_point_concentration']:.0%} of the listed units sit at one price ({book['top_price']}c): "
                      "a proxy for one seller controlling the book (sellers are not in Blizzard's data; several "
                      "sellers matching a price look the same)"))
    return f


def estimate_demand(repo: SQLiteRepository, market_id: str, item_key: str, now: int, days: int = 14) -> dict:
    """Estimated sales per day with an 80% range and a trust label (market/demand.py). Every answer, the
    scan-churn upper bound and "unavailable" included, carries the confidence report (demand.annotate):
    trust, range80, basis, coverage_hours and caveats."""
    from .demand import annotate, estimate
    d = estimate(repo, market_id, item_key, now, days)
    if d:
        return d
    churn = _scan_churn(repo, market_id, item_key, now, min(days, 7))
    if churn:
        annotate(churn)
        return churn
    none = {"units_per_day": None, "method": "unavailable", "label": "unknown", "snapshots": 0, "span_days": 0,
            "caveat": "no snapshots of this house up to 12 hours apart yet (Blizzard data or 2+ full addon scans)"}
    annotate(none)
    return none


MAX_SCAN_GAP_MS = 48 * 3_600_000
# Only the newest full scans of the window are compared. Each scan is a whole house of listings, and the addon
# saves one on every logout or reload, so a week can hold well over a hundred: on an 8.4 GB database reading
# them all kept the Trading Desk building for hours and starved every other job of the database (0.26.0).
# 24 consecutive scans are 23 pairs: enough for this poor-label, upper-bound proxy.
CHURN_MAX_SCANS = 24
CHURN_IN_BULK = [True]        # inside a prefetch scope: every item's churn from one read per scan (tests compare both)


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
    batches = batches[-CHURN_MAX_SCANS:]
    if len(batches) < 2:
        return None
    by_batch: dict[int, dict[tuple, int]] | None
    if pf is not None and CHURN_IN_BULK[0]:
        # every key of the scope from one read per scan (prefetch.churn_removed): no statement per item
        bulk = pf.churn_removed(now, days, batches, MAX_SCAN_GAP_MS)
        if bulk is None:                                # read ran past its time budget: no estimate this build
            return None
        removed = bulk.get(item_key, 0)
        by_batch = None
    else:
        rows = repo.query(
            """SELECT batch_id, quantity, unit_buyout, listing_count FROM auction_observation
               WHERE market_id=? AND item_key=? AND observed_at BETWEEN ? AND ?""",
            (market_id, item_key, batches[0]["observed_at"], batches[-1]["observed_at"]))
        by_batch = defaultdict(lambda: defaultdict(int))
        for r in rows:
            by_batch[r["batch_id"]][(r["quantity"], r["unit_buyout"])] += r["listing_count"] or 1
        removed = 0
    span, pairs = 0, 0
    for a, b in zip(batches, batches[1:]):
        gap = b["observed_at"] - a["observed_at"]
        if gap <= 0 or gap > MAX_SCAN_GAP_MS:
            continue
        if by_batch is not None:
            before: dict[tuple, int] = by_batch.get(a["batch_id"], {})
            after: dict[tuple, int] = by_batch.get(b["batch_id"], {})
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


# Analyses are shared between pages (Overview, Flipping, Neutral/Faction, briefing, crafting...). C2: what an
# analysis reads from the database is cached until the data changes (data_token: a new batch other than an
# auctionhouse.fyi top-up, or a rollup; checked at most once a second): the price history summary (per day), the
# newest snapshot's statistics (per snapshot) and when the item was last observed. What depends on the clock (is it
# current, how old, sold out since, confidence) is worked out from that cached part and from the house's import batches
# (every source included), so an answer is the one a fresh analysis at that moment would give; within one minute the
# first call's answer is shared (the old cache's minute key, unchanged), a new minute no longer re-reads the database.
# The token and the house's batches are re-read at most once a second, and whenever the minute of `now` changes (as
# the old cache key's minute did: a page asked at a later minute never sees data older than that minute's). Demand estimates are kept a minute, as before (shared sales and the measured
# share of sales change without a new batch). Least recently used items are evicted past _CACHE_MAX.
LONE_LISTINGS = 2            # this few listings...
LONE_HIGH_RATIO = 5.0        # ...at this many times the 30-day median don't set the market value
_CACHE: "OrderedDict" = OrderedDict()      # (data token, market, item) -> _Entry, least recently used first
_HOUSES: dict = {}                          # (database, market) -> _House
_TOKENS: dict = {}
_CACHE_MAX = 20_000
_LOCK = threading.Lock()


def data_token(repo: SQLiteRepository, now: int | None = None) -> tuple:
    """(database, newest batch other than auctionhouse.fyi, rollup version), re-read at most once a second, and
    whenever the minute of `now` differs from the last read's (as the analysis cache's minute key used to)."""
    db = getattr(repo, "cache_id", None) or f"obj:{id(repo)}"
    t = _TOKENS.get(db)
    mono = time.monotonic()
    minute = None if now is None else now // 60_000
    if t is None or mono - t[0] > 1.0 or (minute is not None and minute != t[2]):
        # auctionhouse.fyi top-ups arrive one item per second during a backfill; counting them here
        # threw away every cached analysis each second. They count once the run's rollup lands.
        r = repo.one("SELECT (SELECT IFNULL(MAX(batch_id),0) FROM ingest_batch WHERE source!='ahfyi') b, "
                     "(SELECT value FROM user_setting WHERE key='rollup_version') v")
        t = (mono, (db, r["b"], r["v"]) if r else (db,), minute if minute is not None else (t[2] if t else None))
        _TOKENS[db] = t
    return t[1]


def _external_key(repo: SQLiteRepository) -> tuple:
    """What third-party sales figures the demand inside an analysis was built with: (own_only, a source on, the
    evidence switch, the last import's stamp); sources/external_read.config is memoised, so no statement per item."""
    try:
        from ..sources.external_read import config, suppressed
        if suppressed():
            return (True,)
        c = config(repo)
        return (False, c["any"], c["demand"], c["stamp"]) if c["any"] else (False,)
    except Exception:  # noqa: BLE001 - a stand-in repo: no figures
        return (False,)


def invalidate() -> None:
    with _LOCK:
        _CACHE.clear()
        _HOUSES.clear()
    _TOKENS.clear()


class _Entry:
    """The cached, clock-free part of one item's analysis."""
    __slots__ = ("latest", "snaps", "summaries", "demand", "last", "book")

    def __init__(self) -> None:
        self.latest: tuple | None = None      # (newest observation at or before t0, t0, the house's batch version)
        self.snaps: dict = {}                 # (observation time, floor fraction) -> snapshot_at's answer
        self.summaries: dict = {}             # day -> HistoryService.summary
        self.demand: dict = {}                # (minute, _external_key) -> estimate_demand
        self.last: tuple | None = None        # (minute, name, house version, analysis, _external_key): calls in the same minute
        self.book: tuple | None = None        # ((observation time, source), its listings): book_proxies' input


class _House:
    """A house's import batches (every source), re-read when a batch arrives or goes, or raw rows were deleted or put
    back (checked at most once a second)."""
    __slots__ = ("version", "checked", "minute", "newest", "complete", "complete_own", "by_kind", "kind_of")

    def __init__(self, version, rows: list, minute: int) -> None:
        self.version, self.checked, self.minute = version, time.monotonic(), minute
        self.newest = max((r[4] for r in rows), default=None)          # newest observed_at of any batch
        self.complete = sorted(r[4] for r in rows if r[3] == 1)
        self.complete_own = sorted(r[4] for r in rows if r[3] == 1 and r[1] != "ahfyi")
        self.kind_of = {r[0]: (r[1], r[2]) for r in rows}             # batch id -> (source, scope)
        kinds: dict = {}
        for _bid, src, scope, complete, at in rows:
            if complete == 1:
                kinds.setdefault((src, scope), []).append(at)
        self.by_kind = {k: sorted(v) for k, v in kinds.items()}


def _house(repo: SQLiteRepository, market_id: str, now: int) -> _House:
    db = getattr(repo, "cache_id", None) or f"obj:{id(repo)}"
    key = (db, market_id)
    h = _HOUSES.get(key)
    minute = now // 60_000
    if h is not None and time.monotonic() - h.checked <= 1.0 and h.minute == minute:
        return h
    # a batch added or deleted, or raw rows deleted / put back (maintenance and archive-restore stamp raw.changed_at)
    r = repo.conn.execute("SELECT MAX(batch_id), COUNT(*), (SELECT value FROM user_setting WHERE key='raw.changed_at') "
                          "FROM ingest_batch WHERE market_id=?", (market_id,)).fetchone()
    version = (r[0], r[1], r[2])
    if h is not None and h.version == version:
        h.checked, h.minute = time.monotonic(), minute
        return h
    rows = repo.conn.execute("SELECT batch_id, source, scope, complete, observed_at FROM ingest_batch WHERE market_id=?",
                             (market_id,)).fetchall()
    h = _House(version, [tuple(x) for x in rows], minute)
    with _LOCK:
        if len(_HOUSES) > 256:
            _HOUSES.clear()
        _HOUSES[key] = h
    return h


def _last_before(times: list, until: int, after: int | None = None):
    """The latest of sorted `times` at or before `until` (and after `after`), or None."""
    i = bisect.bisect_right(times, until)
    if not i:
        return None
    t = times[i - 1]
    return t if after is None or t > after else None


class _CachedSteps:
    """HistoryService.live_price's steps (market/history.py) answered from the cache: same answers, fewer reads."""

    def __init__(self, history: HistoryService, market_id: str, item_key: str, e: _Entry, house: _House) -> None:
        self.h, self.e, self.house = history, e, house
        self.market_id, self.item_key = market_id, item_key

    def latest_at(self, market_id: str, item_key: str, until: int) -> int | None:
        if (market_id, item_key) != (self.market_id, self.item_key):
            return self.h.latest_at(market_id, item_key, until)
        e, house = self.e, self.house
        if e.latest is None or e.latest[2] != house.version:
            # first time, or a batch came or went since (also one dated before t0: a scan imported late)
            t = self.h.latest_at(market_id, item_key, until)
            e.latest = (t, until, house.version)
            return t
        t, t0, _v = e.latest
        # nothing of this house was observed after t0: the newest at or before any later moment is the same
        if until >= t0 and (house.newest is None or house.newest <= t0):
            return t
        if until <= t0 and (t is None or t <= until):
            return t                       # the newest at or before t0 is already at or before `until`
        return self.h.latest_at(market_id, item_key, until)

    def complete_batch_before(self, market_id: str, item_key: str, now: int) -> bool:
        return _last_before(self.house.complete, now) is not None

    def snapshot_at(self, market_id: str, item_key: str, latest: int) -> tuple:
        k = (latest, self.h.floor_fraction)
        got = self.e.snaps.get(k)
        if got is None:
            first: list = []
            got = self.h.snapshot_at(market_id, item_key, latest, first)
            # the batch (source, scope) of the observation's first row, as newer_complete_scan_without_item reads it
            got = (*got, self.house.kind_of.get(first[0]) if first and got[0] == latest else None)
            if len(self.e.snaps) >= 4:
                self.e.snaps.clear()
            self.e.snaps[k] = got
        return got[:4]

    def newest_scan(self, market_id: str, now: int) -> int | None:
        return _last_before(self.house.complete_own, now)

    def gone_at(self, market_id: str, item_key: str, ts: int, now: int) -> int | None:
        """repository.newer_complete_scan_without_item from the cache: the batch the item's observation at `ts`
        came from (its source and scope), then the newest complete batch of that kind in (ts, now]."""
        got = self.e.snaps.get((ts, self.h.floor_fraction))
        if got is None:
            return self.h.gone_at(market_id, item_key, ts, now)
        sc = got[4]
        if not sc or sc[1] == "item-list":
            return None
        return _last_before(self.house.by_kind.get((sc[0], sc[1]), []), now, ts)


def analyse_item(repo: SQLiteRepository, history: HistoryService, market_id: str, item_key: str,
                 now: int, name: str | None = None) -> ItemAnalysis:
    key = (data_token(repo, now), market_id, item_key)
    house = _house(repo, market_id, now)
    with _LOCK:
        e = _CACHE.get(key)
        if e is None:
            e = _CACHE[key] = _Entry()
            while len(_CACHE) > _CACHE_MAX:
                _CACHE.popitem(last=False)           # least recently used first
        else:
            _CACHE.move_to_end(key)
    # within a minute the analysis made at the minute's first call is shared, as the old cache's minute key did
    # (pages that ask for the same items many times stay as quick); a new minute recomputes only the clock part
    minute = now // 60_000
    last = e.last
    xoff = _external_key(repo)           # own_only() (the in-game file) / the sources' state: never mixed
    if last is not None and last[0] == minute and last[1] == name and last[2] == house.version and last[4] == xoff:
        return last[3]
    a = _analyse_item(repo, history, market_id, item_key, now, name, cached=(e, house))
    e.last = (minute, name, house.version, a, xoff)
    return a


def _analyse_item(repo: SQLiteRepository, history: HistoryService, market_id: str, item_key: str,
                  now: int, name: str | None = None, *, cached: tuple | None = None) -> ItemAnalysis:
    """One item's analysis at `now`. `cached` (analyse_item's cache entry and house): the database reads come from
    it (C2); without it everything is read afresh (the reference the cache is tested against)."""
    steps = _CachedSteps(history, market_id, item_key, cached[0], cached[1]) if cached else None
    pv = history.live_price(market_id, item_key, now, steps=steps)
    st = pv.stats
    day = epoch_day(now)
    if cached:
        s = cached[0].summaries.get(day)
        if s is None:
            s = history.summary(market_id, item_key, day)
            if len(cached[0].summaries) >= 2:
                cached[0].summaries.clear()
            cached[0].summaries[day] = s
    else:
        s = history.summary(market_id, item_key, day)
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
    if cached:
        dkey = (now // 60_000, _external_key(repo))     # own_only() (the in-game file) keeps its own estimate
        demand = cached[0].demand.get(dkey)
        if demand is None:
            demand = estimate_demand(repo, market_id, item_key, now)
            if len(cached[0].demand) >= 2:
                cached[0].demand.clear()
            cached[0].demand[dkey] = demand
    else:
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
    a.median_observed_at = history.median_observed_at(market_id, item_key, s.get("last_day"), now, steps=steps)
    a.flags = _flags(a, pv, st)
    if a.live and st is not None and pv.observed_at is not None:
        try:
            a.book = book_proxies(_book_listings(repo, market_id, item_key, pv.observed_at, pv.source,
                                                 cached[0] if cached else None),
                                  # the cautious rate: the low end of the range, after the churn correction
                                  demand.get("sizing_per_day", demand.get("units_per_day"))
                                  if not demand.get("prior_only") else None)
            a.flags.extend(book_flags(a.book))
        except Exception:  # noqa: BLE001 - the proxies are extra detail: never fail an analysis over them
            a.book = {}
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


def _book_listings(repo: SQLiteRepository, market_id: str, item_key: str, at: int, source: str | None,
                   entry: "_Entry | None") -> list[Listing]:
    """The listings of the snapshot the live price came from (that source's rows at that moment), kept on the
    cache entry per snapshot like its statistics."""
    k = (at, source)
    if entry is not None and entry.book is not None and entry.book[0] == k:
        return entry.book[1]
    from .prefetch import NOT_COVERED
    got = _scope_rows(repo, market_id, item_key, at)
    if got is not NOT_COVERED:
        ls = [Listing(r[3], r[2], r[4]) for r in got if r[3] and (source is None or r[0] == source)]
    else:
        ls = [Listing(r["unit_buyout"], r["quantity"], r["listing_count"])
              for r in repo.observations(market_id, item_key, at, at + 1)
              if r["unit_buyout"] and (source is None or r["source"] == source)]
    if entry is not None:
        entry.book = (k, ls)
    return ls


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

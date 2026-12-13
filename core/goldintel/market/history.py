"""Historical market data service: daily rollups (rebuildable from raw observations),
live prices with explicit freshness, trends, volatility and source reconciliation."""
from __future__ import annotations

from collections import defaultdict
from typing import Any
from dataclasses import dataclass, field
from statistics import median

from ..db.repository import SQLiteRepository, now_ms
from ..models import SOURCE_RELIABILITY
from .prefetch import NOT_COVERED, get as _prefetch_get
from .stats import Listing, SnapshotStats, median_value, snapshot_stats, trend, volatility, Trend

DAY_MS = 86_400_000

# How old a snapshot may be and still be called "current", per source.
STALE_AFTER_MS: dict[str, int] = {
    "blizzard_api": 2 * 3_600_000,
    "umbral": 3 * 3_600_000,          # hourly at Umbral; one missed hour is not stale
    "foreverah": 3 * 3_600_000,       # hourly at Forever AH; one missed hour is not stale
    "addon": 6 * 3_600_000,
    "ahfyi": 6 * 3_600_000,
    "csv": 24 * 3_600_000,
    "json": 24 * 3_600_000,
    "manual": 24 * 3_600_000,
}
# A price from the newest scan of a house counts as current up to this age, whatever the source.
NEWEST_SCAN_MAX_MS = 12 * 3_600_000
DISAGREEMENT_TOLERANCE = 0.25   # >25% gap between sources' daily market values -> quality issue
# A 30-day median is only an anchor (resale, "usual price", valuation) when it rests on at least this many
# distinct days inside the same 30-day window (GB-001, decision 1). summary()'s days_of_history counts
# exactly those days, so every "N+ days of history" guard tests the window the median is taken over.
MIN_MEDIAN_DAYS = 5


def epoch_day(ms: int) -> int:
    return ms // DAY_MS


@dataclass(frozen=True)
class Confidence:
    score: float
    source_reliability: float
    sample_factor: float
    thin_factor: float
    age_factor: float

    def explain(self) -> str:
        return (f"{self.score:.2f} = source {self.source_reliability:.2f} × sample {self.sample_factor:.2f}"
                f" × depth {self.thin_factor:.2f} × age {self.age_factor:.2f}")


def confidence(source: str, snapshots: int, thin: bool, age_ms: int, stale_after_ms: int) -> Confidence:
    rel = SOURCE_RELIABILITY.get(source, 0.3)
    sample = min(1.0, 0.5 + 0.125 * snapshots)          # 1 snap .625, 4+ snaps 1.0
    thin_f = 0.5 if thin else 1.0
    age_f = 1.0 if age_ms <= stale_after_ms else max(0.1, stale_after_ms / age_ms)
    return Confidence(round(rel * sample * thin_f * age_f, 3), rel, sample, thin_f, age_f)


@dataclass
class PriceView:
    """A price with its provenance. If stale, `value` is None and `last_value` holds history."""
    market_id: str
    item_key: str
    value: int | None
    stale: bool
    observed_at: int | None
    source: str | None
    last_value: int | None
    stats: SnapshotStats | None
    confidence: Confidence | None
    notes: list[str] = field(default_factory=list)
    snapshots_24h: int = 0          # real snapshots of the item in the 24 h up to observed_at

    @property
    def is_live(self) -> bool:
        return self.value is not None and not self.stale


class HistoryService:
    def __init__(self, repo: SQLiteRepository, floor_fraction: float = 0.15) -> None:
        self.repo, self.floor_fraction = repo, floor_fraction

    # ── snapshots ───────────────────────────────────────────────────────────
    def _snapshots(self, market_id: str, item_key: str, since: int, until: int,
                   first_batch: list | None = None) -> dict[tuple[int, str], list[Listing]]:
        """Listings per (time, source). `first_batch`: gets the batch id of the first row (index order)."""
        snaps: dict[tuple[int, str], list[Listing]] = defaultdict(list)
        pf = _prefetch_get(self.repo, market_id, item_key)
        if pf is not None:
            got = pf.rows_at(item_key, since, until)          # the same rows as stored tuples (no dict per row)
            if got is not NOT_COVERED:
                if first_batch is not None and got:
                    first_batch.append(got[0][6])
                for src, at, qty, unit, n, _conf, _bid in got:
                    if unit is not None:
                        snaps[(at, src)].append(Listing(unit, qty, n))
                return snaps
        rows = self.repo.observations(market_id, item_key, since, until)
        if first_batch is not None and rows:
            first_batch.append(rows[0].get("batch_id"))
        for r in rows:
            if r["unit_buyout"] is None:
                continue  # bid-only auctions don't establish a buyout price
            snaps[(r["observed_at"], r["source"])].append(
                Listing(r["unit_buyout"], r["quantity"], r["listing_count"]))
        return snaps

    def _newest_scan(self, market_id: str, now: int) -> int | None:
        """Time of the newest complete scan of a house (history backfills excluded), memoised a minute."""
        memo = self.__dict__.setdefault("_newest_memo", {})
        k = (market_id, now // 60_000)
        if k not in memo:
            if len(memo) > 200:
                memo.clear()
            r = self.repo.one("""SELECT MAX(observed_at) t FROM ingest_batch WHERE market_id=? AND observed_at<=?
                                 AND complete=1 AND source!='ahfyi'""", (market_id, now))
            memo[k] = r["t"] if r else None
        return memo[k]

    # ── the steps of live_price (market/analysis.py serves them from its cache: C2) ──────────────────
    def latest_at(self, market_id: str, item_key: str, until: int) -> int | None:
        """The item's newest observation at or before `until`."""
        return self.repo.latest_snapshot_time(market_id, item_key, until)

    def complete_batch_before(self, market_id: str, item_key: str, now: int) -> bool:
        """Whether the house has a complete batch at or before `now` (for the "no listings" note)."""
        pf = _prefetch_get(self.repo, market_id, item_key)
        return bool(pf.has_complete_batch(now) if pf is not None else self.repo.latest_batch_time(market_id, now))

    def snapshot_at(self, market_id: str, item_key: str, latest: int, first_batch: list | None = None) -> tuple:
        """(time, source, statistics, snapshots in the 24 h up to it) of the item's observation at `latest`: the
        most reliable source's listings when two sources observed it at the same moment. Reads data only.
        `first_batch` gets the batch of the observation's first row (as newer_complete_scan_without_item reads it)."""
        snaps = self._snapshots(market_id, item_key, latest, latest + 1, first_batch)
        (ts, source), listings = max(snaps.items(), key=lambda kv: SOURCE_RELIABILITY.get(kv[0][1], 0)) \
            if snaps else ((latest, None), [])
        st = snapshot_stats(listings, self.floor_fraction) if listings else None
        # the real number of snapshots of this item in the last 24 h (GI-014: a fixed 1 capped every
        # live price at 0.594, so the strategies needing 0.6 could never fire)
        return ts, source, st, self.snapshots_24h(market_id, item_key, ts)

    def newest_scan(self, market_id: str, now: int) -> int | None:
        return self._newest_scan(market_id, now)

    def gone_at(self, market_id: str, item_key: str, ts: int, now: int) -> int | None:
        """A newer complete scan of the same scope that didn't have the item (it likely sold out)."""
        return self.repo.newer_complete_scan_without_item(market_id, item_key, ts, now)

    def live_price(self, market_id: str, item_key: str, now: int | None = None, *, steps=None) -> PriceView:
        """The item's current price with its provenance. `steps`: an object with the step methods above
        (latest_at, complete_batch_before, snapshot_at, newest_scan, gone_at); default this service's own."""
        now = now if now is not None else now_ms()
        p = steps if steps is not None else self
        latest = p.latest_at(market_id, item_key, now)
        if latest is None:
            batch = p.complete_batch_before(market_id, item_key, now)
            none = ["no observations of this item in this market"]
            if batch:
                none.append("the most recent complete scan of this market had no listings for it")
            return PriceView(market_id, item_key, None, True, None, None, None, None, None, none)
        ts, source, st, n24 = p.snapshot_at(market_id, item_key, latest)
        stale_after = STALE_AFTER_MS.get(source or "", 24 * 3_600_000)
        age = now - ts
        stale = age > stale_after
        notes: list[str] = []
        if stale and age <= NEWEST_SCAN_MAX_MS:
            # Snapshots don't always come hourly (the shared data's GitHub job runs every 4-10 h). If
            # this is from the newest scan we have of this market, it's still the current picture:
            # keep it, with lower confidence (the age factor) and a note.
            newest = p.newest_scan(market_id, now)
            if newest is not None and newest <= ts:
                stale = False
                notes.append(f"from the newest scan of this house, {age / 3_600_000:.1f}h old")
        # If a newer complete scan of the same scope exists and this item was absent, it likely sold out.
        gone_at = p.gone_at(market_id, item_key, ts, now)
        if gone_at:
            stale = True
            notes.append("item absent from a newer complete scan (possibly sold out)")
        if stale:
            notes.append(f"latest observation is {age / 3_600_000:.1f}h old; not shown as current")
        if st:
            notes.extend(st.reasons)
        mv = st.market_value if st else None
        conf = confidence(source or "", n24, st.thin if st else True, age, stale_after)
        return PriceView(market_id, item_key, None if stale else mv, stale, ts, source, mv, st, conf, notes, n24)

    def snapshots_24h(self, market_id: str, item_key: str, until: int) -> int:
        """How many distinct snapshots of this item were taken in the 24 h up to `until` (at least 1)."""
        pf = _prefetch_get(self.repo, market_id, item_key)
        if pf is not None:
            n = pf.snapshots_24h(item_key, until)
            if n is not NOT_COVERED:
                return n
        r = self.repo.one("SELECT COUNT(DISTINCT observed_at) n FROM auction_observation WHERE market_id=? "
                          "AND item_key=? AND observed_at>? AND observed_at<=?",
                          (market_id, item_key, until - DAY_MS, until))
        return max(1, (r["n"] if r else 0) or 0)

    def median_observed_at(self, market_id: str, item_key: str, last_day: int | None, now: int, *,
                           steps=None) -> int | None:
        """When the newest RAW observation behind a median taken up to `last_day` was made (GI-002).
        Never a day boundary and never later than `now`: a median used to be stamped at the end of its
        last UTC day, which is in the future for today's row ("just now", "data -53 min ago").
        A day row without raw observations here (the data repo's daily rows, auctionhouse.fyi days,
        pruned raw data) is dated at the START of its day: the oldest it can honestly be said to be."""
        if last_day is None:
            return None
        lo, hi = last_day * DAY_MS, min(now, (last_day + 1) * DAY_MS - 1)
        if hi < lo:
            return None
        pf = _prefetch_get(self.repo, market_id, item_key)
        if pf is not None:                    # the newest observation in [lo, hi] from the scope's times (no query)
            got = pf.latest_between(item_key, lo, hi)
            if got is not NOT_COVERED:
                return got if got is not None else lo
        t = (steps if steps is not None else self).latest_at(market_id, item_key, hi)
        if t is not None and t >= lo:
            return t
        return lo

    # ── daily rollups ───────────────────────────────────────────────────────
    def rollup_day(self, market_id: str, item_key: str, day: int) -> dict | None:
        """Compute (and persist) the daily aggregate for one item/market/day from raw rows."""
        snaps = self._snapshots(market_id, item_key, day * DAY_MS, (day + 1) * DAY_MS)
        if not snaps:
            return None
        per_snap = {k: snapshot_stats(v, self.floor_fraction) for k, v in snaps.items()}
        valid = {k: s for k, s in per_snap.items() if s.market_value is not None}
        if not valid:
            return None
        by_source: dict[str, list[int]] = defaultdict(list)
        for (_, src), s in valid.items():
            by_source[src].append(s.market_value)  # type: ignore[arg-type]
        src_meds = {src: median(v) for src, v in by_source.items()}
        if len(src_meds) > 1:
            lo, hi = min(src_meds.values()), max(src_meds.values())
            if lo > 0 and (hi - lo) / lo > DISAGREEMENT_TOLERANCE:
                self.repo.add_quality_issue(
                    "source_disagreement",
                    "; ".join(f"{s}={int(v)}" for s, v in sorted(src_meds.items())),
                    market_id, item_key, day)
        stats = list(valid.values())
        best_source = max(by_source, key=lambda s: SOURCE_RELIABILITY.get(s, 0))
        thin = median([1 if s.thin else 0 for s in stats]) >= 0.5
        conf = confidence(best_source, len(stats), thin, 0, 1)
        row = {
            "market_id": market_id, "item_key": item_key, "day": day,
            "min_unit": min(s.min_unit for s in stats),
            "p10_unit": median_value(s.p10_unit for s in stats),
            "median_unit": median_value(s.median_unit for s in stats),
            "mean_unit": median_value(s.mean_unit for s in stats),
            "max_unit": max(s.max_unit for s in stats),
            "market_value": median_value(s.market_value for s in stats),
            "units_listed": round(sum(s.units for s in stats) / len(stats)),
            "listings": round(sum(s.listings for s in stats) / len(stats)),
            "snapshots": len(stats),
            "outliers_removed": sum(s.outliers_low + s.outliers_high for s in stats),
            "sources": ",".join(sorted(by_source)),
            "confidence": conf.score,
            "computed_at": now_ms(),
        }
        prev = self.repo.one("SELECT * FROM price_daily WHERE market_id=? AND item_key=? AND day=?",
                             (market_id, item_key, day))
        if prev and (prev["snapshots"] or 0) > row["snapshots"]:
            # Never replace a day with one built from fewer snapshots (GI-056): its raw rows were pruned
            # (retention: maintenance.py), or the data repo's full-day row (sources/hub.py) covers more of
            # the day's Blizzard snapshots than this computer has. A re-roll or a late import for an old
            # day can only add to it, never degrade it.
            return dict(prev)
        self.repo.save_price_daily(row)
        return row

    # ── history views ───────────────────────────────────────────────────────
    def summary(self, market_id: str, item_key: str, today: int) -> dict:
        """Historical stats used by crafting/flipping engines. Every field may be None."""
        pf = _prefetch_get(self.repo, market_id, item_key)     # a loop over many items (market/prefetch.py)
        hist_t: Any = pf.price_daily(item_key, today - 60, today) if pf is not None else NOT_COVERED
        if hist_t is NOT_COVERED:
            hist_t = [(r["day"], r["market_value"], r["units_listed"])
                      for r in self.repo.price_daily(market_id, item_key, today - 60, today)]
        hist = [{"day": d, "market_value": mv, "units_listed": u} for d, mv, u in hist_t]
        own = {r["day"]: r["market_value"] for r in hist if r["market_value"]}
        # Third-party daily history fills only days we have no own data for. auctionhouse.fyi's
        # `last` field is used (their docs don't define low/last; stated as an assumption).
        ext_t: Any = pf.external_daily(item_key, today - 60, today) if pf is not None else NOT_COVERED
        if ext_t is NOT_COVERED:
            ext_t = [(r["day"], r["last"]) for r in self.repo.query(
                "SELECT day, last FROM external_daily WHERE source IN ('ahfyi','umbral') AND market_id=? AND item_key=? "
                "AND day BETWEEN ? AND ? AND last IS NOT NULL ORDER BY source", (market_id, item_key, today - 60, today))]
        ext = {d: last for d, last in ext_t if d not in own}
        merged = {**ext, **own}
        series = sorted(merged.items())

        def window(n: int) -> list[tuple[int, float]]:
            return [(d, v) for d, v in series if d > today - n]

        def tr(n: int) -> Trend | None:
            return trend(window(n), n)

        vals30 = [v for _, v in window(30)]
        return {
            # the days the 30-day median and volatility rest on (GB-001): not the 60-day count
            "days_of_history": len(vals30),
            "days_60d": len(series),
            "avg_30d": round(sum(vals30) / len(vals30)) if vals30 else None,
            "median_30d": median_value(vals30) if vals30 else None,
            "trend_7d": tr(7), "trend_14d": tr(14), "trend_30d": tr(30),
            "trend_60d": tr(60) if len(series) >= 30 else None,
            "volatility_30d": volatility(vals30),
            "avg_units_listed_30d": round(median(r["units_listed"] for r in hist if r["day"] > today - 30))
            if any(r["day"] > today - 30 for r in hist) else None,
            "first_day": series[0][0] if series else None,
            "last_day": series[-1][0] if series else None,
            "history_sources": {"own": len(own), "auctionhouse.fyi": len(ext)},
        }

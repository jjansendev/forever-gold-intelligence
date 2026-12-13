"""Per-house bulk reads for the loops that analyse many items (GB-048, GB-050).

Crafting, Flipping, Neutral ⇄ Faction, Overview, Briefing and the signal pages analyse hundreds to
thousands of items of a house one by one (market/analysis.analyse_item and the crafting checks), each with
about ten small queries: the newest snapshot time, its listings, the 24 h snapshot count, the batch that
held it and a newer scan without it, 60 days of daily prices and of auctionhouse.fyi days, 14 days of demand
rows, the measured share, item rows... (98k statements for one in-game data file build).

`with scope(repo, market_id, keys, now):` reads all of that for `keys` in a few set queries the first time a
kind is asked for, and the per-item functions answer from it: the same rows, in the same order, as their own
queries would give. Anything else (another house, another key, another time window) goes to the database
as before. Inside a scope the read is one snapshot of the data at its start, as if the loop had run in an
instant; a scope never writes and never outlives the loop that opened it.
"""
from __future__ import annotations

import contextlib
import sqlite3
import threading
import time
from array import array
from bisect import bisect_right

from ..models import exact_unit

DAY_MS = 86_400_000
ENABLED = [True]                  # tests compare every result with and without it
CHUNK = 500                       # keys per statement (999 bound variables on older SQLite builds)
# the shape of a row repo.observations returns (models.exact_row: stack_buyout read for the exact unit, then dropped)
_OUT_COLS = ("source", "observed_at", "quantity", "unit_buyout", "listing_count", "confidence", "batch_id")
_BATCH = _OUT_COLS.index("batch_id")
PAIR_CHUNK = 400                  # (key, time) pairs per statement
HISTORY_DAYS = 60                 # HistoryService.summary's window
DEMAND_DAYS = 14                  # demand.estimate's default window
# Observation times are read per key from the start of yesterday (UTC) on: that answers the newest observation at or
# before any moment since then (history.median_observed_at asks for the end of the median's last day, which is
# yesterday or today), and the 24 h snapshot count of an item seen today, without a statement per item.
TIMES_FROM_DAYS = 1
# The longest single bulk statement of a scope (execute + full fetch), in ms: no read transaction a scope opens may
# pin the WAL for long (docs/audits/PERFORMANCE_FINDINGS.md §7). Kept per process for tools/bench_api.py.
READ_MAX_MS = [0.0]


def get(repo, market_id: str, item_key: str | None = None):
    """The open scope of this house that covers `item_key` (any key when None), or None."""
    scopes = getattr(repo, "__dict__", {}).get("_prefetch")
    if not scopes:
        return None
    pf = scopes.get(market_id)
    if pf is None or (item_key is not None and item_key not in pf.want):
        return None
    return pf


@contextlib.contextmanager
def scope(repo, market_id: str, keys, now: int):
    """Prefetch for `keys` of `market_id` while the block runs (nested scopes of the same house keep the
    outer one; other houses get their own)."""
    if not ENABLED[0] or not hasattr(repo, "conn") or not market_id:
        yield None
        return
    scopes = repo.__dict__.setdefault("_prefetch", {})
    if market_id in scopes:
        scopes[market_id].add(keys)
        repo.__dict__.setdefault("_items_want", set()).update(_item_ids(scopes[market_id].keys))
        yield scopes[market_id]
        return
    pf = HousePrefetch(repo, market_id, keys, now)
    scopes[market_id] = pf
    items_outer = repo.__dict__.get("_items_memo")
    if items_outer is None:
        repo.__dict__["_items_memo"] = {}
        repo.__dict__["_items_want"] = set()
    repo.__dict__["_items_want"].update(_item_ids(pf.keys))
    try:
        yield pf
    finally:
        scopes.pop(market_id, None)
        if items_outer is None and not scopes:
            repo.__dict__.pop("_items_memo", None)
            repo.__dict__.pop("_items_want", None)


def _item_ids(keys) -> set[int]:
    out = set()
    for k in keys:
        head = str(k).split("|")[0].split(":")[0]
        if head.isdigit():
            out.add(int(head))
    return out


class HousePrefetch:
    def __init__(self, repo, market_id: str, keys, now: int) -> None:
        self.repo, self.market_id, self.now = repo, market_id, int(now)
        self.today = self.now // DAY_MS
        self.keys: list[str] = []
        self.want: set[str] = set()
        self._loaded: dict[str, set] = {}          # kind -> keys already read
        self._latest: dict[str, int | None] = {}   # newest observation <= now
        self._newest: dict[str, int | None] = {}   # newest observation, however far ahead
        self._rows: dict[str, list[tuple]] = {}    # the listings of the newest observation (_OUT_COLS)
        self._n24: dict[str, int] = {}
        self._daily: dict[str, list[tuple]] = {}
        self._ext: dict[str, list[tuple]] = {}
        self._demand: dict[str, list[dict]] = {}
        self._share: dict | None = None
        self._batches: list | None = None
        self._batch_by_id: dict | None = None
        self._churn_batches: dict = {}
        self._churn: dict = {}                     # (now, days) -> {key: units removed} (analysis._scan_churn)
        self._churn_deadline = float("inf")       # set by churn_removed (CHURN_BUDGET_S)
        self.times_from = (self.today - TIMES_FROM_DAYS) * DAY_MS
        self._times: dict[str, array] = {}         # distinct observation times >= times_from, ascending
        self.add(keys)

    def add(self, keys) -> None:
        for k in keys:
            k = str(k)
            if k not in self.want:
                self.want.add(k)
                self.keys.append(k)

    # ── loading ──────────────────────────────────────────────────────────────────────────────────
    def _todo(self, kind: str, key: str) -> list[str]:
        """The keys `kind` still has to read, when `key` is one of them (all of them at once)."""
        done = self._loaded.setdefault(kind, set())
        if key in done:
            return []
        todo = [k for k in self.keys if k not in done]
        done.update(todo)
        return todo

    def _chunks(self, keys: list[str]):
        for i in range(0, len(keys), CHUNK):
            yield keys[i:i + CHUNK]

    def _timed(self, cur, sql: str, params) -> list:
        """One bulk statement, fetched whole (its read transaction ends here), timed for READ_MAX_MS."""
        t = time.perf_counter()
        rows = cur.execute(sql, params).fetchall()
        ms = (time.perf_counter() - t) * 1000
        if ms > READ_MAX_MS[0]:
            READ_MAX_MS[0] = ms
        return rows

    def _load_latest(self, todo: list[str]) -> None:
        c, m = self.repo.conn, self.market_id
        cur = c.cursor()
        cur.row_factory = None
        times = self._times
        # every distinct observation time since times_from, per key, in index order (covering index
        # ix_obs_item_time): the newest observation at or before any moment since then, without a statement per item
        for ch in self._chunks(todo):
            for k, t in self._timed(
                    cur, f"SELECT item_key, observed_at FROM auction_observation WHERE market_id=? AND item_key IN "
                         f"({','.join('?' * len(ch))}) AND observed_at>=? GROUP BY item_key, observed_at "
                         f"ORDER BY item_key, observed_at", (m, *ch, self.times_from)):
                a = times.get(k)
                if a is None:
                    a = times[k] = array("q")
                a.append(t)
        rest = []
        for k in todo:
            a = times.get(k)
            i = bisect_right(a, self.now) if a is not None else 0
            if a is not None and i:
                self._latest[k], self._newest[k] = a[i - 1], a[-1]
            else:
                rest.append(k)                 # nothing since times_from at or before now: ask the index
        for ch in self._chunks(rest):
            # one index probe per key, as latest_snapshot_time does (a GROUP BY would read every row)
            for k, t, newest in self._timed(
                    cur, f"SELECT v.column1, (SELECT MAX(o.observed_at) FROM auction_observation o WHERE o.market_id=? "
                    f"AND o.item_key=v.column1 AND o.observed_at<=?), (SELECT MAX(o.observed_at) FROM "
                    f"auction_observation o WHERE o.market_id=? AND o.item_key=v.column1) "
                    f"FROM (VALUES {','.join('(?)' for _ in ch)}) v", (m, self.now, m, *ch)):
                self._latest[k], self._newest[k] = t, newest

    def _times_upto(self, key: str, until: int):
        """MAX(observed_at) <= until from the times read since times_from: the time, or None when the key has
        nothing in [times_from, until] (it may have older observations: not answered here)."""
        a = self._times.get(key)
        if a is None:
            return None
        i = bisect_right(a, until)
        return a[i - 1] if i else None

    def _ensure_latest(self, key: str) -> None:
        todo = self._todo("latest", key)
        if todo:
            self._load_latest(todo)

    def _load_rows(self, todo: list[str]) -> None:
        pairs: list[tuple[str, int]] = [(k, t) for k in todo if (t := self._latest.get(k)) is not None]
        c, m = self.repo.conn, self.market_id
        for i in range(0, len(pairs), PAIR_CHUNK):
            ch = pairs[i:i + PAIR_CHUNK]
            vals = ",".join("(?,?)" for _ in ch)
            flat = [x for p in ch for x in p]
            # the newest observation's rows in the index's order (latest_snapshot_time's row, then obs_id);
            # CROSS JOIN keeps the pairs as the outer loop (else SQLite may scan the whole house: 14 s)
            cur = c.cursor()
            cur.row_factory = None                     # plain tuples: ~2x faster than sqlite3.Row -> dict (perf)
            rows = self._rows
            for k, src, at, qty, unit, stack, n, conf, bid in self._timed(
                    cur, f"""SELECT o.item_key, o.source, o.observed_at, o.quantity, o.unit_buyout, o.stack_buyout,
                               o.listing_count, o.confidence, o.batch_id FROM (VALUES {vals}) v
                        CROSS JOIN auction_observation o ON o.market_id=? AND o.item_key=v.column1 AND o.observed_at=v.column2
                        ORDER BY o.item_key, o.obs_id""", (*flat, m)):
                # kept as tuples of _OUT_COLS (perf, 2026-12: a dict per row here and another per answer cost ~1 s
                # on a real house); unit_buyout is the exact unit of a stack total (GI-065, models.exact_row)
                got = rows.get(k)
                if got is None:
                    got = rows[k] = []
                got.append((src, at, qty, exact_unit(unit, stack, qty), n, conf, bid))
        # the 24 h snapshot count: from the times read since times_from when (t - 24 h, t] lies inside them (an item
        # seen today), else one correlated count per key as before
        far = []
        for k, t in pairs:
            if t - DAY_MS + 1 >= self.times_from:
                a = self._times.get(k)
                n = (bisect_right(a, t) - bisect_right(a, t - DAY_MS)) if a is not None else 0
                self._n24[k] = max(1, n)
            else:
                far.append((k, t))
        cur = c.cursor()
        cur.row_factory = None
        for i in range(0, len(far), PAIR_CHUNK):
            ch = far[i:i + PAIR_CHUNK]
            vals = ",".join("(?,?)" for _ in ch)
            flat = [x for p in ch for x in p]
            for k, n in self._timed(
                    cur, f"""SELECT v.column1, (SELECT COUNT(DISTINCT o.observed_at) FROM auction_observation o
                        WHERE o.market_id=? AND o.item_key=v.column1 AND o.observed_at>v.column2-? AND o.observed_at<=v.column2)
                        FROM (VALUES {vals}) v""", (m, DAY_MS, *flat)):
                self._n24[k] = max(1, n or 0)

    def _ensure_rows(self, key: str) -> None:
        self._ensure_latest(key)
        todo = self._todo("rows", key)
        if todo:
            self._load_rows(todo)

    # ── answers (None: not covered, ask the database) ────────────────────────────────────────────
    def latest_snapshot_time(self, key: str, until: int):
        """MAX(observed_at) <= until, or the sentinel NotCovered."""
        self._ensure_latest(key)
        t, newest = self._latest.get(key), self._newest.get(key)
        if until == self.now or (until > self.now and t == newest):
            return t                       # nothing of this item after `now`: the same for any later `until`
        if until < self.now and (t is None or t <= until):
            return t                       # the newest <= now is already <= until (or there is none at all)
        if until >= self.times_from:
            got = self._times_upto(key, until)
            if got is not None:
                return got                 # every observation since times_from was read: the newest <= until
        return NOT_COVERED

    def latest_between(self, key: str, lo: int, hi: int):
        """The newest observation in [lo, hi], None when there is none, or NOT_COVERED when lo is before the
        times read (history.median_observed_at: the newest raw observation behind a median's last day)."""
        self._ensure_latest(key)
        if lo >= self.times_from:
            got = self._times_upto(key, hi)
            return got if got is not None and got >= lo else None
        if hi <= self.now:
            # an older window (a median whose last day is before yesterday): the newest observation <= now decides
            # when it is before lo (nothing in the window) or inside it; else the times since times_from do
            t = self._latest.get(key)
            if t is None or t < lo:
                return None
            if t <= hi:
                return t
            if hi >= self.times_from:
                got = self._times_upto(key, hi)
                if got is not None:
                    return got                 # >= times_from > lo
        return NOT_COVERED

    def rows_at(self, key: str, since: int, until: int):
        """observations_at's rows as the stored tuples (_OUT_COLS, exact units), not copied: for callers that only
        read them (history._snapshots, analysis._book_listings / current_listings). NOT_COVERED as observations_at."""
        self._ensure_rows(key)
        t = self._latest.get(key)
        if t is None or since != t or until != t + 1:
            return NOT_COVERED
        return self._rows.get(key, ())

    def observations_at(self, key: str, since: int, until: int):
        """The rows of the newest observation (observations(since=t, until=t+1)), or NOT_COVERED."""
        self._ensure_rows(key)
        t = self._latest.get(key)
        if t is None or since != t or until != t + 1:
            return NOT_COVERED
        return [dict(zip(_OUT_COLS, r)) for r in self._rows.get(key, ())]

    def snapshots_24h(self, key: str, until: int):
        self._ensure_rows(key)
        t = self._latest.get(key)
        if t is None or until != t:
            return NOT_COVERED
        return self._n24.get(key, 1)

    def _load_batches(self) -> None:
        if self._batches is None:
            self._batches = [tuple(r) for r in self.repo.conn.execute(
                "SELECT batch_id, source, scope, complete, observed_at FROM ingest_batch WHERE market_id=?",
                (self.market_id,))]
            self._batch_by_id = {b[0]: b for b in self._batches}

    def has_complete_batch(self, until: int) -> bool:
        """Whether the house has a complete batch at or before `until` (live_price's note)."""
        self._load_batches()
        assert self._batches is not None
        return any(complete == 1 and at <= until for _b, _s, _sc, complete, at in self._batches)

    def newer_complete_scan_without_item(self, key: str, last_seen: int, until: int):
        self._ensure_rows(key)
        t = self._latest.get(key)
        if t is None or last_seen != t:
            return NOT_COVERED
        self._load_batches()
        assert self._batch_by_id is not None and self._batches is not None
        first = None
        for r in self._rows.get(key, []):            # the first of its rows whose batch is on record
            b = self._batch_by_id.get(r[_BATCH])
            if b is None:
                return NOT_COVERED                   # a batch of another house: let the database answer
            first = b
            break
        if first is None or first[2] == "item-list":
            return None
        best = None
        for _bid, src, sc, complete, at in self._batches:
            if src == first[1] and sc == first[2] and complete == 1 and last_seen < at <= until:
                if best is None or at > best:
                    best = at
        return best

    def price_daily(self, key: str, day_from: int, day_to: int):
        """[(day, market_value, units_listed)] for summary()'s window, or NOT_COVERED."""
        if (day_from, day_to) != (self.today - HISTORY_DAYS, self.today):
            return NOT_COVERED
        self._ensure_daily(key)
        return self._daily.get(key, [])

    def _ensure_daily(self, key: str) -> None:
        todo = self._todo("daily", key)
        day_from, day_to = self.today - HISTORY_DAYS, self.today
        for ch in self._chunks(todo):
            for r in self._timed(
                    self.repo.conn, f"SELECT item_key, day, market_value, units_listed FROM price_daily WHERE market_id=? AND item_key IN "
                    f"({','.join('?' * len(ch))}) AND day BETWEEN ? AND ? ORDER BY item_key, day",
                    (self.market_id, *ch, day_from, day_to)):
                self._daily.setdefault(r[0], []).append((r[1], r[2], r[3]))

    def daily_priced(self, key: str, day_from: int, day_to: int):
        """[(day, market_value, units_listed)] with market_value > 0 for day_from..day_to, by day (the per-item
        queries of market/watch.item_slow_decline and item_break), or NOT_COVERED outside the 60 days read."""
        if day_from < self.today - HISTORY_DAYS or day_to > self.today:
            return NOT_COVERED
        self._ensure_daily(key)
        return [r for r in self._daily.get(key, ()) if day_from <= r[0] <= day_to and r[1] is not None and r[1] > 0]

    def external_daily(self, key: str, day_from: int, day_to: int):
        """[(day, last)] of auctionhouse.fyi for summary()'s window, or NOT_COVERED."""
        if (day_from, day_to) != (self.today - HISTORY_DAYS, self.today):
            return NOT_COVERED
        todo = self._todo("ext", key)
        for ch in self._chunks(todo):
            for r in self._timed(
                    self.repo.conn, f"SELECT item_key, day, last FROM external_daily WHERE source IN ('ahfyi','umbral') AND market_id=? AND item_key IN "
                    f"({','.join('?' * len(ch))}) AND day BETWEEN ? AND ? AND last IS NOT NULL ORDER BY source",
                    (self.market_id, *ch, day_from, day_to)):
                self._ext.setdefault(r[0], []).append((r[1], r[2]))
        return self._ext.get(key, [])

    def demand_daily(self, key: str, day_from: int, day_to: int, fields: str, copy: bool = True):
        """demand2_daily rows of demand.daily (dicts, the same order), or NOT_COVERED. copy=False hands out the
        stored dicts themselves, for a caller that only reads them (demand.daily: _best_per_day makes new rows)."""
        if (day_from, day_to) != (self.today - DEMAND_DAYS, self.today):
            return NOT_COVERED
        todo = self._todo("demand", key)
        for ch in self._chunks(todo):
            for r in self._timed(
                    self.repo.conn, f"SELECT item_key, day, source, {fields} FROM demand2_daily WHERE market_id=? AND item_key IN "
                    f"({','.join('?' * len(ch))}) AND day BETWEEN ? AND ? ORDER BY item_key, day, source",
                    (self.market_id, *ch, day_from, day_to)):
                d = dict(r)
                self._demand.setdefault(d.pop("item_key"), []).append(d)
        rows = self._demand.get(key, [])
        return [dict(r) for r in rows] if copy else rows

    def share_row(self, key: str):
        """{key: demand_share row} or {} (calibration.share_rows for one key)."""
        if self._share is None:
            self._share = {r["item_key"]: dict(r) for r in self.repo.conn.execute(
                "SELECT * FROM demand_share WHERE market_id=?", (self.market_id,))}
        r = self._share.get(key)
        return {key: dict(r)} if r else {}

    def churn_batches(self, now: int, days: int, sql: str, params: tuple):
        """analysis._scan_churn's list of full scans (the same for every item of the house)."""
        k = (now, days)
        if k not in self._churn_batches:
            self._churn_batches[k] = self.repo.query(sql, params)
        return [dict(b) for b in self._churn_batches[k]]

    def churn_removed(self, now: int, days: int, batches: list[dict], max_gap_ms: int) -> dict | None:
        """analysis._scan_churn's units removed between consecutive full scans, for every key of the scope at once:
        {key: units}. Read batch by batch through the batch index (ux_obs_batch_ref), one statement per scan, with
        only two scans' (quantity, unit price) counts in memory at a time; the same rows the per-item query reads
        (the item's rows observed between the first and the last scan, of those scans), the same integer sums."""
        k = (now, days)
        if k in self._churn:
            return self._churn[k]
        # A time budget for the whole read (CHURN_BUDGET_S): on a big database with a busy disk these reads ran for
        # hours and starved every other job (0.26.0). Past the budget the statement is interrupted and the proxy is
        # unavailable for this build (None: no estimate, never zero) rather than late.
        # (a timer and conn.interrupt(), not a progress handler: the warmer keeps its own handler on this connection)
        conn = self.repo.conn
        done = threading.Event()
        def stop() -> None:
            if not done.is_set():
                conn.interrupt()
        self._churn_deadline = time.monotonic() + CHURN_BUDGET_S[0]   # between statements (interrupt() needs one)
        timer = threading.Timer(CHURN_BUDGET_S[0], stop)
        timer.daemon = True
        timer.start()
        try:
            removed: dict | None = self._churn_read(batches, max_gap_ms)
        except sqlite3.OperationalError as e:
            if "interrupt" not in str(e).lower():
                raise
            CHURN_GAVE_UP[0] += 1
            removed = None
        finally:
            done.set()
            timer.cancel()
        self._churn[k] = removed
        return removed

    def _churn_read(self, batches: list[dict], max_gap_ms: int) -> dict:
        lo, hi = batches[0]["observed_at"], batches[-1]["observed_at"]
        want = self.want
        cur = self.repo.conn.cursor()
        cur.row_factory = None
        removed: dict[str, int] = {}
        prev: dict | None = None
        prev_at = None
        for b in batches:
            if time.monotonic() > self._churn_deadline:
                raise sqlite3.OperationalError("interrupted: scan-churn time budget")
            agg: dict[str, dict] = {}
            for key, q, unit, n in self._timed(
                    # the unary + keeps market_id / observed_at out of index choice: one scan's rows through the batch
                    # index (ux_obs_batch_ref), never the house's whole time range through ix_obs_item_time (0.26.0: on
                    # an 8.4 GB database the planner chose the latter and the Desk build ran for hours)
                    cur, "SELECT item_key, quantity, unit_buyout, listing_count FROM auction_observation "
                         "WHERE batch_id=? AND +market_id=? AND +observed_at BETWEEN ? AND ?",
                    (b["batch_id"], self.market_id, lo, hi)):
                if key in want:
                    d = agg.get(key)
                    if d is None:
                        d = agg[key] = {}
                    pk = (q, unit)
                    d[pk] = d.get(pk, 0) + (n or 1)
            if prev is not None:
                gap = b["observed_at"] - prev_at
                if 0 < gap <= max_gap_ms:
                    for key, before in prev.items():
                        after = agg.get(key, {})
                        removed[key] = removed.get(key, 0) + sum(max(0, n - after.get(pk, 0)) * pk[0]
                                                                 for pk, n in before.items())
            prev, prev_at = agg, b["observed_at"]
        return removed


CHURN_BUDGET_S = [20.0]       # seconds for one house's scan-churn read (tests change it)
CHURN_GAVE_UP = [0]           # times the budget ran out (diagnostics)


class _NotCovered:
    def __repr__(self) -> str:
        return "NOT_COVERED"


NOT_COVERED = _NotCovered()


def items_memo(repo):
    """The item-row memo of an open scope (repo.items), or None."""
    return getattr(repo, "__dict__", {}).get("_items_memo")

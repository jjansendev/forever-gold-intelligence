"""Hour of day: when in the day an item is cheapest to buy and dearest to sell, in your local time.

Raw Blizzard snapshots are kept only a few days (maintenance.py), so every complete Blizzard snapshot
is folded once, at import, into price_hourly: per house, UTC day and item, 24 hourly slots of
  market value (stats.snapshot_stats: the cheapest 15% of units, outliers removed),
  units listed, and how many snapshots went into the slot.
Only items with real depth in that snapshot (5+ units over 3+ listings) get a slot: one-off gear
would fill the table with rows nobody can read a pattern from. One row per item and day (24 slots
packed into small blobs) keeps it around a tenth of the size of an hourly row per item.

Sales by hour: when demand.record_pair pairs two snapshots at most 2 h apart, the pair's estimated
sales (market/lifecycle.py) are spread over the hours between them, with the minutes covered, into
the same rows (only items that have one that day). demand2_daily itself is per day, so sales by hour
exist only from the snapshots this computer paired since this table was added (and the raw
snapshots still kept when it was first filled).

profile() turns up to 30 days of that into a 24-hour profile in a time zone you choose (the
browser's): every slot is compared with the same local day's median for the item, so a trend over
the month doesn't show up as an hour effect. An hour pattern is only reported when it beats noise:
the hour labels are shuffled within each day (a permutation test, 199 shuffles) and the observed
best-to-worst spread must beat 99% of the shuffled ones, with 5+ days behind both extreme hours
(and, for price, be at least 1%).
"""
from __future__ import annotations

from ..db.repository import bulk_executemany
import datetime as _dt
import math
import random
import struct
from bisect import bisect_left, bisect_right
from collections import defaultdict
from statistics import median

from .stats import Listing, snapshot_stats
import logging
log = logging.getLogger("goldintel.market.hours")

HOUR_MS = 3_600_000
DAY_MS = 86_400_000
SLOTS = 24
MIN_UNITS, MIN_LISTINGS = 5, 3          # depth an item needs in a snapshot to get a slot
PAIR_MAX_GAP_MS = 2 * HOUR_MS           # snapshot pairs further apart can't place sales in an hour
KEEP_DAYS = 31                          # a 30-day window in any time zone touches 31 UTC days
MIN_HOURS_PER_DAY = 4                   # a local day needs this many hourly snapshots to give a daily median
MIN_DAYS = 5                            # days behind an hour bucket before it can be the best/worst
MIN_DAYS_ANY = 3                        # ... before it is shown at all
PERMUTATIONS = 199
P_LIMIT = 0.01                          # strict: you'll look at many items, and pure noise passes 1 in 100
MIN_PRICE_EFFECT = 0.01                 # a best-to-worst gap under 1% isn't worth timing

_I = struct.Struct("<24I")
_U = struct.Struct("<24H")              # units listed, saturating at 65535
_B = struct.Struct("<24B")
_F = struct.Struct("<24f")
_H = struct.Struct("<24H")


def _unpack(s: struct.Struct, blob) -> list:
    return list(s.unpack(blob)) if blob else [0] * SLOTS


# ── import time ─────────────────────────────────────────────────────────────
def _done(repo, batch_id: int) -> bool:
    return repo.one("SELECT 1 FROM price_hourly_batch WHERE batch_id=?", (batch_id,)) is not None


def record_batch(repo, batch_id: int, *, commit: bool = True) -> str:
    """Fold one snapshot into price_hourly (idempotent: price_hourly_batch marks it). One read of the
    batch's own rows (batch index) and one read of that house's rows for the day."""
    if _done(repo, batch_id):
        return "done"
    b = repo.one("SELECT market_id, source, complete, observed_at FROM ingest_batch WHERE batch_id=?", (batch_id,))
    if b is None:
        return "missing"
    if b["source"] != "blizzard_api" or not b["complete"]:
        # addon / manual scans come when you play, so they'd sample some hours far more than others
        repo.conn.execute("INSERT OR IGNORE INTO price_hourly_batch (batch_id, sales) VALUES (?, 1)", (batch_id,))
        if commit:
            repo.conn.commit()
        return "skipped"
    per: dict[str, list] = {}
    for k, unit, qty, n in repo.conn.execute("SELECT item_key, unit_buyout, quantity, listing_count "
                                             "FROM auction_observation WHERE batch_id=?", (batch_id,)):
        if unit:
            e = per.get(k)
            if e is None:
                per[k] = [qty, n, [(unit, qty, n)]]
            else:
                e[0] += qty
                e[1] += n
                e[2].append((unit, qty, n))
    ts = int(b["observed_at"])
    day, slot = ts // DAY_MS, (ts % DAY_MS) // HOUR_MS
    vals: dict[str, tuple[int, int]] = {}
    for k, (units, n, ls) in per.items():
        if units < MIN_UNITS or n < MIN_LISTINGS:
            continue                          # too thin to say anything about its hours
        st = snapshot_stats([Listing(*x) for x in ls])
        if st.market_value:
            vals[k] = (min(st.market_value, 0xFFFFFFFF), min(st.units, 0xFFFF))
    if vals:
        old = {r[0]: r[1:] for r in repo.conn.execute(
            "SELECT item_key, mv, units, snaps FROM price_hourly WHERE market_id=? AND day=?", (b["market_id"], day))}
        out = []
        for k, (mv, units) in vals.items():
            o = old.get(k)
            m, u, n = (_unpack(_I, o[0]), _unpack(_U, o[1]), _unpack(_B, o[2])) if o else ([0] * SLOTS, [0] * SLOTS, [0] * SLOTS)
            c = n[slot]
            if c and m[slot]:                 # a second snapshot in the same hour: running mean
                m[slot] = round((m[slot] * c + mv) / (c + 1))
                u[slot] = round((u[slot] * c + units) / (c + 1))
            else:
                m[slot], u[slot] = mv, units
            n[slot] = min(255, c + 1)
            out.append((b["market_id"], day, k, _I.pack(*m), _U.pack(*u), _B.pack(*n)))
        bulk_executemany(repo, 
            "INSERT INTO price_hourly (market_id, day, item_key, mv, units, snaps) VALUES (?,?,?,?,?,?) "
            "ON CONFLICT(market_id, day, item_key) DO UPDATE SET mv=excluded.mv, units=excluded.units, snaps=excluded.snaps",
            out)
    repo.conn.execute("INSERT OR IGNORE INTO price_hourly_batch (batch_id, sales) VALUES (?, 0)", (batch_id,))
    if commit:
        repo.conn.commit()
    return "recorded"


def _spread(t_a: int, t_b: int) -> list[tuple[int, int, float, int]]:
    """(utc day, slot, share of the pair, minutes) for every hour the interval [t_a, t_b) touches."""
    out, gap, t = [], t_b - t_a, t_a
    while t < t_b:
        end = min(t_b, (t // HOUR_MS + 1) * HOUR_MS)
        out.append((t // DAY_MS, (t % DAY_MS) // HOUR_MS, (end - t) / gap, round((end - t) / 60_000)))
        t = end
    return out


def add_pair_sales(repo, market_id: str, batch_id: int, t_a: int, t_b: int, rows: dict) -> int:
    """Spread one snapshot pair's estimated sales (lifecycle.classify_pair rows: {item: [FIELDS]},
    sales_est first) over the hours between the snapshots. Updates only items that already have a
    row that day. Marks the later batch so it's done once. Returns rows updated."""
    # check-and-mark in one write (GB-195): claiming the batch takes the write lock, so the start-up backfill on
    # another connection and the job thread can't both pass the check and add the same pair twice
    claim = repo.conn.execute("INSERT INTO price_hourly_batch (batch_id, sales) VALUES (?, 1) "
                              "ON CONFLICT(batch_id) DO UPDATE SET sales=1 WHERE sales=0", (batch_id,))
    if claim.rowcount == 0:
        return 0
    n = 0
    if 0 < t_b - t_a <= PAIR_MAX_GAP_MS and rows:
        parts: dict[int, list[tuple[int, float, int]]] = defaultdict(list)
        for day, slot, share, minutes in _spread(t_a, t_b):
            parts[day].append((slot, share, minutes))
        for day, ps in parts.items():
            have = {r[0]: r[1:] for r in repo.conn.execute(
                "SELECT item_key, sales, cover FROM price_hourly WHERE market_id=? AND day=?", (market_id, day))}
            upd = []
            for k, (s_blob, c_blob) in have.items():
                v = rows.get(k)
                if v is None:
                    continue                      # not listed on either side of the pair
                s, c = _unpack(_F, s_blob), _unpack(_H, c_blob)
                for slot, share, minutes in ps:
                    s[slot] += float(v[0]) * share
                    c[slot] = min(60, c[slot] + minutes)
                upd.append((_F.pack(*s), _H.pack(*c), market_id, day, k))
            bulk_executemany(repo, "UPDATE price_hourly SET sales=?, cover=? WHERE market_id=? AND day=? AND item_key=?", upd)
            n += len(upd)
    return n


def backfill(repo, limit: int | None = None) -> dict:
    """Fill price_hourly from the raw Blizzard snapshots still kept (oldest first), then pair them for
    sales by hour. Batches already folded in are skipped, so this is cheap after the first run."""
    lim = f" LIMIT {int(limit)}" if limit else ""
    ids = [r["batch_id"] for r in repo.query(
        "SELECT batch_id FROM ingest_batch b WHERE source='blizzard_api' AND complete=1 AND batch_id NOT IN "
        "(SELECT batch_id FROM price_hourly_batch) AND EXISTS (SELECT 1 FROM auction_observation o "
        "WHERE o.batch_id=b.batch_id) ORDER BY observed_at" + lim)]
    for i in ids:
        record_batch(repo, i)
    from .demand import _snapshot, _weights
    from .lifecycle import classify_pair
    todo = repo.query("SELECT b.batch_id, b.market_id, b.scope, b.observed_at FROM price_hourly_batch p "
                      "JOIN ingest_batch b ON b.batch_id=p.batch_id WHERE p.sales=0 ORDER BY b.observed_at" + lim)
    paired = 0
    w_near, w_high = _weights(repo) if todo else (None, None)
    for b in todo:
        a = repo.one("SELECT batch_id, observed_at FROM ingest_batch WHERE market_id=? AND source='blizzard_api' "
                     "AND scope=? AND complete=1 AND status='ok' AND batch_id<>? AND observed_at<? "
                     "ORDER BY observed_at DESC LIMIT 1", (b["market_id"], b["scope"], b["batch_id"], b["observed_at"]))
        rows = {}
        if a is not None and 0 < b["observed_at"] - a["observed_at"] <= PAIR_MAX_GAP_MS:
            before = _snapshot(repo, a["batch_id"])
            if before:
                rows = classify_pair(before, _snapshot(repo, b["batch_id"]), b["observed_at"] - a["observed_at"],
                                     b["scope"] == "commodities", w_near=w_near, w_high=w_high) or {}
                paired += 1
        add_pair_sales(repo, b["market_id"], b["batch_id"], a["observed_at"] if a else 0, b["observed_at"], rows)
        repo.conn.commit()
    return {"snapshots": len(ids), "pairs": paired}


def prune(repo, today: int) -> int:
    """Same window as demand2_daily / supply_flow_daily (30 days, +1 for time zones). Per house, so the
    primary key is used instead of a full scan."""
    n = 0
    for r in repo.query("SELECT DISTINCT market_id FROM market"):
        n += repo.conn.execute("DELETE FROM price_hourly WHERE market_id=? AND day < ?",
                               (r["market_id"], today - KEEP_DAYS)).rowcount
    repo.conn.execute("DELETE FROM price_hourly_batch WHERE batch_id IN (SELECT batch_id FROM ingest_batch "
                      "WHERE observed_at < ?)", ((today - KEEP_DAYS - 7) * DAY_MS,))
    return n


# ── reading ─────────────────────────────────────────────────────────────────
_ZONE_WARNED: set = set()


def _warn_zone(name: str, e: Exception) -> None:
    """Once per zone name (tz_from runs per request): the zone couldn't be loaded."""
    if name not in _ZONE_WARNED:
        _ZONE_WARNED.add(name)
        log.warning("unknown time zone %r (%s); using the offset sent, else UTC", name, e)


class _SystemLocal(_dt.tzinfo):
    """This computer's own local time, daylight saving included (the OS rules, per timestamp): for the in-game
    profile when the zone has no IANA name Python can load (GB-100: never one fixed offset for 30 days)."""

    def fromutc(self, dt):
        import time as _time
        ts = dt.replace(tzinfo=_dt.timezone.utc).timestamp()
        return (dt + _dt.timedelta(seconds=_time.localtime(ts).tm_gmtoff)).replace(tzinfo=self)

    def utcoffset(self, dt):
        import time as _time
        if dt is None:
            return _dt.timedelta(seconds=_time.localtime().tm_gmtoff)
        return _dt.timedelta(seconds=_time.localtime(_time.mktime(dt.replace(tzinfo=None).timetuple())).tm_gmtoff)

    def dst(self, dt):
        return None

    def tzname(self, dt):
        return "local"


SYSTEM_LOCAL = "localtime"            # tz_from name for this computer's own zone (DST-aware)


def system_zone_name() -> str | None:
    """This computer's IANA zone when it can be found: TZ when it names a loadable zone, else the zone
    /etc/localtime links to (macOS and Linux). None on Windows and elsewhere (then SYSTEM_LOCAL)."""
    import os
    import re as _re
    from zoneinfo import ZoneInfo
    cands = [os.environ.get("TZ") or ""]
    try:
        p = os.path.realpath("/etc/localtime")
        i = p.find("zoneinfo/")
        if i >= 0:
            cands.append(p[i + len("zoneinfo/"):])
    except OSError:
        pass
    for c in cands:
        c = c.lstrip(":")
        if c and _re.fullmatch(r"[A-Za-z0-9_+\-/]{1,64}", c):
            try:
                ZoneInfo(c)
                return c
            except Exception:  # noqa: BLE001 - not a zone this Python knows
                continue
    return None


def slot_minute(tz, now_ms: int) -> int:
    """The minutes past the local hour at which the UTC hour slots start in this zone (GB-198): 0 in whole-hour
    zones, 30 in India or Newfoundland, 45 in Nepal. Hour buckets are then hh:30-hh:30 (or hh:45), not hh:00."""
    off = _dt.datetime.fromtimestamp(now_ms / 1000, tz).utcoffset()
    return int((off.total_seconds() // 60) % 60) if off is not None else 0


def tz_from(name: str | None, offset_min: int | None):
    """A tzinfo for the browser's zone: its IANA name when this Python knows it (handles daylight
    saving), else the fixed offset it sent (minutes east of UTC), else UTC. Returns (tzinfo, label).
    SYSTEM_LOCAL: this computer's own local time (DST-aware), for the in-game file (GB-100)."""
    if name == SYSTEM_LOCAL:
        return _SystemLocal(), "this computer's local time"
    if name:
        try:
            from zoneinfo import ZoneInfo
            return ZoneInfo(name), name
        except Exception as exc:  # noqa: BLE001 - unknown zone or no tz database (Windows without tzdata)
            _warn_zone(name, exc)
    if offset_min is not None and -14 * 60 <= offset_min <= 14 * 60:
        sign = "+" if offset_min >= 0 else "-"
        label = f"UTC{sign}{abs(offset_min) // 60:02d}:{abs(offset_min) % 60:02d}"
        return _dt.timezone(_dt.timedelta(minutes=offset_min)), label
    return _dt.timezone.utc, "UTC"


def _local_map(h0: int, h1: int, tz) -> dict[int, tuple[int, int]]:
    """epoch hour -> (local date ordinal, local hour)."""
    out = {}
    for h in range(h0, h1 + 1):
        d = _dt.datetime.fromtimestamp(h * 3600, tz)
        out[h] = (d.toordinal(), d.hour)
    return out


def load_rows(repo, market_id: str, keys: list[str], day0: int, day1: int) -> dict[str, list]:
    """{item: [(epoch hour, mv, units, snaps, sales, cover_min)]} for UTC days day0..day1."""
    days = list(range(day0, day1 + 1))
    out: dict[str, list] = defaultdict(list)
    for k in keys:
        for r in repo.conn.execute(
                f"SELECT day, mv, units, snaps, sales, cover FROM price_hourly WHERE market_id=? AND item_key=? "
                f"AND day IN ({','.join('?' * len(days))})", (market_id, k, *days)):
            m, u, n = _unpack(_I, r[1]), _unpack(_U, r[2]), _unpack(_B, r[3])
            s, c = _unpack(_F, r[4]), _unpack(_H, r[5])
            for i in range(SLOTS):
                if n[i] or c[i]:
                    out[k].append((r[0] * 24 + i, m[i] if n[i] else 0, u[i] if n[i] else 0, n[i], s[i], c[i]))
    return out


def item_cells(samples: list, lmap: dict) -> dict:
    """Normalised cells for one item: {'price'|'units'|'sales': [(local day, local hour, value, weight, snapshots)]}.
    Price value = the slot's market value / the median of the item's slots within 12 h either side - 1
    (a centred day: a steady trend over the month cancels out instead of making late hours look dear).
    A slot needs 2+ snapshots on each side within that day and MIN_HOURS_PER_DAY in all."""
    pts = sorted((h, mv, u, n) for h, mv, u, n, _s, _c in samples if n and mv and h in lmap)
    hs = [p[0] for p in pts]
    price, units_c, sales_c = [], [], []
    snaps_total, days_used = 0, set()
    acc = [[0.0, 0] for _ in range(SLOTS)]
    for i, (h, mv, u, n) in enumerate(pts):
        ld, lh = lmap[h]
        acc[lh][0] += u
        acc[lh][1] += 1
        j0, j1 = bisect_left(hs, h - 12), bisect_right(hs, h + 12)
        if i - j0 < 2 or j1 - 1 - i < 2 or j1 - j0 < MIN_HOURS_PER_DAY:
            continue
        win = pts[j0:j1]
        ref = median(p[1] for p in win)
        ref_u = sum(p[2] for p in win) / len(win)
        days_used.add(ld)
        snaps_total += n
        price.append((ld, lh, mv / ref - 1, 1.0, n))
        if ref_u > 0:
            units_c.append((ld, lh, u / ref_u - 1, 1.0, n))
    sp = sorted((h, s, c / 60) for h, _m, _u, _n, s, c in samples if c and h in lmap)
    sh = [p[0] for p in sp]
    cover_total = 0.0
    for i, (h, s, ch) in enumerate(sp):
        j0, j1 = bisect_left(sh, h - 12), bisect_right(sh, h + 12)
        cov = sum(p[2] for p in sp[j0:j1])
        if cov < MIN_HOURS_PER_DAY or i - j0 < 2 or j1 - 1 - i < 2:
            continue
        rate = sum(p[1] for p in sp[j0:j1]) / cov
        if rate > 0:
            ld, lh = lmap[h]
            cover_total += ch
            sales_c.append((ld, lh, (s / ch) / rate - 1, ch, 0))
    return {"price": price, "units": units_c, "sales": sales_c, "days": len(days_used),
            "snapshots": snaps_total, "sales_hours": round(cover_total, 1),
            "abs_units": [round(a / k) if k else None for a, k in acc]}


def _bucket_means(cells, hour_of) -> tuple[list, list]:
    sw, swv = [0.0] * SLOTS, [0.0] * SLOTS
    for (ld, lh, v, w, _n), hh in zip(cells, hour_of):
        sw[hh] += w
        swv[hh] += w * v
    return sw, swv


def _range_stat(cells, hour_of, eligible) -> float:
    sw, swv = _bucket_means(cells, hour_of)
    ms = [swv[i] / sw[i] for i in eligible if sw[i] > 0]
    return (max(ms) - min(ms)) if len(ms) >= 2 else 0.0


def series_stats(cells: list, *, min_effect: float = 0.0, seed: int = 1, perms: int = PERMUTATIONS) -> dict:
    """24 buckets of day-normalised values (weighted means), the extreme hours, and whether the spread
    between them beats shuffling the hour labels within each day."""
    days_per = [set() for _ in range(SLOTS)]
    vals = [[] for _ in range(SLOTS)]
    snaps = [0] * SLOTS
    for ld, lh, v, w, n in cells:
        days_per[lh].add(ld)
        vals[lh].append(v)
        snaps[lh] += n
    sw, swv = _bucket_means(cells, [c[1] for c in cells])
    buckets = []
    for i in range(SLOTS):
        nd = len(days_per[i])
        if nd < MIN_DAYS_ANY or sw[i] <= 0:
            buckets.append({"hour": i, "rel": None, "median": None, "days": nd, "snapshots": snaps[i], "spread": None})
            continue
        xs = sorted(vals[i])
        mean = swv[i] / sw[i]
        sd = math.sqrt(sum((x - mean) ** 2 for x in xs) / (len(xs) - 1)) if len(xs) > 1 else None
        buckets.append({"hour": i, "rel": round(mean, 4), "median": round(median(xs), 4), "days": nd,
                        "snapshots": snaps[i], "spread": round(sd, 4) if sd is not None else None})
    eligible = [i for i in range(SLOTS) if buckets[i]["rel"] is not None and len(days_per[i]) >= MIN_DAYS]
    out = {"buckets": buckets, "low_hour": None, "high_hour": None, "effect": None, "p": None,
           "reliable": False, "eligible_hours": len(eligible)}
    if len(eligible) < 2:
        out["verdict"] = f"not enough data: hours need {MIN_DAYS}+ days each"
        return out
    lo = min(eligible, key=lambda i: buckets[i]["rel"])
    hi = max(eligible, key=lambda i: buckets[i]["rel"])
    obs = buckets[hi]["rel"] - buckets[lo]["rel"]
    # permutation test: shuffle hour labels among each day's own cells
    by_day: dict[int, list[int]] = defaultdict(list)
    for j, c in enumerate(cells):
        by_day[c[0]].append(j)
    rng = random.Random(seed)
    base = [c[1] for c in cells]
    ge = 0
    for _ in range(perms):
        perm = base[:]
        for idx in by_day.values():
            hs = [base[j] for j in idx]
            rng.shuffle(hs)
            for j, hh in zip(idx, hs):
                perm[j] = hh
        if _range_stat(cells, perm, eligible) >= obs - 1e-12:
            ge += 1
    p = (ge + 1) / (perms + 1)
    out.update(low_hour=lo, high_hour=hi, effect=round(obs, 4), p=round(p, 3))
    if p > P_LIMIT:
        out["verdict"] = "no reliable hour pattern (the spread is within what shuffled hours give)"
    elif obs < min_effect:
        out["verdict"] = f"no reliable hour pattern (best to worst only {obs * 100:.1f}%)"
    else:
        out["reliable"] = True
        out["verdict"] = "pattern"
    return out


def confidence_label(st: dict) -> str | None:
    if not st.get("reliable"):
        return None
    lo, hi = st["buckets"][st["low_hour"]], st["buckets"][st["high_hour"]]
    d = min(lo["days"], hi["days"])
    return "high" if d >= 14 else "medium" if d >= 7 else "low"


def _summary(cells: dict, tz_label: str, basis: str) -> dict:
    price = series_stats(cells["price"], min_effect=MIN_PRICE_EFFECT, seed=11)
    units = series_stats(cells["units"], seed=12)
    sales = series_stats(cells["sales"], seed=13) if cells["sales"] else None
    for st in (price, units) + ((sales,) if sales else ()):
        st["confidence"] = confidence_label(st)
    out = {"available": cells["days"] >= MIN_DAYS, "tz": tz_label, "days": cells["days"],
           "snapshots": cells["snapshots"], "price": price, "supply": units, "sales": sales,
           "sales_hours": cells["sales_hours"], "units_by_hour": cells.get("abs_units"), "basis": basis}
    if not out["available"]:
        out["note"] = (f"needs {MIN_DAYS}+ days with {MIN_HOURS_PER_DAY}+ hourly Blizzard snapshots; "
                       f"have {cells['days']}")
    out["best"] = _best(price, units, sales)
    return out


def _best(price: dict, units: dict, sales: dict | None) -> dict:
    """Buy: cheapest hour (and the hour with most listed). Sell: dearest hour (and fewest listed)."""
    b: dict = {"buy": None, "sell": None, "most_supply": None, "least_supply": None, "busiest": None, "quietest": None}
    if price["reliable"]:
        lo, hi = price["buckets"][price["low_hour"]], price["buckets"][price["high_hour"]]
        b["buy"] = {"hour": lo["hour"], "rel": lo["rel"], "days": lo["days"], "snapshots": lo["snapshots"]}
        b["sell"] = {"hour": hi["hour"], "rel": hi["rel"], "days": hi["days"], "snapshots": hi["snapshots"]}
    if units["reliable"]:
        hi, lo = units["buckets"][units["high_hour"]], units["buckets"][units["low_hour"]]
        b["most_supply"] = {"hour": hi["hour"], "rel": hi["rel"], "days": hi["days"]}
        b["least_supply"] = {"hour": lo["hour"], "rel": lo["rel"], "days": lo["days"]}
    if sales and sales["reliable"]:
        hi, lo = sales["buckets"][sales["high_hour"]], sales["buckets"][sales["low_hour"]]
        b["busiest"] = {"hour": hi["hour"], "rel": hi["rel"], "days": hi["days"]}
        b["quietest"] = {"hour": lo["hour"], "rel": lo["rel"], "days": lo["days"]}
    return b


def _window(now_ms: int, days: int, tz) -> tuple[int, int, dict]:
    """UTC days to read and the hour map for the last `days` whole-or-current local days."""
    day1 = now_ms // DAY_MS
    day0 = day1 - days
    lmap = _local_map(day0 * 24, day1 * 24 + 23, tz)
    today_local = _dt.datetime.fromtimestamp(now_ms / 1000, tz).toordinal()
    lmap = {h: v for h, v in lmap.items() if today_local - days < v[0] <= today_local and h * HOUR_MS <= now_ms}
    return day0, day1, lmap


def item_profile(repo, market_id: str, item_key: str, now_ms: int, *, tz_name: str | None = None,
                 tz_offset: int | None = None, days: int = 30) -> dict:
    tz, label = tz_from(tz_name, tz_offset)
    day0, day1, lmap = _window(now_ms, days, tz)
    rows = load_rows(repo, market_id, [item_key], day0, day1).get(item_key, [])
    cells = item_cells(rows, lmap)
    basis = (f"{cells['days']} days ({cells['snapshots']} hourly Blizzard snapshots) of this item's market value "
             f"(cheapest 15% of units) per hour, each compared with the median of the 24 hours around it; hours in {label}")
    out = _summary(cells, label, basis)
    out.update(item_key=item_key, market_id=market_id, window_days=days, slot_minute=slot_minute(tz, now_ms))
    if out["slot_minute"]:
        out["basis"] += f"; each hour runs from :{out['slot_minute']:02d} (the hourly slots are UTC hours)"
    return out


def item_hourly(repo, market_id: str, item_key: str, now_ms: int, *, days: int = 7) -> dict:
    """The item's stored hourly values, oldest first, for the hourly candle chart: one point per UTC hour
    that had a complete Blizzard snapshot. `points` = [[hour start ms, market value copper, units listed,
    snapshots averaged]]. An hour without a snapshot has no point (a gap, never a guessed value). There is
    one value per hour, so candles are built from consecutive hours by the reader, not from trades."""
    days = max(1, min(KEEP_DAYS, int(days)))
    day1 = now_ms // DAY_MS
    h0 = now_ms // HOUR_MS - days * 24 + 1
    rows = load_rows(repo, market_id, [item_key], h0 // 24, day1).get(item_key, [])
    pts = sorted([h * HOUR_MS, mv, units, n] for h, mv, units, n, _s, _c in rows
                 if n and mv and h >= h0 and h * HOUR_MS <= now_ms)
    return {"item_key": item_key, "market_id": market_id, "window_days": days, "keep_days": KEEP_DAYS,
            "points": pts, "hours": len(pts), "hours_possible": days * 24,
            "first_at": pts[0][0] if pts else None, "last_at": pts[-1][0] if pts else None,
            "basis": ("one market value (cheapest 15% of units) per hour from complete Blizzard snapshots; an hour "
                      "with several snapshots is their average; hours without a snapshot are gaps; items need 5+ "
                      f"units over 3+ listings in the snapshot; the last {KEEP_DAYS} days are kept")}


def _capped(vol: dict[str, float], cap: float) -> dict[str, float]:
    """Shares of the total, none above `cap` (what a capped item gives up goes to the others)."""
    if not vol:
        return {}
    cap = max(cap, 1 / len(vol))
    w, fixed = {}, set()
    while True:
        free = [k for k in vol if k not in fixed]
        left = 1 - cap * len(fixed)
        tot = sum(vol[k] for k in free)
        over = [k for k in free if tot > 0 and vol[k] / tot * left > cap + 1e-12]
        if not over:
            w = {k: cap for k in fixed}
            w.update({k: (vol[k] / tot * left if tot > 0 else left / len(free)) for k in free})
            return w
        fixed.update(over)


def house_profile(repo, market_id: str, now_ms: int, *, tz_name: str | None = None, tz_offset: int | None = None,
                  days: int = 30, top: int = 200, cap: float = 0.05) -> dict:
    """All items together: each item's day-normalised hours, averaged with weights by units listed
    (the `top` most-listed items, no item above `cap` of the weight)."""
    tz, label = tz_from(tz_name, tz_offset)
    day0, day1, lmap = _window(now_ms, days, tz)
    recent = [r["day"] for r in repo.query("SELECT DISTINCT day FROM price_hourly WHERE market_id=? AND day BETWEEN ? AND ? "
                                           "ORDER BY day DESC LIMIT 3", (market_id, day0, day1))]
    vol: dict[str, float] = defaultdict(float)
    for d in recent:
        for r in repo.conn.execute("SELECT item_key, units, snaps FROM price_hourly WHERE market_id=? AND day=?", (market_id, d)):
            u, n = _unpack(_U, r[1]), _unpack(_B, r[2])
            k = sum(1 for x in n if x)
            if k:
                vol[r[0]] += sum(u[i] for i in range(SLOTS) if n[i]) / k
    keys = sorted(vol, key=lambda k: -vol[k])[:top]
    rows = load_rows(repo, market_id, keys, day0, day1)
    per = {k: item_cells(rows.get(k, []), lmap) for k in keys}
    per = {k: c for k, c in per.items() if c["days"]}
    w = _capped({k: vol[k] for k in per}, cap)
    agg: dict = {}
    for series in ("price", "units", "sales"):
        acc: dict[tuple[int, int], list[float]] = defaultdict(lambda: [0.0, 0.0, 0])
        for k, c in per.items():
            for ld, lh, v, wt, n in c[series]:
                a = acc[(ld, lh)]
                a[0] += w[k] * wt
                a[1] += w[k] * wt * v
                a[2] += n
        agg[series] = [(ld, lh, a[1] / a[0], 1.0, a[2]) for (ld, lh), a in acc.items() if a[0] > 0]
    day_set = {c[0] for c in agg["price"]}
    hours_per_day = defaultdict(set)
    for ld, lh, *_ in agg["price"]:
        hours_per_day[ld].add(lh)
    good_days = {d for d in day_set if len(hours_per_day[d]) >= MIN_HOURS_PER_DAY}
    for s in agg:
        agg[s] = [c for c in agg[s] if c[0] in good_days] if s != "sales" else agg[s]
    abs_units = [None] * SLOTS
    cells = {"price": agg["price"], "units": agg["units"], "sales": agg["sales"], "days": len(good_days),
             "snapshots": max((c["snapshots"] for c in per.values()), default=0),
             "sales_hours": max((c["sales_hours"] for c in per.values()), default=0.0), "abs_units": abs_units}
    basis = (f"{len(per)} most-listed items, {len(good_days)} days (up to {cells['snapshots']} hourly Blizzard snapshots "
             f"per item); each item's hourly market value compared with its own median of the 24 hours around it, then averaged weighted "
             f"by units listed (no item over {cap:.0%}); hours in {label}")
    out = _summary(cells, label, basis)
    out.update(market_id=market_id, window_days=days, items=len(per), slot_minute=slot_minute(tz, now_ms))
    if out["slot_minute"]:
        out["basis"] += f"; each hour runs from :{out['slot_minute']:02d} (the hourly slots are UTC hours)"
    return out

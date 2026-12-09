"""Demand: how many of an item really sell per day on a house, with how sure we are.

Every new Blizzard snapshot is compared once, at import, with the previous complete snapshot of the
same house and scope (market/lifecycle.py): bought out of a stack, gone before it could have expired
(bought or cancelled; commodity cancels proven by a cheaper unit that stayed), or possibly just
expired. The per-day sums go to demand2_daily (source 'own'); the shared data repo publishes the
same numbers for its snapshots (source 'repo').

estimate() turns up to two weeks of those rows into a rate with an 80% range: a Gamma-Poisson
discount filter (the count version of a Kalman local-level filter): recent days weigh more (half-life
about 4 days), buys come in stacks (the range widens with stack size), rough days (snapshots more
than 2 h apart) count half, and with little data the estimate stays near a weak prior instead of
jumping to 0 or 900. The label says how far to trust it:

  good    36+ h covered in the week, snapshots about hourly, range within 2.5x
  rough   12+ h covered, snapshots up to ~6 h apart
  poor    anything less (shown, but sizing treats it as barely known)

Sizing (how many to buy/craft) uses the low end of the range; displays show the middle.
"""
from __future__ import annotations

import functools
import math

from ..db.repository import bulk_executemany
from ..db.repository import SQLiteRepository
from .history import DAY_MS, epoch_day
from .lifecycle import FIELDS, classify_pair
import logging
log = logging.getLogger("goldintel.market.demand")

DECAY = 0.85                 # per day: half-life ~4 days
PRIOR_A, PRIOR_B = 0.1, 0.1  # weak prior: about 1 buy a day, worth ~2.4 h of evidence
NO_SALE_CEILING = 0.91       # an item with no sale seen and 30+ min per day of coverage stays under this (rates_market)
Z80 = 1.2816
DEFAULT_SHARE = 0.25         # share of a house's sales you're assumed to win until your own sales say otherwise
# Competition-aware default (2026-12, docs/ECONOMICS_CHANGES.md). An ASSUMPTION, not a measurement: while your
# share isn't measured and the number of listings of the item at the house is known (price_daily.listings, the
# newest day within LISTINGS_MAX_AGE_DAYS), the share is min(DEFAULT_SHARE, 1 / (listings + 1)): an equal split
# between the listings already there and yours. It can only lower the share, never raise it. Sellers are not
# identifiable in the Blizzard feed, so listings stand in for competitors: one seller can hold many listings
# (which overstates competition) and your own listings are counted too (they can't be told apart).
# SHARE_FLOOR: the assumed share never goes below the lowest share the app accepts as MEASURED
# (calibration.SHARE_CLAMP[0] = 2%; tests keep the two equal). Because listings over-count sellers, an equal
# split per listing on a house with thousands of listings would put the share at a fraction of a percent,
# below anything a measurement could ever report; the floor is reached from 49 listings up.
SHARE_FLOOR = 0.02
LISTINGS_MAX_AGE_DAYS = 3    # an older daily listing count is not "the competition now": the default applies


def record_pair(repo: SQLiteRepository, batch_id: int) -> str:
    """Pair a Blizzard batch with its predecessor and add the result to demand2_daily.
    Idempotent: a batch is processed once (ingest_batch.demand2_prev records the outcome)."""
    b = repo.one("SELECT batch_id, market_id, source, scope, observed_at, complete, demand2_prev "
                 "FROM ingest_batch WHERE batch_id=?", (batch_id,))
    if b is None or b["demand2_prev"] is not None:
        return "done"
    if b["source"] != "blizzard_api" or not b["complete"]:
        return _mark(repo, batch_id, -1, "not a complete Blizzard snapshot")
    sel = ("SELECT batch_id, observed_at, demand2_prev FROM ingest_batch WHERE market_id=? AND source='blizzard_api' "
           "AND scope=? AND complete=1 AND status='ok' AND batch_id<>? AND observed_at {op} ? ORDER BY observed_at {o} LIMIT 1")
    args = (b["market_id"], b["scope"], batch_id, b["observed_at"])
    a = repo.one(sel.format(op="<", o="DESC"), args)
    nxt = repo.one(sel.format(op=">", o="ASC"), args)
    if a is None:
        return _mark(repo, batch_id, -1, "first snapshot")
    if nxt is not None and nxt["demand2_prev"] == a["batch_id"]:
        return _mark(repo, batch_id, -1, "arrived out of order")
    gap = b["observed_at"] - a["observed_at"]
    before, after = _snapshot(repo, a["batch_id"]), _snapshot(repo, batch_id)
    w_near, w_high = _weights(repo)
    rows = classify_pair(before, after, gap, b["scope"] == "commodities", w_near=w_near, w_high=w_high)
    if not rows:
        return _mark(repo, batch_id, -1, "gap too long")
    add_rows(repo, b["market_id"], epoch_day(b["observed_at"]), "own", rows)
    try:                                         # the same pair, spread over its hours (market/hours.py)
        from .hours import add_pair_sales
        add_pair_sales(repo, b["market_id"], batch_id, a["observed_at"], b["observed_at"], rows)
    except Exception as exc:  # noqa: BLE001 - never stops demand being recorded
        log.warning("demand: hour-of-day pairing failed for batch %s: %s", batch_id, exc)
    return _mark(repo, batch_id, a["batch_id"], "paired")


def _weights(repo: SQLiteRepository) -> tuple[float, float]:
    """Classifier weights measured on your own auctions (market/calibration.py) once there are enough
    of them; the lifecycle defaults otherwise."""
    from .calibration import weights
    try:
        w_near, w_high, _ = weights(repo)
    except Exception:  # noqa: BLE001 - calibration must never stop demand being recorded
        from .lifecycle import W_HIGH, W_NEAR
        return W_NEAR, W_HIGH
    return w_near, w_high


def assumed_share(listings: int | None, default: float = DEFAULT_SHARE) -> float:
    """The UNMEASURED share of a house's sales with `listings` competing listings of the item there:
    min(default, 1 / (listings + 1)), never under SHARE_FLOOR; `default` when the count is unknown.
    Never more than `default` (it only makes days to sell, sizing and stock cover more cautious)."""
    if listings is None or listings < 0:
        return default
    return min(default, round(max(SHARE_FLOOR, 1.0 / (listings + 1)), 4))


def _read_listings(repo: SQLiteRepository, market_id: str, keys: list[str], day_from: int, day_to: int) -> dict:
    out: dict[str, tuple[int, int]] = {}
    for i in range(0, len(keys), 500):
        ch = keys[i:i + 500]
        for k, day, n in repo.conn.execute(
                f"SELECT item_key, day, listings FROM price_daily WHERE market_id=? AND item_key IN "
                f"({','.join('?' * len(ch))}) AND day BETWEEN ? AND ?", (market_id, *ch, day_from, day_to)):
            cur = out.get(k)
            if n is not None and (cur is None or day > cur[1]):
                out[k] = (int(n), int(day))
    return out


def competing_listings(repo: SQLiteRepository, market_id: str, keys, today: int) -> dict[str, tuple[int, int]]:
    """{item_key: (listings, day)}: the item's listing count at the house on its newest daily row of the last
    LISTINGS_MAX_AGE_DAYS days (price_daily.listings: mean listings per snapshot that day). Items without such a
    row are left out (unknown, not zero). One statement per 500 keys; a single key inside a prefetch scope
    (market/prefetch.py) is answered from one read for all of the scope's keys, so loops add no query per item."""
    keys = [str(k) for k in keys]
    if not keys or not market_id:
        return {}
    lo = today - LISTINGS_MAX_AGE_DAYS
    try:
        if len(keys) == 1:
            from .prefetch import get
            pf = get(repo, market_id, keys[0])
            if pf is not None and pf.today == today:
                memo = pf.__dict__.setdefault("_competing", {})
                done = pf.__dict__.setdefault("_competing_done", set())
                if keys[0] not in done:
                    todo = [k for k in pf.keys if k not in done]
                    done.update(todo)
                    memo.update(_read_listings(repo, market_id, todo, lo, today))
                hit = memo.get(keys[0])
                return {keys[0]: hit} if hit else {}
        return _read_listings(repo, market_id, keys, lo, today)
    except Exception as exc:  # noqa: BLE001 - no daily prices (older database): the count is unknown
        log.debug("demand: competing listings unreadable: %s", exc)
        return {}


def _with_share(repo: SQLiteRepository, market_id: str, est: dict[str, dict], today: int | None = None) -> dict[str, dict]:
    """Attach the share of sales to size with: yours, measured (calibration.py); else assumed from the competing
    listings (assumed_share) when their count is known (`today` given); else DEFAULT_SHARE. `share_basis` says which."""
    from .calibration import share_basis, share_rows
    try:
        rows = share_rows(repo, market_id, set(est))
    except Exception:  # noqa: BLE001
        rows = {}
    todo = [k for k, d in est.items() if d is not None and not ((rows.get(k) or {}).get("used")
                                                                and (rows.get(k) or {}).get("share") is not None)]
    comp = competing_listings(repo, market_id, todo, today) if today is not None and todo else {}
    for k, d in est.items():
        if d is not None:
            d["share"], d["share_basis"] = share_basis(rows.get(k), DEFAULT_SHARE, comp.get(k))
    return est


def _with_shared_floor(repo: SQLiteRepository, market_id: str, est: dict[str, dict], today: int, days: int) -> dict[str, dict]:
    """Shared sales (sources/shared_sales.py: units that players who share sold, published for 2+ sharers) are
    sales that happened: their total over the window, per day, is a floor of the market's sales. Where the
    snapshot estimate is lower, the low end, the middle and the sizing rate are raised to that floor, and the
    estimate says so (shared_floor). Never lowers anything."""
    import json as _json
    keys = [k for k, d in est.items() if d is not None]
    if not keys:
        return est
    try:
        rows = repo.query("SELECT item_key, SUM(units) u, COUNT(*) n FROM community_sales WHERE market_id=? AND day>=? AND day<=? "
                          "AND item_key IN (SELECT value FROM json_each(?)) GROUP BY item_key",
                          (market_id, today - days, today, _json.dumps(sorted({k.split('|')[0] for k in keys}))))
    except Exception:  # noqa: BLE001 - before migration 13
        return est
    floor = {r["item_key"]: (r["u"] / max(1, days), r["n"]) for r in rows if r["u"]}
    for k in keys:
        f = floor.get(k.split("|")[0])
        if not f:
            continue
        per_day, n_days = round(f[0], 1), f[1]
        d = est[k]
        d["shared_floor"] = {"per_day": per_day, "days": n_days}
        if per_day > (d.get("lo80") or 0):
            d["lo80"] = per_day
            d["sizing_per_day"] = max(d.get("sizing_per_day") or 0, per_day)
            if (d.get("units_per_day") or 0) < per_day:
                d["units_per_day"] = per_day
            d["hi80"] = max(d.get("hi80") or 0, d["units_per_day"])
            d["prior_only"] = False
            d["caveat"] = (d.get("caveat") or "") + (f"; raised to {per_day}/day: players who share their sales sold at "
                                                     f"least that ({n_days} day(s) in {days})")
    return est


def share(d: dict | None) -> float:
    """Share of a house's estimated sales you can expect to win for this item (sizing, days to sell): the one the
    estimate carries (measured, else assumed from the competing listings, else the default: `share_basis`);
    DEFAULT_SHARE for an estimate without one."""
    v = (d or {}).get("share")
    return v if v else DEFAULT_SHARE


def share_label(d: dict | None) -> str:
    """What the share rests on, in words: "measured" | "assumed from N competing listings" | "default 25%"."""
    return ((d or {}).get("share_basis") or {}).get("label") or f"default {DEFAULT_SHARE:.0%}"


def _snapshot(repo: SQLiteRepository, batch_id: int) -> dict:
    """{auction_ref: (item_key, quantity, unit_buyout, time_left)} of one batch. A batch's rows never change once
    written, so the last two read are kept on the connection: demand and supply flow (market/flow.py) pair the
    same two snapshots right after an import, and read each once instead of twice (perf, 2026-12)."""
    memo = repo.__dict__.setdefault("_snapshot_memo", {})
    hit = memo.get(batch_id)
    if hit is not None:
        return hit
    cur = repo.conn.cursor()
    cur.row_factory = None
    snap = {ref: (key, q, unit, tl) for ref, key, q, unit, tl in cur.execute(
        "SELECT auction_ref, item_key, quantity, unit_buyout, time_left FROM auction_observation WHERE batch_id=?",
        (batch_id,))}
    while len(memo) >= 2:
        memo.pop(next(iter(memo)))
    memo[batch_id] = snap
    return snap


def add_rows(repo: SQLiteRepository, market_id: str, day: int, source: str, rows: dict, replace: bool = False) -> None:
    cols = ", ".join(FIELDS)
    if replace:
        sql = (f"INSERT OR REPLACE INTO demand2_daily (market_id, item_key, day, source, {cols}) "
               f"VALUES (?,?,?,?,{','.join('?' * len(FIELDS))})")
    else:
        upd = ", ".join(f"{f}=MAX({f}, excluded.{f})" if f == "max_gap_ms" else f"{f}={f}+excluded.{f}" for f in FIELDS)
        sql = (f"INSERT INTO demand2_daily (market_id, item_key, day, source, {cols}) "
               f"VALUES (?,?,?,?,{','.join('?' * len(FIELDS))}) "
               f"ON CONFLICT(market_id, item_key, day, source) DO UPDATE SET {upd}")
    bulk_executemany(repo, sql, [(market_id, k, day, source, *v) for k, v in rows.items()])


def _mark(repo: SQLiteRepository, batch_id: int, prev: int, outcome: str) -> str:
    repo.conn.execute("UPDATE ingest_batch SET demand2_prev=? WHERE batch_id=?", (prev, batch_id))
    if prev == -1:
        # declined (first snapshot, out of order, gap too long): the hour-of-day sales follow the demand pairing,
        # so the batch is done there too; otherwise the start-up backfill pairs it again and an interval the later
        # snapshot's pair already covered is counted twice (GB-195)
        try:
            repo.conn.execute("INSERT INTO price_hourly_batch (batch_id, sales) VALUES (?, 1) "
                              "ON CONFLICT(batch_id) DO UPDATE SET sales=1", (batch_id,))
        except Exception as exc:  # noqa: BLE001 - an older database without the hourly table
            log.debug("demand: price_hourly_batch not marked for %s: %s", batch_id, exc)
    repo.conn.commit()
    return outcome


def backfill(repo: SQLiteRepository, limit: int | None = None) -> int:
    """Pair Blizzard batches not processed yet (oldest first): after updating, the raw snapshots still
    kept are re-read with the v2 classifier."""
    q = ("SELECT batch_id FROM ingest_batch WHERE demand2_prev IS NULL AND source='blizzard_api' "
         "ORDER BY observed_at" + (f" LIMIT {int(limit)}" if limit else ""))
    ids = [r["batch_id"] for r in repo.query(q)]
    for i in ids:
        record_pair(repo, i)
    repo.conn.execute("UPDATE ingest_batch SET demand2_prev=-1 WHERE demand2_prev IS NULL AND source<>'blizzard_api'")
    repo.conn.commit()
    return len(ids)


def pending(repo: SQLiteRepository, market_id: str, since: int) -> bool:
    return repo.one("SELECT 1 FROM ingest_batch WHERE market_id=? AND source='blizzard_api' AND demand2_prev IS NULL "
                    "AND observed_at>=? LIMIT 1", (market_id, since)) is not None


def daily(repo: SQLiteRepository, market_id: str, item_key: str, day_from: int, day_to: int) -> list[dict]:
    """Per day, this computer's pairs or the shared data's, whichever covers more of the day."""
    from .prefetch import NOT_COVERED, get
    pf = get(repo, market_id, item_key)
    rows = pf.demand_daily(item_key, day_from, day_to, ", ".join(FIELDS)) if pf is not None else NOT_COVERED
    if rows is not NOT_COVERED:
        return _best_per_day(rows)
    rows = repo.query(f"""SELECT day, source, {', '.join(FIELDS)} FROM demand2_daily
                          WHERE market_id=? AND item_key=? AND day BETWEEN ? AND ?""",
                      (market_id, item_key, day_from, day_to))
    return _best_per_day(rows)


def estimate_market(repo: SQLiteRepository, market_id: str, now: int, days: int = 14,
                    keys: set | None = None) -> dict[str, dict]:
    """estimate() for every item of a house in one query (the in-game data file)."""
    today = epoch_day(now)
    by: dict[str, list] = {}
    for r in repo.query(f"""SELECT item_key, day, source, {', '.join(FIELDS)} FROM demand2_daily
                            WHERE market_id=? AND day BETWEEN ? AND ?""", (market_id, today - days, today)):
        if keys is None or r["item_key"] in keys:
            by.setdefault(r["item_key"], []).append(r)
    est = {k: e for k, rows in by.items() if (e := from_rows(_best_per_day(rows), today))}
    return _with_share(repo, market_id, _with_shared_floor(repo, market_id, est, today, days), today)


def _best_per_day(rows) -> list[dict]:
    best: dict[int, dict] = {}
    for r in rows:
        cur = best.get(r["day"])
        key = (r["span_ms"] - r["rough_pairs"] * 3_600_000, r["source"] == "own")
        if cur is None or key > cur["_k"]:
            best[r["day"]] = {**dict(r), "sales_est": round(r["sales_est"], 2), "_k": key}
    return [best[d] for d in sorted(best)]


def _gamma_p(a: float, x: float) -> float:
    """Regularised lower incomplete gamma P(a, x) (series below a+1, continued fraction above)."""
    if x <= 0:
        return 0.0
    lg = a * math.log(x) - x - math.lgamma(a)
    if x < a + 1:
        term = tot = 1.0 / a
        n = a
        for _ in range(1000):
            n += 1
            term *= x / n
            tot += term
            if abs(term) < abs(tot) * 1e-14:
                break
        return min(1.0, tot * math.exp(lg))
    # Lentz's continued fraction for Q(a, x)
    tiny = 1e-300
    b_ = x + 1 - a
    c, d = 1 / tiny, 1 / b_
    h = d
    for i in range(1, 1000):
        an = -i * (i - a)
        b_ += 2
        d = an * d + b_
        d = tiny if abs(d) < tiny else d
        c = b_ + an / c
        c = tiny if abs(c) < tiny else c
        d = 1 / d
        delta = d * c
        h *= delta
        if abs(delta - 1) < 1e-14:
            break
    return max(0.0, 1.0 - math.exp(lg) * h)


@functools.lru_cache(maxsize=1 << 16)
def gamma_quantile(a: float, p: float) -> float:
    """Exact quantile of Gamma(a, 1): P(a, x) = p (ENG-015: Wilson-Hilferty is off at small a).
    Safeguarded Newton (the density is P's derivative) inside a shrinking bisection bracket: the same
    root as plain bisection (tests compare them to 1e-9) in ~6 evaluations of P instead of ~45. The
    in-game data file computes it for every item of a house (it took 200 s of a 220 s build)."""
    if p <= 0:
        return 0.0
    if p >= 1:
        return float("inf")
    lo, hi = 0.0, max(1.0, a)
    while _gamma_p(a, hi) < p:
        lo, hi = hi, hi * 2
        if hi > 1e12:
            return hi
    lga = math.lgamma(a)
    x = None
    if a < 1:                                         # P(a, x) ~ x^a / Gamma(a+1) near 0
        try:
            x = math.exp((math.log(p) + math.lgamma(a + 1)) / a)
        except (OverflowError, ValueError):
            x = None
        # GB-142: for a tiny shape the root sits far below the bisection's 1e-12 resolution (a = 0.001, p = 0.1:
        # ~1e-1000). There the series start is exact to double precision (relative error ~x), and it underflows
        # to 0.0 when the root is below the smallest double: accept it instead of stopping at ~4.5e-13.
        if x is not None and x < 1e-8:
            return x
    if x is None or not (lo < x < hi):
        x = max(0.0, a * (1 - 1 / (9 * a) + _norm_ppf(p) * math.sqrt(1 / (9 * a))) ** 3) if a >= 1e-2 else 0.0
        if not (lo < x < hi):
            x = (lo + hi) / 2
    for _ in range(200):
        f = _gamma_p(a, x) - p
        if f < 0:
            lo = x
        else:
            hi = x
        try:
            dens = math.exp((a - 1) * math.log(x) - x - lga) if x > 0 else 0.0
        except OverflowError:                         # x -> 0 with a < 1: the density is unbounded
            dens = 0.0
        nx = x - f / dens if dens > 0 else None
        if nx is None or not (lo < nx < hi):
            nx = (lo + hi) / 2                       # Newton would leave the bracket: bisect
        if abs(nx - x) <= 1e-13 * max(1.0, x) or hi - lo <= 1e-12 * max(1.0, hi):
            return nx
        x = nx
    return x


def _norm_ppf(p: float) -> float:
    """Normal quantile (Acklam's rational approximation, ~1e-9): only a starting point above."""
    if p <= 0 or p >= 1:
        return 0.0
    a = (-3.969683028665376e+01, 2.209460984245205e+02, -2.759285104469687e+02, 1.383577518672690e+02,
         -3.066479806614716e+01, 2.506628277459239e+00)
    b = (-5.447609879822406e+01, 1.615858368580409e+02, -1.556989798598866e+02, 6.680131188771972e+01,
         -1.328068155288572e+01)
    c = (-7.784894002430293e-03, -3.223964580411365e-01, -2.400758277161838e+00, -2.549732539343734e+00,
         4.374664141464968e+00, 2.938163982698783e+00)
    d = (7.784695709041462e-03, 3.224671290700398e-01, 2.445134137142996e+00, 3.754408661907416e+00)
    if p < 0.02425:
        q = math.sqrt(-2 * math.log(p))
        return (((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / \
               ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1)
    if p > 1 - 0.02425:
        return -_norm_ppf(1 - p)
    q = p - 0.5
    r = q * q
    return (((((a[0] * r + a[1]) * r + a[2]) * r + a[3]) * r + a[4]) * r + a[5]) * q / \
           (((((b[0] * r + b[1]) * r + b[2]) * r + b[3]) * r + b[4]) * r + 1)


def _gamma_quantile_bisect(a: float, p: float) -> float:
    """The plain bisection gamma_quantile replaced (kept to check it against in tests)."""
    if p <= 0:
        return 0.0
    if p >= 1:
        return float("inf")
    lo, hi = 0.0, max(1.0, a)
    while _gamma_p(a, hi) < p:
        hi *= 2
        if hi > 1e12:
            return hi
    for _ in range(200):
        mid = (lo + hi) / 2
        if _gamma_p(a, mid) < p:
            lo = mid
        else:
            hi = mid
        if hi - lo <= 1e-12 * max(1.0, hi):
            break
    return (lo + hi) / 2


def _gamma_q(a: float, z: float) -> float:
    """Quantile of Gamma(a, 1) at the normal z-score z: exact for a < 3 (ENG-015), Wilson-Hilferty above
    (accurate there to well under 1%)."""
    a = max(a, 1e-3)
    if a < 3:
        return gamma_quantile(a, 0.5 * (1 + math.erf(z / math.sqrt(2))))
    return max(0.0, a * (1 - 1 / (9 * a) + z * math.sqrt(1 / (9 * a))) ** 3)


def estimate(repo: SQLiteRepository, market_id: str, item_key: str, now: int, days: int = 14) -> dict | None:
    today = epoch_day(now)
    d = from_rows(daily(repo, market_id, item_key, today - days, today), today)
    if d is not None:
        _with_shared_floor(repo, market_id, {item_key: d}, today, days)
        _with_share(repo, market_id, {item_key: d}, today)
    return d


def _posterior(rows: list[dict], today: int):
    """(rows with a pair, units per buy s, Gamma shape a, rate b) of the sales rate, or None."""
    # a row without a snapshot pair says nothing (ENG-014: it used to crash the caveat): left out
    rows = [r for r in rows or [] if (r.get("pairs") if isinstance(r, dict) else r["pairs"]) or 0]
    if not rows:
        return None
    units = sum(r["partial"] + r["early"] for r in rows)
    events = sum(r["events"] for r in rows)
    s = max(1.0, units / events) if events else 1.0          # units per buy (stacks)
    a, b, last = PRIOR_A, PRIOR_B, None
    for r in rows:
        if last is not None:
            f = DECAY ** (r["day"] - last)
            a, b = a * f, b * f
        w = 1 - 0.5 * (r["rough_pairs"] / r["pairs"]) if r["pairs"] else 0
        a += w * r["sales_est"] / s
        b += w * r["span_ms"] / DAY_MS
        last = r["day"]
    f = DECAY ** (today - last)
    a, b = max(a * f, 1e-3), max(b * f, 1e-6)
    return rows, s, a, b


def rates_market(repo: SQLiteRepository, market_id: str, now: int, days: int = 14,
                 min_rate: float | None = None) -> dict[str, float]:
    """{item_key: units_per_day} for every item of a house: estimate_market's mean only, without the
    80% range (two Gamma quantiles per item), for callers that only rank items by it (market/impact.py).
    min_rate: leave out the items whose rate is surely below it (the middle estimate never exceeds the
    posterior mean s*a/b, so those need no quantile: GB-048, most of a house's items)."""
    today = epoch_day(now)
    by: dict[str, list] = {}
    # Perf (2026-12): most of a house's items had no sale seen. With min_rate >= NO_SALE_CEILING such an item
    # can't reach it, so the database leaves it out (exact, not an estimate): with every row's sales_est 0 the
    # posterior is a = PRIOR_A*D0, b = PRIOR_A*D0 + sum(w*span*D), so the rate <= PRIOR_A/(PRIOR_A + sum(w*span_d)).
    # Every row with pairs > 0 has w >= 0.5, and every row's span >= 30 min, so the rate <= 0.1/(0.1+0.0104) =
    # 0.906 < NO_SALE_CEILING. Rows with pairs = 0 (w = 0) or a shorter span keep the item in.
    skip_quiet = min_rate is not None and min_rate >= NO_SALE_CEILING
    sql = f"""SELECT item_key, day, source, {', '.join(FIELDS)} FROM demand2_daily
              WHERE market_id=? AND day BETWEEN ? AND ?"""
    args: tuple = (market_id, today - days, today)
    if skip_quiet:
        sql += """ AND item_key IN (SELECT item_key FROM demand2_daily WHERE market_id=? AND day BETWEEN ? AND ?
                                    GROUP BY item_key HAVING MAX(sales_est) > 0 OR MIN(pairs) = 0 OR MIN(span_ms) < 1800000)"""
        args += (market_id, today - days, today)
    for r in repo.query(sql, args):
        by.setdefault(r["item_key"], []).append(r)
    out = {}
    for k, rows in by.items():
        post = _posterior(_best_per_day(rows), today)
        if post is not None:
            _r, s, a, b = post
            if min_rate is not None and s * a / b < min_rate:
                continue
            out[k] = round(_middle(s, a, b), 1)
    return out


def _middle(s: float, a: float, b: float) -> float:
    """The middle estimate of units a day (GB-065): the posterior mean s*a/b, or with a Gamma shape under 1 (the
    mean then lies outside the 80% range) the posterior median. One rule for from_rows and rates_market."""
    return s * gamma_quantile(a, 0.5) / b if a < 1 else s * a / b


def from_rows(rows: list[dict], today: int) -> dict | None:
    post = _posterior(rows, today)
    if post is None:
        return None
    rows, s, a, b = post
    mean = s * a / b
    q_lo, q_hi = _gamma_q(a, -Z80), _gamma_q(a, Z80)    # each once (they were computed twice more for `ratio`)
    lo = s * q_lo / b
    # The estimate leans low (sales never seen between snapshots; the cancel weights), so the top of
    # the range also allows for half of what could have been sales (sales_hi): honest, not tight.
    span_all = sum(r["span_ms"] for r in rows) / DAY_MS
    hi_rate = sum(r["sales_hi"] for r in rows) / span_all if span_all else mean
    hi_mid = max(mean, (mean + hi_rate) / 2)
    hi = (s * q_hi / b) * (hi_mid / mean if mean > 0 else 1)
    span = sum(r["span_ms"] for r in rows)
    pairs = sum(r["pairs"] for r in rows)
    rough = sum(r["rough_pairs"] for r in rows)
    span_d = span / DAY_MS
    avg_gap_h = span / pairs / 3_600_000 if pairs else None
    max_gap_h = max(r["max_gap_ms"] for r in rows) / 3_600_000
    week = [r for r in rows if r["day"] > today - 7]
    week_h = sum(r["span_ms"] for r in week) / 3_600_000
    ratio = q_hi / q_lo if q_lo > 0 else float("inf")   # sampling noise only
    if week_h >= 36 and (avg_gap_h or 99) <= 2.2 and ratio <= 2.5:
        label = "good"
    elif week_h >= 12 and (avg_gap_h or 99) <= 6.5:
        label = "rough"
    else:
        label = "poor"
    sold_units = sum(r["sales_est"] for r in rows)
    certain = sum(r["sales_lo"] for r in rows) / span_d if span_d else None
    # GB-065: with no sale seen, the rate is the prior alone (a = b = 0.1, ~1 buy a day): say so, and don't
    # hand the prior's mean (0.7/day after an hour) to sell-through as a middle estimate. With a Gamma shape
    # under 1 the mean sits outside the 80% range, so the middle estimate is the posterior median, which
    # always lies inside [lo80, hi80].
    prior_only = sold_units <= 0
    mid = _middle(s, a, b)
    return {"units_per_day": round(mid, 1), "lo80": round(lo, 1), "hi80": round(max(hi, mid), 1),
            "prior_only": prior_only, "mean_per_day": round(mean, 1),
            "sizing_per_day": round(lo, 1),
            "certain_per_day": round(certain, 1) if certain is not None else None,
            "turnover_per_day": round(sum(r["sales_hi"] for r in rows) / span_d, 1) if span_d else None,
            "cancels_per_day": round(sum(r["cancels"] for r in rows) / span_d, 1) if span_d else None,
            "cleared_price": round(sum(r["sold_value"] for r in rows) / sold_units) if sold_units > 0 else None,
            "label": label, "method": "lifecycle_v2", "snapshots": pairs + 1, "span_days": round(span_d, 2),
            "coverage": {"hours": round(span / 3_600_000, 1), "pairs": pairs, "rough_pairs": rough,
                         "avg_gap_h": round(avg_gap_h, 1) if avg_gap_h else None, "max_gap_h": round(max_gap_h, 1)},
            "caveat": (f"estimated sales from {pairs} snapshot pair(s) over {span / 3_600_000:.0f} h "
                       f"(gaps ~{(avg_gap_h or 0):.1f} h): bought-out units and listings gone before they could expire, "
                       "weighted for cancels; 80% range shown")}


def level(d: dict | None) -> str:
    """One scale everywhere (flips, Neutral/Faction, crafting, swing)."""
    if not d or d.get("units_per_day") is None:
        return "unknown"
    if d.get("prior_only"):
        return "none seen"                   # no sale seen: the prior is not demand (GB-065)
    u = d["units_per_day"]
    return "high" if u >= 50 else "medium" if u >= 5 else "low" if u > 0.2 else "none seen"


def sizing(d: dict | None) -> float | None:
    """Units a day to size purchases/crafts on: the low end of the 80% range (None if unknown)."""
    if not d:
        return None
    v = d.get("sizing_per_day", d.get("units_per_day"))
    return v

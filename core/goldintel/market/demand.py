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
_FIELDS_SQL = ", ".join(FIELDS)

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
# Relisting churn (2026-12, docs/DEMAND_MODEL.md). A listing that is cancelled and posted again looks like a sale:
# the old auction id is gone and a new one appears. Matching "gone" to "new at a similar price" does not separate
# the two on real data (the match rate of a time-shifted placebo is as high), so nothing is subtracted on that
# basis. Instead an estimate is marked CHURN SUSPECT by a stated plausibility rule, for single-unit auctions only
# (gear and other non-stacking items: commodities have the "cheaper unit stayed" proof in lifecycle.py):
#   the estimated sales a day are CHURN_MIN_RATE or more AND at least CHURN_TURNOVER times the units usually
#   listed (the whole listed book would sell that many times a day), and the removals could have been relists
#   (where supply flow is known, at least CHURN_MIN_REPLACED of the removed auctions were replaced by new postings).
# A suspect estimate keeps its middle (units_per_day) but: its trust label drops one step, `sales_adj` is the rate
# capped at CHURN_TURNOVER x the listed units (an ASSUMED ceiling, not a measurement), `sales_adj_lo` the low end
# scaled the same way, and the sizing rate is lowered to it. Nothing here ever raises a number.
CHURN_MIN_RATE = 2.0
CHURN_TURNOVER = 2.0
CHURN_MIN_REPLACED = 0.5
CHURN_MIN_GONE = 5           # removed whole auctions before the replaced share says anything
LABEL_DOWN = {"good": "rough", "rough": "poor", "poor": "poor"}
# Third-party sales figures (2026-12, sources/external_sales.py, docs/EXTERNAL_SALES.md), read-time and only while a
# source is on and the setting demand.external is not off. TSM's sold_per_day counts sales TSM users recorded: a
# sample (not a census) but sales, never cancels or expiries. How a per-HOUSE figure (Umbral) enters an estimate
# (0.26.0 review H1-H3, M1):
#   * a figure under EXTERNAL_ZERO a day is "TSM users recorded no sales": evidence only (caveat external_none_recorded).
#     It never becomes the rate, never creates an estimate and is never a prior. 0.05 a day is under one recorded sale
#     in 20 days: in a sample that misses every seller without TSM, that says "too few TSM sellers", not "no demand";
#   * own estimate and figure 5x or more apart (EXTERNAL_DISAGREE: the figure above 5x the own high end, or under a
#     fifth of the own low end): flagged (caveat external_disagrees, demand_external "flag_house"), never overridden;
#   * own estimate missing, prior-only (no sale seen) or with a sampling range ratio above EXTERNAL_SUBSTITUTE_RATIO:
#     the figure IS the rate (method "external_house", label poor) with an ASSUMED 80% range of EXTERNAL_RANGE x the
#     figure (TSM publishes no range), never below the sales Gold Intel saw for certain (certain_per_day);
#   * otherwise (a measured estimate with a usable range, whatever its label): a weak prior in the Gamma-Poisson
#     filter worth EXTERNAL_PRIOR_DAYS days of snapshot evidence at the external rate, added after the decay. 0.25 day
#     = 6 h: half of the least coverage a "rough" label needs (12 h in a week) and a sixth of a "good" one (36 h). A
#     prior-only estimate never gets the prior (it would turn "no sale seen" into demand while still saying prior-only);
#   * every estimate the figure changed is floored at your own sold units a day at this house (auction_mail sales,
#     same market, same window as the estimate: own_floor): your measured sales stay authoritative;
#   * REGION figures (TSM's region file) never set a house's rate: they only flag an own estimate EXTERNAL_DISAGREE
#     times above or below them (caveat external_disagrees, demand_external "flag"); never a substituted estimate.
# The shared-sales floor is applied after this layer, and sell-through measured on your own auctions (expiry.py) is
# never replaced.
EXTERNAL_PRIOR_DAYS = 0.25
EXTERNAL_RANGE = (0.5, 2.0)
EXTERNAL_DISAGREE = 5.0
EXTERNAL_ZERO = 0.05             # units a day below which a TSM figure means "TSM users recorded no sales" (see above)
# The own estimate's sampling range ratio (q90 / q10 of the posterior) above which TSM's figure replaces it: 3 is past
# the 2.5 a "good" label allows, i.e. a range wide enough that the middle is barely located; a narrower range is
# measured evidence and only takes the weak prior, whatever label the snapshot spacing gave it.
EXTERNAL_SUBSTITUTE_RATIO = 3.0
RELIST_PRICE_BAND = (0.7, 1.0)   # relist_evidence: a new listing at 70-100% of the old price, same quantity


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
    sql = ("SELECT item_key, SUM(units) u, COUNT(*) n FROM community_sales WHERE market_id=? AND day>=? AND day<=? "
           "AND item_key IN (SELECT value FROM json_each(?)) GROUP BY item_key")
    pf = None
    if len(keys) == 1 and market_id:
        # perf (2026-12): one item inside a prefetch scope (the per-item loops) is answered from one read for all
        # of the scope's items: the same per-item sums (integer units), one statement instead of one per item
        from .prefetch import get
        pf = get(repo, market_id, keys[0])
        if pf is not None and pf.today != today:
            pf = None
    try:
        if pf is not None:
            memo = pf.__dict__.setdefault("_shared_floor", {})
            base = keys[0].split('|')[0]
            hit = memo.get(days)
            if hit is None or base not in hit[0]:          # first ask, or the scope grew (scope.add): read again
                ids = {str(k).split('|')[0] for k in pf.keys} | {base}
                got = repo.query(sql, (market_id, today - days, today, _json.dumps(sorted(ids))))
                hit = memo[days] = (ids, {r["item_key"]: r for r in got})
            rows = [hit[1][base]] if base in hit[1] else []
        else:
            rows = repo.query(sql, (market_id, today - days, today, _json.dumps(sorted({k.split('|')[0] for k in keys}))))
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
    # read-only: _best_per_day builds new rows (no copy of the scope's rows per item: perf)
    rows = pf.demand_daily(item_key, day_from, day_to, _FIELDS_SQL, copy=False) if pf is not None else NOT_COVERED
    if rows is not NOT_COVERED:
        return _best_per_day(rows)
    rows = repo.query(f"""SELECT day, source, {', '.join(FIELDS)} FROM demand2_daily
                          WHERE market_id=? AND item_key=? AND day BETWEEN ? AND ?""",
                      (market_id, item_key, day_from, day_to))
    return _best_per_day(rows)


def estimate_market(repo: SQLiteRepository, market_id: str, now: int, days: int = 14,
                    keys: set | None = None, external: bool = True) -> dict[str, dict]:
    """estimate() for every item of a house in one query (the in-game data file). external=False: Gold Intel's own
    inference only, whatever the settings (the in-game data file, the external-sales check)."""
    today = epoch_day(now)
    by: dict[str, list] = {}
    for r in repo.query(f"""SELECT item_key, day, source, {', '.join(FIELDS)} FROM demand2_daily
                            WHERE market_id=? AND day BETWEEN ? AND ?""", (market_id, today - days, today)):
        if keys is None or r["item_key"] in keys:
            by.setdefault(r["item_key"], []).append(r)
    cal = _calibration_info(repo)
    ext = external and _external_on(repo)
    est = {k: e for k, rows in by.items() if (e := _from_rows_cal(_best_per_day(rows), today, cal, ext))}
    missing = None if keys is None else {str(k) for k in keys} - set(est)
    return _finish(repo, market_id, est, today, days, cal, now=now, external=ext, missing=missing)


def _best_per_day(rows) -> list[dict]:
    best: dict[int, dict] = {}
    for r in rows:
        cur = best.get(r["day"])
        key = (r["span_ms"] - r["rough_pairs"] * 3_600_000, r["source"] == "own")
        if cur is None or key > cur["_k"]:
            best[r["day"]] = {**r, "sales_est": round(r["sales_est"], 2), "_k": key}    # a new dict (r is only read)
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


def estimate(repo: SQLiteRepository, market_id: str, item_key: str, now: int, days: int = 14,
             external: bool = True) -> dict | None:
    """external=False: Gold Intel's own inference only, whatever the external-sales settings."""
    today = epoch_day(now)
    cal = _calibration_info(repo)
    ext = external and _external_on(repo)
    d = _from_rows_cal(daily(repo, market_id, item_key, today - days, today), today, cal, ext)
    if d is not None:
        # missing=set(): only this item. The default (None) means "every item with an external figure", which turned
        # each single-item estimate into a whole-house one (thousands of estimates, two bulk reads per 500 keys, per
        # item): with external sales on, the Desk build never finished on a big house (0.26.x). The item's own
        # numbers are the same either way: the other estimates were computed and thrown away.
        _finish(repo, market_id, {item_key: d}, today, days, cal, now=now, external=ext, missing=set())
    elif ext:
        d = _finish(repo, market_id, {}, today, days, cal, now=now, external=True, missing={str(item_key)}).get(str(item_key))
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


_RATE_SQL = ("SELECT item_key, day, source, sales_est, partial, early, events, span_ms, pairs, rough_pairs "
             "FROM demand2_daily WHERE market_id=? AND day BETWEEN ? AND ? ORDER BY item_key, day, source")


def rates_market(repo: SQLiteRepository, market_id: str, now: int, days: int = 14,
                 min_rate: float | None = None) -> dict[str, float]:
    """{item_key: units_per_day} for every item of a house: estimate_market's mean only, without the
    80% range (two Gamma quantiles per item), for callers that only rank items by it (market/impact.py).
    min_rate: leave out the items whose rate is surely below it (the middle estimate never exceeds the
    posterior mean s*a/b, so those need no quantile: GB-048, most of a house's items).

    Perf (2026-12, P-1): one scan of the house's rows as plain tuples of the nine columns the rate needs, the
    quiet-item rule applied in Python (the same rule the SQL subquery applied), _best_per_day and _posterior
    done on the tuples with the same arithmetic in the same order: the same numbers as _rates_market_rows
    (tests/test_perf_budget.py compares them). Calibrated shared days (a measured near weight below the default)
    go through the row-dict path."""
    cal = _calibration_info(repo)
    if cal.get("shared_factor", 1.0) < 1.0 or getattr(repo, "conn", None) is None:
        return _rates_market_rows(repo, market_id, now, days, min_rate)
    today = epoch_day(now)
    skip_quiet = min_rate is not None and min_rate >= NO_SALE_CEILING
    cur = repo.conn.cursor()
    cur.row_factory = None
    out: dict[str, float] = {}
    group: list[tuple] = []
    gkey = None
    for row in _rate_pages(cur, market_id, today - days, today):
        if row[0] != gkey:
            if group:
                _rate_into(out, gkey, group, today, skip_quiet, min_rate)
            gkey, group = row[0], []
        group.append(row)
    if group:
        _rate_into(out, gkey, group, today, skip_quiet, min_rate)
    return out


RATE_PAGE = 50_000            # rows per statement of rates_market's scan (each page fetched whole: perf pass 3)
_RATE_PAGE_SQL = ("SELECT item_key, day, source, sales_est, partial, early, events, span_ms, pairs, rough_pairs "
                  "FROM demand2_daily WHERE market_id=? AND item_key>? AND day BETWEEN ? AND ? "
                  "ORDER BY item_key, day, source LIMIT ?")


def _rate_pages(cur, market_id: str, day_from: int, day_to: int):
    """_RATE_SQL's rows, in its order, read RATE_PAGE rows per statement along the primary key (market_id, item_key,
    day, source) and fetched whole, each page ending at a whole item: no read stays open while the rates are worked
    out (the scan of a large house held one read ~1 s and kept the WAL from being checkpointed meanwhile)."""
    after = None
    while True:
        rows = (cur.execute(_RATE_SQL + " LIMIT ?", (market_id, day_from, day_to, RATE_PAGE)) if after is None else
                cur.execute(_RATE_PAGE_SQL, (market_id, after, day_from, day_to, RATE_PAGE))).fetchall()
        if len(rows) < RATE_PAGE:
            yield from rows
            return
        last = rows[-1][0]
        cut = len(rows)
        while cut and rows[cut - 1][0] == last:
            cut -= 1                               # the last item may go on in the next page: read it there whole
        if cut == 0:                               # one item fills a page: read that item alone
            rows = cur.execute(_RATE_SQL.replace("day BETWEEN", "item_key=? AND day BETWEEN"),
                               (market_id, last, day_from, day_to)).fetchall()
            cut = len(rows)
        yield from rows[:cut]
        after = rows[cut - 1][0]


def _rate_into(out: dict, key, rows: list[tuple], today: int, skip_quiet: bool, min_rate: float | None) -> None:
    """rates_market for one item's rows (item_key, day, source, sales_est, partial, early, events, span_ms, pairs,
    rough_pairs), ordered by day and source: _best_per_day + _posterior + _middle on tuples."""
    if skip_quiet and not any(r[3] > 0 or r[8] == 0 or r[7] < 1_800_000 for r in rows):
        return
    best: dict[int, tuple] = {}
    for r in rows:
        k = (r[7] - r[9] * 3_600_000, r[2] == "own")
        cur = best.get(r[1])
        if cur is None or k > cur[0]:
            best[r[1]] = (k, r)
    sel = [best[d][1] for d in sorted(best)]
    sel = [r for r in sel if r[8] or 0]
    if not sel:
        return
    units = sum(r[4] + r[5] for r in sel)
    events = sum(r[6] for r in sel)
    s = max(1.0, units / events) if events else 1.0
    a, b = PRIOR_A, PRIOR_B
    last: int | None = None
    for r in sel:
        if last is not None:
            f = DECAY ** (r[1] - last)
            a, b = a * f, b * f
        w = 1 - 0.5 * (r[9] / r[8]) if r[8] else 0
        a += w * round(r[3], 2) / s
        b += w * r[7] / DAY_MS
        last = r[1]
    assert last is not None                            # sel is not empty
    f = DECAY ** (today - last)
    a, b = max(a * f, 1e-3), max(b * f, 1e-6)
    if min_rate is not None and s * a / b < min_rate:
        return
    out[key] = round(_middle(s, a, b), 1)


def _rates_market_rows(repo: SQLiteRepository, market_id: str, now: int, days: int = 14,
                       min_rate: float | None = None) -> dict[str, float]:
    """rates_market on row dicts (the original implementation): calibrated shared days, and the reference the
    tuple path is tested against."""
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
    cal = _calibration_info(repo)
    for k, rows in by.items():
        post = _posterior(_calibrate_rows(_best_per_day(rows), cal), today)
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
    """The estimate from daily rows, with the confidence report (annotate)."""
    return annotate(_from_rows(rows, today))


def _from_rows(rows: list[dict], today: int) -> dict | None:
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
    removed = {f: sum(_get(r, f) or 0 for r in rows) for f in ("partial", "early", "ambiguous", "cancels")}
    # why the label is what it is (the first reason is the one explain() says)
    why = []
    if week_h < (36 if label != "poor" else 12):
        why.append(f"only {week_h:.0f} h of snapshots in the last 7 days")
    if (avg_gap_h or 99) > (2.2 if label != "poor" else 6.5):
        why.append(f"snapshots about {(avg_gap_h or 0):.1f} h apart (up to {max_gap_h:.0f} h)")
    if label == "rough" and not why:
        why.append("few sales seen, so the range is wide")
    if label == "good":
        why = [f"about hourly snapshots over {week_h:.0f} h this week"]
    elif not why:
        why.append(f"only {week_h:.0f} h of snapshots in the last 7 days")
    d = _from_rows_dict(mid, lo, hi, prior_only, mean, certain, rows, span_d, sold_units, label, pairs, span, rough,
                        avg_gap_h, max_gap_h)
    d.update({"units_per_buy": round(s, 2), "removed": removed, "range_ratio": round(ratio, 2) if ratio != float("inf") else None,
              "week_hours": round(week_h, 1), "trust_why": why,
              "sources": {"own_days": sum(1 for r in rows if _get(r, "source") == "own"),
                          "shared_days": sum(1 for r in rows if _get(r, "source") == "repo")}})
    return d


def _get(r, k):
    try:
        return r[k]
    except (KeyError, IndexError):
        return None


def _from_rows_dict(mid, lo, hi, prior_only, mean, certain, rows, span_d, sold_units, label, pairs, span, rough,
                    avg_gap_h, max_gap_h) -> dict:
    """The estimate's keys as they were before the confidence report (2026-12): unchanged."""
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


# ── confidence report: trust, range, basis, caveats (2026-12) ─────────────────────────────────────────────
CAVEAT_TEXT = {
    "includes_cancels": "counts listings that left the auction house: cancellations look like sales and are only "
                        "weighted out, not removed",
    "prior_only": "no sale has been seen: the number is an upper guide from how long the item was watched, not demand",
    "mostly_ambiguous": "most of the listings that left could also have expired",
    "wide_range": "few sales seen, so the 80% range is wide",
    "upper_bound": "an upper bound: listings gone between full scans (sold, cancelled, expired or relisted)",
    "unknown": "no sales estimate",
}
MOSTLY_AMBIGUOUS = 0.6       # share of the removed units that could also have expired


def annotate(d: dict | None) -> dict | None:
    """Add the confidence report to an estimate, in place (idempotent; existing keys are never changed):
      trust           the label (good / rough / poor / unknown), after any caveat that lowered it
      range80         [low, high] of the 80% range (None when unknown)
      basis           one sentence: what the number rests on
      coverage_hours  hours of snapshot pairs behind it
      caveats         [{code, text}]: everything that limits the number, in one list (the codes are stable)
    Works on every estimate the app makes: lifecycle_v2, scan_churn_upper_bound and "unavailable"."""
    if d is None:
        return None
    method = d.get("method")
    cav: list[dict] = []

    def add(code: str, text: str | None = None) -> None:
        if not any(c["code"] == code for c in cav):
            cav.append({"code": code, "text": text or CAVEAT_TEXT[code]})
    if d.get("units_per_day") is None:
        add("unknown", d.get("caveat") or CAVEAT_TEXT["unknown"])
    elif method == "scan_churn_upper_bound":
        add("upper_bound")
    elif method == "external_house":
        add("external_house", d.get("caveat") or "TSM users' recorded sales at this house (via Umbral Market)")
        _annotate_common(d, add)
    else:
        if d.get("prior_only"):
            add("prior_only")
        add("includes_cancels")
        why = [w for w in d.get("trust_why") or [] if w != "relisting suspected"]
        if d.get("label_before_caveats", d.get("label")) in ("rough", "poor") and why:
            add("coverage", "; ".join(why))
        rm = d.get("removed") or {}
        tot = (rm.get("partial") or 0) + (rm.get("early") or 0) + (rm.get("ambiguous") or 0)
        if tot and (rm.get("ambiguous") or 0) / tot >= MOSTLY_AMBIGUOUS:
            add("mostly_ambiguous")
        if d.get("range_ratio") is None or d["range_ratio"] > 2.5:
            if not d.get("prior_only"):
                add("wide_range")
        ch = d.get("churn") or {}
        if d.get("churn_suspect"):
            add("churn_suspect", ch.get("text") or "relisting suspected")
        eu = d.get("external_use") or {}
        if eu.get("mode") == "prior":
            add("external_prior", f"blended with TSM users' recorded sales at this house ({eu.get('rate'):g} a day, "
                                  f"via Umbral Market) as a weak prior worth {EXTERNAL_PRIOR_DAYS * 24:g} h of snapshots")
        _annotate_common(d, add)
    d["caveats"] = cav
    d["trust"] = d.get("label") or "unknown"
    lo, hi = d.get("lo80"), d.get("hi80")
    d["range80"] = [lo, hi] if lo is not None and hi is not None else None
    d["basis"] = d.get("caveat")
    cov = d.get("coverage") or {}
    d["coverage_hours"] = cov.get("hours") if cov else (round(d["span_days"] * 24, 1) if d.get("span_days") else None)
    d.setdefault("calibrated", False)
    return d


def _annotate_common(d: dict, add) -> None:
    texts = [c.get("text") for c in (d.get("external_house_check"), d.get("external_check"))
             if c and c.get("flag") and c.get("text")]
    if texts:
        add("external_disagrees", "; ".join(texts))
    xz = d.get("external_zero") or {}
    if xz:
        add("external_none_recorded",
            f"TSM users recorded no sales of this item at this house ({xz.get('sold_per_day'):g} a day, via Umbral "
            "Market): evidence only, not used as a rate (their sample can simply miss its sellers)")
    of = d.get("own_floor") or {}
    if of.get("raised"):
        add("own_floor", f"at least {of['per_day']:g}/day: you sold {of['units']} at this house in the last "
                         f"{of['days']} days (your sale mails)")
    if d.get("shared_floor"):
        sf = d["shared_floor"]
        add("shared_floor", f"at least {sf['per_day']}/day: players who share their sales sold that much "
                            f"({sf['days']} day(s))")
    cal = d.get("calibration") or {}
    if cal.get("note"):
        add("calibration", cal["note"])
    sb = d.get("share_basis") or {}
    if sb and sb.get("source") != "yours":
        add("share_assumed", f"your share of these sales is assumed ({sb.get('label')}), not measured")


def _num(x: float) -> str:
    return f"{x:.0f}" if x >= 10 or float(x).is_integer() else f"{x:.1f}"


def explain(d: dict | None) -> str:
    """One plain sentence for the UI and the advisor, e.g.
    "about 12 a day (80% range 7-19), rough: snapshots about 3.0 h apart (up to 6 h); includes cancellations".
    Never states more than the estimate carries: unknown stays "unknown" with the reason."""
    if not d or d.get("units_per_day") is None:
        return "sales a day unknown: " + ((d or {}).get("caveat") or "no snapshots to estimate from")
    if "caveats" not in d:
        d = annotate(dict(d)) or d
    codes = {c["code"]: c["text"] for c in d.get("caveats") or []}
    trust = d.get("trust") or d.get("label") or "unknown"
    if d.get("method") == "scan_churn_upper_bound":
        return (f"at most about {_num(d['units_per_day'])} a day, {trust}: listings gone between your full scans "
                "(sold, cancelled, expired or relisted)")
    of = d.get("own_floor") or {}
    floor_note = f"; raised to {_num(of['per_day'])} a day by your own sales here" if of.get("raised") else ""
    if d.get("method") == "external_house":
        lo, hi = d.get("lo80"), d.get("hi80")
        r = (d.get("external_use") or {}).get("rate")
        if of.get("raised") and r is not None and of["per_day"] > float(r):
            return (f"at least {_num(of['per_day'])} a day: your own sales here ({of['units']} in {of['days']} days); "
                    f"TSM users' recorded sales at this house say {_num(float(r))} (via Umbral Market), {trust}: Gold "
                    f"Intel's own estimate is " + _own_state(d.get("before_external")))
        return (f"about {_num(d['units_per_day'])} a day from TSM users' recorded sales at this house (via Umbral "
                f"Market; assumed range {_num(lo or 0)}-{_num(hi or 0)}), {trust}: Gold Intel's own estimate is "
                + _own_state(d.get("before_external")) + floor_note)
    lo, hi = d.get("lo80"), d.get("hi80")
    rng = f" (80% range {_num(lo)}-{_num(hi)})" if lo is not None and hi is not None else ""
    if d.get("prior_only"):
        head = f"no sale seen in {_num(d.get('coverage_hours') or 0)} h of snapshots (likely under {_num(hi or 0)} a day)"
    else:
        head = f"about {_num(d['units_per_day'])} a day{rng}"
    why = next((w for w in d.get("trust_why") or [] if w != "relisting suspected"), None)
    if "churn_suspect" in codes:
        adj = d.get("sales_adj")
        tail = [f"{trust}: relisting suspected" + (f", more likely {_num(adj)} a day or fewer" if adj is not None else "")]
        if why and d.get("label_before_caveats") != "good":
            tail.append(why)
    else:
        tail = [f"{trust}: {why}" if why else trust]
    if not d.get("prior_only"):
        tail.append("includes cancellations")
    if d.get("calibrated"):
        tail.append("calibrated on your own auctions")
    if (d.get("external_use") or {}).get("mode") == "prior":
        tail.append("with TSM's per-house sales as a weak prior")
    if (d.get("external_house_check") or {}).get("flag"):
        hc = d["external_house_check"]
        tail.append(f"TSM's per-house figure ({_num(hc['house_sold_per_day'])} a day) is far {hc['side']} this range")
    if (d.get("external_check") or {}).get("flag"):
        tail.append(f"{(d.get('external_check') or {}).get('ratio')}x TSM's region figure")
    if "external_none_recorded" in codes:
        tail.append("TSM users recorded no sales here")
    return head + ", " + "; ".join(tail) + floor_note


# ── relisting churn ───────────────────────────────────────────────────────────────────────────────────────
def churn_check(d: dict | None, listed_units: float | None, replaced_share: float | None = None) -> dict | None:
    """The plausibility rule for relisting churn (see CHURN_* above). None when it can't be judged: no estimate,
    no sale seen, stackable auctions, or the units listed are unknown (unknown is not zero).
    replaced_share: of the whole auctions removed, the share replaced by new postings (flow.replaced_share);
    None when supply flow isn't recorded for the item (then that condition is not applied)."""
    if not d or d.get("method") != "lifecycle_v2" or d.get("prior_only") or not d.get("units_per_day"):
        return None
    if (d.get("units_per_buy") or 0) != 1 or ((d.get("removed") or {}).get("partial") or 0) > 0:
        return None                                   # stackable (commodity) auctions: lifecycle's own cancel proof
    if not listed_units or listed_units <= 0:
        return None
    rate = d["units_per_day"]
    turnover = rate / listed_units
    could_relist = replaced_share is None or replaced_share >= CHURN_MIN_REPLACED
    suspect = rate >= CHURN_MIN_RATE and turnover >= CHURN_TURNOVER and could_relist
    out = {"suspect": suspect, "turnover_per_day": round(turnover, 2), "listed_units": round(listed_units, 1),
           "replaced_share": round(replaced_share, 3) if replaced_share is not None else None,
           "rule": (f"single-unit auctions, {CHURN_MIN_RATE:g}+ estimated sales a day, at least {CHURN_TURNOVER:g}x the "
                    f"units usually listed, and {CHURN_MIN_REPLACED:.0%}+ of removed auctions replaced by new postings "
                    "(where supply flow is recorded)")}
    if suspect:
        out["text"] = (f"relisting suspected: {_num(rate)} estimated sales a day against {_num(listed_units)} usually listed "
                       f"(the whole book {turnover:.1f}x a day)"
                       + (f", and {replaced_share:.0%} of removed auctions were replaced by new postings"
                          if replaced_share is not None else "")
                       + "; cancel-and-relist looks the same as a sale in Blizzard's data")
    return out


def apply_churn(d: dict, chk: dict | None) -> dict:
    """Write the churn verdict on an estimate. Not suspect (or not judged): `sales_adj` / `sales_adj_lo` are the
    estimate's own middle and low end. Suspect: the label drops one step; sales_adj = min(units_per_day,
    CHURN_TURNOVER x listed units), sales_adj_lo = the low end scaled by the same factor; neither below what
    players who share their sales certainly sold (shared_floor); the sizing rate is lowered to sales_adj_lo.
    relist_share stays None: the share of removals that were relists is NOT measurable from the stored data;
    relist_share_max is its upper bound where supply flow is recorded (replaced removals / removals)."""
    d["churn"] = chk
    d["churn_suspect"] = bool(chk and chk.get("suspect"))
    d["relist_share"] = None
    d["relist_share_max"] = (chk or {}).get("replaced_share")
    mid, lo = d.get("units_per_day"), d.get("lo80")
    d["sales_adj"], d["sales_adj_lo"] = mid, lo
    if chk is None or not d["churn_suspect"] or not mid:
        return d
    floor = (d.get("shared_floor") or {}).get("per_day") or 0.0
    cap = max(floor, CHURN_TURNOVER * chk["listed_units"])
    adj = min(mid, round(cap, 1))
    f = adj / mid
    adj_lo = min(lo, max(floor, round(lo * f, 1))) if lo is not None else None
    d["sales_adj"], d["sales_adj_lo"] = adj, adj_lo
    if adj_lo is not None and d.get("sizing_per_day") is not None:
        d["sizing_per_day"] = min(d["sizing_per_day"], adj_lo)
    if "label_before_caveats" not in d:
        d["label_before_caveats"] = d.get("label")
        d["label"] = LABEL_DOWN.get(d.get("label") or "", d.get("label"))
        d["trust_why"] = ["relisting suspected"] + list(d.get("trust_why") or [])
        if d.get("caveat"):
            d["caveat"] += "; " + chk["text"]
    return d


def _read_book(repo: SQLiteRepository, market_id: str, keys: list[str], day_from: int, day_to: int) -> dict:
    """{item_key: {"listed": mean units listed per snapshot over the days with a daily price row, "replaced": share
    of removed whole auctions replaced by new postings (supply flow), or None}}. Items without a daily row are
    left out (unknown, not zero)."""
    out: dict[str, dict] = {}
    for i in range(0, len(keys), 500):
        ch = keys[i:i + 500]
        marks = ",".join("?" * len(ch))
        for k, units, n in repo.conn.execute(
                f"SELECT item_key, AVG(units_listed), COUNT(*) FROM price_daily WHERE market_id=? AND item_key IN "
                f"({marks}) AND day BETWEEN ? AND ? GROUP BY item_key", (market_id, *ch, day_from, day_to)):
            if n and units is not None:
                out[k] = {"listed": float(units), "replaced": None}
        try:
            rows = repo.conn.execute(
                f"SELECT item_key, SUM(MIN(new_units, gone_units)), SUM(gone_units) FROM supply_flow_daily WHERE "
                f"market_id=? AND item_key IN ({marks}) AND day BETWEEN ? AND ? GROUP BY item_key",
                (market_id, *ch, day_from, day_to)).fetchall()
        except Exception as exc:  # noqa: BLE001 - an older database without supply flow: the share is unknown
            log.debug("demand: supply flow unreadable: %s", exc)
            rows = []
        for k, rep, gone in rows:
            if k in out and gone and gone >= CHURN_MIN_GONE:
                out[k]["replaced"] = rep / gone
    return out


def _churn_candidate(d: dict | None) -> bool:
    return bool(d and d.get("method") == "lifecycle_v2" and not d.get("prior_only")
                and (d.get("units_per_day") or 0) >= CHURN_MIN_RATE and (d.get("units_per_buy") or 0) == 1
                and not ((d.get("removed") or {}).get("partial") or 0))


def _with_churn(repo: SQLiteRepository, market_id: str, est: dict[str, dict], today: int, days: int) -> dict[str, dict]:
    """churn_check + apply_churn for every estimate: the listed units and the supply flow are read only for the
    estimates the rule can apply to (single-unit auctions at CHURN_MIN_RATE+ a day). A single key inside a
    prefetch scope is answered from one read for all of the scope's keys (no query per item in loops)."""
    todo = [k for k, d in est.items() if _churn_candidate(d)]
    book: dict[str, dict] = {}
    if todo and market_id:
        try:
            pf = None
            if len(est) == 1:
                from .prefetch import get
                pf = get(repo, market_id, todo[0])
            if pf is not None and pf.today == today:
                memo = pf.__dict__.setdefault("_book", {})
                done = pf.__dict__.setdefault("_book_done", {})
                if done.get(todo[0]) != days:
                    want = [k for k in pf.keys if done.get(k) != days] + ([todo[0]] if todo[0] not in pf.keys else [])
                    for k in want:
                        done[k] = days
                        memo.pop(k, None)
                    memo.update(_read_book(repo, market_id, want, today - days, today))
                book = {todo[0]: memo[todo[0]]} if todo[0] in memo else {}
            else:
                book = _read_book(repo, market_id, todo, today - days, today)
        except Exception as exc:  # noqa: BLE001 - no daily prices (older database): the book is unknown
            log.debug("demand: listed units unreadable: %s", exc)
            book = {}
    for k, d in est.items():
        if d is None:
            continue
        b = book.get(k)
        apply_churn(d, churn_check(d, b["listed"], b["replaced"]) if b else None)
    return est


def relist_evidence(snapshots: list[tuple[int, dict]], item_key: str | None = None) -> dict:
    """What raw snapshots say about cancel-and-relist, for a diagnostic (Item page) and the audit: NOT used to
    change an estimate. snapshots: [(observed_at ms, {auction_ref: (item_key, qty, unit, time_left)})] in time order.
    For each consecutive pair up to lifecycle.MAX_GAP_MS apart: every auction gone at the later snapshot (whole
    auction; early or possibly expired) is matched, one to one, to a NEW auction of the same item and quantity
    priced at RELIST_PRICE_BAND of the old price that appears at that snapshot or the next one (the nearest price
    first). `matched_share` is an UPPER BOUND on the relisted share: another seller's posting matches as well.
    On real data a time-shifted placebo matches about as often (docs/DEMAND_MODEL.md), so the share proves
    nothing by itself; 0 matched does show the removals were not relists at a similar or lower price."""
    from .lifecycle import MAX_GAP_MS
    gone_n = gone_units = matched_n = matched_units = pairs = 0
    lo_band, hi_band = RELIST_PRICE_BAND
    seen: set = set()
    for i in range(len(snapshots) - 1):
        (t0, before), (t1, after) = snapshots[i], snapshots[i + 1]
        seen |= set(before)
        if t1 - t0 <= 0 or t1 - t0 > MAX_GAP_MS:
            continue
        pairs += 1
        later = snapshots[i + 2][1] if i + 2 < len(snapshots) and snapshots[i + 2][0] - t1 <= MAX_GAP_MS else {}
        pools: list[dict] = []
        for snap, skip in ((after, seen), (later, seen | set(after))):
            pool: dict = {}
            for ref, (key, qty, unit, _tl) in snap.items():
                if ref not in skip and unit and (item_key is None or key == item_key):
                    pool.setdefault((key, qty), []).append([unit, ref])
            pools.append(pool)
        used: set = set()
        gone = [(key, qty, unit) for ref, (key, qty, unit, _tl) in before.items()
                if ref not in after and unit and (item_key is None or key == item_key)]
        for key, qty, unit in sorted(gone, key=lambda g: -g[2]):
            gone_n += 1
            gone_units += qty
            best = None
            for pool in pools:
                for cand in pool.get((key, qty), ()):
                    if cand[1] in used or not (lo_band * unit <= cand[0] <= hi_band * unit):
                        continue
                    if best is None or unit - cand[0] < best[0]:
                        best = (unit - cand[0], cand[1])
                if best is not None:
                    break
            if best is not None:
                used.add(best[1])
                matched_n += 1
                matched_units += qty
    return {"pairs": pairs, "gone_auctions": gone_n, "gone_units": gone_units, "matched_auctions": matched_n,
            "matched_units": matched_units,
            "matched_share": round(matched_units / gone_units, 3) if gone_units else None,
            "upper_bound": True, "estimate": True,
            "basis": (f"auctions gone between consecutive snapshots, matched one to one to a new auction of the same "
                      f"item and quantity at {lo_band:.0%}-{hi_band:.0%} of the old price in the same or the next "
                      "snapshot; an upper bound on relists (other sellers' postings match too)")}


# ── calibration on the user's own outcomes, at read time ──────────────────────────────────────────────────
def _calibration_info(repo: SQLiteRepository) -> dict:
    """{band: {w, default, n, measured, source}} + the factor for shared-data days, memoised a few seconds."""
    import time
    memo = repo.__dict__.get("_demand_cal_memo")
    mono = time.monotonic()
    if memo is not None and mono - memo[0] < 5.0:
        return memo[1]
    from .calibration import factors
    out = factors(repo)
    repo.__dict__["_demand_cal_memo"] = (mono, out)
    return out


def _calibrate_rows(rows: list[dict], cal: dict) -> list[dict]:
    """Shared-data days (source 'repo') are classified with the DEFAULT weights; your own days already carry the
    weights measured on your auctions (record_pair). Once the near-floor weight is measured (calibration.MIN_BAND_N
    labelled auctions) and is LOWER than the default, the shared days of a single-unit item are scaled by
    measured / default: every counted removal of such an item was weighted by it. Only downward (a higher measured
    weight leaves shared days as they are), and never for stackables, whose bought-out units and buy-frontier
    removals do not carry the weight. With no measured weight the rows are returned untouched."""
    f = cal.get("shared_factor", 1.0)
    if f >= 1.0 or not rows:
        return rows
    if any((r["partial"] or 0) > 0 or (r["events"] or 0) != (r["early"] or 0) for r in rows):
        return rows
    out = []
    for r in rows:
        if _get(r, "source") == "repo" and r["sales_est"]:
            r = {**dict(r), "sales_est": round(r["sales_est"] * f, 2), "sold_value": round(r["sold_value"] * f),
                 "_cal": f}
        out.append(r)
    return out


def _with_calibration(repo: SQLiteRepository, est: dict[str, dict], cal: dict) -> dict[str, dict]:
    """`calibrated` (true only when a weight or the share measured on your own auctions is IN the number) and
    `calibration`: the weights in use with their sample counts, how many days carry them, the share's samples."""
    from .calibration import MIN_BAND_N, MIN_SHARE_AUCTIONS, MIN_SHARE_LISTED_H
    bands = cal["bands"]
    measured = any(b["measured"] for b in bands.values())
    for d in est.values():
        if d is None:
            continue
        src = d.get("sources") or {}
        scaled = d.get("_cal_days", 0)
        in_number = measured and ((src.get("own_days") or 0) > 0 or scaled > 0)
        sb = d.get("share_basis") or {}
        share_measured = sb.get("source") == "yours"
        note = None
        if measured and not in_number:
            note = ("your measured cancel weights are not in this number: it rests on shared-data days, classified "
                    "with the default weights")
        d["calibration"] = {
            "weights": bands, "min_band_n": MIN_BAND_N,       # shared between estimates: read only
            "weights_in_number": in_number, "own_days": src.get("own_days") or 0,
            "shared_days": src.get("shared_days") or 0, "shared_days_scaled": scaled,
            "shared_factor": round(cal["shared_factor"], 4) if scaled else None,
            "share": {"measured": share_measured, "auctions": sb.get("auctions") or 0,
                      "listed_h": sb.get("listed_h") or 0.0, "min_auctions": MIN_SHARE_AUCTIONS,
                      "min_listed_h": MIN_SHARE_LISTED_H},
            "note": note}
        d["calibrated"] = bool(in_number or share_measured)
        d.pop("_cal_days", None)
    return est


def _finish(repo: SQLiteRepository, market_id: str, est: dict[str, dict], today: int, days: int, cal: dict,
            now: int | None = None, external: bool = False, missing: set | None = None) -> dict[str, dict]:
    """The read-time layers, in order: third-party sales (only with `external`: attach, then use as labelled
    evidence; `missing`: keys without an own estimate that may get one from a per-house figure, None = every item
    with one), shared-sales floor (raises), churn (lowers), share, calibration report, then the confidence report
    over the result."""
    if external:
        _with_external(repo, market_id, est, today, now if now is not None else today * DAY_MS + DAY_MS // 2, missing,
                       days)
    for d in est.values():
        if d is not None:
            d.pop("_post", None)
    _with_shared_floor(repo, market_id, est, today, days)
    _with_churn(repo, market_id, est, today, days)
    _with_share(repo, market_id, est, today)
    _with_calibration(repo, est, cal)
    for d in est.values():
        annotate(d)
    return est


def _from_rows_cal(rows: list[dict], today: int, cal: dict, keep_post: bool = False) -> dict | None:
    rows2 = _calibrate_rows(rows, cal)
    d = _from_rows(rows2, today)
    if d is not None and rows2 is not rows:
        d["_cal_days"] = sum(1 for r in rows2 if isinstance(r, dict) and r.get("_cal"))
    if d is not None and keep_post:
        # the posterior behind the numbers, for the external-sales prior (_with_external); popped in _finish
        post = _posterior(rows2, today)
        if post is not None:
            prow, s_, a_, b_ = post
            mean = s_ * a_ / b_
            span_all = sum(r["span_ms"] for r in prow) / DAY_MS
            hi_rate = sum(r["sales_hi"] for r in prow) / span_all if span_all else mean
            hi_mid = max(mean, (mean + hi_rate) / 2)
            d["_post"] = (s_, a_, b_, hi_mid / mean if mean > 0 else 1.0)
    return d


# ── third-party sales (sources/external_sales.py) at read time ──────────────────────────────────────────────
def _external_on(repo: SQLiteRepository) -> bool:
    """A source is on (the layer attaches figures; it uses them as evidence only when demand.external is on too)."""
    try:
        from ..sources.external_read import config
        return bool(config(repo)["any"])
    except Exception:  # noqa: BLE001 - an older database / a stand-in repo: no third-party figures
        return False


def _external_brief(f: dict) -> dict:
    figs = [x for x in (f.get("house"), f.get("region")) if x]
    return {"figures": [{k: x.get(k) for k in ("source", "source_label", "scope", "sold_per_day", "sale_rate",
                                                "avg_sale", "market_value", "age_h", "updated_at", "field_scope")}
                        for x in figs],
            "credits": f.get("credits") or []}


def _external_only(hf: dict) -> dict:
    """An estimate from TSM's per-house sold_per_day alone (no snapshot pair of the item here)."""
    r = float(hf["sold_per_day"])
    lo, hi = round(r * EXTERNAL_RANGE[0], 1), round(max(r * EXTERNAL_RANGE[1], r), 1)
    d = {"units_per_day": round(r, 1), "lo80": lo, "hi80": hi, "prior_only": False, "mean_per_day": round(r, 1),
         "sizing_per_day": lo, "certain_per_day": None, "turnover_per_day": None, "cancels_per_day": None,
         "cleared_price": None, "label": "poor", "method": "external_house", "snapshots": 0, "span_days": 0.0,
         "coverage": {"hours": 0.0, "pairs": 0, "rough_pairs": 0, "avg_gap_h": None, "max_gap_h": None},
         "units_per_buy": None, "removed": {}, "range_ratio": round(hi / lo, 2) if lo > 0 else None,
         "week_hours": 0.0, "sources": {"own_days": 0, "shared_days": 0},
         "trust_why": ["no snapshot pairs of this item here: TSM users' recorded sales at this house stand in"]}
    _external_use(d, hf, "substitute", None)
    return d


def _own_state(before: dict | None) -> str:
    """What Gold Intel's own estimate was, in words, for a substituted one."""
    if not before:
        return "missing"
    if before.get("prior_only"):
        return "no sale seen yet"
    rr = before.get("range_ratio")
    return f"{before.get('label') or 'poor'} with a wide range" + (f" ({rr:g}x)" if rr else "")


def _external_use(d: dict, hf: dict, mode: str, before: dict | None) -> None:
    r = hf["sold_per_day"]
    age = hf.get("age_h")
    basis = "external: TSM via Umbral (house)"
    d["external_use"] = {"mode": mode, "basis": basis, "source": hf.get("source"), "scope": "house", "rate": r,
                         "age_h": age, "prior_days": EXTERNAL_PRIOR_DAYS if mode == "prior" else None,
                         "range_assumed": list(EXTERNAL_RANGE) if mode == "substitute" else None}
    if before is not None:
        d["before_external"] = before
    if mode == "substitute":
        d["caveat"] = (f"{basis}: {r:g} sold a day recorded by TSM users at this house"
                       + (f" ({age:.0f} h old)" if age is not None else "")
                       + f"; Gold Intel's own estimate is {_own_state(before)}; the 80% range is ASSUMED "
                         f"({EXTERNAL_RANGE[0]:g}x-{EXTERNAL_RANGE[1]:g}x), not measured; TSM's figure is a sample of "
                         "its users' sales, not every sale")


def _own_sales(repo: SQLiteRepository, market_id: str, keys: list[str], today: int, days: int) -> dict[str, tuple]:
    """{item_key: (units, per_day)}: YOUR sold units of each item at this house over the estimate's window (auction_mail
    kind 'sale', this market, occurred on days today-days..today), per day over the window (as the shared floor
    counts: the window's total / `days`). Sales that certainly happened at this house: a floor of its sales."""
    ids = sorted({int(k) for k in keys if str(k).isdigit()})
    out: dict[str, tuple] = {}
    if not ids or not market_id:
        return out
    try:
        for i in range(0, len(ids), 500):
            ch = ids[i:i + 500]
            for r in repo.query(
                    f"SELECT item_id, SUM(quantity) u FROM auction_mail WHERE kind='sale' AND market_id=? "
                    f"AND occurred_at>=? AND occurred_at<? AND item_id IN ({','.join('?' * len(ch))}) GROUP BY item_id",
                    (market_id, (today - days) * DAY_MS, (today + 1) * DAY_MS, *ch)):
                if r["u"]:
                    out[str(r["item_id"])] = (int(r["u"]), round(r["u"] / max(1, days), 1))
    except Exception as exc:  # noqa: BLE001 - no mail table (an older database / a stand-in repo): no floor
        log.debug("demand: own sales unreadable: %s", exc)
    return out


def _apply_own_floor(d: dict, units: int, per_day: float, days: int) -> None:
    """Raise an estimate the external layer changed to your own sold units a day (never lowers anything)."""
    d["own_floor"] = {"per_day": per_day, "units": units, "days": days, "raised": False}
    if per_day <= 0:
        return
    if per_day > (d.get("lo80") or 0) or per_day > (d.get("units_per_day") or 0) or per_day > (d.get("sizing_per_day") or 0):
        d["own_floor"]["raised"] = True
        d["lo80"] = max(d.get("lo80") or 0, per_day)
        d["units_per_day"] = max(d.get("units_per_day") or 0, per_day)
        d["mean_per_day"] = max(d.get("mean_per_day") or 0, per_day)
        d["sizing_per_day"] = max(d.get("sizing_per_day") or 0, per_day)
        d["hi80"] = max(d.get("hi80") or 0, d["units_per_day"])
        if d.get("method") == "external_house":
            d["range_ratio"] = round(d["hi80"] / d["lo80"], 2) if d["lo80"] > 0 else None
        d["caveat"] = (d.get("caveat") or "") + (f"; raised to {per_day:g}/day: you sold {units} at this house in the "
                                                 f"last {days} days (your sale mails)")


def _with_external(repo: SQLiteRepository, market_id: str, est: dict[str, dict], today: int, now: int,
                   missing: set | None, days: int = 14) -> None:
    """Attach TSM's figures (`external`) to every estimate that has one and, with demand.external on, use them (see
    EXTERNAL_* above). Never raises: a failure leaves every number as it was."""
    try:
        from ..sources import external_read as xs
        cfg = xs.config(repo)
        if not cfg["any"]:
            return
        keys = [k for k, d in est.items() if d is not None]
        figs = xs.figures(repo, market_id, None if missing is None else keys + sorted(missing), now)
    except Exception as exc:  # noqa: BLE001
        log.warning("demand: external sales unreadable: %s", exc)
        return
    use = cfg["demand"]
    changed: list[str] = []
    for k, f in figs.items():
        hf = f.get("house") if f.get("house") and f["house"].get("sold_per_day") is not None else None
        zero = hf is not None and float(hf["sold_per_day"]) < EXTERNAL_ZERO
        d = est.get(k)
        if d is None:
            # a "no recorded sales" figure never creates an estimate (H1): the item stays unknown
            if use and hf is not None and not zero and (missing is None or k in missing):
                est[k] = d = _external_only(hf)
                d["external"] = _external_brief(f)
                changed.append(k)
            continue
        d["external"] = _external_brief(f)
        if not use:
            continue
        if zero:
            assert hf is not None
            d["external_zero"] = {"sold_per_day": hf["sold_per_day"], "threshold": EXTERNAL_ZERO, "scope": "house",
                                  "source": hf.get("source"), "age_h": hf.get("age_h")}
        elif hf is not None:
            how = _external_mode(d, float(hf["sold_per_day"]))
            if how == "substitute":
                _external_substitute(d, hf)
                changed.append(k)
            elif how == "prior" and d.get("_post"):
                _external_prior(d, hf)
                changed.append(k)
            elif how == "disagree":
                _external_house_check(d, hf)
        rf = f.get("region")
        if rf and rf.get("sold_per_day") is not None and d.get("method") != "external_house":
            _external_region_check(d, rf)          # M6: a substituted estimate is TSM's own figure: nothing to check
    if changed:
        own = _own_sales(repo, market_id, changed, today, days)
        for k in changed:
            if k in own:
                _apply_own_floor(est[k], own[k][0], own[k][1], days)


def _external_mode(d: dict, r: float) -> str:
    """How a usable per-house figure `r` enters own estimate `d`: "substitute" | "prior" | "disagree" (H3, M1)."""
    if d.get("units_per_day") is None:
        return "substitute"
    lo, hi = d.get("lo80"), d.get("hi80")
    if (hi and r >= EXTERNAL_DISAGREE * hi) or (lo and lo > 0 and r <= lo / EXTERNAL_DISAGREE):
        return "disagree"
    rr = d.get("range_ratio")
    if d.get("prior_only") or rr is None or rr > EXTERNAL_SUBSTITUTE_RATIO:
        return "substitute"
    return "prior"


_BEFORE_KEYS = ("units_per_day", "lo80", "hi80", "mean_per_day", "sizing_per_day", "label", "prior_only", "method",
                "range_ratio")


def _external_substitute(d: dict, hf: dict) -> None:
    """Own estimate missing / prior-only / too wide: TSM's per-house figure is the rate; never below the sales seen for
    certain. Labelled poor (an assumed range around a sample)."""
    before = {k: d.get(k) for k in _BEFORE_KEYS}
    r = float(hf["sold_per_day"])
    certain = d.get("certain_per_day") or 0.0
    mid = max(r, certain)
    lo = max(round(r * EXTERNAL_RANGE[0], 1), round(certain, 1))
    hi = round(max(r * EXTERNAL_RANGE[1], mid), 1)
    d.update(units_per_day=round(mid, 1), lo80=lo, hi80=hi, mean_per_day=round(mid, 1), sizing_per_day=lo,
             prior_only=False, method="external_house", label="poor",
             range_ratio=round(hi / lo, 2) if lo > 0 else None)
    if before.get("prior_only"):
        cov = (d.get("coverage") or {}).get("hours")
        why = f"Gold Intel saw no sale of it here in {cov:g} h of snapshots" if cov is not None else \
            "Gold Intel saw no sale of it here"
    else:
        why = f"Gold Intel's own estimate is {_own_state(before)}"
    d["trust_why"] = [why + ": TSM users' recorded sales at this house stand in"] + list(d.get("trust_why") or [])
    _external_use(d, hf, "substitute", before)


def _external_prior(d: dict, hf: dict) -> None:
    """A measured own estimate with a usable range: TSM's per-house figure as a prior worth EXTERNAL_PRIOR_DAYS days of
    evidence. `range_ratio` stays the OWN sampling ratio (the wide_range caveat is judged on Gold Intel's own
    evidence, never narrowed by the prior: M1); the blended ratio is external_use.range_ratio."""
    s_, a_, b_, hi_f = d["_post"]
    r = float(hf["sold_per_day"])
    a2, b2 = a_ + EXTERNAL_PRIOR_DAYS * r / s_, b_ + EXTERNAL_PRIOR_DAYS
    q_lo, q_hi = _gamma_q(a2, -Z80), _gamma_q(a2, Z80)
    mid = _middle(s_, a2, b2)
    lo, hi = s_ * q_lo / b2, s_ * q_hi / b2 * hi_f
    before = {k: d.get(k) for k in _BEFORE_KEYS}
    d.update(units_per_day=round(mid, 1), lo80=round(lo, 1), hi80=round(max(hi, mid), 1),
             mean_per_day=round(s_ * a2 / b2, 1), sizing_per_day=round(lo, 1))
    _external_use(d, hf, "prior", before)
    d["external_use"]["weight"] = round(EXTERNAL_PRIOR_DAYS / b2, 3)
    d["external_use"]["range_ratio"] = round(q_hi / q_lo, 2) if q_lo > 0 else None


def _external_house_check(d: dict, hf: dict) -> None:
    """The own range and TSM's per-house figure are EXTERNAL_DISAGREE x or more apart: flag it, change nothing."""
    r = float(hf["sold_per_day"])
    lo, hi = d.get("lo80"), d.get("hi80")
    ratio = r / hi if hi and r >= hi else (lo / r if lo and r > 0 else None)
    side = "above" if hi and r >= hi else "below"
    d["external_house_check"] = {
        "house_sold_per_day": r, "own_range": [lo, hi], "ratio": round(ratio, 2) if ratio else None, "side": side,
        "flag": True, "threshold": EXTERNAL_DISAGREE, "source": hf.get("source"), "scope": "house",
        "text": (f"TSM users' recorded sales at this house ({r:g} a day, via Umbral Market) are "
                 + (f"{ratio:.1f}x " if ratio else "far ") + f"{side} Gold Intel's own 80% range "
                 f"({_num(lo or 0)}-{_num(hi or 0)}); the number shown stays Gold Intel's own")}


def _external_region_check(d: dict, rf: dict) -> None:
    """A REGION figure never sets a house's rate: it only flags an estimate EXTERNAL_DISAGREE x away from it."""
    own = d.get("units_per_day")
    reg = float(rf["sold_per_day"])
    if own is None or d.get("prior_only") or reg < EXTERNAL_ZERO or own <= 0:
        return
    ratio = own / reg
    flag = ratio >= EXTERNAL_DISAGREE or ratio <= 1 / EXTERNAL_DISAGREE
    d["external_check"] = {
        "region_sold_per_day": reg, "ratio": round(ratio, 2), "flag": flag, "threshold": EXTERNAL_DISAGREE,
        "source": rf.get("source"), "scope": "region",
        "text": (f"this estimate is {ratio:.1f}x TSM's region sold per day ({reg:g}); the region figure is a sample of "
                 "TSM users' sales across the region, so only a large gap is flagged" if flag else None)}


# ── the external marker of list rows (compact keys; the provider terms need a visible credit where a figure shows) ──
# demand_external: "house" = TSM's per-house figure IS the rate (method external_house), "prior" = blended in as a
# weak prior, "flag_house" = Gold Intel's own number, 5x+ away from TSM's per-house figure, "flag" = Gold Intel's own
# number, 5x+ away from TSM's region figure, None = no external effect (sources/external_read.KIND_SOURCE: credits).


def external_kind(d: dict | None) -> str | None:
    """How third-party figures shaped this estimate: "house" | "prior" | "flag_house" | "flag" | None."""
    if not isinstance(d, dict):
        return None
    eu = d.get("external_use") or {}
    if d.get("method") == "external_house" or eu.get("mode") == "substitute":
        return "house"
    if eu.get("mode") == "prior":
        return "prior"
    if (d.get("external_house_check") or {}).get("flag"):
        return "flag_house"
    if (d.get("external_check") or {}).get("flag"):
        return "flag"
    return None


def external_keys(d: dict | None) -> dict:
    """{demand_method, demand_external} for a list row whose rate came from `d`, ONLY when third-party figures
    shaped it; {} otherwise, so with the sources off no payload gains a key (the golden board stays byte-equal)."""
    k = external_kind(d)
    return {"demand_method": (d or {}).get("method"), "demand_external": k} if k else {}


def external_credits(kinds) -> list[dict]:
    """[{text, url}] for the external kinds a payload shows (Umbral's figures are TSM's: both credits)."""
    from ..sources.external_read import credits_for_kinds
    return credits_for_kinds(kinds)


def payload_credits(*row_lists, key: str = "demand_external") -> list[dict]:
    """The credits of every row (in any of the lists) marked external; [] when none is."""
    kinds = [r.get(key) for rows in row_lists for r in (rows or []) if isinstance(r, dict) and r.get(key)]
    return external_credits(kinds) if kinds else []


def add_credits(payload: dict, *row_lists, key: str = "demand_external") -> dict:
    """Set payload["credits"] (top level, once) when some row is external; the payload is unchanged otherwise."""
    cr = payload_credits(*row_lists, key=key)
    if cr:
        payload["credits"] = cr
    return payload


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

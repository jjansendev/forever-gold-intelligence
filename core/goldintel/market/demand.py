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

import math

from ..db.repository import SQLiteRepository
from .history import DAY_MS, epoch_day
from .lifecycle import FIELDS, classify_pair

DECAY = 0.85                 # per day: half-life ~4 days
PRIOR_A, PRIOR_B = 0.1, 0.1  # weak prior: about 1 buy a day, worth ~2.4 h of evidence
Z80 = 1.2816
DEFAULT_SHARE = 0.25         # share of a house's sales you're assumed to win until your own sales say otherwise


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
    except Exception:  # noqa: BLE001 - never stops demand being recorded
        pass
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


def _with_share(repo: SQLiteRepository, market_id: str, est: dict[str, dict]) -> dict[str, dict]:
    """Attach the share of sales to size with: yours, measured (calibration.py), or DEFAULT_SHARE."""
    from .calibration import share_basis, share_rows
    try:
        rows = share_rows(repo, market_id, set(est))
    except Exception:  # noqa: BLE001
        rows = {}
    for k, d in est.items():
        if d is not None:
            d["share"], d["share_basis"] = share_basis(rows.get(k), DEFAULT_SHARE)
    return est


def share(d: dict | None) -> float:
    """Share of a house's estimated sales you can expect to win for this item (sizing, days to sell)."""
    v = (d or {}).get("share")
    return v if v else DEFAULT_SHARE


def _snapshot(repo: SQLiteRepository, batch_id: int) -> dict:
    return {r["auction_ref"]: (r["item_key"], r["quantity"], r["unit_buyout"], r["time_left"])
            for r in repo.query("SELECT auction_ref, item_key, quantity, unit_buyout, time_left "
                                "FROM auction_observation WHERE batch_id=?", (batch_id,))}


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
    repo.conn.executemany(sql, [(market_id, k, day, source, *v) for k, v in rows.items()])


def _mark(repo: SQLiteRepository, batch_id: int, prev: int, outcome: str) -> str:
    repo.conn.execute("UPDATE ingest_batch SET demand2_prev=? WHERE batch_id=?", (prev, batch_id))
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
    return _with_share(repo, market_id, {k: e for k, rows in by.items() if (e := from_rows(_best_per_day(rows), today))})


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


def gamma_quantile(a: float, p: float) -> float:
    """Exact quantile of Gamma(a, 1) by bisection on P(a, x) = p (ENG-015: Wilson-Hilferty is off at small a)."""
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
        _with_share(repo, market_id, {item_key: d})
    return d


def from_rows(rows: list[dict], today: int) -> dict | None:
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
    mean = s * a / b
    lo = s * _gamma_q(a, -Z80) / b
    # The estimate leans low (sales never seen between snapshots; the cancel weights), so the top of
    # the range also allows for half of what could have been sales (sales_hi): honest, not tight.
    span_all = sum(r["span_ms"] for r in rows) / DAY_MS
    hi_rate = sum(r["sales_hi"] for r in rows) / span_all if span_all else mean
    hi_mid = max(mean, (mean + hi_rate) / 2)
    hi = (s * _gamma_q(a, Z80) / b) * (hi_mid / mean if mean > 0 else 1)
    span = sum(r["span_ms"] for r in rows)
    pairs = sum(r["pairs"] for r in rows)
    rough = sum(r["rough_pairs"] for r in rows)
    span_d = span / DAY_MS
    avg_gap_h = span / pairs / 3_600_000 if pairs else None
    max_gap_h = max(r["max_gap_ms"] for r in rows) / 3_600_000
    week = [r for r in rows if r["day"] > today - 7]
    week_h = sum(r["span_ms"] for r in week) / 3_600_000
    ratio = _gamma_q(a, Z80) / _gamma_q(a, -Z80) if _gamma_q(a, -Z80) > 0 else float("inf")   # sampling noise only
    if week_h >= 36 and (avg_gap_h or 99) <= 2.2 and ratio <= 2.5:
        label = "good"
    elif week_h >= 12 and (avg_gap_h or 99) <= 6.5:
        label = "rough"
    else:
        label = "poor"
    sold_units = sum(r["sales_est"] for r in rows)
    certain = sum(r["sales_lo"] for r in rows) / span_d if span_d else None
    return {"units_per_day": round(mean, 1), "lo80": round(lo, 1), "hi80": round(hi, 1),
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
    u = d["units_per_day"]
    return "high" if u >= 50 else "medium" if u >= 5 else "low" if u > 0.2 else "none seen"


def sizing(d: dict | None) -> float | None:
    """Units a day to size purchases/crafts on: the low end of the 80% range (None if unknown)."""
    if not d:
        return None
    v = d.get("sizing_per_day", d.get("units_per_day"))
    return v

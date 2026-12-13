"""Two house-wide watches, both estimates with their basis shown.

Shortage watch: items whose listed supply is far below its usual level while the price hasn't
risen yet, and which still sell. Buy (or craft, or gather) before the price reacts.
  usual supply   median units listed per day over the last 14 days (price_daily), days with no
                 listing counting as 0; with fewer than 3 such days, the median of this house's
                 earlier raw snapshots still kept (labelled "snapshots")
  now            units listed in the latest complete snapshot(s)
  price          current market value vs the median of the usual-supply days
  demand         demand.estimate (units sold a day, 80% range, trust): the low end must be 0.2+/day
                 and what's listed must cover under 3 days of sales

Dips: items whose price is below their moving average (14-day EWMA of daily values) by more than
their usual day-to-day noise, scored by how far (robust z), whether supply is swollen (someone
dumped: dips with a supply spike tend to come back) and whether sales are steady. A "structural
decline" filter leaves out items in long-term decline: a falling 30-day trend (-15% or worse,
7+ days), a slow steady fall (slow_decline: Theil-Sen slope -0.4% a day or worse over 8-14 days with
60%+ of days down and 70%+ of day pairs falling) or sales falling (7-day rate under 60% of the 28-day
rate) as players out-level the content. Those are listed separately, not hidden silently.

Structural break: a price 50%+ below the median of the earlier days while the units listed are 3x
the usual or more. That is a supply shock or a repricing (a new source, a change to the item), not
noise around an average that still holds, so it is listed on its own (`breaks`) and never offered
as a dip to buy: the old average is not evidence of where the price goes next.

Sales-rate jumps (demand_jumps): items whose estimated sales a day over the last 3 days are at
least twice those of the 10 days before, on a base of 3+ a day, with whether the price has already
moved 10%+. The sales estimate (market/demand.py) includes some cancelled listings, so a jump can
be one seller relisting: it takes buys on 2+ of the days and 5+ separate buys to count.
"""
from __future__ import annotations

import math
from statistics import median

from .history import epoch_day

SHORT_RATIO = 0.4
PRICE_RISE = 0.15
MIN_TYPICAL = 5
MAX_COVER = 3.0             # days of sales the remaining listings cover
MIN_SOLD_LO = 0.2           # the low end of estimated sales a day
BASE_DAYS = 14
MIN_BASE_DAYS = 3
DIP_MIN_DAYS = 5
DIP_ROUGH_DAYS = 3          # with 3-4 days the dips are shown, labelled rough (noise from 2-3 daily moves)
DIP_Z = 1.5
DIP_DROP = 0.10
DECLINE_30D = -0.15
DECLINE_MIN_DAYS = 7
DEMAND_FALL = 0.6
EWMA_SPAN = 14
BREAK_FALL = 0.5            # structural break: the price is at most this share of the earlier median ...
BREAK_SUPPLY = 3.0          # ... while the units listed are this many times the usual
BREAK_MIN_DAYS = 3          # earlier days the median and the usual supply are taken over
JUMP_RECENT_DAYS = 3        # sales-rate jump: the last N days ...
JUMP_PRIOR_DAYS = 10        # ... against the N days before them
JUMP_RATIO = 2.0
JUMP_BASE_RATE = 3.0        # units a day before the jump
JUMP_PRICE_MOVE = 0.10
JUMP_MIN_RECENT_H = 24      # hours of snapshot pairs each window needs
JUMP_MIN_PRIOR_H = 72
JUMP_MIN_EVENTS = 5         # separate buys in the recent window: one bought-out stack is not a jump
JUMP_MIN_SALE_DAYS = 2      # recent days with a sale


STALE_SCOPE_MS = 12 * 3_600_000
# one source family per house (GB-194): an addon full scan (scope 'all') lists commodities and items together;
# Blizzard's snapshots split them into 'commodities' and 'items' (disjoint). Adding the two families together
# counted the same listings twice.
FAMILY = {"all": "full", "commodities": "split", "items": "split"}


def _scope_batches(repo, market_id: str, now: int) -> tuple[list[dict], list[dict]]:
    """(batches to count "listed now" from, stale batches whose items are unknown now).
    The newest complete snapshot of each scope, of ONE family: the one with the newest snapshot. Within it, a
    scope more than 12 h staler than the newest is not "0 listed": its items are unknown (GB-194)."""
    rows = repo.query("SELECT scope, MAX(observed_at) t FROM ingest_batch WHERE market_id=? AND complete=1 "
                      "AND status='ok' AND source!='ahfyi' AND observed_at<=? GROUP BY scope", (market_id, now))
    if not rows:
        return [], []
    newest = max(rows, key=lambda r: r["t"])
    fam = FAMILY.get(newest["scope"], newest["scope"])
    top = newest["t"]
    use: list[dict] = []
    stale: list[dict] = []
    for r in rows:
        if FAMILY.get(r["scope"], r["scope"]) != fam:
            continue
        # the same filters as the lookup above (GB-194: this one dropped status and the ahfyi source)
        b = repo.one("SELECT batch_id, scope, observed_at, source FROM ingest_batch WHERE market_id=? AND scope=? "
                     "AND complete=1 AND status='ok' AND source!='ahfyi' AND observed_at=? ORDER BY batch_id DESC "
                     "LIMIT 1", (market_id, r["scope"], r["t"]))
        if b:
            (stale if top - r["t"] > STALE_SCOPE_MS else use).append(dict(b))
    return use, stale


def _latest_batches(repo, market_id: str, now: int) -> list[dict]:
    """The newest complete snapshot of each scope of the house's newest source family, within 12 h of it."""
    return _scope_batches(repo, market_id, now)[0]


def _units_by_batch(repo, batch_ids: list[int]) -> dict[int, dict[str, int]]:
    out: dict[int, dict[str, int]] = {}
    for bid in batch_ids:
        out[bid] = {r["item_key"]: r["u"] for r in repo.query(
            "SELECT item_key, SUM(quantity) u FROM auction_observation WHERE batch_id=? GROUP BY item_key", (bid,))}
    return out


def shortage(repo, history, market_id: str, now: int, *, max_ratio: float = SHORT_RATIO,
             max_rise: float = PRICE_RISE, limit: int = 100, names: dict | None = None) -> dict:
    from . import demand as dm
    from .analysis import analyse_item
    today = epoch_day(now)
    latest, stale = _scope_batches(repo, market_id, now)
    if not latest:
        return {"items": [], "estimate": True, "basis": "no data: no complete scan of this house yet"}
    # items whose scope wasn't scanned in the last 12 h: unknown now, never "out of stock" (GB-194)
    unknown = {k for u in _units_by_batch(repo, [b["batch_id"] for b in stale]).values() for k in u}
    now_units: dict[str, int] = {}
    item_scope: dict[str, str] = {}
    for bid, units in _units_by_batch(repo, [b["batch_id"] for b in latest]).items():
        sc = next(b["scope"] for b in latest if b["batch_id"] == bid)
        for k, u in units.items():
            now_units[k] = now_units.get(k, 0) + u
            item_scope[k] = sc
    snap_at = max(b["observed_at"] for b in latest)
    # usual supply from daily rollups (before today)
    days = [r["day"] for r in repo.query("SELECT DISTINCT day FROM price_daily WHERE market_id=? AND day BETWEEN ? AND ?",
                                         (market_id, today - BASE_DAYS, today - 1))]
    daily: dict[str, dict[int, tuple]] = {}
    if days:
        for r in repo.query("SELECT item_key, day, units_listed, market_value FROM price_daily WHERE market_id=? "
                            "AND day BETWEEN ? AND ?", (market_id, today - BASE_DAYS, today - 1)):
            daily.setdefault(r["item_key"], {})[r["day"]] = (r["units_listed"], r["market_value"])
    mode = "daily" if len(days) >= MIN_BASE_DAYS else "snapshots"
    typical: dict[str, tuple[float, int | None, int]] = {}      # key -> (units, price, samples)
    basis_n = 0
    if mode == "daily":
        basis_n = len(days)
        for k, per in daily.items():
            u = median(per.get(d, (0, None))[0] for d in days)
            prices = [v for _, v in per.values() if v]
            typical[k] = (u, round(median(prices)) if prices else None, len(days))
    else:
        # earlier raw snapshots still kept (same scopes), oldest of the last 4 days
        earlier = []
        for b in latest:
            earlier += [dict(r) for r in repo.query(
                "SELECT batch_id, scope, observed_at FROM ingest_batch WHERE market_id=? AND scope=? AND complete=1 "
                "AND status='ok' AND source=? AND observed_at<? AND observed_at>=? ORDER BY observed_at DESC LIMIT 8",
                (market_id, b["scope"], b["source"], b["observed_at"], b["observed_at"] - 4 * 86_400_000))]
        by_b = _units_by_batch(repo, [b["batch_id"] for b in earlier])
        by_b = {bid: u for bid, u in by_b.items() if u}            # pruned raw data: nothing to compare
        earlier = [b for b in earlier if b["batch_id"] in by_b]
        scopes = {}
        for b in earlier:
            scopes.setdefault(b["scope"], []).append(b["batch_id"])
        basis_n = max((len(v) for v in scopes.values()), default=0)
        if basis_n >= MIN_BASE_DAYS:
            keys = set(now_units) | {k for u in by_b.values() for k in u}
            for k in keys:
                sc = item_scope.get(k) or next((s for s, ids in scopes.items() if any(k in by_b[i] for i in ids)), None)
                ids = scopes.get(sc, [])
                if not ids:
                    continue
                per = daily.get(k, {})
                prices = [v for _, v in per.values() if v]
                typical[k] = (median(by_b[i].get(k, 0) for i in ids), round(median(prices)) if prices else None, len(ids))
        hours = (snap_at - min((b["observed_at"] for b in earlier), default=snap_at)) / 3_600_000
    if not typical:
        need = (f"needs {MIN_BASE_DAYS}+ days of daily history or {MIN_BASE_DAYS}+ earlier snapshots of this house "
                f"(have {len(days)} day(s), {basis_n} earlier snapshot(s))")
        return {"items": [], "estimate": True, "basis": "no data: " + need, "mode": mode}
    cands = []
    for k, (u, p, n) in typical.items():
        if k not in now_units and k in unknown:
            continue
        cur = now_units.get(k, 0)
        if u >= MIN_TYPICAL and cur <= max_ratio * u:
            cands.append((k, cur, u, p, n))
    cands.sort(key=lambda c: -(c[3] or 0) * c[2])
    out = []
    from .prefetch import scope
    with scope(repo, market_id, [c[0] for c in cands[:600]], now):     # per-house bulk reads (GB-050)
        for k, cur, u, p, n in cands[:600]:
            d = dm.estimate(repo, market_id, k, now)
            if not d or not d.get("units_per_day") or (d.get("lo80") or 0) < MIN_SOLD_LO:
                continue
            cover = round(cur / d["units_per_day"], 2)
            if cover > MAX_COVER:
                continue                                             # low for it, but still plenty for its sales
            a = analyse_item(repo, history, market_id, k, now)
            price_now = a.market_value if (a.live and cur) else None
            rise = (price_now / p - 1) if (price_now and p) else None
            if rise is not None and rise > max_rise:
                continue                                             # the price already reacted
            out.append({"item_key": k, "name": (names or {}).get(k), "listed_now": cur, "typical_listed": round(u, 1),
                        "ratio": round(cur / u, 3), "price_now": price_now, "price_typical": p,
                        "price_change": round(rise, 3) if rise is not None else None,
                        "sold_per_day": d["units_per_day"], "sold_lo80": d.get("lo80"), "sold_hi80": d.get("hi80"),
                        "demand_trust": d.get("label"), **dm.external_keys(d), "days_of_cover": cover,
                        "at_stake_per_day": round(d["units_per_day"] * p) if p else None,
                        "out_of_stock": cur == 0, "samples": n, "estimate": True})
    out.sort(key=lambda x: (-(x["at_stake_per_day"] or 0)))
    out = out[:limit]
    if mode == "daily":
        basis = f"usual supply = median of {basis_n} day(s) of daily averages on this house (houses used: this one)"
    else:
        basis = (f"usual supply = median of {basis_n} earlier snapshot(s) over {hours:.0f} h on this house (houses used: "
                 "this one); fewer than 3 days of daily history yet")
    return dm.add_credits({"items": out, "mode": mode, "samples": basis_n, "snapshot_at": snap_at, "estimate": True,
            "basis": basis + f"; flagged when listed now is under {max_ratio:.0%} of usual, the price is up no more "
                             f"than {max_rise:.0%}, and what's left covers under {MAX_COVER:g} days of estimated sales", "candidates": len(cands)},
        out)


def _ewma(xs: list[float], span: int = EWMA_SPAN) -> float:
    a = 2 / (span + 1)
    m = xs[0]
    for x in xs[1:]:
        m = a * x + (1 - a) * m
    return m


SHORT_TREND_T = -2.0        # short history: a decline that is 2+ standard errors below flat (GB-193)


def _short_decline(pts: list[tuple[int, float]]) -> float | None:
    """With 3 to DECLINE_MIN_DAYS-1 days (GB-193): the price per 30 days of a steady log-linear decline that is
    both -15%/30 days or worse AND statistically clear (slope t <= -2 against the residual noise); None
    otherwise. On 5-6 days a steady -3%/day fall used to look like a 'dip' with a positive rebound margin,
    because the 30-day trend filter needs 7+ days."""
    n = len(pts)
    if n < 3:
        return None
    b = _slope(pts)
    mx = sum(d for d, _ in pts) / n
    my = sum(x for _, x in pts) / n
    sxx = sum((d - mx) ** 2 for d, _ in pts)
    if not sxx:
        return None
    resid = [x - (my + b * (d - mx)) for d, x in pts]
    se = math.sqrt(max(sum(r * r for r in resid) / max(1, n - 2), 1e-12) / sxx)
    tr = math.exp(b * 30) - 1
    return tr if (tr <= DECLINE_30D and b / se <= SHORT_TREND_T) else None


def _slope(pts: list[tuple[int, float]]) -> float:
    n = len(pts)
    mx = sum(d for d, _ in pts) / n
    my = sum(x for _, x in pts) / n
    sxx = sum((d - mx) ** 2 for d, _ in pts)
    return sum((d - mx) * (x - my) for d, x in pts) / sxx if sxx else 0.0


# Slow decline (2026-12): a steady fall too gentle for the -15%/30-day rule (about -0.4% to -0.5% a day) still
# makes "the average" a moving target: buying a "dip" below it is buying into the fall. Judged on the last
# SLOW_WINDOW days before the newest one (so today's drop itself, a V-shaped dip, is not part of the evidence):
SLOW_MIN_DAYS = 8           # daily values needed (fewer: no verdict, never "not declining")
SLOW_WINDOW = 14            # at most this many of the latest days
SLOW_SLOPE = -0.004         # Theil-Sen slope of the log daily value, per day: -0.4% a day (about -11% a month) or worse
SLOW_DOWN_SHARE = 0.6       # share of day-to-day moves that are down (a one-day step fails this)
SLOW_CONCORDANCE = 0.7      # share of all day pairs where the later day is lower (a V shape or noise fails this)


def slow_decline(pts: list[tuple[int, float]]) -> dict | None:
    """Robust slow-decline test on [(day, log daily value)] (any order; the latest SLOW_WINDOW days are used).
    Returns None with fewer than SLOW_MIN_DAYS days (no verdict). Otherwise a dict with the numbers and
    `declining`: true when ALL three hold: the Theil-Sen slope (median of the slopes between every pair of days:
    one outlier day can't move it) is SLOW_SLOPE or worse, SLOW_DOWN_SHARE+ of the day-to-day moves are down,
    and in SLOW_CONCORDANCE+ of all day pairs the later day is the lower one."""
    pts = sorted(pts)[-SLOW_WINDOW:]
    n = len(pts)
    if n < SLOW_MIN_DAYS:
        return None
    slopes, lower = [], 0
    for i in range(n):
        for j in range(i + 1, n):
            dd = pts[j][0] - pts[i][0]
            if dd <= 0:
                continue
            slopes.append((pts[j][1] - pts[i][1]) / dd)
            lower += pts[j][1] < pts[i][1]
    if not slopes:
        return None
    slope = median(slopes)
    moves = [pts[i + 1][1] - pts[i][1] for i in range(n - 1)]
    down = sum(1 for m in moves if m < 0) / len(moves)
    conc = lower / len(slopes)
    declining = slope <= SLOW_SLOPE and down >= SLOW_DOWN_SHARE and conc >= SLOW_CONCORDANCE
    per_day = math.exp(slope) - 1
    return {"declining": declining, "days": n, "slope_per_day": round(per_day, 4),
            "per_30d": round(math.exp(slope * 30) - 1, 3), "down_days_share": round(down, 2),
            "concordance": round(conc, 2), "estimate": True,
            "rule": (f"Theil-Sen slope of the daily value over the last {n} days {SLOW_SLOPE:.1%} a day or worse, "
                     f"{SLOW_DOWN_SHARE:.0%}+ of daily moves down, and the later day lower in {SLOW_CONCORDANCE:.0%}+ "
                     f"of day pairs (needs {SLOW_MIN_DAYS}+ days)"),
            "why": (f"slow steady fall: about {per_day:+.1%} a day over the last {n} days ({down:.0%} of days down)"
                    if declining else None)}


def item_slow_decline(repo, market_id: str, item_key: str, now: int) -> dict | None:
    """slow_decline for one item (Item page signals): its daily values of the days BEFORE the newest daily row,
    up to 30 days back. None when the history is too short for a verdict."""
    today = epoch_day(now)
    got = _scope_daily(repo, market_id, item_key, today - 30, today)
    if got is not None:
        if len(got) < 2:
            return None
        return slow_decline([(d, math.log(mv)) for d, mv, _u in got[:-1]])
    rows = repo.query("SELECT day, market_value FROM price_daily WHERE market_id=? AND item_key=? "
                      "AND day BETWEEN ? AND ? AND market_value>0 ORDER BY day", (market_id, item_key, today - 30, today))
    if len(rows) < 2:
        return None
    return slow_decline([(r["day"], math.log(r["market_value"])) for r in rows[:-1]])


def _scope_daily(repo, market_id: str, item_key: str, day_from: int, day_to: int):
    """[(day, market_value, units_listed)] with a value, by day, from an open prefetch scope of the house (one read
    for all its keys), or None: ask the database."""
    from .prefetch import NOT_COVERED, get
    pf = get(repo, market_id, item_key)
    if pf is None:
        return None
    got = pf.daily_priced(item_key, day_from, day_to)
    return None if got is NOT_COVERED else got


def structural_break(price_now, prior_median, units_now, usual_units, *, days: int | None = None) -> dict | None:
    """The one rule for a structural break: the price is 50%+ below the median of the earlier days AND the
    units listed are 3x the usual or more. None when it is not one, or when a number is missing (a missing
    number is never read as 0). `days` = earlier days behind the median (under BREAK_MIN_DAYS: no verdict)."""
    if not price_now or not prior_median or not units_now or not usual_units:
        return None
    if days is not None and days < BREAK_MIN_DAYS:
        return None
    fall = 1 - price_now / prior_median
    supply = units_now / usual_units
    if fall < BREAK_FALL or supply < BREAK_SUPPLY:
        return None
    return {"kind": "structural break", "price_now": round(price_now), "prior_median": round(prior_median),
            "fall": round(fall, 3), "units_now": round(units_now), "usual_units": round(usual_units, 1),
            "supply_vs_usual": round(supply, 2), "days": days, "estimate": True,
            "why": (f"price {fall:.0%} below the median of the {days if days is not None else 'earlier'} day(s) before "
                    f"while {supply:.1f}x the usual units are listed: a supply shock or a repricing, not a dip "
                    "(the old average says nothing about where the price goes next)")}


def item_break(repo, market_id: str, item_key: str, now: int, *, price_now=None, units_now=None) -> dict | None:
    """structural_break for one item (Item page): the newest day of daily prices (or the live price and
    units given) against the median price and units of the up to 30 days before it."""
    today = epoch_day(now)
    got = _scope_daily(repo, market_id, item_key, today - 30, today)
    rows = ([{"day": d, "market_value": mv, "units_listed": u} for d, mv, u in got] if got is not None else
            repo.query("SELECT day, market_value, units_listed FROM price_daily WHERE market_id=? AND item_key=? "
                       "AND day BETWEEN ? AND ? AND market_value>0 ORDER BY day", (market_id, item_key, today - 30, today)))
    if not rows:
        return None
    cur = rows[-1]
    base = [r for r in rows if r["day"] < cur["day"]]
    if len(base) < BREAK_MIN_DAYS:
        return None
    return structural_break(price_now or cur["market_value"], median(r["market_value"] for r in base),
                            units_now or cur["units_listed"], median(r["units_listed"] for r in base), days=len(base))


def house_breaks(repo, market_id: str, today: int, day_now: int, *, names: dict | None = None) -> dict[str, dict]:
    """{item_key: break row} for every item of the house whose newest day (`day_now`) is a structural break
    against the up to 30 days before it. The database narrows it first with a looser test that can't miss
    one (price <= half the HIGHEST earlier value, units >= 3x the LOWEST earlier count), then the exact
    rule (medians) runs on those."""
    cands = [r["item_key"] for r in repo.query(
        """SELECT c.item_key FROM price_daily c JOIN (
               SELECT item_key, MAX(market_value) hi, MIN(units_listed) lo, COUNT(*) n FROM price_daily
               WHERE market_id=? AND day BETWEEN ? AND ? AND market_value>0 GROUP BY item_key) p
             ON p.item_key=c.item_key
           WHERE c.market_id=? AND c.day=? AND c.market_value>0 AND p.n>=?
             AND c.market_value <= ? * p.hi AND c.units_listed >= ? * p.lo""",
        (market_id, today - 30, day_now - 1, market_id, day_now, BREAK_MIN_DAYS, 1 - BREAK_FALL, BREAK_SUPPLY))]
    out: dict[str, dict] = {}
    for i in range(0, len(cands), 300):
        ch = cands[i:i + 300]
        per: dict[str, list] = {}
        for r in repo.query(f"SELECT item_key, day, market_value, units_listed FROM price_daily WHERE market_id=? "
                            f"AND item_key IN ({','.join('?' * len(ch))}) AND day BETWEEN ? AND ? AND market_value>0",
                            (market_id, *ch, today - 30, day_now)):
            per.setdefault(r["item_key"], []).append((r["day"], r["market_value"], r["units_listed"]))
        for k, rows in per.items():
            base = [r for r in rows if r[0] < day_now]
            cur = next((r for r in rows if r[0] == day_now), None)
            if cur is None or not base:
                continue
            brk = structural_break(cur[1], median(v for _, v, _ in base), cur[2], median(u for _, _, u in base),
                                   days=len(base))
            if brk:
                out[k] = {"item_key": k, "name": (names or {}).get(k), **brk, "day": day_now, "observed_at": None}
    return out


def dips(repo, history, market_id: str, now: int, *, cut: float | None = None, include_declining: bool = False,
         min_days: int = DIP_MIN_DAYS, limit: int = 100, names: dict | None = None, pool: int = 1500) -> dict:
    from . import demand as dm
    from .analysis import analyse_item
    if cut is None:                         # house unknown: the conservative default (fees.py)
        from ..fees import DEFAULT_CUT
        cut = DEFAULT_CUT
    today = epoch_day(now)
    last = repo.one("SELECT MAX(day) d FROM price_daily WHERE market_id=? AND day<=?", (market_id, today))
    if not last or last["d"] is None:
        return {"items": [], "declining": [], "breaks": [], "estimate": True,
                "basis": "no data: no daily prices for this house"}
    day_now = last["d"]
    have = repo.one("SELECT COUNT(DISTINCT day) n FROM price_daily WHERE market_id=? AND day BETWEEN ? AND ?",
                    (market_id, today - 30, day_now - 1))["n"]
    rough = False
    if have < min_days:
        if have >= DIP_ROUGH_DAYS and min_days > DIP_ROUGH_DAYS:
            rough, min_days = True, DIP_ROUGH_DAYS       # a rough first look on the days there are
        else:
            need = max(1, min(DIP_ROUGH_DAYS, min_days) - have)
            # one more finished day a day: the shared data repo folds a UTC day ~3 h after it ends
            eta = (day_now + need + 1) * 86_400_000 + 3 * 3_600_000
            pub = repo.get_setting("hub.history_published") or {}
            return {"items": [], "declining": [], "breaks": [], "estimate": True, "days_of_history": have, "rough": False,
                    "published_days": pub.get("days"),
                    "days_needed": DIP_ROUGH_DAYS, "days_full": DIP_MIN_DAYS, "expected_at": eta,
                    "basis": f"no data: needs {min_days}+ days of daily prices before the latest day on this house "
                             f"for the full score, {DIP_ROUGH_DAYS}+ for a rough look (have {have}); the history grows "
                             f"by one day each day, so expect a rough look in about {need} day(s)"}
    keys = [r["item_key"] for r in repo.query(
        "SELECT item_key FROM price_daily WHERE market_id=? AND day=? AND market_value>0 "
        "ORDER BY market_value * MIN(units_listed, 20) DESC LIMIT ?", (market_id, day_now, pool))]
    hist: dict[str, list] = {}
    for i in range(0, len(keys), 300):
        ch = keys[i:i + 300]
        for r in repo.query(f"SELECT item_key, day, market_value, units_listed FROM price_daily WHERE market_id=? "
                            f"AND item_key IN ({','.join('?' * len(ch))}) AND day BETWEEN ? AND ? AND market_value>0 "
                            "ORDER BY day", (market_id, *ch, today - 30, day_now)):
            hist.setdefault(r["item_key"], []).append((r["day"], r["market_value"], r["units_listed"]))
    found, good, declining = [], [], []
    # structural breaks, house-wide (a broken price ranks low in the pool above): never dips, whatever their z
    breaks = house_breaks(repo, market_id, today, day_now, names=names)
    for k, rows in hist.items():
        if k in breaks:
            continue
        base = [r for r in rows if r[0] < day_now]
        cur = next((r for r in rows if r[0] == day_now), None)
        if cur is None or len(base) < min_days:
            continue
        xs = [math.log(v) for _, v, _ in base]
        ew = _ewma(xs)
        rets = [xs[i + 1] - xs[i] for i in range(len(xs) - 1)]
        mr = median(rets)
        sd = max(0.03, 1.4826 * median(abs(r - mr) for r in rets)) if rets else 0.03
        x_now = math.log(cur[1])
        z = (x_now - ew) / sd
        if z > -DIP_Z or cur[1] > (1 - DIP_DROP) * math.exp(ew):
            continue
        found.append((k, rows, base, cur, ew, sd, z))
    from .prefetch import scope
    with scope(repo, market_id, [f[0] for f in sorted(found, key=lambda f: f[6])[:300]], now):     # GB-050
        for k, rows, base, cur, ew, sd, z in sorted(found, key=lambda f: f[6])[:300]:
            a = analyse_item(repo, history, market_id, k, now)
            mv = a.market_value if a.live and a.market_value else cur[1]
            z = (math.log(mv) - ew) / sd
            if z > -DIP_Z or mv > (1 - DIP_DROP) * math.exp(ew):
                continue                                             # live price already back
            recent = [(d, math.log(v)) for d, v, _ in base if d >= day_now - 30]
            trend30 = math.exp(_slope(recent) * 30) - 1 if len(recent) >= DECLINE_MIN_DAYS else None
            d7 = dm.estimate(repo, market_id, k, now, days=7)
            d28 = dm.estimate(repo, market_id, k, now, days=28)
            ratio = None
            if d7 and d28 and d28.get("units_per_day") and (d28.get("span_days") or 0) >= 1.5 * (d7.get("span_days") or 0) + 1:
                ratio = round((d7.get("units_per_day") or 0) / d28["units_per_day"], 3)
            typical_u = median(u for _, _, u in base)
            shock = (cur[2] / typical_u) if typical_u else None
            # the live price can be lower than the day's average: the same rule on the price now
            brk = structural_break(mv, median(v for _, v, _ in base), max(cur[2], a.units or 0) if a.live else cur[2],
                                   typical_u, days=len(base))
            if brk:
                breaks[k] = {"item_key": k, "name": (names or {}).get(k), **brk, "day": day_now,
                             "observed_at": a.observed_at}
                continue
            why = []
            if trend30 is not None and trend30 <= DECLINE_30D:
                why.append(f"price trend {trend30:+.0%} over 30 days")
            elif trend30 is None:
                short = _short_decline(recent)
                if short is not None:
                    why.append(f"steady fall over the last {len(recent)} days (about {short:+.0%} a month; short history)")
            slow = slow_decline(recent)
            if slow and slow["declining"] and not why:      # the -15% rule (kept) names it first when both hold
                why.append(slow["why"])
            if ratio is not None and ratio < DEMAND_FALL:
                why.append(f"sales falling: last 7 days at {ratio:.0%} of the 28-day rate")
            stab = min(1.2, max(0.5, ratio)) if ratio is not None else 1.0
            score = -z * min(2.0, max(0.5, shock or 1.0)) * stab
            avg = round(math.exp(ew))
            row = {"item_key": k, "name": (names or {}).get(k), "price_now": mv, "average": avg,
                   "below_average": round(1 - mv / avg, 3), "z": round(z, 2), "noise": round(sd, 3),
                   "rebound_margin_after_cut": round((avg * (1 - cut) - mv) / mv, 3),
                   "trend_30d": round(trend30, 3) if trend30 is not None else None,
                   "sales_7d_vs_28d": ratio, "supply_vs_usual": round(shock, 2) if shock is not None else None,
                   "sold_per_day": (d7 or {}).get("units_per_day"), "demand_trust": (d7 or {}).get("label"),
                   **dm.external_keys(d7),
                   "score": round(score, 2), "days": len(base), "structural_decline": bool(why), "decline_why": why, "slow_decline": slow,
                   "observed_at": a.observed_at, "estimate": True}
            (declining if why else good).append(row)
    rows = sorted(good, key=lambda r: -r["score"])
    declining.sort(key=lambda r: -r["score"])
    out = rows + (declining if include_declining else [])
    broke = sorted(breaks.values(), key=lambda r: -(r["prior_median"] - r["price_now"]) * min(r["units_now"], 20))
    return dm.add_credits({"items": out[:limit], "declining": declining[:limit] if not include_declining else [],
            "excluded_declining": len(declining) if not include_declining else 0, "estimate": True,
            "breaks": broke[:limit], "excluded_breaks": len(broke),
            "breaks_basis": (f"structural break = price {BREAK_FALL:.0%}+ below the median of the earlier days "
                             f"({BREAK_MIN_DAYS}+ days) with {BREAK_SUPPLY:g}x the usual units listed or more: a supply "
                             "shock or a repricing; listed apart and never offered as a dip to buy"),
            "days_of_history": have, "cut": cut, "rough": rough, "days_full": DIP_MIN_DAYS,
            "basis": (("ROUGH: only " + str(have) + " day(s) of daily prices (the full score needs "
                       + str(DIP_MIN_DAYS) + "+): the usual daily move is a guess from very few days and the "
                       "30-day trend filter needs " + str(DECLINE_MIN_DAYS) + "+ days; " if rough else "")
                      + f"daily market values on this house (houses used: this one), up to 30 days ({have} day(s) here); "
                      f"average = {EWMA_SPAN}-day EWMA; dip = more than {DIP_Z} x the usual daily move and "
                      f"{DIP_DROP:.0%}+ below it")},
        out[:limit], declining[:limit] if not include_declining else [])


def demand_jumps(repo, history, market_id: str, now: int, *, limit: int = 300, names: dict | None = None) -> dict:
    """Items whose estimated sales a day over the last JUMP_RECENT_DAYS days are JUMP_RATIO x those of the
    JUMP_PRIOR_DAYS days before (base JUMP_BASE_RATE+ a day), with whether the price has moved yet.
    Rates are sums of the daily sales estimates (demand2_daily, the best source per day as demand.daily)
    over the hours the snapshot pairs cover; nothing is extrapolated from a window with too few hours."""
    from . import demand as dm
    from .history import DAY_MS
    from .lifecycle import FIELDS
    today = epoch_day(now)
    first = today - JUMP_RECENT_DAYS - JUMP_PRIOR_DAYS + 1
    split = today - JUMP_RECENT_DAYS            # days after it are "recent"
    by: dict[str, list] = {}
    # the database leaves out items that can't reach the base rate (exact: the rate is over at least
    # JUMP_MIN_PRIOR_H hours, and the sum over both sources of a day is never under the better one's)
    least = JUMP_BASE_RATE * JUMP_MIN_PRIOR_H / 24
    for r in repo.query(f"""SELECT item_key, day, source, {', '.join(FIELDS)} FROM demand2_daily
                            WHERE market_id=? AND day BETWEEN ? AND ? AND item_key IN (
                              SELECT item_key FROM demand2_daily WHERE market_id=? AND day BETWEEN ? AND ?
                              GROUP BY item_key HAVING SUM(sales_est) >= ?)""",
                        (market_id, first, today, market_id, first, split, least)):
        by.setdefault(r["item_key"], []).append(r)
    basis = (f"estimated sales a day over the last {JUMP_RECENT_DAYS} days at {JUMP_RATIO:g}x or more of the "
             f"{JUMP_PRIOR_DAYS} days before, on {JUMP_BASE_RATE:g}+ a day before; needs {JUMP_MIN_RECENT_H} h / "
             f"{JUMP_MIN_PRIOR_H} h of snapshot pairs in the two windows, sales on {JUMP_MIN_SALE_DAYS}+ recent days and "
             f"{JUMP_MIN_EVENTS}+ separate buys; price moved = median daily value of the recent days {JUMP_PRICE_MOVE:.0%}+ "
             "away from the earlier days'")
    caveat = ("the sales estimate counts listings that left before they could expire, weighted for cancels: it "
              "includes some cancellations and relists, so a jump can be sellers reposting rather than buyers")
    if not by:
        return {"items": [], "estimate": True, "basis": "no data: no sales estimates for this house yet; " + basis,
                "caveat": caveat, "candidates": 0, "flat_price": 0, "price_moved": 0}
    cands = []
    short = 0
    for k, raw in by.items():
        rows = dm._best_per_day(raw)                      # one row per day, as demand.daily picks it
        rec = [r for r in rows if r["day"] > split and (r["pairs"] or 0)]
        pri = [r for r in rows if r["day"] <= split and (r["pairs"] or 0)]
        span_r = sum(r["span_ms"] for r in rec)
        span_p = sum(r["span_ms"] for r in pri)
        sold_p = sum(r["sales_est"] for r in pri)
        if not sold_p:
            continue                                     # nothing sold before: no base rate (not "0 -> jump")
        if span_r < JUMP_MIN_RECENT_H * 3_600_000 or span_p < JUMP_MIN_PRIOR_H * 3_600_000:
            short += 1
            continue
        rate_p = sold_p / (span_p / DAY_MS)
        rate_r = sum(r["sales_est"] for r in rec) / (span_r / DAY_MS)
        if rate_p < JUMP_BASE_RATE or rate_r < JUMP_RATIO * rate_p:
            continue
        if (sum(r["events"] for r in rec) < JUMP_MIN_EVENTS
                or sum(1 for r in rec if r["sales_est"] > 0) < JUMP_MIN_SALE_DAYS):
            continue                                     # one bought-out (or cancelled) stack
        cands.append((k, rate_r, rate_p, span_r, span_p, sum(r["events"] for r in rec)))
    keys = [c[0] for c in cands]
    price: dict[str, list] = {}
    for i in range(0, len(keys), 300):
        ch = keys[i:i + 300]
        for r in repo.query(f"SELECT item_key, day, market_value, units_listed FROM price_daily WHERE market_id=? "
                            f"AND item_key IN ({','.join('?' * len(ch))}) AND day BETWEEN ? AND ? AND market_value>0",
                            (market_id, *ch, first, today)):
            price.setdefault(r["item_key"], []).append((r["day"], r["market_value"], r["units_listed"]))
    from .prefetch import scope
    with scope(repo, market_id, keys, now):                # the items' demand rows in one read
        est = {k: dm.estimate(repo, market_id, k, now) for k in keys}
    out = []
    for k, rate_r, rate_p, span_r, span_p, events in cands:
        pr = price.get(k, [])
        p_rec = [v for d, v, _ in pr if d > split]
        p_pri = [v for d, v, _ in pr if d <= split]
        change = (median(p_rec) / median(p_pri) - 1) if (p_rec and p_pri) else None
        state = ("unknown" if change is None else "up" if change >= JUMP_PRICE_MOVE
                 else "down" if change <= -JUMP_PRICE_MOVE else "flat")
        d = est.get(k) or {}
        u_rec = [u for dd, _, u in pr if dd > split]
        out.append({"item_key": k, "name": (names or {}).get(k), "sold_per_day_recent": round(rate_r, 1),
                    "sold_per_day_before": round(rate_p, 1), "ratio": round(rate_r / rate_p, 2),
                    "recent_hours": round(span_r / 3_600_000, 1), "before_hours": round(span_p / 3_600_000, 1),
                    "recent_buys": events,
                    "price_recent": round(median(p_rec)) if p_rec else None,
                    "price_before": round(median(p_pri)) if p_pri else None,
                    "price_change": round(change, 3) if change is not None else None,
                    "price_state": state, "price_moved": None if change is None else state != "flat",
                    "units_listed": round(median(u_rec)) if u_rec else None,
                    "sold_per_day": d.get("units_per_day"), "sold_lo80": d.get("lo80"), "sold_hi80": d.get("hi80"),
                    "demand_trust": d.get("label"), **dm.external_keys(d),
                    "extra_per_day_value": round((rate_r - rate_p) * median(p_rec)) if p_rec else None,
                    "estimate": True})
    # flat price first (the price has not reacted yet), then the most extra copper a day changing hands
    out.sort(key=lambda x: (x["price_state"] != "flat", -(x["extra_per_day_value"] or 0)))
    return dm.add_credits({"items": out[:limit], "estimate": True, "basis": basis, "caveat": caveat, "candidates": len(out),
            "flat_price": sum(1 for x in out if x["price_state"] == "flat"),
            "price_moved": sum(1 for x in out if x["price_state"] in ("up", "down")),
            "price_unknown": sum(1 for x in out if x["price_state"] == "unknown"), "too_few_hours": short,
            "rules": {"recent_days": JUMP_RECENT_DAYS, "before_days": JUMP_PRIOR_DAYS, "ratio": JUMP_RATIO,
                      "base_per_day": JUMP_BASE_RATE, "price_move": JUMP_PRICE_MOVE}}, out[:limit])

"""Scorecard v2: which recommendation rules make gold after fees, compared with a random pick.

Two sources of evidence, never mixed:
  recorded  the BUY signals the Alerts feature actually raised (deal_alert, plus the rule and tags
            stored with each one in signal_tag from now on). Outcome: the item's daily market value
            `horizon` days later.
  replay    a walk-forward replay of the flip strategies and the stockpile rule over the daily price
            history: on each day a rule only sees the days before it. A rough check, labelled as
            such: it buys at the daily market value (not the real listings); it applies the live strategy
            rules (strategy_gate) with the demand evidence and volatility of each day.
For every signal: net return = (price at horizon x (1 - AH cut) - deposit per unit) / entry - 1. The
deposit is the one you actually paid for that item (your sale mail) when known, else left out (and
counted). Baseline = the average return of a random pick from the same pool: every other item at
that house priced on both days, within 4x of the signal's price (and, for the replay, with the
same history the rule requires). Returns are clipped to [-95%, +300%] so a mispriced 1c listing
can't swing an average.

Per rule (and per tag: risk, liquidity, provisional): number of signals, hit rate, mean net return
and mean return over the baseline with 90% intervals (a by-day block bootstrap: GI-048). A verdict needs at
least MIN_SIGNALS signals; below that the numbers are shown but nothing is claimed. A rule whose
whole 90% interval of net return is below zero "loses money" and is demoted: its rows are ranked
last and hidden behind a toggle on the Flipping page, and it raises no alerts.
"""
from __future__ import annotations

import json
import math
import statistics
from collections import defaultdict
import logging
log = logging.getLogger("goldintel.flipping.scorecard")

DAY_MS = 86_400_000
MIN_SIGNALS = 20
Z90 = 1.645
BOOT_REPS = 400               # block-bootstrap resamples (by day)
DEMAND_DAYS = 14              # replay: demand evidence = sales estimated in the 14 days before the signal
CLIP = (-0.95, 3.0)
BAND = 4.0                    # baseline pool: items priced within 4x of the signal's entry
MIN_POOL = 5
MIN_PRICE = 100               # replay: ignore items under 1s (junk listings dominate)
REPLAY_DAYS = 120
REPLAY_ITEMS = 400            # as many candidates as the Flipping page evaluates
CANDIDATE_BLOCK_DAYS = 7      # replay: the candidate pool is re-ranked weekly, from the 30 days before (GB-175)
UNRECORDED = "flip (rule not recorded)"

_MEMO: dict = {}
_REPLAY: dict = {}


def _clip(x: float) -> float:
    return max(CLIP[0], min(CLIP[1], x))


def ensure_table(repo) -> None:
    if repo.conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='signal_tag'").fetchone():
        return
    repo.conn.execute("""CREATE TABLE IF NOT EXISTS signal_tag (
        alert_key TEXT NOT NULL, created_at INTEGER NOT NULL, rule TEXT NOT NULL, strategy TEXT,
        risk TEXT, liquidity TEXT, provisional INTEGER, confidence REAL,
        PRIMARY KEY (alert_key, created_at))""")


def record(repo, alert_key: str, created_at: int, rule: str, opp: dict | None) -> None:
    """Store the rule and tags of a BUY signal the Alerts feature just announced."""
    ensure_table(repo)
    o = opp or {}
    repo.conn.execute("INSERT OR REPLACE INTO signal_tag VALUES (?,?,?,?,?,?,?,?)",
                      (alert_key, created_at, rule, o.get("strategy"), o.get("risk"), o.get("liquidity"),
                       int(bool(o.get("provisional"))) if o else None, o.get("confidence")))


def block_bootstrap_ci(xs: list[float], days: list[int], reps: int = BOOT_REPS, seed: int = 1729) -> list[float] | None:
    """90% interval of the mean of xs, resampling whole DAYS (GI-048): signals on the same day move together
    (one market), so an i.i.d. interval is too narrow. Deterministic (fixed seed). None below 5 values or
    with fewer than 2 distinct days (nothing to resample)."""
    if len(xs) < 5 or len(xs) != len(days):
        return None
    by: dict[int, list[float]] = defaultdict(list)
    for x, d in zip(xs, days):
        by[d].append(x)
    blocks = [(sum(v), len(v)) for v in by.values()]
    if len(blocks) < 2:
        return None
    import random
    rng = random.Random(seed)
    k = len(blocks)
    means = []
    for _ in range(reps):
        tot = cnt = 0
        for _ in range(k):
            s_, c_ = blocks[rng.randrange(k)]
            tot += s_
            cnt += c_
        means.append(tot / cnt)
    means.sort()
    lo, hi = means[int(0.05 * (reps - 1))], means[int(math.ceil(0.95 * (reps - 1)))]
    return [round(lo, 4), round(hi, 4)]


def stats(rets: list[float], base: list[float | None], min_n: int = MIN_SIGNALS, days: list[int] | None = None) -> dict:
    n = len(rets)
    out: dict = {"n": n, "wins": sum(1 for r in rets if r > 0)}
    out["hit_rate"] = round(out["wins"] / n, 3) if n else None
    out["mean_net"] = round(statistics.fmean(rets), 4) if n else None
    ex = [r - b for r, b in zip(rets, base) if b is not None]
    bs = [b for b in base if b is not None]
    out["mean_baseline"] = round(statistics.fmean(bs), 4) if bs else None
    out["mean_excess"] = round(statistics.fmean(ex), 4) if ex else None
    out["n_with_baseline"] = len(ex)

    def ci(xs):
        if len(xs) < 5:
            return None
        se = statistics.stdev(xs) / math.sqrt(len(xs))
        m = statistics.fmean(xs)
        return [round(m - Z90 * se, 4), round(m + Z90 * se, 4)]
    if days is not None and len(days) == n:
        ex_days = [d for d, b in zip(days, base) if b is not None]
        nb, eb = block_bootstrap_ci(rets, days), block_bootstrap_ci(ex, ex_days)
        # with too few distinct days to resample, nothing is claimed (rather than an overconfident interval)
        out["net_ci90"], out["excess_ci90"] = nb, eb
        out["ci_method"] = "by-day block bootstrap"
    else:
        out["net_ci90"], out["excess_ci90"] = ci(rets), ci(ex)
        out["ci_method"] = "normal approximation"
    out["demoted"] = False
    if n < min_n:
        out["verdict"] = f"too few signals to judge ({n} of {min_n} needed)"
        out["verdict_code"] = "too_few"
        return out
    nci, eci = out["net_ci90"], out["excess_ci90"]
    if nci and nci[1] < 0:
        out["verdict"], out["verdict_code"], out["demoted"] = "loses money after fees", "loses", True
    elif nci and nci[0] > 0 and eci and eci[0] > 0:
        out["verdict"], out["verdict_code"] = "makes money and beats a random pick", "beats_random"
    elif nci and nci[0] > 0:
        out["verdict"], out["verdict_code"] = "makes money, but not clearly more than a random pick", "profitable"
    elif eci and eci[1] < 0:
        out["verdict"], out["verdict_code"] = "worse than a random pick (not clearly losing)", "worse_than_random"
    else:
        out["verdict"], out["verdict_code"] = "no clear result yet", "unclear"
    return out


def _deposits(repo) -> dict[str, float]:
    """Deposit per unit you paid, from your sale mail (median per item)."""
    per: dict[str, list[float]] = defaultdict(list)
    for r in repo.query("SELECT item_id, quantity, deposit FROM auction_mail WHERE kind='sale' AND deposit>0 "
                        "AND quantity>0 AND item_id IS NOT NULL"):
        per[str(r["item_id"])].append(r["deposit"] / r["quantity"])
    return {k: statistics.median(v) for k, v in per.items()}


def _expire_odds(repo) -> dict[str, float]:
    """P(a listing of the item expires) from your auction mail: (expired + 1) / (sold + expired + 2), a uniform
    prior (no mail: 0.5). Each sale or expiry mail is one auction's outcome."""
    se: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for r in repo.query("SELECT item_id, kind, COUNT(*) n FROM auction_mail WHERE kind IN ('sale','expired') "
                        "AND item_id IS NOT NULL GROUP BY item_id, kind"):
        se[str(r["item_id"])][0 if r["kind"] == "sale" else 1] += int(r["n"] or 0)
    return {k: (e + 1) / (s + e + 2) for k, (s, e) in se.items()}


def deposit_losses(repo) -> dict[str, dict]:
    """Per item: the EXPECTED unrefunded deposit per unit = deposit paid per unit x P(expire) (decision 6,
    GB-057). The deposit on a sale mail came back with the sale: it is never a cost by itself; only the share
    of listings that expire loses it. {item: {"loss", "deposit", "p_expire"}}."""
    deps, odds = _deposits(repo), _expire_odds(repo)
    return {k: {"loss": d * odds.get(k, 0.5), "deposit": d, "p_expire": odds.get(k, 0.5)} for k, d in deps.items()}


BULK = [True]            # recorded(): the signals' daily values per house in a few reads (tests compare both)
DAY_CHUNK = 8            # days per statement when reading a house's values on the signal days


def _signal_values(repo, market_id: str, due: list, horizon: int) -> dict[str, tuple[list, list]]:
    """{item_key: (days ascending, values)} with market_value > 0, for the items of `due`, over the days any of
    their signals looks at ((d0, d0 + horizon]); one statement per 500 items."""
    if not due:
        return {}
    keys = sorted({r["item_key"] for r in due})
    lo = min(r["created_at"] // DAY_MS for r in due)
    hi = max(r["created_at"] // DAY_MS for r in due) + horizon
    out: dict[str, tuple[list, list]] = {}
    for i in range(0, len(keys), 500):
        ch = keys[i:i + 500]
        for r in repo.query(f"SELECT item_key, day, market_value FROM price_daily WHERE market_id=? AND item_key IN "
                            f"({','.join('?' * len(ch))}) AND day>? AND day<=? AND market_value>0 "
                            f"ORDER BY item_key, day", (market_id, *ch, lo, hi)):
            got = out.get(r["item_key"])
            if got is None:
                got = out[r["item_key"]] = ([], [])
            got[0].append(r["day"])
            got[1].append(r["market_value"])
    return out


def _newest_in(series: tuple[list, list] | None, d0: int, dh: int):
    """The value of the newest day in (d0, dh] (the per-signal query's ORDER BY day DESC LIMIT 1), or None."""
    from bisect import bisect_right
    if not series:
        return None
    i = bisect_right(series[0], dh)
    return series[1][i - 1] if i and series[0][i - 1] > d0 else None


def _house_days(repo, market_id: str, days: set) -> dict[int, dict[str, int]]:
    """{day: {item_key: market_value > 0}} of the house on `days`, DAY_CHUNK days per statement."""
    out: dict[int, dict[str, int]] = {d: {} for d in days}
    ds = sorted(days)
    for i in range(0, len(ds), DAY_CHUNK):
        ch = ds[i:i + DAY_CHUNK]
        for r in repo.query(f"SELECT item_key, day, market_value FROM price_daily WHERE market_id=? AND day IN "
                            f"({','.join('?' * len(ch))}) AND market_value>0", (market_id, *ch)):
            out[r["day"]][r["item_key"]] = r["market_value"]
    return out


def _day_pairs(repo, market_id: str, d0: int, dh: int, cache: dict) -> dict[str, tuple[int, int]]:
    k = (d0, dh)
    days = cache.get("days")
    if k not in cache and days is not None and d0 in days and dh in days:
        a, b = days[d0], days[dh]
        cache[k] = {key: (v0, b[key]) for key, v0 in a.items() if key in b}
    if k not in cache:
        rows = repo.query("""SELECT a.item_key, a.market_value v0, b.market_value vh FROM price_daily a
                             JOIN price_daily b ON b.market_id=a.market_id AND b.item_key=a.item_key AND b.day=?
                             WHERE a.market_id=? AND a.day=? AND a.market_value>0 AND b.market_value>0""",
                          (dh, market_id, d0))
        cache[k] = {r["item_key"]: (r["v0"], r["vh"]) for r in rows}
    return cache[k]


def _baseline(pairs: dict, entry: float, cut: float, dep_frac: float, exclude: str | None,
              allowed: set | None = None) -> float | None:
    rs = [_clip(vh * (1 - cut) / v0 - 1 - dep_frac) for key, (v0, vh) in pairs.items()
          if key != exclude and entry / BAND <= v0 <= entry * BAND and (allowed is None or key in allowed)]
    return statistics.fmean(rs) if len(rs) >= MIN_POOL else None


def recorded(svc, market_id: str, horizon: int, cut: float) -> dict:
    repo = svc.repo
    ensure_table(repo)
    now = svc.clock()
    tags = {(r["alert_key"], r["created_at"]): r for r in repo.query("SELECT * FROM signal_tag")}
    deps = {k: v["loss"] for k, v in deposit_losses(repo).items()}   # expected loss, not the refunded deposit
    cache: dict = {}
    groups: dict[tuple[str, str], tuple[list, list, list]] = defaultdict(lambda: ([], [], []))
    signals, dep_known, pending = [], 0, 0
    alerts = repo.query("SELECT * FROM deal_alert WHERE kind='buy_signal' AND market_id=? ORDER BY created_at DESC "
                        "LIMIT 2000", (market_id,))
    # the daily values every signal needs, read per house in a few statements (perf, 2026-12: a query per signal
    # and a two-day self-join per signal day): its item's newest value in (d0, d0 + horizon], and the house's values
    # on d0 and d0 + horizon for the baseline. The same rows and the same numbers (_baseline's mean is an fsum).
    due = [r for r in alerts if r["value"] and (now - r["created_at"]) / DAY_MS >= horizon]
    later = _signal_values(repo, market_id, due, horizon) if BULK[0] else None
    if later is not None:
        cache["days"] = _house_days(repo, market_id, {d for r in due for d in (r["created_at"] // DAY_MS,
                                                                                 r["created_at"] // DAY_MS + horizon)})
    for r in alerts:
        entry = r["value"]
        if not entry:
            continue
        if (now - r["created_at"]) / DAY_MS < horizon:
            pending += 1
            continue
        d0 = r["created_at"] // DAY_MS
        if later is not None:
            v = _newest_in(later.get(r["item_key"]), d0, d0 + horizon)
            h = {"v": v} if v is not None else None
        else:
            h = repo.one("SELECT market_value v FROM price_daily WHERE market_id=? AND item_key=? AND day>? AND day<=? "
                         "AND market_value>0 ORDER BY day DESC LIMIT 1", (market_id, r["item_key"], d0, d0 + horizon))
        if not h:
            continue
        dep = deps.get(str(r["item_key"]).split("|")[0])
        dep_known += dep is not None
        dep_frac = (dep or 0) / entry
        ret = _clip(h["v"] * (1 - cut) / entry - 1 - dep_frac)
        base = _baseline(_day_pairs(repo, market_id, d0, d0 + horizon, cache), entry, cut, dep_frac, r["item_key"])
        t = tags.get((r["alert_key"], r["created_at"]))
        rule = t["rule"] if t else UNRECORDED
        keys = [("rule", rule)]
        if t:
            keys += [(dim, str(t[dim])) for dim in ("risk", "liquidity") if t[dim]]
            if t["provisional"] is not None:
                keys.append(("provisional", "yes" if t["provisional"] else "no"))
        for k in keys:
            groups[k][0].append(ret)
            groups[k][1].append(base)
            groups[k][2].append(d0)
        signals.append({"item_key": r["item_key"], "at": r["created_at"], "rule": rule, "net_return": round(ret, 4),
                        "baseline": round(base, 4) if base is not None else None})
    return {"groups": groups, "evaluated": len(signals), "pending": pending, "deposit_known": dep_known,
            "signals": signals}


def demand_label_at(cover: dict[int, tuple[float, int]], day: int) -> str | None:
    """The demand model's trust label (market/demand.py) as it stood on `day`, from the 7 days of
    snapshot pairs before it: good (36+ h paired, pairs <= 2.2 h apart on average), rough (12+ h,
    <= 6.5 h), else poor; None without any pair (unknown). The noise-ratio part of the live rule
    needs the full estimate and is not replayed."""
    week = [cover[d] for d in range(day - 7, day) if d in cover]
    hours, pairs = sum(h for h, _ in week), sum(n for _, n in week)
    if not pairs:
        return None
    gap = hours / pairs
    if hours >= 36 and gap <= 2.2:
        return "good"
    if hours >= 12 and gap <= 6.5:
        return "rough"
    return "poor"


def replay_confidence(snap: tuple[int, str] | None, thin: bool, days: int, vol: float | None,
                      cover: dict[int, tuple[float, int]], day: int) -> float:
    """The confidence the live engine would have given that day's price: the shared trust model's
    score (market/quote.py) for a fresh observation from that day's source, with that day's snapshot
    count, depth, the days of history behind it, the volatility and the demand trust as they stood
    then (GI-048: the replay judges a rule by the confidence its gate really sees)."""
    from ..market.history import NEWEST_SCAN_MAX_MS, STALE_AFTER_MS
    from ..market.quote import score
    n, source = snap or (1, "blizzard_api")
    source = source or "blizzard_api"
    # price_daily rows filled from the data repo carry 'repo:blizzard_api' (sources/hub.REPO_SOURCE): the same
    # Blizzard data, told apart only for import bookkeeping. Scored as what it is; unknown names stay unknown (0.3).
    if source.startswith("repo:"):
        source = source[len("repo:"):]
    conf, _ = score(source=source, snapshots_24h=n, thin=thin, age_ms=0,
                    window_ms=STALE_AFTER_MS.get(source, NEWEST_SCAN_MAX_MS), days=days,
                    demand_label=demand_label_at(cover, day), volatility=vol, basis="live")
    return conf


def replay(svc, market_id: str, horizon: int, cut: float) -> dict:
    """Walk-forward replay of the flip strategies and the stockpile rule over daily market values."""
    from .engine import STRATEGIES
    repo = svc.repo
    today = svc.clock() // DAY_MS
    # the same candidates the Flipping page evaluates: the most-listed items of the 30 days BEFORE each day
    # (GB-175: not today's most-listed items, which would pick the pool with knowledge of the future). Ranked
    # once per week-long block, from the 30 days before the block's first day.
    first = today - REPLAY_DAYS
    pool_of: dict[int, set] = {}                 # block start day -> candidate items
    for b in range(first, today + 1, CANDIDATE_BLOCK_DAYS):
        pool_of[b] = {r["item_key"] for r in repo.query(
            "SELECT item_key, MAX(units_listed) u FROM price_daily WHERE market_id=? AND day>=? AND day<? "
            "GROUP BY item_key ORDER BY u DESC LIMIT ?", (market_id, b - 30, b, REPLAY_ITEMS))}
    keys = set().union(*pool_of.values()) if pool_of else set()

    def candidate(key: str, d: int) -> bool:
        b = first + ((d - first) // CANDIDATE_BLOCK_DAYS) * CANDIDATE_BLOCK_DAYS
        return key in pool_of.get(b, ())
    series: dict[str, dict[int, int]] = defaultdict(dict)
    # only the candidates' rows (perf: the house's every item was read and filtered here; json_each keeps it
    # one statement whatever the number of keys)
    kj = json.dumps(sorted(keys))
    for r in repo.query("SELECT item_key, day, market_value v FROM price_daily WHERE market_id=? AND day>=? "
                        "AND market_value>0 AND item_key IN (SELECT value FROM json_each(?))",
                        (market_id, today - REPLAY_DAYS - 30, kj)):
        if r["item_key"] in keys:
            series[r["item_key"]][r["day"]] = r["v"]
    # demand evidence the live engine requires (GI-013): estimated sales in the days before the signal
    sold: dict[str, dict[int, float]] = defaultdict(dict)
    cover: dict[str, dict[int, tuple[float, int]]] = defaultdict(dict)    # day -> (hours paired, pairs)
    try:
        for r in repo.query("SELECT item_key, day, SUM(sales_est) s, SUM(span_ms) sp, SUM(pairs) n FROM demand2_daily "
                            "WHERE market_id=? AND day>=? AND item_key IN (SELECT value FROM json_each(?)) "
                            "GROUP BY item_key, day", (market_id, today - REPLAY_DAYS - 30, kj)):
            if r["item_key"] in keys:
                if r["s"]:
                    sold[r["item_key"]][r["day"]] = r["s"]
                cover[r["item_key"]][r["day"]] = ((r["sp"] or 0) / 3_600_000, r["n"] or 0)
    except Exception as exc:  # noqa: BLE001 - no demand table: no demand evidence anywhere
        log.warning("scorecard: no demand evidence (demand2_daily unreadable): %s", exc)
    thin_by: dict[tuple[str, int], bool] = {}
    snaps_by: dict[tuple[str, int], tuple[int, str]] = {}
    for r in repo.query("SELECT item_key, day, listings, units_listed, snapshots, sources FROM price_daily "
                        "WHERE market_id=? AND day>=? AND item_key IN (SELECT value FROM json_each(?))",
                        (market_id, today - REPLAY_DAYS - 30, kj)):
        if r["item_key"] in keys:
            thin_by[(r["item_key"], r["day"])] = (r["units_listed"] or 0) < 5 or (r["listings"] or 0) < 3
            snaps_by[(r["item_key"], r["day"])] = (r["snapshots"] or 1, (r["sources"] or "").split(",")[0])
    from ..market.stats import trend as _trend
    from ..market.stats import volatility as _volatility
    from .engine import strategy_gate
    rules = {f"flip_{s.name}": s for s in STRATEGIES.values()}
    rules["below_long_run_median"] = None
    # rule -> (day, item, entry, the confidence the live engine would have shown that day: replay_confidence)
    hits: dict[str, list[tuple[int, str, float, float]]] = defaultdict(list)
    eligible: dict[tuple[str, int], set] = defaultdict(set)               # (rule, day) -> items in its pool
    returns: dict[tuple[int, str], float] = {}
    for key, s in series.items():
        days = sorted(s)
        last_hit: dict[str, int] = {}
        for i, d in enumerate(days):
            if d > today - horizon or d < today - REPLAY_DAYS:
                continue
            v = s[d]
            vh = next((s[x] for x in range(d + horizon, d, -1) if x in s), None)
            if vh is None or v < MIN_PRICE:
                continue
            past = [s[x] for x in days[max(0, i - 30):i] if x >= d - 30]
            if len(past) < 3:
                continue
            returns[(d, key)] = vh * (1 - cut) / v - 1
            med = statistics.median(past)
            # GI-048: the live engine's volatility (population stdev of daily log returns, market/stats.py),
            # not the spread of price levels
            vol = _volatility(past)
            tr = _trend([(x, s[x]) for x in days[max(0, i - 30):i] if x >= d - 30], 30)
            tr30 = tr.pct_change if tr else None
            if not candidate(key, d):
                continue
            seen = sum(v_ for dd, v_ in sold.get(key, {}).items() if d - DEMAND_DAYS <= dd < d)
            # demand evidence as it stood that day (GB-175): snapshot pairs in the days before, never after
            known = any(d - DEMAND_DAYS <= dd < d and (pn or 0) > 0 for dd, (_, pn) in cover.get(key, {}).items())
            conf = replay_confidence(snaps_by.get((key, d)), thin_by.get((key, d), True), len(past), vol,
                                     cover.get(key, {}), d)
            for name, st in rules.items():
                need = 14 if st is None else st.min_history_days
                if len(past) < min(need, 30):
                    continue
                eligible[(name, d)].add(key)
                if st is None:
                    old = s.get(next((x for x in days[:i] if x >= d - 30), d))
                    trend = (past[-1] / old - 1) if old else 0
                    hit = v <= 0.8 * med and trend > -0.1 and (vol if vol is not None else 1) < 0.3
                else:
                    # the live strategy's own gates (confidence, demand evidence, volatility) ...
                    gate = strategy_gate(st, volatility=vol, confidence=conf, manipulation=False,
                                         demand_known=known, demand_positive=seen > 0)
                    # ... and its resale anchor: a falling market isn't assumed to recover
                    resale = min(med, v) if (tr30 is not None and tr30 < -0.15) else med
                    hit = not gate and v <= resale * (1 - cut) / (1 + st.min_roi)
                if hit and d >= last_hit.get(name, -10**9) + horizon:      # one signal per item per horizon
                    last_hit[name] = d
                    hits[name].append((d, key, v, conf))
    import bisect
    pools: dict[tuple[str, int], tuple[list, list]] = {}

    def pool(name: str, d: int):
        """(entry prices sorted, prefix sums of clipped returns) of a rule's pool on a day."""
        k = (name, d)
        if k not in pools:
            xs = sorted((series[i][d], _clip(returns[(d, i)])) for i in eligible[k] if (d, i) in returns)
            pre = [0.0]
            for _, r in xs:
                pre.append(pre[-1] + r)
            pools[k] = ([x for x, _ in xs], pre)
        return pools[k]
    groups = {}
    signals: list[dict] = []          # every replayed signal with its confidence (services/calibration.py)
    for name in rules:
        rets, base, hdays = [], [], []
        for d, key, v, conf in hits.get(name, []):
            r = _clip(returns[(d, key)])
            rets.append(r)
            hdays.append(d)
            prices, pre = pool(name, d)
            lo, hi = bisect.bisect_left(prices, v / BAND), bisect.bisect_right(prices, v * BAND)
            n = hi - lo - 1                                    # without the signal's own item
            base.append((pre[hi] - pre[lo] - r) / n if n >= MIN_POOL else None)
            signals.append({"rule": name, "day": d, "item_key": key, "entry": v, "conf": round(conf, 4),
                            "net_return": r, "baseline": base[-1]})
        groups[("rule", name)] = (rets, base, hdays)
    return {"groups": groups, "days": REPLAY_DAYS, "items": len(series), "signals": signals}


def replay_cached(svc, market_id: str, horizon: int) -> dict:
    """The walk-forward replay of `market_id` at `horizon`, from the same once-a-day memo evaluate() uses (one
    replay serves the Scorecard and the confidence calibration, services/calibration.py)."""
    from ..fees import cut_rate
    rkey = (getattr(svc.repo, "path", id(svc.repo)), market_id, horizon, svc.clock() // DAY_MS)
    rep = _REPLAY.get(rkey)
    if rep is None:
        rep = replay(svc, market_id, horizon, cut_rate(svc.house_type(market_id)))
        if len(_REPLAY) > 16:
            _REPLAY.clear()
        _REPLAY[rkey] = rep
    return rep


def _table(groups: dict, source: str) -> list[dict]:
    out = []
    for (dim, val), g in groups.items():
        rets, base = g[0], g[1]
        out.append({"dimension": dim, "value": val, "source": source,
                    **stats(rets, base, days=g[2] if len(g) > 2 else None)})
    out.sort(key=lambda x: (x["dimension"] != "rule", x["dimension"], -x["n"]))
    return out


def evaluate(svc, market_id: str, horizon: int = 7, with_replay: bool = True) -> dict:
    from ..fees import cut_rate
    from ..market.analysis import data_token
    cut = cut_rate(svc.house_type(market_id))
    ensure_table(svc.repo)
    n_alerts = svc.repo.one("SELECT COUNT(*) n, MAX(created_at) t FROM deal_alert WHERE kind='buy_signal' AND market_id=?",
                            (market_id,))
    key = (getattr(svc.repo, "path", id(svc.repo)), market_id, horizon, with_replay, data_token(svc.repo),
           n_alerts["n"], n_alerts["t"], svc.clock() // 3_600_000)
    if key in _MEMO:
        return _MEMO[key]
    rec = recorded(svc, market_id, horizon, cut)
    rows = _table(rec["groups"], "recorded")
    rep = None
    if with_replay:                     # daily prices: replay once a day per house (it takes a second or two)
        rkey = (key[0], market_id, horizon, svc.clock() // DAY_MS)
        rep = _REPLAY.get(rkey)
        if rep is None:
            rep = replay(svc, market_id, horizon, cut)
            if len(_REPLAY) > 16:
                _REPLAY.clear()
            _REPLAY[rkey] = rep
    rep_rows = _table(rep["groups"], "replay") if rep else []
    demoted = {}
    for r in rows + rep_rows:
        if not r["demoted"]:
            continue
        k = (r["dimension"], r["value"])
        # recorded evidence wins over the replay when it has enough signals
        if r["source"] == "replay" and any(x["dimension"] == r["dimension"] and x["value"] == r["value"]
                                           and x["verdict_code"] != "too_few" for x in rows):
            continue
        demoted[f"{k[0]}:{k[1]}"] = {"dimension": k[0], "value": k[1], "source": r["source"], "n": r["n"],
                                     "mean_net": r["mean_net"], "net_ci90": r["net_ci90"]}
    tested = sum(1 for r in rows + rep_rows if r["verdict_code"] != "too_few")
    hist = history_depth(svc.repo, market_id, svc.clock() // DAY_MS, horizon)
    res = {"horizon_days": horizon, "cut_rate": cut, "min_signals": MIN_SIGNALS, "rules": rows, "replay": rep_rows,
           "primary": primary(rows, rep_rows), "history": hist,
           "replay_days": rep["days"] if rep else None, "evaluated": rec["evaluated"], "pending": rec["pending"],
           "deposit_known": rec["deposit_known"], "demoted": demoted,
           "notes": [
               "net return = price after the horizon minus the AH cut and the deposit you paid for that item "
               "(from your sale mail; left out when unknown), vs the signal's price",
               "baseline = the average return of a random item at this house priced within 4x of the signal, "
               "over the same days: the gap shows whether the rule picks better than chance",
               f"a verdict needs {MIN_SIGNALS}+ signals; 90% intervals resample whole days (signals on the same "
               f"day move together, so a per-signal interval would be too narrow). With "
               f"{tested} verdicts on this page, about {tested // 10} could look significant by chance",
               f"primary = a rule's own recorded signals once it has {MIN_SIGNALS}+ of them, else the replay "
               "(labelled 'replayed on past prices', with its sample size); both are shown side by side",
               "replay: walk-forward over daily market values, one signal per item per horizon, through the live "
               "strategy rules (volatility of daily log returns, the trust model's confidence for that day's price, demand "
               "evidence in the 14 days before, no recovery assumed in a falling market); buys at the daily value, "
               "not real listings, and can't see the manipulation flag. A rough check, not a record",
               "a rule whose whole 90% interval of net return is below zero is demoted: ranked last and "
               "hidden on the Flipping page (a toggle shows it), and it raises no alerts"]}
    if len(_MEMO) > 16:
        _MEMO.clear()
    _MEMO[key] = res
    return res


PRIMARY_LABEL = {"live": "your recorded signals", "replay": "replayed on past prices"}


def primary(rows: list[dict], rep_rows: list[dict]) -> list[dict]:
    """One row per rule: its live (recorded) result once it has MIN_SIGNALS live signals, else the
    walk-forward replay, labelled as such, with both sides kept for a side-by-side view."""
    keep = ("n", "hit_rate", "mean_net", "net_ci90", "mean_baseline", "mean_excess", "excess_ci90", "verdict",
            "verdict_code", "demoted")
    live = {r["value"]: r for r in rows if r["dimension"] == "rule"}
    rep = {r["value"]: r for r in rep_rows if r["dimension"] == "rule"}
    out = []
    for name in sorted(set(live) | set(rep)):
        lv, rp = live.get(name), rep.get(name)
        n_live = lv["n"] if lv else 0
        if n_live >= MIN_SIGNALS:
            src, use = "live", lv
        elif rp and rp["n"] > 0:
            src, use = "replay", rp
        elif lv:
            src, use = "live", lv
        else:
            continue
        out.append({"rule": name, "source": src, "source_label": PRIMARY_LABEL[src], **{k: use[k] for k in keep},
                    "live": {k: lv[k] for k in keep} if lv else None, "replay": {k: rp[k] for k in keep} if rp else None,
                    "live_signals": n_live, "live_needed": max(0, MIN_SIGNALS - n_live)})
    out.sort(key=lambda r: (r["source"] != "live", -r["n"], r["rule"]))
    return out


def history_depth(repo, market_id: str, today: int, horizon: int) -> dict:
    """Days of daily prices at this house, and how many the replay needs to score a signal: 3 earlier
    days for the rule plus the horizon after it (rules with a longer history requirement need more)."""
    r = repo.one("SELECT COUNT(DISTINCT day) n, MIN(day) lo, MAX(day) hi FROM price_daily WHERE market_id=? "
                 "AND day>=? AND market_value>0", (market_id, today - REPLAY_DAYS - 30))
    from .engine import STRATEGIES
    span = (today - r["lo"] + 1) if r["lo"] is not None else 0
    per = {f"flip_{st.name}": max(3, min(st.min_history_days, 30)) + horizon + 1 for st in STRATEGIES.values()}
    per["below_long_run_median"] = 14 + horizon + 1
    need = min(per.values())
    return {"days": r["n"] or 0, "first_day": r["lo"], "last_day": r["hi"], "span_days": span,
            "replay_needs_days": need, "replay_in_days": max(0, need - span),
            "rule_needs_days": {k: {"days": v, "in_days": max(0, v - span)} for k, v in sorted(per.items())}}


def demotions(svc, market_id: str) -> dict:
    """{'rule:flip_balanced': {...}, 'risk:high': {...}} for the rules the scorecard demoted. Recorded
    signals only plus the replay; cheap after the first call (memoised per data change and hour)."""
    try:
        return evaluate(svc, market_id)["demoted"]
    except Exception:  # noqa: BLE001 - a scorecard failure must never break the flip list
        return {}


def apply(svc, market_id: str, opps: list[dict], signals: list[dict]) -> dict:
    """Mark (and rank last) the opportunities and BUY signals that a demoted rule produced."""
    dem = demotions(svc, market_id)
    if not dem:
        return dem

    def why(o: dict) -> dict | None:
        keys = [f"rule:flip_{o.get('strategy')}", f"risk:{o.get('risk')}", f"liquidity:{o.get('liquidity')}",
                f"provisional:{'yes' if o.get('provisional') else 'no'}"]
        return next((dem[k] for k in keys if k in dem), None)
    for o in opps:
        d = why(o)
        if d:
            o["demoted"] = d
    opps.sort(key=lambda o: bool(o.get("demoted")))           # stable: demoted last, order kept otherwise
    for s in signals:
        if s.get("signal") == "BUY_NOW" and f"rule:{s.get('rule')}" in dem:
            s["demoted"] = dem[f"rule:{s.get('rule')}"]
    return dem

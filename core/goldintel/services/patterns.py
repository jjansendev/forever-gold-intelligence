"""Weekly price patterns as page payloads (method: market/patterns.py, docs/WEEKLY_PATTERNS.md).

item_weekly_profile   one item's day-of-week and hour-of-week profile, for the item page
house_weekly_patterns the recurring buy-low / sell-high weekly patterns of one house, best net after the AH cut first

Both say plainly how much history there is. With fewer than MIN_WEEKS weeks behind the buckets the result is
status "not_enough_weeks" and no pattern: nothing is invented from a week or two of data. Every pattern carries
its evidence class ("observed pattern" | "estimate"), confidence, the age of its newest data, the AH cut it was
netted of, and states that the deposit is not included. Prices in copper are estimates (the latest 7-day median
times the bucket's level), never guarantees.
"""
from __future__ import annotations

from statistics import median

DAY_MS = 86_400_000
HOUR_MS = 3_600_000
DEFAULT_WEEKS = 12            # day of week: up to 12 weeks of daily history
DEFAULT_BLOCK_H = 6           # hour of week: 6-hour blocks (28 buckets)
MIN_PRICE = 100               # items under 1s: junk listings dominate their market value
CANDIDATES = 300              # house list: the most-listed items with enough history
STALE_AFTER_S = 2 * 86_400
CAVEAT = ("A weekly rhythm seen in the past is not a promise: a patch, a new farm or a change in raid "
          "schedules can end it. Estimates at past prices; no profit is guaranteed.")


def _cut(svc, market_id: str) -> tuple[float, str]:
    from ..fees import cut_rate
    ht = svc.house_type(market_id)
    return cut_rate(ht), ht


def _daily_series(repo, market_id: str, item_key: str, day0: int, day1: int) -> list[tuple[int, int]]:
    return [(r["day"], r["market_value"]) for r in repo.query(
        "SELECT day, market_value FROM price_daily WHERE market_id=? AND item_key=? AND day BETWEEN ? AND ? "
        "AND market_value > 0 ORDER BY day", (market_id, item_key, day0, day1))]


def _hourly_points(repo, market_id: str, keys: list[str], day0: int, day1: int) -> dict[str, list[tuple[int, int]]]:
    from ..market.hours import load_rows
    rows = load_rows(repo, market_id, keys, day0, day1)
    return {k: [(h, mv) for h, mv, _u, n, _s, _c in rs if n and mv] for k, rs in rows.items()}


def _history(repo, market_id: str, day0: int, day1: int, item_key: str | None = None) -> dict:
    """How much history there is (house-wide, or for one item): distinct days and whole weeks."""
    where, args = ("AND item_key=?", (item_key,)) if item_key else ("", ())
    d = repo.one(f"SELECT COUNT(DISTINCT day) n, MIN(day) a, MAX(day) z FROM price_daily WHERE market_id=? "
                 f"AND day BETWEEN ? AND ? AND market_value > 0 {where}", (market_id, day0, day1, *args)) or {}
    h = repo.one(f"SELECT COUNT(DISTINCT day) n, MIN(day) a, MAX(day) z FROM price_hourly WHERE market_id=? "
                 f"AND day BETWEEN ? AND ? {where}", (market_id, day0, day1, *args)) or {}
    dn, hn = int(d.get("n") or 0), int(h.get("n") or 0)
    return {"daily_days": dn, "daily_weeks": round(dn / 7, 1), "daily_first_day": d.get("a"), "daily_last_day": d.get("z"),
            "hourly_days": hn, "hourly_weeks": round(hn / 7, 1), "hourly_first_day": h.get("a"),
            "hourly_last_day": h.get("z")}


def _typical(series: list[tuple[int, float]], pat: dict, cut: float) -> dict:
    """Copper estimates for a pattern: the latest 7 days' median as the baseline, times each bucket's level."""
    last = [v for _d, v in series[-7:] if v]
    if not last:
        return {"baseline": None, "buy_unit": None, "sell_unit": None, "net_unit": None}
    base = median(last)
    buy = round(base * (1 + pat["buy_rel"]))
    sell = round(base * (1 + pat["sell_rel"]))
    return {"baseline": round(base), "buy_unit": buy, "sell_unit": sell,
            "net_unit": round(sell * (1 - cut)) - buy, "basis": "median of the last 7 daily market values x the bucket's level"}


def _trust(conf: float | None, observed_at: int | None, now: int, provisional: bool) -> dict:
    from ..trust_rows import snapshot_trust
    return snapshot_trust(conf, observed_at, now, basis="weekly_pattern", provisional=provisional,
                          stale_after_s=STALE_AFTER_S)


def _profiles(series, hourly, cut: float, tz, block_hours: int, seed: int = 7) -> tuple[dict, dict]:
    from ..market.patterns import daily_cells, hourly_cells, profile_stats
    daily = profile_stats(daily_cells(series), cut=cut, seed=seed)
    hour = profile_stats(hourly_cells(hourly, tz, block_hours), cut=cut, block_hours=block_hours, seed=seed + 1)
    return daily, hour


def _pattern_row(kind: str, prof: dict, series, cut: float, observed_at: int | None, now: int) -> dict | None:
    pat = prof.get("pattern")
    if not pat:
        return None
    row = {**pat, "view": kind, "typical": _typical(series, pat, cut)}
    row.update(_trust(pat["confidence"], observed_at, now, pat["evidence"] != "observed pattern"))
    return row


def item_weekly_profile(svc, market_id: str, item_key: str, *, weeks: int = DEFAULT_WEEKS,
                        block_hours: int = DEFAULT_BLOCK_H, tz_name: str | None = None, tz_offset: int | None = None,
                        now: int | None = None) -> dict:
    """The item page's weekly profile: day of week (daily history, UTC days) and hour of week (hourly history,
    `block_hours` blocks in the given zone), each bucket's level against the centred 7-day median, and the
    pattern when one beats noise. status: "ok" (a pattern), "no_pattern" (tested, none), "not_enough_weeks",
    "no_data"."""
    from ..market.hours import KEEP_DAYS, tz_from
    from ..market.patterns import MIN_WEEKS
    now = int(now if now is not None else svc.clock())
    weeks = max(MIN_WEEKS, min(52, int(weeks)))
    today = now // DAY_MS
    day0 = today - weeks * 7
    cut, ht = _cut(svc, market_id)
    tz, label = tz_from(tz_name, tz_offset)
    series = _daily_series(svc.repo, market_id, item_key, day0, today)
    hourly = _hourly_points(svc.repo, market_id, [item_key], today - KEEP_DAYS, today).get(item_key, [])
    hourly = [(h, v) for h, v in hourly if h * HOUR_MS <= now]
    hist = _history(svc.repo, market_id, day0, today, item_key)
    daily, hour = _profiles(series, hourly, cut, tz, block_hours)
    last_obs = min(now, (series[-1][0] + 1) * DAY_MS - 1) if series else None
    if hourly:
        last_obs = max(last_obs or 0, max(h for h, _ in hourly) * HOUR_MS)
    rows = [r for r in (_pattern_row("day_of_week", daily, series, cut, last_obs, now),
                        _pattern_row("hour_of_week", hour, series, cut, last_obs, now)) if r]
    rows.sort(key=lambda r: (r["evidence"] != "observed pattern", -(r["net_after_cut"])))
    if not series and not hourly:
        status = "no_data"
    elif rows:
        status = "ok"
    elif daily.get("status") == "not_enough_weeks" and hour.get("status") == "not_enough_weeks":
        status = "not_enough_weeks"
    else:
        status = "no_pattern"
    name = svc.names([item_key]).get(item_key) if hasattr(svc, "names") else None
    return {"market_id": market_id, "item_key": item_key, "name": name, "house_type": ht, "cut": cut,
            "status": status, "history": hist, "min_weeks": MIN_WEEKS, "tz": label, "block_hours": block_hours,
            "day_of_week": daily, "hour_of_week": hour, "patterns": rows, "best": rows[0] if rows else None,
            "data_as_of": last_obs, "age": None if last_obs is None else max(0, (now - last_obs) // 1000),
            "note": _note(status, hist, MIN_WEEKS), "caveat": CAVEAT,
            "method": "deviation from the centred 7-day median; per-week medians per bucket; permutation test "
                      "within weeks and a by-week bootstrap 90% interval (docs/WEEKLY_PATTERNS.md)"}


def _note(status: str, hist: dict, min_weeks: int) -> str | None:
    if status == "not_enough_weeks":
        return (f"not enough weeks: a weekly pattern needs {min_weeks}+ weeks of data per weekday; this has "
                f"{hist['daily_days']} days of daily and {hist['hourly_days']} days of hourly history")
    if status == "no_data":
        return "no price history for this item at this house"
    if status == "no_pattern":
        return "tested: no weekly pattern beats noise"
    return None


def house_weekly_patterns(svc, market_id: str, *, weeks: int = DEFAULT_WEEKS, top: int = 20,
                          candidates: int = CANDIDATES, block_hours: int = DEFAULT_BLOCK_H,
                          tz_name: str | None = None, tz_offset: int | None = None, now: int | None = None) -> dict:
    """The house's recurring weekly patterns: the `candidates` most-listed items (1s+, enough days of history)
    each tested as item_weekly_profile does; reliable patterns, most net after the AH cut first (patterns that do
    not survive the cut are counted, not listed). With too little history for any item the result is
    "not_enough_weeks" at once (no per-item work)."""
    from ..market.hours import KEEP_DAYS, tz_from
    from ..market.patterns import MIN_WEEKS, P_LIMIT
    now = int(now if now is not None else svc.clock())
    weeks = max(MIN_WEEKS, min(52, int(weeks)))
    today = now // DAY_MS
    day0 = today - weeks * 7
    cut, ht = _cut(svc, market_id)
    tz, label = tz_from(tz_name, tz_offset)
    hist = _history(svc.repo, market_id, day0, today)
    need_days = MIN_WEEKS * 7
    base = {"market_id": market_id, "house_type": ht, "cut": cut, "history": hist, "min_weeks": MIN_WEEKS,
            "weeks_window": weeks, "tz": label, "block_hours": block_hours, "patterns": [], "tested": 0,
            "permutation_tested": 0, "significant": 0, "unprofitable_after_cut": 0, "expected_false_positives": 0.0, "caveat": CAVEAT,
            "generated_at": now}
    use_daily = hist["daily_days"] >= need_days
    use_hourly = hist["hourly_days"] >= need_days
    if not use_daily and not use_hourly:
        return {**base, "status": "not_enough_weeks", "note": _note("not_enough_weeks", hist, MIN_WEEKS),
                "data_as_of": None if hist["daily_last_day"] is None else min(now, (hist["daily_last_day"] + 1) * DAY_MS - 1)}
    keys = [r["item_key"] for r in svc.repo.query(
        "SELECT item_key, COUNT(*) n, AVG(units_listed) u, MAX(market_value) mx FROM price_daily WHERE market_id=? "
        "AND day BETWEEN ? AND ? AND market_value > 0 GROUP BY item_key HAVING n >= ? AND mx >= ? "
        "ORDER BY u DESC, item_key LIMIT ?", (market_id, day0, today, need_days, MIN_PRICE, int(candidates)))]
    hourly_all = _hourly_points(svc.repo, market_id, keys, today - KEEP_DAYS, today) if use_hourly else {}
    names = svc.names(keys) if keys else {}
    rows: list[dict] = []
    tested = perm = sig = unprofitable = 0
    newest = None
    for k in keys:
        series = _daily_series(svc.repo, market_id, k, day0, today)
        hourly = [(h, v) for h, v in hourly_all.get(k, []) if h * HOUR_MS <= now]
        daily, hour = _profiles(series if use_daily else [], hourly, cut, tz, block_hours)
        last_obs = min(now, (series[-1][0] + 1) * DAY_MS - 1) if series else None
        if hourly:
            last_obs = max(last_obs or 0, max(h for h, _ in hourly) * HOUR_MS)
        newest = max(newest or 0, last_obs or 0) or newest
        for view, prof in (("day_of_week", daily), ("hour_of_week", hour)):
            if prof.get("status") == "tested":
                tested += 1
            if prof.get("p") is not None:
                perm += 1
            r = _pattern_row(view, prof, series, cut, last_obs, now)
            if not r:
                continue
            sig += 1
            if not r["profitable_after_cut"]:
                unprofitable += 1
                continue
            rows.append({"item_key": k, "name": names.get(k), **r})
    rows.sort(key=lambda r: (r["evidence"] != "observed pattern", -r["net_ci90"][0] if r.get("net_ci90") else 0,
                             -r["net_after_cut"]))
    return {**base, "status": "ok" if rows else "no_pattern", "patterns": rows[:max(1, int(top))],
            "items": len(keys), "tested": tested, "permutation_tested": perm, "significant": sig, "unprofitable_after_cut": unprofitable,
            "expected_false_positives": round(perm * P_LIMIT, 1),
            "views": {"day_of_week": use_daily, "hour_of_week": use_hourly},
            "data_as_of": newest, "age": None if not newest else max(0, (now - newest) // 1000),
            "note": None if rows else ("tested: no weekly pattern that beats noise and survives the AH cut"),
            "method": "per item as on the item page; only patterns whose 90% interval of the net after the cut is "
                      "above 0 are listed"}

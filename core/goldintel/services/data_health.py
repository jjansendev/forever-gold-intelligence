"""Data health: per house, how current and complete the market data is, and what that does to recommendations.

`data_health(repo, now)` is read-only, makes no network request, and EXTENDS sources/pipeline_health.health
(the shared data repo's report, returned whole under "pipeline": nothing of it is changed). It adds, from this
app's own tables:

  per house (every market with a scan in the last WINDOW_DAYS days, or listed by the pipeline report):
    newest_scan       the newest complete scan (ingest_batch, any source): when, its age, its source
    freshness         live | aging | stale, by the SAME rule item rows use (market/history.live_price):
                        live    age <= STALE_AFTER_MS[source] (Blizzard 2 h, addon 6 h, ...)
                        aging   older, but the newest scan of the house and <= NEWEST_SCAN_MAX_MS (12 h): rows
                                still show it as current, with a lower confidence and an "N h old" note
                        stale   older than 12 h: item rows are not live (flag "stale"); the post-price card is
                                hidden and sell quotes fall back to the lower of the median and the last price
    cadence_7d        clock hours of the last 7 days with at least one complete scan, the missing hours (as
                      ranges), the largest gap; gaps over market/lifecycle.MAX_GAP_MS (12 h) are gaps the demand
                      classifier does not pair across (no sales measured there)
    source_disagreement  data_quality_issue kind "source_disagreement" in the window (two sources' daily
                      market values more than 25% apart: market/history.DISAGREEMENT_TOLERANCE)
    price_jumps       items whose newest daily market value is a spike / crash by the analysis's own rule
                      (market/analysis.SPIKE_MIN_DEVIATION and SPIKE_SIGMA against the 30-day median and
                      volatility, 7+ days of history), re-run on the daily values (the item page tests the live
                      value: the counts can differ by an hour's movement)
    structural_breaks market/watch.house_breaks on the newest day (price halved with 3x the usual supply)
    effects           [{"code", "severity", "affects_recommendations", "how"}]: what each finding does to the
                      numbers today, in words ("house X stale 14 h: its rows read Stale")
  import_failures     the pipeline report's integrity / transport failures and last import, classified
                      (sources/hub.INTEGRITY = the file's fault, the rest transport: retried)
  addon               when the addon's SavedVariables file was last imported (autowatch) and its state; the
                      newest addon scan per house. The file's path is not returned (it holds the user name).

Unknown is never zero and never healthy: a check that cannot be made is None and listed in `unknown`.
"""
from __future__ import annotations

import logging
import math
import statistics
import threading
import time
from typing import Any

log = logging.getLogger("goldintel.services.data_health")

H = 3_600_000
DAY_MS = 86_400_000
WINDOW_DAYS = 7
LIST_MAX = 20
RANK = {"healthy": 0, "unknown": 1, "degraded": 2, "failing": 3}


def _worse(a: str, b: str) -> str:
    return a if RANK[a] >= RANK[b] else b


def _hours_text(ms: int | None) -> str:
    return "unknown" if ms is None else f"{ms / H:.1f} h" if ms < 10 * H else f"{round(ms / H)} h"


def _cadence(times: list[int], start: int, now: int) -> dict:
    """Clock hours of [start, now) with a scan, the missing ones as ranges, and the largest gap."""
    first_h, last_h = start // H, (now - 1) // H
    have = {t // H for t in times if start <= t < now}
    total = last_h - first_h + 1
    missing: list[dict] = []
    run = None
    n_missing = 0
    for h in range(first_h, last_h + 1):
        if h in have:
            if run is not None:
                missing.append(run)
                run = None
            continue
        n_missing += 1
        if run is None:
            run = {"from": h * H, "to": (h + 1) * H, "hours": 1}
        else:
            run["to"] = (h + 1) * H
            run["hours"] += 1
    if run is not None:
        missing.append(run)
    inside = sorted(t for t in times if start <= t < now)
    edges = [start] + inside + [now]
    gaps = [b - a for a, b in zip(edges, edges[1:])]
    steps = [b - a for a, b in zip(inside, inside[1:]) if b > a]
    from ..market import lifecycle
    return {"hours_in_window": total, "hours_with_scan": len(have), "hours_missing": n_missing,
            "missing_ranges": sorted(missing, key=lambda r: -r["hours"])[:LIST_MAX],
            "missing_ranges_total": len(missing),
            "largest_gap_ms": max(gaps) if inside else None,
            "median_interval_ms": int(statistics.median(steps)) if steps else None,
            "scans": len(inside),
            "gaps_over_demand_limit": sum(1 for g in gaps if g > lifecycle.MAX_GAP_MS) if inside else None,
            "demand_gap_limit_ms": lifecycle.MAX_GAP_MS}


def _freshness(age: int | None, source: str | None) -> dict:
    from ..market.history import NEWEST_SCAN_MAX_MS, STALE_AFTER_MS
    if age is None:
        return {"state": "unknown", "stale_after_ms": None, "current_until_ms": NEWEST_SCAN_MAX_MS}
    lim = STALE_AFTER_MS.get(source or "", 24 * H)
    if age <= lim:
        st = "live"
    elif age <= NEWEST_SCAN_MAX_MS:
        st = "aging"
    else:
        st = "stale"
    return {"state": st, "stale_after_ms": lim, "current_until_ms": max(lim, NEWEST_SCAN_MAX_MS),
            "rule": "market/history.live_price: live within the source's window; the newest scan of the house "
                    "still counts as current up to 12 h (lower confidence); older: not live"}


# The jump and break checks read 30 days of every item's daily values: on a large house that is tens of seconds,
# and a second request ran them again in parallel (0.26.0: Data health took 108 s and slowed the Trading Desk).
# One computation per (database, house, day) at a time, kept CHECK_TTL_S; others wait for it rather than repeat it.
CHECK_TTL_S = 1800
_CHECKS: dict[tuple, tuple[float, Any]] = {}
_CHECK_LOCK = threading.Lock()


def _checked(repo, kind: str, market_id: str, day_now: int, fn):
    key = (str(getattr(repo, "cache_id", id(repo))), kind, market_id, day_now)
    with _CHECK_LOCK:                              # one at a time: a second request waits and reuses the first
        hit = _CHECKS.get(key)
        if hit and time.monotonic() - hit[0] < CHECK_TTL_S:
            return hit[1]
        out = fn()
        if len(_CHECKS) > 64:
            _CHECKS.clear()
        _CHECKS[key] = (time.monotonic(), out)
        return out


def price_jumps(repo, market_id: str, day_now: int) -> list[dict[str, Any]]:
    """Items whose market value on `day_now` is a spike / crash by market/analysis's rule over the 30 days up to it
    (kept CHECK_TTL_S per house and day)."""
    return _checked(repo, "jumps", market_id, day_now, lambda: _price_jumps(repo, market_id, day_now))


def _price_jumps(repo, market_id: str, day_now: int) -> list[dict[str, Any]]:
    from ..market.analysis import SPIKE_MIN_DEVIATION, SPIKE_SIGMA
    from ..market.stats import median_value, volatility
    lo = day_now - 29
    k = 1 + SPIKE_MIN_DEVIATION
    # one read of the window (a pre-filter on min / max keeps most items on a volatile house: measured 36k of 44k)
    per: dict[str, list] = {}
    for r in repo.query("SELECT item_key, day, market_value FROM price_daily WHERE market_id=? AND day BETWEEN ? AND ? "
                        "AND market_value>0 ORDER BY item_key, day", (market_id, lo, day_now)):
        per.setdefault(r["item_key"], []).append((r["day"], r["market_value"]))
    out: list[dict[str, Any]] = []
    for key, rows in per.items():
        if len(rows) < 7 or rows[-1][0] != day_now:
            continue
        vals = [v for _, v in rows]
        cur = rows[-1][1]
        if cur <= k * min(vals) and cur * k >= max(vals):
            continue                                    # within 50% of every value: cannot be 50% off the median
        med = median_value(vals)
        if not med:
            continue
        dev = math.log(cur / med)
        if abs(dev) <= math.log(k):
            continue
        sig = volatility(vals) or 0
        if sig == 0 or abs(dev) > SPIKE_SIGMA * sig:
            out.append({"item_key": key, "kind": "price_spike" if dev > 0 else "price_crash",
                        "value": int(cur), "median_30d": int(med), "change": round(math.exp(dev) - 1, 3),
                        "days": len(vals), "day": day_now})
    out.sort(key=lambda r: -abs(r["change"]))
    return out


def _effects(h: dict) -> list[dict]:
    e: list[dict] = []
    name = h["market_id"]
    f = h["freshness"]
    age = (h.get("newest_scan") or {}).get("age_ms")
    if f["state"] == "stale":
        e.append({"code": "stale", "severity": "failing", "affects_recommendations": True,
                  "how": f"house {name} stale {_hours_text(age)}: its rows read Stale (no live price; the post-price "
                         "card is hidden, sell prices fall back to the lower of the 30-day median and the last "
                         "price seen, live-listing flips and dips need a newer scan)"})
    elif f["state"] == "aging":
        e.append({"code": "aging", "severity": "degraded", "affects_recommendations": True,
                  "how": f"house {name}: newest scan {_hours_text(age)} old (past the {_hours_text(f['stale_after_ms'])} "
                         "window): rows still use it as current with a lower confidence and an age note"})
    elif f["state"] == "unknown":
        e.append({"code": "no_scan", "severity": "failing", "affects_recommendations": True,
                  "how": f"house {name}: no complete scan in the last {WINDOW_DAYS} days: nothing here is live"})
    c = h["cadence_7d"]
    if c["gaps_over_demand_limit"]:
        e.append({"code": "demand_gaps", "severity": "degraded", "affects_recommendations": True,
                  "how": f"house {name}: {c['gaps_over_demand_limit']} gap(s) over {c['demand_gap_limit_ms'] // H} h in "
                         f"{WINDOW_DAYS} days: no sales are measured across them, so sales a day (demand) and "
                         "everything sized on it read low for those days"})
    elif c["hours_missing"]:
        e.append({"code": "missing_hours", "severity": "degraded" if c["hours_missing"] > 24 else "info",
                  "affects_recommendations": c["hours_missing"] > 24,
                  "how": f"house {name}: {c['hours_missing']} of {c['hours_in_window']} hours without a scan in "
                         f"{WINDOW_DAYS} days (largest gap {_hours_text(c['largest_gap_ms'])}): hour-of-day patterns "
                         "and sales estimates rest on fewer snapshots"})
    d = h["source_disagreement"]
    if d["count"]:
        e.append({"code": "source_disagreement", "severity": "info", "affects_recommendations": False,
                  "how": f"house {name}: {d['count']} item-day(s) where two sources' prices differ by more than "
                         "25%: recorded only; the day's value is still the median over every source's snapshots "
                         "(nothing is down-weighted yet)"})
    j = h["price_jumps"]
    if j["count"]:
        e.append({"code": "price_jumps", "severity": "info", "affects_recommendations": True,
                  "how": f"house {name}: {j['count']} item(s) jumped or crashed against their 30-day median on the "
                         "newest day: their item pages flag a price spike / crash; with thin or short supply it is "
                         "flagged possible manipulation and Flips / Crafting leave or penalise those rows"})
    b = h["structural_breaks"]
    if b["count"]:
        e.append({"code": "structural_breaks", "severity": "info", "affects_recommendations": True,
                  "how": f"house {name}: {b['count']} item(s) halved in price with 3x the usual supply: Dips lists "
                         "them as breaks, not as dips to buy"})
    return e


def _houses(repo, now: int, pipeline: dict | None) -> list[dict]:
    start = now - WINDOW_DAYS * DAY_MS
    rows = repo.query("SELECT market_id, source, observed_at FROM ingest_batch WHERE complete=1 AND status<>'failed' "
                      "AND market_id IS NOT NULL AND observed_at>=? AND observed_at<=?", (start - DAY_MS, now))
    by: dict[str, list] = {}
    for r in rows:
        by.setdefault(r["market_id"], []).append((r["observed_at"], r["source"]))
    ids = set(by)
    for ph in (pipeline or {}).get("houses") or []:
        if ph.get("market_id") and ph.get("imported_by_this_app"):
            ids.add(ph["market_id"])
    markets = {r["market_id"]: r for r in repo.query("SELECT market_id, house_type, provisional FROM market")}
    from ..market.watch import house_breaks
    out = []
    for mid in sorted(ids):
        scans = sorted(by.get(mid, []))
        newest = scans[-1] if scans else None
        if newest is None:
            n = repo.one("SELECT MAX(observed_at) t, source FROM ingest_batch WHERE market_id=? AND complete=1 "
                         "AND status<>'failed' AND observed_at<=?", (mid, now))
            newest = (n["t"], n["source"]) if n and n["t"] is not None else None
        ns = {"at": newest[0], "age_ms": now - newest[0], "source": newest[1]} if newest else None
        per_source: dict[str, int] = {}
        for t, s in scans:
            per_source[s] = max(per_source.get(s, 0), t)
        day_now = None
        r = repo.one("SELECT MAX(day) d FROM price_daily WHERE market_id=? AND day<=?", (mid, now // DAY_MS))
        if r and r["d"] is not None:
            day_now = int(r["d"])
        dis = repo.query("SELECT item_key, day, detail FROM data_quality_issue WHERE kind='source_disagreement' "
                         "AND market_id=? AND day>=? ORDER BY day DESC", (mid, now // DAY_MS - WINDOW_DAYS))
        try:
            jumps = price_jumps(repo, mid, day_now) if day_now is not None else None
        except Exception as exc:  # noqa: BLE001 - a check that fails is unknown, said
            log.warning("data health: price jumps failed for %s: %s", mid, exc)
            jumps = None
        try:
            brk = (_checked(repo, "breaks", mid, day_now,
                            lambda: list(house_breaks(repo, mid, now // DAY_MS, day_now).values()))
                   if day_now is not None else None)
        except Exception as exc:  # noqa: BLE001
            log.warning("data health: structural breaks failed for %s: %s", mid, exc)
            brk = None
        m = markets.get(mid) or {}
        h: dict[str, Any] = {"market_id": mid, "house_type": m.get("house_type"), "provisional": bool(m.get("provisional")),
             "newest_scan": ns, "newest_by_source": {s: {"at": t, "age_ms": now - t} for s, t in per_source.items()},
             "freshness": _freshness(ns["age_ms"] if ns else None, ns["source"] if ns else None),
             "cadence_7d": _cadence([t for t, _ in scans], now - WINDOW_DAYS * DAY_MS, now),
             "source_disagreement": {"count": len(dis), "kind": "source_disagreement",
                                     "recent": [dict(x) for x in dis[:LIST_MAX]]},
             "price_jumps": {"count": len(jumps) if jumps is not None else None, "day": day_now,
                             "items": (jumps or [])[:LIST_MAX],
                             "rule": "market/analysis SPIKE rule on daily values (>50% from the 30-day median and "
                                     "> 3 daily-volatility units, 7+ days)"},
             "structural_breaks": {"count": len(brk) if brk is not None else None, "day": day_now,
                                   "items": sorted(brk or [], key=lambda x: str(x.get("item_key")))[:LIST_MAX]}}
        if pipeline and pipeline.get("houses"):
            ph = next((x for x in pipeline["houses"] if x.get("market_id") == mid), None)
            h["pipeline_house_id"] = ph.get("house_id") if ph else None
        h["effects"] = _effects(h)
        status = "healthy"
        for e in h["effects"]:
            if e["severity"] in RANK:
                status = _worse(status, e["severity"])
        if jumps is None or brk is None:
            status = _worse(status, "unknown")
        # the daily rollup behind the jump and break checks: none yet, or older than yesterday, means those checks
        # say nothing about today (0.25.0 review M2: an unrunnable check is unknown, never "none")
        lag = None if day_now is None else now // DAY_MS - day_now
        h["checks_day_lag"] = lag
        if day_now is None:
            h["checks_note"] = "no daily prices yet for this house: price jumps and breaks can't be checked"
        elif lag is not None and lag > 1:
            h["checks_note"] = f"the newest daily prices are {lag} days old: price jumps and breaks are from that day"
            status = _worse(status, "unknown")
        h["status"] = status
        out.append(h)
    return out


def _import_failures(pipeline: dict | None) -> dict:
    if not pipeline or pipeline.get("status") == "off":
        return {"state": "off" if pipeline else "unknown", "integrity": [], "transport": [], "last_import": None,
                "affects_recommendations": False,
                "how": "the pipeline report could not be read" if not pipeline else
                       "; ".join(pipeline["reasons"]) if pipeline.get("enabled") and pipeline.get("reasons") else
                       "the shared data repo is off: only your own scans feed the prices"}
    integ = pipeline.get("integrity") or {}
    imp = pipeline.get("import") or {}
    ints, trans = integ.get("open") or [], integ.get("open_transport") or []
    by_cls: dict[str, int] = {}
    for f in list(ints) + list(trans) + list(imp.get("failed") or []):
        c = f.get("cls") or "unknown"
        by_cls[c] = by_cls.get(c, 0) + 1
    affects = bool(ints or trans or imp.get("state") in ("failed", "partial"))
    return {"state": imp.get("state"), "last_import_at": imp.get("at"),
            "integrity": ints, "transport": trans, "by_class": by_cls,
            "recovered": integ.get("recovered"), "lost": integ.get("expired"),
            "recovery": (pipeline.get("recovery") or {}).get("state"),
            "classes": {"integrity": "the file itself is bad (checksum, truncated, invalid ...): the same bytes fail "
                                     "again; retried every 6 h after 3 tries",
                        "transport": "download / network: retried on every sync"},
            "affects_recommendations": affects,
            "how": ("snapshots that failed to import leave hours missing for their houses (see each house's "
                    "cadence); history days that failed leave gaps in the 30-day medians" if affects else
                    "no record of what the last sync imported: import failures unknown" if imp.get("state") in
                    (None, "unknown") else "no open import failures")}


def _addon(repo, now: int) -> dict:
    aw = repo.get_setting("autowatch") or {}
    aw = aw if isinstance(aw, dict) else {}
    at = aw.get("imported_at") if isinstance(aw.get("imported_at"), int) else None
    scans = {r["market_id"]: {"at": r["t"], "age_ms": now - r["t"]} for r in repo.query(
        "SELECT market_id, MAX(observed_at) t FROM ingest_batch WHERE source='addon' AND market_id IS NOT NULL "
        "GROUP BY market_id")}
    chars = repo.one("SELECT COUNT(*) n FROM character")
    out: dict[str, Any] = {"watch_state": aw.get("state"), "path_known": bool(aw.get("path")),
           "last_import_at": at, "last_import_age_ms": now - at if at is not None else None,
           "last_checked_at": aw.get("checked_at"), "error": (str(aw.get("error"))[:200] if aw.get("error") else None),
           "newest_scan_by_house": scans, "characters": chars["n"] if chars else None}
    if at is None:
        out.update(affects_recommendations=True, how="no addon file imported yet: no characters, known recipes, "
                   "vendor prices, learned deposits or your own sales: costs and deposits stay unknown")
    elif out["watch_state"] == "error":
        out.update(affects_recommendations=True, how=f"the last addon file could not be imported; the data from "
                   f"{_hours_text(out['last_import_age_ms'])} ago is used")
    else:
        out.update(affects_recommendations=out["last_import_age_ms"] > DAY_MS,
                   how=f"addon file last imported {_hours_text(out['last_import_age_ms'])} ago"
                   + (": bags, bank, mail and your auctions may have changed since" if out["last_import_age_ms"] > DAY_MS
                      else ""))
    return out


def data_health(repo, now: int) -> dict:
    """The data-health summary (see the module doc). The pipeline report is under "pipeline", unchanged."""
    unknown: list[str] = []
    try:
        from ..sources.pipeline_health import health
        pipeline = health(repo, now)
    except Exception as exc:  # noqa: BLE001 - the extension still reports what it can, and says so
        log.warning("data health: pipeline report failed: %s", exc)
        pipeline = None
        unknown.append("pipeline")
    houses = _houses(repo, now, pipeline)
    imports = _import_failures(pipeline)
    if imports["state"] in (None, "unknown"):
        unknown.append("import_failures")
    addon = _addon(repo, now)
    status = "healthy" if houses else "unknown"
    if not houses:
        unknown.append("houses")
    for h in houses:
        status = _worse(status, h["status"])
    if imports["affects_recommendations"]:
        status = _worse(status, "degraded")
    if unknown and status == "healthy":
        status = "unknown"              # every check with an answer passed, but not every check had one
    effects = [e for h in houses for e in h["effects"] if e["affects_recommendations"]]
    if imports["affects_recommendations"]:
        effects.append({"code": "import_failures", "severity": "degraded", "affects_recommendations": True,
                        "how": imports["how"]})
    if addon.get("affects_recommendations"):
        effects.append({"code": "addon", "severity": "info", "affects_recommendations": True, "how": addon["how"]})
    return {"status": status, "checked_at": now, "window_days": WINDOW_DAYS, "unknown": unknown,
            "houses": houses, "stale_houses": [h["market_id"] for h in houses if h["freshness"]["state"] == "stale"],
            "affecting_recommendations": effects[:2 * LIST_MAX], "import_failures": imports, "addon": addon,
            "pipeline": pipeline}

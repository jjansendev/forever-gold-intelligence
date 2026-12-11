"""Third-party sales next to Gold Intel's own demand estimates (API payloads): one item's figures with both
estimates side by side (item_view) and the per-house bias check (check). docs/EXTERNAL_SALES.md. Kept apart from
sources/external_sales.py (downloads) and sources/external_read.py (the read side market/demand.py uses), because
these read demand estimates: importing market/demand.py there would close an import cycle."""
from __future__ import annotations

import math

from ..db.repository import SQLiteRepository, now_ms
from .external_read import (_COLS, MAX_AGE_DAYS, config, credits_for, figures, house_area, market_house,
                            market_region, realm_area)
from .external_sales import KEEP_DAYS, item_link


def item_view(repo: SQLiteRepository, market_id: str, item_key: str, now: int | None = None) -> dict:
    """Both sources for one item at a house, with Gold Intel's own estimate side by side (own = external OFF), every
    stored day of the last KEEP_DAYS days (for the trend), and credits."""
    from ..market import demand as dm
    now = now or now_ms()
    key = str(item_key)
    cfg = config(repo)
    h = market_house(repo, market_id)
    region = h[0] if h else market_region(repo, market_id)
    hist: dict[str, list] = {}
    if cfg["any"] and "|" not in key:
        areas = []
        if h:
            areas.append(("umbral", "house", house_area(*h)))
        if region:
            areas.append(("tsm", "region", region))
            if cfg["slug"]:
                areas.append(("tsm", "realm", realm_area(region, cfg["slug"])))
        for src, sc, area in areas:
            if not cfg[src]:
                continue
            try:
                rows = repo.query(f"SELECT {_COLS} FROM external_sales WHERE source=? AND scope=? AND area=? "
                                  "AND item_key=? AND day>=? ORDER BY day", (src, sc, area, key, now // 86_400_000 - KEEP_DAYS))
            except Exception:  # noqa: BLE001
                rows = []
            hist[f"{src}:{sc}"] = [{"day": r["day"], "sold_per_day": r["sold_per_day"], "sale_rate": r["sale_rate"],
                                    "avg_sale": r["avg_sale_copper"], "market_value": r["market_value"],
                                    "historical": r["historical"], "updated_at": r["source_updated_at"]} for r in rows]
    figs = figures(repo, market_id, [key], now).get(key) or {}
    own = dm.estimate(repo, market_id, key, now, external=False)
    used = dm.estimate(repo, market_id, key, now) if cfg["demand"] else own
    srcs = sorted({s.split(":")[0] for s, v in hist.items() if v})
    try:
        iid = int(key.split("|")[0])
    except ValueError:
        iid = None
    return {"market_id": market_id, "item_key": key, "enabled": {"umbral": cfg["umbral"], "tsm": cfg["tsm"]},
            "house": figs.get("house"), "region": figs.get("region"), "history": hist,
            "house_ref": house_area(*h) if h else None, "region_ref": region,
            "variant": "|" in key,
            "own_estimate": _own_brief(own), "estimate_in_use": _own_brief(used),
            "external_in_use": bool(cfg["demand"] and used is not None and used.get("external_use")),
            "umbral_item_url": item_link(repo, iid) if iid and cfg["umbral"] else None,
            "credits": credits_for(srcs or [s for s in ("umbral", "tsm") if cfg[s] and figs.get("house" if s == "umbral" else "region")]),
            "note": ("TSM's sold per day comes from TSM users' recorded sales: a sample of the market, not a census. "
                     "Gold Intel's own figure is inferred from listings that disappeared (sales, cancels and expiries "
                     "can't be told apart).")}


def _own_brief(d: dict | None) -> dict | None:
    if not d:
        return None
    out = {k: d.get(k) for k in ("units_per_day", "lo80", "hi80", "sizing_per_day", "label", "trust", "prior_only",
                                 "method", "basis", "external_use", "before_external", "external_check",
                                 "external_house_check", "external_zero", "own_floor")}
    # the confidence report's caveats ({code, text}: market/demand.annotate), the external ones included
    out["caveats"] = [dict(c) for c in d.get("caveats") or [] if isinstance(c, dict)]
    from ..market.demand import external_kind
    out["demand_external"] = external_kind(d)
    return out


def _spearman(xs: list[float], ys: list[float]) -> float | None:
    n = len(xs)
    if n < 3:
        return None

    def ranks(v: list[float]) -> list[float]:
        order = sorted(range(n), key=lambda i: v[i])
        r = [0.0] * n
        i = 0
        while i < n:
            j = i
            while j + 1 < n and v[order[j + 1]] == v[order[i]]:
                j += 1
            for k in range(i, j + 1):
                r[order[k]] = (i + j) / 2 + 1
            i = j + 1
        return r
    rx, ry = ranks(xs), ranks(ys)
    mx, my = sum(rx) / n, sum(ry) / n
    cov = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    vx = sum((a - mx) ** 2 for a in rx)
    vy = sum((b - my) ** 2 for b in ry)
    return round(cov / math.sqrt(vx * vy), 3) if vx > 0 and vy > 0 else None


def _ratio_stats(pairs: list[tuple[float, float]]) -> dict:
    """pairs (own, external), both > 0."""
    from statistics import median
    if not pairs:
        return {"n": 0, "median_ratio": None, "p25_ratio": None, "p75_ratio": None, "spearman": None,
                "share_over_2x": None, "share_under_half": None}
    rs = sorted(o / e for o, e in pairs)
    n = len(rs)
    return {"n": n, "median_ratio": round(median(rs), 3), "p25_ratio": round(rs[int(0.25 * (n - 1))], 3),
            "p75_ratio": round(rs[int(0.75 * (n - 1))], 3),
            "spearman": _spearman([o for o, _ in pairs], [e for _, e in pairs]),
            "share_over_2x": round(sum(1 for r in rs if r > 2) / n, 3),
            "share_under_half": round(sum(1 for r in rs if r < 0.5) / n, 3)}


SMOOTH = 0.1          # units a day added to both sides of the smoothed ratio (M5): keeps the zero cases in it


def _smoothed_stats(rs: list[float]) -> dict:
    from statistics import median
    if not rs:
        return {"n": 0, "median_ratio": None, "p25_ratio": None, "p75_ratio": None, "share_over_2x": None,
                "share_under_half": None}
    rs = sorted(rs)
    n = len(rs)
    return {"n": n, "median_ratio": round(median(rs), 3), "p25_ratio": round(rs[int(0.25 * (n - 1))], 3),
            "p75_ratio": round(rs[int(0.75 * (n - 1))], 3),
            "share_over_2x": round(sum(1 for r in rs if r > 2) / n, 3),
            "share_under_half": round(sum(1 for r in rs if r < 0.5) / n, 3)}


def check(repo: SQLiteRepository, market_id: str, now: int | None = None, names=None) -> dict:
    """Is Gold Intel's inferred "sold a day" biased? Per house: its OWN estimate (external evidence off) against
    TSM's per-house sold_per_day (via Umbral) across the items that have both, overall and per trust label:
    the median ratio own / external (1 = agree; above 1 = Gold Intel reads more sales), the 25-75% band, the rank
    correlation (Spearman: do both order items the same way) and n. Items where either is 0, Gold Intel saw no sale
    (prior only), or the item is a variant are left out of `stats` and counted (`skipped`, `zeros`); `stats_smoothed`
    keeps them with (own + SMOOTH) / (external + SMOOTH), and the verdict rests on it (`ratio_basis`). names: keys -> {key: name} (Services.names)
    for the largest gaps' item names; None = the item table's names."""
    from ..market import demand as dm
    now = now or now_ms()
    cfg = config(repo)
    base = {"market_id": market_id, "checked_at": now, "credits": credits_for(["umbral"] if cfg["umbral"] else []),
            "meaning": ("ratio = Gold Intel's own estimate / TSM's per-house sold per day. A median well above 1 means "
                        "the listing-removal inference counts more 'sales' than TSM users record (cancels and relists "
                        "read as sales, or TSM's sample misses non-TSM sellers); well below 1 means it misses sales "
                        "(bought between snapshots). Spearman near 1: both rank items alike, so rankings are usable "
                        "even when the level is off. TSM's figure is a sample, not the truth.")}
    if not cfg["umbral"]:
        return {**base, "state": "off", "why": "Umbral Market (per-house sales) is turned off in Settings"}
    h = market_house(repo, market_id)
    if not h:
        return {**base, "state": "no_house", "why": "this market has no known Blizzard house id"}
    ext = figures(repo, market_id, None, now)
    ext = {k: f["house"] for k, f in ext.items() if f.get("house") and f["house"].get("sold_per_day") is not None}
    if not ext:
        return {**base, "state": "no_data", "why": "no per-house figures downloaded for this house in the last "
                                                     f"{MAX_AGE_DAYS} days"}
    own = dm.estimate_market(repo, market_id, now, keys=set(ext), external=False)
    pairs: dict[str, list] = {"all": [], "good": [], "rough": [], "poor": []}
    smooth: dict[str, list] = {"all": [], "good": [], "rough": [], "poor": []}
    skipped = {"no_own_estimate": 0, "own_prior_only": 0, "external_zero": 0, "own_zero": 0}
    # M5 (0.26.0 review): leaving the zeros out biases the median ratio down (an item Gold Intel sees selling that TSM
    # users never recorded would be a very large ratio): they are counted here, and the smoothed ratio keeps them
    zeros = {"gi_pos_tsm_zero": 0, "both_zero": 0, "gi_zero_tsm_pos": 0}
    worst: list[dict] = []
    for k, f in ext.items():
        d = own.get(k)
        if d is None:
            skipped["no_own_estimate"] += 1
            continue
        lab = d.get("label_before_caveats") or d.get("label")
        e = float(f["sold_per_day"])
        o = 0.0 if d.get("prior_only") else float(d.get("units_per_day") or 0)   # no sale seen: none measured
        e_zero, o_zero = e < dm.EXTERNAL_ZERO, o <= 0
        zk = ("both_zero" if e_zero and o_zero else "gi_pos_tsm_zero" if e_zero else
              "gi_zero_tsm_pos" if o_zero else None)
        if zk:
            zeros[zk] += 1
        sm = (o + SMOOTH) / (e + SMOOTH)
        smooth["all"].append(sm)
        if lab in smooth:
            smooth[lab].append(sm)
        if d.get("prior_only"):
            skipped["own_prior_only"] += 1
            continue
        if e_zero:
            skipped["external_zero"] += 1
            continue
        if o_zero:
            skipped["own_zero"] += 1
            continue
        pairs["all"].append((o, e))
        if lab in pairs:
            pairs[lab].append((o, e))
        worst.append({"item_key": k, "own": o, "external": e, "ratio": round(o / e, 2), "label": lab})
    worst.sort(key=lambda w: -abs(math.log(w["ratio"])) if w["ratio"] > 0 else 0)
    stats = {lab: _ratio_stats(p) for lab, p in pairs.items()}
    stats_smoothed = {lab: _smoothed_stats(v) for lab, v in smooth.items()}
    a = stats["all"]
    sa = stats_smoothed["all"]
    verdict = None
    if sa["n"] >= 30:
        mr = sa["median_ratio"]
        verdict = ("Gold Intel reads MORE sales than TSM records" if mr > 1.5 else
                   "Gold Intel reads FEWER sales than TSM records" if mr < 0.67 else "levels broadly agree")
    base["ratio_basis"] = {
        "stats": "own / external over the items where both are above 0 (zeros left out and counted in `zeros`)",
        "stats_smoothed": f"(own + {SMOOTH:g}) / (external + {SMOOTH:g}) over every item with an own estimate, zeros "
                          f"included (no sale seen = 0; TSM under {dm.EXTERNAL_ZERO:g} a day = none recorded)",
        "verdict_on": "stats_smoothed"}
    return {**base, "state": "ok" if a["n"] or sa["n"] else "no_overlap", "house_ref": house_area(*h),
            "external_items": len(ext), "stats": stats, "stats_smoothed": stats_smoothed, "zeros": zeros,
            "skipped": skipped, "verdict": verdict,
            "min_n_for_verdict": 30, "largest_gaps": _named(repo, worst[:20], names)}


def _named(repo: SQLiteRepository, rows: list[dict], names=None) -> list[dict]:
    """Each row with its item's `name` (None when unknown: never a made-up name). A failed lookup leaves None."""
    keys = [r["item_key"] for r in rows]
    nm: dict = {}
    if keys:
        try:
            if names is not None:
                nm = names(keys) or {}
            else:
                ids = {int(str(k).split("|")[0]) for k in keys}
                info = repo.items(ids)
                nm = {k: (info.get(int(str(k).split("|")[0])) or {}).get("name") for k in keys}
        except Exception:  # noqa: BLE001 - names are labels: the numbers stand without them
            nm = {}
    return [{**r, "name": nm.get(r["item_key"])} for r in rows]

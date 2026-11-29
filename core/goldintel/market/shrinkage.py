"""Borrowing strength: honest price and demand estimates for thin items (empirical-Bayes shrinkage).

An item with one day of history here, or a Neutral house that barely trades it, has a noisy own
number. Other evidence usually exists: the same item on the other Forever houses, and similar items
(same class, subclass, quality and item-level band) on this house. This module blends them, each
weighted by how much it can be trusted, and says how much evidence the blend rests on.

Price (log scale, so 2x too high and 2x too low weigh the same):
    estimate = (p_own * x_own + p_houses * x_houses + p_peers * x_peers) / (p_own + p_houses + p_peers)
    p_own    = n_own / s_w^2           n_own: days of history here (a day with few snapshots counts less)
    p_houses = 1 / (s_b^2 + s_w^2 / n_houses_days)     the other houses' median price
    p_peers  = 1 / s_peer^2            the similar items' median price (their spread)
  s_w^2 (day-to-day noise of one item on one house) and s_b^2 (how far one house's price sits from
  the others' median) are fitted per house from the items that have both (method of moments);
  defaults are used, and labelled, when too few items can be fitted. The effective sample size is
  the total precision in "days of this house's own history" (n_eff = sum of p * s_w^2).

Demand (a Gamma-Poisson prior; demand.py's own estimate is the likelihood):
    prior mean = median over other houses of (their rate x this house's size / their size)
    prior shape = 1 / v_b, v_b = between-house relative variance of rates (fitted, or a default)
  The own estimate's shape is read back from its 80% range, so the blend follows demand.py's
  output whatever its weights are.

Everything here is an estimate built from the data named in its `basis`. When the own price and
the borrowed one disagree beyond what the noise explains (and by 5x or more), `contradiction` is
set: callers keep such items blocked while the own history is short, instead of trusting either.
"""
from __future__ import annotations

import math
from statistics import median

from .history import epoch_day
import logging
log = logging.getLogger("goldintel.market.shrinkage")

WINDOW_DAYS = 14
DEFAULT_SW2 = 0.04          # ~20% day-to-day noise (labelled default when it can't be fitted)
DEFAULT_SB2 = 0.09          # ~30% house-to-house spread (labelled default)
DEFAULT_VB = 0.6            # between-house relative variance of sales rates (labelled default)
MIN_FIT_ITEMS = 30
FIT_SAMPLE = 250
CONTRA_RATIO = 5.0          # never call a gap under 5x a contradiction
CONTRA_Z = 3.0              # ... nor one inside 3 standard deviations of the combined noise
PEER_MIN = 5
Z80 = 1.2816


def _gamma_q(a: float, z: float) -> float:
    """Quantile of Gamma(a, 1): the same function as demand.py (exact for a < 3, ENG-015)."""
    from .demand import _gamma_q as gq
    return gq(a, z)


def _mad_sd(xs: list[float]) -> float:
    m = median(xs)
    return 1.4826 * median(abs(x - m) for x in xs)


_FITS: dict = {}          # house-level fits, kept until new data arrives (or an hour)


def _memo_fit(sh: "Shrinker", name: str, fn):
    from .analysis import data_token
    key = (data_token(sh.repo), sh.market_id if name != "sizes" else "*", name, sh.now // 3_600_000)
    if key not in _FITS:
        if len(_FITS) > 256:
            _FITS.clear()
        _FITS[key] = fn()
    return _FITS[key]


class Shrinker:
    """One per request (market + time): memoises the house-level fits and per-item lookups."""

    def __init__(self, repo, market_id: str, now: int, window_days: int = WINDOW_DAYS) -> None:
        self.repo, self.market_id, self.now, self.window = repo, market_id, now, window_days
        self.today = epoch_day(now)
        self._others: list[str] | None = None
        self._meta: dict | None = None
        self._fit: dict | None = None
        self._dfit: dict | None = None
        self._sizes: dict | None = None
        self._price_memo: dict = {}

    # ── data ────────────────────────────────────────────────────────────────
    def others(self) -> list[str]:
        if self._others is None:
            self._others = [r["market_id"] for r in self.repo.query(
                "SELECT market_id FROM market WHERE market_id!=? ORDER BY market_id", (self.market_id,))]
        return self._others

    def _daily(self, markets: list[str], keys: list[str]) -> dict[tuple[str, str], list[tuple[int, int, int]]]:
        """{(market, key): [(day, market_value, min(snapshots, listings))]} over the window (indexed probes)."""
        out: dict = {}
        if not markets or not keys:
            return out
        for i in range(0, len(keys), 300):
            ch = keys[i:i + 300]
            for r in self.repo.query(
                    f"SELECT market_id, item_key, day, market_value, snapshots, listings FROM price_daily "
                    f"WHERE market_id IN ({','.join('?' * len(markets))}) AND item_key IN ({','.join('?' * len(ch))}) "
                    "AND day BETWEEN ? AND ? AND market_value > 0",
                    (*markets, *ch, self.today - self.window, self.today)):
                out.setdefault((r["market_id"], r["item_key"]), []).append(
                    (r["day"], r["market_value"], min(r["snapshots"] or 0, r["listings"] or 0)))
        return out

    @staticmethod
    def _n_days(rows) -> float:
        """Days of evidence: a day counts fully with 3+ snapshots and 3+ listings (fewer: a fraction)."""
        return sum(min(1.0, (s or 0) / 3) for _, _, s in rows)

    def meta(self) -> dict[int, tuple]:
        """item_id -> (class, subclass, quality, item_level), from the item table, then the client catalog."""
        if self._meta is None:
            m: dict[int, tuple] = {}
            try:
                for r in self.repo.query("SELECT item_id, class_id, subclass_id, quality, item_level FROM catalog_item "
                                         "WHERE class_id IS NOT NULL"):
                    m[r["item_id"]] = (r["class_id"], r["subclass_id"], r["quality"], r["item_level"])
            except Exception as exc:  # noqa: BLE001 - older catalog without the columns
                log.warning("shrinkage: catalog item classes unreadable (older catalog?): %s", exc)
            for r in self.repo.query("SELECT item_id, class_id, subclass_id, quality, item_level FROM item "
                                     "WHERE class_id IS NOT NULL"):
                m[r["item_id"]] = (r["class_id"], r["subclass_id"], r["quality"], r["item_level"])
            self._meta = m
        return self._meta

    @staticmethod
    def _group(m: tuple) -> tuple:
        c, s, q, lvl = m
        return (c, s, q, (lvl or 0) // 10)

    def peers(self, item_id: int) -> list[int]:
        """Same class, subclass, quality and 10-level item-level band."""
        me = self.meta().get(item_id)
        if not me:
            return []
        if not hasattr(self, "_groups"):
            self._groups: dict[tuple, list[int]] = {}
            for i, m in self.meta().items():
                self._groups.setdefault(self._group(m), []).append(i)
        return [i for i in self._groups.get(self._group(me), []) if i != item_id]

    # ── fits (per house, memoised) ──────────────────────────────────────────
    def price_fit(self) -> dict:
        """s_w^2 and s_b^2 by method of moments on this house's best-covered items."""
        if self._fit is None:
            self._fit = _memo_fit(self, "price", self._price_fit)
        return self._fit

    def _price_fit(self) -> dict:
        keys = [r["item_key"] for r in self.repo.query(
            "SELECT item_key, MAX(units_listed) u FROM price_daily WHERE market_id=? AND day BETWEEN ? AND ? "
            "AND market_value > 0 GROUP BY item_key ORDER BY u DESC LIMIT ?",
            (self.market_id, self.today - self.window, self.today, FIT_SAMPLE))]
        own = self._daily([self.market_id], keys)
        oth = self._daily(self.others(), keys)
        within, gaps = [], []
        for k in keys:
            rows = sorted(own.get((self.market_id, k), []))
            if len(rows) >= 2:
                xs = [math.log(v) for _, v, _ in rows]
                within.extend((xs[i + 1] - xs[i]) ** 2 / 2 for i in range(len(xs) - 1))
            houses = [median(math.log(v) for _, v, _ in oth[(m, k)]) for m in self.others() if (m, k) in oth]
            if rows and len(houses) >= 2:
                x_own = sum(math.log(v) for _, v, _ in rows) / len(rows)
                gaps.append((x_own - median(houses), len(rows), len(houses)))
        sw2 = median(within) if len(within) >= MIN_FIT_ITEMS else None
        sw2_used = max(0.01, sw2) if sw2 is not None else DEFAULT_SW2
        sb2 = None
        if len(gaps) >= MIN_FIT_ITEMS:
            # robust: (1.4826 MAD)^2 of the gaps, minus the part the own noise explains
            sd = _mad_sd([g for g, _, _ in gaps])
            noise = sum(sw2_used / n for _, n, _ in gaps) / len(gaps)
            sb2 = max(0.005, sd * sd - noise)
        return {"sw2": round(sw2_used, 5), "sb2": round(sb2 if sb2 is not None else DEFAULT_SB2, 5),
                "sw2_fitted": sw2 is not None, "sb2_fitted": sb2 is not None,
                "fit_items": len(gaps), "noise_pairs": len(within)}

    def house_sizes(self) -> dict[str, float]:
        """Estimated units sold per day across all items, per house (demand2_daily, best source per day)."""
        if self._sizes is None:
            self._sizes = _memo_fit(self, "sizes", self._house_sizes)
        return self._sizes

    def _house_sizes(self) -> dict[str, float]:
        """Mean units sold a day over the last 7 FINISHED days (GB-196): today's partial day made a house whose
        data is current look up to ~12% smaller than one whose newest day is complete."""
        per: dict[tuple[str, int], float] = {}
        spans: dict[str, set] = {}
        try:
            rows = self.repo.query(
                "SELECT market_id, day, source, SUM(sales_est) s FROM demand2_daily WHERE day BETWEEN ? AND ? "
                "GROUP BY market_id, day, source", (self.today - 7, self.today - 1))   # finished days only (GB-196)
        except Exception:  # noqa: BLE001 - no demand table yet
            rows = []
        for r in rows:
            k = (r["market_id"], r["day"])
            per[k] = max(per.get(k, 0.0), r["s"] or 0.0)
            spans.setdefault(r["market_id"], set()).add(r["day"])
        return {m: sum(per[(m, d)] for d in ds) / len(ds) for m, ds in spans.items() if ds}

    # ── price ───────────────────────────────────────────────────────────────
    def price(self, item_key: str, own_value: int | None = None) -> dict:
        """Shrunk price for one item here. `own_value`: the price you're about to use (e.g. the current
        market value); by default the median of this house's daily values."""
        memo_k = (item_key, own_value)
        if memo_k in self._price_memo:
            return self._price_memo[memo_k]
        fit = self.price_fit()
        sw2, sb2 = fit["sw2"], fit["sb2"]
        own_rows = self._daily([self.market_id], [item_key]).get((self.market_id, item_key), [])
        n_own = self._n_days(own_rows)
        if own_value is None and own_rows:
            own_value = round(median(v for _, v, _ in own_rows))
        parts = []                                       # (kind, x, precision, detail)
        if own_value and own_value > 0:
            # a current price with no history still counts as a fraction of a day
            parts.append(("own", math.log(own_value), max(n_own, 0.3) / sw2,
                          {"value": own_value, "days": round(n_own, 2)}))
        oth = self._daily(self.others(), [item_key])
        houses = {m: rows for (m, k), rows in oth.items()}
        if houses:
            meds = [median(math.log(v) for _, v, _ in rows) for rows in houses.values()]
            nd = sum(self._n_days(rows) for rows in houses.values())
            p = 1 / (sb2 + sw2 / max(nd, 0.3))
            parts.append(("houses", median(meds), p, {"value": round(math.exp(median(meds))), "houses": len(houses),
                                                      "days": round(nd, 1), "spread": round(_mad_sd(meds), 3) if len(meds) > 2 else None}))
        iid = int(str(item_key).split("|")[0].split(":")[0])
        peer_ids = self.peers(iid)
        if peer_ids:
            pd = self._daily([self.market_id], [str(i) for i in peer_ids[:400]])
            vals = [math.log(median(v for _, v, _ in rows)) for rows in pd.values()]
            if len(vals) >= PEER_MIN:
                sd = max(_mad_sd(vals), 0.25)
                parts.append(("peers", median(vals), 1 / (sd * sd + sw2), {"value": round(math.exp(median(vals))),
                                                                       "items": len(vals), "spread": round(sd, 3)}))
        out = _combine(parts, sw2)
        out.update({"item_key": item_key, "market_id": self.market_id, "fit": fit, "kind": "price",
                    "basis": _price_basis(parts, fit)})
        self._price_memo[memo_k] = out
        return out

    # ── demand ──────────────────────────────────────────────────────────────
    def demand_fit(self) -> dict:
        """Between-house relative variance of sales rates, from this house's best-selling items."""
        if self._dfit is None:
            self._dfit = _memo_fit(self, "demand", self._demand_fit)
        return self._dfit

    def _demand_fit(self) -> dict:
        out = {"vb": DEFAULT_VB, "vb_fitted": False, "fit_items": 0}
        from . import demand as dm
        sizes = self.house_sizes()
        if self.market_id not in sizes:
            return out
        keys = [r["item_key"] for r in self.repo.query(
            "SELECT item_key, SUM(sales_est) s FROM demand2_daily WHERE market_id=? AND day BETWEEN ? AND ? "
            "GROUP BY item_key ORDER BY s DESC LIMIT 60", (self.market_id, self.today - 7, self.today))]
        logs, noise = [], []
        for k in keys:
            own = dm.estimate(self.repo, self.market_id, k, self.now)
            if not own or not own.get("units_per_day"):
                continue
            scaled = [e["units_per_day"] * sizes[self.market_id] / sizes[m]
                      for m in self.others() if sizes.get(m)
                      and (e := dm.estimate(self.repo, m, k, self.now)) and e.get("units_per_day")]
            if len(scaled) >= 2:
                logs.append(math.log(own["units_per_day"] / median(scaled)))
                noise.append(1 / max(1.0, own["units_per_day"] * (own.get("span_days") or 1)))
        if len(logs) >= MIN_FIT_ITEMS // 2:
            sd = _mad_sd(logs)
            out = {"vb": round(min(3.0, max(0.05, sd * sd - sum(noise) / len(noise))), 4),
                   "vb_fitted": True, "fit_items": len(logs)}
        return out

    def demand(self, item_key: str, own: dict | None = None, own_given: bool = False) -> dict:
        """Shrunk units sold per day here. `own`: demand.estimate() for this item here (looked up if not given)."""
        from . import demand as dm
        if not own_given and own is None:
            own = dm.estimate(self.repo, self.market_id, item_key, self.now)
        sizes = self.house_sizes()
        fit = self.demand_fit()
        size_here = sizes.get(self.market_id)
        scaled, used = [], []
        if size_here:
            for m in self.others():
                if not sizes.get(m):
                    continue
                e = dm.estimate(self.repo, m, item_key, self.now)
                if e and e.get("units_per_day") is not None:
                    scaled.append(e["units_per_day"] * size_here / sizes[m])
                    used.append(m)
        mean_own = own.get("units_per_day") if own else None
        a_own = rate_own = None
        if mean_own is not None:
            if mean_own <= 0.05:                     # none seen: worth the time it was watched
                a_own, rate_own = 0.1, max(0.1, own.get("span_days") or 0.5)
            elif own.get("lo80") is not None:        # demand.py's range says how much evidence it had
                a_own = _shape_from_lo(own["lo80"] / mean_own)
                rate_own = a_own / mean_own
            else:                                    # a rate without a range: about one sale's worth
                a_own, rate_own = 1.0, 1.0 / mean_own
        res = {"kind": "demand", "item_key": item_key, "market_id": self.market_id, "estimate": True,
               "own": {"units_per_day": mean_own, "lo80": own.get("lo80") if own else None,
                       "label": own.get("label") if own else None,
                       "span_days": own.get("span_days") if own else None},
               "prior": None, "fit": fit, "houses_used": len(used)}
        if not scaled and a_own is None:
            res.update({"units_per_day": None, "lo80": None, "hi80": None, "n_eff_days": 0, "weight_own": None,
                        "basis": "no data: no sales estimate here and none from other houses"})
            return res
        if scaled:
            mu = max(0.01, median(scaled))
            a_p = 1 / fit["vb"]
            res["prior"] = {"units_per_day": round(mu, 2), "houses": len(used), "shape": round(a_p, 2)}
        else:
            mu, a_p = None, 0.0
        a = (a_own or 0) + a_p
        b = (rate_own or 0) + (a_p / mu if mu else 0)
        mean = a / b if b > 0 else 0
        w_own = (rate_own or 0) / b if b > 0 else 0
        # Gamma rate = days of evidence (counts in units): own + borrowed
        res.update({"units_per_day": round(mean, 2),
                    "lo80": round(_gamma_q(a, -Z80) / b, 2) if b > 0 else None,
                    "hi80": round(_gamma_q(a, Z80) / b, 2) if b > 0 else None,
                    "weight_own": round(w_own, 3),
                    "n_eff_days": round(b, 2),          # Gamma rate: unit-days of evidence
                    "n_eff_events": round(a, 2),        # Gamma shape: effective number of sales seen
                    "basis": _demand_basis(own, used, size_here, sizes, fit, w_own)})
        return res


def _shape_from_lo(ratio: float) -> float:
    """Gamma shape whose 10% quantile / mean equals `ratio` (bisection on demand.py's quantile)."""
    ratio = min(max(ratio, 1e-4), 0.999)
    lo, hi = 1e-3, 1e5
    for _ in range(60):
        mid = math.sqrt(lo * hi)
        if _gamma_q(mid, -Z80) / mid < ratio:
            lo = mid
        else:
            hi = mid
    return math.sqrt(lo * hi)


def _combine(parts: list, sw2: float) -> dict:
    if not parts:
        return {"value": None, "estimate": True, "n_eff_days": 0, "weights": {}, "own": None, "prior": None,
                "contradiction": False, "ratio_own_to_prior": None}
    tot = sum(p for _, _, p, _ in parts)
    x = sum(xx * p for _, xx, p, _ in parts) / tot
    weights = {k: round(p / tot, 3) for k, _, p, _ in parts}
    own = next((d for k, _, _, d in parts if k == "own"), None)
    pri = [(xx, p) for k, xx, p, _ in parts if k != "own"]
    prior = None
    contradiction, ratio = False, None
    if pri:
        pt = sum(p for _, p in pri)
        xp = sum(xx * p for xx, p in pri) / pt
        prior = {"value": round(math.exp(xp)), "n_eff_days": round(pt * sw2, 2)}
        if own:
            xo = math.log(own["value"])
            ratio = round(math.exp(xo - xp), 3)
            # beyond what the noise of both sides explains (the prior's variance includes the
            # house-to-house spread), and at least CONTRA_RATIO apart
            sd = math.sqrt(1 / pt + sw2 / max(own["days"], 0.3))
            contradiction = abs(xo - xp) > max(math.log(CONTRA_RATIO), CONTRA_Z * sd)
    return {"value": round(math.exp(x)), "estimate": True, "n_eff_days": round(tot * sw2, 2), "weights": weights,
            "own": own, "prior": prior, "sources": {k: d for k, _, _, d in parts},
            "contradiction": contradiction, "ratio_own_to_prior": ratio}


def _price_basis(parts: list, fit: dict) -> str:
    bits = []
    for k, _, _, d in parts:
        if k == "own":
            bits.append(f"{d['days']} day(s) of history here")
        elif k == "houses":
            bits.append(f"the same item on {d['houses']} other house(s) ({d['days']} house-days)")
        elif k == "peers":
            bits.append(f"{d['items']} similar items here (same class, subclass, quality, item-level band)")
    noise = ("fitted on this house's items" if fit["sw2_fitted"] and fit["sb2_fitted"]
             else "default noise levels (too few items to fit them)")
    return ("estimate from " + (", ".join(bits) if bits else "no data") + f"; weights by how noisy each is ({noise})")


def _demand_basis(own, used, size_here, sizes, fit, w_own) -> str:
    bits = []
    if own and own.get("units_per_day") is not None:
        bits.append(f"{own.get('span_days')} day(s) of snapshots here (trust {own.get('label')})")
    if used:
        bits.append(f"{len(used)} other house(s), each scaled by house size (this house sells "
                    f"~{size_here:,.0f} units/day in all)")
    v = "fitted" if fit.get("vb_fitted") else "default"
    return ("estimate from " + " and ".join(bits) + f"; own weight {w_own:.0%}, house-to-house spread {v}") if bits else "no data"

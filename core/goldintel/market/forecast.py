"""Kalman-filter price forecasts, days ahead, for swing trades.

Two linear-Gaussian state-space models of the log of an item's daily market value:

  trend      level and slope both drift (local linear trend): extrapolates a move.
  reversion  a slowly drifting "fair" level plus a deviation that decays back towards it by a factor
             phi per day (AR(1)): the shape of a dip that recovers, which is what a swing trade bets on.

Per item, the noise variances (and phi) are fitted by maximum likelihood over a small grid scaled to
that item's own day-to-day volatility, and the model with the better AIC is kept. Days with no data
are simply not observed (the filter widens its uncertainty instead of guessing), and a day built from
few snapshots is trusted less: its observation noise is scaled up.

Nothing here is presented as a guarantee. Every forecast comes with an 80% interval (widened when the
backtest shows the model's own ranges were too narrow) and a walk-forward
backtest on the item's own history: parameters fitted only on older days, forecasts scored on the most
recent days, against the naive forecast "the price stays where it is". If the model doesn't beat naive
for an item, signals don't use it.

Pure Python, no I/O.
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass

Z80 = 1.2815516                 # two-sided 80% interval
MIN_OBS = 10                    # observed days needed to fit
MIN_HOLD = 7                    # newest days a backtest scores forecasts on (at least)
MIN_POINTS = 5                  # scored forecasts needed before a backtest counts
# Daily prices an item needs before a swing trade may use its forecast: three weeks, so the backtest
# fits on 14+ days and scores on the newest 7. Measured on synthetic series (150 each, 3-day horizon):
# with 17-20 days a random walk "beats naive" about as often as a real dip-and-recover pattern does
# (0.3-0.4 vs 0.3-0.6), so the check can't tell them apart; from 21 days the real patterns pull clear.
MIN_HISTORY_DAYS = 21
DIFFUSE = 1.0                   # prior variance of the starting level (log scale: about a factor e)


@dataclass(frozen=True)
class Model:
    kind: str          # "trend" | "reversion"
    q1: float          # trend: level noise;   reversion: level noise
    q2: float          # trend: slope noise;   reversion: deviation noise
    r: float           # observation noise (a day with a full set of snapshots)
    phi: float = 0.0   # reversion only: share of today's deviation left tomorrow

    @property
    def k(self) -> int:
        return 3 if self.kind == "trend" else 4

    def half_life_days(self) -> float | None:
        if self.kind != "reversion" or not 0 < self.phi < 1:
            return None
        return round(math.log(0.5) / math.log(self.phi), 1)


def _F(m: Model):
    return ((1.0, 1.0), (0.0, 1.0)) if m.kind == "trend" else ((1.0, 0.0), (0.0, m.phi))


def _H(m: Model):
    return (1.0, 0.0) if m.kind == "trend" else (1.0, 1.0)


def _predict(x, P, m: Model):
    (a, b), (c, d) = _F(m)
    x2 = (a * x[0] + b * x[1], c * x[0] + d * x[1])
    fp00, fp01 = a * P[0][0] + b * P[1][0], a * P[0][1] + b * P[1][1]
    fp10, fp11 = c * P[0][0] + d * P[1][0], c * P[0][1] + d * P[1][1]
    P2 = ((fp00 * a + fp01 * b + m.q1, fp00 * c + fp01 * d),
          (fp10 * a + fp11 * b, fp10 * c + fp11 * d + m.q2))
    return x2, P2


def _observe(x, P, m: Model):
    h0, h1 = _H(m)
    ph = (P[0][0] * h0 + P[0][1] * h1, P[1][0] * h0 + P[1][1] * h1)
    return h0 * x[0] + h1 * x[1], h0 * ph[0] + h1 * ph[1], ph


def _start(y0: float, m: Model):
    if m.kind == "trend":
        return (y0, 0.0), ((DIFFUSE, 0.0), (0.0, max(m.q2 * 10, 1e-4)))
    dev_var = m.q2 / max(1e-6, 1 - m.phi ** 2)
    return (y0, 0.0), ((DIFFUSE, 0.0), (0.0, dev_var))


def run(ys: list[float | None], ws: list[float], m: Model, horizons: tuple[int, ...] = (), burn: int = 2):
    """Filter the series. Returns (log-likelihood, final state, final covariance, forecasts) where
    forecasts[t][h] = (mean, variance) of y[t+h] made with data up to day t (only if horizons given)."""
    first = next((i for i, y in enumerate(ys) if y is not None), None)
    if first is None:
        return float("-inf"), None, None, {}
    x, P = _start(ys[first], m)
    ll, seen, fc = 0.0, 0, {}
    for t in range(first, len(ys)):
        if t > first:
            x, P = _predict(x, P, m)
        y = ys[t]
        if y is not None:
            mu, var, ph = _observe(x, P, m)
            S = var + m.r * ws[t]
            e = y - mu
            if seen >= burn:
                ll += -0.5 * (math.log(2 * math.pi * S) + e * e / S)
            k0, k1 = ph[0] / S, ph[1] / S
            x = (x[0] + k0 * e, x[1] + k1 * e)
            P = ((P[0][0] - k0 * ph[0], P[0][1] - k0 * ph[1]), (P[1][0] - k1 * ph[0], P[1][1] - k1 * ph[1]))
            seen += 1
        if horizons:
            fc[t] = ahead(x, P, m, max(horizons), only=horizons)
    return ll, x, P, fc


def ahead(x, P, m: Model, h: int, only: tuple[int, ...] | None = None) -> dict[int, tuple[float, float]]:
    out = {}
    for i in range(1, h + 1):
        x, P = _predict(x, P, m)
        if only is None or i in only:
            mu, var, _ = _observe(x, P, m)
            out[i] = (mu, var + m.r)
    return out


def _scale(ys: list[float | None]) -> float:
    """Typical squared day-to-day log change (median, robust to one-off spikes)."""
    d = sorted((b - a) ** 2 for a, b in zip(ys, ys[1:]) if a is not None and b is not None)
    if not d:
        return 1e-3
    return max(1e-4, d[len(d) // 2])


def candidates(v: float) -> list[Model]:
    out = [Model("trend", v * a, v * b, v * r) for a in (0.05, 0.25, 1.0) for b in (0.0, 0.003, 0.03)
           for r in (0.1, 0.5, 1.5)]
    out += [Model("reversion", v * a, v * b, v * r, phi) for phi in (0.3, 0.6, 0.85) for a in (0.01, 0.1)
            for b in (0.3, 1.0, 2.0) for r in (0.1, 0.5)]
    return out


def fit(ys: list[float | None], ws: list[float]) -> tuple[Model, float] | None:
    """Best model by AIC, with its log-likelihood; None with too little data."""
    if sum(1 for y in ys if y is not None) < MIN_OBS:
        return None
    best, best_aic, best_ll = None, float("inf"), 0.0
    for m in candidates(_scale(ys)):
        ll = run(ys, ws, m)[0]
        aic = 2 * m.k - 2 * ll
        if aic < best_aic:
            best, best_aic, best_ll = m, aic, ll
    return (best, best_ll) if best else None


def backtest(ys: list[float | None], ws: list[float], h: int) -> dict | None:
    """Walk-forward check: fit on all but the last `hold` days, then score the h-day forecasts whose
    targets fall in those last days against 'the price stays where it is' (last observed value)."""
    n = len(ys)
    first = next((i for i, y in enumerate(ys) if y is not None), None)
    if first is None:
        return None
    # a third of the item's OWN history (from its first observed day), 7..14 days: the days before
    # its first price (a 60-day window on a 4-week-old realm) are not history and must not eat the
    # fitting days (with n = the window, 24+ days were needed before anything could be checked)
    hold = max(MIN_HOLD, min(14, (n - first) // 3))
    f = fit(ys[:n - hold], ws[:n - hold])
    if not f:
        return None
    m = f[0]
    _, _, _, fc = run(ys, ws, m, horizons=(h,))
    last, last_at = None, {}
    for t, y in enumerate(ys):
        if y is not None:
            last = y
        last_at[t] = last
    em, en, inside, pts = 0.0, 0.0, 0, 0
    for t in range(max(0, n - hold - h), n - h):
        target = ys[t + h]
        if target is None or last_at.get(t) is None or t not in fc:
            continue
        mu, var = fc[t][h]
        em += abs(mu - target)
        en += abs(last_at[t] - target)
        sd = math.sqrt(max(var, 1e-12))
        inside += 1 if abs(target - mu) <= Z80 * sd else 0
        pts += 1
    if not pts:
        return None
    return {"horizon_days": h, "points": pts, "mae_pct": round(math.expm1(em / pts) * 100, 2),
            "naive_mae_pct": round(math.expm1(en / pts) * 100, 2),
            "skill": round(em / en, 3) if en > 0 else None, "coverage80": round(inside / pts, 3),
            "model": m.kind}


def series(rows: list[dict], first_day: int, last_day: int) -> tuple[list[float | None], list[float], list[int]]:
    """Daily rows (price_daily) -> log values per day (None where missing) and noise weights:
    a day built from fewer than 6 snapshots is trusted proportionally less."""
    by = {r["day"]: r for r in rows if r.get("market_value")}
    days = list(range(first_day, last_day + 1))
    ys = [math.log(by[d]["market_value"]) if d in by else None for d in days]
    ws = [max(1.0, 6 / max(1, by[d].get("snapshots") or 1)) if d in by else 1.0 for d in days]
    return ys, ws, days


def forecast(ys: list[float | None], ws: list[float], horizon: int = 7, check_h: int = 3) -> dict | None:
    """Fit on everything, forecast `horizon` days past the last day, and backtest the check_h-day forecast."""
    f = fit(ys, ws)
    if not f:
        return None
    m, ll = f
    _, x, P, _ = run(ys, ws, m)
    bt = backtest(ys, ws, check_h)
    widen = calibration(bt)
    out = []
    for h, (mu, var) in ahead(x, P, m, horizon).items():
        sd = math.sqrt(max(var, 1e-12)) * widen
        out.append({"h": h, "mid": round(math.exp(mu)), "lo": round(math.exp(mu - Z80 * sd)),
                    "hi": round(math.exp(mu + Z80 * sd)), "mu": mu, "sd": sd})
    level = math.exp(x[0]) if m.kind == "reversion" else None
    return {"model": m.kind, "params": {k: round(v, 6) for k, v in asdict(m).items() if k != "kind"},
            "half_life_days": m.half_life_days(), "fair_value": round(level) if level else None,
            "loglik": round(ll, 2), "days": out, "backtest": bt, "widened": round(widen, 2),
            "observed_days": sum(1 for y in ys if y is not None)}


def calibration(bt: dict | None) -> float:
    """How much to widen the model's ranges so they're honest: if fewer than 80% of recent prices fell
    inside the 80% range, scale the spread until they would have (never narrower; at most 3x)."""
    if not bt or not bt.get("points"):
        return 1.0
    from statistics import NormalDist
    c = min(0.98, max(0.05, bt["coverage80"]))
    if c >= 0.8:
        return 1.0
    return min(3.0, Z80 / NormalDist().inv_cdf((1 + c) / 2))


def prob_above(mu: float, sd: float, threshold: float) -> float:
    """P(price > threshold) when log price ~ N(mu, sd^2)."""
    if threshold <= 0:
        return 1.0
    z = (mu - math.log(threshold)) / max(sd, 1e-9)
    return 0.5 * (1 + math.erf(z / math.sqrt(2)))

"""Multi-source sales-rate fusion: a SHADOW model (docs/SALES_FUSION.md).

Computed and evaluated beside the current demand model (market/demand.py); it changes no live number. Nothing in
the app reads it until the switch rule in docs/SALES_FUSION.md is met on your own held-out sales.

State per item x house, one step a day (all on the log scale):

  x_t        log true units sold a day: a random walk, x_t = x_{t-1} + w,  w ~ N(0, q_x)
  b_inf      log over-count of the listing inference (cancels counted as sales: expected > 0)
  b_tsm      log share of sales TSM users record at this house (a subset: expected < 0)
  ls         log of your share of the market (only when an INDEPENDENT share measurement is given)

The biases are SHARED per house across items (b = b_house + u_item, u_item ~ N(0, tau^2)), learned in two stages:
stage 1 pools every item's evidence about the biases into a house posterior (Gaussian messages, the item prior divided
out); stage 2 filters each item with that posterior as its bias prior. Observations:

  inference  y = log((c + 0.5) s / span_d) = x + b_inf + e,  var = 1/(c + 0.5)/w + model terms   (c = buys seen)
  TSM house  y = log(sold_per_day) = x + b_tsm + e, var inflated by TSM's overlapping window; a figure under
             EXTERNAL_ZERO is a CENSORED observation (x + b_tsm likely below what TSM's sample could see), never log 0
  own share  y = log((own + 0.5) / exposure) = x + ls + e (only with an independent share; ls has its prior)
  bounds     own sales, the shared-sales floor and the inference's certain sales are LOWER BOUNDS on x: a probit
             likelihood P(Poisson(rate) >= u), applied by moment matching (truncated-Gaussian update) on the joint
             state; the reported numbers are also clamped at the window floors (a hard guarantee)
  TSM region never enters the state (scale unknown: a per-realm average or a region total); a diagnostic ratio only

Every number here is an ESTIMATE (evidence class "estimate"); nothing is a guarantee. Standard library only.
"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass, field
from typing import Any

from .demand import DECAY, Z80, gamma_quantile

DAY_MS = 86_400_000

# ── the random walk of x, mapped from the current model's discount (half-life ~4 days) ──────────────────────
# The Gamma-Poisson discount filter multiplies the evidence by DECAY each day: at steady state that is a local-level
# Kalman filter with gain K = 1 - DECAY (0.15). For a local level with q / R = r the steady gain solves K^2 = r (1 - K),
# so r = K^2 / (1 - K) = 0.0265. With q = r x R for an item's typical inference noise R, the fused filter has the SAME
# memory as the current model for a single-source item (the like-for-like shadow comparison), whatever its volume.
K_REF = 1.0 - DECAY
Q_RATIO = K_REF * K_REF / (1.0 - K_REF)
Q_X_MIN, Q_X_MAX = 0.002, 0.08       # sd 4.5%-28% a day: keeps busy items adaptable and thin ones from wandering
X0_MEAN, X0_SD = 0.0, 2.5            # weak prior: ~1 a day, a factor of 25 either way at 80% (thin items stay wide);
#                                      on x + b_inf when the item has the inference (see _run), else on x
X0_SD_POOL = 1.0e3                   # stage 1: x prior made flat so it never teaches the biases anything
BOUND_SOFT = 0.05                    # width of the truncation (log scale): nearly hard, numerically smooth
BOUND_SKIP_Z = 2.0                   # a bound more than 2 sd from the state is not binding: not applied
BOUND_MAX_VAR = 25.0                 # a lower bound on an x with sd > 5 carries no usable information: skipped

# ── house biases: weak priors centred on 0 (no bias), item deviations, slow drift ───────────────────────────
# 80%: factor 0.41-2.45 (inference), 0.08-13 (TSM). TSM's coverage of a Forever house is unknown (it may be a few % of
# sellers): a narrower prior let one TSM figure of 1 a day pull a 200-a-day inference to 48 (tests/test_fusion.py).
BIAS_PRIOR_SD = {"inf": 0.7, "tsm": 2.0}
BIAS_TAU = {"inf": 0.3, "tsm": 0.5}        # item-to-item spread around the house bias
BIAS_Q = 0.01 ** 2                         # drift a day (sd 1%): ~4% over two weeks
SENSOR_BIAS = {"inference": "inf", "tsm_house": "tsm"}

# ── sensor noise ─────────────────────────────────────────────────────────────────────────────────────────────
INF_MODEL_VAR = 0.04          # sd 0.2: the weights and the never-seen estimate are not exact
INF_AMBIG_VAR = 0.25          # x the share of removed units that could have expired (the weighted guess)
INF_ROUGH_VAR = 0.10          # x the share of rough (>2 h) pairs
INF_COVER_VAR = 0.10          # x the uncovered part of the day (time-of-day pattern not seen)
TSM_WINDOW_DAYS = 7           # ASSUMED: TSM does not state the window behind sold_per_day
TSM_MODEL_VAR = 0.09          # sd 0.3: one heavy TSM seller can dominate an item
EXTERNAL_ZERO = 0.05          # demand.EXTERNAL_ZERO: under it a TSM figure means "TSM users recorded none"
TSM_ZERO_S = 1.15             # probit width matching exp(-W e^z) at its midpoint (slope ln2/2 = phi(0)/s)
# A TSM zero is uninformative with this probability (no TSM user lists the item at this house, or the row is stale):
# likelihood eps + (1 - eps) Phi(...). A zero that conflicts strongly with the other evidence is then discounted instead
# of forcing the rate down (a busy item read at 50 a day fell to 10 with a plain censoring).
TSM_ZERO_EPS = 0.3
SHARE_MIN_EXPOSURE = 0.05     # a day you had under ~1 h listed says nothing about your share

LABEL_GOOD, LABEL_ROUGH = 2.5, 6.0          # hi/lo of the 80% interval
SWITCH_COVERAGE = (0.7, 0.9)
SWITCH_BLOCK_REPS = 2000


# ── inputs ───────────────────────────────────────────────────────────────────────────────────────────────────
@dataclass
class DayObs:
    """One item-day. `inf`: the chosen demand2_daily row (dict with lifecycle.FIELDS) or None; `tsm`: TSM's per-house
    sold_per_day or None (missing, not 0); `own`: your sold units that day or None; `own_exposure`: the fraction of
    the day you had it listed (None = unknown); `shared`: units sharing players sold (community_sales) or None."""
    inf: dict | None = None
    tsm: float | None = None
    own: int | None = None
    own_exposure: float | None = None
    shared: int | None = None


@dataclass
class Share:
    """Your share of the market. independent=False (calibration.demand_share is measured AGAINST the inference
    estimate, so own / share re-counts the inference): never used as a measurement of x."""
    value: float
    sd_log: float
    independent: bool
    basis: str = ""


@dataclass
class ItemInput:
    item_key: str
    days: dict[int, DayObs] = field(default_factory=dict)
    share: Share | None = None
    region: float | None = None          # TSM region sold_per_day: diagnostic only


@dataclass
class HouseBiases:
    names: list[str]
    mean: list[float]
    cov: list[list[float]]
    n_items: int = 0
    n_anchored: int = 0
    n_both: int = 0
    skipped: int = 0


# ── small dense linear algebra (n <= 4) ────────────────────────────────────────────────────────────────────
def _eye(n: int, v: float = 1.0) -> list[list[float]]:
    return [[v if i == j else 0.0 for j in range(n)] for i in range(n)]


def _inv(a: list[list[float]]) -> list[list[float]] | None:
    """Gauss-Jordan with partial pivoting; None when singular."""
    n = len(a)
    m = [list(r) + [1.0 if i == j else 0.0 for j in range(n)] for i, r in enumerate(a)]
    for c in range(n):
        p = max(range(c, n), key=lambda r: abs(m[r][c]))
        if abs(m[p][c]) < 1e-14:
            return None
        m[c], m[p] = m[p], m[c]
        piv = m[c][c]
        m[c] = [v / piv for v in m[c]]
        for r in range(n):
            if r != c and m[r][c]:
                f = m[r][c]
                m[r] = [v - f * w for v, w in zip(m[r], m[c])]
    return [r[n:] for r in m]


def _mv(a: list[list[float]], v: list[float]) -> list[float]:
    return [sum(x * y for x, y in zip(r, v)) for r in a]


def _mm(a: list[list[float]], b: list[list[float]]) -> list[list[float]]:
    bt = list(zip(*b))
    return [[sum(x * y for x, y in zip(r, c)) for c in bt] for r in a]


def _psd(a: list[list[float]]) -> bool:
    """Cholesky succeeds on a + tiny jitter."""
    n = len(a)
    low = [[0.0] * n for _ in range(n)]
    for i in range(n):
        for j in range(i + 1):
            s = a[i][j] - sum(low[i][k] * low[j][k] for k in range(j))
            if i == j:
                if s < -1e-9:
                    return False
                low[i][i] = math.sqrt(max(s, 0.0) + 1e-12)
            else:
                low[i][j] = s / low[j][j]
    return True


def _phi(z: float) -> float:
    return math.exp(-0.5 * z * z) / math.sqrt(2 * math.pi)


def _Phi(z: float) -> float:
    return 0.5 * math.erfc(-z / math.sqrt(2))


def _mills(a: float) -> float:
    """phi(a) / Phi(a), stable for very negative a."""
    if a < -30:
        return -a + 1.0 / max(-a, 1e-300)
    return _phi(a) / max(_Phi(a), 1e-300)


# ── the filter ───────────────────────────────────────────────────────────────────────────────────────────────
class _State:
    def __init__(self, names: list[str], mean: list[float], cov: list[list[float]]):
        self.names = names
        self.m = list(mean)
        self.P = [list(r) for r in cov]
        self.idx = {n: i for i, n in enumerate(names)}
        self.info: dict[str, float] = {"prior": 1.0 / self.P[0][0]}    # precision on x per source
        self.active: dict[str, dict] = {}

    def _h(self, coef: dict[str, float]) -> list[float]:
        h = [0.0] * len(self.names)
        for k, c in coef.items():
            h[self.idx[k]] = c
        return h

    def _credit(self, tag: str, p00_before: float) -> None:
        gain = 1.0 / max(self.P[0][0], 1e-12) - 1.0 / max(p00_before, 1e-12)
        if gain > 0:
            self.info[tag] = self.info.get(tag, 0.0) + gain

    def predict(self, q_x: float, steps: int = 1, q_b: float = BIAS_Q) -> None:
        if steps <= 0:
            return
        p_before = self.P[0][0]
        self.P[0][0] += q_x * steps
        for n, i in self.idx.items():
            if n.startswith("b_"):
                self.P[i][i] += q_b * steps
        f = p_before / self.P[0][0]
        for k in self.info:
            self.info[k] *= f

    def _apply(self, h: list[float], dm: float, dv: float, v: float) -> None:
        ph = _mv(self.P, h)
        k = [x / v for x in ph]
        n = len(self.m)
        self.m = [self.m[i] + k[i] * dm for i in range(n)]
        self.P = [[self.P[i][j] + k[i] * k[j] * dv for j in range(n)] for i in range(n)]
        for i in range(n):                       # symmetric, positive diagonal
            for j in range(i):
                s = 0.5 * (self.P[i][j] + self.P[j][i])
                self.P[i][j] = self.P[j][i] = s
            self.P[i][i] = max(self.P[i][i], 1e-10)

    def gauss(self, coef: dict[str, float], y: float, r: float, tag: str) -> None:
        h = self._h(coef)
        v = sum(a * b for a, b in zip(h, _mv(self.P, h)))
        m = sum(a * b for a, b in zip(h, self.m))
        s = v + r
        p00 = self.P[0][0]
        # Kalman: dm = v/s (y - m), dv = -v^2/s
        self._apply(h, v / s * (y - m), -v * v / s, v)
        self._credit(tag, p00)

    def poisson(self, coef: dict[str, float], count: float, exposure: float, extra_var: float, tag: str,
                inflate: float = 1.0) -> None:
        """A count with a log link: count ~ Poisson(exposure * e^z) with overdispersion, z = h.state. Working response
        y(z) = z + (count - mu)/mu with variance R(z) = (1/mu + extra_var) x inflate, mu = exposure e^z (the GLM /
        iterated-EKF linearisation). The linearisation point is the fixed point z* = m + v/(v+R(z*)) (y(z*) - m),
        found by bisection (the function changes sign once between the bracket ends, so it always converges, also
        when the first count sits many sd from the prior: Gauss-Newton steps diverged there on real data). The
        variance comes from the PREDICTED count, not the observed one (weighting by the observed count biases thin
        items upward); a zero count is a proper observation with variance 1/mu (weak when mu is small)."""
        if exposure <= 0:
            return
        h = self._h(coef)
        v = sum(a * b for a, b in zip(h, _mv(self.P, h)))
        m = sum(a * b for a, b in zip(h, self.m))
        log_e = math.log(exposure)

        def yr(z: float) -> tuple[float, float]:
            mu = math.exp(max(min(z + log_e, 300.0), -300.0))
            return z + (count - mu) / mu, (1.0 / mu + extra_var) * inflate

        def g(z: float) -> float:
            y, r = yr(z)
            return m + v / (v + r) * (y - m) - z

        ml = math.log(count + 0.5) - log_e                 # the count's own level
        lo = min(m, ml) - 10.0 - 3.0 * math.sqrt(v)
        hi = max(m, ml) + 10.0
        if not (g(lo) > 0 > g(hi)):
            return                                          # no bracket: leave the state as it is (never seen)
        for _ in range(80):
            mid = 0.5 * (lo + hi)
            if g(mid) > 0:
                lo = mid
            else:
                hi = mid
            if hi - lo < 1e-7:
                break
        y, r = yr(0.5 * (lo + hi))
        p00 = self.P[0][0]
        self._apply(h, v / (v + r) * (y - m), -v * v / (v + r), v)
        self._credit(tag, p00)

    def bound(self, coef: dict[str, float], u: float, s: float, d: int, tag: str, eps: float = 0.0) -> None:
        """Likelihood eps + (1 - eps) Phi(d (z - u) / s) on z = h.state (d=+1 lower bound, -1 upper): exact moment
        matching of the Gaussian times it (the truncated-Gaussian update, softened by s; eps > 0 = robust: a strongly
        violated bound is discounted)."""
        h = self._h(coef)
        v = sum(a * b for a, b in zip(h, _mv(self.P, h)))
        if v > BOUND_MAX_VAR:
            return
        m = sum(a * b for a, b in zip(h, self.m))
        c = math.sqrt(v + s * s)
        a = d * (m - u) / c
        st = self.active.setdefault(tag, {"applied": 0, "binding_days": 0, "max_shift_sd": 0.0})
        if a > BOUND_SKIP_Z:
            # the bound is BOUND_SKIP_Z sd away: not binding. Moment matching it anyway would trim the far tail every
            # day and ratchet the mean (repeated assumed-density updates of one constraint), so it is skipped.
            return
        if eps > 0:
            pa = _Phi(a)
            r = (1 - eps) * _phi(a) / (eps + (1 - eps) * pa)
        else:
            r = _mills(a)
        dm = d * v * r / c
        dv = -v * v / (c * c) * r * (a + r)
        dv = max(dv, -v * (1 - 1e-6))
        p00 = self.P[0][0]
        self._apply(h, dm, dv, v)
        self._credit(tag, p00)
        shift = abs(dm) / math.sqrt(v) if v > 0 else 0.0
        st["applied"] += 1
        if shift > 0.05:
            st["binding_days"] += 1
        st["max_shift_sd"] = round(max(st["max_shift_sd"], shift), 3)

    def marg(self, names: list[str]) -> tuple[list[float], list[list[float]]]:
        ix = [self.idx[n] for n in names]
        return [self.m[i] for i in ix], [[self.P[i][j] for j in ix] for i in ix]


def units_per_buy(inp: ItemInput) -> float:
    """Units per buy over the item's rows (as demand._posterior: pooled over the window, never per day: a day with no
    buy would otherwise count its units one by one and read a stack item's quiet day as strong evidence)."""
    units = events = 0.0
    for o in inp.days.values():
        if o.inf is not None and (o.inf.get("pairs") or 0):
            units += (o.inf.get("partial") or 0) + (o.inf.get("early") or 0)
            events += o.inf.get("events") or 0
    return max(1.0, units / events) if events else 1.0


def _inf_obs(r: dict, s: float = 1.0) -> tuple[float, float, float, float] | None:
    """(buys seen c, exposure in days/units-per-buy, model variance, inflation 1/w) of one demand2_daily row, or None
    (no pair, no span); `s` = the item's units per buy. On the log scale the row says x + b_inf with variance
    ~ 1/(expected buys) + model terms."""
    pairs = r.get("pairs") or 0
    span_d = (r.get("span_ms") or 0) / DAY_MS
    if not pairs or span_d <= 0:
        return None
    c = max(0.0, float(r.get("sales_est") or 0.0)) / s
    w = 1 - 0.5 * ((r.get("rough_pairs") or 0) / pairs)          # rough days count half, as in demand._posterior
    gone = (r.get("early") or 0) + (r.get("ambiguous") or 0) + (r.get("partial") or 0)
    amb = (r.get("ambiguous") or 0) / gone if gone else 0.0
    extra = INF_MODEL_VAR + INF_AMBIG_VAR * amb + INF_ROUGH_VAR * ((r.get("rough_pairs") or 0) / pairs) + \
        INF_COVER_VAR * max(0.0, 1.0 - min(1.0, span_d))
    return c, span_d / s, extra, 1.0 / w


def _lower_rate(units: float) -> float | None:
    """The one-sided 95% lower confidence limit of a Poisson rate given `units` seen: the rate is at least this (a
    realised count can exceed its rate, so the bound is on the rate, not the count)."""
    if units is None or units < 1:
        return None
    return gamma_quantile(float(units), 0.05)


def _sensors(inp: ItemInput) -> set[str]:
    out = set()
    for o in inp.days.values():
        if o.inf is not None and (o.inf.get("pairs") or 0):
            out.add("inference")
        if o.tsm is not None:
            out.add("tsm_house")
        if o.own:
            out.add("own_floor")
        if o.shared:
            out.add("shared_floor")
    if inp.share is not None and inp.share.independent and any(
            o.own is not None and (o.own_exposure or 0) >= SHARE_MIN_EXPOSURE for o in inp.days.values()):
        out.add("own_share")
    return out


def _q_x(inp: ItemInput) -> float:
    s = units_per_buy(inp)
    rs = sorted((1.0 / (ob[0] + 0.5) + ob[2]) * ob[3] for o in inp.days.values()
                if o.inf is not None and (ob := _inf_obs(o.inf, s)) is not None)
    r = rs[len(rs) // 2] if rs else 1.0
    return min(Q_X_MAX, max(Q_X_MIN, Q_RATIO * r))


def _run(inp: ItemInput, bias_names: list[str], bias_mean: list[float], bias_cov: list[list[float]], day_from: int,
         day_to: int, x0_sd: float = X0_SD, path: bool = False, bias_q: float = BIAS_Q, bounds: bool = True) -> tuple[_State, list]:
    """One item's filter. The bias prior is the full Gaussian (mean, covariance over bias_names); only the biases of
    sensors the item has become states."""
    sens = _sensors(inp)
    keep = [i for i, b in enumerate(bias_names) if any(SENSOR_BIAS.get(s) == b for s in sens)]
    names = ["x"] + [f"b_{bias_names[i]}" for i in keep]
    mean = [X0_MEAN] + [bias_mean[i] for i in keep]
    n = len(names)
    cov = [[0.0] * n for _ in range(n)]
    cov[0][0] = x0_sd ** 2
    for a, i in enumerate(keep, 1):
        for b, j in enumerate(keep, 1):
            cov[a][b] = bias_cov[i][j]
    if "b_inf" in names:
        # The weak prior is on the inference's own scale (z = x + b_inf ~ N(X0_MEAN, x0_sd^2), as the current model's
        # prior is on its counts): x = z - b_inf. A prior on x itself would never wash out while b_inf is unknown and
        # would pull every busy item toward 1 a day (180 a day read as 116).
        ib = names.index("b_inf")
        mean[0] = X0_MEAN - mean[ib]
        cov[0][0] = x0_sd ** 2 + cov[ib][ib]
        for j in range(1, n):
            cov[0][j] = cov[j][0] = -cov[ib][j]
    use_share = "own_share" in sens
    if use_share:
        assert inp.share is not None
        names.append("ls")
        mean.append(math.log(inp.share.value))
        for r in cov:
            r.append(0.0)
        cov.append([0.0] * n + [inp.share.sd_log ** 2])
    st = _State(names, mean, cov)
    q = _q_x(inp)
    s_buy = units_per_buy(inp)
    out = []
    last_zero = None
    last = day_from
    for day in range(day_from, day_to + 1):
        st.predict(q, day - last if day > day_from else 0, bias_q)
        last = day
        o = inp.days.get(day)
        if o is not None:
            if o.inf is not None and (ob := _inf_obs(o.inf, s_buy)) is not None:
                st.poisson({"x": 1.0, "b_inf": 1.0}, ob[0], ob[1], ob[2], "inference", inflate=ob[3])
            if o.tsm is not None:
                if o.tsm >= EXTERNAL_ZERO:
                    # one TSM window's sales counted ~TSM_WINDOW_DAYS times by daily overlapping figures: var x W
                    st.poisson({"x": 1.0, "b_tsm": 1.0}, o.tsm * TSM_WINDOW_DAYS, TSM_WINDOW_DAYS, TSM_MODEL_VAR,
                               "tsm_house", inflate=TSM_WINDOW_DAYS)
                elif last_zero is None or day - last_zero >= TSM_WINDOW_DAYS:
                    # censored: P(TSM saw none) = exp(-rate_tsm W): an upper bound, once per window
                    st.bound({"x": 1.0, "b_tsm": 1.0}, math.log(math.log(2) / TSM_WINDOW_DAYS), TSM_ZERO_S, -1,
                             "tsm_zero", eps=TSM_ZERO_EPS)
                    last_zero = day
            if use_share and o.own is not None and (o.own_exposure or 0) >= SHARE_MIN_EXPOSURE:
                assert o.own_exposure is not None
                st.poisson({"x": 1.0, "ls": 1.0}, o.own, o.own_exposure, 0.02, "own_share")
            if bounds:                       # after the day's measurements
                _bounds(st, o)
        if path:
            out.append((day, st.m[0], st.P[0][0]))
    return st, out


def _bounds(st: _State, o: DayObs) -> None:
    """The day's lower bounds on x (own sales, shared sales, the inference's certain sales): hard truncation (moment
    matching) at the 95% lower confidence limit of the rate; no pull while the state is well above it."""
    for tag, units in (("own_floor", o.own), ("shared_floor", o.shared)):
        lr = _lower_rate(units) if units else None
        if lr:
            st.bound({"x": 1.0}, math.log(lr), BOUND_SOFT, 1, tag)
    if o.inf is not None and (o.inf.get("sales_lo") or 0) >= 1 and (o.inf.get("span_ms") or 0) > 0:
        lr = _lower_rate(o.inf["sales_lo"])
        if lr:
            st.bound({"x": 1.0}, math.log(lr / (o.inf["span_ms"] / DAY_MS)), BOUND_SOFT, 1, "certain")


# ── stage 1: house biases ──────────────────────────────────────────────────────────────────────────────────────
def prior_biases() -> HouseBiases:
    return HouseBiases(["inf", "tsm"], [0.0, 0.0], [[BIAS_PRIOR_SD["inf"] ** 2, 0.0], [0.0, BIAS_PRIOR_SD["tsm"] ** 2]])


def learn_house_biases(items: list[ItemInput], day_from: int, day_to: int) -> HouseBiases:
    """Pool the items' evidence about the house biases: each item runs with a flat x prior and the item-level bias
    prior N(0, sd0^2 + tau^2) and the biases held constant over the window (with drift they would soak up a share of
    every change of x, information without precision); its posterior divided by that prior is a Gaussian message on its own biases
    (precision L, information e); with the item deviation tau the message on the HOUSE biases has precision
    H = (I + L T)^-1 L and information (I + L T)^-1 e (no inverse of L needed: L may be singular). Only items with
    an anchor (own sales with an independent share) or two bias-carrying sensors teach anything; the rest are left out.
    Lower bounds are NOT pooled: a one-sided constraint at a confidence limit only ever pushes a bias one way, and
    pooled over hundreds of items that is a bias of its own (tools/fusion_backtest.py showed a true 1.8x over-count
    learned as 0.8x from a handful of certain-sales bounds). Bounds protect each item's output in stage 2."""
    hb = prior_biases()
    names = hb.names
    n = len(names)
    p0inv = _inv(hb.cov)
    assert p0inv is not None
    H = [list(r) for r in p0inv]
    h = _mv(p0inv, hb.mean)
    for it in items:
        sens = _sensors(it)
        anchored = "own_share" in sens
        both = {"inference", "tsm_house"} <= sens
        if not anchored and not both:
            continue
        bvar = {b: BIAS_PRIOR_SD[b] ** 2 + BIAS_TAU[b] ** 2 for b in names}
        st, _ = _run(it, names, [0.0] * n, [[bvar[b] if i == j else 0.0 for j in range(n)] for i, b in enumerate(names)],
                     day_from, day_to, x0_sd=X0_SD_POOL, bias_q=0.0, bounds=False)
        present = [b for b in names if f"b_{b}" in st.idx]
        if not present:
            continue
        m_i, C_i = st.marg([f"b_{b}" for b in present])
        Ci = _inv(C_i)
        k = len(present)
        Pp = [[bvar[present[i]] if i == j else 0.0 for j in range(k)] for i in range(k)]
        Ppi = _inv(Pp)
        if Ci is None or Ppi is None:
            hb.skipped += 1
            continue
        L = [[Ci[i][j] - Ppi[i][j] for j in range(k)] for i in range(k)]
        e = [a - b for a, b in zip(_mv(Ci, m_i), _mv(Ppi, [0.0] * k))]
        if not _psd(L):
            hb.skipped += 1
            continue
        Tk = [[BIAS_TAU[present[i]] ** 2 if i == j else 0.0 for j in range(k)] for i in range(k)]
        A = _inv([[(1.0 if i == j else 0.0) + sum(L[i][t] * Tk[t][j] for t in range(k)) for j in range(k)]
                  for i in range(k)])
        if A is None:
            hb.skipped += 1
            continue
        Hi, hi = _mm(A, L), _mv(A, e)
        for i in range(k):
            gi = names.index(present[i])
            h[gi] += hi[i]
            for j in range(k):
                H[gi][names.index(present[j])] += Hi[i][j]
        hb.n_items += 1
        hb.n_anchored += anchored
        hb.n_both += both
    cov = _inv(H)
    if cov is None:
        return hb
    hb.cov = [[0.5 * (cov[i][j] + cov[j][i]) for j in range(n)] for i in range(n)]
    hb.mean = _mv(hb.cov, h)
    return hb


def _pct_words(f: float) -> str:
    return f"{f * 100:.0f}%" if f < 1.95 else f"{f:.1f}x"


def describe_biases(hb: HouseBiases) -> dict:
    """The house biases in plain words, with an 80% range and whether they were learned or are the prior."""
    out: dict = {"n_items": hb.n_items, "n_anchored": hb.n_anchored, "n_with_inference_and_tsm": hb.n_both}
    for i, b in enumerate(hb.names):
        sd = math.sqrt(max(hb.cov[i][i], 0.0))
        f, lo, hi = math.exp(hb.mean[i]), math.exp(hb.mean[i] - Z80 * sd), math.exp(hb.mean[i] + Z80 * sd)
        prior_sd = BIAS_PRIOR_SD[b]
        learned = hb.n_anchored > 0 and sd < 0.8 * prior_sd
        if b == "inf":
            text = (f"the listing inference over-counts about {f:.1f}x (80% range {lo:.1f}-{hi:.1f}x)" if f >= 1 else
                    f"the listing inference sees about {f:.0%} of sales (80% range {_pct_words(lo)}-{_pct_words(hi)})")
        else:
            text = f"TSM sees about {_pct_words(f)} of sales at this house (80% range {_pct_words(lo)}-{_pct_words(hi)})"
        if not learned:
            text = ("not learned: " + ("no own sales with a known share here" if hb.n_anchored == 0
                                       else "too little anchored evidence")
                    + f"; the prior stands ({text})")
        out[b] = {"factor": round(f, 3), "lo80": round(lo, 3), "hi80": round(hi, 3), "log_mean": round(hb.mean[i], 4),
                  "log_sd": round(sd, 4), "prior_sd": prior_sd, "learned": learned, "text": text}
    if len(hb.names) == 2:
        d = hb.mean[0] - hb.mean[1]
        v = hb.cov[0][0] + hb.cov[1][1] - 2 * hb.cov[0][1]
        sd = math.sqrt(max(v, 0.0))
        out["inf_over_tsm"] = {"factor": round(math.exp(d), 3), "lo80": round(math.exp(d - Z80 * sd), 3),
                               "hi80": round(math.exp(d + Z80 * sd), 3), "learned": hb.n_both > 0 and
                               sd < 0.8 * math.hypot(BIAS_PRIOR_SD["inf"], BIAS_PRIOR_SD["tsm"]),
                               "text": "the inference reads about "
                                       f"{math.exp(d):.1f}x what TSM users record (learned from items with both; "
                                       "the absolute level needs own sales)"}
    return out


# ── stage 2: one item ──────────────────────────────────────────────────────────────────────────────────────────
def _label(lo: float, hi: float) -> str:
    r = hi / lo if lo > 0 else float("inf")
    return "good" if r <= LABEL_GOOD else "rough" if r <= LABEL_ROUGH else "poor"


def _floors(inp: ItemInput, day_from: int, day_to: int) -> dict[str, float]:
    days = max(1, day_to - day_from)          # like demand._own_sales / _with_shared_floor: the window total / days
    own = sum(o.own or 0 for d, o in inp.days.items() if day_from <= d <= day_to)
    sh = sum(o.shared or 0 for d, o in inp.days.items() if day_from <= d <= day_to)
    lo_units = sum((o.inf or {}).get("sales_lo") or 0 for d, o in inp.days.items() if day_from <= d <= day_to and o.inf)
    span = sum(((o.inf or {}).get("span_ms") or 0) for d, o in inp.days.items() if day_from <= d <= day_to and o.inf)
    out = {}
    if own:
        out["own_floor"] = round(own / days, 2)
    if sh:
        out["shared_floor"] = round(sh / days, 2)
    if lo_units and span:
        out["certain"] = round(lo_units / (span / DAY_MS), 2)
    return out


def fuse_item(inp: ItemInput, house: HouseBiases, day_from: int, day_to: int, path: bool = False) -> dict:
    """The fused rate of one item at day_to, with its 80% interval, label, the share of the evidence each source gave,
    the item's biases, the constraints and their state. `path`: the filtered (day, log mean, log var) each day."""
    bcov = [[house.cov[i][j] + (BIAS_TAU[b] ** 2 if i == j else 0.0) for j in range(len(house.names))]
            for i, b in enumerate(house.names)]
    st, pth = _run(inp, house.names, house.mean, bcov, day_from, day_to, path=path)
    m, v = st.m[0], st.P[0][0]
    sd = math.sqrt(v)
    mid, lo, hi = math.exp(m), math.exp(m - Z80 * sd), math.exp(m + Z80 * sd)
    floors = _floors(inp, day_from, day_to)
    constraints = []
    for tag, per_day in floors.items():
        clamped = per_day > lo or per_day > mid
        constraints.append({"code": tag, "per_day": per_day, **st.active.get(tag, {"applied": 0, "binding_days": 0,
                                                                                    "max_shift_sd": 0.0}),
                            "clamped": clamped})
        mid, lo = max(mid, per_day), max(lo, per_day)
        hi = max(hi, mid)
    if "tsm_zero" in st.active:
        constraints.append({"code": "tsm_zero", "per_day": None, **st.active["tsm_zero"], "clamped": False})
    tot = sum(st.info.values()) or 1.0
    weights = {k: round(val / tot, 3) for k, val in sorted(st.info.items(), key=lambda kv: -kv[1])}
    sens = _sensors(inp)
    items_b = {}
    for b in ("inf", "tsm"):
        if f"b_{b}" in st.idx:
            i = st.idx[f"b_{b}"]
            items_b[b] = {"factor": round(math.exp(st.m[i]), 3), "log_sd": round(math.sqrt(st.P[i][i]), 3)}
    excluded = []
    if inp.region is not None:
        excluded.append({"source": "tsm_region", "sold_per_day": inp.region,
                         "reason": "region figure: its scale (per-realm average or region total) is not stated and it "
                                   "mixes other houses; diagnostic ratio only, never a house rate",
                         "ratio_fused_to_region": round(mid / inp.region, 3) if inp.region > 0 else None})
    if inp.share is not None and not inp.share.independent:
        excluded.append({"source": "own_share", "reason": "the share is measured against the inference estimate "
                                                          "itself (calibration.demand_share): own / share would count "
                                                          "the inference twice; your sales are used as a lower bound "
                                                          "only"})
    notes = []
    if "inference" in sens and "own_share" not in sens and house.n_anchored == 0:
        notes.append("biases not learned: no own sales here; the range includes the inference's unknown over-count")
    # How well the item is located on the inference's own scale (x + b_inf): what ranking items against each other at
    # this house needs. Without anchors the level (label) stays poor through the unknown over-count, while the ranking
    # label can still be good.
    label_rel = None
    if "b_inf" in st.idx:
        i = st.idx["b_inf"]
        sd_z = math.sqrt(max(st.P[0][0] + 2 * st.P[0][i] + st.P[i][i], 1e-12))
        label_rel = _label(math.exp(-Z80 * sd_z), math.exp(Z80 * sd_z))
    out = {"item_key": inp.item_key, "units_per_day": round(mid, 2), "lo80": round(lo, 2), "hi80": round(hi, 2),
           "label": _label(lo, hi), "label_ranking": label_rel, "log_mean": round(m, 4), "log_sd": round(sd, 4),
           "weights": weights,
           "sensors": sorted(sens), "biases": items_b, "constraints": constraints, "excluded": excluded,
           "notes": notes, "evidence_class": "estimate", "shadow": True, "q_x": round(_q_x(inp), 5)}
    if path:
        out["path"] = pth
    return out


def fuse_house(items: list[ItemInput], day_from: int, day_to: int, bias_to: int | None = None) -> dict:
    """Stage 1 (biases from data up to `bias_to`, default day_to) then stage 2 for every item."""
    hb = learn_house_biases(items, day_from, day_to if bias_to is None else bias_to)
    return {"house": describe_biases(hb), "items": {it.item_key: fuse_item(it, hb, day_from, day_to) for it in items},
            "_biases": hb}


# ── the switch rule ───────────────────────────────────────────────────────────────────────────────────────────
def switch_rule(rows: list[dict], reps: int = SWITCH_BLOCK_REPS, seed: int = 7) -> dict:
    """Held-out weeks of YOUR realised sales. rows: {block, err_current, err_fused, covered_fused} (one per item-week;
    block = the held-out week, or house-week). The fused model may replace the current one only when its MAE is lower
    with a 95% block-bootstrap interval of (current - fused) above 0, AND its 80%-interval coverage is within
    SWITCH_COVERAGE. Anything less: stay in shadow."""
    if not rows:
        return {"verdict": "stay_shadow", "reasons": ["no held-out weeks of own sales"], "n": 0}
    blocks: dict = {}
    for r in rows:
        blocks.setdefault(r["block"], []).append(r)
    keys = sorted(blocks, key=str)
    mae_c = sum(r["err_current"] for r in rows) / len(rows)
    mae_f = sum(r["err_fused"] for r in rows) / len(rows)
    cov = sum(1 for r in rows if r["covered_fused"]) / len(rows)
    rng = random.Random(seed)
    diffs = []
    for _ in range(reps):
        pick = [blocks[keys[rng.randrange(len(keys))]] for _ in keys]
        flat = [r for b in pick for r in b]
        diffs.append(sum(r["err_current"] - r["err_fused"] for r in flat) / len(flat))
    diffs.sort()
    ci = (diffs[int(0.025 * reps)], diffs[min(reps - 1, int(0.975 * reps))])
    reasons = []
    if len(keys) < 4:
        reasons.append(f"only {len(keys)} held-out block(s): at least 4 needed")
    if not ci[0] > 0:
        reasons.append(f"MAE gain {mae_c - mae_f:+.3f}, 95% block-bootstrap interval {ci[0]:+.3f}..{ci[1]:+.3f} "
                       "does not exclude 0")
    if not SWITCH_COVERAGE[0] <= cov <= SWITCH_COVERAGE[1]:
        reasons.append(f"80% interval coverage {cov:.2f} outside {SWITCH_COVERAGE[0]}-{SWITCH_COVERAGE[1]}")
    return {"verdict": "switch_allowed" if not reasons else "stay_shadow", "reasons": reasons, "n": len(rows),
            "blocks": len(keys), "mae_current": round(mae_c, 4), "mae_fused": round(mae_f, 4),
            "gain_ci95": [round(ci[0], 4), round(ci[1], 4)], "coverage_fused": round(cov, 3),
            "rule": "fused MAE lower with a 95% block-bootstrap interval excluding 0, and 80% coverage in 0.7-0.9, "
                    "on held-out weeks of your own realised sales"}


# ── real data: the shadow run ─────────────────────────────────────────────────────────────────────────────────
def best_per_day(rows: list[dict]) -> list[dict]:
    """The row demand.daily uses per day (the source covering more of the day, own on a tie): same rule as
    demand._best_per_day (tests compare them)."""
    best: dict[int, dict] = {}
    for r in rows:
        k = (r["span_ms"] - r["rough_pairs"] * 3_600_000, r["source"] == "own")
        cur = best.get(r["day"])
        if cur is None or k > cur["_k"]:
            best[r["day"]] = {**r, "sales_est": round(r["sales_est"], 2), "_k": k}
    return [best[d] for d in sorted(best)]


def _has_table(conn, name: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


def read_inputs(conn, market_id: str, today: int, days: int = 14, limit: int | None = None,
                house_area: str | None = None) -> tuple[list[ItemInput], dict[str, list[dict]], dict]:
    """ItemInputs of a market from a sqlite3 connection (read only): demand2_daily, external_sales (Umbral house rows
    of `house_area`, TSM region rows), auction_mail sales, community_sales. Missing tables are reported, not zero."""
    import sqlite3
    conn.row_factory = sqlite3.Row
    d0 = today - days
    present: dict = {"demand2_daily": _has_table(conn, "demand2_daily"), "external_sales": _has_table(conn, "external_sales"),
                     "auction_mail": _has_table(conn, "auction_mail"), "community_sales": _has_table(conn, "community_sales")}
    by: dict[str, list[dict]] = {}
    if present["demand2_daily"]:
        for r in conn.execute("SELECT * FROM demand2_daily WHERE market_id=? AND day BETWEEN ? AND ?",
                              (market_id, d0, today)):
            by.setdefault(r["item_key"], []).append(dict(r))
    keys = sorted(by, key=lambda k: -sum(x["sales_est"] for x in by[k]))
    if limit:
        keys = keys[:limit]
    items = {k: ItemInput(k) for k in keys}
    rows_best = {}
    for k in keys:
        rows_best[k] = best_per_day(by[k])
        for r in rows_best[k]:
            items[k].days.setdefault(r["day"], DayObs()).inf = r
    counts = {"tsm_house": 0, "tsm_region": 0, "own_sales": 0, "shared": 0}
    if present["external_sales"] and house_area:
        for r in conn.execute("SELECT item_key, day, sold_per_day FROM external_sales WHERE source='umbral' AND "
                              "scope='house' AND area=? AND day BETWEEN ? AND ?", (house_area, d0, today)):
            if r["item_key"] in items and r["sold_per_day"] is not None:
                items[r["item_key"]].days.setdefault(r["day"], DayObs()).tsm = float(r["sold_per_day"])
                counts["tsm_house"] += 1
    if present["auction_mail"]:
        for r in conn.execute("SELECT item_id, occurred_at, quantity FROM auction_mail WHERE kind='sale' AND market_id=? "
                              "AND occurred_at>=? AND occurred_at<?", (market_id, d0 * DAY_MS, (today + 1) * DAY_MS)):
            k = str(r["item_id"])
            if k in items:
                o = items[k].days.setdefault(r["occurred_at"] // DAY_MS, DayObs())
                o.own = (o.own or 0) + int(r["quantity"])
                counts["own_sales"] += 1
    if present["community_sales"]:
        for r in conn.execute("SELECT item_key, day, units FROM community_sales WHERE market_id=? AND day BETWEEN ? AND ?",
                              (market_id, d0, today)):
            if r["item_key"] in items and r["units"]:
                items[r["item_key"]].days.setdefault(r["day"], DayObs()).shared = int(r["units"])
                counts["shared"] += 1
    return list(items.values()), rows_best, {"tables": present, "rows": counts}


def shadow_run(conn, market_id: str, today: int, days: int = 14, limit: int | None = None,
               house_area: str | None = None) -> dict:
    """Current estimate (demand.from_rows on the same rows: the Gamma-Poisson core, no read-time layers) vs fused,
    per item. Read only. The report says which sensors were present."""
    from .demand import from_rows
    items, rows_best, meta = read_inputs(conn, market_id, today, days, limit, house_area)
    res = fuse_house(items, today - days, today)
    out_items: list[dict[str, Any]] = []
    ratios = []
    inside = 0
    for it in items:
        cur = from_rows(rows_best[it.item_key], today) if rows_best.get(it.item_key) else None
        f = res["items"][it.item_key]
        c = {k: cur.get(k) for k in ("units_per_day", "lo80", "hi80", "label")} if cur else None
        if c and c["units_per_day"]:
            ratios.append(f["units_per_day"] / c["units_per_day"])
            inside += f["lo80"] <= c["units_per_day"] <= f["hi80"]
        out_items.append({"item_key": it.item_key, "current": c,
                          "fused": {k: f[k] for k in ("units_per_day", "lo80", "hi80", "label", "label_ranking",
                                                      "weights", "sensors", "constraints", "notes")}})
    ratios.sort()
    sensors_present = sorted({s for it in out_items for s in it["fused"]["sensors"]})
    summary = {"market_id": market_id, "today": today, "days": days, "items": len(out_items),
               "sensors_present": sensors_present, "inputs": meta,
               "median_fused_over_current": round(ratios[len(ratios) // 2], 3) if ratios else None,
               "current_inside_fused80": round(inside / len(ratios), 3) if ratios else None,
               "labels_current": _count(i["current"]["label"] for i in out_items if i["current"]),
               "labels_fused": _count(i["fused"]["label"] for i in out_items),
               "labels_fused_ranking": _count(i["fused"]["label_ranking"] for i in out_items),
               "house": res["house"],
               "honesty": ("only the listing-inference sensor is present: no TSM figures, no own sale mail, no shared "
                           "sales; the fused number is the inference with its unknown over-count in the range")
               if sensors_present in (["inference"], ["certain", "inference"]) else None}
    return {"summary": summary, "items": out_items}


def _count(xs) -> dict:
    out: dict = {}
    for x in xs:
        out[x] = out.get(x, 0) + 1
    return out

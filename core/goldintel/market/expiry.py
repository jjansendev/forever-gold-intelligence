"""Expected deposit cost: what the AH deposit really costs you, given that unsold auctions expire.

The deposit is refunded when an auction sells and lost when it expires, so a posting that sells first
time costs nothing, and one that needs relisting costs a deposit per expiry. Here:

    expected deposit cost = deposit x expected expiries before a sale

  deposit     learned in game for this item and house (market/deposits.py: what you were charged, or
              the client's quote; for the duration code your posting rules use), else the deposit on your sale mail for it there (the duration
              isn't recorded there). Neither: an ESTIMATE from the community-reported formula, only when that
              formula has been checked against enough of your own learned deposits for that kind of house
              and your client confirmed the item's vendor price (market/deposit_estimate.py; source
              "estimated", labelled with how many of your deposits it was fitted to). Otherwise no cost is
              computed and the row keeps its "deposit excluded" caveat (nothing is guessed).
  p           the chance a unit sells within one listing (of the hours that duration code means:
              market/durations.py, assumed until the client confirms them):
                measured: your own auctions of this item at this house (market/calibration.py outcomes,
                  last OUTCOME_DAYS days): sold / (sold + expired), once MIN_OUTCOMES auctions with a sale
                  or expiry are behind it (cancelled ones say nothing about selling);
                formula otherwise (a Poisson queue): buyers reach your price at
                  lambda = share x max(0, V x T - C)
                  V = estimated units sold a day at that house (low end of the 80% range, demand.sizing),
                  T = listing length in days, C = units listed cheaper than you, share = your share of
                  sales (demand.share: measured, else assumed from the competing listings, 25% at most);
                  your sales X ~ Poisson(lambda), and
                  p = E[min(Q, X)] / Q for the Q units you list. Unknown demand: not estimated, unless
                external (opt-in, sources/external_sales.py, demand.external on): TSM's REGION sale rate (the share
                  of TSM users' auctions of the item that sold, across the region) is p, labelled "external_region".
                  It is also attached beside a formula p (`p_external`) without changing it. Never used once your
                  own auctions measure p.
  expiries    each unit sells on a given listing with chance p, and you stop relisting after R expiries in
              a row (posting rules' max_expires, default 3): E = sum_{k=1..R} (1-p)^k  (= (1-p)/p when
              R is unlimited, and never more than R).

Everything is an estimate and says what it rests on (`basis`).
"""
from __future__ import annotations

import math
from statistics import median
import logging
log = logging.getLogger("goldintel.market.expiry")

MIN_OUTCOMES = 10            # your auctions of the item at the house with a sale or expiry before p is measured
OUTCOME_DAYS = 30
DEFAULT_MAX_EXPIRES = 3
UNLIMITED_RELISTS = 100      # max_expires 0 ("never stop"): counted up to this many

FORMULA = ("p = E[min(Q, X)]/Q with X ~ Poisson(share x max(0, V x T - C)): V = estimated sales/day (low end), "
           "T = listing days, C = units listed cheaper, Q = units you list; expected expiries = "
           "sum over k=1..R of (1-p)^k (R = stop after this many expiries, posting rules)")


def expected_sold_fraction(lam: float, q: int) -> float:
    """E[min(q, X)] / q for X ~ Poisson(lam)."""
    if q <= 0:
        return 0.0
    if lam <= 0:
        return 0.0
    if lam > 50 * q + 200:            # far more buyers than units
        return 1.0
    # E[min(q, X)] = sum_{k=0}^{q-1} P(X > k)
    log_l = math.log(lam)
    cdf, tot = 0.0, 0.0
    for k in range(q):
        cdf += math.exp(k * log_l - lam - math.lgamma(k + 1))
        tail = max(0.0, 1.0 - cdf)
        tot += tail
        if tail < 1e-12:
            break
    return min(1.0, tot / q)


def expected_expiries(p: float, cap: int) -> float:
    """Expected expiries before a sale, stopping after `cap` expiries in a row."""
    p = min(1.0, max(0.0, p))
    if p >= 1.0:
        return 0.0
    if p <= 0.0:
        return float(cap)
    f = 1 - p
    return f * (1 - f ** cap) / p


def days_to_sell(units: float, cheaper: float, v: float | None, share: float,
                 undercut_per_day: float | None = None) -> float | None:
    """Days until `units` of yours sell when `cheaper` units listed below your price go first (GI-046).
    Consistent with the queue model above: the whole market (v a day) clears the cheaper stock, then you
    win `share` of the buyers: cheaper/v + units/(v x share). None when demand is unknown or zero.
    undercut_per_day (GF-04, market/selling.undercut_pressure): units a day newly posted below the cheapest
    price; they are served first, so v - u is left (u capped at selling.MAX_UNDERCUT_SHARE of v). None = not
    measured: the fixed-queue figure, unchanged. Never shorter than without it."""
    if not v or v <= 0 or share <= 0:
        return None
    if undercut_per_day:
        from .selling import MAX_UNDERCUT_SHARE
        v = v - min(max(0.0, undercut_per_day), MAX_UNDERCUT_SHARE * v)
    return max(0.0, cheaper) / v + max(0.0, units) / (v * share)


def days_to_sell_detail(units: float, cheaper: float, v: float | None, share: float,
                        undercut: dict | None = None) -> dict:
    """days_to_sell with what it rests on: {"days" (None: demand unknown or zero), "days_fixed_queue",
    "days_basis": "fixed_queue" | "undercut_adjusted" | None, "undercut_per_day", "caveats": [{"code", "text"}]}.
    `undercut`: market/selling.undercut_pressure(...); None or not derivable -> the fixed-queue days plus the
    caveat `undercut_unmodelled` (with the data that would be needed). No sales -> days None, caveat `no_sales`."""
    from .selling import undercut_rate
    fixed = days_to_sell(units, cheaper, v, share)
    if fixed is None:
        return {"days": None, "days_fixed_queue": None, "days_basis": None, "undercut_per_day": None,
                "caveats": [{"code": "no_sales", "text": "no sales rate (demand unknown or none seen): days to sell "
                                                         "not estimated"}]}
    uc = undercut_rate(v, undercut)
    days = days_to_sell(units, cheaper, v, share, uc["undercut_per_day"])
    return {"days": max(days or fixed, fixed), "days_fixed_queue": fixed, "days_basis": uc["days_basis"],
            "undercut_per_day": uc["undercut_per_day"], "caveats": uc["caveats"],
            **({"undercut": uc["undercut"]} if uc["days_basis"] == "undercut_adjusted" else {})}


def max_units_within(horizon_days: float, v: float | None, share: float, ahead_fixed: float, pool: int) -> int:
    """The most of `pool` cheap units you can buy and still sell within the horizon, when the units of the
    pool you leave stay listed below your price (ahead of you), as do `ahead_fixed` others:
    days(n) = (ahead_fixed + pool - n)/v + n/(v x share) <= horizon. 0 when nothing fits."""
    if not v or v <= 0 or share <= 0 or pool <= 0 or horizon_days <= 0:
        return 0
    share = min(1.0, share)
    room = v * horizon_days - max(0.0, ahead_fixed) - pool       # buyers left after all the cheaper stock
    if room < 0:
        return 0
    if share >= 1.0:
        return pool
    n = math.floor(room * share / (1.0 - share) + 1e-9)
    return max(0, min(pool, n))


def sold_share_relists(p: float, relists: float) -> float:
    """Share of units that sell within `relists` listings when each listing sells a unit with chance p:
    1 - (1-p)^relists (the never-sold share is (1-p)^relists)."""
    p = min(1.0, max(0.0, p))
    if relists <= 0:
        return 0.0
    return 1.0 - (1.0 - p) ** relists


def expected_value(net_revenue: float, units: int, sold: float, salvage_unit: float = 0.0) -> dict:
    """Expected revenue when only a share `sold` (0..1) of `units` sells for `net_revenue` (all units, after
    the cut) and the rest is sold to a vendor for `salvage_unit` each. GI-013."""
    sold = min(1.0, max(0.0, sold))
    units = max(0, int(units or 0))
    unsold = units * (1.0 - sold)
    salvage = max(0.0, salvage_unit or 0.0) * unsold
    exp_rev = net_revenue * sold + salvage
    return {"sold_share": round(sold, 4), "unsold_units": round(unsold, 2), "salvage": round(salvage),
            "expected_revenue": round(exp_rev), "revenue_if_all_sell": round(net_revenue),
            "lost": round(net_revenue - exp_rev)}


def _share_words(sh: float, demand: dict | None) -> str:
    """"25%" as before; "2% (assumed from 480 competing listings)" when the share is the competition-aware
    assumption (demand.assumed_share), so the basis says what the share rests on."""
    b = (demand or {}).get("share_basis") or {}
    if b.get("source") == "listings":
        return f"{sh:.1%} ({b.get('label')})" if sh < 0.1 else f"{sh:.0%} ({b.get('label')})"
    return f"{sh:.0%}"


class DepositRisk:
    """One per request: caches learned deposits, mail deposits, outcomes and posting rules."""

    def __init__(self, repo, now: int, fee_model=None) -> None:
        self.repo, self.now = repo, now
        self.fee_model = fee_model
        self._learn: dict = {}
        self._mail: dict = {}
        self._outcomes: dict = {}
        self._rules = None
        self._vendor: dict = {}
        self._dtab: dict | None = None
        self._fit: dict | None = None
        self._ext: dict = {}

    def external_sale_rate(self, market_id: str | None, item_id: int) -> dict | None:
        """TSM's REGION sale rate for the item (sources/external_sales.region_sale_rate), only while a source and
        demand.external are on; None otherwise (nothing changes)."""
        if not market_id:
            return None
        k = (market_id, item_id)
        if k not in self._ext:
            try:
                from ..sources import external_read as xs
                self._ext[k] = (xs.region_sale_rate(self.repo, market_id, str(item_id), self.now)
                                if xs.config(self.repo)["demand"] else None)
            except Exception as exc:  # noqa: BLE001 - evidence must never break a page: none
                log.debug("expiry: external sale rate unreadable: %s", exc)
                self._ext[k] = None
        return self._ext[k]

    def durations(self) -> dict:
        """The duration table (codes <-> hours, with its source), once per request."""
        if self._dtab is None:
            from . import durations
            self._dtab = durations.table(self.repo)
        return self._dtab

    def duration_code(self, item_id: int) -> int:
        """The duration code the posting rules post this item with."""
        from . import durations
        self.max_expires(item_id)                  # loads the rules
        return durations.code_for_item(self._rules or None, item_id)

    # ── inputs ──────────────────────────────────────────────────────────────
    def max_expires(self, item_id: int) -> tuple[int, str]:
        if self._rules is None:
            try:
                from .. import posting
                self._rules = posting.load(self.repo)
            except Exception:  # noqa: BLE001 - no rules saved: the default
                self._rules = False
            self._saved = bool(self._rules) and self.repo.get_setting("post.rules") is not None
        if not self._rules:
            return DEFAULT_MAX_EXPIRES, f"stop after {DEFAULT_MAX_EXPIRES} expiries (posting default)"
        r = dict(self._rules["default"])
        r.update(self._rules["items"].get(str(item_id), {}))
        n = int(r.get("max_expires") or 0)
        whose = "your posting rules" if self._saved else "posting default"
        if n <= 0:
            return UNLIMITED_RELISTS, f"{whose}: never stop relisting (counted up to {UNLIMITED_RELISTS})"
        return n, f"stop after {n} expiries ({whose})"

    def _mail_deposits(self, market_id: str) -> dict[int, float]:
        if market_id not in self._mail:
            per: dict[int, list[float]] = {}
            try:
                for r in self.repo.query("SELECT item_id, quantity, deposit FROM auction_mail WHERE kind='sale' AND deposit>0 "
                                         "AND quantity>0 AND item_id IS NOT NULL AND market_id=?", (market_id,)):
                    per.setdefault(r["item_id"], []).append(r["deposit"] / r["quantity"])
            except Exception as exc:  # noqa: BLE001 - no mail table
                log.warning("expiry: auction mail deposits unreadable: %s", exc)
            self._mail[market_id] = {k: median(v) for k, v in per.items()}
        return self._mail[market_id]

    def deposit(self, market_id: str, item_id: int, quantity: int, duration: int | None = None) -> tuple[int | None, dict]:
        """(deposit for posting `quantity` with duration code `duration` (default: the posting rules'),
        {"source", "label"}); None when nothing is known."""
        code = self.duration_code(item_id) if duration is None else duration
        from .deposits import deposit_for, learned
        if quantity <= 0:
            return None, {"source": None, "label": "nothing to list"}
        if market_id not in self._learn:
            self._learn[market_id] = learned(self.repo, market_id)
        learn = self._learn[market_id]
        d = deposit_for(learn, item_id, quantity, code) if learn else None
        if d is not None:
            obs = learn[item_id][code]
            how = {"paid": "charged in game", "post": "quoted when you posted",
                   "quote": "quoted by the game at the AH"}.get(obs["source"], obs["source"])
            scaled = "" if obs["quantity"] == quantity else f", scaled from a stack of {obs['quantity']}"
            return d, {"source": "learned", "kind": obs["source"], "label": f"learned: {how}{scaled}"}
        per = self._mail_deposits(market_id).get(item_id)
        if per:
            return math.ceil(per * quantity), {"source": "mail", "label": "from your sale mail here (median per unit; "
                                                                           "listing length not recorded)"}
        # last: the reported formula, only where it fits your own learned deposits (deposit_estimate.py)
        est = self._estimated(market_id, item_id, quantity, code)
        if est is not None:
            return est
        # no configured formula (GB-144, decision 7): the learned/observed deposit is the source
        return None, {"source": None, "label": "deposit not known for this item here (no learned deposit, "
                                                "no sale mail)"}

    def deposit_fit(self) -> dict:
        """The reported deposit formula checked against your learned deposits (deposit_estimate.fit), once per
        request. Reads nothing more than the learned deposits when there are none."""
        if self._fit is None:
            try:
                from . import deposit_estimate
                tab = self.durations()
                self._fit = deposit_estimate.fit(self.repo, tab["hours"], tab["source"])
            except Exception as exc:  # noqa: BLE001 - an estimate must never break a page: no estimate
                log.warning("expiry: deposit formula fit failed: %s", exc)
                self._fit = {}
        return self._fit

    def _estimated(self, market_id: str, item_id: int, quantity: int, code: int) -> tuple[int, dict] | None:
        """(deposit, info) from the fitted formula, or None (no fit for this kind of house, vendor price not
        confirmed by your client, listing length not checked): then nothing changes."""
        fit = self.deposit_fit()
        if not fit or not any(v.get("verdict") == "fits" for v in (fit.get("houses") or {}).values()):
            return None
        try:
            from . import deposit_estimate
            e = deposit_estimate.estimate(self.repo, market_id, item_id, quantity, self.durations()["hours"][code],
                                          fit=fit)
        except Exception as exc:  # noqa: BLE001
            log.warning("expiry: deposit estimate failed: %s", exc)
            return None
        if e.get("deposit") is None:
            return None
        return e["deposit"], {"source": "estimated", "kind": "formula", "label": e["label"], "fit": e["fit"]}

    def outcomes(self, market_id: str) -> dict[int, tuple[int, int]]:
        if market_id not in self._outcomes:
            out: dict[int, tuple[int, int]] = {}
            try:
                for r in self.repo.query(
                        "SELECT item_id, SUM(CASE WHEN outcome='sold' THEN 1 ELSE 0 END) s, "
                        "SUM(CASE WHEN outcome='expired' THEN 1 ELSE 0 END) e FROM own_auction_track "
                        "WHERE market_id=? AND outcome IN ('sold','expired') AND outcome_at>=? GROUP BY item_id",
                        (market_id, self.now - OUTCOME_DAYS * 86_400_000)):
                    out[r["item_id"]] = (r["s"] or 0, r["e"] or 0)
            except Exception as exc:  # noqa: BLE001 - no calibration table yet
                log.warning("expiry: own auction outcomes unreadable: %s", exc)
            self._outcomes[market_id] = out
        return self._outcomes[market_id]

    def p_sell(self, market_id: str, item_id: int, units: int, demand: dict | None, cheaper: int = 0,
               duration: int | None = None) -> dict:
        """{"p", "source": "your auctions"|"formula"|None, "basis"}."""
        s, e = self.outcomes(market_id).get(item_id, (0, 0))
        if s + e >= MIN_OUTCOMES:
            return {"p": round(s / (s + e), 4), "source": "your auctions", "n": s + e,
                    "basis": f"{s} of your {s + e} auctions of it here sold, {e} expired (last {OUTCOME_DAYS} days; "
                             f"measured from {MIN_OUTCOMES})"}
        from .demand import share, sizing
        v = sizing(demand)
        ext = self.external_sale_rate(market_id, item_id)
        if v is None and ext is not None:
            sr = ext["sale_rate"]
            return {"p": round(sr, 4), "source": "external_region", "n": s + e, "external": ext,
                    "basis": (f"external: {sr:.0%} of TSM users' auctions of it sell, across the region "
                              f"({ext['source_label']}; region, not this house, not your price; demand unknown here)"
                              + (f" ({s + e} of your auctions with an outcome; {MIN_OUTCOMES} needed to use them)"
                                 if s + e else ""))}
        if v is None:
            return {"p": None, "source": None, "n": s + e,
                    "basis": "demand unknown: chance of selling not estimated"
                             + (f" ({s + e} of your auctions with an outcome; {MIN_OUTCOMES} needed to measure it)" if s + e else "")}
        sh = share(demand)
        code = self.duration_code(item_id) if duration is None else duration
        tab = self.durations()
        duration_h = tab["hours"][code]
        t = duration_h / 24
        lam = sh * max(0.0, v * t - max(0, cheaper))
        p = expected_sold_fraction(lam, max(1, int(math.ceil(units))))
        return {"p": round(p, 4), "source": "formula", "n": s + e, "lambda": round(lam, 3),
                **({"p_external": ext} if ext is not None else {}),
                "basis": (f"formula: ~{v:g} sold/day (low end) x {t:.3g} day listing "
                          f"({duration_h} h, {tab['source']}), {max(0, cheaper)} listed cheaper, "
                          f"your share {_share_words(sh, demand)} -> ~{lam:.2g} buyers for your {units} -> p {p:.0%}"
                          + (f" ({s + e} of your auctions with an outcome; {MIN_OUTCOMES} needed to use them)" if s + e else ""))}

    def vendor_sell(self, item_id: int) -> int:
        """What a vendor pays for one (0 when unknown): the salvage value of a unit that never sells."""
        if item_id not in self._vendor:
            try:
                info = self.repo.items([item_id]).get(item_id) or {}
            except Exception:  # noqa: BLE001 - no item table
                info = {}
            self._vendor[item_id] = info.get("vendor_sell")
        v = self._vendor[item_id]
        return int(v) if isinstance(v, (int, float)) and v > 0 else 0

    def sell_through(self, market_id: str | None, item_id: int, units: int, demand: dict | None, cheaper: int = 0,
                     horizon_days: float | None = None, duration: int | None = None) -> dict:
        """Expected share of `units` that sells before you stop relisting (GI-013).
        {"fraction" (None = unknown), "source", "basis", "horizon_days"}.
          measured p per listing (your auctions): 1 - (1-p)^L over L listings;
          formula: E[min(Q, X)]/Q, X ~ Poisson(share x max(0, V x H - C)) over the whole horizon H
            (V: the middle estimate of sales a day: this is an expectation).
        L and H: the posting rules' stop (R expiries) x the listing length, or the days the row was sized
        to sell in (horizon_days) when longer: a stack that keeps selling is relisted (the stop counts
        expiries in a row)."""
        units = int(math.ceil(units or 0))
        if not market_id or units <= 0:
            return {"fraction": None, "source": None, "basis": "nothing to sell", "horizon_days": None}
        code = self.duration_code(item_id) if duration is None else duration
        tab = self.durations()
        t = tab["hours"][code] / 24
        cap, cap_note = self.max_expires(item_id)
        h = max(cap * t, horizon_days or 0)
        listings = h / t
        s_, e_ = self.outcomes(market_id).get(item_id, (0, 0))
        if s_ + e_ >= MIN_OUTCOMES:
            p = s_ / (s_ + e_)
            f = sold_share_relists(p, listings)
            return {"fraction": round(f, 4), "source": "your auctions", "horizon_days": round(h, 3),
                    "basis": (f"{s_} of your {s_ + e_} auctions of it here sold (p {p:.0%} a listing): "
                              f"1-(1-p)^{listings:.3g} = {f:.0%} of units sell over {listings:.3g} listing(s) of "
                              f"{tab['hours'][code]} h ({tab['source']}); {cap_note}")}
        from .demand import share, sizing
        # an expectation, so the middle estimate of demand (quantities are sized on the low end elsewhere)
        v = (demand or {}).get("units_per_day")
        if v is None:
            v = sizing(demand)
        if v is None:
            ext = self.external_sale_rate(market_id, item_id)
            if ext is not None:
                sr = ext["sale_rate"]
                f = sold_share_relists(sr, listings)
                return {"fraction": round(f, 4), "source": "external_region", "horizon_days": round(h, 3),
                        "external": ext,
                        "basis": (f"external: {sr:.0%} of TSM users' auctions of it sell across the region "
                                  f"({ext['source_label']}; region, not this house or your price): 1-(1-p)^{listings:.3g}"
                                  f" = {f:.0%} of units sell over {listings:.3g} listing(s) of {tab['hours'][code]} h "
                                  f"({tab['source']}); {cap_note}; demand here unknown")}
        if v is None:
            return {"fraction": None, "source": None, "horizon_days": round(h, 3),
                    "basis": "demand unknown: sell-through not estimated (profit assumes every unit sells: theoretical)"}
        sh = share(demand)
        lam = sh * max(0.0, v * h - max(0, cheaper))
        f = expected_sold_fraction(lam, units)
        return {"fraction": round(f, 4), "source": "formula", "horizon_days": round(h, 3), "lambda": round(lam, 3),
                "basis": (f"~{v:g} sold/day (middle estimate) x {h:.3g} days ({cap_note}, {tab['hours'][code]} h listings "
                          f"{tab['source']}" + (f"; sized on {horizon_days:g} days" if horizon_days else "")
                          + f"), {max(0, cheaper)} listed cheaper first, your share {_share_words(sh, demand)} -> ~{lam:.3g} buyers "
                          f"for your {units}: {f:.0%} expected to sell")}

    # ── the estimate ────────────────────────────────────────────────────────
    def assess(self, market_id: str | None, item_id: int, units: int, demand: dict | None, cheaper: int = 0,
               duration: int | None = None) -> dict:
        """{"cost" (copper, 0 when unknown), "known", "deposit", "deposit_source", "p", "p_source",
        "expiries", "basis"}."""
        units = int(math.ceil(units or 0))
        if not market_id or units <= 0:
            return {"cost": 0, "known": False, "deposit": None, "deposit_source": None, "p": None, "p_source": None,
                    "expiries": None, "basis": "nothing to list", "estimate": True}
        code = self.duration_code(item_id) if duration is None else duration
        tab = self.durations()
        dep, dinfo = self.deposit(market_id, item_id, units, code)
        ps = self.p_sell(market_id, item_id, units, demand, cheaper, code)
        cap, cap_note = self.max_expires(item_id)
        out = {"duration": {"code": code, "hours": tab["hours"][code], "source": tab["source"], "label": tab["label"]},
               "deposit": dep, "deposit_source": dinfo["source"], "deposit_basis": dinfo["label"],
               **({"deposit_estimated": True, "deposit_fit": dinfo.get("fit")} if dinfo["source"] == "estimated" else {}),
               "p": ps["p"], "p_source": ps["source"], "p_basis": ps["basis"], "max_expires": cap,
               **({"p_external": ps["p_external"]} if ps.get("p_external") else {}),
               "units": units, "cheaper": max(0, cheaper), "estimate": True, "formula": FORMULA}
        if dep is None or ps["p"] is None:
            why = dinfo["label"] if dep is None else ps["basis"]
            out.update({"cost": 0, "known": False, "expiries": None,
                        "basis": f"expected deposit cost not estimated: {why}"})
            return out
        from ..money import format_copper as g
        ex = expected_expiries(ps["p"], cap)
        cost = round(dep * ex)
        out.update({"cost": cost, "known": True, "expiries": round(ex, 3),
                    "basis": (f"deposit {g(dep)} ({dinfo['label']}) x {ex:.2f} expected expiries before a sale "
                              f"(p sell per listing {ps['p']:.0%}, {ps['basis']}; {cap_note}) = {g(cost)}")})
        return out


def cheaper_units(listings, price: float, exclude_units: int = 0) -> int:
    """Units listed below `price`, less `exclude_units` of the cheapest (the ones you buy yourself)."""
    n = sum(l.quantity for l in listings if l.unit and l.unit < price)
    return max(0, n - max(0, exclude_units))


def apply(row: dict, est: dict, *, profit_key: str, cost_key: str | None = None, roi_key: str | None = "roi",
          explanation_key: str | None = "explanation", assumptions_key: str | None = "assumptions",
          sell: dict | None = None, net_revenue: float | None = None, units: int | None = None,
          salvage_unit: float = 0.0) -> dict:
    """Subtract an `assess` result from a row's expected profit and say so. Adds `deposit_risk` and
    `<profit_key>_before_deposit`; recomputes ROI from `cost_key`; swaps the "deposit excluded"
    caveat for the basis. Unknown estimates change nothing but are attached (with why).

    With `sell` (DepositRisk.sell_through) and `net_revenue` (after the cut, for all `units`): the profit
    becomes an expectation (GI-013): only the expected share of units sells; the rest is valued at the
    vendor price (`salvage_unit`). Adds `sell_through` and `<profit_key>_if_all_sell`. When the share is
    unknown the row is marked `theoretical` and says so."""
    row["deposit_risk"] = est
    if row.get(profit_key) is None:
        return row
    if sell is not None and net_revenue is not None:
        f = sell.get("fraction")
        if f is None:
            row["theoretical"] = True
            row["sell_through"] = {"sold_share": None, "basis": sell.get("basis")}
            if assumptions_key and isinstance(row.get(assumptions_key), list):
                line = "theoretical: " + (sell.get("basis") or "sell-through unknown; assumes every unit sells")
                if line not in row[assumptions_key]:
                    row[assumptions_key].append(line)
        else:
            ev = expected_value(net_revenue, units or 0, f, salvage_unit)
            ev.update({"source": sell.get("source"), "basis": sell.get("basis"),
                       "horizon_days": sell.get("horizon_days"), "salvage_unit": round(salvage_unit or 0)})
            row["sell_through"] = ev
            row[profit_key + "_if_all_sell"] = row[profit_key]
            row[profit_key] = row[profit_key] - ev["lost"]
            if explanation_key and isinstance(row.get(explanation_key), list):
                row[explanation_key].append(
                    f"Expected sell-through {f:.0%} ({sell.get('basis')}): {ev['unsold_units']:g} unit(s) may not sell"
                    + (f", valued at the vendor price ({ev['salvage']}c)" if ev["salvage"] else "")
                    + f"; {ev['lost']}c taken off the profit.")
            if assumptions_key and isinstance(row.get(assumptions_key), list):
                row[assumptions_key] = [a for a in row[assumptions_key] if "assumed 100%" not in a]
                line = "profit is an expectation: only the expected share of units sells (the rest at vendor price)"
                if line not in row[assumptions_key]:
                    row[assumptions_key].append(line)
            if roi_key and cost_key and row.get(cost_key) and not est.get("known"):
                row[roi_key] = round(row[profit_key] / row[cost_key], 4)
    row[profit_key + "_before_deposit"] = row[profit_key]
    if est.get("known"):
        row[profit_key] = row[profit_key] - est["cost"]
        if roi_key and cost_key and row.get(cost_key):
            row[roi_key] = round(row[profit_key] / row[cost_key], 4)
        if explanation_key and isinstance(row.get(explanation_key), list):
            row[explanation_key].append(f"Expected deposit cost: {est['basis']}; taken off the profit.")
    if assumptions_key and isinstance(row.get(assumptions_key), list):
        line = ("deposit counted as an expected cost (lost on each expiry, refunded on the sale): an estimate"
                if est.get("known") else f"deposit excluded: {est['basis']}")
        if est.get("known") and est.get("deposit_source") == "estimated":
            # the deposit itself is not an observation: say so where the row lists its assumptions
            line += f"; the deposit itself is {est.get('deposit_basis')}"
        row[assumptions_key] = [line if (a.startswith("deposit excluded") or "not counted in the profit" in a) else a
                                for a in row[assumptions_key]]
        if line not in row[assumptions_key]:
            row[assumptions_key].append(line)
    return row

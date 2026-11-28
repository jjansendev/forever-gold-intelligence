"""Expected deposit cost: what the AH deposit really costs you, given that unsold auctions expire.

The deposit is refunded when an auction sells and lost when it expires, so a posting that sells first
time costs nothing, and one that needs relisting costs a deposit per expiry. Here:

    expected deposit cost = deposit x expected expiries before a sale

  deposit     learned in game for this item and house (market/deposits.py: what you were charged, or
              the client's quote; for the duration code your posting rules use), else the deposit on your sale mail for it there (the duration
              isn't recorded there), else the configured deposit formula (fees.py, unverified) if one is
              set. None of these: no cost is computed and the row keeps its "deposit excluded" caveat.
  p           the chance a unit sells within one listing (of the hours that duration code means:
              market/durations.py, assumed until the client confirms them):
                measured: your own auctions of this item at this house (market/calibration.py outcomes,
                  last OUTCOME_DAYS days): sold / (sold + expired), once MIN_OUTCOMES auctions with a sale
                  or expiry are behind it (cancelled ones say nothing about selling);
                formula otherwise (a Poisson queue): buyers reach your price at
                  lambda = share x max(0, V x T - C)
                  V = estimated units sold a day at that house (low end of the 80% range, demand.sizing),
                  T = listing length in days, C = units listed cheaper than you, share = your share of
                  sales (demand.share: measured, else 25%); your sales X ~ Poisson(lambda), and
                  p = E[min(Q, X)] / Q for the Q units you list. Unknown demand: not estimated.
  expiries    each unit sells on a given listing with chance p, and you stop relisting after R expiries in
              a row (posting rules' max_expires, default 3): E = sum_{k=1..R} (1-p)^k  (= (1-p)/p when
              R is unlimited, and never more than R).

Everything is an estimate and says what it rests on (`basis`).
"""
from __future__ import annotations

import math
from statistics import median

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
            except Exception:  # noqa: BLE001 - no mail table
                pass
            self._mail[market_id] = {k: median(v) for k, v in per.items()}
        return self._mail[market_id]

    def deposit(self, market_id: str, item_id: int, quantity: int, duration: int | None = None) -> tuple[int | None, dict]:
        """(deposit for posting `quantity` with duration code `duration` (default: the posting rules'),
        {"source", "label"}); None when nothing is known."""
        code = self.duration_code(item_id) if duration is None else duration
        duration_h = self.durations()["hours"][code]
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
        fm = self.fee_model
        if fm is not None and getattr(fm, "deposit_rule", None) is not None:
            from ..fees import deposit as fdeposit
            if item_id not in self._vendor:
                info = self.repo.items([item_id]).get(item_id) or {}
                self._vendor[item_id] = info.get("vendor_sell")
            try:
                d, notes = fdeposit(self._vendor[item_id], quantity, duration_h, fm)
            except ValueError as e:                # the formula has no rate for this listing length
                d, notes = None, [str(e)]
            if d is not None:
                return d, {"source": "formula", "label": "formula: " + "; ".join(notes)}
        return None, {"source": None, "label": "deposit not known for this item here (no learned deposit, "
                                                "no sale mail, no formula)"}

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
            except Exception:  # noqa: BLE001 - no calibration table yet
                pass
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
                "basis": (f"formula: ~{v:g} sold/day (low end) x {t:.3g} day listing "
                          f"({duration_h} h, {tab['source']}), {max(0, cheaper)} listed cheaper, "
                          f"your share {sh:.0%} -> ~{lam:.2g} buyers for your {units} -> p {p:.0%}"
                          + (f" ({s + e} of your auctions with an outcome; {MIN_OUTCOMES} needed to use them)" if s + e else ""))}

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
               "p": ps["p"], "p_source": ps["source"], "p_basis": ps["basis"], "max_expires": cap,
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
          explanation_key: str | None = "explanation", assumptions_key: str | None = "assumptions") -> dict:
    """Subtract an `assess` result from a row's expected profit and say so. Adds `deposit_risk` and
    `<profit_key>_before_deposit`; recomputes ROI from `cost_key`; swaps the "deposit excluded"
    caveat for the basis. Unknown estimates change nothing but are attached (with why)."""
    row["deposit_risk"] = est
    if row.get(profit_key) is None:
        return row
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
        row[assumptions_key] = [line if (a.startswith("deposit excluded") or "not counted in the profit" in a) else a
                                for a in row[assumptions_key]]
        if line not in row[assumptions_key]:
            row[assumptions_key].append(line)
    return row

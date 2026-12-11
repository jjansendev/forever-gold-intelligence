"""Services: market signals (shortage, supply flow, dips) and demand calibration (split out of services.py, GI-057). Part of the Services facade."""
from __future__ import annotations


from ..fees import cut_rate
from ..market.analysis import analyse_item
from ..market.quote import TrustModel

from ._common import ServicesPart, shared


class SignalsMixin(ServicesPart):
    # ── market signals: shortage, supply flow, dips, borrowed strength (market/watch.py, flow.py, shrinkage.py)
    SIGNAL_TRUST_ROWS = 500        # rows of a signal list that get per-row trust fields (a dashboard table shows 500)

    def _signal_trust(self, market_id: str, rows: list[dict], rough=lambda x: False) -> None:
        """Trust fields on Intel signal rows (P3-03): the item's price quote (conf, age, basis, flags) and
        `estimate` (a signal is a projection), `rough` where the signal's own data is rough. Rows past
        SIGNAL_TRUST_ROWS get `estimate` alone (the UI then says "Unrated")."""
        now = self.clock()
        tm = TrustModel(self.repo, self.h, market_id, now)
        with self._trust_scope(market_id, rows, now):
            for i, x in enumerate(rows):
                if i < self.SIGNAL_TRUST_ROWS:
                    t = tm.sell_price(x["item_key"]).fields()
                    t["flags"] = t["flags"] + ["estimate"] + (["rough"] if rough(x) else [])
                    x.update(t)
                else:
                    x.update(conf=None, age=None, basis=None, flags=list(x.get("flags") or []) + ["estimate"])

    def _trust_scope(self, market_id: str, rows: list[dict], now: int):
        """A prefetch scope (market/prefetch.py) over the rows that get trust fields: their item analyses read in a
        few bulk statements instead of ~9 per item (perf, 2026-12: /api/signals/flow ran ~900 statements on a
        120-item house). The same answers: the scope serves the rows the per-item queries would read."""
        from ..market.prefetch import scope
        keys = list(dict.fromkeys(str(x["item_key"]) for x in rows[:self.SIGNAL_TRUST_ROWS]))
        return scope(self.repo, market_id, keys, now)

    @shared                                   # GB-050: 1.5 s warm, it wasn't kept
    def signals_shortage(self, market_id: str) -> dict:
        from ..market.watch import shortage
        out = shortage(self.repo, self.h, market_id, self.clock())
        nm = self.names({x["item_key"] for x in out["items"]})
        for x in out["items"]:
            x["name"] = nm.get(x["item_key"])
        self._signal_trust(market_id, out["items"], lambda x: x.get("demand_trust") in ("rough", "poor"))
        return out

    @shared                                   # perf (2026-12): 1.6 s warm on a real house, it wasn't kept
    def signals_flow(self, market_id: str, flag: str | None = None, days: int = 3) -> dict:
        from ..market.flow import summary
        out = summary(self.repo, market_id, self.clock(), days=days, flag=flag)
        nm = self.names({x["item_key"] for x in out["items"]})
        for x in out["items"]:
            x["name"] = nm.get(x["item_key"])
            x["flow_flags"] = list(x.get("flags") or [])       # dump / supply building / draining
        now = self.clock()
        tm = TrustModel(self.repo, self.h, market_id, now)
        with self._trust_scope(market_id, out["items"], now):
            for i, x in enumerate(out["items"]):                # `flags` stays the flow flags (the UI reads both)
                if i < self.SIGNAL_TRUST_ROWS:
                    q = tm.sell_price(x["item_key"])
                    x.update(quote=q.to_dict(), conf=q.confidence, age=q.age_s, basis=q.basis,
                             trust_flags=list(q.flags) + ["estimate"] + (["rough"] if (x.get("pairs") or 0) < 3 else []))
                else:
                    x.update(conf=None, age=None, basis=None, trust_flags=["estimate"])
        return out

    @shared                                   # perf (2026-12): the page and the advisor share it
    def signals_dips(self, market_id: str, include_declining: bool = False) -> dict:
        from ..market.watch import dips
        cut = cut_rate(self.house_type(market_id))
        out = dips(self.repo, self.h, market_id, self.clock(), cut=cut, include_declining=include_declining)
        breaks = out.get("breaks") or []
        nm = self.names({x["item_key"] for x in out["items"] + out["declining"] + breaks})
        for x in out["items"] + out["declining"] + breaks:
            x["name"] = nm.get(x["item_key"])
        self._signal_trust(market_id, out["items"] + out["declining"], lambda x: bool(out.get("rough")))
        # structural breaks (market/watch.structural_break): listed apart, never among the dips to buy
        self._signal_trust(market_id, breaks, lambda x: bool(out.get("rough")))
        return out

    @shared
    def signals_demand_jumps(self, market_id: str) -> dict:
        """Items whose estimated sales rate doubled (last 3 days vs the 10 before), with whether the price
        has moved yet (market/watch.demand_jumps). Estimates: the sales estimate includes some cancellations."""
        from ..market.watch import demand_jumps
        out = demand_jumps(self.repo, self.h, market_id, self.clock())
        nm = self.names({x["item_key"] for x in out["items"]})
        for x in out["items"]:
            x["name"] = nm.get(x["item_key"])
        self._signal_trust(market_id, out["items"], lambda x: x.get("demand_trust") in ("rough", "poor", None))
        return out

    @shared
    def signals_gaps(self, market_id: str, min_profit: int = 0) -> dict:
        """Price-gap layers on commodities (market/gaps.py): persistent ones and "new, unconfirmed" ones.
        SPECULATIVE estimates. Trust = the item's BUY quote (the layer is bought from today's listings)."""
        from ..market.gaps import layers
        out = layers(self.repo, self.h, market_id, self.clock(), cut=cut_rate(self.house_type(market_id)),
                     min_profit=max(0, int(min_profit or 0)))
        rows = out["items"] + out["unconfirmed"]
        nm = self.names({x["item_key"] for x in rows})
        now = self.clock()
        tm = TrustModel(self.repo, self.h, market_id, now)
        with self._trust_scope(market_id, rows, now):
            self._gap_trust(tm, rows, nm)
        return out

    def _gap_trust(self, tm, rows: list[dict], nm: dict) -> None:
        for i, x in enumerate(rows):
            x["name"] = nm.get(x["item_key"])
            extra = ["estimate", "speculative"] + ([] if x["persistent"] else ["provisional"])
            if i < self.SIGNAL_TRUST_ROWS:
                t = tm.buy_price(x["item_key"]).fields()
                t["flags"] = t["flags"] + [f for f in extra if f not in t["flags"]]
                if x.get("demand_trust") in ("rough", "poor", None):
                    t["flags"].append("rough")
                x.update(t)
            else:
                x.update(conf=None, age=None, basis=None, flags=extra)

    def item_signals(self, market_id: str, item_key: str) -> dict:
        """Item page: supply in/out, borrowed-strength price and demand, and what selling more costs."""
        from ..market.flow import item_flow
        from ..market.impact import calibrate, line
        from ..market.shrinkage import Shrinker
        now = self.clock()
        a = analyse_item(self.repo, self.h, market_id, item_key, now)
        sh = Shrinker(self.repo, market_id, now)
        own_d = a.demand if a.demand.get("method") == "lifecycle_v2" else None
        demand = sh.demand(item_key, own=own_d, own_given=True)
        price = sh.price(item_key, own_value=a.market_value if a.live else None)
        model = calibrate(self.repo, market_id, now)
        v = (own_d or {}).get("units_per_day") or demand.get("units_per_day")
        value = price.get("value") or a.market_value
        cut = cut_rate(self.house_type(market_id))
        sizes = []
        if v and value:
            for q in sorted({1, max(1, round(v * 0.25)), max(1, round(v)), max(1, round(v * 4))}):
                ln = line(value * (1 - cut), q, model, v, 1)
                sizes.append({"units": q, "discount": ln["pct"], "cost": ln["cost"],
                              "net_each": round(value * (1 - cut) * (1 - (ln["pct"] or 0)))})
        # structural break (market/watch.py): the price halved while 3x the usual units are listed. Shown with
        # the price so a reader doesn't take it for a dip; None when it isn't one or the history is too short
        from ..market.watch import item_break
        price = {**price, "structural_break": item_break(self.repo, market_id, item_key, now,
                                                         price_now=a.market_value if a.live else None,
                                                         units_now=a.units if a.live else None)}
        # a slow, steady decline (market/watch.slow_decline) and the demand estimate in one plain sentence
        # (market/demand.explain): nested, so the top-level keys stay as they were. Neither may fail the page.
        try:
            from ..market import demand as _dm
            from ..market.watch import item_slow_decline
            price = {**price, "slow_decline": item_slow_decline(self.repo, market_id, item_key, now)}
            demand = {**demand, "explain": _dm.explain(a.demand) if a.demand else None,
                      "caveats": (a.demand or {}).get("caveats") or []}
            kind = _dm.external_kind(a.demand)
            if kind:     # TSM's figures shaped the estimate: the marker, what it did, and the credit to show
                ad = a.demand or {}
                demand = {**demand, **_dm.external_keys(ad),
                          **{k: ad[k] for k in ("external_use", "before_external", "external_check",
                                                "external_house_check", "external_zero", "own_floor") if ad.get(k)},
                          "external": {"figures": (ad.get("external") or {}).get("figures") or [],
                                       "credits": _dm.external_credits([kind] + (
                                           ["flag"] if (ad.get("external_check") or {}).get("flag") else []))}}
        except Exception as e:  # noqa: BLE001 - extra context only
            import logging
            logging.getLogger(__name__).debug("item signals: slow decline / explain skipped (%s)", e)
        return {"flow": item_flow(self.repo, market_id, item_key, now), "price": price, "demand": demand,
                "impact": {"model": model, "per_day": v, "value": value, "sizes": sizes,
                           "basis": model["basis"] + ("; selling over 1 day into the estimated sales" if sizes else
                                                      "; no sales estimate here or elsewhere: impact not estimated")}}

    # ── demand calibration (market/calibration.py) and own-house sync (sources/own_sync.py) ────────
    def calibration(self) -> dict:
        from ..market.calibration import summary
        return summary(self.repo, self.clock())

    def refresh_calibration(self) -> dict:
        from ..market.calibration import refresh
        return refresh(self.repo, self.clock())

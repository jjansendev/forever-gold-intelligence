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
        tm = TrustModel(self.repo, self.h, market_id, self.clock())
        for i, x in enumerate(rows):
            if i < self.SIGNAL_TRUST_ROWS:
                t = tm.sell_price(x["item_key"]).fields()
                t["flags"] = t["flags"] + ["estimate"] + (["rough"] if rough(x) else [])
                x.update(t)
            else:
                x.update(conf=None, age=None, basis=None, flags=list(x.get("flags") or []) + ["estimate"])

    @shared                                   # GB-050: 1.5 s warm, it wasn't kept
    def signals_shortage(self, market_id: str) -> dict:
        from ..market.watch import shortage
        out = shortage(self.repo, self.h, market_id, self.clock())
        nm = self.names({x["item_key"] for x in out["items"]})
        for x in out["items"]:
            x["name"] = nm.get(x["item_key"])
        self._signal_trust(market_id, out["items"], lambda x: x.get("demand_trust") in ("rough", "poor"))
        return out

    def signals_flow(self, market_id: str, flag: str | None = None, days: int = 3) -> dict:
        from ..market.flow import summary
        out = summary(self.repo, market_id, self.clock(), days=days, flag=flag)
        nm = self.names({x["item_key"] for x in out["items"]})
        for x in out["items"]:
            x["name"] = nm.get(x["item_key"])
            x["flow_flags"] = list(x.get("flags") or [])       # dump / supply building / draining
        tm = TrustModel(self.repo, self.h, market_id, self.clock())
        for i, x in enumerate(out["items"]):                    # `flags` stays the flow flags (the UI reads both)
            if i < self.SIGNAL_TRUST_ROWS:
                q = tm.sell_price(x["item_key"])
                x.update(quote=q.to_dict(), conf=q.confidence, age=q.age_s, basis=q.basis,
                         trust_flags=list(q.flags) + ["estimate"] + (["rough"] if (x.get("pairs") or 0) < 3 else []))
            else:
                x.update(conf=None, age=None, basis=None, trust_flags=["estimate"])
        return out

    def signals_dips(self, market_id: str, include_declining: bool = False) -> dict:
        from ..market.watch import dips
        cut = cut_rate(self.house_type(market_id))
        out = dips(self.repo, self.h, market_id, self.clock(), cut=cut, include_declining=include_declining)
        nm = self.names({x["item_key"] for x in out["items"] + out["declining"]})
        for x in out["items"] + out["declining"]:
            x["name"] = nm.get(x["item_key"])
        self._signal_trust(market_id, out["items"] + out["declining"], lambda x: bool(out.get("rough")))
        return out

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

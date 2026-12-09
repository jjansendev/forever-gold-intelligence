"""A deterministic synthetic market for the opportunity layer tests (SYNTHETIC: no real prices, items or
characters). `StubServices` answers the strategy pages the Opportunities board reads with fixed rows shaped
like the real ones (the fields the board and the layer use), so the board is the same on every run.

Item ids 91xxxxx and recipe ids 92xxxxx are made up. Money is copper."""
from __future__ import annotations

H = "forever.us.pvp.horde"
N = "forever.us.pvp.neutral"
NOW = 1_800_000_000_000
HOUR = 3_600_000


def _parts(age: float = 1.0) -> dict:
    return {"source": 0.95, "sample": 1.0, "depth": 1.0, "age": age, "history": 1.0, "demand": 0.92,
            "spread": 0.9, "basis": 1.0, "flags": 1.0, "snapshots_24h": 4, "days": 30}


def _quote(value: int, age_h: float = 1.0, conf: float = 0.7, source: str = "blizzard_api") -> dict:
    return {"value": value, "basis": "live", "side": "buy", "observed_at": NOW - int(age_h * HOUR),
            "age_s": int(age_h * 3600), "confidence": conf, "flags": [], "source": source, "parts": _parts()}


def _risk(units: int, cheaper: int, known: bool = False, cost: int = 0) -> dict:
    return {"deposit": 40 if known else None, "p": 0.1, "units": units, "cheaper": cheaper, "cost": cost,
            "known": known, "basis": "learned deposit" if known else "deposit not known for this item here"}


def flip(key="9100001", name="Synthetic Ore", *, units=20, unit=1000, resale=1500, profit=8000, days=2.0,
         conf=0.7, age_h=1.0, cheaper=30, sold_share=0.95, demoted=False, deposit_known=False) -> dict:
    return {"market_id": H, "item_key": key, "name": name, "buy_below": unit, "units_available": units,
            "acquisition_cost": unit * units, "expected_resale_unit": resale, "expected_net_profit": profit,
            "est_days_to_sell": days, "liquidity": "medium", "confidence": conf, "conf": conf,
            "data_as_of": NOW - int(age_h * HOUR), "age": int(age_h * 3600), "basis": "live", "flags": [],
            "cheaper_units": cheaper, "horizon_days": 7, "quote": _quote(unit, age_h, conf),
            "deposit_risk": _risk(units, cheaper, deposit_known, 120 if deposit_known else 0),
            "sell_through": {"sold_share": sold_share, "revenue_if_all_sell": int(resale * units * 0.95)},
            **({"demoted": "test"} if demoted else {})}


def cross(key="9100002", name="Synthetic Herb", *, units=10, unit=2000, sell=3200, profit=9000, conf=0.5,
          rate=8.0, lo=4.0, hi=12.0, age_h=2.0, theoretical=False) -> dict:
    return {"item_key": key, "name": name, "direction": "neutral -> horde", "buy_market": N, "sell_market": H,
            "buy_below": unit, "buy_top": unit, "units": units, "cost": unit * units, "sell_unit": sell,
            "cut_rate": 0.05, "profit": profit, "confidence": conf, "conf": conf, "age": int(age_h * 3600),
            "basis": "live", "flags": [], "buy_observed_at": NOW - int(age_h * HOUR), "sell_observed_at": NOW - HOUR,
            "sell_demand": {"level": "medium", "units_per_day": rate, "lo80": lo, "hi80": hi, "sizing_per_day": lo,
                            "trust": "rough", "share": 0.25},
            "sell_cheaper": 0, "theoretical": theoretical, "horizon_days": 3, "quote": _quote(unit, age_h, conf),
            "deposit_risk": _risk(units, 0), "sell_through": {"sold_share": 0.9}}


def craft(rid=9200001, name="Synthetic Potion", *, mats=3000, profit=1200, sell=4500, conf=0.65, known=True,
          complete=True, sizing=12.0, days=0.5, vol=0.08, profession="Alchemy", age_h=1.0) -> dict:
    return {"recipe_id": rid, "name": name, "profession": profession, "material_cost": mats, "profit": profit,
            "complete": complete, "known": known, "confidence": conf, "conf": conf, "age": int(age_h * 3600),
            "basis": "live", "flags": [], "data_as_of": NOW - int(age_h * HOUR), "volatility": vol,
            "liquidity_units_per_day": sizing * 1.8, "demand_lo80": sizing, "demand_hi80": sizing * 2.6,
            "demand_sizing": sizing, "demand_trust": "rough", "demand_share": 0.25, "est_days_to_sell": days,
            "deposit_risk": {**_risk(1, 6), "sell_through": {"sold_share": 0.92}},
            "reagents": [{"item_id": 9100003, "quantity": 2, "unit_cost": mats // 2, "total": mats}],
            "outputs": [{"item_id": 9100004, "expected_qty": 1.0, "unit_value": sell, "disposition": "auction",
                         "gross": sell, "ah_cut": int(sell * 0.05), "net": sell - int(sell * 0.05)}]}


def disenchant(item_id=9100005, name="Synthetic Blade", *, units=3, cost=6000, profit=1500, conf=0.45) -> dict:
    return {"item_id": item_id, "item_key": str(item_id), "name": name, "units": units, "cost": cost,
            "profit": profit, "conf": conf, "buy_below": cost // units, "de_net": (cost + profit) // units,
            "age": 3600, "basis": "live", "flags": ["estimate"]}


def vendor_to_ah(item_id=9100006, name="Synthetic Thread", *, units=10, price=100, value=260, per_unit=140,
                 sold=16.0, conf=0.55) -> dict:
    return {"item_id": item_id, "name": name, "suggest_units": units, "vendor_price": price, "ah_value": value,
            "profit_per_unit": per_unit, "sold_per_day": sold, "conf": conf, "age": 1800, "basis": "live", "flags": []}


def ah_to_vendor(item_id=9100007, name="Synthetic Scrap", *, units=5, cost=1000, profit=250, conf=0.8) -> dict:
    return {"item_id": item_id, "name": name, "units": units, "cost": cost, "profit": profit, "conf": conf,
            "max_unit": cost / units, "vendor_sell": (cost + profit) // units, "age": 600, "basis": "live", "flags": []}


def swing(key="9100008", name="Synthetic Gem", *, units=4, cost=40000, profit=6000, conf=0.4, horizon=5) -> dict:
    return {"item_key": key, "name": name, "units": units, "cost": cost, "expected_profit": profit, "conf": conf,
            "prob_profit": 0.6, "horizon_days": horizon, "buy_below": cost // units,
            "expected_sell": int((cost + profit) / units / 0.95), "age": 3600, "basis": "live", "flags": ["estimate"]}


def shuffle(start=9100009, *, spend=5000.0, profit=900.0, conf=0.5, per_day=6.0) -> dict:
    return {"start_item": start, "spend_per_run": spend, "profit_per_run": profit, "conf": conf, "steps": 2,
            "professions": ["Jewelcrafting"], "demand": {"units_per_day": per_day, "inputs_per_day": per_day, "share": 0.25},
            "age": 3600, "basis": "live", "flags": []}


class StubRepo:
    """Settings only: everything else raises, which the board treats as 'no measure' (never a made-up one)."""

    def __init__(self, settings: dict | None = None) -> None:
        self.settings = dict(settings or {})

    def get_setting(self, key, default=None):
        return self.settings.get(key, default)

    def query(self, *a, **k):
        raise RuntimeError("stub repo: no tables")

    one = query

    def get_market(self, market_id):
        raise RuntimeError("stub repo: no tables")


class StubServices:
    def __init__(self, *, flips=None, crosses=None, crafts=None, de=None, v2a=None, a2v=None, swings=None,
                 shuffles=None, settings=None, characters=None, house="faction") -> None:
        self.repo = StubRepo(settings)
        self.h = None
        self._house = house
        self._chars = characters           # {market_id: {character ids}} or None (no character data)
        self.data = {"flips": [flip()] if flips is None else flips,
                     "cross": [cross()] if crosses is None else crosses,
                     "craft": [craft()] if crafts is None else crafts,
                     "de": [disenchant()] if de is None else de,
                     "v2a": [vendor_to_ah()] if v2a is None else v2a,
                     "a2v": [ah_to_vendor()] if a2v is None else a2v,
                     "swing": [swing()] if swings is None else swings,
                     "shuffle": [shuffle()] if shuffles is None else shuffles}

    def clock(self) -> int:
        return NOW

    def house_type(self, market_id: str) -> str:
        return "neutral" if market_id == N else self._house

    def characters_at(self, market_id):
        if self._chars is None:
            return set()
        if market_id is None:
            return set().union(*self._chars.values()) if self._chars else set()
        return set(self._chars.get(market_id, set()))

    def flips(self, market_id, strategy=None):
        return {"opportunities": self.data["flips"]}

    def cross_ah(self, market_id):
        return {"opportunities": self.data["cross"]}

    def crafting(self, market_id):
        return {"all": self.data["craft"]}

    def disenchant_finder(self, market_id):
        return {"rows": self.data["de"]}

    def vendor_flips_both(self, market_id):
        return {"vendor_to_ah": self.data["v2a"], "ah_to_vendor": self.data["a2v"], "scan_stale": False}

    def swing(self, market_id):
        return {"opportunities": self.data["swing"]}

    def shuffles(self, market_id):
        return {"shuffles": self.data["shuffle"], "names": {"9100009": "Synthetic Stone"}}


def full_market() -> StubServices:
    """One row of every strategy, plus rows the board leaves out (a demoted flip, a theoretical cross, a craft
    whose recipe nobody knows, an incomplete craft, a losing craft)."""
    return StubServices(
        flips=[flip(), flip("9100011", "Synthetic Bar", units=5, unit=20000, resale=26000, profit=20000, days=4.0, conf=0.45),
               flip("9100012", "Demoted", demoted=True)],
        crosses=[cross(), cross("9100013", "Theoretical", theoretical=True)],
        crafts=[craft(), craft(9200002, "Unknown Recipe Elixir", known=False, profit=2500),
                craft(9200003, "Incomplete", complete=False), craft(9200004, "Losing Bandage", profit=-300)])

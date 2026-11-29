"""Constants and helpers shared by the parts of the Services facade (services/__init__.py)."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, Callable

import threading

from ..config import FEES   # the one fee model (config.py); services.FEES stays importable
from ..market.quote import combine as combine_quotes
from ..models import split_item_key

if TYPE_CHECKING:
    from ..db.repository import SQLiteRepository as _Repo
    from ..market.history import HistoryService as _History

AH_TO_VENDOR_MIN_C = 50          # AH -> vendor: at least this many copper a unit ...
AH_TO_VENDOR_MIN_ROI = 0.05      # ... or this return on the price (GI-045)
# Standard trade-supply vendor items (thread, vials, flux, rods, dyes, spices...): when the addon hasn't
# seen a vendor sell one yet, the planner uses the client's vendor price for it.
TRADE_SUPPLIES = {2320, 2321, 4291, 8343, 14341, 3371, 3372, 8925, 18256, 2880, 3466, 6217, 4470, 4289, 2324,
                  2604, 2605, 2325, 4340, 4341, 4342, 6260, 6261, 10290, 2678, 2692, 3713, 159, 1179, 2665,
                  4399, 4400, 10647, 10648, 11291, 3857, 17194, 17196, 2596, 1645, 8766, 6530}
# Rogue poison reagents: sold by poison suppliers (Dust of Decay, Essence of Pain, Deathweed, Essence of
# Agony, Dust of Deterioration). Rarely on the AH, so without the vendor price Poisons couldn't be
# planned at all (every recipe "no price" -> blocked at 1). Priced at the client's vendor price.
POISON_SUPPLIES = {2928, 2930, 5173, 8923, 8924}


_DEMAND_RANK = {"unknown": -1, "none seen": 0, "low": 1, "medium": 2, "high": 3}


def _passes(o: dict, f: dict) -> bool:
    """The Neutral/Faction page filters, applied server-side so the capital plan uses the same rows."""
    d = f.get("dir") or "both"
    if d != "both" and (d == "neutral_to_faction") != o["direction"].startswith("neutral"):
        return False
    if f.get("min_profit") and o["profit"] < int(f["min_profit"]):
        return False
    qf = f.get("quest") or "any"
    if qf != "any":
        from ..sources.questdb import favours
        if not o.get("quest") or (qf == "side" and not favours(o["quest"], o["direction"].split(" -> ")[1])):
            return False
    need = {"any": -2, "known": 0, "low": 1, "medium": 2, "high": 3}.get(f.get("demand") or "any", -2)
    return _DEMAND_RANK.get((o.get("sell_demand") or {}).get("level") or "unknown", -1) >= need


_CROSS_MEMO: dict = {}          # the last Neutral/Faction evaluation (see Services.cross_ah)

# Shared with the memo in services/__init__.py (the same objects there; bump_settings_epoch changes them in place)
SETTINGS_EPOCH = [0]
_MEMO_LOCK = threading.Lock()

CATALOG_SOURCE = "catalog:recipes.json"      # a recipe from the shared data repo's recipe database


def shared(fn):
    """Marks a Services method whose result is shared between pages (memoised). services/__init__.py
    wraps every marked method with the memo (_shared) when it builds the Services class, so the memo, its
    keys and its state stay in one module (goldintel.services)."""
    fn._memo_shared = True
    return fn


class ServicesPart:
    """Base of the parts of Services: what every part may use (set by Services.__init__)."""
    repo: "_Repo"
    h: "_History"
    clock: Callable[[], int]
    if TYPE_CHECKING:                 # the other parts' methods (self.names, self.flips, ...): one class at run time
        def __getattr__(self, name: str) -> Any: ...


def _copy_trust(rows: list[dict], by_key: dict, key) -> None:
    """Copies the trust fields (P3-03) of the opportunity each derived row (capital plan, capital rank)
    came from; the row's own `flags` are kept, the trust flags go to `trust_flags`."""
    for r in rows:
        o = by_key.get(key(r))
        if not o:
            continue
        r.update({k: o.get(k) for k in ("quote", "conf", "age", "basis") if k in o})
        r["trust_flags"] = list(o.get("flags") or [])


def _trust_rows(model, rows: list[dict], *, buy: str | None = None, sell: str | None = None,
                keep_basis: bool = False) -> None:
    """Adds the shared trust fields (market/quote.py) to recommendation rows: quote/conf/age/basis/flags of
    the row's buy leg (`buy` = its item-id key) and/or sell leg (`sell`), the weakest of them. A row that
    already has a human-readable `basis` keeps it (`keep_basis`) and gets the trust basis as `quote_basis`."""
    for r in rows:
        legs = []
        if buy and r.get(buy) is not None:
            legs.append(model.buy_price(r[buy]))
        if sell and r.get(sell) is not None:
            legs.append(model.sell_price(r[sell]))
        t = combine_quotes(legs)
        t.pop("observed_at", None)
        if keep_basis and "basis" in r:
            t["quote_basis"] = t.pop("basis")
        r.update(t)


def _deposit_risk(repo, now: int):
    from ..market.expiry import DepositRisk
    return DepositRisk(repo, now, FEES)


def _competitor_listings(repo, market_id: str, item_key: str, at: int, own: list) -> list[tuple[int, int]]:
    """[(unit, qty)] of the snapshot at `at` without your own active auctions (GB-066): a Blizzard listing is
    yours when its id is one of your auction ids (bz:<id>); an addon scan has no ids, so your auctions' units
    are taken off the listings at the same unit price."""
    mine_ids = {f"bz:{aid}" for aid, _, _ in own if aid}
    rows = repo.query("SELECT auction_ref, unit_buyout, quantity FROM auction_observation WHERE market_id=? "
                      "AND item_key=? AND observed_at=? AND unit_buyout>0", (market_id, item_key, at))
    matched = {r["auction_ref"] for r in rows if r["auction_ref"] in mine_ids}
    left: dict[int, int] = {}
    for aid, unit, qty in own:
        if unit and f"bz:{aid}" not in matched:
            left[round(unit)] = left.get(round(unit), 0) + qty
    out = []
    for r in sorted(rows, key=lambda x: x["unit_buyout"]):
        if r["auction_ref"] in matched:
            continue
        q, u = int(r["quantity"]), int(r["unit_buyout"])
        take = min(q, left.get(u, 0))
        if take:
            left[u] -= take
            q -= take
        if q > 0:
            out.append((u, q))
    return out


DEPOSIT_NOTE = ("expected deposit loss included where the deposit is known here (deposit x expected expiries; a sale "
                "refunds it); rows marked 'deposits not included' have no learned or mail deposit")


def _ah_deposit(risk, market_id: str, item_key: str, units: float, demand: dict | None) -> dict:
    """The AH leg's expected deposit loss for listing `units` (GB-174, decision 6): DepositRisk.assess (deposit x
    expected expiries before a sale; a refunded deposit is not a cost). {"deposit_cost": copper or None when not
    known, "deposit_basis"}: a page that can't model it says "deposits not included"."""
    iid = split_item_key(str(item_key))[0]
    est = risk.assess(market_id, iid, units, demand)
    if est.get("known"):
        return {"deposit_cost": int(est["cost"]), "deposit_basis": est.get("basis")}
    return {"deposit_cost": None, "deposit_basis": "deposits not included: " + str(est.get("basis") or "not known here")}


def _potential(a) -> str | None:
    if not a.live or not a.hist_median_30d or not a.market_value:
        return None
    r = a.market_value / a.hist_median_30d
    return "buy-side" if r < 0.85 else "sell-side" if r > 1.15 else "neutral"

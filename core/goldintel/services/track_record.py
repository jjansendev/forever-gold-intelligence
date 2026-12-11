"""Predicted against actual: what each strategy said a trade would make, and what it made.

When a line goes into the cart (from Flipping, Neutral <-> Faction, Swing, Vendor Flips, an event plan, the
Opportunities board ...), its expected profit per unit is recorded in trade_prediction (cartcheck.profit_of:
the page's own figure when it gave one, else the sell price less the AH cut minus the buy price). Later, the
Flip Tracker's matching of your purchase and sale mail (flipping/tracker.match, first in, first out) shows what
those units actually made. Each realised flip unit counts for at most one prediction: the oldest open prediction
of the same item bought at the same house, bought from 2 h before it was made to MATCH_DAYS after.

Per strategy: how many predictions have an outcome, the predicted and the realised profit of the units sold,
how much of the prediction was delivered (realised / predicted) and how often a sold unit made money. Once a
strategy has MIN_RESOLVED predictions with an outcome, the Opportunities board scales its rows by what it
delivered (at most 1: a strategy that beats its predictions isn't pushed up on that alone) and says so.

Crafts, shuffles and disenchanting are not in the cart as the thing they sell (their lines are reagents or
items to break down), so their record comes from their own trackers, not from here.
"""
from __future__ import annotations

from collections import defaultdict

DAY_MS = 86_400_000
MATCH_DAYS = 14
MIN_RESOLVED = 10
HOUSES = ("alliance", "horde", "neutral")
STRATEGY = {"flip": "flip", "cross": "cross", "swing": "swing", "vendor_ah": "vendor_ah", "vendor": "ah_vendor",
            "event": "event", "item": "item", "disenchant": "disenchant", "shuffle": "shuffle", "craft": "craft",
            "upgrade": "upgrade"}
TRACKED = ("flip", "cross", "swing", "vendor_ah", "event", "item")      # outcomes from purchase + sale mail


def conf_of(it: dict) -> tuple[float | None, str | None]:
    """(confidence, where it came from) of a cart line, for the calibration of confidence against outcomes
    (services/calibration.py). The recommendation's own confidence when the page sent it (rconf: the
    conf_effective it showed), else the buy-price quote's confidence the cart priced the line with (conf,
    cartcheck.fill_prices), else (None, None): a line with no confidence stays unknown, never 0."""
    def ok(v) -> float | None:
        if v is None or isinstance(v, bool):
            return None
        try:
            x = float(v)
        except (TypeError, ValueError):
            return None
        return round(x, 3) if 0.0 <= x <= 1.0 else None
    rc = ok(it.get("rconf"))
    if rc is not None:
        return rc, "recommendation confidence shown by the page that added it (conf_effective)"
    c = ok(it.get("conf"))
    if c is not None:
        return c, f"buy-price quote when added ({it.get('basis') or 'basis unknown'})"
    return None, None


def record(repo, items: list[dict]) -> int:
    """Record the expected profit of cart lines just added (or added again), at their `added` time, with the
    confidence the line carried (conf_of; NULL when none). Returns how many. Called inside the cart's own write
    turn (api save_cart), so it is saved with the cart or not at all."""
    import sqlite3

    from ..cartcheck import profit_of
    n = 0
    for it in items:
        if not it.get("added"):
            continue
        unit, basis = profit_of(it)
        if unit is None:
            continue
        conf, conf_basis = conf_of(it)
        vals = (str(it.get("k")), int(it["added"]), STRATEGY.get(str(it.get("group")), str(it.get("group"))), int(it["id"]),
                str(it.get("from") or ""), str(it.get("to") or ""), int(it.get("q") or 0),
                int(it.get("price") or it.get("max") or 0), int(it.get("sell") or 0), int(unit), basis)
        try:
            repo.conn.execute(
                """INSERT OR IGNORE INTO trade_prediction (k, created_at, strategy, item_id, buy_house, sell_house, qty,
                       buy_price, sell_unit, profit_unit, basis, conf, conf_basis) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                vals + (conf, conf_basis))
        except sqlite3.OperationalError as e:
            if "conf" not in str(e):
                raise
            # a database before migration 21 (no conf columns): the prediction is still worth keeping
            repo.conn.execute(
                """INSERT OR IGNORE INTO trade_prediction (k, created_at, strategy, item_id, buy_house, sell_house, qty,
                       buy_price, sell_unit, profit_unit, basis) VALUES (?,?,?,?,?,?,?,?,?,?,?)""", vals)
        n += 1
    return n


def _house(market_id: str | None) -> str:
    for h in HOUSES:
        if market_id and market_id.endswith("." + h):
            return h
    return ""


def outcomes(repo, now: int) -> list[dict]:
    """Every prediction with what its units made so far (oldest first)."""
    from ..flipping.tracker import match
    preds = repo.query("SELECT * FROM trade_prediction ORDER BY created_at, k")
    if not preds:
        return []
    rows = repo.query(
        "SELECT kind, occurred_at, market_id, item_id, item_name, quantity, gross, cut, deposit, net FROM auction_mail "
        "WHERE kind IN ('purchase','sale') AND item_id IS NOT NULL AND market_id IS NOT NULL ORDER BY occurred_at, mail_id")
    flips, _open = match(rows)
    pool: dict[int, list[dict]] = defaultdict(list)          # realised flips per item, bought oldest first
    for f in sorted(flips, key=lambda f: (f["bought"], f["sold"])):
        pool[f["item_id"]].append({**f, "left": f["qty"]})
    bought: dict[int, list[dict]] = defaultdict(list)        # purchases (sold or not), to say "bought, not sold yet"
    for r in rows:
        if r["kind"] == "purchase":
            bought[r["item_id"]].append(r)
    out = []
    for p in preds:
        lo, hi = p["created_at"] - 2 * 3_600_000, p["created_at"] + MATCH_DAYS * DAY_MS
        want, units, realised = p["qty"], 0, 0.0
        for f in pool.get(p["item_id"], []):
            if units >= want:
                break
            if f["left"] <= 0 or not (lo <= f["bought"] <= hi) or (p["buy_house"] in HOUSES and _house(f["bought_at"]) != p["buy_house"]):
                continue
            take = min(want - units, f["left"])
            f["left"] -= take
            units += take
            realised += f["profit"] * take / f["qty"]
        n_bought = sum(r["quantity"] for r in bought.get(p["item_id"], [])
                       if lo <= r["occurred_at"] <= hi and (p["buy_house"] not in HOUSES or _house(r["market_id"]) == p["buy_house"]))
        expired = now > hi + MATCH_DAYS * DAY_MS
        state = ("sold" if units >= want else "partly sold" if units else
                 "bought, not sold yet" if n_bought else "not bought" if expired or now > hi else "open")
        out.append({**dict(p), "units_sold": units, "predicted": p["profit_unit"] * units, "realised": round(realised),
                    "units_bought": min(n_bought, want), "state": state})
    return out


def summary(repo, now: int) -> dict:
    """Per strategy: predictions, outcomes, predicted vs realised on the units sold, delivered share, hit rate."""
    rows = outcomes(repo, now)
    by: dict[str, dict] = {}
    for r in rows:
        s = by.setdefault(r["strategy"], {"strategy": r["strategy"], "predictions": 0, "resolved": 0, "units_sold": 0,
                                           "predicted": 0, "realised": 0, "winning_units": 0})
        s["predictions"] += 1
        if r["units_sold"]:
            s["resolved"] += 1
            s["units_sold"] += r["units_sold"]
            s["predicted"] += r["predicted"]
            s["realised"] += r["realised"]
            if r["realised"] > 0:
                s["winning_units"] += r["units_sold"]
    for s in by.values():
        s["delivered"] = round(s["realised"] / s["predicted"], 3) if s["predicted"] > 0 else None
        s["hit_rate"] = round(s["winning_units"] / s["units_sold"], 3) if s["units_sold"] else None
        s["enough"] = s["resolved"] >= MIN_RESOLVED
        s["factor"] = (max(0.0, min(1.0, s["delivered"])) if s["enough"] and s["delivered"] is not None else None)
    items: dict[int, dict] = {}
    for r in rows:
        if not r["units_sold"]:
            continue
        it = items.setdefault(r["item_id"], {"item_id": r["item_id"], "units_sold": 0, "predicted": 0, "realised": 0})
        it["units_sold"] += r["units_sold"]
        it["predicted"] += r["predicted"]
        it["realised"] += r["realised"]
    return {"strategies": sorted(by.values(), key=lambda s: -s["predictions"]), "items": list(items.values()),
            "recent": list(reversed(rows))[:100], "min_resolved": MIN_RESOLVED, "match_days": MATCH_DAYS,
            "tracked": list(TRACKED),
            "notes": ["Recorded when a line goes into the cart: the page's expected profit per unit.",
                      "Outcome: your purchase and sale mail, matched first in, first out (the Flip Tracker's matching), "
                      f"bought at the line's house from 2 h before to {MATCH_DAYS} days after it was added.",
                      f"After {MIN_RESOLVED} predictions with an outcome, the Opportunities board scales a strategy's "
                      "rows by the share of its predictions it delivered (never above 100%).",
                      "Crafts, shuffles and disenchanting are judged by their own trackers."]}


def factors(repo, now: int) -> dict[str, dict]:
    """{board kind: {"factor", "delivered", "resolved"}} for strategies with enough outcomes."""
    try:
        s = summary(repo, now)
    except Exception:  # noqa: BLE001 - before migration 15, or no mail yet
        return {}
    return {x["strategy"]: {"factor": x["factor"], "delivered": x["delivered"], "resolved": x["resolved"],
                            "hit_rate": x["hit_rate"]}
            for x in s["strategies"] if x["factor"] is not None}

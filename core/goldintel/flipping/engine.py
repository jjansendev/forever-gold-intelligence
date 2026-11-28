"""Flipping, investment signals, capital allocation, watchlists and price alerts.

Expected resale is anchored to the 30-day median (never to a current spike), all fees are
deducted, and every recommendation carries the rule that produced it plus its inputs.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from ..db.repository import SQLiteRepository
from ..fees import FeeModel, ah_cut
from ..fees import cut_rate as _cut_rate
from ..market.analysis import ItemAnalysis, current_listings
from ..market.history import HistoryService


@dataclass(frozen=True)
class Strategy:
    name: str
    min_roi: float
    max_volatility: float
    min_confidence: float
    min_history_days: int
    max_days_to_sell: float | None
    require_demand: bool
    description: str


# Minimum confidences are on the shared trust model's scale (market/quote.py: source x real snapshots in
# 24 h x depth x age x history days x demand trust x spread). Calibrated so that (GI-014, ENG-001):
#   official data with 4+ snapshots a day, deep, fresh, 14+ days, rough demand, stable    ~0.75-0.8
#   your addon scans twice a day, deep, fresh, 7-14 days, scan-churn ("poor") demand      ~0.43-0.50
#   the same seen once in 24 h, or thin (a couple of listings), or hours old              well under 0.4
# conservative/commodity need frequent snapshots (Blizzard data or 4+ scans a day); balanced works on
# twice-daily addon scans; every strategy can fire on an ideal market (test_strategies_can_fire.py).
STRATEGIES: dict[str, Strategy] = {s.name: s for s in (
    Strategy("conservative", 0.30, 0.10, 0.6, 14, 3, True, "Liquid items, low volatility, 30%+ ROI after fees"),
    Strategy("balanced", 0.20, 0.20, 0.4, 7, 7, True, "Moderate ROI and volatility"),
    Strategy("aggressive", 0.10, 0.40, 0.3, 7, 14, False, "Lower margins, more volatile items"),
    Strategy("commodity", 0.08, 0.15, 0.55, 7, 2, True, "High-volume stackables, thin margins, fast turnover"),
    Strategy("rare", 0.50, 0.60, 0.25, 3, 30, False, "Slow, expensive items; big margins required"),
    Strategy("long_term", 0.25, 0.30, 0.3, 30, None, False, "Buy below long-run median and hold"),
)}


SHORT_HISTORY_DAYS = 3             # short-history mode: strategies may run on this many days
OPEN_HORIZON_DAYS = 30             # a strategy with no days-to-sell limit (long_term) still sizes on 30 days of demand


@dataclass
class FlipOpportunity:
    market_id: str
    item_key: str
    name: str | None
    strategy: str
    buy_below: int                 # max unit price worth paying
    units_available: int
    acquisition_cost: int
    expected_resale_unit: int
    ah_cut_total: int
    expected_net_profit: int
    margin: float
    roi: float
    est_days_to_sell: float | None
    liquidity: str
    risk: str
    confidence: float
    data_as_of: int | None
    explanation: list[str]
    assumptions: list[str]
    provisional: bool = False      # passed only because short-history mode was on
    impact_pct: float | None = None    # market impact (market/impact.py): average discount on resale
    impact_cost: int = 0               # gold that discount costs on this many units
    impact_basis: str | None = None
    cheaper_units: int = 0             # units listed below the resale price you wait behind (GI-046)
    horizon_days: float | None = None  # the days of demand the quantity was sized on

    def to_dict(self) -> dict:
        return self.__dict__.copy()


def _risk(a: ItemAnalysis) -> str:
    score = 0
    vol = a.volatility_30d if a.volatility_30d is not None else 0.5
    score += 2 if vol > 0.3 else 1 if vol > 0.12 else 0
    score += 2 if any(f.code in ("possible_manipulation", "thin_market") for f in a.flags) else 0
    score += 1 if a.confidence < 0.4 else 0       # the trust model's scale (market/quote.py): balanced's minimum
    score += 1 if a.days_of_history < 14 else 0
    return "high" if score >= 4 else "medium" if score >= 2 else "low"


def _liquidity(a: ItemAnalysis) -> str:
    from ..market.demand import level
    lv = level(a.demand)
    return "low" if lv == "none seen" else lv


def strategy_gate(strategy: Strategy, *, volatility: float | None, confidence: float, manipulation: bool,
                  demand_known: bool, demand_positive: bool) -> list[str]:
    """The live rules a strategy applies before looking at listings (why it rejects; [] = passes). One
    predicate for the Flipping page and the Scorecard replay (GI-048: the replay judges the live rules)."""
    why: list[str] = []
    if volatility is not None and volatility > strategy.max_volatility:
        why.append(f"volatility {volatility:.2f} > {strategy.max_volatility}")
    if confidence < strategy.min_confidence:
        why.append(f"confidence {confidence:.2f} < {strategy.min_confidence}")
    if manipulation:
        why.append("possible manipulation flagged")
    if strategy.require_demand and not demand_known:
        why.append("demand cannot be estimated (needs Blizzard snapshots)")
    if not why and not demand_positive:
        # every strategy needs evidence that the item sells (GI-013): no 60-unit buys on no demand
        why.append("no demand evidence: nothing says it sells here (every strategy needs it)"
                   if not demand_known else "no sales seen: demand estimate is 0")
    return why


def evaluate_flip(repo: SQLiteRepository, a: ItemAnalysis, strategy: Strategy, *, house_type: str,
                  fee_model: FeeModel, short_history: bool = False,
                  impact: dict | None = None) -> tuple[FlipOpportunity | None, list[str]]:
    """Return (opportunity or None, reasons it was rejected). With short_history, items with at least
    SHORT_HISTORY_DAYS (but fewer than the strategy's) days pass as provisional, at reduced confidence.
    `impact`: a market-impact model (market/impact.calibrate): resale is discounted for selling that
    many into the market, and the quantity is cut back to where profit after impact is highest."""
    why: list[str] = []
    if not a.live or a.observed_at is None:
        return None, ["no current price"]
    need = min(strategy.min_history_days, SHORT_HISTORY_DAYS) if short_history else strategy.min_history_days
    if a.hist_median_30d is None or a.days_of_history < need:
        return None, [f"needs {need}+ days of history (have {a.days_of_history})"]
    provisional = a.days_of_history < strategy.min_history_days
    conf = a.confidence * (a.days_of_history / strategy.min_history_days if provisional else 1)
    from ..market.demand import sizing as _sizing
    why = strategy_gate(strategy, volatility=a.volatility_30d, confidence=a.confidence,
                        manipulation=any(f.code == "possible_manipulation" for f in a.flags),
                        demand_known=a.demand.get("units_per_day") is not None,
                        demand_positive=(_sizing(a.demand) or 0) > 0)
    if why:
        return None, why
    resale = a.hist_median_30d
    if a.trends.get("30d") is not None and a.trends["30d"] < -0.15:
        resale = min(resale, a.market_value or resale)  # falling market: don't assume recovery
    cut_rate = _cut_rate(house_type, fee_model)
    net_unit = resale * (1 - cut_rate)
    buy_below = math.floor(net_unit / (1 + strategy.min_roi))
    listings = sorted(current_listings(repo, a.market_id, a.item_key, a.observed_at), key=lambda l: l.unit)
    units, cost = 0, 0
    for l in listings:
        if l.unit > buy_below:
            break
        units += l.quantity
        cost += l.unit * l.quantity
    if units == 0:
        return None, [f"no listings at or below {buy_below}c (cheapest {listings[0].unit if listings else 'n/a'}c)"]
    from ..market.demand import share as dshare
    from ..market.demand import sizing
    demand = sizing(a.demand)            # the low end of the 80% range: size on what surely sells
    capture = dshare(a.demand)           # your measured share of sales (calibration.py), else 25%
    from ..market.expiry import days_to_sell, max_units_within
    # units listed below the resale price that you don't buy sell before yours (GI-046): the market clears
    # them first, then you win your share: days = cheaper/V + yours/(V x share)
    below = sum(l.quantity for l in listings if l.unit < resale)
    pool = units                                         # everything at or below buy_below
    ahead_fixed = below - pool                           # listed between buy_below and resale: never bought
    horizon = strategy.max_days_to_sell or OPEN_HORIZON_DAYS

    def _days(n: int) -> float:
        return round(days_to_sell(n, ahead_fixed + pool - n, demand, capture), 1)
    days = _days(units)
    if days > horizon:
        # scale down to what can sell in time (GI-013: Q capped at demand x horizon, behind the cheaper stock)
        max_units = max_units_within(horizon, demand, capture, ahead_fixed, pool)
        if max_units <= 0:
            return None, [f"demand too low to sell within {horizon:g} days ({below} units listed below the resale "
                          f"price, ~{demand:g} sold/day)"]
        units, cost = _take_cheapest(listings, buy_below, max_units)
        days = _days(units)
    cheaper = ahead_fixed + pool - units
    imp_pct, imp_cost, imp_basis = None, 0, None
    v = a.demand.get("units_per_day")
    window = strategy.max_days_to_sell or 7
    if impact and v:
        from ..market.impact import discount
        best = (None, 0, 0)
        steps = sorted({max(1, round(units * i / 40)) for i in range(1, 41)})
        for n in steps:                       # the size where profit after impact is highest
            c = _take_cheapest(listings, buy_below, n)[1]
            pr = resale * n * (1 - (discount(impact["k"], n, v, window) or 0)) * (1 - cut_rate) - c
            if best[0] is None or pr > best[0]:
                best = (pr, n, c)
        if best[1] and best[1] < units:
            units, cost = _take_cheapest(listings, buy_below, best[1])
            cheaper = ahead_fixed + pool - units
            days = _days(units)
        imp_pct = discount(impact["k"], units, v, window) or 0.0
        imp_cost = round(resale * units * imp_pct)
        imp_basis = (f"selling {units} into ~{v:g}/day over {window} day(s): ~{imp_pct:.0%} below the resale price "
                     f"(k {impact['k']}, {impact['source']}); an estimate")
    gross = round(resale * units * (1 - (imp_pct or 0)))
    cut, _ = ah_cut(gross, house_type, fee_model)
    profit = gross - cut - cost
    if profit <= 0:
        return None, ["no profit after fees" + (" and market impact" if imp_pct else "")]
    roi = profit / cost
    expl = [
        f"Current listings at or below {buy_below}c: {units} units for {cost}c total.",
        f"Resale anchored to the 30-day median {a.hist_median_30d}c ({a.days_of_history} days of data"
        + (f", {a.history_sources['auctionhouse.fyi']} from auctionhouse.fyi" if a.history_sources.get("auctionhouse.fyi") else "")
        + "), not today's price.",
        f"After the {cut_rate:.0%} AH cut ({cut}c), expected profit {profit}c (ROI {roi:.0%}).",
    ]
    if provisional:
        expl.insert(0, f"PROVISIONAL: only {a.days_of_history} days of history; this strategy normally needs "
                       f"{strategy.min_history_days}. A short-lived dip or spike can look like a bargain, so check "
                       f"the price chart before buying. Confidence scaled down to {conf:.2f}.")
    expl.append(f"Estimated {days} day(s) to sell"
                + (f" ({cheaper} units listed below the resale price sell first, then your {units})" if cheaper else "")
                + f", assuming you capture {capture:.0%} of estimated demand "
                + ("(your measured share) " if (a.demand.get("share_basis") or {}).get("source") == "yours" else "")
                + f"({demand} units/day, {a.demand['method']}).")
    if imp_basis:
        expl.append(f"Market impact: {imp_basis} = {imp_cost}c off the resale, included above.")
    return FlipOpportunity(
        a.market_id, a.item_key, a.name, strategy.name, buy_below, units, cost, resale, cut, profit,
        round(profit / gross, 4), round(roi, 4), days, _liquidity(a), "high" if provisional else _risk(a),
        round(conf, 3), a.observed_at, expl,
        ["deposit excluded (formula unverified)", "resale price may not hold if many sellers react",
         "demand is an estimate from snapshots (see its range and trust label)"]
        + ([f"30-day median taken from only {a.days_of_history} days"] if provisional else []), provisional,
        round(imp_pct, 4) if imp_pct is not None else None, imp_cost, imp_basis, cheaper, horizon), []


def _take_cheapest(listings, limit_price: int, max_units: int) -> tuple[int, int]:
    units = cost = 0
    for l in listings:
        if l.unit > limit_price or units >= max_units:
            break
        take = min(l.quantity, max_units - units)
        units += take
        cost += take * l.unit
    return units, cost


# ── signals ────────────────────────────────────────────────────────────────
@dataclass
class Signal:
    signal: str           # BUY_NOW | SELL_NOW | HOLD | STOCKPILE | AVOID | WATCH
    rule: str
    explanation: str
    confidence: float


def signal_for(a: ItemAnalysis, *, held_units: int = 0, flip: FlipOpportunity | None = None) -> Signal:
    med, mv, conf = a.hist_median_30d, a.market_value, a.confidence
    if any(f.code == "possible_manipulation" for f in a.flags):
        return Signal("AVOID", "manipulation_flag", "Price spike with thin or short supply; wait for it to settle.", conf)
    if a.volatility_30d is not None and a.volatility_30d > 0.5 and any(f.code == "thin_market" for f in a.flags):
        return Signal("AVOID", "volatile_thin", f"Volatility {a.volatility_30d:.2f} in a thin market.", conf)
    if not a.live or med is None or mv is None:
        return Signal("WATCH", "insufficient_data", "Not enough current or historical data to act on.", conf)
    ratio = mv / med
    if held_units > 0 and ratio >= 1.25:
        return Signal("SELL_NOW", "above_median_held",
                      f"You hold {held_units}; current {mv}c is {ratio - 1:.0%} above the 30-day median {med}c.", conf)
    if flip is not None:
        return Signal("BUY_NOW", f"flip_{flip.strategy}", " ".join(flip.explanation), conf)
    t30 = a.trends.get("30d")
    if ratio <= 0.8 and a.days_of_history >= 14 and (t30 is None or t30 > -0.1) and (a.volatility_30d or 1) < 0.3:
        return Signal("STOCKPILE", "below_long_run_median",
                      f"Current {mv}c is {1 - ratio:.0%} below the 30-day median {med}c and the trend is not falling.", conf)
    if held_units > 0:
        return Signal("HOLD", "held_below_target", f"You hold {held_units}; price {mv}c vs median {med}c.", conf)
    return Signal("WATCH", "no_edge", f"Current {mv}c vs 30-day median {med}c: no edge after fees.", conf)


# ── capital allocation ─────────────────────────────────────────────────────
@dataclass
class CapitalRules:
    bankroll: int
    reserve: int = 0
    max_total: int | None = None
    max_per_item: int | None = None
    max_per_item_pct: float = 0.25        # never more than 25% of investable gold in one item
    min_profit: int = 0
    min_roi: float = 0.0
    risk_tolerance: str = "medium"        # low | medium | high


@dataclass
class Allocation:
    item_key: str
    market_id: str
    units: int
    cost: int
    expected_profit: int
    roi: float
    risk: str


def allocate(opps: list[FlipOpportunity], rules: CapitalRules) -> tuple[list[Allocation], dict]:
    if rules.bankroll < 0 or rules.reserve < 0:
        raise ValueError("bankroll and reserve must be >= 0")
    investable = max(0, rules.bankroll - rules.reserve)
    if rules.max_total is not None:
        investable = min(investable, rules.max_total)
    per_item = int(investable * rules.max_per_item_pct)
    if rules.max_per_item is not None:
        per_item = min(per_item, rules.max_per_item)
    allowed_risk = {"low": {"low"}, "medium": {"low", "medium"}, "high": {"low", "medium", "high"}}[rules.risk_tolerance]
    penalty = {"low": 1.0, "medium": 0.7, "high": 0.4}
    cands = [o for o in opps if o.risk in allowed_risk and o.roi >= rules.min_roi]
    cands.sort(key=lambda o: o.roi * penalty[o.risk], reverse=True)
    out, left = [], investable
    for o in cands:
        budget = min(per_item, left)
        if budget <= 0:
            break
        if not o.units_available or o.units_available <= 0:      # malformed row (ENG-022): nothing to allocate
            continue
        unit = o.acquisition_cost / o.units_available
        units = min(o.units_available, int(budget // unit)) if unit > 0 else 0
        if units <= 0:
            continue
        cost = round(unit * units)
        profit = round(o.expected_net_profit * units / o.units_available)
        if profit < rules.min_profit:
            continue
        out.append(Allocation(o.item_key, o.market_id, units, cost, profit, o.roi, o.risk))
        left -= cost
    return out, {"investable": investable, "allocated": investable - left, "unallocated": left,
                 "per_item_cap": per_item, "reserve_kept": rules.reserve,
                 "expected_profit": sum(a.expected_profit for a in out)}


# ── alerts ─────────────────────────────────────────────────────────────────
def check_alerts(repo: SQLiteRepository, history: HistoryService, now: int) -> list[dict]:
    """Trigger alerts only on *live* prices; stale data never fires an alert."""
    fired = []
    for al in repo.query("SELECT * FROM price_alert WHERE active=1"):
        pv = history.live_price(al["market_id"], al["item_key"], now)
        if not pv.is_live:
            continue
        d, thr, extra = al["direction"], al["threshold"], {}
        if d == "below":
            hit, value = pv.value <= thr, pv.value
        elif d == "above":
            hit, value = pv.value >= thr, pv.value
        elif d == "pct_under_median":
            med = history.summary(al["market_id"], al["item_key"], now // 86_400_000).get("median_30d")
            hit = bool(med) and pv.value <= med * (1 - thr / 100)
            value, extra = pv.value, {"median_30d": med}
        elif d == "supply_below":
            value = pv.stats.units if pv.stats else None
            hit = value is not None and value < thr
            extra = {"price": pv.value}
        else:
            continue
        if hit:
            repo.conn.execute("UPDATE price_alert SET last_triggered_at=?, last_value=? WHERE alert_id=?",
                              (now, value, al["alert_id"]))
            fired.append({**al, "value": value, "observed_at": pv.observed_at, "source": pv.source, **extra})
    repo.commit()
    return fired

"""Flipping, investment signals, capital allocation, watchlists and price alerts.

Expected resale is anchored to the 30-day median (never to a current spike), all fees are
deducted, and every recommendation carries the rule that produced it plus its inputs.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from ..db.repository import SQLiteRepository
from ..fees import FeeModel, ah_cut
from ..fees import cut_rate as _cut_rate
from ..market.analysis import ItemAnalysis, current_listings
from ..market.history import MIN_MEDIAN_DAYS, HistoryService

SLOW_DECLINE_CAP = True    # market/watch.slow_decline caps the resale like the -15% trend rule (0.22.0)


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
# ...but never below MIN_MEDIAN_DAYS (5): the resale anchor is the 30-day median, and it must rest on at least
# that many days inside its own window (GB-001, decision 1).
# Short-history mode keeps a lowered confidence threshold, stated explicitly (decision 1): the row's SCALED
# confidence (confidence x days / the strategy's days) must reach this share of the strategy's minimum (GB-017).
PROVISIONAL_CONFIDENCE_FACTOR = 0.75
# Too good to be true (GB-001; the cross-AH guard, crossah.SUSPECT_ROI): a return over 300% needs a week of history
# in the 30-day window, more than a couple of listings, and a median that is not a multiple of today's price.
SUSPECT_ROI = 3.0
SUSPECT_MEDIAN_RATIO = 5.0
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
    tiers: list | None = None          # [(unit price, qty)] bought, cheapest first (capital allocation, GB-063)
    # ── days-to-sell basis (GF-04, market/selling.undercut_rate) ──
    days_basis: str | None = None      # "fixed_queue" (nobody posts under you: assumed) | "undercut_adjusted"
    days_fixed_queue: float | None = None   # the days without the undercut adjustment
    undercut_per_day: float | None = None   # units/day newly posted below the cheapest price (observed; None = unknown)
    caveats: list | None = None        # [{"code", "text", ...}]: undercut_unmodelled, undercut_saturated, impact_unmodelled
    # ── cost of the capital while it is tied up (opportunity_cost below). NOT taken off expected_net_profit. ──
    opportunity_cost: int | None = None            # None = unknown: no justified rate (see opportunity_cost_basis)
    opportunity_cost_basis: str = ("not estimated: no realised return of your own to measure it against "
                                   "(no arbitrary rate is assumed)")
    profit_after_opportunity_cost: int | None = None

    def to_dict(self) -> dict:
        return self.__dict__.copy()


# ── opportunity cost of capital ────────────────────────────────────────────
MIN_REALISED_FLIPS = 10        # realised flips before your own return per gold-day is used as a rate
MIN_HOLD_DAYS = 0.1            # the tracker's resolution (days_held is rounded to 0.1): no division by 0
NO_RATE = "not estimated: no realised return of your own to measure it against (no arbitrary rate is assumed)"


def realised_capital_rate(flips: list[dict], min_flips: int = MIN_REALISED_FLIPS) -> dict:
    """Your own realised return per copper per day, from the flip tracker's realised flips
    (flipping/tracker.track(...)["flips"]: cost, profit, days_held; observed from your auction mail):

        rate = total profit / sum(cost x days held)

    -> {"rate_per_day" (None when not derivable), "n", "basis" | "reason", "source"}. None when there are fewer
    than `min_flips` realised flips, or when they lost money overall (a negative rate would turn holding into
    a gain). Calculated from observed sales; it is NOT a market rate and no default is ever substituted."""
    usable = [f for f in flips or [] if f.get("cost") and f.get("profit") is not None and f.get("days_held") is not None]
    n = len(usable)
    if n < min_flips:
        return {"rate_per_day": None, "n": n, "source": None,
                "reason": f"only {n} realised flip(s) of yours ({min_flips} needed to measure your return per gold-day)"}
    gold_days = sum(f["cost"] * max(float(f["days_held"]), MIN_HOLD_DAYS) for f in usable)
    profit = sum(f["profit"] for f in usable)
    if gold_days <= 0 or profit <= 0:
        return {"rate_per_day": None, "n": n, "source": None,
                "reason": f"your {n} realised flips made no profit overall: no positive alternative return to charge"}
    rate = profit / gold_days
    return {"rate_per_day": rate, "n": n, "source": "your realised flips", "estimate": True,
            "basis": (f"your {n} realised flips earned {profit}c on {round(gold_days)} copper-days of capital: "
                      f"{rate:.2%} a day")}


def opportunity_cost(capital: int | None, days: float | None, capital_rate: dict | None) -> dict:
    """What `capital` copper would have earned elsewhere over `days`, at YOUR realised return per gold-day
    (realised_capital_rate). {"opportunity_cost": copper or None, "basis"}: None (with the reason) when the
    capital, the days or the rate is unknown; never a guessed rate. An estimate: it assumes the capital would
    otherwise be put to work at your past average, which a full bank of idle gold does not do."""
    rate = (capital_rate or {}).get("rate_per_day")
    if rate is None:
        return {"opportunity_cost": None, "basis": "not estimated: " + ((capital_rate or {}).get("reason")
                                                                        or NO_RATE[len("not estimated: "):])}
    if capital is None or days is None:
        return {"opportunity_cost": None, "basis": "not estimated: " + ("capital" if capital is None else "days held")
                                                   + " unknown"}
    cost = round(capital * rate * max(0.0, days))
    return {"opportunity_cost": cost, "rate_per_day": rate,
            "basis": (f"{capital}c tied up ~{days:g} day(s) at {rate:.2%} a day ({(capital_rate or {}).get('basis')}): "
                      "an estimate, assuming the capital would otherwise earn your past average; not taken off the "
                      "profit shown")}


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


def saved_strategy(repo) -> str:
    """The Flipping page's saved strategy (flip_strategy, GB-122), validated; "balanced" when unset or unknown.
    Everything that shows flips follows it: alerts, the briefing, the game's Deals tab, Home and tooltip signals
    (TAB-PAR-001)."""
    try:
        v = repo.get_setting("flip_strategy")
    except Exception:  # noqa: BLE001 - a damaged setting is the default
        v = None
    return v if isinstance(v, str) and v in STRATEGIES else "balanced"


def strategy_gate(strategy: Strategy, *, volatility: float | None, confidence: float, manipulation: bool,
                  demand_known: bool, demand_positive: bool, provisional: bool = False) -> list[str]:
    """The live rules a strategy applies before looking at listings (why it rejects; [] = passes). One
    predicate for the Flipping page and the Scorecard replay (GI-048: the replay judges the live rules)."""
    why: list[str] = []
    if volatility is None:
        # unknown volatility (fewer than 3 days in the 30-day window) fails every volatility cap; it is never
        # treated as 0 (GB-001, decision 1)
        why.append(f"volatility unknown (too few days in 30 to measure; this strategy allows at most "
                   f"{strategy.max_volatility})")
    elif volatility > strategy.max_volatility:
        why.append(f"volatility {volatility:.2f} > {strategy.max_volatility}")
    min_conf = strategy.min_confidence * (PROVISIONAL_CONFIDENCE_FACTOR if provisional else 1)
    if confidence < min_conf:
        why.append(f"confidence {confidence:.2f} < {round(min_conf, 3):g}"
                   + (" (short-history threshold)" if provisional else ""))
    if manipulation:
        why.append("possible manipulation flagged")
    if strategy.require_demand and not demand_known:
        why.append("demand cannot be estimated (needs Blizzard snapshots)")
    if not why and not demand_positive:
        # every strategy needs evidence that the item sells (GI-013): no 60-unit buys on no demand
        why.append("no demand evidence: nothing says it sells here (every strategy needs it)"
                   if not demand_known else "no sales seen: demand estimate is 0")
    return why


def needs_slow_decline(a: ItemAnalysis) -> bool:
    """Whether evaluate_flip would use a slow-decline verdict for this item: a live price under the 30-day median
    and no -15% trend already capping the resale. Lets a scan read market/watch.item_slow_decline for those rows
    only (one query each) instead of for every item."""
    falling = any(a.trends.get(k) is not None and a.trends[k] < -0.15 for k in ("14d", "30d"))
    return bool(a.live and not falling and a.market_value and a.hist_median_30d
                and a.market_value < a.hist_median_30d)


def evaluate_flip(repo: SQLiteRepository, a: ItemAnalysis, strategy: Strategy, *, house_type: str,
                  fee_model: FeeModel, short_history: bool = False,
                  impact: dict | None = None, undercut: dict | bool | None = None,   # dict | True | None
                  capital_rate: dict | None = None,
                  slow_decline: dict | None = None) -> tuple[FlipOpportunity | None, list[str]]:
    """Return (opportunity or None, reasons it was rejected). With short_history, items with at least
    SHORT_HISTORY_DAYS (but fewer than the strategy's) days pass as provisional, at reduced confidence.
    `impact`: a market-impact model (market/impact.calibrate): resale is discounted for selling that
    many into the market, and the quantity is cut back to where profit after impact is highest.
    Falling market (GI-002): when the 14- or 30-day trend is below -15%, the resale is never above today's
    market value: the median overstates what it sells for (TAB-APPB-001: the 30-day trend alone missed a
    market falling for two weeks). Not the live price or the 7-day trend: one day's dip, the very listings a
    flip buys, moves both. A row always meets the strategy's minimum return after market impact
    (TAB-APPB-002).
    `undercut` (GF-04): market/selling.undercut_pressure for the item, or True to read it here from the stored
    supply flow. None/False (the default): the fixed queue, every number as before, with `days_basis`
    "fixed_queue" and the caveat `undercut_unmodelled`. Known pressure lengthens the days to sell (never
    shortens) and so can shrink the quantity or reject the row. The cheap units this flip buys are themselves
    "new stock below the old cheapest price": they are taken out of the measured inflow first (you remove them
    by buying), so a flip is not penalised for its own bargain.
    `capital_rate`: realised_capital_rate(...) (your own return per gold-day); without it opportunity_cost is
    None with the reason. It is reported next to the profit, never taken off it.
    `slow_decline`: market/watch.item_slow_decline(...) for the item (read by the caller only when
    needs_slow_decline(a)). Declining: the resale is capped at today's market value, as by the -15% rule. None
    (the default, or no verdict): the -15% rule alone, as before."""
    why: list[str] = []
    if not a.live or a.observed_at is None:
        return None, ["no current price"]
    full = max(strategy.min_history_days, MIN_MEDIAN_DAYS)
    need = max(min(strategy.min_history_days, SHORT_HISTORY_DAYS), MIN_MEDIAN_DAYS) if short_history else full
    # days_of_history counts the days inside the 30-day window the median is taken over (GB-001)
    if a.hist_median_30d is None or a.days_of_history < need:
        return None, [f"needs {need}+ days of history (have {a.days_of_history})"]
    provisional = a.days_of_history < full
    conf = a.confidence * (a.days_of_history / full if provisional else 1)
    from ..market.demand import sizing as _sizing
    # the gate tests the scaled confidence the row reports (GB-017), against the lowered short-history threshold
    why = strategy_gate(strategy, volatility=a.volatility_30d, confidence=conf,
                        manipulation=any(f.code == "possible_manipulation" for f in a.flags),
                        demand_known=a.demand.get("units_per_day") is not None,
                        demand_positive=(_sizing(a.demand) or 0) > 0, provisional=provisional)
    if why:
        return None, why
    resale = a.hist_median_30d
    # falling market: don't assume recovery. Not the live price alone: a flip's cheap listings are the dip it buys
    falling = [k for k in ("14d", "30d") if a.trends.get(k) is not None and a.trends[k] < -0.15]
    # a slow, steady fall (market/watch.slow_decline: Theil-Sen slope -0.4%/day or worse over 8-14 days) is not a
    # dip either, even when the 30-day line is above -15%. The caller reads it (watch.item_slow_decline) only for
    # rows where needs_slow_decline(a) is true: importing market.watch here would grow the import cycle.
    slow = slow_decline if SLOW_DECLINE_CAP and not falling and needs_slow_decline(a) else None
    if slow and slow.get("declining"):
        falling.append("slow")
    capped = bool(falling and a.market_value and a.market_value < resale)
    if capped:
        resale = int(a.market_value or resale)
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
    # undercut pressure (GF-04): new stock posted below the cheapest price is served before the queue and you
    from ..market.selling import undercut_pressure, undercut_rate
    if undercut is True:
        try:
            undercut = undercut_pressure(repo, a.market_id, a.item_key, a.observed_at)
        except Exception as exc:  # noqa: BLE001 - an optional correction must never drop the row: fixed queue, said so
            undercut = {"known": False, "per_day": None, "reason": f"supply flow unreadable ({type(exc).__name__})"}
    if isinstance(undercut, dict) and undercut.get("known") and undercut.get("per_day") and undercut.get("hours"):
        # the units at or below buy_below are part of that inflow and leave the book when you buy them
        span_d = undercut["hours"] / 24
        own = min(float(pool), undercut["per_day"] * span_d)
        left = max(0.0, undercut["per_day"] - own / span_d)
        undercut = {**undercut, "per_day": round(left, 2), "excluded_own_purchase_units": round(own, 1),
                    "basis": undercut.get("basis", "") + f"; less the {own:g} cheap unit(s) this flip buys = "
                                                         f"~{left:.3g} units/day"}
    uc = undercut_rate(demand, undercut if isinstance(undercut, dict) else None)
    demand_q = uc["rate"] or demand                      # the rate left for the queue (= demand when unmodelled)

    def _days(n: int) -> float:
        return round(days_to_sell(n, ahead_fixed + pool - n, demand_q, capture), 1)
    days = _days(units)
    if days > horizon:
        # scale down to what can sell in time (GI-013: Q capped at demand x horizon, behind the cheaper stock)
        max_units = max_units_within(horizon, demand_q, capture, ahead_fixed, pool)
        if max_units <= 0:
            return None, [f"demand too low to sell within {horizon:g} days ({below} units listed below the resale "
                          f"price, ~{demand:g} sold/day"
                          + (f", ~{uc['undercut_per_day']:g}/day newly posted below the cheapest price"
                             if uc["days_basis"] == "undercut_adjusted" else "") + ")"]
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
        for n in steps:                       # the size where profit after impact is highest, at the min return
            c = _take_cheapest(listings, buy_below, n)[1]
            pr = resale * n * (1 - (discount(impact["k"], n, v, window) or 0)) * (1 - cut_rate) - c
            if c and pr / c < strategy.min_roi:
                continue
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
    if roi < strategy.min_roi:
        return None, [f"return {roi:.0%} under this strategy's minimum {strategy.min_roi:.0%}"
                      + (" after market impact" if imp_pct else "")]
    if roi > SUSPECT_ROI:
        sus = []
        if a.days_of_history < 7:
            sus.append(f"only {a.days_of_history} day(s) of history in 30")
        if (a.listings or 0) <= 3:
            sus.append(f"only {a.listings or 0} listing(s)")
        if a.market_value and resale > SUSPECT_MEDIAN_RATIO * a.market_value:
            sus.append(f"the resale price is {resale / a.market_value:.1f}x today's market value {a.market_value}c")
        if sus:
            return None, [f"price not trusted ({roi:.0%} return): " + "; ".join(sus)]
    expl = [
        f"Current listings at or below {buy_below}c: {units} units for {cost}c total.",
        (f"Resale {resale}c: today's market value, not the 30-day median {a.hist_median_30d}c: the price is falling "
         f"({', '.join(f'{k} trend {a.trends[k]:.0%}' if k != 'slow' else (slow or {}).get('why') or 'slow decline' for k in falling)}), so the median overstates what it sells for "
         "now." if capped else
         f"Resale anchored to the 30-day median {a.hist_median_30d}c ({a.days_of_history} days of data"
         + (f", {a.history_sources['auctionhouse.fyi']} from auctionhouse.fyi" if a.history_sources.get("auctionhouse.fyi") else "")
         + "), not today's price."),
        f"After the {cut_rate:.0%} AH cut ({cut}c), expected profit {profit}c (ROI {roi:.0%}).",
    ]
    if provisional:
        expl.insert(0, f"PROVISIONAL: only {a.days_of_history} days of history; this strategy normally needs "
                       f"{full}. A short-lived dip or spike can look like a bargain, so check "
                       f"the price chart before buying. Confidence scaled down to {conf:.2f}.")
    expl.append(f"Estimated {days} day(s) to sell"
                + (f" ({cheaper} units listed below the resale price sell first, then your {units})" if cheaper else "")
                + f", assuming you capture {capture:.0%} of estimated demand "
                + ("(your measured share) " if (a.demand.get("share_basis") or {}).get("source") == "yours" else "")
                + f"({demand} units/day, {a.demand['method']}).")
    if imp_basis:
        expl.append(f"Market impact: {imp_basis} = {imp_cost}c off the resale, included above.")
    caveats = list(uc["caveats"])
    adjusted = uc["days_basis"] == "undercut_adjusted"
    days_fixed = round(days_to_sell(units, cheaper, demand, capture) or 0.0, 1)
    if adjusted:
        expl.append(f"Days to sell allow for undercutting: {uc['undercut']['basis']}; without it {days_fixed} day(s).")
    if imp_pct is None:
        # unknown is not "no impact": say so (GF-13). impact_cost stays 0 because nothing was taken off.
        caveats.append({"code": "impact_unmodelled", "text": "market impact not estimated (no sales rate or no "
                        "impact model): the resale price is not discounted for the quantity you sell"})
    oc = opportunity_cost(cost, days, capital_rate)
    return FlipOpportunity(
        a.market_id, a.item_key, a.name, strategy.name, buy_below, units, cost, resale, cut, profit,
        round(profit / gross, 4), round(roi, 4), days, _liquidity(a), "high" if provisional else _risk(a),
        round(conf, 3), a.observed_at, expl,
        ["deposit excluded (formula unverified)", "resale price may not hold if many sellers react",
         "demand is an estimate from snapshots (see its range and trust label)"]
        + ([f"30-day median taken from only {a.days_of_history} days"] if provisional else []), provisional,
        round(imp_pct, 4) if imp_pct is not None else None, imp_cost, imp_basis, cheaper, horizon,
        _tiers(listings, buy_below, units),
        days_basis=uc["days_basis"], days_fixed_queue=days_fixed, undercut_per_day=uc["undercut_per_day"],
        caveats=caveats, opportunity_cost=oc["opportunity_cost"], opportunity_cost_basis=oc["basis"],
        profit_after_opportunity_cost=(profit - oc["opportunity_cost"]) if oc["opportunity_cost"] is not None
        else None), []


def _tiers(listings, limit_price: int, max_units: int) -> list[tuple[int, int]]:
    """The (unit price, qty) the flip buys, cheapest first: what _take_cheapest walks (GB-063)."""
    out: list[tuple[int, int]] = []
    left = max_units
    for l in listings:
        if l.unit > limit_price or left <= 0:
            break
        take = min(l.quantity, left)
        out.append((l.unit, take))
        left -= take
    return out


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
    if ratio <= 0.8 and a.days_of_history >= 14 and (t30 is None or t30 > -0.1) \
            and (1 if a.volatility_30d is None else a.volatility_30d) < 0.3:   # 0.0 is known-flat, not unknown (GB-062)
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
        units, cost = _fill(o, budget)
        if units <= 0:
            continue
        # revenue after the cut is the same for every unit; the cheapest units carry the most profit (GB-063)
        net_rev_unit = (o.expected_net_profit + o.acquisition_cost) / o.units_available
        profit = round(net_rev_unit * units - cost)
        if profit < rules.min_profit:
            continue
        out.append(Allocation(o.item_key, o.market_id, units, cost, profit, o.roi, o.risk))
        left -= cost
    return out, {"investable": investable, "allocated": investable - left, "unallocated": left,
                 "per_item_cap": per_item, "reserve_kept": rules.reserve,
                 "expected_profit": sum(a.expected_profit for a in out)}


def _fill(o: FlipOpportunity, budget: float) -> tuple[int, int]:
    """Units and cost a budget buys, walking the opportunity's listings cheapest first (GB-063). Without
    tiers (older callers), the lot's average unit cost, as before."""
    if o.tiers:
        units = cost = 0
        for price, qty in sorted(o.tiers):
            if units >= o.units_available:
                break
            take = min(qty, o.units_available - units, int((budget - cost) // price) if price > 0 else qty)
            if take <= 0:
                break
            units += take
            cost += take * price
        return units, cost
    unit = o.acquisition_cost / o.units_available
    units = min(o.units_available, int(budget // unit)) if unit > 0 else 0
    return units, round(unit * units)


# ── alerts ─────────────────────────────────────────────────────────────────
def check_alerts(repo: SQLiteRepository, history: HistoryService, now: int, *, record: bool = True) -> list[dict]:
    """Trigger alerts only on *live* prices; stale data never fires an alert. record=False: only read (no
    last_triggered_at update): a page view must never write, because a write waits for every background writer
    (0.26.0: the Trading Desk timed out behind imports). The alert workers record."""
    import contextlib
    from ..market.prefetch import scope
    fired: list[dict] = []
    alerts = repo.query("SELECT * FROM price_alert WHERE active=1")
    by_house: dict = {}
    for al in alerts:
        by_house.setdefault(al["market_id"], []).append(al["item_key"])
    with contextlib.ExitStack() as houses:
        for m, keys in by_house.items():         # each house's alert items in a few bulk reads (market/prefetch.py)
            houses.enter_context(scope(repo, m, keys, now))
        _check(repo, history, now, alerts, record, fired)
    if record:
        repo.commit()
    return fired


def _check(repo: SQLiteRepository, history: HistoryService, now: int, alerts: list, record: bool, fired: list) -> None:
    for al in alerts:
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
            if record:
                repo.conn.execute("UPDATE price_alert SET last_triggered_at=?, last_value=? WHERE alert_id=?",
                                  (now, value, al["alert_id"]))
            fired.append({**al, "value": value, "observed_at": pv.observed_at, "source": pv.source, **extra})

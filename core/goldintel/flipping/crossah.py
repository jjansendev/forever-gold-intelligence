"""Flips between the neutral auction house and a faction auction house.

Buy at one house, carry the items (bags or mail on the same character), sell at the other.
Forever has one neutral house per ruleset, reached from Gadgetzan, Booty Bay and Everlook,
with a 15% cut; faction houses keep 5% (fees.py, verified in-client).

Honest-by-construction rules:
- You can only buy what is listed NOW, so the buy side needs a current scan of that house.
- The sell price is the LOWER of the destination's current lowest listing (you match it to sell)
  and its 30-day median, so a temporary spike at the destination is never treated as the price.
- Quantity is capped by what the destination can absorb (estimated demand, otherwise half of
  what is normally listed there) so the plan doesn't flood the other market.
- Both houses are scanned at different times; prices move while you travel. Every result says
  how old each side's data is.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from ..db.repository import SQLiteRepository
from ..fees import FeeModel, ah_cut
from ..fees import cut_rate as _cut_rate
from ..market.analysis import ItemAnalysis, current_listings
from ..market.history import MIN_MEDIAN_DAYS
from ..money import format_copper as g
from .engine import _liquidity, _risk

MIN_ROI = 0.15                 # profit must be at least 15% of what you pay
MIN_HISTORY_FOR_MEDIAN = MIN_MEDIAN_DAYS   # days in the 30-day window before its median is trusted (GB-001)
SELL_HORIZON_DAYS = 3
DEMAND_SHARE = 0.25            # share of estimated destination demand you can expect to capture


@dataclass
class CrossFlip:
    item_key: str
    name: str | None
    direction: str               # e.g. "neutral -> alliance"
    buy_market: str
    sell_market: str
    buy_below: int               # highest unit price worth paying at the buy house
    units: int
    cost: int
    sell_unit: int
    sell_basis: str
    cut_rate: float
    cut_total: int
    profit: int
    profit_per_unit: int
    roi: float
    risk: str
    liquidity: str
    confidence: float
    buy_observed_at: int | None
    sell_observed_at: int | None
    explanation: list[str]
    assumptions: list[str]
    units_max: int = 0                   # what the destination can absorb, ignoring your capital
    limited_by: str = "demand"           # capital | demand | listings: what set `units`
    tiers: list | None = None            # [(unit price, qty)] worth buying, up to units_max (for capital plans)
    sell_demand: dict | None = None      # demand marker at the house you sell to
    buy_demand: dict | None = None       # ... and at the house you buy from (how fast cheap stock refills)
    impact_pct: float | None = None      # market impact at the house you sell to (market/impact.py)
    impact_cost: int = 0                 # gold that discount costs on these units
    impact_basis: str | None = None
    impact: dict | None = None           # {"k", "source", "v", "days", "units_best"}: for the capital plan
    sell_cheaper: int | None = None      # units listed below your sell price at the house you sell to
    theoretical: bool = False            # no demand evidence: the quantity is a guess, not sized on sales (GI-013)
    horizon_days: float | None = None    # the days of demand the quantity was sized on

    def to_dict(self) -> dict:
        return self.__dict__.copy()


SUSPECT_ROI = 3.0
DEMAND_LABELS = {"lifecycle_v2": "Blizzard snapshots: bought-out units and listings gone before they could expire",
                 "removed_early_upper_bound": "Blizzard API: listings removed early (sold or cancelled)",
                 "scan_churn_upper_bound": "your scans: listings gone between scans (sold, cancelled or relisted)",
                 "external_house": "external: TSM via Umbral (house): sales TSM users recorded at this house"}


def demand_marker(a: ItemAnalysis, units: int | None = None, cheaper: int = 0, undercut: dict | None = None) -> dict:
    """A compact demand marker: level, estimated units/day (upper bound), how it was measured and,
    for a planned quantity, roughly how many days selling it would take.
    `undercut` (GF-04): market/selling.undercut_pressure for the item at this house. Known: the days allow for new
    stock posted below the cheapest price (never shorter); otherwise the fixed-queue days, unchanged, with
    `days_basis` "fixed_queue" and the caveat `undercut_unmodelled`."""
    d = a.demand or {}
    upd = d.get("units_per_day")
    if upd is None:
        return {"level": "unknown", "units_per_day": None, "method": None,
                "note": d.get("caveat") or "no demand estimate", "days_to_sell": None,
                "units_listed": a.units, "typical_listed": a.supply_units_typical}
    from ..market.demand import level as dlevel
    from ..market.demand import sizing
    level = dlevel(d)
    sz = sizing(d) or 0          # allow-zero: a rate, not money; 0 = no sales rate -> days None, sizing None below
    from ..market.demand import share as dshare
    from ..market.expiry import days_to_sell_detail
    det = days_to_sell_detail(units, cheaper or 0, sz, dshare(d), undercut) if units else None  # cheaper stock first (GI-046)
    dts = det["days"] if det else None
    days = round(dts, 1) if dts is not None else None
    return {"level": level, "units_per_day": upd, "lo80": d.get("lo80"), "hi80": d.get("hi80"),
            "sizing_per_day": sz or None,
            "trust": d.get("label"), "coverage": d.get("coverage"), "method": DEMAND_LABELS.get(d.get("method"), d.get("method")),
            "note": d.get("caveat"), "days_to_sell": days, "span_days": d.get("span_days"),
            "share": dshare(d), "share_basis": d.get("share_basis"),
            "days_basis": det["days_basis"] if det else None, "days_caveats": det["caveats"] if det else [],
            "units_listed": a.units, "typical_listed": a.supply_units_typical, **_xs_marker(d)}


def _xs_marker(d: dict) -> dict:
    """With TSM's figures in the estimate (market/demand external layer): the compact marker, what the layer did
    and its caveat codes, for the marker's "ext" tag and credit. {} otherwise (no key changes with sources off)."""
    from ..market.demand import external_keys
    out = external_keys(d)
    if out:
        ec = d.get("external_check") or {}
        out.update(external_use=d.get("external_use"), before_external=d.get("before_external"),
                   external_check={k: ec.get(k) for k in ("flag", "ratio", "region_sold_per_day", "text")} if ec else None,
                   external_house_check=d.get("external_house_check"), own_floor=d.get("own_floor"),
                   caveats=[c.get("code") for c in d.get("caveats") or [] if isinstance(c, dict)])
    return out


def evaluate_cross(repo: SQLiteRepository, buy: ItemAnalysis, sell: ItemAnalysis, *, buy_faction: str,
                   sell_faction: str, sell_house_type: str, fee_model: FeeModel, now: int,
                   min_roi: float = MIN_ROI, capital: int | None = None,
                   impact: dict | None = None) -> tuple[CrossFlip | None, list[str]]:
    """Return (opportunity or None, reasons it was rejected). With `capital` (copper), the units are
    what that much gold actually buys, walking the cheapest listings first. `impact`: the market-impact
    model of the house you sell to (market/impact.calibrate): resale there is discounted for selling
    that many into its sales over SELL_HORIZON_DAYS, and the quantity is cut back to the most
    profitable size."""
    bname, sname = buy_faction.capitalize(), sell_faction.capitalize()
    if not buy.live or buy.observed_at is None:
        return None, [f"no current scan of the {bname} house"]
    candidates = []
    # the cheapest listing that isn't an excluded low outlier: a junk 1c listing is not a price you must match
    # (GB-060); the raw minimum when the analysis has no screened one
    sell_min: int | None = sell.current_min_kept or sell.current_min
    if sell.live and sell_min:
        candidates.append((sell_min, f"matches the current lowest listing at the {sname} house"
                           + (f" (a {sell.current_min}c listing excluded as an outlier)"
                              if sell.current_min and sell_min != sell.current_min else "")))
    if sell.hist_median_30d and sell.days_of_history >= MIN_HISTORY_FOR_MEDIAN:
        candidates.append((sell.hist_median_30d, f"{sname} house 30-day median ({sell.days_of_history} days of data)"))
    if not candidates:
        return None, [f"no current or historical price at the {sname} house"]
    if any(f.code == "possible_manipulation" for f in sell.flags):
        return None, [f"possible manipulation at the {sname} house"]
    if len(candidates) == 1 and sell.days_of_history < MIN_HISTORY_FOR_MEDIAN and (sell.listings or 0) <= 2:
        # price safeguard: one or two listings and no history means nothing confirms the sell price
        return None, [f"sell price not verified: only {sell.listings or 0} listing(s) and too little history at the {sname} house"]
    sell_unit, basis = min(candidates, key=lambda c: c[0])

    cut_rate = _cut_rate(sell_house_type, fee_model)
    net_unit = sell_unit * (1 - cut_rate)
    buy_below = math.floor(net_unit / (1 + min_roi))
    listings = sorted(current_listings(repo, buy.market_id, buy.item_key, buy.observed_at), key=lambda l: l.unit)
    if not listings or listings[0].unit > buy_below:
        cheapest = listings[0].unit if listings else None
        return None, [f"not cheap enough at the {bname} house"
                      + (f" (cheapest {cheapest}c, needs {buy_below}c or less)" if cheapest else "")]

    from ..market.demand import sizing
    demand = sizing(sell.demand)
    ahead = _cheaper(repo, sell, sell_unit) or 0          # listed below your sell price there: sells first (GI-046)
    theoretical = False
    if demand:
        from ..market.demand import share as dshare
        capture = dshare(sell.demand)
        # days(n) = ahead/V + n/(V x share) <= horizon  ->  n <= share x (V x horizon - ahead)
        cap = int(capture * max(0.0, demand * SELL_HORIZON_DAYS - ahead) + 1e-9)
        cap_note = (f"capped at {cap} units: {capture:.0%} of estimated sales at the {sname} house "
                    f"({demand}/day, the low end of the estimate) over {SELL_HORIZON_DAYS} days"
                    + (f", after the {ahead} listed cheaper there" if ahead else ""))
    elif (sell.demand or {}).get("units_per_day") is not None:
        return None, [f"no sales seen at the {sname} house (demand estimate 0)"]
    else:
        theoretical = True                                  # GI-013: no demand evidence: labelled, not an expectation
        typical = sell.supply_units_typical or sell.units or 0
        cap = int(typical * 0.5)
        cap_note = (f"capped at {cap} units: half of what is normally listed at the {sname} house "
                    "(no demand estimate available: theoretical)")
    if cap <= 0:
        return None, [f"too little trade at the {sname} house to sell into"]

    tiers, avail = [], 0
    for l in listings:
        if l.unit > buy_below or avail >= cap:
            break
        take = min(l.quantity, cap - avail)
        tiers.append((l.unit, take))
        avail += take
    units = cost = 0
    for unit, qty in tiers:
        take = qty if capital is None else min(qty, (capital - cost) // unit)
        units += take
        cost += take * unit
        if take < qty:
            break
    if units == 0:
        return None, [f"your capital doesn't cover one unit at the {bname} house (cheapest {g(tiers[0][0])})"]
    limited_by = ("capital" if units < avail else "demand" if avail >= cap else "listings")
    imp_pct, imp_cost, imp_basis, imp_info = None, 0, None, None
    v_sell = (sell.demand or {}).get("units_per_day")
    if impact and v_sell:
        from ..market.impact import discount

        def cost_of(n: int) -> int:
            c = left = 0
            left = n
            for unit, qty in tiers:
                if left <= 0:
                    break
                t = min(qty, left)
                c += t * unit
                left -= t
            return c

        def best_size(limit: int) -> int:
            best = (None, 0)
            for n in sorted({max(1, round(limit * i / 40)) for i in range(1, 41)}):
                gr = sell_unit * n * (1 - (discount(impact["k"], n, v_sell, SELL_HORIZON_DAYS) or 0))
                pr = gr - math.ceil(gr * cut_rate) - cost_of(n)
                if best[0] is None or pr > best[0]:
                    best = (pr, n)
            return best[1] or limit

        n_all = best_size(avail)                    # ignoring your capital (for the spending plan)
        n_best = min(units, n_all) if units >= n_all else best_size(units)
        if n_best < units:
            units, cost = n_best, cost_of(n_best)
            limited_by = "impact"
        imp_pct = discount(impact["k"], units, v_sell, SELL_HORIZON_DAYS) or 0.0
        imp_cost = round(sell_unit * units * imp_pct)
        imp_basis = (f"selling {units} into ~{v_sell:g}/day at the {sname} house over {SELL_HORIZON_DAYS} day(s): "
                     f"~{imp_pct:.0%} below the sell price (k {impact['k']}, {impact['source']}); an estimate")
        imp_info = {"k": impact["k"], "source": impact["source"], "v": v_sell, "days": SELL_HORIZON_DAYS,
                    "units_best": n_all}
    gross = round(sell_unit * units * (1 - (imp_pct or 0)))
    cut, _ = ah_cut(gross, sell_house_type, fee_model)
    profit = gross - cut - cost
    if profit <= 0 or cost <= 0:
        return None, ["no profit after the AH cut" + (" and market impact" if imp_pct else "")]
    roi = profit / cost
    # Too good to be true: a return over 300% needs a sell price the other house has held for a week
    # and isn't just a couple of listings (junk listings at 10,000x made the top of the list)
    if roi > SUSPECT_ROI:
        why = []
        if sell.days_of_history < 7:
            why.append(f"only {sell.days_of_history} day(s) of history at the {sname} house")
        if (sell.listings or 0) <= 3:
            why.append(f"only {sell.listings or 0} listing(s) there")
        if buy.hist_median_30d and sell_unit > 20 * buy.hist_median_30d:
            why.append(f"{sell_unit / buy.hist_median_30d:.0f}x its usual price at the {bname} house")
        if why:
            return None, [f"price not trusted ({roi:.0%} return): " + "; ".join(why)]

    def age(ts):
        return f"{max(0, (now - ts) // 3_600_000)}h" if ts else "n/a"
    expl = [
        f"Buy {units} at the {bname} house at {g(buy_below)} each or less: {g(cost)} total "
        f"(scan {age(buy.observed_at)} old).",
        f"Sell at the {sname} house for {g(sell_unit)} each: {basis}.",
        f"After the {cut_rate:.0%} {sname} AH cut ({g(cut)}): profit {g(profit)}, ROI {roi:.0%}.",
        cap_note[0].upper() + cap_note[1:] + ".",
    ]
    if limited_by == "capital":
        expl.insert(1, f"Your capital ({g(capital)}) buys {units} of the {avail} worth buying "
                       f"({g(sum(u * q for u, q in tiers))} for all {avail}).")
    elif limited_by == "listings":
        expl.insert(1, f"Only {avail} are listed at or below {g(buy_below)}.")
    elif limited_by == "impact":
        expl.insert(1, f"Cut back to {units} of the {avail} worth buying: past that, the lower price selling more "
                       f"at the {sname} house would fetch (market impact) costs more than the extra units make.")
    if imp_basis:
        expl.append(f"Market impact: {imp_basis} = {g(imp_cost)} off the resale, included above.")
    conf = min(buy.confidence, sell.confidence)
    assumptions = [
        "prices can move while you travel between houses; recheck before buying",
        "deposit excluded (formula unverified)",
        f"the {sname} price assumes you match the lowest listing; other sellers may undercut",
    ]
    if not sell.live:
        assumptions.append(f"no current scan of the {sname} house; sell price is its 30-day median")
        conf = round(conf * 0.7, 3)
    if theoretical:
        assumptions.append(f"theoretical: no demand evidence at the {sname} house; nothing says {units} will sell")
    sd, bd = demand_marker(sell, units, ahead), demand_marker(buy)
    if sd["days_to_sell"] is not None:
        expl.append(f"Demand at the {sname} house: {sd['level']} (~{sd['units_per_day']}/day, range {sd.get('lo80')}-{sd.get('hi80')}, {sd.get('trust')}); "
                    f"selling {units} at {sd['share']:.0%} of that takes about {sd['days_to_sell']} day(s).")
    elif sd["level"] == "none seen":
        expl.append(f"Demand at the {sname} house: none seen — no listings of this item disappeared over "
                    f"{sd.get('span_days')} day(s) of data there, so it may sell slowly or not at all.")
        conf = round(conf * 0.7, 3)
    else:
        expl.append(f"Demand at the {sname} house: unknown ({sd['note']}).")
    return CrossFlip(buy.item_key, buy.name, f"{buy_faction} -> {sell_faction}", buy.market_id, sell.market_id, buy_below,
                     units, cost, sell_unit, basis, cut_rate, cut, profit, profit // units, round(roi, 4),
                     _risk(sell), _liquidity(sell), round(conf, 3), buy.observed_at, sell.observed_at,
                     expl, assumptions, avail, limited_by, tiers, sd, bd,
                     round(imp_pct, 4) if imp_pct is not None else None, imp_cost, imp_basis, imp_info,
                     _cheaper(repo, sell, sell_unit), theoretical, SELL_HORIZON_DAYS), []


def _cheaper(repo, sell: ItemAnalysis, price: int) -> int | None:
    """Units listed below `price` at the house you sell to (latest scan), for the deposit estimate."""
    if not sell.live or sell.observed_at is None:
        return None
    from ..market.expiry import cheaper_units
    return cheaper_units(current_listings(repo, sell.market_id, sell.item_key, sell.observed_at), price)


def plan_capital(opps: list[dict], capital: int, max_share: float = 1.0) -> dict:
    """Split `capital` across flips, buying the units with the best return per gold first
    (cheapest listings of the best-margin items), at most `max_share` of capital per item.
    Each unit's return: sell price after the cut minus what that unit costs."""
    per_item_cap = int(capital * max_share)
    # market impact: never more of an item than the size where its profit after impact is highest
    unit_cap = {i: (o.get("impact") or {}).get("units_best") for i, o in enumerate(opps)}
    units = []
    for i, o in enumerate(opps):
        net = o["sell_unit"] * (1 - o["cut_rate"])
        for unit, qty in o.get("tiers") or []:
            if net > unit:
                units.append(((net - unit) / unit, i, unit, qty))
    units.sort(key=lambda u: -u[0])
    left, spent_item, plan = capital, {}, {}
    for _, i, unit, qty in units:
        room = min(left, per_item_cap - spent_item.get(i, 0))
        take = min(qty, room // unit)
        if unit_cap.get(i):
            take = min(take, unit_cap[i] - plan.get(i, {}).get("units", 0))
        if take <= 0:
            continue
        p = plan.setdefault(i, {"units": 0, "cost": 0, "max_unit": 0})
        p["max_unit"] = max(p["max_unit"], unit)
        p["units"] += take
        p["cost"] += take * unit
        spent_item[i] = spent_item.get(i, 0) + take * unit
        left -= take * unit
        if left < min((u[2] for u in units), default=1):
            break
    rows = []
    for i, p in plan.items():
        o = opps[i]
        imp = _plan_impact(o, p["units"])
        gross = round(o["sell_unit"] * p["units"] * (1 - (imp["pct"] or 0)))
        cut = math.ceil(gross * o["cut_rate"])
        rows.append({"item_key": o["item_key"], "name": o["name"], "direction": o["direction"],
                     "units": p["units"], "cost": p["cost"], "sell_unit": o["sell_unit"], "cut_total": cut,
                     "profit": gross - cut - p["cost"], "roi": round((gross - cut - p["cost"]) / p["cost"], 4),
                     "max_buy": p["max_unit"], "impact_pct": imp["pct"], "impact_cost": imp["cost"],
                     # unknown impact is not "no impact": impact_cost 0 means nothing was taken off (GF-13)
                     "impact_known": imp["pct"] is not None, "impact_basis": imp["basis"],
                     "sell_demand": o.get("sell_demand")})
    rows.sort(key=lambda r: -r["profit"])
    spent = capital - left
    return {"capital": capital, "spent": spent, "left": left, "max_share": max_share,
            "profit": sum(r["profit"] for r in rows), "rows": rows}



def _plan_impact(o: dict, units: int) -> dict:
    """Market impact of selling `units` of a Neutral/Faction row at its destination (as in evaluate_cross)."""
    m = o.get("impact")
    if not m or not m.get("v"):
        return {"pct": None, "cost": 0, "basis": o.get("impact_basis") or "no sales estimate: impact not estimated"}
    from ..market.impact import discount
    d = discount(m["k"], units, m["v"], m["days"]) or 0.0
    return {"pct": round(d, 4), "cost": round(o["sell_unit"] * units * d),
            "basis": (f"selling {units} into ~{m['v']:g}/day over {m['days']} day(s): ~{d:.0%} below the sell price "
                      f"(k {m['k']}, {m['source']}); an estimate")}

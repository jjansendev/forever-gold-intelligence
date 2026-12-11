"""Spend a materials budget on crafting: how many of which crafts, and what to buy.

Starting from the profitable, fully priced recipes on the Crafting Profits page, the plan adds one
craft at a time, always the one that returns the most per gold spent next, until the budget is
used. Each craft's materials are bought from the real listings, cheapest first, so a big order pays
the higher listings once the cheap ones are gone (shared between recipes that use the same
material). It stops adding crafts of a recipe:
  - once you'd make more than the market takes in `sell_days` (a quarter of the estimated units sold
    per day, which is an upper bound; 3 crafts when demand is unknown),
  - at `max_crafts` crafts of one recipe, if you set it (how many you're willing to make and sell),
  - when that recipe would take more than `max_share` of the budget,
  - when the next craft wouldn't make money at the prices it now has to pay,
  - when a material runs out of listings.
Materials you already hold (bags, bank, mail) are taken off the shopping list. Vendor materials
are bought from the vendor at their price; a material with no listing right now is left out (the
recipe isn't planned: "re-scan") unless you opt in with `include_unlisted`, and then it is costed at the
price the page used (max(median, last seen): market/quote.py) and flagged (GI-002). Recipes that need a part you craft yourself are left out (make the
part first). Each further craft is valued after the market impact of selling that many more
(market/impact.py, shown per line), at the shrunk sell price when the output has little history
here (crafting/safeguards.py), and thin or unknown demand borrows from the other houses
(market/shrinkage.py). Everything is an estimate built from the latest scan.
"""
from __future__ import annotations

import math

from ..market.analysis import analyse_item, current_listings
from ..models import make_item_key

UNKNOWN_DEMAND_CRAFTS = 3
MAX_PLAN_STEPS = 20_000       # crafts the planner allocates one at a time; stopping there is reported (GB-188)
SHARE_OF_DEMAND = 0.25


class _Ladder:
    """A material's current listings, used cheapest first across the whole plan."""
    def __init__(self, listings, fallback_unit: int | None, vendor: bool, allow_unlisted: bool = True) -> None:
        self.rungs = [[l.unit, l.quantity] for l in sorted(listings, key=lambda l: l.unit) if l.unit and l.quantity]
        self.fallback = fallback_unit
        self.vendor = vendor
        self.unlisted = not vendor and not self.rungs
        self.allow_unlisted = allow_unlisted
        self.top = 0

    def quote(self, qty: int) -> tuple[int | None, int]:
        """(cost of the next qty units, highest unit price) without buying them; None if not enough."""
        if self.unlisted and not self.allow_unlisted:
            return None, 0
        if self.vendor or self.unlisted:
            return (None, 0) if self.fallback is None else (self.fallback * qty, self.fallback)
        left, cost, top = qty, 0, 0
        for unit, have in self.rungs:
            if left <= 0:
                break
            take = min(left, have)
            cost += take * unit
            top = unit
            left -= take
        return (None, 0) if left > 0 else (cost, top)

    def take(self, qty: int) -> None:
        if self.vendor or self.unlisted:
            self.top = max(self.top, self.fallback or 0)
            return
        left = qty
        for rung in self.rungs:
            if left <= 0:
                break
            t = min(left, rung[1])
            rung[1] -= t
            left -= t
            if t:
                self.top = max(self.top, rung[0])
        self.rungs = [r for r in self.rungs if r[1] > 0]


def plan(repo, history, market_id: str, now: int, ranked: list[dict], budget: int, *, sell_days: int = 3,
         max_share: float = 0.5, held: dict[int, int] | None = None, names: dict | None = None,
         max_crafts: int | None = None, include_unverified: bool = False,
         exclude: set[int] | None = None, prefer: set[int] | None = None, impact: dict | None = None,
         deposit_risk=None, include_unlisted: bool = False) -> dict:
    """`exclude`: recipes you took out of the plan. `prefer`: recipes you swapped in; they're filled
    first (still within demand, max crafts, share and profit), and you've vouched for their price.
    `impact`: a market-impact model (market/impact.calibrate): each further craft is valued after
    the discount that selling that many more into the market costs (shown per line).
    `deposit_risk`: a market/expiry.DepositRisk: each line's expected deposit cost (lost on every expiry
    before a sale) for the units it makes, taken off its profit; without it, the Crafting page's
    per-craft estimate is used.
    `include_unlisted`: also plan crafts whose materials aren't listed now, costed at the page's price
    (flagged `not_listed_now`); off by default, since that price isn't one you can buy at (GI-002)."""
    held = dict(held or {})
    try:
        cooldowns = {r["recipe_id"]: r["cooldown_ms"] for r in repo.query(
            "SELECT recipe_id, cooldown_ms FROM recipe_catalog WHERE cooldown_ms > 0")}
    except Exception:  # noqa: BLE001 - no recipe database yet
        cooldowns = {}
    cd_limits: dict[str, str] = {}
    exclude, prefer = set(exclude or ()), set(prefer or ()) - set(exclude or ())
    pool, skipped, removed = [], [], []
    for r in ranked:
        if not r["complete"] or (r["profit"] or 0) <= 0 or not r["outputs"]:
            continue
        if r["recipe_id"] in exclude:
            removed.append({"recipe_id": r["recipe_id"], "name": r["name"]})
            continue
        blocked = [c for c in r.get("checks") or [] if c["level"] == "block"]
        if blocked and not include_unverified and r["recipe_id"] not in prefer:
            skipped.append({"recipe": r["name"], "why": "price not verified: " + blocked[0]["detail"], "check": True})
            continue
        if any(x["method"] == "crafted_cost" for x in r["reagents"]):
            skipped.append({"recipe": r["name"], "why": "needs a part you craft yourself: craft the part first"})
            continue
        net_per_craft = sum(o["net"] or 0 for o in r["outputs"])
        # thin history here: sell at the price borrowed evidence supports (crafting/safeguards.py)
        vf = min((c.get("value_factor", 1.0) for c in r.get("checks") or [] if c.get("value_factor")), default=1.0)
        if r.get("shrink"):
            # the Crafting page already valued the output at the shrunk price: same number here
            # (a recipe you swapped in is sold at the price you vouched for: the raw one)
            if r["recipe_id"] in prefer:
                net_per_craft = sum((o.get("raw_net", o["net"]) or 0) for o in r["outputs"])
        elif r["recipe_id"] not in prefer:
            net_per_craft *= vf
        dep1 = ((r.get("deposit_risk") or {}).get("cost") or 0) if (r.get("deposit_risk") or {}).get("known") else 0
        out_qty = r["outputs"][0]["expected_qty"] or 1
        d = r.get("demand_sizing", r["liquidity_units_per_day"])   # low end of the estimate
        v_mean = r["liquidity_units_per_day"]
        shrunk = r.get("demand_shrunk") or {}
        if (not d or d < 1) and shrunk.get("lo80"):                # thin here: borrowed from other houses
            d, v_mean = max(d or 0, shrunk["lo80"]), shrunk.get("units_per_day") or v_mean
        ahead = (r.get("deposit_risk") or {}).get("cheaper") or 0     # listed below your price: sells first (GI-046)
        cap = (max(1, math.floor((r.get("demand_share") or SHARE_OF_DEMAND) * max(0.0, d * sell_days - ahead) / out_qty))
               if d else UNKNOWN_DEMAND_CRAFTS)
        by_you = bool(max_crafts and cap > max_crafts)
        if by_you:
            cap = max_crafts                         # your limit: how many you're willing to make and sell
        cd = cooldowns.get(r["recipe_id"])
        if cd and cd >= 60_000:                      # transmutes, Mooncloth: one per cooldown
            n_cd = max(1, int(sell_days * 86_400_000 // cd))
            if n_cd < cap:
                cap = n_cd
                cd_limits[r["name"]] = f"{cd / 3_600_000:g} h cooldown: {n_cd} craft(s) in {sell_days} day(s)"
        pool.append({"r": r, "net": net_per_craft, "cap": cap, "demand_known": bool(d), "by_you": by_you,
                     "crafts": 0, "spent": 0, "pref": r["recipe_id"] in prefer, "vf": vf, "v": v_mean,
                     "out_qty": out_qty, "shrunk_demand": bool(shrunk.get("lo80") and d == shrunk.get("lo80")),
                     "dep1": dep1})

    ladders: dict[int, _Ladder] = {}

    def ladder(x: dict) -> _Ladder:
        iid = x["item_id"]
        if iid not in ladders:
            vendor = (x["method"] or "").startswith("vendor")
            listings = []
            if not vendor:
                a = analyse_item(repo, history, market_id, make_item_key(iid), now)
                if a.live and a.observed_at:
                    listings = current_listings(repo, market_id, make_item_key(iid), a.observed_at)
            ladders[iid] = _Ladder(listings, x["unit_cost"], vendor, include_unlisted)
        return ladders[iid]

    left, steps, limited = budget, 0, {}
    limited.update(cd_limits)
    per_cap = budget * max_share
    step_capped = False
    while True:
        if steps >= MAX_PLAN_STEPS:
            step_capped = True               # GB-188: never silent: the plan says it stopped here
            break
        steps += 1
        best = None
        for p in pool:
            if p["crafts"] >= p["cap"]:
                continue
            cost, ok = 0, True
            for x in p["r"]["reagents"]:
                lad = ladder(x)
                c, _ = lad.quote(x["quantity"])
                if c is None:
                    ok = False
                    limited[p["r"]["name"]] = ("a material isn't listed now (its price isn't current): re-scan the AH"
                                               if lad.unlisted else "a material ran out of listings")
                    break
                cost += c
            if not ok or cost <= 0 or cost > left or p["spent"] + cost > per_cap:
                continue
            gain = (_impact_net(p, p["crafts"] + 1, impact, sell_days) - _impact_net(p, p["crafts"], impact, sell_days)
                    - cost - p["dep1"])
            if gain <= 0:
                limited.setdefault(p["r"]["name"], "the next craft wouldn't make money at the higher listings")
                continue
            rank_key = (p["pref"], gain / cost)               # swapped-in recipes first, then best return
            if best is None or rank_key > best[0]:
                best = (rank_key, p, cost)
        if best is None:
            break
        _, p, cost = best
        for x in p["r"]["reagents"]:
            ladder(x).take(x["quantity"])
        p["crafts"] += 1
        p["spent"] += cost
        left -= cost

    crafts = []
    need: dict[int, dict] = {}
    for p in pool:
        if not p["crafts"]:
            continue
        r = p["r"]
        imp = _impact_line(p, impact, sell_days)
        dr = _deposit_line(p, deposit_risk, market_id)
        st = _sell_line(p, deposit_risk, market_id, imp["taken_off"], sell_days)
        crafts.append({**({"theoretical": True} if st.get("sold_share") is None else {}), "sell_through": st,
                       "recipe_id": r["recipe_id"], "name": r["name"], "profession": r["profession"], "crafts": p["crafts"],
                       "cost": p["spent"], "net": round(p["net"] * p["crafts"]),
                       "profit": round(p["net"] * p["crafts"] - imp["taken_off"] - p["spent"] - (dr["cost"] if dr.get("known") else 0)
                                       - (st.get("lost") or 0)),
                       "deposit_risk": dr, "shrink": r.get("shrink"),
                       # the recipe row's structured caveats (crafting/profit.py), passed through unchanged; the
                       # line's own profit is "if_sold" only while its sell-through is not estimated
                       "sell_probability": r.get("sell_probability"),
                       "sell_probability_known": r.get("sell_probability_known"),
                       "recipe_profit_basis": r.get("profit_basis"), "caveats": list(r.get("caveats") or []),
                       "profit_basis": r.get("profit_basis") if st.get("sold_share") is None
                       else "after_expected_sell_through",
                       "impact_known": bool(imp.get("known")),
                       "profit_before_impact": round(p["net"] * p["crafts"] - p["spent"]), "impact": imp,
                       "value_factor": p["vf"], "demand_from_other_houses": p["shrunk_demand"],
                       "output_item": r["outputs"][0]["item_id"], "units": round(r["outputs"][0]["expected_qty"] * p["crafts"], 1),
                       "capped_by": None if p["crafts"] < p["cap"] else ("cooldown" if r["name"] in cd_limits else
                                    "your max crafts" if p["by_you"] else
                                    ("demand (borrowed from other houses)" if p["shrunk_demand"] else "demand")
                                    if p["demand_known"] else "unknown demand (3 crafts)"),
                       "checks": [c for c in r.get("checks") or [] if c["level"] != "info"],
                       "chosen": p["pref"], **_demand(r, r["outputs"][0]["expected_qty"] * p["crafts"],
                                                      (r.get("deposit_risk") or {}).get("cheaper") or 0),
                       # the recipe row's trust fields (market/quote.py), shown on the line (P3-03)
                       **{k: r.get(k) for k in ("quote", "conf", "age", "basis", "flags") if k in r}})
        for x in r["reagents"]:
            n = need.setdefault(x["item_id"], {"item_id": x["item_id"], "name": (names or {}).get(str(x["item_id"])),
                                               "need": 0, "source": "vendor" if (x["method"] or "").startswith("vendor") else "auction",
                                               "basis": x.get("basis"), "conf": x.get("conf"), "age": x.get("age"),
                                               "flags": list(x.get("flags") or [])})
            n["need"] += x["quantity"] * p["crafts"]
            n.setdefault("for", []).append({"recipe": r["name"], "crafts": p["crafts"], "qty": x["quantity"] * p["crafts"]})
    shopping = []
    for iid, n in need.items():
        have = min(held.get(iid, 0), n["need"])
        buy = n["need"] - have
        lad = ladders[iid]
        # what the units you actually buy cost: re-walk this material's listings for that many
        fresh = _Ladder([], lad.fallback, lad.vendor)
        if not lad.vendor and not lad.unlisted:
            a = analyse_item(repo, history, market_id, make_item_key(iid), now)
            fresh = _Ladder(current_listings(repo, market_id, make_item_key(iid), a.observed_at) if a.live and a.observed_at else [],
                            lad.fallback, False)
        cost, top = fresh.quote(buy) if buy else (0, 0)
        line = {**n, "have": have, "buy": buy, "est_cost": cost, "pay_up_to": top or lad.fallback,
                "not_listed_now": lad.unlisted}
        if lad.unlisted and "not_listed" not in line["flags"]:
            line["flags"] = line["flags"] + ["not_listed"]
        shopping.append(line)
    shopping.sort(key=lambda s: -(s["est_cost"] or 0))
    crafts.sort(key=lambda c: -c["profit"])
    spend = sum(s["est_cost"] or 0 for s in shopping)
    planned = {c["recipe_id"] for c in crafts}
    # what you could swap in instead: the other profitable recipes, best profit per craft first
    alternatives = sorted(({"recipe_id": p["r"]["recipe_id"], "name": p["r"]["name"], "profession": p["r"]["profession"],
                            "profit_per_craft": p["r"]["profit"],
                            "material_cost": p["r"]["material_cost"], "roi": p["r"]["roi"],
                            "checks": [c for c in p["r"].get("checks") or [] if c["level"] != "info"],
                            "why_not": limited.get(p["r"]["name"]), **_demand(p["r"], None)}
                           for p in pool if p["r"]["recipe_id"] not in planned),
                          key=lambda a: -a["profit_per_craft"])[:40]
    alternatives += [{"recipe_id": r["recipe_id"], "name": r["name"], "profession": r["profession"],
                      "profit_per_craft": r["profit"], "material_cost": r["material_cost"], "roi": r["roi"],
                      "checks": [c for c in r.get("checks") or [] if c["level"] != "info"],
                      "why_not": "price not verified", **_demand(r, None)}
                     for r in ranked if r["name"] in {x["recipe"] for x in skipped if x.get("check")}][:20]
    return {"budget": budget, "spend": spend, "spend_before_held": budget - left, "left": budget - spend,
            "profit": sum(c["profit"] for c in crafts), "crafts": crafts, "shopping": shopping,
            "sell_days": sell_days, "max_share": max_share, "max_crafts": max_crafts, "skipped": skipped,
            "include_unverified": include_unverified, "include_unlisted": include_unlisted,
            "removed": removed, "alternatives": alternatives,
            "impact_model": impact, "impact_cost": sum(c["impact"]["taken_off"] for c in crafts),
            # lines whose impact was not estimated: impact_cost covers the others only (GF-13)
            "impact_unknown_lines": sum(1 for c in crafts if not c["impact"].get("known")),
            "impact_complete": all(c["impact"].get("known") for c in crafts),
            "deposit_cost": sum(c["deposit_risk"]["cost"] for c in crafts if c["deposit_risk"].get("known")),
            "limited": [{"recipe": k, "why": v} for k, v in limited.items() if not any(c["name"] == k for c in crafts)][:20],
            "step_capped": step_capped,
            "step_cap_note": (f"stopped after {MAX_PLAN_STEPS:,} crafts (the planner's limit): the rest of the budget "
                              f"({budget - spend:,}c) is unspent, not unprofitable" if step_capped else None)}


def _deposit_line(p: dict, risk, market_id: str) -> dict:
    """Expected deposit cost of listing what this line makes (market/expiry.py)."""
    r = p["r"]
    base = r.get("deposit_risk") or {}
    if risk is None or not r.get("outputs") or r["outputs"][0].get("disposition") != "auction":
        if base.get("known"):
            return {**base, "cost": round(p["dep1"] * p["crafts"]),
                    "basis": f"{p['crafts']} x the Crafting page's per-craft estimate: {base.get('basis')}"}
        return base or {"cost": 0, "known": False, "basis": "no deposit estimate"}
    demand = {"units_per_day": r.get("liquidity_units_per_day"), "sizing_per_day": r.get("demand_sizing"),
              "share": r.get("demand_share")}
    if demand["units_per_day"] is None:
        demand = None
    return risk.assess(market_id, r["outputs"][0]["item_id"], math.ceil(p["out_qty"] * p["crafts"]), demand,
                       base.get("cheaper") or 0)


def _sell_line(p: dict, risk, market_id: str, impact_cost: float, sell_days: int) -> dict:
    """Expected sell-through of what this line makes (GI-013): {"sold_share", "lost", ...}; sold_share None
    (theoretical: every unit assumed sold) when it can't be estimated."""
    r = p["r"]
    units = math.ceil(p["out_qty"] * p["crafts"])
    if risk is None or not r.get("outputs") or r["outputs"][0].get("disposition") != "auction":
        return {"sold_share": None, "lost": 0, "basis": "sell-through not estimated (assumed 100%: theoretical)"}
    demand = {"units_per_day": r.get("liquidity_units_per_day"), "sizing_per_day": r.get("demand_sizing"),
              "share": r.get("demand_share")}
    if demand["units_per_day"] is None:
        demand = None
    item = r["outputs"][0]["item_id"]
    sell = risk.sell_through(market_id, item, units, demand, (r.get("deposit_risk") or {}).get("cheaper") or 0,
                             horizon_days=sell_days)
    if sell.get("fraction") is None:
        return {"sold_share": None, "lost": 0, "basis": sell.get("basis")}
    from ..market.expiry import expected_value
    main_net = (r["outputs"][0].get("net") or 0) / (sum(o.get("net") or 0 for o in r["outputs"]) or 1)
    revenue = (p["net"] * p["crafts"] - impact_cost) * main_net       # the main output's share of the revenue
    ev = expected_value(revenue, units, sell["fraction"], risk.vendor_sell(item))
    return {**ev, "source": sell.get("source"), "basis": sell.get("basis"), "horizon_days": sell.get("horizon_days")}


def _impact_net(p: dict, n: int, model: dict | None, sell_days: int) -> float:
    """What n crafts sell for after the market-impact discount (market/impact.py)."""
    if n <= 0:
        return 0.0
    if not model:
        return p["net"] * n
    from ..market.impact import discount
    dsc = discount(model["k"], n * p["out_qty"], p["v"], sell_days) or 0.0
    return p["net"] * n * (1 - dsc)


def _impact_line(p: dict, model: dict | None, sell_days: int) -> dict:
    """impact.line for a plan line. Unknown impact (`known` False: no model or no sales rate) is "impact not
    estimated", not "no impact" (GF-13 / EC-05): `cost` is None and `taken_off` 0 (nothing was subtracted from the
    profit, which is then before impact: `label` says so). Known: `taken_off` == `cost`."""
    from ..market.impact import line
    units = p["crafts"] * p["out_qty"]
    ln = line(p["net"] / p["out_qty"], units, model, p["v"], sell_days)
    if not ln.get("known"):
        return {**ln, "cost": None, "taken_off": 0, "label": "impact not estimated"}
    return {**ln, "taken_off": ln["cost"], "label": "after impact"}


def _demand(r: dict, units: float | None, cheaper: int = 0) -> dict:
    """Demand signal for a recipe's main output: estimated sales a day (an upper bound) and, for a
    planned amount, roughly how many days your share (a quarter of sales) takes to sell it."""
    from ..market.demand import level as dlevel
    d = r.get("liquidity_units_per_day")
    sz = r.get("demand_sizing", d)
    from ..market.expiry import days_to_sell
    dts = days_to_sell(units, cheaper, sz, r.get("demand_share") or SHARE_OF_DEMAND) if units else None
    days = round(dts, 1) if dts is not None else None
    return {"demand_per_day": d, "demand_level": dlevel({"units_per_day": d}), "days_to_sell": days,
            "demand_lo80": r.get("demand_lo80"), "demand_hi80": r.get("demand_hi80"), "demand_trust": r.get("demand_trust"),
            **{k: r[k] for k in ("demand_method", "demand_external") if r.get("demand_external")}}

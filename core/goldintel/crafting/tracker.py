"""Craft tracker: what your crafts cost and what they made.

Crafts come from the addon (a successful cast of one of your recipes; Create All is one batch).
Material cost of each craft, per reagent unit, in this order:
  1. parts you crafted yourself earlier, at their own material cost; then what you paid: your AH
     purchases of that reagent before the craft, oldest first (FIFO);
  2. otherwise the cheaper of the vendor price and the item's 30-day median at the time;
  3. otherwise unknown (the batch's profit is left blank rather than guessed).
Each batch makes (crafts x expected yield) units of its output at (batch cost / units) each.
Sales of that output (auction mail) are matched to your oldest crafted units: realised profit is what
the sale paid after the cut minus their material cost. Crafted units not sold yet are your open stock,
capped at what your characters still hold once the addon has recorded that after the craft, valued
at the best house's usual price after its cut (an estimate).
"""
from __future__ import annotations

from collections import defaultdict, deque

from ..flipping.tracker import REASONS, _faction, _proceeds

DAY_MS = 86_400_000


def _recipe_row(per_recipe: dict, rid: int, name: str, profession) -> dict:
    return per_recipe.setdefault(rid, {"recipe_id": rid, "recipe": name, "profession": profession, "crafts": 0,
                                       "units": 0, "cost": 0, "cost_known": True, "sold": 0, "revenue": 0,
                                       "sold_cost": 0, "profit": 0})


def track(svc, days: int = 60, value_open: bool = True) -> dict:
    """value_open False: unsold stock is not priced (the Disenchant Tracker only needs the lots)."""
    from ..disenchanting.removals import de_removals
    from ..crafting.valuation import Cheapest, HistoricalProvider, VendorProvider
    from ..market.analysis import analyse_item
    from ..fees import cut_rate as _cut_rate
    repo = svc.repo
    now = svc.clock()
    since = now - days * DAY_MS
    recipes = {r.recipe_id: r for r in repo.recipes()}
    # every craft and all your mail are matched (TAB-APPC-005): the look-back only picks which batches and
    # sales are listed and summed. Matching inside the window lost the stock you still hold, and a sale of
    # units crafted before the window had no cost.
    crafts = repo.query("SELECT l.character_id, l.recipe_id, l.crafts, l.occurred_at, c.name char_name FROM craft_log l "
                        "LEFT JOIN character c USING (character_id) ORDER BY l.occurred_at")
    mail = repo.query(
        "SELECT kind, occurred_at, market_id, item_id, item_name, quantity, gross, cut, deposit, net FROM auction_mail "
        "WHERE kind IN ('purchase','sale') AND item_id IS NOT NULL ORDER BY occurred_at, mail_id")
    market = svc.default_market() or next((r["market_id"] for r in repo.query(
        "SELECT market_id FROM market WHERE provisional=0 ORDER BY market_id LIMIT 1")), None)
    vendor = VendorProvider(repo.vendor_buy_prices())

    events = [("p" if m["kind"] == "purchase" else "s", m["occurred_at"], m) for m in mail]
    events += [("c", c["occurred_at"], c) for c in crafts]
    events += [("r", x["created_at"], x) for x in repo.query("SELECT * FROM tracker_removal WHERE tracker='craft'")
               + de_removals(repo, "craft")]     # disenchants of items you crafted (addon): taken off automatically
    order = {"p": 0, "c": 1, "s": 2, "r": 3}
    removed: list[dict] = []
    events.sort(key=lambda e: (e[1], order[e[0]]))

    bought: dict[int, deque] = defaultdict(deque)          # reagent lots you paid for
    made: dict[int, deque] = defaultdict(deque)            # crafted output units, oldest first
    batches, sales = [], []
    per_recipe: dict[int, dict] = {}
    for kind, at, e in events:
        if kind == "p":
            if e["gross"] and e["quantity"]:
                bought[e["item_id"]].append({"qty": e["quantity"], "unit": e["gross"] / e["quantity"]})
            continue
        if kind == "c":
            r = recipes.get(e["recipe_id"])
            n = e["crafts"]
            b = {"recipe_id": e["recipe_id"], "recipe": r.name if r else f"recipe {e['recipe_id']}",
                 "profession": r.profession if r else None, "crafts": n, "at": at, "character": e["char_name"],
                 "cost": None, "basis": [], "output": None, "units": 0}
            if r:
                total, basis, missing = 0.0, set(), []
                hist = HistoricalProvider(svc.h, market, at) if market else None
                fallback = Cheapest([vendor] + ([hist] if hist else []))
                for rg in r.reagents:
                    need = rg.quantity * n
                    # parts you crafted yourself first (at their own material cost), then what you bought
                    own = made.get(rg.item_id)
                    while need > 0 and own and own[0]["unit"] is not None:
                        lot = own[0]
                        take = min(need, lot["qty"])
                        total += take * lot["unit"]
                        lot["qty"] -= take
                        need -= take
                        basis.add("crafted")
                        if lot["qty"] <= 0:
                            own.popleft()
                    lots = bought.get(rg.item_id)
                    while need > 0 and lots:
                        lot = lots[0]
                        take = min(need, lot["qty"])
                        total += take * lot["unit"]
                        lot["qty"] -= take
                        need -= take
                        basis.add("bought")
                        if lot["qty"] <= 0:
                            lots.popleft()
                    if need > 0:
                        pp = fallback.price(rg.item_id)
                        if pp is None:
                            missing.append(rg.item_id)
                        else:
                            total += need * pp.value
                            basis.add("vendor" if pp.method.startswith("vendor") else "market value then")
                b["cost"] = None if missing else round(total)
                b["basis"] = sorted(basis)
                b["missing"] = missing
                if r.outputs:
                    o = r.outputs[0]
                    exp, _ = o.expected()
                    units = round(exp * n)
                    b["output"], b["units"] = o.item_id, units
                    if units > 0:
                        made[o.item_id].append({"qty": units, "unit": (total / units) if not missing else None,
                                                "at": at, "recipe_id": r.recipe_id, "recipe": r.name})
            if at < since:
                continue                                # before the look-back: its units count, it isn't listed
            pr = _recipe_row(per_recipe, e["recipe_id"], b["recipe"], b["profession"])
            pr["crafts"] += n
            pr["units"] += b["units"]
            if b["cost"] is None:
                pr["cost_known"] = False
            else:
                pr["cost"] += b["cost"]
            batches.append(b)
            continue
        if kind == "r":                                 # you used / disenchanted / gave away crafted units
            lots, left, cost, known = made.get(e["item_id"]), e["quantity"], 0.0, True
            while left > 0 and lots:
                lot = lots[0]
                take = min(left, lot["qty"])
                lot["qty"] -= take
                left -= take
                if lot["unit"] is None:
                    known = False
                else:
                    cost += lot["unit"] * take
                if lot["qty"] <= 0:
                    lots.popleft()
            removed.append({"removal_id": e["removal_id"], "de_event_id": e.get("de_event_id"), "item_id": e["item_id"],
                            "qty": e["quantity"] - left,
                            "asked": e["quantity"], "reason": e["reason"], "note": e["note"],
                            "cost": round(cost) if known else None, "value": e["value"] or 0,
                            "result": round((e["value"] or 0) - cost) if known else None, "at": at})
            continue
        # a sale: match it to your oldest crafted units of that item
        lots = made.get(e["item_id"])
        got = _proceeds(e)
        if not lots or got is None:
            continue
        unit_net = got / e["quantity"]
        left = e["quantity"]
        while left > 0 and lots:
            lot = lots[0]
            take = min(left, lot["qty"])
            lot["qty"] -= take
            left -= take
            cost = lot["unit"] * take if lot["unit"] is not None else None
            earned = unit_net * take
            if at < since:                              # sold before the look-back: matched, not listed
                if lot["qty"] <= 0:
                    lots.popleft()
                continue
            sales.append({"item_id": e["item_id"], "name": e["item_name"], "recipe": lot["recipe"], "qty": take,
                          "sold_at": e["market_id"], "cost": round(cost) if cost is not None else None,
                          "proceeds": round(earned), "profit": round(earned - cost) if cost is not None else None,
                          "roi": round((earned - cost) / cost, 4) if cost else None, "crafted": lot["at"], "sold": at,
                          "days": round((at - lot["at"]) / DAY_MS, 1)})
            r0 = recipes.get(lot["recipe_id"])
            pr = _recipe_row(per_recipe, lot["recipe_id"], lot["recipe"], r0.profession if r0 else None)
            pr["sold"] += take
            pr["revenue"] += round(earned)
            if cost is not None:
                pr["sold_cost"] += round(cost)
                pr["profit"] += round(earned - cost)
            if lot["qty"] <= 0:
                lots.popleft()

    # open stock: crafted, not sold; capped at what you still hold (recorded after the craft)
    held: dict[int, dict] = defaultdict(lambda: {"qty": 0, "on_ah": 0, "at": 0})
    snap_newest = 0                              # the newest holding snapshot of any item, any place
    for r in repo.query(
            """SELECT s.item_id, s.location, s.quantity, s.observed_at FROM inventory_snapshot s
               JOIN (SELECT character_id, location, MAX(observed_at) t FROM inventory_snapshot GROUP BY character_id, location) m
                 ON m.character_id=s.character_id AND m.location=s.location AND m.t=s.observed_at"""):
        snap_newest = max(snap_newest, r["observed_at"] or 0)
        h = held[r["item_id"]]
        h["qty"] += r["quantity"]
        h["at"] = max(h["at"], r["observed_at"])
        if r["location"] == "auctions":
            h["on_ah"] += r["quantity"]
    markets = [r["market_id"] for r in repo.query("SELECT market_id FROM market WHERE provisional=0")]
    names = svc.names([str(i) for i in made])
    stock = []
    for iid, ls in made.items():
        ls = [l for l in ls if l["qty"] > 0]
        if not ls:
            continue
        qty = sum(l["qty"] for l in ls)
        h = held.get(iid)
        newest = max(l["at"] for l in ls)
        # cap at what you hold only once the addon recorded your holdings after the craft (GB-177): an item in
        # no snapshot is "not held" only if some snapshot is newer than the craft, not when all of them predate it
        if (h is not None and h["at"] > newest) or (h is None and snap_newest > newest):
            qty = min(qty, h["qty"] if h else 0)
        if qty <= 0:
            continue
        known = [l for l in ls if l["unit"] is not None]
        avg = sum(l["unit"] * l["qty"] for l in known) / sum(l["qty"] for l in known) if known else None
        best = None
        for m in (markets if value_open else []):
            if _faction(m, repo) is None:
                continue
            a = analyse_item(repo, svc.h, m, str(iid), now)
            usual = a.hist_median_30d or (a.market_value if a.live else None)
            if not usual:
                continue
            cut = _cut_rate(svc.house_type(m))
            if not best or usual * (1 - cut) > best["net_unit"]:
                best = {"market_id": m, "usual": round(usual), "net_unit": round(usual * (1 - cut)),
                        "demand_per_day": a.demand.get("units_per_day")}
        stock.append({"item_id": iid, "name": names.get(str(iid)), "qty": qty, "avg_cost": round(avg) if avg is not None else None,
                      "recipe": ls[0]["recipe"], "on_ah": (h or {}).get("on_ah", 0), "sell": best,
                      "expected_profit": round((best["net_unit"] - avg) * qty) if best and avg is not None else None,
                      "oldest": min(l["at"] for l in ls)})
    stock.sort(key=lambda s: -(s["expected_profit"] if s["expected_profit"] is not None else -1e18))

    recipes_out = []
    for pr in per_recipe.values():
        recipes_out.append({**pr, "cost": pr["cost"] if pr["cost_known"] else None,
                            "roi": round(pr["profit"] / pr["sold_cost"], 4) if pr["sold_cost"] else None})
    recipes_out.sort(key=lambda r: -(r["profit"] or 0))
    known_sales = [s for s in sales if s["profit"] is not None]
    cost = sum(s["cost"] for s in known_sales)
    batches.sort(key=lambda b: -b["at"])
    sales.sort(key=lambda s: -s["sold"])
    return {
        "days": days, "crafts_ever": len(crafts),
        "summary": {"crafts": sum(b["crafts"] for b in batches), "batches": len(batches),
                    "material_cost": sum(b["cost"] or 0 for b in batches),
                    "unknown_cost_batches": sum(1 for b in batches if b["cost"] is None),
                    "sold_units": sum(s["qty"] for s in sales), "revenue": sum(s["proceeds"] for s in sales),
                    "profit": sum(s["profit"] for s in known_sales),
                    "roi": round(sum(s["profit"] for s in known_sales) / cost, 4) if cost else None,
                    "wins": sum(1 for s in known_sales if s["profit"] > 0), "sales": len(sales)},
        "removed": sorted(({**x, "name": svc.names([str(x["item_id"])]).get(str(x["item_id"]))} for x in removed
                           if x.get("de_event_id") is None), key=lambda x: -x["at"]),
        "de_removed": sorted((x for x in removed if x.get("de_event_id") is not None), key=lambda x: -x["at"]),
        "reasons": REASONS,
        "recipes": recipes_out, "batches": batches[:300], "sales": sales[:500], "open": stock,
        "open_cost": sum((s["avg_cost"] or 0) * s["qty"] for s in stock),
        "open_expected": sum(s["expected_profit"] or 0 for s in stock),
        "notes": ["crafts from the addon (0.10.1+): successful casts of your saved recipes; Create All counts as one batch",
                  "materials cost what you paid on the AH (oldest purchases first), otherwise the cheaper of vendor and "
                  "their 30-day median at the time",
                  "output per craft is the recipe's expected yield (the midpoint when it varies)",
                  "sales come from your auction mail and are matched to your oldest crafted units",
                  "open stock is valued at the best house's usual price after its cut: an estimate",
                  "disenchants the addon recorded take those units off automatically (Disenchant Tracker)"],
    }

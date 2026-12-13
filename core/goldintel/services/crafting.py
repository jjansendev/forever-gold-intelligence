"""Services: crafting, the shopping list, profession levelling and the trackers (split out of services.py, GI-057). Part of the Services facade."""
from __future__ import annotations

import json

from ..crafting.leveling import SkillBands
from ..crafting.ranking import rank
from ..crafting.valuation import (BuyQuoteProvider, Cheapest, CraftedCost, FirstAvailable,
                                 HistoricalProvider, SellQuoteProvider, UserCostProvider, VendorProvider)
from ..config import FEES   # the one fee model (config.py); services.FEES stays importable
from ..fees import cut_rate
from ..market.quote import TrustModel, combine as combine_quotes

from ._common import (CATALOG_SOURCE, POISON_SUPPLIES, ServicesPart, TRADE_SUPPLIES, _ah_deposit, _deposit_risk, shared)


class CraftingMixin(ServicesPart):
    def shopping_list(self, market_id: str, wants: list[tuple[int, int]], *, character_id: int | None = None,
                      craft_intermediates: bool = True, use_held: bool = True) -> dict:
        """Materials for several crafts at once: totals, the cheapest source of each (AH, vendor or
        crafting it yourself from a known recipe), and the real AH cost of buying that many from the
        current listings. `use_held`: what your characters at this house hold (bags and bank, or the
        picked character's) is used first, like the Planner and the budget plan (TAB-APPC-021)."""
        import math
        from collections import Counter
        from ..crafting.shuffle import Price, ShuffleEngine
        now = self.clock()
        cut = cut_rate(self.house_type(market_id))
        all_recipes = {r.recipe_id: r for r in self.repo.recipes()}
        chars = {c["character_id"]: c["name"] for c in self.repo.characters()}
        here = self.characters_at(market_id)          # a recipe known only on another realm/faction can't be used here (GB-176)
        owner: dict[int, str] = {}
        for cid in ([character_id] if character_id else [c for c in chars if int(c) in here]):
            for rid in self.repo.known_recipe_ids(cid):
                owner.setdefault(rid, chars.get(cid, str(cid)))
        cache: dict[int, Price | None] = {}
        bcache: dict[int, Price | None] = {}
        model = TrustModel(self.repo, self.h, market_id, now)     # buy and sell legs differ (GI-003)
        held, held_by = self._held_here(market_id, character_id) if use_held else ({}, {})
        avail: Counter = Counter(held)                             # what's left of it to use
        used: Counter = Counter()

        def _words(q) -> str:
            return {"live": "AH now", "median": f"AH {q.days}-day median", "last_seen": "AH last seen"}.get(q.basis, q.basis)

        def ah(item: int) -> Price | None:
            """What a product SELLS for (outlier-guarded)."""
            if item not in cache:
                a, q = model.analysis(item), model.sell_price(item)
                cache[item] = Price(q.value, _words(q), q.observed_at, a.demand.get("units_per_day"), a.units,
                                    None, q.confidence, q.flags, q.age_s) if q.value else None
            return cache[item]

        def ah_buy(item: int) -> Price | None:
            """What a material costs to BUY: the listings as they are; not current -> max(median, last seen)."""
            if item not in bcache:
                a, q = model.analysis(item), model.buy_price(item)
                bcache[item] = Price(q.value, _words(q), q.observed_at, a.demand.get("units_per_day"), a.units,
                                     None, q.confidence, q.flags, q.age_s) if q.value else None
            return bcache[item]
        vrec = self.repo.vendor_buy_prices()                      # item -> (price, source, observed_at)
        vbuy = {i: v[0] for i, v in vrec.items()}
        eng = ShuffleEngine(recipes=[r for rid, r in all_recipes.items() if rid in owner], ah_price=ah,
                            vendor_buy=vbuy, vendor_sell={}, disenchant=lambda i: None, cut=cut,
                            can_disenchant=False, recipe_owner=owner, ah_buy=ah_buy)
        need: Counter = Counter()
        crafts, produce, missing = [], [], []
        for rid, n in wants:
            r = all_recipes.get(rid)
            if not r or n <= 0:
                missing.append(rid)
                continue
            crafts.append({"recipe_id": rid, "recipe": r.name, "profession": r.profession, "crafts": n,
                           "known_by": owner.get(rid), "kind": "requested"})
            for g in r.reagents:
                need[g.item_id] += g.quantity * n
            for o in r.outputs:
                q, _ = o.expected()
                produce.append({"item": o.item_id, "qty": round(q * n, 2), "price": (ah(o.item_id) or Price(0, "")).value})
        # replace materials that are cheaper to craft yourself (one level at a time, at most 3)
        buy: Counter = Counter()
        for _ in range(3):
            nxt: Counter = Counter()
            for item, qty in need.items():
                take = min(qty, avail[item])                       # what you hold goes first, at every level
                if take:
                    avail[item] -= take
                    used[item] += take
                    qty -= take
                if qty <= 0:
                    continue
                plan = eng.acquire(item, 1) if craft_intermediates else None
                if plan is not None and plan.kind == "craft":
                    r = all_recipes[plan.detail["recipe_id"]]
                    q, _ = r.outputs[0].expected()
                    times = math.ceil(qty / q) if q else 0
                    crafts.append({"recipe_id": r.recipe_id, "recipe": r.name, "profession": r.profession,
                                   "crafts": times, "known_by": owner.get(r.recipe_id), "kind": "intermediate",
                                   "makes": item, "qty": qty, "cost_each": round(plan.value, 1),
                                   "buy_each": (ah_buy(item) or Price(None, "")).value})
                    for g in r.reagents:
                        nxt[g.item_id] += g.quantity * times
                else:
                    buy[item] += qty
            need = nxt
            if not need:
                break
        for item, qty in need.items():                             # beyond the 3 levels: still use what you hold
            take = min(qty, avail[item])
            avail[item] -= take
            used[item] += take
            if qty - take > 0:
                buy[item] += qty - take
        lines, total, short = [], 0, []
        held_lines = [{"item": i, "qty": 0, "held_used": n, "held_by": held_by.get(i, {}), "source": "held",
                       "total": 0, "max_unit": None, "basis": "held", "conf": 1.0, "age": None, "flags": [],
                       "quote": None} for i, n in sorted(used.items()) if i not in buy]
        for item, qty in sorted(buy.items()):
            p, v = ah_buy(item), vbuy.get(item)
            q = model.buy_price(item)
            line = {"item": item, "qty": qty, "vendor_price": v, "ah_price": p.value if p else None,
                    "ah_basis": p.basis if p else None, "units_listed": p.units_listed if p else None}
            # the real cost of buying that many: walk the LIVE listings only (GI-043); a 14-hour-old ladder,
            # or a median, isn't what you can buy now
            w = model.walk(item, qty)
            line["listed_now"] = w["available"]
            ah_total = w["total"]
            if v is not None and (ah_total is None or v * qty <= ah_total):
                from ..crafting.valuation import vendor_trust
                vt = vendor_trust(vrec[item][1], vrec[item][2], now)    # where it was seen and how long ago (GF-12)
                line.update(source="vendor", total=v * qty, max_unit=v, basis="vendor", conf=vt["confidence"],
                            age=vt["age_s"], flags=list(vt["flags"]), vendor_basis=vt["label"],
                            quote=None)
            elif ah_total is not None:
                line.update(source="AH", total=ah_total, max_unit=w["max_unit"], depth_ok=True, from_listings=True,
                            **q.fields())
            elif p is not None and w["listed_now"]:
                # only some of it is listed: no total, and the line can't count towards a profit (GI-003)
                line.update(source="AH", total=None, max_unit=w["max_unit"], depth_ok=False, from_listings=False,
                            available=w["available"], note=f"only {w['available']} available now", **q.fields())
                line["flags"] = line["flags"] + ["short_depth"]
                short.append(item)
            elif p is not None:
                # not listed now: an estimate at the buy price (max(median, last seen)), flagged, never "listed"
                line.update(source="AH", total=p.value * qty, max_unit=p.value, depth_ok=False, from_listings=False,
                            estimate=True, note=f"not listed now: {q.label}", **q.fields())
                if "not_listed" not in line["flags"]:
                    line["flags"] = line["flags"] + ["not_listed"]
                short.append(item)
            else:
                line.update(source="unknown", total=None, max_unit=None, basis="none", conf=0.0, age=None,
                            flags=["no_price"], quote=None)
                short.append(item)
            if used[item]:
                line["held_used"], line["held_by"] = used[item], held_by.get(item, {})
            total += line["total"] or 0
            lines.append(line)
        lines += held_lines
        value = sum(x["qty"] * (x["price"] or 0) for x in produce)
        # selling the products on the AH: the expected deposit loss (GB-174, decision 6)
        from ..market.expiry import DepositRisk
        risk = DepositRisk(self.repo, now, FEES)
        dep_total, dep_unknown = 0, 0
        for x in produce:
            if not x["price"] or x["qty"] <= 0:
                continue
            d = _ah_deposit(risk, market_id, str(x["item"]), x["qty"], model.analysis(x["item"]).demand)
            x.update(d)
            if d["deposit_cost"] is None:
                dep_unknown += 1
            else:
                dep_total += d["deposit_cost"]
        ids = {x["item"] for x in lines} | {x["item"] for x in produce} | {c.get("makes") for c in crafts if c.get("makes")}
        names = {str(i): (self.repo.items([i]).get(i) or {}).get("name") for i in ids if i}
        # an expected profit only when every material can be bought now at the listed total
        complete = not short
        t = combine_quotes([model.sell_price(x["item"]) for x in produce]
                           + [model.buy_price(x["item"]) for x in lines if x["source"] == "AH"])
        t.pop("observed_at", None)
        return {"buy": lines, "crafts": crafts, "produce": produce, "total_cost": total,
                "produce_value": round(value), "produce_net": round(value * (1 - cut)), "cut_rate": cut,
                "complete": complete, "not_buyable_now": short,
                "expected_profit": round(value * (1 - cut)) - total - dep_total if complete else None,
                "deposit_cost": dep_total,
                "deposit_note": (f"deposits not included for {dep_unknown} product(s): not known here" if dep_unknown
                                 else "expected deposit loss included (deposit x expected expiries)"),
                "profit_note": None if complete else
                "no expected profit: some materials aren't listed now, or not in that quantity (see each line)",
                "missing_recipes": missing, "names": names, **t,
                "held_used": sum(used.values()), "use_held": use_held,
                "notes": ["AH totals walk the listings of the current scan (the real cost of buying that many); "
                          "a material not listed now is an estimate at the higher of its median and its last price "
                          "seen, and one listed in a smaller quantity says how many are available",
                          "a material is crafted instead of bought only with a recipe one of your characters knows",
                          "vendor prices count only for unlimited stock",
                          "materials your characters at this house hold are used first and cost nothing here; "
                          "the expected profit counts only what you buy" if use_held else
                          "what you hold isn't subtracted (Use what I hold is off)"]}

    def _held_here(self, market_id: str, character_id: int | None) -> tuple[dict[int, int], dict[int, dict[str, int]]]:
        """Bags + bank (each character's latest snapshot) of the characters who can trade at this market,
        or of the picked character. Only characters at this house count (GB-176: another realm's or
        faction's bags made plans under-buy); per character, not per name (GB-096)."""
        held: dict[int, int] = {}
        held_by: dict[int, dict[str, int]] = {}
        here_chars = self.characters_at(market_id)
        label = self._char_labels()
        for r in self.repo.query(
                """SELECT s.item_id, s.character_id cid, SUM(s.quantity) q FROM inventory_snapshot s
                   JOIN (SELECT character_id, location, MAX(observed_at) t FROM inventory_snapshot
                         WHERE location IN ('bags','bank') GROUP BY character_id, location) m
                     ON m.character_id=s.character_id AND m.location=s.location AND m.t=s.observed_at
                   WHERE (? IS NULL OR s.character_id=?) GROUP BY s.item_id, s.character_id""", (character_id, character_id)):
            if character_id is None and r["cid"] not in here_chars:
                continue
            held[r["item_id"]] = held.get(r["item_id"], 0) + r["q"]
            held_by.setdefault(r["item_id"], {})[label.get(r["cid"], str(r["cid"]))] = r["q"]
        return held, held_by

    # ── crafting ────────────────────────────────────────────────────────────
    def _providers(self, market_id: str, method: str, user_costs: dict[int, int] | None = None, recipes=None,
                   make_or_buy: bool = False):
        """Reagents: the cheapest way to get each one (vendor or AH); when it isn't listed now, its
        30-day median; when it can't be bought at all but you can make it, its own material cost.
        Outputs: the current market value, else the 30-day median. Each line says which was used.
        make_or_buy: a reagent you can make is priced at the CHEAPER of buying and making it (the cooldown
        ranking); off (the Crafting page), making it counts only when it can't be bought."""
        now = self.clock()
        model = TrustModel(self.repo, self.h, market_id, now)      # one trust model: buy and sell sides (market/quote.py)
        vendor = VendorProvider(self.repo.vendor_buy_prices(), now=now)   # source and age per price (GF-12)
        hist = HistoricalProvider(self.h, market_id, now, model=model)
        # buying: live listings as they are; not current -> max(median, last seen), flagged (GI-002, GI-003)
        buyq = BuyQuoteProvider(self.h, market_id, now, model=model)
        if method == "historical":
            # the median by choice; crafting/safeguards.py warns when today's price is 1.25x+ it (GI-042)
            buy = Cheapest([vendor, FirstAvailable([hist, buyq])])
        elif method == "user":
            buy = FirstAvailable([UserCostProvider(user_costs or {}), Cheapest([vendor, buyq])])
        else:
            buy = Cheapest([vendor, buyq])
        reag: Cheapest | FirstAvailable
        if recipes and make_or_buy:
            reag = Cheapest([buy, CraftedCost(buy, recipes)])
        else:
            reag = FirstAvailable([buy, CraftedCost(buy, recipes)]) if recipes else buy
        # selling: outlier-guarded live value; not current -> min(median, last seen), flagged
        return reag, SellQuoteProvider(self.h, market_id, now, model=model)

    @shared
    def crafting(self, market_id: str, *, character_id: int | None = None, method: str = "current",
                 capital: int | None = None, user_costs: dict[int, int] | None = None, budget: int | None = None,
                 sell_days: int = 3, max_share: float = 0.5, use_held: bool = True,
                 plan_profession: str | None = None, max_crafts: int | None = None,
                 include_unverified: bool = False, exclude: set[int] | None = None,
                 prefer: set[int] | None = None, include_unlisted: bool = False, catalog: bool = False) -> dict:
        """catalog: also rank the shared recipe database's recipes (recipe_catalog, from the data repo)
        that no character of yours has shown the addon (the `recipe` table holds only those the addon
        captured from an open profession window). Every row says `known` (one of your characters knows
        it) and `recipe_source` ("addon" captured, "catalog" from the shared database). Crafted
        materials are still costed only through the recipes you have, and the budget plan only plans
        recipes you know."""
        own = self.repo.recipes()
        recipes = own
        if catalog:
            have = {r.recipe_id for r in own}
            recipes = own + [r for r in self._catalog_recipes() if r.recipe_id not in have]
        known_any = self.repo.known_recipe_ids()
        if character_id:
            known = self.repo.known_recipe_ids(character_id)
            recipes = [r for r in recipes if r.recipe_id in known]
        reag, out = self._providers(market_id, method, user_costs, recipes=own)
        res = rank(self.repo, self.h, recipes, market_id=market_id, now=self.clock(), reagent_prices=reag,
                   output_prices=out, fee_model=FEES, house_type=self.house_type(market_id), capital=capital)
        src = {r.recipe_id: ("catalog" if r.source == CATALOG_SOURCE else "addon") for r in recipes}
        mine = {r.recipe_id for r in own}
        # known = a character who can trade at this market knows it (GB-176; TAB-APPC-004: an Alliance alt's
        # recipe isn't craftable for the Horde house). Without any per-character recipe data, captured = known.
        if known_any:
            here_ids = self.characters_at(market_id) | ({int(character_id)} if character_id else set())
            known_here = {r["recipe_id"] for r in self.repo.query("SELECT DISTINCT character_id, recipe_id FROM character_recipe")
                          if int(r["character_id"]) in here_ids}
        else:
            known_here = mine
        seen_rows: set[int] = set()
        for lst in res.values():
            for r in lst if isinstance(lst, list) else []:
                if isinstance(r, dict) and "recipe_id" in r and id(r) not in seen_rows:
                    seen_rows.add(id(r))
                    rid = r["recipe_id"]
                    r["recipe_source"] = src.get(rid, "addon")
                    # captured by the addon = a character of yours had it in a profession window
                    r["known"] = rid in known_here
        res["catalog"] = {"included": catalog, "recipes": sum(1 for v in src.values() if v == "catalog"),
                          "yours": sum(1 for v in src.values() if v == "addon")}
        names = self.names({str(x["item_id"]) for r in res["all"] for x in r["reagents"] + r["outputs"]})
        res["item_names"] = names
        _xs_credits(res, res["all"])          # once per payload, when some row's rate is TSM's (market/demand)
        res["method"] = method
        res["recipes_considered"] = len(recipes)
        if budget and budget > 0:
            from ..crafting.budget import plan as budget_plan
            here_chars = self.characters_at(market_id)
            label = self._char_labels()
            held, held_by = self._held_here(market_id, character_id) if use_held else ({}, {})
            pool = [r for r in res["all"] if (not plan_profession or r["profession"] == plan_profession)
                    and r.get("known", True)]          # never plan a craft none of your characters can make
            impact = self._shrink_and_impact(market_id, pool)
            bp = budget_plan(self.repo, self.h, market_id, self.clock(), pool, budget,
                             sell_days=sell_days, max_share=max_share, held=held, names=names, max_crafts=max_crafts,
                             include_unverified=include_unverified, exclude=exclude, prefer=prefer, impact=impact,
                             deposit_risk=_deposit_risk(self.repo, self.clock()), include_unlisted=include_unlisted)
            # who crafts what (characters that know the recipe; the one you picked first), and so
            # where each material has to go
            knows: dict[int, list[str]] = {}
            for r in self.repo.query("SELECT cr.recipe_id, c.name, c.character_id FROM character_recipe cr "
                                     "JOIN character c USING (character_id) ORDER BY c.name"):
                if r["character_id"] != character_id and r["character_id"] not in here_chars:
                    continue
                lst = knows.setdefault(r["recipe_id"], [])
                nm = label.get(r["character_id"], r["name"])
                if r["character_id"] == character_id:
                    lst.insert(0, nm)
                else:
                    lst.append(nm)
            crafter = {}
            for c in bp["crafts"]:
                c["crafters"] = knows.get(c["recipe_id"], [])
                c["crafter"] = c["crafters"][0] if c["crafters"] else None
                crafter[c["name"]] = c["crafter"]
            for m in bp["shopping"]:
                m["send_to"] = sorted({crafter.get(f["recipe"]) for f in m.get("for", []) if crafter.get(f["recipe"])})
                m["held_by"] = held_by.get(m["item_id"], {})
            res["budget_plan"] = bp
        # per profession: how many recipes landed where, and the prices most often missing
        import re as _re
        from collections import Counter
        prof: dict[str, dict] = {}
        miss = Counter()
        miss_prof: dict[int, set] = {}
        for r in res["all"]:
            p = prof.setdefault(r["profession"], {"profession": r["profession"], "recipes": 0, "profitable": 0,
                                                  "unprofitable": 0, "missing_prices": 0})
            p["recipes"] += 1
            if not r["complete"]:
                p["missing_prices"] += 1
                for m in r["missing"]:
                    hit = _re.search(r"(\d+)$", m)
                    if hit:
                        miss[int(hit.group(1))] += 1
                        miss_prof.setdefault(int(hit.group(1)), set()).add(r["profession"])
            elif (r["profit"] or 0) > 0:
                p["profitable"] += 1
            else:
                p["unprofitable"] += 1
        res["by_profession"] = sorted(prof.values(), key=lambda p: p["profession"])
        top = miss.most_common(15)
        mnames = self.names({str(i) for i, _ in top})
        res["missing_items"] = [{"item_id": i, "name": mnames.get(str(i)), "recipes": n,
                                 "professions": sorted(miss_prof[i])} for i, n in top]
        return res

    # ── cooldown crafts and the whole-catalogue scan (crafting/cooldowns.py, crafting/catalog_scan.py) ──
    def _recipe_owners(self, market_id: str) -> dict[int, list[str]]:
        """recipe id -> your characters who know it AND can trade at this market (GB-176), by name."""
        here = self.characters_at(market_id)
        label = self._char_labels()
        out: dict[int, list[str]] = {}
        for r in self.repo.query("SELECT recipe_id, character_id FROM character_recipe ORDER BY recipe_id, character_id"):
            cid = int(r["character_id"])
            if cid in here:
                out.setdefault(int(r["recipe_id"]), []).append(label.get(cid, str(cid)))
        return {rid: sorted(v) for rid, v in out.items()}

    def _known_here(self, market_id: str, owners: dict[int, list[str]]) -> set[int]:
        """Recipes counted as known at this market: a character here knows it; without any per-character
        recipe data, every recipe the addon captured (the Crafting page's rule)."""
        if self.repo.known_recipe_ids():
            return set(owners)
        return {r.recipe_id for r in self.repo.recipes()}

    def _teach_prices(self, model, rows: list[dict]) -> None:
        """For rows that need a recipe taught by an item: what that item costs now (the buy quote), or None
        with the reason. The price of learning is shown, never folded into a per-craft profit."""
        for r in rows:
            ln = r.get("learn")
            if not r.get("needs_recipe") or not ln or not ln.get("teach_item"):
                continue
            q = model.buy_price(ln["teach_item"])
            ln["teach_item_price"] = q.value
            ln["teach_item_price_basis"] = q.label if q.value is not None else "no price for the recipe item here"
            ln["teach_item_price_flags"] = list(q.flags)

    @shared
    def cooldown_crafts(self, market_id: str) -> dict:
        """Recipes with a cooldown of an hour or more, ranked by profit per 24 h of cooldown
        (crafting/cooldowns.py). Estimates; rows with a missing price are incomplete (profit None)."""
        from ..crafting import cooldowns as cd
        from ..crafting.profit import calculate
        from ..crafting.ranking import _leg, _trust
        from ..market.prefetch import scope
        from ..models import make_item_key
        now = self.clock()
        ht = self.house_type(market_id)
        cats = cd.catalog_rows(self.repo)
        recipes = {r.recipe_id: r for r in self._catalog_recipes()}
        owners = self._recipe_owners(market_id)
        known = self._known_here(market_id, owners)
        usable = [r for r in self.repo.recipes() if r.recipe_id in known]      # what you can make intermediates with
        reag, out = self._providers(market_id, "current", recipes=usable, make_or_buy=True)
        model = out.model
        # the output at the LOWER of the sell quote and the 30-day median (both from the shared trust model)
        sell = cd.LowerOfSellAndMedian(out, HistoricalProvider(self.h, market_id, now, model=model))
        ids: set[int] = set()
        for c in cats:
            ids.update(cd.reagent_ids(c))
            ids.update(i for i in (c["makes_item"], c["teach_item"]) if i)
        names = self.names({str(i) for i in ids})
        rows, skipped = [], []
        with scope(self.repo, market_id, [make_item_key(i) for i in ids], now):
            for c in cats:
                rc = recipes.get(int(c["recipe_id"]))
                if rc is None:
                    skipped.append({"recipe_id": int(c["recipe_id"]), "name": c["name"],
                                    "why": "makes no item, has no reagents, or its profession isn't priced here"})
                    continue
                res = calculate(rc, reagent_prices=reag, output_prices=sell, fee_model=FEES, house_type=ht)
                main = rc.outputs[0].item_id
                legs = [{"item_id": x.item_id, "name": names.get(str(x.item_id)), "quantity": x.quantity,
                         "unit_cost": x.unit_cost, "total": x.total, "method": x.price.method if x.price else None,
                         "source": x.price.source if x.price else None, **_leg(x.price)} for x in res.reagents]
                row = cd.row_for(c, res, demand=model.analysis(main).demand, owners=owners.get(rc.recipe_id, []),
                                 known=rc.recipe_id in known, names=names, trust=_trust(res), legs=legs,
                                 out_quote=model.sell_price(main))
                rows.append(row)
            self._teach_prices(model, rows)
        rows = cd.sort_rows(rows)
        cut = cut_rate(ht)
        return _xs_credits({"rows": rows, "estimate": True, "cut_rate": cut, "house_type": ht,
                "min_cooldown_h": cd.MIN_COOLDOWN_MS / 3_600_000, "notes": cd.NOTES, "skipped": skipped,
                "counts": {"recipes": len(rows), "complete": sum(1 for r in rows if r["complete"]),
                           "incomplete": sum(1 for r in rows if not r["complete"]),
                           "known": sum(1 for r in rows if r["known"]),
                           "needs_recipe": sum(1 for r in rows if r["needs_recipe"]),
                           "profitable": sum(1 for r in rows if (r["profit"] or 0) > 0)},
                "basis": (f"recipes of the recipe database with a cooldown of 1 h or more; profit per craft after the "
                          f"{cut:.0%} AH cut, per 24 h at one craft per cooldown; estimates from AH snapshots")}, rows)

    @shared
    def _catalog_scan_all(self, market_id: str) -> dict:
        """Every profitable catalogue recipe as a slim row with its caveats, unpaged (kept in the services
        memo, so paging through the scan doesn't rank 2,300 recipes again)."""
        from ..crafting import catalog_scan as cs
        from ..crafting import cooldowns as cd
        from ..flipping.engine import SUSPECT_ROI
        from ..market.prefetch import scope
        from ..models import make_item_key
        now = self.clock()
        res = self.crafting(market_id, catalog=True)          # the Crafting page's ranking of the whole catalogue
        rows = res["all"]
        owners = self._recipe_owners(market_id)
        known = {r["recipe_id"]: bool(r.get("known")) for r in rows}
        cat = {int(r["recipe_id"]): dict(r) for r in self.repo.query(
            "SELECT recipe_id, learn, teach_item, teach_skill, cooldown_ms FROM recipe_catalog")}
        good = [r for r in rows if r.get("complete") and (r.get("profit") or 0) > 0 and r.get("outputs")]
        out_ids = {int(r["outputs"][0]["item_id"]) for r in good}
        teach = {c["teach_item"] for r in good if (c := cat.get(r["recipe_id"])) and c.get("teach_item")}
        names = {**res.get("item_names", {}), **self.names({str(i) for i in teach})}
        info = dict(self.repo.items(out_ids))
        lacking = [i for i in out_ids if (info.get(i) or {}).get("class_id") is None]
        for j in range(0, len(lacking), 500):                 # the client's item data where the item table has no class
            ch = lacking[j:j + 500]
            for r in self.repo.query(f"SELECT item_id, class_id FROM catalog_item WHERE item_id IN ({','.join('?' * len(ch))})", ch):
                if r["class_id"] is not None:
                    info[r["item_id"]] = {**(info.get(r["item_id"]) or {}), "class_id": r["class_id"]}
        model = TrustModel(self.repo, self.h, market_id, now)

        def listed(item: int) -> dict:
            a = model.analysis(item)
            return {"listings": a.listings if a.live else None, "units": a.units if a.live else None}
        with scope(self.repo, market_id, [make_item_key(i) for i in out_ids | teach], now):
            out = cs.split(rows, known_of=known.get, owners_of=lambda rid: owners.get(rid, []),
                           learn_of=lambda rid: cd.learn_source(cat.get(rid) or {}, names),
                           listed_of=listed, info_of=info.get, names=names, suspect_roi=SUSPECT_ROI,
                           cooldown_of=lambda rid: (cat.get(rid) or {}).get("cooldown_ms"),
                           limit=10 ** 9, offset=0)
            self._teach_prices(model, out["needs_recipe"]["rows"])
        out["cut_rate"] = cut_rate(self.house_type(market_id))
        out["catalog"] = res.get("catalog")
        return out

    def catalog_scan(self, market_id: str, *, limit: int = 50, offset: int = 0, profession: str | None = None) -> dict:
        """Whole-catalogue craft scan (crafting/catalog_scan.py): profitable recipes split into "you can
        craft" and "needs recipe", each paged with limit/offset; `profession` narrows both lists."""
        full = self._catalog_scan_all(market_id)
        limit, offset = max(1, min(500, int(limit))), max(0, int(offset))

        def page(part: dict) -> dict:
            rows = [r for r in part["rows"] if not profession or r["profession"] == profession]
            return {"total": len(rows), "rows": rows[offset:offset + limit],
                    "suspect_margin": sum(1 for x in rows if x["suspect_margin"]),
                    "thin_market": sum(1 for x in rows if x["thin_market"]), "gear": sum(1 for x in rows if x["gear"])}
        # the memoised result is shared: this builds new outer dicts and never changes its rows
        out = {**full, "can_craft": page(full["can_craft"]), "needs_recipe": page(full["needs_recipe"]),
               "limit": limit, "offset": offset, "profession": profession,
               "professions": sorted({r["profession"] for k in ("can_craft", "needs_recipe") for r in full[k]["rows"]})}
        out.pop("credits", None)
        return _xs_credits(out, out["can_craft"]["rows"], out["needs_recipe"]["rows"])

    def _catalog_recipes(self) -> list:
        """The shared recipe database (recipe_catalog) as Recipes: those that make an item, of a
        profession this app knows (source CATALOG_SOURCE, verification "catalog")."""
        import json as _json
        import logging
        import math

        from ..crafting.profit import Output, Reagent, Recipe
        log = logging.getLogger("goldintel.services")
        profs = {r["name"].lower(): r["name"] for r in self.repo.query("SELECT name FROM profession")}
        out = []
        for r in self.repo.query("SELECT recipe_id, name, profession, reagents, makes_item, makes_qty FROM recipe_catalog "
                                 "WHERE makes_item IS NOT NULL ORDER BY recipe_id"):
            prof = profs.get((r["profession"] or "").lower())
            if not prof:
                continue                       # e.g. Poisons: not a profession the Crafting page prices
            try:
                reag = tuple(Reagent(int(i), int(q)) for i, q in _json.loads(r["reagents"] or "[]"))
            except (TypeError, ValueError):
                log.warning("recipe catalog: recipe %s has unreadable reagents; skipped", r["recipe_id"])
                continue
            if not reag:
                continue
            qty = float(r["makes_qty"] or 1)
            out.append(Recipe(int(r["recipe_id"]), r["name"], prof, reag,
                              (Output(int(r["makes_item"]), max(1, math.floor(qty)), max(1, math.ceil(qty)), qty),),
                              None, CATALOG_SOURCE, "catalog"))
        return out

    def _shrink_and_impact(self, market_id: str, pool: list[dict]) -> dict | None:
        """Budget plan inputs: demand borrowed from other houses for thin outputs (market/shrinkage.py),
        and this house's market-impact model (market/impact.py)."""
        from ..market.impact import calibrate
        from ..market.shrinkage import Shrinker
        now = self.clock()
        sh = Shrinker(self.repo, market_id, now)
        n = 0
        for r in pool:
            if not r["complete"] or (r["profit"] or 0) <= 0 or not r["outputs"] or n >= 150:
                continue
            d = r.get("demand_sizing", r["liquidity_units_per_day"])
            if not d or d < 1:                       # thin or unknown here
                n += 1
                own = None
                if r["liquidity_units_per_day"] is not None:
                    own = {"units_per_day": r["liquidity_units_per_day"], "lo80": r.get("demand_lo80"),
                           "label": r.get("demand_trust"), "span_days": None}
                est = sh.demand(str(r["outputs"][0]["item_id"]), own=own, own_given=True)
                if est.get("prior"):
                    r["demand_shrunk"] = est
        try:
            return calibrate(self.repo, market_id, now)
        except Exception:  # noqa: BLE001 - impact is an adjustment, never a reason to fail the plan
            return None

    BUNDLED_WAIT_S = 3.0           # how long the planner waits for the bundled recipe snapshot to import
    LEVEL_PROFESSIONS = ["Alchemy", "Blacksmithing", "Cooking", "Enchanting", "Engineering", "First Aid",
                         "Leatherworking", "Mining", "Tailoring", "Poisons"]

    def leveling(self, market_id: str, character_id: int | None, profession: str, target: int, *,
                 current: int | None = None, known_only: bool = False, credit: str = "vendor",
                 exclude: set[int] | None = None, objective: str = "gold") -> dict:
        """Cheapest expected route to `target` over every recipe of the profession (the Forever recipe
        database), whether or not the character has the profession. `current` defaults to the
        character's skill in it, else 1. credit: what made items are worth to you — "none", "vendor"
        (always sellable) or "ah" (AH value after the cut, never below vendor). objective: "gold"
        (cheapest), "crafts" (fewest crafts) or "balanced" (see levelguide.route)."""
        import json as _json

        from ..crafting.levelguide import MINING_NODES_SOURCE, Candidate, mining_nodes, route
        from ..crafting.profit import Output, Reagent, Recipe
        exclude = set(exclude or ())
        rows = self.repo.query("SELECT * FROM recipe_catalog WHERE lower(profession)=lower(?)", (profession,))
        prof_row = None
        if character_id:
            pid = self.repo.profession_id(profession)
            prof_row = next((p for p in self.repo.character_professions(character_id) if p["profession_id"] == pid), None)
        start = current if current is not None else (prof_row["skill"] if prof_row else 1)
        start = max(1, int(start))
        base = {"profession": profession, "current": start, "has_profession": bool(prof_row),
                "professions": self.LEVEL_PROFESSIONS, "recipes_in_database": len(rows)}
        if not rows:
            # never download inside the request (GI-053): a background download, and this page says so
            from ..sources import catalog_fetch
            err, fetching = catalog_fetch.request_recipe_catalog(self.repo, now=self.clock)
            if fetching and catalog_fetch.bundled_meta():
                # the bundled snapshot takes well under a second: wait for it rather than say "downloading"
                catalog_fetch.wait(str(getattr(self.repo, "path", "")), self.BUNDLED_WAIT_S)
                fetching = catalog_fetch.downloading(str(getattr(self.repo, "path", "")))
            rows = self.repo.query("SELECT * FROM recipe_catalog WHERE lower(profession)=lower(?)", (profession,))
            base["recipes_in_database"] = len(rows)
            if not rows and fetching:
                return {**base, "plan": None, "downloading": True,
                        "note": "Downloading the recipe database from the shared data repo in the background "
                                "(usually under a minute): refresh this page shortly."}
        bundled = self.repo.get_setting("recipes.bundled")
        if rows and bundled and not self.repo.get_setting("hub.recipes_sha"):
            base["recipe_source"] = {"kind": "bundled", "build": bundled.get("build"),
                                     "generated_at": bundled.get("generated_at"),
                                     "note": "Recipe database: the snapshot that came with the app (client build "
                                             f"{bundled.get('build') or '?'}). The shared data repo sync replaces it "
                                             "with the current one when it runs."}
        if not rows:
            return {**base, "plan": None, "note": (err + ". " if err else "") +
                    "The recipe database comes from the shared data repo (Settings → Shared data); try again in a few minutes."}
        if target <= start:
            return {**base, "plan": None, "note": f"Already at {start}: pick a higher target."}
        known = self.repo.known_recipe_ids(character_id) if character_id else set()
        overrides = {int(k): v for k, v in (self.repo.get_setting("recipe_band_overrides") or {}).items()}
        trainer = {(r["name"] or "").lower(): r for r in self.repo.query(
            "SELECT * FROM trainer_service WHERE lower(profession)=lower(?)", (profession,))}
        cat_items = {r["item_id"]: r for r in self.repo.query("SELECT * FROM catalog_item")}
        # prices: vendor (seen in game, else the client's price for standard trade supplies), AH, or
        # what you'd spend making it yourself (bolts, tubes, motes...)
        vend = dict(self.repo.vendor_buy_prices())
        for iid in TRADE_SUPPLIES | POISON_SUPPLIES:
            ci = cat_items.get(iid)
            if iid not in vend and ci and ci["buy"]:
                vend[iid] = (ci["buy"], "usual vendor price (client data)", None)
        from ..crafting.valuation import Cheapest, CraftedCost, FirstAvailable, VendorProvider
        now = self.clock()
        model = TrustModel(self.repo, self.h, market_id, now)
        # materials: live, else max(median, last seen <= 14 days), flagged (market/quote.py; GI-002/043)
        buyq = BuyQuoteProvider(self.h, market_id, now, model=model, last_seen_alone=True)
        buy = Cheapest([VendorProvider(vend, now=now), buyq])
        all_cat = self.repo.query("SELECT recipe_id, name, profession, reagents, makes_item, makes_qty FROM recipe_catalog "
                                  "WHERE makes_item IS NOT NULL")
        as_recipes = [Recipe(r["recipe_id"], r["name"], r["profession"],
                             tuple(Reagent(i, q) for i, q in _json.loads(r["reagents"])),
                             (Output(r["makes_item"], 1, 1, r["makes_qty"] or 1),)) for r in all_cat]
        reag = FirstAvailable([buy, CraftedCost(buy, as_recipes)])
        sell_side = SellQuoteProvider(self.h, market_id, now, model=model)
        mats_side = SellQuoteProvider(self.h, market_id, now, model=model, last_seen_alone=True)
        cut = cut_rate(self.house_type(market_id))
        item_info = self.repo.items({i for r in rows for i, _ in _json.loads(r["reagents"])}
                                    | {r["makes_item"] for r in rows if r["makes_item"]}
                                    | {r["teach_item"] for r in rows if r["teach_item"]})

        def vendor_sell(i):
            return (item_info.get(i) or {}).get("vendor_sell") or (cat_items.get(i) or {}).get("sell") or 0

        made_value = self._leveling_made_values(market_id, character_id, profession, cut, sell_side, item_info,
                                                cat_items, vendor_sell, mats_side)
        cands, excluded, price_src = [], [], {}
        for r in rows:
            rid = r["recipe_id"]
            if rid in exclude:
                excluded.append({"recipe_id": rid, "name": r["name"], "why": "you removed it"})
                continue
            if (r.get("cooldown_ms") or 0) >= 10 * 60_000:
                excluded.append({"recipe_id": rid, "name": r["name"],
                                 "why": f"on a {r['cooldown_ms'] / 3_600_000:g} h cooldown: can't be used to level"})
                continue
            if known_only and rid not in known and r["learn"] != "auto":     # auto: comes with the profession
                excluded.append({"recipe_id": rid, "name": r["name"], "why": "not known by this character"})
                continue
            o, y, g, gr = r["orange"], r["yellow"], r["green"], r["grey"]
            est = False
            t = trainer.get((r["name"] or "").lower())
            if rid in overrides:
                o, y, g, gr = overrides[rid]
            elif r["learn"] == "trainer" and t and t["req_skill"] is not None:
                o = t["req_skill"]
            if o is None:
                # learn skill unknown (trainer recipes): auto-learned ones come with the profession;
                # otherwise assume yellow, never earlier (a guess below it routed recipes you can't learn yet)
                o, est = (1, False) if r["learn"] == "auto" else (y, True)
            if y >= 0 and o > y:
                o = y
            reagents = [(int(i), int(q)) for i, q in _json.loads(r["reagents"])]
            cost, missing = 0, []
            for i, q in reagents:
                pp = reag.price(i)
                if pp is None:
                    missing.append(i)
                    continue
                cost += pp.value * q
                qt = getattr(pp, "quote", None)
                price_src[i] = {"unit": pp.value, "method": pp.method, "source": pp.source,
                                "basis": qt.basis if qt else pp.method, "conf": pp.confidence,
                                "age": qt.age_s if qt else None, "flags": list(qt.flags) if qt else [],
                                "label": qt.label if qt else None, "quote": qt.to_dict() if qt else None}
            if missing:
                excluded.append({"recipe_id": rid, "name": r["name"], "why": "no price for "
                                 + ", ".join(self._iname(i, item_info, cat_items) for i in missing), "missing": missing})
                continue
            value = 0
            if r["makes_item"] and credit in ("de", "best"):
                value = made_value(r["makes_item"], r["makes_qty"] or 1, credit)["credit"]
            elif r["makes_item"] and credit != "none":
                qty = r["makes_qty"] or 1
                v = vendor_sell(r["makes_item"])
                if credit == "ah":
                    sp = sell_side.price(r["makes_item"])
                    if sp:
                        v = max(v, int(sp.value * (1 - cut)))
                value = int(v * qty)
            learn, lcost, lnote = r["learn"], 0, None
            if rid in known:
                learn = "known"
            elif learn == "item":
                ip = buyq.price(r["teach_item"])
                name = self._iname(r["teach_item"], item_info, cat_items)
                if ip is None:
                    excluded.append({"recipe_id": rid, "name": r["name"],
                                     "why": f"learned from {name}, which isn't on the AH (drop, vendor or quest)"})
                    continue
                lcost, lnote = ip.value, f"{name} (AH, needs skill {r['teach_skill'] or '?'})"
            elif learn == "trainer":
                if t and t["cost"]:
                    lcost = t["cost"]
                lnote = (f"trainer, skill {t['req_skill']}" if t and t["req_skill"] is not None
                         else "trainer" + (" (learn skill estimated: open the trainer once to confirm)" if est else ""))
            elif learn == "auto":
                lnote = "learned with the profession"
            try:
                bands = SkillBands(o, y, g, gr)
            except Exception:  # noqa: BLE001
                continue
            cands.append(Candidate(rid, r["name"], bands, cost, value, learn, lcost, lnote, est, tuple(reagents),
                                   (r["makes_item"], r["makes_qty"]) if r["makes_item"] else None))
        mining, poisons = profession.lower() == "mining", profession.lower() == "poisons"
        plan = route(cands, start, target, objective=objective, gather=mining_nodes() if mining else None,
                     ranks=[] if poisons else None)
        makes = {c.recipe_id: c.makes for c in cands}
        sold_cap = None
        # "de" too (TAB-APPC-001): with no one able to disenchant, "de" falls back to the AH, demand-capped like "ah"
        if credit in ("ah", "best", "de") and plan.get("legs"):
            plan, sold_cap = self._leveling_demand_cap(market_id, model, cut, cands, plan, start, target, credit,
                                                       made_value, vendor_sell, sell_side, objective, mining, poisons)
        for leg in plan["legs"]:
            mk = makes.get(leg["recipe_id"]) if leg.get("kind") == "craft" else None
            if mk and mk[0]:
                leg["made"] = made_value(mk[0], mk[1] or 1, credit)
                if sold_cap and mk[0] in sold_cap:
                    leg["made"]["sell_through"] = sold_cap[mk[0]]
                    leg["made"]["credit"] = leg["credit_per_craft"]
                leg["made"]["counted"] = min(leg["credit_per_craft"], leg["cost_per_craft"])
        if sold_cap is not None:
            plan["sell_through"] = [{"item_id": i, "name": self._iname(i, item_info, cat_items), **v}
                                    for i, v in sorted(sold_cap.items(), key=lambda kv: -kv[1]["units"])]
        ids = set(plan["shopping"]) | {m for e in excluded for m in e.get("missing", [])}
        names = {str(i): self._iname(i, item_info, cat_items) for i in ids}
        shopping = []
        for i, q in sorted(plan["shopping"].items(), key=lambda kv: -(price_src.get(kv[0], {}).get("unit", 0) * kv[1])):
            ps = price_src.get(i, {})
            src = ("vendor" if ps.get("method") == "vendor" else
                   "craft it" if ps.get("method") == "crafted_cost" else "AH")
            line = {"item_id": i, "name": names.get(str(i)), "qty": q, "buy": int(-(-q // 1)),
                    "unit": ps.get("unit"), "cost": round((ps.get("unit") or 0) * q), "source": src,
                    "basis": ps.get("basis"), "conf": ps.get("conf"), "age": ps.get("age"),
                    "flags": list(ps.get("flags") or []), "label": ps.get("label"), "quote": ps.get("quote")}
            if src == "AH":
                # the real cost of that many: walk the live listings (GI-043); else say how many there are
                w = model.walk(i, line["buy"])
                line["listed_now"] = w["available"]
                if w["total"] is not None:
                    line.update(cost=w["total"], avg=w["avg"], max_unit=w["max_unit"], depth_ok=True)
                else:
                    line.update(depth_ok=False, estimate=True,
                                note=(f"only {w['available']} available now: the cost is unit x qty, an estimate"
                                      if w["listed_now"] else "not listed now: " + (ps.get("label") or "estimate")))
                    line["flags"].append("short_depth" if w["listed_now"] else "not_listed")
            shopping.append(line)
        held = {}
        if character_id:
            # what the selected leveller holds (GB-095): their own bags and bank, not every character's
            for r in self.repo.query("""SELECT s.item_id, SUM(s.quantity) q FROM inventory_snapshot s
                    JOIN (SELECT character_id, location, MAX(observed_at) t FROM inventory_snapshot
                          WHERE location IN ('bags','bank') AND character_id=? GROUP BY character_id, location) m
                      ON m.character_id=s.character_id AND m.location=s.location AND m.t=s.observed_at
                    WHERE s.character_id=?
                    GROUP BY s.item_id""", (character_id, character_id)):
                held[r["item_id"]] = r["q"]
        for sh in shopping:
            sh["have"] = held.get(sh["item_id"], 0)
        alternatives = sorted(({"recipe_id": c.recipe_id, "name": c.name, "bands": [c.bands.orange, c.bands.yellow,
                                c.bands.green, c.bands.grey], "cost": c.cost, "credit": c.credit, "learn": c.learn}
                               for c in cands), key=lambda a: (a["bands"][1], a["cost"]))
        excluded.sort(key=lambda e: e["name"])
        return {**base, "plan": plan, "shopping": shopping, "excluded": excluded, "alternatives": alternatives,
                "credit": credit, "known_only": known_only, "removed": sorted(exclude), "objective": objective,
                "profession_note": (
                    "Mining levels mostly by mining nodes; smelting gives points only where Forever's data says so. "
                    "Where no smelt gives a point the route says which nodes to mine (" + MINING_NODES_SOURCE + "): "
                    "mining costs no gold, only time, so those steps have no cost or craft count."
                    if mining else
                    "Poisons: Rogues only, from level 20 (the poisons quest). No trainer ranks: in Classic the skill cap "
                    "is 5 × your level, so you can't out-level your character. Reagents come from poison suppliers "
                    "(priced at the client's vendor price)." if poisons else None),
                "assumptions": [
                    {"gold": "route: the cheapest expected recipe for each skill point",
                     "crafts": "route: the fewest expected crafts for each skill point (cost breaks ties)",
                     "balanced": "route: for each point, each recipe's cost relative to the cheapest and its crafts "
                                 "relative to the fewest, added; the lowest sum wins"}[objective],
                    "skill-up chance: orange 100%, then (grey - skill) / (grey - yellow) until grey (the Classic formula); "
                    "thresholds are WoW: Forever's own (client data)",
                    "costs are expected values: luck changes how many crafts each point takes",
                    {"none": "made items are counted as worth nothing",
                     "vendor": "made items are counted at their vendor price (you can always sell them there)",
                     "ah": "made items are counted at their AH value after the cut, for the share of the units the plan "
                           "makes that is expected to sell there (the item's demand and what's listed cheaper; your own "
                           "auctions of it when there are enough); the rest at the vendor price, and only the vendor "
                           "price without demand evidence",
                     "de": "made weapons and armour (uncommon or better) are counted at the expected value of "
                           "disenchanting them: each material's average yield x its price here (after the AH cut "
                           "unless you'd keep them for Enchanting); items that don't disenchant count as nothing; "
                           "with no character able to disenchant them, the AH value for the share expected to sell "
                           "(the rest at the vendor price)",
                     "best": "each made item is counted at the best of vendor, AH (after the cut, for the share expected "
                             "to sell; the rest at the vendor price) and disenchant"}[credit],
                    "a made item's credit only lowers its craft's cost to zero: profit from selling it isn't counted"
                    if credit != "none" else "made items are kept: no credit",
                    "materials not on a vendor or the AH can't be priced, so recipes needing them are left out",
                ]}

    def _leveling_demand_cap(self, market_id, model, cut, cands, plan, start, target, credit, made_value,
                             vendor_sell, sell_side, objective, mining, poisons):
        """ENG-011: the AH credit for made items, capped by the expected sell-through of the units the
        plan makes (crafting/plancredit.py). Plans again with those credits, then reprices the shown plan
        for the units it makes. Returns (plan, {item: sell-through row})."""
        from ..crafting import plancredit
        from ..crafting.levelguide import mining_nodes, route
        from ..crafting.madecredit import pick
        from ..market.expiry import DepositRisk, cheaper_units
        risk = DepositRisk(self.repo, self.clock(), FEES)
        ah_cache: dict = {}

        def ah_each(i):
            if i not in ah_cache:
                sp = sell_side.price(i)
                ah_cache[i] = (int(sp.value * (1 - cut)), sp.value) if sp and sp.value else (None, None)
            return ah_cache[i][0]

        def sell_through(i, n):
            ah_each(i)
            gross = ah_cache[i][1]
            try:
                a = model.analysis(i)
                cheaper = cheaper_units(model.listings(i), gross) if gross else 0
                return risk.sell_through(market_id, i, n, a.demand, cheaper)
            except Exception as e:  # noqa: BLE001 - no demand data: counted as unknown (vendor only)
                return {"fraction": None, "source": None, "basis": f"demand not available ({e})"}

        def credits(caps):
            out = {}
            for c in cands:
                if not c.makes or not c.makes[0] or c.kind != "craft":
                    continue
                item, q = c.makes[0], c.makes[1] or 1
                row = caps.get(item)
                if row is None:
                    continue
                exp_ah = int(row["each"] * q)
                if credit == "ah":
                    out[c.recipe_id] = exp_ah
                elif credit == "de":
                    d = made_value(item, q, "de")
                    # disenchantable here: the disenchant value; else the AH fallback, capped by sell-through
                    out[c.recipe_id] = (d["credit"] if d["de"].get("credited")
                                        else pick("ah", (d["vendor"] or {}).get("value"), exp_ah, None)[1])
                else:
                    d = made_value(item, q, "best")
                    out[c.recipe_id] = pick("best", (d["vendor"] or {}).get("value"), exp_ah,
                                            d["de"]["value"], de_ok=d["de"].get("credited", False))[1]
            return out

        made = plancredit.units_made(plan["legs"], {c.recipe_id: c.makes for c in cands})
        guess = dict(made)
        for c in cands:                          # products the first plan didn't use: at least a craft a point
            if c.makes and c.makes[0] and c.makes[0] not in guess and c.kind == "craft":
                lo, hi = max(start, c.bands.orange), min(target, c.bands.grey)
                guess[c.makes[0]] = max(guess.get(c.makes[0], 0), (c.makes[1] or 1) * max(1, hi - lo))
        caps = plancredit.cap(guess, sell_through, ah_each, vendor_sell)
        new = credits(caps)
        for c in cands:
            if c.recipe_id in new:
                c.credit = new[c.recipe_id]
        plan = route(cands, start, target, objective=objective, gather=mining_nodes() if mining else None,
                     ranks=[] if poisons else None)
        made = plancredit.units_made(plan["legs"], {c.recipe_id: c.makes for c in cands})
        final = plancredit.cap(made, sell_through, ah_each, vendor_sell)
        by_recipe = credits(final)
        for c in cands:
            if c.recipe_id in by_recipe:
                c.credit = by_recipe[c.recipe_id]
        plancredit.reprice(plan, {leg["recipe_id"]: by_recipe[leg["recipe_id"]] for leg in plan["legs"]
                                  if leg.get("kind") == "craft" and leg["recipe_id"] in by_recipe})
        return plan, final

    def _leveling_made_values(self, market_id, character_id, profession, cut, sell_side, item_info, cat_items,
                              vendor_sell, mats_side=None):
        """For the Profession Planner: made item -> vendor / AH / disenchant value (each with its basis)
        and the credit for the plan's choice (crafting/madecredit.py). Cached per item."""
        from ..crafting.madecredit import METHOD_LABEL, de_value, item_facts, pick
        from ..disenchanting.rates import rated_table_for
        from ..market.disenchant import table_label as label_of
        table = rated_table_for(self.repo)          # your disenchant rates where you have them (labelled per item)
        table_label = label_of(table)
        ench = None
        if character_id:
            pid = self.repo.profession_id("Enchanting")
            row = next((p for p in self.repo.character_professions(character_id) if p["profession_id"] == pid), None)
            ench = row["skill"] if row else None
        # leveling Enchanting now, or the character has it: they may keep the materials
        keep = profession.lower() == "enchanting" or ench is not None
        # GI-049: disenchant credit only when someone on the account can disenchant it (best Enchanting skill)
        here = self.characters_at(market_id)          # ... at this market (GB-176)
        acct_sk = [r["skill"] for r in self.repo.query(
            "SELECT cp.character_id, cp.skill FROM character_profession cp JOIN profession p USING (profession_id) "
            "WHERE p.name='Enchanting'") if int(r["character_id"]) in here and r["skill"] is not None]
        acct_ench = max(acct_sk) if acct_sk else None
        if profession.lower() == "enchanting" and ench is None:
            acct_ench = acct_ench if acct_ench is not None else 0      # leveling it now: from scratch
        best_ench = max(x for x in (ench, acct_ench) if x is not None) if (ench is not None or acct_ench is not None) else None
        price_cache: dict = {}
        def mat_price(i):
            # what a material you get is worth (market/quote.py sell side): market value now (spike-guarded),
            # else the lower of the median and the last price seen (<= 14 days), flagged
            if i not in price_cache:
                price_cache[i] = (mats_side or sell_side).price(i)
            return price_cache[i]

        mat_names: dict = {}

        def mname(i):
            if i not in mat_names:
                info = self.repo.items([i]).get(i)
                mat_names[i] = (info or {}).get("name") or (cat_items.get(i) or {}).get("name") or f"item {i}"
            return mat_names[i]

        cache: dict = {}

        def value(item_id, qty, mode):
            key = (item_id, qty)
            if key not in cache:
                facts = item_facts(item_info.get(item_id), cat_items.get(item_id))
                v = vendor_sell(item_id) or None
                sp = sell_side.price(item_id)
                ah = {"each_gross": sp.value, "each": int(sp.value * (1 - cut)), "value": int(sp.value * (1 - cut)) * qty,
                      "basis": f"{METHOD_LABEL.get(sp.method, sp.method)}, after the {round(cut * 100)}% AH cut",
                      "observed_at": sp.observed_at} if sp else None
                de = de_value(facts, qty, table, mat_price, cut=cut, keep_mats=keep, enchanting_skill=best_ench, names=mname)
                de["credited"] = bool(best_ench is not None and de.get("skill_ok") is not False)
                if not de["credited"] and de.get("value"):
                    de["note"] = ("informational only: " + (de.get("needs") or "no character on the account has Enchanting")
                                  + ", so it isn't credited")
                de["table"] = table_label
                cache[key] = {"item_id": item_id, "name": self._iname(item_id, item_info, cat_items), "qty": qty,
                              "quality": facts.get("quality"), "item_level": facts.get("item_level"),
                              "vendor": {"each": v, "value": v * qty, "basis": "vendor sell price (game data)"} if v else None,
                              "ah": ah, "ah_note": None if ah else "no AH price for it at this house",
                              "de": de}
            d = dict(cache[key])
            d["mode"] = mode
            d["used"], d["credit"] = pick(mode, (d["vendor"] or {}).get("value"), (d["ah"] or {}).get("value"),
                                          d["de"]["value"], de_ok=d["de"].get("credited", False))
            return d

        return value

    def _iname(self, i, item_info, cat_items) -> str:
        return ((item_info.get(i) or {}).get("name") or (cat_items.get(i) or {}).get("name") or f"item {i}")

    def crafts_made_since(self, since: int) -> dict[int, int]:
        """recipe_id -> crafts logged by the addon since `since` (the saved crafting plan's progress)."""
        return {r["recipe_id"]: r["n"] for r in self.repo.query(
            "SELECT recipe_id, SUM(crafts) n FROM craft_log WHERE occurred_at>=? GROUP BY recipe_id", (since,))}

    def trainer_payback(self, market_id: str, profession: str | None = None) -> dict:
        """CraftProfit-style trainer view: recipes a trainer sells (trainer_service, seen in game) that none of your
        characters at this house knows yet, matched by name to the recipe database, with the craft's expected profit
        here and how many crafts (and, from estimated sales, about how many days) the training fee takes to pay back.
        A recipe without a complete price, or that loses money, has no payback (None), never zero."""
        import math
        q = "SELECT profession, name, cost, req_skill, req_level, observed_at FROM trainer_service WHERE cost > 0"
        args: tuple = ()
        if profession:
            q += " AND lower(profession)=lower(?)"
            args = (profession,)
        trainers = [dict(r) for r in self.repo.query(q, args)]
        if not trainers:
            return {"rows": [], "note": "No trainer recipes seen yet: open a profession trainer in game, then save."}
        res = self.crafting(market_id, catalog=True)
        by_name: dict[str, dict] = {}
        for r in res.get("all", []):
            nm = (r.get("name") or "").lower()
            if nm and (nm not in by_name or (r.get("profit") or -10**15) > (by_name[nm].get("profit") or -10**15)):
                by_name[nm] = r
        rows = []
        for t in trainers:
            r = by_name.get((t["name"] or "").lower())
            if r is not None and r.get("known"):
                continue                                   # a character of yours at this house already knows it
            profit = r.get("profit") if r and r.get("complete") else None
            crafts = math.ceil(t["cost"] / profit) if profit and profit > 0 else None
            per_day = r.get("demand_sizing") or r.get("liquidity_units_per_day") if r else None
            days = round(crafts / per_day, 1) if crafts and per_day else None
            rows.append({"profession": t["profession"], "name": t["name"], "train_cost": t["cost"],
                         "req_skill": t["req_skill"], "seen_at": t["observed_at"],
                         "recipe_id": r.get("recipe_id") if r else None, "profit": profit,
                         "payback_crafts": crafts, "payback_days_est": days, "sales_per_day_est": per_day,
                         "age": r.get("age") if r else None, "conf": r.get("conf") if r else None,
                         "why": _payback_why(r, profit)})
        rows.sort(key=lambda x: (x["payback_crafts"] is None, x["payback_crafts"] or 0, -(x["profit"] or 0)))
        return {"rows": rows, "cut_rate": res.get("fees", {}).get("cut_rate") if isinstance(res.get("fees"), dict) else None,
                "basis": "profit per craft here after the cut, materials and expected deposit loss (an estimate, if it "
                         "sells); payback = training fee / profit, rounded up; days from estimated sales a day"}

    def recipe_names(self) -> list[dict]:
        return [{"recipe_id": r["recipe_id"], "name": r["name"], "profession": r["profession"]} for r in self.repo.query(
            """SELECT r.recipe_id, r.name, p.name profession FROM recipe r LEFT JOIN profession p USING (profession_id)
               ORDER BY r.name""")]

    def add_tracker_removal(self, tracker: str, item_id: int, quantity: int, reason: str, value, note,
                            created_at: int) -> int:
        return self.repo.conn.execute(
            "INSERT INTO tracker_removal (tracker, item_id, quantity, reason, value, note, created_at) VALUES (?,?,?,?,?,?,?)",
            (tracker, item_id, quantity, reason, value, note, created_at)).lastrowid

    def undo_tracker_removal(self, removal_id: int) -> int:
        """Rows deleted (0: no such removal)."""
        return self.repo.conn.execute("DELETE FROM tracker_removal WHERE removal_id=?", (removal_id,)).rowcount

    def recipe_exists(self, recipe_id: int) -> bool:
        """In the recipe database or one of your characters' recipes (the colours editor refuses others)."""
        return bool(self.repo.one("SELECT 1 x FROM recipe_catalog WHERE recipe_id=? UNION ALL "
                                  "SELECT 1 FROM recipe WHERE recipe_id=? LIMIT 1", (recipe_id, recipe_id)))

    def clear_recipe_bands(self, recipe_id: int) -> list | None:
        """Drop your skill colours for a recipe: the recipe database's (recipe_catalog) come back, also into
        your recipe row. Returns the database's colours (None: not in the recipe database)."""
        ov = self.repo.get_setting("recipe_band_overrides") or {}
        ov.pop(str(recipe_id), None)
        self.repo.conn.execute("INSERT INTO user_setting (key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE "
                               "SET value=excluded.value", ("recipe_band_overrides", json.dumps(ov)))
        k = self.repo.one("SELECT orange, yellow, green, grey FROM recipe_catalog WHERE recipe_id=?", (recipe_id,))
        if not k:
            return None
        vals = [k["orange"], k["yellow"], k["green"], k["grey"]]
        self.repo.conn.execute("UPDATE recipe SET skill_orange=?, skill_yellow=?, skill_green=?, skill_grey=? "
                               "WHERE recipe_id=?", (*vals, recipe_id))
        return vals

    def set_recipe_bands(self, recipe_id: int, vals: list) -> None:
        """Your skill colours for a recipe: the override setting and the recipe row, in the caller's ONE
        transaction (GB-098)."""
        ov = self.repo.get_setting("recipe_band_overrides") or {}
        ov[str(recipe_id)] = vals
        self.repo.conn.execute("INSERT INTO user_setting (key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE "
                               "SET value=excluded.value", ("recipe_band_overrides", json.dumps(ov)))
        self.repo.conn.execute("UPDATE recipe SET skill_orange=?, skill_yellow=?, skill_green=?, skill_grey=? "
                               "WHERE recipe_id=?", (*vals, recipe_id))


def _xs_credits(payload: dict, *row_lists) -> dict:
    """payload["credits"] (the provider terms' visible credit) when a row's demand rate is external."""
    from ..market.demand import add_credits
    return add_credits(payload, *row_lists)


def _payback_why(row: dict | None, profit: int | None) -> str | None:
    """Why a trainer recipe has no profit to pay back with (None when it has one)."""
    if row is None:
        return "not in the recipe database"
    if profit is not None:
        return None
    return row.get("incomplete_reason") or "not fully priced"

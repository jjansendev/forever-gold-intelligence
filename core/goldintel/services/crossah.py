"""Services: Neutral <-> Faction (cross-AH) opportunities (split out of services.py, GI-057). Part of the Services facade."""
from __future__ import annotations


from ..config import FEES   # the one fee model (config.py); services.FEES stays importable
from ..fees import cut_rate
from ..market.analysis import analyse_item
from ..market.history import epoch_day
from ..market.quote import TrustModel, combine as combine_quotes
from ..models import make_item_key, split_item_key

from ._common import SETTINGS_EPOCH, ServicesPart, _CROSS_MEMO, _MEMO_LOCK, _passes, shared


class CrossAhMixin(ServicesPart):
    # ── neutral <-> faction auction house flips ──────────────────────────────
    def house_pairs(self, market_id: str) -> list[tuple[str, str]]:
        """(faction market, neutral market) pairs on the same region and ruleset."""
        m = self.repo.get_market(market_id)
        if not m or m.provisional or not m.ruleset:
            return []
        base = market_id.rsplit(".", 1)[0]          # forever.region.ruleset[.r-realm]: the same realm's houses
        if m.faction == "neutral":
            return [(f"{base}.{f}", market_id) for f in ("alliance", "horde") if self.repo.get_market(f"{base}.{f}")]
        return [(market_id, f"{base}.neutral")]

    def last_scan(self, market_id: str) -> dict | None:
        r = self.repo.one("""SELECT observed_at, source, complete FROM ingest_batch WHERE market_id=? AND status!='failed'
                             AND scope='all' ORDER BY observed_at DESC LIMIT 1""", (market_id,))
        return dict(r) if r else None

    @shared
    def cross_ah(self, market_id: str, min_roi: float | None = None, limit_items: int = 2000,
                 capital: int | None = None, max_share: float | None = None,
                 plan_filter: dict | None = None) -> dict:
        """capital (copper): units per row are what that much gold buys; also returns a plan that
        splits it across rows (best return per gold first, at most max_share of it per item)."""
        from ..flipping.crossah import MIN_ROI
        roi = MIN_ROI if min_roi is None else min_roi
        if capital is not None and capital <= 0:
            capital = None
        today, now = epoch_day(self.clock()), self.clock()
        # The item-by-item evaluation is the slow part and doesn't depend on the cart or the plan
        # settings: reuse it (same prices, same 5 minutes) so a cart change only re-runs the plan.
        import copy
        from ..market.analysis import data_token
        # GB-192: and your settings (bump_settings_epoch clears it too)
        from ..sources.external_read import suppressed
        memo_key = (self.repo.path, market_id, roi, capital, limit_items, data_token(self.repo), now // 300_000,
                    suppressed(), SETTINGS_EPOCH[0])        # suppressed: own_only (the in-game file), its own entry
        with _MEMO_LOCK:
            hit = _CROSS_MEMO.get(memo_key)
        if hit is not None:                       # _cross_finish changes the rows: it gets its own copy
            pairs_out, opps, reasons, evaluated = copy.deepcopy(hit)
        else:
            pairs_out, opps, reasons, evaluated = self._cross_evaluate(market_id, roi, capital, limit_items, today, now)
            kept = copy.deepcopy((pairs_out, opps, reasons, evaluated))
            with _MEMO_LOCK:
                _CROSS_MEMO.clear()
                _CROSS_MEMO[memo_key] = kept
        out = self._cross_finish(pairs_out, opps, reasons, evaluated, roi, capital, max_share, plan_filter)
        from ..market.demand import add_credits          # the provider credit, once, when a marker is TSM's
        rows = [o for o in out.get("opportunities") or [] if isinstance(o, dict)]
        add_credits(out, [o.get("sell_demand") for o in rows], [o.get("buy_demand") for o in rows])
        if not out.get("pairs"):
            out["no_pair_reason"] = self.no_pair_reason(market_id)
        return out

    def no_pair_reason(self, market_id: str) -> str:
        """Why a market has no Neutral ⇄ Faction pair, in words (GI-082: a house without a known
        ruleset was called "provisional" even when it wasn't)."""
        m = self.repo.get_market(market_id)
        if not m:
            return "Choose your faction or neutral market in the market selector (top right)."
        if m.provisional:
            return ("This is a provisional Blizzard house: it can't be paired until it's matched to your market "
                    "(that happens by itself after an addon scan of the same house).")
        if not m.ruleset:
            return ("This house's ruleset (Normal, PvP, Hardcore…) isn't known, so its Neutral or faction partner can't be "
                    "found. A scan with the addon at your auction house adds your market by ruleset (e.g. US PvP · Horde): "
                    "pick that one in the market selector, top right.")
        if m.faction not in ("alliance", "horde", "neutral"):
            return "Neutral ⇄ Faction compares an Alliance or Horde house with the Neutral one: choose one of those markets."
        return "No partner house has any data yet: scan both your faction house and a Neutral house (Gadgetzan, Booty Bay, Everlook)."

    def _cross_evaluate(self, market_id, roi, capital, limit_items, today, now):
        import re
        from collections import Counter
        from ..flipping.crossah import evaluate_cross
        pairs_out, opps, reasons, evaluated = [], [], Counter(), 0
        models: dict = {}
        tms: dict = {}                                   # market -> TrustModel

        def impact_at(m: str):
            """The market-impact model of the house you sell to (market/impact.py), once per house."""
            if m not in models:
                try:
                    from ..market.impact import calibrate
                    models[m] = calibrate(self.repo, m, now)
                except Exception:  # noqa: BLE001 - impact is an adjustment, never a reason to fail the page
                    models[m] = None
            return models[m]
        for fac, neu in self.house_pairs(market_id):
            fm = self.repo.get_market(fac)
            info = {"faction_market": fac, "neutral_market": neu, "faction": fm.faction if fm else None,
                    "faction_last_scan": self.last_scan(fac), "neutral_last_scan": self.last_scan(neu)}
            pairs_out.append(info)
            if not self.repo.get_market(neu) or not info["neutral_last_scan"]:
                continue
            info["impact_models"] = {"faction": impact_at(fac), "neutral": impact_at(neu)}
            q = """SELECT item_key FROM price_daily WHERE market_id=? AND day>=?
                   UNION SELECT item_key FROM external_daily WHERE market_id=? AND day>=?"""
            fk = {r["item_key"] for r in self.repo.query(q, (fac, today - 30, fac, today - 30))}
            nk = {r["item_key"] for r in self.repo.query(q, (neu, today - 30, neu, today - 30))}
            both = fk & nk
            qids = {r["item_id"] for r in self.repo.query("SELECT DISTINCT item_id FROM quest_item")}
            keys = self._cross_candidates(fac, neu, both, qids, roi, today, limit_items)
            if len(both) > len(keys):
                reasons["no price gap between the houses worth checking"] += len(both) - len(keys)
            names = self.names(keys)
            from ..market.prefetch import scope as _prefetch
            with _prefetch(self.repo, fac, keys, now), _prefetch(self.repo, neu, keys, now):     # GB-048
                for k in keys:
                    evaluated += 1
                    af = analyse_item(self.repo, self.h, fac, k, now, names.get(k))
                    an = analyse_item(self.repo, self.h, neu, k, now, names.get(k))
                    for buy, sell, bf, sf in ((an, af, "neutral", info["faction"]), (af, an, info["faction"], "neutral")):
                        o, why = evaluate_cross(self.repo, buy, sell, buy_faction=bf, sell_faction=sf,
                                                sell_house_type=self.house_type(sell.market_id), fee_model=FEES,
                                                now=now, min_roi=roi, capital=capital, impact=impact_at(sell.market_id))
                        if o:
                            od = o.to_dict()
                            # trust fields (market/quote.py): weakest of the buy leg and the sell leg
                            bm = tms.setdefault(buy.market_id, TrustModel(self.repo, self.h, buy.market_id, now))
                            sm = tms.setdefault(sell.market_id, TrustModel(self.repo, self.h, sell.market_id, now))
                            bm._a.setdefault(k, buy)
                            sm._a.setdefault(k, sell)
                            t = combine_quotes([bm.buy_price(k), sm.sell_price(k)])
                            t.pop("observed_at", None)
                            od.update(t)
                            od["conf"] = min(od["conf"], od["confidence"])
                            opps.append(od)
                        else:
                            for w in why[:1]:
                                reasons[re.sub(r"\s*\((cheapest)[^)]*\)", "", w)] += 1
        return pairs_out, opps, reasons, evaluated

    def _cross_candidates(self, fac: str, neu: str, both: set, qids: set, roi: float, today: int, limit: int) -> list:
        """Which items to evaluate in full. Every item both houses list is screened with its latest
        daily prices: kept if buying at one house's low end (10th percentile / market value: robust
        to a stray 1c listing) and selling at the other's market value, after that house's cut,
        could come anywhere near the minimum return (half of it: the full check uses live listings,
        and prices move). Ordered by rough profit potential (gap per unit x units both houses
        normally list), so the biggest, most tradeable flips are checked first and the item cap, if
        reached, drops the smallest. Items with no daily prices on one side, and quest items, are
        always kept."""
        q = """SELECT item_key, p10_unit, market_value, units_listed FROM (
                 SELECT item_key, p10_unit, market_value, units_listed,
                        ROW_NUMBER() OVER (PARTITION BY item_key ORDER BY day DESC) rn
                 FROM price_daily WHERE market_id=? AND day>=?) WHERE rn=1"""
        lf = {r["item_key"]: r for r in self.repo.query(q, (fac, today - 7))}
        ln = {r["item_key"]: r for r in self.repo.query(q, (neu, today - 7))}
        cut = {m: cut_rate(self.house_type(m)) for m in (fac, neu)}
        need = 1 + roi * 0.5
        scored = []
        for k in both:
            quest = split_item_key(k)[0] in qids
            a, b = lf.get(k), ln.get(k)
            if not a or not b:
                scored.append((0 if quest else 1, 0.0, k))           # can't screen: evaluate it anyway
                continue
            best = 0.0
            for buy, sell, m in ((a, b, neu), (b, a, fac)):
                lo = min(x for x in (buy["p10_unit"], buy["market_value"]) if x) if (buy["p10_unit"] or buy["market_value"]) else None
                hi = sell["market_value"]
                if lo and hi and hi * (1 - cut[m]) >= need * lo:
                    units = min(buy["units_listed"] or 0, sell["units_listed"] or 0) or 1
                    best = max(best, (hi * (1 - cut[m]) - lo) * units)
            if quest or best > 0:
                scored.append((0 if quest else 1, -best, k))
        scored.sort()
        return [k for _, _, k in scored[:max(limit, 1)]]

    def _cross_finish(self, pairs_out, opps, reasons, evaluated, roi, capital, max_share, plan_filter):
        from ..flipping.crossah import plan_capital
        from ..market.deposits import apply_to_opportunities
        from ..money import format_copper
        opps.sort(key=lambda o: -o["profit"])
        apply_to_opportunities(self.repo, opps, market_key="sell_market", units_key="units", fmt=format_copper)
        from ..market.expiry import DepositRisk
        from ..market.expiry import apply as apply_deposit_risk
        risk = DepositRisk(self.repo, self.clock(), FEES)
        kept = []
        for o in opps:                                   # expected deposit cost at the house you sell to
            iid = split_item_key(o["item_key"])[0]
            # GI-013: an expectation: the expected share sells over the horizon, the rest at vendor price
            sell = risk.sell_through(o["sell_market"], iid, o["units"], o.get("sell_demand"), o.get("sell_cheaper") or 0,
                                     horizon_days=o.get("horizon_days"))
            apply_deposit_risk(o, risk.assess(o["sell_market"], iid, o["units"],
                                              o.get("sell_demand"), o.get("sell_cheaper") or 0),
                               profit_key="profit", cost_key="cost", sell=sell, net_revenue=o["profit"] + o["cost"],
                               units=o["units"], salvage_unit=risk.vendor_sell(iid))
            if o["profit"] <= 0:
                reasons["no expected profit after sell-through and deposits"] += 1
                continue
            # the per-unit figure the cart takes is the same expectation as Profit (TAB-APPB-007)
            o["profit_per_unit"] = o["profit"] // max(1, o["units"])
            kept.append(o)
        opps[:] = kept
        opps.sort(key=lambda o: -o["profit"])
        from ..sources import questdb
        ids = {split_item_key(o["item_key"])[0] for o in opps}
        quest = questdb.uses(self.repo, ids, {i: n for i, n in ((split_item_key(o["item_key"])[0], o["name"]) for o in opps)})
        for o in opps:
            u = quest.get(split_item_key(o["item_key"])[0])
            o["quest"] = u
            if u:
                sf = o["direction"].split(" -> ")[1]
                sides = ", ".join(f"{u[k]} {k.title() if k != 'both' else 'either-faction'}" for k in ("alliance", "horde", "both") if u[k])
                lv = (f", levels {u['min_level']}–{u['max_level']}" if u["min_level"] != u["max_level"] else f", level {u['min_level']}") if u["min_level"] else ""
                o["explanation"].append(f"needed for {u['quests']} quest{'s' if u['quests'] != 1 else ''} ({sides}{lv}"
                                        f"{', ' + str(u['repeatable']) + ' repeatable' if u['repeatable'] else ''}) "
                                        f"per QuestieDB quest data")
                if sf in ("alliance", "horde") and u[sf] and not u["horde" if sf == "alliance" else "alliance"]:
                    o["explanation"].append(f"only {sf.title()} quests (plus either-faction ones) ask for it: "
                                            f"buyers at the {sf.title()} house")
        share = min(1.0, max(0.05, max_share)) if max_share else 1.0
        plan_cart = None
        if capital and (plan_filter or {}).get("from_cart"):
            # the plan only spends on what you put in the cart (Neutral/Faction rows), up to each
            # entry's quantity; the page's filters don't apply (you picked these)
            want, chosen = _cart_cross_lines(self.repo.get_setting("cart") or [], pairs_out), []
            for o, q in _match_cart_lines(want, opps):
                tiers, left = [], q[0]
                for unit, qty in o.get("tiers") or []:
                    if left <= 0:
                        break
                    tiers.append((unit, min(qty, left)))
                    left -= min(qty, left)
                chosen.append({**o, "tiers": tiers})
            found = {q[2] for _, q in _match_cart_lines(want, opps)}
            plan_cart = {"items": len(want), "used": len(chosen),
                         "missing": [{"item_key": k[0], "direction": k[1], "name": v[1]}
                                     for k, v in want.items() if k not in found]}
            plan = plan_capital(chosen, capital, share)
        else:
            plan = plan_capital([o for o in opps if _passes(o, plan_filter or {})], capital, share) if capital else None
        if plan:
            by = {(o["item_key"], o["direction"]): o for o in opps}
            for r in plan["rows"]:
                o = by.get((r["item_key"], r["direction"]))
                if o:
                    iid = split_item_key(o["item_key"])[0]
                    sell = risk.sell_through(o["sell_market"], iid, r["units"], o.get("sell_demand"),
                                             o.get("sell_cheaper") or 0, horizon_days=o.get("horizon_days"))
                    apply_deposit_risk(r, risk.assess(o["sell_market"], iid, r["units"],
                                                      o.get("sell_demand"), o.get("sell_cheaper") or 0),
                                       profit_key="profit", cost_key="cost", explanation_key=None, assumptions_key=None,
                                       sell=sell, net_revenue=r["profit"] + r["cost"], units=r["units"],
                                       salvage_unit=risk.vendor_sell(iid))
            plan["rows"].sort(key=lambda r: -r["profit"])
            plan["profit"] = sum(r["profit"] for r in plan["rows"])
        for o in opps:
            # the dearest listing the row's own units buy, for the cart's price limit (TAB-APPB-006: the
            # tiers themselves stay server-side)
            top, acc = 0, 0
            for unit, qty in sorted(o.pop("tiers", None) or []):
                top, acc = unit, acc + qty
                if acc >= o["units"]:
                    break
            if top:
                o["buy_top"] = top
        return {"pairs": pairs_out, "opportunities": opps, "evaluated": evaluated, "min_roi": roi,
                "capital": capital, "plan": plan, "plan_cart": plan_cart, "quest_data": self.repo.get_setting("questdb_sync") or None,
                "rejection_reasons": [{"reason": r, "count": n} for r, n in reasons.most_common(6)],
                "fees": {"cut_rate": FEES.cut_rate}}


def _cart_cross_lines(cart: list, pairs_out: list) -> dict:
    """The cart's Neutral/Faction lines for this page's house pair: {(item key, direction): (q, name, key)}.
    A line keeps the variant it was added for (var, TAB-APPB-005); a line of another house pair is left
    out quietly (it is not "missing" here)."""
    houses = {"neutral"} | {p.get("faction") for p in pairs_out if p.get("faction")}
    want: dict = {}
    for c in cart:
        if c.get("group", "cross") != "cross" or c.get("from") not in houses or c.get("to") not in houses:
            continue
        try:
            key = make_item_key(int(c["id"]), c.get("var") or None)
            want[(key, f"{c['from']} -> {c['to']}")] = (int(c["q"]), c.get("name") or "")
        except (KeyError, TypeError, ValueError):
            continue
    return want


def _match_cart_lines(want: dict, opps: list):
    """(opportunity, (q, name, cart key)) for each cart line that has a row. A line with a variant matches
    that variant's row; a line without one (the plain item, or a line saved before cart lines kept their
    variant) matches the plain item's row, else the best row of any variant of the item not taken already."""
    taken = set()
    by = {(o["item_key"], o["direction"]): o for o in opps}
    for k, (q, name) in want.items():
        o = by.get(k)
        if o is None and "|" not in k[0]:
            o = next((x for x in opps if split_item_key(x["item_key"])[0] == int(k[0]) and x["direction"] == k[1]
                      and (x["item_key"], x["direction"]) not in want and (x["item_key"], x["direction"]) not in taken), None)
        if o is not None:
            taken.add((o["item_key"], o["direction"]))
            yield o, (q, name, k)

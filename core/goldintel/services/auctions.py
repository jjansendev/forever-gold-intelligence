"""Services: your auctions, your items and your characters at a house (split out of services.py, GI-057). Part of the Services facade."""
from __future__ import annotations


from ..config import FEES   # the one fee model (config.py); services.FEES stays importable
from ..fees import cut_rate
from ..flipping.engine import signal_for
from ..market.analysis import analyse_item
from ..market.history import epoch_day
from ..market.quote import TrustModel

from ._common import ServicesPart, _competitor_listings


class AuctionsMixin(ServicesPart):
    # ── disenchanting ───────────────────────────────────────────────────────
    def characters_at(self, market_id: str | None) -> set[int]:
        """The characters that can buy and sell at this market: same region, the market's realm (per-realm
        markets) and, at a faction house, that faction (a Neutral house: either). A character whose
        faction or realm isn't known yet counts (as before). GB-176."""
        mk = self.repo.get_market(market_id) if market_id else None
        rows = self.repo.query("SELECT character_id, region, faction, realm FROM character")
        if mk is None:
            return {int(r["character_id"]) for r in rows}
        from ..markets import realm_slug
        out = set()
        for r in rows:
            if r["region"] and mk.region and r["region"] != mk.region:
                continue
            if mk.realm and r["realm"] and realm_slug(str(r["realm"]).split("#")[0]) != mk.realm:
                continue
            if mk.faction in ("alliance", "horde") and r["faction"] in ("alliance", "horde") and r["faction"] != mk.faction:
                continue
            out.add(int(r["character_id"]))
        return out

    def _char_labels(self) -> dict[int, str]:
        """How each character is named in plans: its name, plus its realm where two share a name (GB-096)."""
        rows = self.repo.query("SELECT character_id, name, realm FROM character")
        count: dict[str, int] = {}
        for r in rows:
            count[r["name"]] = count.get(r["name"], 0) + 1
        return {int(r["character_id"]): (f"{r['name']} ({str(r['realm']).split('#')[0]})"
                                         if count[r["name"]] > 1 and r["realm"] else r["name"]) for r in rows}

    def my_auctions(self) -> dict:
        """Every character's auctions at every house, as the addon last saw them: undercut or not, what
        they'd pay after the cut, against what you paid (Flip/Craft Tracker) and the market."""
        now = self.clock()
        rows = self.repo.query("""SELECT a.*, c.name character, c.guid character_guid FROM own_auction a
                                  JOIN character c USING (character_id)
                                  ORDER BY a.seen_at DESC""")
        names = self.names([str(r["item_id"]) for r in rows])
        try:
            from ..flipping.tracker import track
            paid = {p["item_id"]: p["avg_cost"] for p in track(self, 90)["open"]}
        except Exception:  # noqa: BLE001 - no mail data
            paid = {}
        out, cache, tms = [], {}, {}
        from ..market.expiry import DepositRisk
        from ..market.owned import commodity_status, resolve
        risk = DepositRisk(self.repo, now, FEES)
        # a row the addon sent without a unit holds the game's raw buyoutAmount: per unit for a commodity,
        # the whole auction otherwise; read with what the app knows about the item (market/owned.py)
        commodity = commodity_status(self.repo, {r["item_id"] for r in rows
                                                 if not r.get("unit_price") and (r["quantity"] or 1) > 1}, now)
        from ..alerts import MAX_AUCTION_MS
        # GB-170: one rule with alerts.py: an auction ends at seen_at + its time left (capped at the longest
        # duration, 48 h; unknown time left: 48 h). A row past that hasn't sold (no sale mail yet) and is
        # no longer listed: "ended", out of every total, never "active".
        prices: dict[int, dict] = {}
        own: dict[tuple, list] = {}
        for r in rows:
            qty = max(1, r["quantity"])
            prices[id(r)] = resolve(r["buyout"], qty, r.get("unit_price"), commodity.get(r["item_id"]))
            left = r["time_left_s"] * 1000 if r["time_left_s"] else MAX_AUCTION_MS     # 0/None: not recorded
            ends = (r["seen_at"] or 0) + min(max(0, left), MAX_AUCTION_MS)
            r_state = "sold" if r["status"] == 1 else ("ended" if now > ends else "active")   # alerts.py: ends < now
            prices[id(r)].update(ends=ends, state=r_state)
        keys = _auction_keys(self.repo, rows, prices)          # the variant each auction is (TAB-APPB-009)
        for r in rows:
            qty = max(1, r["quantity"])
            if prices[id(r)]["state"] == "active" and r["market_id"] and keys.get(id(r)):
                own.setdefault((r["market_id"], keys[id(r)]), []).append(
                    (r["auction_id"], prices[id(r)]["unit"], qty))
        comp_cache: dict = {}
        for r in rows:
            m, iid, qty = r["market_id"], r["item_id"], max(1, r["quantity"])
            price = prices[id(r)]
            unit, total = price["unit"], price["total"]
            a = None
            ik = keys.get(id(r), str(iid))         # None: a variant item whose variant can't be told
            if m and ik:
                key = (m, ik)
                if key not in cache:
                    cache[key] = analyse_item(self.repo, self.h, m, ik, now)
                a = cache[key]
            cut = cut_rate(self.house_type(m) if m else None)
            # other sellers' listings only (GB-066): your own cheaper auction of the item is not an undercut
            comp = None
            if a and ik and a.live and a.observed_at is not None:
                ck = (m, ik)
                if ck not in comp_cache:
                    comp_cache[ck] = _competitor_listings(self.repo, m, ik, a.observed_at, own.get(ck, []))
                comp = comp_cache[ck]
            state = price["state"]
            if state != "active":
                comp = None           # sold or ended: no longer listed, so no live "cheapest now" or wait (TAB-APPB-010)
            cheapest = min((u for u, _ in comp), default=None) if comp is not None else None
            ahead = None
            if comp is not None and unit:
                ahead = sum(q for u, q in comp if u < unit)
            sold = state == "sold"
            undercut = state == "active" and cheapest is not None and unit is not None and cheapest < unit
            # an ended auction pays nothing (expired, or sold with the mail unread): no estimate
            net = round(total * (1 - cut)) if total and state != "ended" else None
            cost = paid.get(iid)
            from ..market.demand import sizing
            from ..market.demand import share as _dshare
            dpd = sizing(a.demand) if a else None
            out.append({"character": r["character"], "character_id": r["character_id"],
                        "character_guid": r.get("character_guid"), "auction_id": r["auction_id"],
                        "house": "neutral" if r["house"] == "n" else "faction",
                        "market_id": m, "item_id": iid, "name": names.get(str(iid)), "quantity": qty,
                        "buyout": total, "unit": round(unit) if unit else None, "unit_basis": price["basis"],
                        "status": state,
                        # the time left NOW (GB-170): seen_at + time left at the last save, minus what has passed
                        "time_left_h": (round(max(0, price["ends"] - now) / 3_600_000, 1)
                                        if state == "active" and r["time_left_s"] else None),
                        "time_left_seen_h": round(r["time_left_s"] / 3600, 1) if r["time_left_s"] else None,
                        "ends_at": price["ends"] if not sold else None,
                        "seen_at": r["seen_at"], "cheapest": cheapest, "undercut": undercut,
                        # compared: the market's current listings were checked (False: no current data, or a
                        # variant item whose variant can't be told; the page then says so, not "cheapest")
                        "compared": comp is not None, "item_key": ik,
                        **({} if ik else {"variant_note": "listed as several variants: can't tell which one this is"}),
                        "undercut_by": round(unit - cheapest) if undercut else None, "units_ahead": ahead,
                        "market_value": a.market_value if a and a.live else (a.hist_median_30d if a else None),
                        "net": net, "cost_each": cost,
                        "expected_profit": round(net - cost * qty) if (net is not None and cost) else None,
                        "days_to_sell": (round(((ahead or 0) + qty) / (dpd * _dshare(a.demand)), 1)
                                         if dpd and state == "active" else None)})
            if state == "active" and m and a is not None:
                # trust of "cheapest now" / the expected sale (P3-03): the item's sell quote at that house
                tm = tms.setdefault(m, TrustModel(self.repo, self.h, m, now))
                tm._a.setdefault(str(iid), a)
                out[-1].update(tm.sell_price(str(iid)).fields())
            elif sold:
                # sold: the mail says what came in (actual); dated by when the addon saw it
                out[-1].update(conf=0.95, age=max(0, (now - r["seen_at"]) // 1000) if r["seen_at"] else None,
                               basis="sales", flags=[])
            if state == "active" and m:
                # expected deposit cost: this listing's deposit is lost if it expires, and each relist pays again
                from ..market.expiry import apply as apply_deposit_risk
                apply_deposit_risk(out[-1], risk.assess(m, iid, qty, a.demand if a else None, ahead or 0),
                                   profit_key="expected_profit", roi_key=None, explanation_key=None, assumptions_key=None)
        for o in out:
            # ended or sold: no longer listed, so no "cheapest now / units cheaper / days to sell"; an ended
            # auction pays nothing it can be sure of, so no "Pays (est.)" either (TAB-APPB-010)
            if o["status"] != "active":
                o.update(cheapest=None, units_ahead=None, days_to_sell=None, undercut=False, undercut_by=None)
                if o["status"] == "ended":
                    o.update(net=None, expected_profit=None)
        active = [o for o in out if o["status"] == "active"]
        return {"auctions": out, "active": len(active), "ended": sum(1 for o in out if o["status"] == "ended"),
                "undercut": sum(1 for o in active if o["undercut"]),
                "listed_value": sum(o["net"] or 0 for o in active),
                "sold_waiting": sum(o["net"] or 0 for o in out if o["status"] == "sold"),
                "expected_profit": sum(o["expected_profit"] or 0 for o in active),
                "deposit_cost": sum(o["deposit_risk"]["cost"] for o in active if (o.get("deposit_risk") or {}).get("known")),
                "oldest_seen": min((o["seen_at"] for o in out), default=None),
                "note": "From the addon (0.10.7+): open each auction house once (the Auctions tab lists them) so it can "
                        "record your auctions there; they update on your next save."}

    def my_items(self, market_id: str | None) -> dict:
        """Everything you hold (bags, bank, your auctions, all characters) valued at today's prices."""
        rows = self.repo.query(
            """SELECT c.name character, s.character_id, s.location, s.item_id, s.quantity, s.observed_at, i.name, i.quality, i.vendor_sell
               FROM inventory_snapshot s JOIN character c USING (character_id) LEFT JOIN item i USING (item_id)
               JOIN (SELECT character_id, location, MAX(observed_at) t FROM inventory_snapshot
                     GROUP BY character_id, location) m
                 ON m.character_id=s.character_id AND m.location=s.location AND m.t=s.observed_at""")
        if market_id:              # valued at this house: only what characters who can sell here hold (GB-176)
            here = self.characters_at(market_id)
            rows = [r for r in rows if int(r["character_id"]) in here]
        by_item: dict[int, dict] = {}
        for r in rows:
            e = by_item.setdefault(r["item_id"], {"item_id": r["item_id"], "name": r["name"], "quality": r["quality"],
                                                  "vendor_sell": r["vendor_sell"], "total": 0, "where": {}})
            e["total"] += r["quantity"]
            k = f"{r['character']} · {r['location']}"
            e["where"][k] = e["where"].get(k, 0) + r["quantity"]
        total, total_7d, now = 0, 0, self.clock()
        today = epoch_day(now)
        cut = cut_rate(self.house_type(market_id) if market_id else None)
        best_total = 0
        # the same table as the item page and the Disenchant finder: Everloot's bands with the built-in Classic
        # table as fallback (GB-178; DisenchantTable alone gave no verdict without Everloot bands)
        from ..disenchanting.rates import rated_table_for       # with your disenchant rates (disenchanting/rates.py)
        de_table = rated_table_for(self.repo) if market_id else None
        enchanter = bool(de_table) and self.has_enchanter(market_id)
        mat_prices: dict = {}
        tm = TrustModel(self.repo, self.h, market_id, now) if market_id else None
        for e in by_item.values():
            a = analyse_item(self.repo, self.h, market_id, str(e["item_id"]), now) if market_id else None
            unit = (a.market_value if a and a.live and a.market_value else (a.hist_median_30d if a else None))
            e["unit_value"], e["basis"] = (unit, "AH") if unit else (e["vendor_sell"], "vendor") if e["vendor_sell"] else (None, None)
            # Auction it or vendor it: net after the AH cut (deposit excluded) vs what a vendor pays.
            vend = e["vendor_sell"] or 0
            net = round(unit * (1 - cut)) if unit else None
            dpd = (a.demand or {}).get("units_per_day") if a else None
            de = self.disenchant_value(market_id, e["item_id"], de_table, mat_prices) if de_table else None
            de_net = de["net"] if de else None
            e["disenchant_net"] = de_net
            if net is None:
                e["verdict"] = "vendor" if vend else None
            else:
                e["verdict"] = "vendor" if vend and net <= vend else "auction"
            if enchanter and de_net and de_net > max(net or 0, vend):
                e["verdict"] = "disenchant"
            e["net_each"], e["over_vendor"] = net, (net - vend) if net is not None and vend else None
            e["demand_per_day"] = dpd
            from ..market.demand import share as _share
            e["days_to_sell"] = round(e["total"] / (dpd * _share(a.demand if a else None)), 1) if e["verdict"] == "auction" and dpd else None
            best_total += max(net or 0, vend, (de_net or 0) if enchanter else 0) * e["total"]
            e["value"] = (e["unit_value"] or 0) * e["total"]
            e["trend_7d"] = a.trends.get("7d") if a else None
            e["signal"] = signal_for(a, held_units=e["total"]).signal if a and unit else None
            if a is not None and unit:              # trust of the AH value (P3-03); the row keeps its own `basis`
                tm._a.setdefault(str(e["item_id"]), a)
                q = tm.sell_price(str(e["item_id"]))
                e.update(quote=q.to_dict(), conf=q.confidence, age=q.age_s, trust_basis=q.basis, trust_flags=list(q.flags))
            elif e["basis"] == "vendor":
                e.update(conf=0.95, age=None, trust_basis="vendor", trust_flags=[])
            total += e["value"]
            if e["basis"] == "AH" and market_id:
                old = self.repo.one("SELECT market_value FROM price_daily WHERE market_id=? AND item_key=? AND day<=? "
                                    "ORDER BY day DESC LIMIT 1", (market_id, str(e["item_id"]), today - 7))
                total_7d += (old["market_value"] if old and old["market_value"] else e["unit_value"]) * e["total"]
            else:
                total_7d += e["value"]
        items = sorted(by_item.values(), key=lambda e: -e["value"])
        return {"items": items, "total_value": total, "best_total": best_total, "cut_rate": cut,
                "to_auction": sum(1 for e in items if e["verdict"] == "auction"),
                "to_vendor": sum(1 for e in items if e["verdict"] == "vendor"),
                "to_disenchant": sum(1 for e in items if e["verdict"] == "disenchant"), "enchanter": enchanter,
                "change_7d": round(total / total_7d - 1, 4) if total_7d else None,
                "locations": sorted({r["location"] for r in rows})}


def _auction_keys(repo, rows, prices: dict) -> dict[int, str | None]:
    """{id(row): the item key to compare an auction with} (TAB-APPB-009). The addon saves your auctions by
    item id; gear with random suffixes is listed under variant keys ("id|sfx:1203", "id|bz:..."). Among the
    keys listed in the house's newest snapshot of the item: one key -> that key; else the key holding this
    auction (a Blizzard listing's auction id, else the only key listed at exactly this unit price); else
    the plain item when it is listed; else None: the variant can't be told, so the auction is not compared
    (rather than called the cheapest)."""
    out: dict[int, str | None] = {}
    snap: dict[tuple, list] = {}
    for r in rows:
        m, iid = r["market_id"], int(r["item_id"])
        if not m:
            continue
        sk = (m, iid)
        if sk not in snap:
            rng = (m, str(iid), f"{iid}|", f"{iid}}}")
            newest = {x["item_key"]: int(x["t"]) for x in repo.query(
                "SELECT item_key, MAX(observed_at) t FROM auction_observation WHERE market_id=? "
                "AND (item_key=? OR (item_key>=? AND item_key<?)) GROUP BY item_key", rng)}
            top = max(newest.values(), default=None)
            snap[sk] = [x for k, t in newest.items() if t == top for x in repo.query(
                "SELECT item_key, auction_ref, unit_buyout FROM auction_observation WHERE market_id=? AND item_key=? "
                "AND observed_at=? AND unit_buyout>0", (m, k, t))]
        listed = snap[sk]
        ks = sorted({x["item_key"] for x in listed})
        if len(ks) <= 1:
            out[id(r)] = ks[0] if ks else str(iid)
            continue
        aid = r.get("auction_id")
        by_id = {x["item_key"] for x in listed if aid and x["auction_ref"] == f"bz:{aid}"}
        unit = (prices.get(id(r)) or {}).get("unit")
        at_price = {x["item_key"] for x in listed if unit and int(x["unit_buyout"]) == round(unit)}
        if len(by_id) == 1:
            out[id(r)] = by_id.pop()
        elif len(at_price) == 1:
            out[id(r)] = at_price.pop()
        elif str(iid) in ks:
            out[id(r)] = str(iid)
        else:
            out[id(r)] = None
    return out
